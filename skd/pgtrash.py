#!/usr/bin/env python3
"""pgtrash: a trash can for a local PostgreSQL server.

Keeps one base backup plus a continuous copy of the server's change log (WAL) in
/var/lib/scriptkitty/pg/main, so a committed DELETE or UPDATE (without WHERE), TRUNCATE or DROP TABLE
can be undone afterwards.  Nothing about the application or the server configuration changes.

  python3 pgtrash.py setup
  python3 pgtrash.py list [--since EPOCH] [--plain]
  python3 pgtrash.py undo (--before-xid N | --to-time ISO) [--db NAME] [--json]
  python3 pgtrash.py finish        finish a go-back that was stopped half-way (sudo sk back --finish runs it)

Run as root (or as the postgres user).  Standard library plus the psql / pg_* tools only.
"""
import argparse
import datetime
import fcntl
import glob
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = "/var/lib/scriptkitty/pg"
MAIN = ROOT + "/main"
BASE = MAIN + "/base"
WAL = MAIN + "/wal"
META = MAIN + "/meta.json"
NAMES = MAIN + "/relnames.json"
SAVED = MAIN + "/undo-saved"
PUTBACK = MAIN + "/putback.json"     # the steps of a whole put-back of a database that is in flight (_rebuild_db)
SLOT = "scriptkitty"
GEN = MAIN                # the folder a reading takes its base copies, log copy and name map from (see _use)
HOLD_FLOOR = 64 << 20     # the live server keeping this much of its log for us is ordinary
HOLD_MAX = 1 << 30        # the most it may keep for us; less when a quarter of the room on its disk is less
SCAN = "/run/scriptkitty-pgscan"     # + "-<pid>": the pointers of one reading of the change log (memory, not disk)
RENEW_FLOOR = 3600.0        # seconds: a fresh base copy of the cluster is never taken more often than this
UNIT = "scriptkitty-pg.service"
UNIT_PATH = "/etc/systemd/system/" + UNIT
RUN_GAP = "/run/scriptkitty-pg.gap.json"   # why and since when nothing is copied, for when meta.json cannot be written
OWN_TOUCH = "/run/scriptkitty-pg.own"   # touched just before the housekeeping itself stops or starts the copier
SOCKDIR = "/var/run/postgresql"
GONE = "a table that no longer exists"
# A committed write to a system table of a database means "its shape may have changed" (a table, column, index, view,
# function or permission made, changed or dropped).  Whether it did is decided later, by comparing the shape with the
# rebuilt old state; this only decides whether anybody looks.  Left out: the tables that hold statistics and large
# objects, which change all day without any change of shape (pg_statistic and its side table, pg_statistic_ext_data
# and its side table, pg_largeobject, pg_largeobject_metadata).
NOT_SHAPE_FN = (2619, 2840, 3429, 3430, 2613, 2995)
NOT_SHAPE = ("pg_catalog.pg_statistic", "pg_catalog.pg_statistic_ext_data", "pg_catalog.pg_largeobject",
             "pg_catalog.pg_largeobject_metadata")
_CAUGHT = {}     # "lsn": how far our copy of the log was known to reach, the last time we waited for it
FIRST_USER_OID = 16384
LOCK_WAIT = 10.0    # seconds a go-back waits for tables another program holds; then it refuses, with nothing changed


TOOL_SAID = " What that program said: "    # after this, another program's own words (the caller may cut here)


class PgTrashError(Exception):
    """An error whose message is already plain words for a person."""


# ----------------------------------------------------------------------------- helpers

def _bindir():
    cands = sorted(glob.glob("/usr/lib/postgresql/*/bin"), key=lambda p: int(p.split("/")[4]) if p.split("/")[4].isdigit() else 0)
    if not cands:
        raise PgTrashError("PostgreSQL programs were not found under /usr/lib/postgresql. Install the postgresql package first.")
    return cands[-1]


def _env():
    e = dict(os.environ)
    e["PATH"] = _bindir() + ":" + e.get("PATH", "/usr/bin:/bin")
    e["LC_ALL"] = "C"
    return e


def _as_pg(argv):
    if os.geteuid() == 0:
        return ["runuser", "-u", "postgres", "--"] + argv
    return argv


def run(argv, input=None, check=True, what=None, timeout=None):
    """Run a command as the postgres user. Returns CompletedProcess (text)."""
    try:
        p = subprocess.run(_as_pg(argv), input=input, capture_output=True, text=True, cwd="/", env=_env(), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PgTrashError("%s took too long and was stopped." % (what or argv[0]))
    except FileNotFoundError as e:
        raise PgTrashError("A needed program is missing (%s)." % e.filename)
    if check and p.returncode != 0:
        raise PgTrashError("%s failed.%s%s" % (what or argv[0], TOOL_SAID, (p.stderr or p.stdout).strip()[-600:] or "no details"))
    return p


def sh(argv, check=True, what=None):
    """Run a command as the current user (root)."""
    p = subprocess.run(argv, capture_output=True, text=True, cwd="/", env=_env())
    if check and p.returncode != 0:
        raise PgTrashError("%s failed.%s%s" % (what or argv[0], TOOL_SAID, (p.stderr or p.stdout).strip()[-600:]))
    return p


def _dbarg(name):
    """A database's name, written so the PostgreSQL programs take it as a name for certain.  Their -d reads a value
    that holds an equals sign, or starts like a web address, as connection settings (the examiner's R37: a database
    may be called shop=test).  Written as a setting itself, any name is a name."""
    return "dbname='%s'" % name.replace("\\", "\\\\").replace("'", "\\'")


def psql(sql, db="postgres", host=None, port=None, what="a database query", fs="|"):
    argv = ["psql", "-X", "-At", "-F", fs, "-v", "ON_ERROR_STOP=1", "-d", _dbarg(db)]
    if host:
        argv += ["-h", host]
    if port:
        argv += ["-p", str(port)]
    argv += ["-c", sql]
    return run(argv, what="%s in database %s" % (what, db)).stdout.strip("\n")


def _count_lines(path):
    """Rows in a file written by COPY in text form: one line each."""
    n = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            n += chunk.count(b"\n")
    return n


def _chown_pg(path):
    if os.geteuid() == 0:
        shutil.chown(path, "postgres", "postgres")


def _load_cmd(saved, dbname=None, qn=None):
    """The command a person types to see again a copy that a go-back saved aside: the steps that put it back.
    It works as it stands and changes nothing of theirs: it makes a table (or a database) beside the one that
    was put back and loads the copy into that.  With a table's name it is the copy of that table's rows;
    without, a whole database."""
    stamp = re.sub(r"[^0-9]", "", os.path.basename(saved).rsplit(".", 1)[0].rsplit("-", 1)[-1]) or str(int(time.time()))
    if qn is not None:
        # a plain name is written plainly; any other name is written so that a shell and psql take it as a name
        d = dbname if re.fullmatch(r"[A-Za-z0-9_]+", dbname or "") else _dbarg(dbname)
        if d is not dbname:
            # between double quotes when nothing in it means anything to a shell there: easier to read and retype
            d = '"%s"' % d if re.fullmatch(r"[A-Za-z0-9_@%+=:,./' -]*", d) else shlex.quote(d)
        side = ("sk_%s_%s" % (stamp, re.sub(r"[^a-z0-9]+", "_", qn.lower()).strip("_")))[:60]
        return "sudo -u postgres psql -v ON_ERROR_STOP=1 -d %s -c %s -c %s" % (
            d, shlex.quote("create table %s (like %s)" % (side, qn)), shlex.quote("\\copy %s from %s" % (side, saved)))
    side = "sk_was_%s" % stamp
    return "sudo -u postgres createdb %s && sudo -u postgres pg_restore -d %s %s" % (side, side, shlex.quote(saved))


def _save_how(saved, cmd):
    """Write the loading command next to the copy (FILE.how), so that it outlives the reply that named it."""
    try:
        with open(saved + ".how", "w", encoding="utf-8") as f:
            f.write(cmd + "\n")
        _chown_pg(saved + ".how")
    except OSError:
        pass                      # a full disk: the reply still names the command


def _mkdir_pg(path, mode=0o700):
    os.makedirs(path, exist_ok=True)
    _chown_pg(path)
    os.chmod(path, mode)


def _dir_bytes(path):
    total = 0
    for dp, _dn, fns in os.walk(path):
        for f in fns:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, obj):
    tmp = path + ".new"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    _chown_pg(tmp)
    os.replace(tmp, path)


def _lsn(s):
    hi, lo = s.split("/")
    return (int(hi, 16) << 32) | int(lo, 16)


def _server_up():
    p = run(["psql", "-X", "-At", "-d", "postgres", "-c", "select 1"], check=False)
    return p.returncode == 0


def _unit_active():
    return sh(["systemctl", "is-active", UNIT], check=False).stdout.strip() == "active"


# ----------------------------------------------------------------------------- name map

def refresh_names():
    """Remember filenode -> table name for every database, so a table dropped later can still be named.
    Returns the map (None when the live server is not answering).  Counters (sequences) are in it too."""
    if not _server_up():
        return None
    names = _load(NAMES, {"dbs": {}, "rels": {}})
    unl = {}     # database name -> its tables that keep no change log (UNLOGGED), as of now
    for line in psql("select oid, datname from pg_database where datallowconn").splitlines():
        oid, name = line.split("|", 1)
        names["dbs"][oid] = name
        try:
            rows = psql("select pg_relation_filenode(c.oid), format('%I.%I', n.nspname, c.relname), c.relkind, c.relpersistence "
                        "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                        "where pg_relation_filenode(c.oid) is not null and c.relkind in ('r','i','t','m','p','S')", db=name).splitlines()
        except PgTrashError:
            continue
        d = names["rels"].setdefault(oid, {})
        for r in rows:
            fn, qn, kind, pers = r.split("|")
            d[fn] = qn + "|" + kind
            if pers == "u" and kind == "r" and name not in ("template0", "template1"):
                unl.setdefault(name, []).append(qn)
    names["unlogged"] = {k: sorted(v) for k, v in unl.items()}
    try:
        _save(NAMES, names)
    except OSError:
        pass        # no room to write it down (a full disk): this reading still has the map, and that is all it needs
    return names


def _note_dbs():
    """Keep the list of database names fresh (one short question to the live server).  A go-back that finds the
    whole server removed can then still say which databases went with it."""
    now = {}
    for line in psql("select oid, datname from pg_database where datallowconn").splitlines():
        oid, name = line.split("|", 1)
        now[oid] = name
    names = _load(NAMES, {"dbs": {}, "rels": {}})
    known = names.setdefault("dbs", {})
    if all(known.get(k) == v for k, v in now.items()):
        return
    known.update(now)
    _save(NAMES, names)


# ----------------------------------------------------------------------------- what is held, and for how long
#
# The trash can holds base copies ("gens": one is taken at setup, a fresh one once per keep time) and one unbroken
# copy of the change log.  A moment can be rebuilt from the newest base copy finished before it.  What no moment
# inside the keep time needs is let go by tend(), which the service runs about once a minute.
#
# The copier holds a slot on the live server so that the server keeps every change until we have it.  That hold
# must never fill the live server's disk: when the copier cannot write (the store's disk is full) or is not
# running, and the server has kept more than a ceiling for us, tend() lets go of the slot (_let_go).  From then
# until the copy starts over (a "gap") database changes are not copied.  What was copied before the gap is set
# aside whole (a folder "before-<time>" beside "main") and still serves a go-back to a moment before the gap;
# such a go-back says that what happened in the gap was not seen, and does not exit 0.

def _use(folder):
    """Read base copies, log copy and name map from this folder (a copy set aside when a gap ended)."""
    global GEN, BASE, WAL, NAMES
    GEN, BASE, WAL, NAMES = folder, folder + "/base", folder + "/wal", folder + "/relnames.json"


class _Lock:
    """Readers (list, undo) share it; tend() takes it alone, and only without waiting, around the moments it
    removes or moves what a reader may be reading.  The lock is on the folder itself: nothing is written, so it
    works on a full disk."""

    def __init__(self, alone=False, wait=True):
        self.alone, self.wait, self.fd, self.ok = alone, wait, -1, False

    def __enter__(self):
        try:
            self.fd = os.open(MAIN, os.O_RDONLY)
            fcntl.flock(self.fd, (fcntl.LOCK_EX if self.alone else fcntl.LOCK_SH) | (0 if self.wait else fcntl.LOCK_NB))
            self.ok = True
        except OSError:
            self.ok = False
        return self

    def __exit__(self, *a):
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
        return False


def _label_seg(d):
    """The first log file a base copy needs (it is written in the copy's own label)."""
    try:
        with open(d + "/backup_label") as f:
            m = re.search(r"START WAL LOCATION: \S+ \(file ([0-9A-F]{24})\)", f.read())
    except OSError:
        return None
    return m.group(1) if m else None


def _gens(meta=None, root=None):
    """The base copies held in a folder, oldest first.  dir: its folder; t0, t1: when taking it began and ended;
    open: since when the oldest transaction then running had been open (0: not known); seg: the first log file
    it needs."""
    root = root or GEN
    if meta is None:
        meta = _load(root + "/meta.json", {})
    gens = [dict(g) for g in meta.get("gens") or [] if os.path.exists("%s/%s/PG_VERSION" % (root, g.get("dir")))]
    if not any(g["dir"] == "base" for g in gens) and os.path.exists(root + "/base/PG_VERSION"):
        t = float(meta.get("base_taken_epoch") or 0)       # taken before base copies were counted
        gens.append({"dir": "base", "t0": t, "t1": t, "open": 0, "seg": _label_seg(root + "/base")})
    return sorted(gens, key=lambda g: g["t1"])


def _pick_base(te):
    """The newest base copy finished before the moment te (seconds; None: the oldest held).  Returns its entry."""
    gens = _gens()
    if not gens:
        return {"dir": "base", "seg": None}
    ok = [g for g in gens if te is not None and g["t1"] < te - 1]
    return ok[-1] if ok else gens[0]


def _take_base(meta):
    """A fresh base copy beside those held.  Its entry goes into meta (the caller saves) and is returned."""
    name = "base" if not os.path.exists(MAIN + "/base") else "base-%d" % int(time.time())
    dest = MAIN + "/" + name
    tmp = dest + ".partial-dir"
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    t0 = time.time()
    try:
        # A transaction open now may have changed rows before this copy's first log file.  Its early records
        # must stay readable for as long as this copy is the oldest, or a list would count too few of its rows.
        opened = float(psql("select coalesce(extract(epoch from least("
                            "(select min(xact_start) from pg_stat_activity where backend_xid is not null), "
                            "(select min(prepared) from pg_prepared_xacts))), 0)") or 0)
    except (PgTrashError, ValueError):
        opened = 0.0
    run(["pg_basebackup", "-D", tmp, "-X", "stream", "-c", "fast", "-h", SOCKDIR, "-U", "postgres"],
        what="Taking the base backup", timeout=3600)
    os.rename(tmp, dest)
    os.chmod(dest, 0o700)
    g = {"dir": name, "t0": t0, "t1": time.time(), "open": min(t0, opened) if opened else t0, "seg": _label_seg(dest)}
    meta["gens"] = [x for x in _gens(meta, MAIN) if x["dir"] != name] + [g]
    return g


def _slot_there():
    return psql("select count(*) from pg_replication_slots where slot_name = '%s'" % SLOT).strip() not in ("", "0")


def _no_log_in(path):
    """A log file the copier made on a full disk and could not write to holds no record (it is made again every
    few seconds while the disk stays full)."""
    try:
        return path.endswith(".partial") and os.path.getsize(path) < 8192
    except OSError:
        return True


def _newest_log_time():
    """When our copy of the change log was last written to.  Only files of full size count: a file the copier
    could not fill on a full disk is newer than the last change it really copied."""
    seen = []
    try:
        for f in os.listdir(WAL):
            if _SEG.match(f):
                st = os.stat(WAL + "/" + f)
                seen.append((st.st_size, st.st_mtime))
    except OSError:
        pass
    full = max([n for n, _ in seen] or [0])
    return max([t for n, t in seen if n == full and n >= 8192] or [0.0])


def _clock(t, sec=False):
    return time.strftime("%H:%M:%S on %d %b" if sec else "%H:%M on %d %b", time.localtime(t)) if t else "an unknown time"


def _two_clocks(a, b):
    """Two moments in words, with seconds when both fall in the same minute."""
    sec = bool(a and b and int(a) // 60 == int(b) // 60)
    return _clock(a, sec), _clock(b, sec)


def _own_touch():
    """Say, where our own service looks, that the stop or start of the copier that follows is the
    housekeeping's and not somebody's change (adapters._sd_pass).  /run is memory: it works on a full disk."""
    try:
        with open(OWN_TOUCH, "w"):
            pass
    except OSError:
        pass


def _hb(n):
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" if unit == "bytes" else "%.1f %s") % (n, unit)
        n /= 1024


def _gap_now(meta=None):
    """{"from", "why"} while the live server's changes are not being copied; None while they are."""
    if meta is None:
        meta = _load(META, {})
    if meta.get("gap"):
        return meta["gap"]
    try:
        # Nothing written down, and the slot is gone (a full disk kept _let_go from writing, or somebody dropped
        # the slot by hand): the copy has a hole from where it ends, whatever the reason.
        if _gens(meta, MAIN) and _server_up() and not _slot_there():
            g = _load(RUN_GAP, None)
            if isinstance(g, dict) and g.get("why"):
                return g
            return {"from": _newest_log_time(), "why": "its hold on the live database server's change log was gone"}
    except (PgTrashError, OSError):
        pass
    return None


def _gap_span(gap):
    return ("between %s and %s" % _two_clocks(gap.get("from"), gap["until"])) if gap.get("until") \
        else "after %s" % _clock(gap.get("from"))


def _gap_pub(gap):
    return {"from": gap.get("from"), "until": gap.get("until"), "why": gap.get("why"),
            "say": "changes made to databases %s were not recorded (%s), so they were not looked at and only "
                   "what was recorded before then could be put back" % (_gap_span(gap), gap.get("why"))}


def _let_go(meta, why):
    """Stop holding the live server's change log: stop the copier and drop our slot.  A gap starts here."""
    frm = _newest_log_time()
    # stop, never disable: disabling removes a file under /etc, which our own service would write down as
    # somebody's change, and a later go-back would put it back.  tend() keeps it stopped while the gap lasts.
    _own_touch()
    subprocess.run(["systemctl", "stop", UNIT], capture_output=True, text=True, cwd="/", timeout=90)
    for _ in range(10):
        try:
            if not _slot_there():
                break
            psql("select pg_terminate_backend(active_pid) from pg_replication_slots "
                 "where slot_name = '%s' and active_pid is not null" % SLOT)
            psql("select pg_drop_replication_slot('%s')" % SLOT)
            break
        except PgTrashError:
            time.sleep(1)
    meta["gap"] = {"from": frm, "at": time.time(), "why": why}
    try:
        with open(RUN_GAP, "w") as f:
            json.dump(meta["gap"], f)
    except OSError:
        pass
    try:
        _save(META, meta)
    except OSError:
        pass        # no room to write it down: the missing slot says the same, and RUN_GAP says why (_gap_now)


def _set_aside(meta, gap):
    """The copy held ends where the copying stopped.  Move it aside whole, so that the new copy starts clean and
    the old one still serves a go-back to a moment before the gap."""
    name = "before-%d" % int(time.time())
    old = ROOT + "/" + name
    gens = _gens(meta, MAIN)
    _mkdir_pg(old)
    for f in os.listdir(MAIN):
        if f in ("wal", "relnames.json") or f.startswith("base"):
            os.rename(MAIN + "/" + f, old + "/" + f)
    _save(old + "/meta.json", {"gens": gens, "gap": gap})
    _mkdir_pg(WAL)
    meta["gens"] = []
    meta.pop("base_taken_epoch", None)
    meta.pop("gap", None)
    try:
        os.remove(RUN_GAP)
    except OSError:
        pass
    meta.setdefault("before", []).append({"dir": name, "from": gap.get("from"), "why": gap.get("why"), "until": None})
    _save(META, meta)


def _room(path):
    """(free bytes, what must stay free) on the disk that holds path."""
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize, max(st.f_blocks * st.f_frsize * 0.05, 64 << 20)


def _live_bytes():
    return int(psql("select coalesce(sum(pg_database_size(oid)), 0)::bigint from pg_database") or 0)


def _prune(meta, horizon, did):
    """Let go of what no moment after `horizon` needs: base copies older than the newest one finished before it,
    the log before that one, copies set aside for a time before it, files a go-back saved before it, and
    folders a killed go-back left behind."""
    if meta.get("mended"):
        meta["mended"] = [m for m in meta["mended"] if m.get("t", 0) > horizon]
    gens = _gens(meta, MAIN)
    old = [g for g in gens if 0 < g["t1"] <= horizon]
    if old:
        kf = old[-1]
        for g in gens:
            if g["t1"] < kf["t1"]:
                shutil.rmtree(MAIN + "/" + g["dir"], ignore_errors=True)
                did.append("let go of the base copy of %s" % _clock(g["t1"]))
        meta["gens"] = [g for g in gens if g["t1"] >= kf["t1"]]
        n = size = 0
        if kf.get("seg") and kf.get("open"):
            for f in os.listdir(WAL):
                m = _SEG.match(f)
                if not m or m.group(1)[:8] != kf["seg"][:8] or m.group(1) >= kf["seg"]:
                    continue
                p = WAL + "/" + f
                try:
                    st = os.stat(p)
                    if st.st_mtime < kf["open"] - 60:       # nothing in it belongs to a transaction still open then
                        os.unlink(p)
                        n, size = n + 1, size + st.st_size
                except OSError:
                    pass
        if n:
            did.append("let go of %d file%s of the change log copy (%s), older than the keep time needs"
                       % (n, "" if n == 1 else "s", _hb(size)))
    known = set()
    for b in list(meta.get("before") or []):
        d = ROOT + "/" + b["dir"]
        if (b.get("from") or 0) <= horizon or not os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            meta["before"].remove(b)
            did.append("let go of the database copy set aside on %s" % _clock(b.get("from")))
        else:
            known.add(b["dir"])
    try:
        for f in os.listdir(ROOT):
            if f.startswith("before-") and f not in known and f[7:].isdigit() and int(f[7:]) <= horizon:
                shutil.rmtree(ROOT + "/" + f, ignore_errors=True)
        for f in os.listdir(SAVED):
            p = SAVED + "/" + f
            mt = os.lstat(p).st_mtime
            if mt <= horizon:
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.unlink(p)
                did.append("let go of %s, saved by a go-back at %s" % (f, _clock(mt)))
        for d in glob.glob(MAIN + "/base*.partial-dir"):
            if time.time() - os.lstat(d).st_mtime > 7200:          # a base copy that was cut off (the service was stopped)
                shutil.rmtree(d, ignore_errors=True)
        for d in glob.glob(MAIN + "/tmp-*"):
            pid = d.rsplit("-", 1)[-1]
            if pid.isdigit() and not os.path.exists("/proc/" + pid) and time.time() - os.lstat(d).st_mtime > 60:
                _clear_tmp(d)
                did.append("stopped the temporary server a stopped go-back left behind and cleared its folder")
    except OSError:
        pass


def held_view(meta=None):
    """What the trash can holds, for `sk space`."""
    if meta is None:
        meta = _load(META, {})
    out = {"base_bytes": sum(_dir_bytes(MAIN + "/" + g["dir"]) for g in _gens(meta, MAIN)), "log_bytes": _dir_bytes(WAL),
           "saved_bytes": _dir_bytes(SAVED), "aside_bytes": 0, "saved": []}
    for b in meta.get("before") or []:
        out["aside_bytes"] += _dir_bytes(ROOT + "/" + b["dir"])
    try:
        for f in sorted(os.listdir(SAVED)):
            if f.endswith(".how"):
                continue              # the loading command of the copy beside it: shown with that copy
            how = None
            try:
                with open(SAVED + "/" + f + ".how", encoding="utf-8") as h:
                    how = h.read().strip() or None
            except OSError:
                pass
            out["saved"].append({"path": SAVED + "/" + f, "bytes": _dir_bytes(SAVED + "/" + f) if os.path.isdir(SAVED + "/" + f)
                                 else os.path.getsize(SAVED + "/" + f), "t": os.path.getmtime(SAVED + "/" + f), "how": how})
    except OSError:
        pass
    gens = _gens(meta, MAIN)
    out["mended"] = meta.get("mended") or []
    out["since"] = gens[0]["t1"] if gens else None
    return out


def _db_there(name, adm):
    return psql("select count(*) from pg_database where datname = %s" % _q(name), db=adm) == "1"


def _rename_db(old, new, adm):
    """Give a database another name; programs connected to it are disconnected first."""
    qo = _qi(old)
    psql("alter database %s allow_connections false" % qo, db=adm)
    try:
        for _try in range(50):
            psql("select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()"
                 % _q(old), db=adm)
            if psql("select count(*) from pg_stat_activity where datname = %s" % _q(old), db=adm) == "0":
                break
            time.sleep(0.1)
        psql("alter database %s rename to %s" % (qo, _qi(new)), db=adm)
    except PgTrashError:
        run(["psql", "-X", "-q", "-d", adm, "-c", "alter database %s allow_connections true" % qo], check=False)
        raise
    psql("alter database %s allow_connections true" % _qi(new), db=adm)


def _note_putback(mark):
    _save(PUTBACK, mark)


def _forget_putback():
    try:
        os.remove(PUTBACK)
    except OSError:
        pass


def _clear_tmp(d):
    """The folder of a go-back's temporary server, after that go-back is gone: stop the server if it still runs
    (by its own folder, never by name), then remove the folder."""
    if os.path.exists(d + "/data/postmaster.pid"):
        run(["pg_ctl", "-D", d + "/data", "-m", "immediate", "-w", "stop"], check=False, timeout=120)
    shutil.rmtree(d, ignore_errors=True)


def _mend_putback(meta, did):
    """A go-back that was putting a database back whole and was stopped half-way (it was killed, the machine went
    down) left its steps in PUTBACK.  Give the user's database its name back and say what was found.  Nothing is
    dropped here: whatever stands under the name meanwhile is given another name and named.  The caller holds the
    folder's lock alone, so no go-back is running.  Returns None, or why it could not be finished yet."""
    m = _load(PUTBACK, None)
    if m is None:
        return None
    if not isinstance(m, dict) or not m.get("db"):
        _forget_putback()
        return None
    db, was, made = str(m["db"]), m.get("was"), m.get("step") == "made"
    adm = "template1" if db == "postgres" else "postgres"
    qd = _qi(db)
    line = None
    try:
        here = _db_there(db, adm)
        if was and _db_there(was, adm):
            qw = _qi(was)
            if made and here:
                line = ("A go-back that put database %s back whole was stopped just before its end. The database is back "
                        "as it was at that moment; a counter in it may be up to 32 ahead. How it was just before that "
                        "go-back is still there as database %s. Drop that one when you no longer need it: DROP DATABASE %s"
                        % (db, was, qw))
            else:
                half = None
                if here:
                    half = "%s__sk_half_%d" % (db[:40], int(time.time()))
                    _rename_db(db, half, adm)
                psql("alter database %s rename to %s" % (qw, qd), db=adm)
                psql("alter database %s allow_connections true" % qd, db=adm)
                # The copy of "how it was just now" that the stopped go-back was writing: the database itself is
                # back under its name as it was just then, and the file may be cut short.  It is ours; it goes.
                if str(m.get("ts") or "").isdigit():
                    cut = "%s/%s-whole-%d.dump" % (SAVED, re.sub(r"[^A-Za-z0-9_.-]", "_", db), int(m["ts"]))
                    for p_ in (cut, cut + ".how"):
                        try:
                            os.remove(p_)
                        except OSError:
                            pass
                line = ("A go-back that was putting database %s back whole was stopped half-way (it was killed, or the "
                        "machine went down). The database has its own name again and is as it was just before that "
                        "go-back: nothing of the go-back was done to it. Run the go-back again if you still want it."
                        % db)
                if half:
                    line += (" What stood under the name meanwhile, half made, is now called %s. Drop it when you no "
                             "longer need it: DROP DATABASE %s" % (half, _qi(half)))
        elif was:
            if here:
                psql("alter database %s allow_connections true" % qd, db=adm)
                if not made:
                    line = ("A go-back that was about to put database %s back whole was stopped before it changed "
                            "anything. The database is as it was, and programs can connect to it." % db)
            else:
                line = ("A go-back that was putting database %s back whole was stopped half-way, and neither %s nor %s "
                        "(how it was just before) is there now. Nothing was done about it. If `sk space` lists a file "
                        "saved for it, pg_restore loads that file." % (db, db, was))
        elif not made:
            line = ("A go-back that was making the dropped database %s again was stopped half-way. %s Run the go-back "
                    "again." % (db, "What is under that name now may be incomplete." if here else "Nothing was made."))
    except PgTrashError as e:
        return ("After a go-back that was stopped half-way, database %s could not be given its name back yet (%s). "
                "Try again with: sudo sk back --finish.%s"
                % (db, str(e)[-200:], (" By hand: ALTER DATABASE %s RENAME TO %s" % (_qi(was), qd)) if was else ""))
    # the stopped go-back's temporary server may still be running, with a full copy of the base beside it
    pid = str(m.get("pid") or "")
    if pid.isdigit() and not os.path.exists("/proc/" + pid) and os.path.isdir("%s/tmp-%s" % (MAIN, pid)):
        try:
            _clear_tmp("%s/tmp-%s" % (MAIN, pid))
        except (PgTrashError, OSError):
            pass                  # the housekeeping tries again
    _forget_putback()
    if line:
        meta.setdefault("mended", []).append({"t": time.time(), "text": line})
        did.append(line)
    return None


def _proc_start(pid):
    """When process `pid` started (field 22 of /proc/<pid>/stat, clock ticks since boot), or None.  A pid can be
    given to a later program once its first one ends; the start time tells the two apart."""
    try:
        with open("/proc/%s/stat" % pid, "rb") as f:
            s = f.read()
        return int(s[s.rindex(b")") + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _putback_waiting():
    """What `sk status` says of a go-back that was stopped half-way while it put a database back whole (its steps are
    still in PUTBACK), or None.  It only reads: nothing is renamed, opened or closed here.  W50 (28 Nov): the
    housekeeping used to finish such a go-back by itself within a minute, renaming databases and cutting off the
    programs connected to them, with nobody having asked; now it says one waits, and only `sudo sk back --finish`
    (finish() below) or the next go-back finishes it.  None too while the go-back that wrote the steps still runs."""
    m = _load(PUTBACK, None)
    if not isinstance(m, dict) or not m.get("db"):
        return None
    pid = str(m.get("pid") or "")
    start = m.get("start")
    # the same program only if it started when the steps' writer did: a later program given the same pid (even
    # another pgtrash) must not hide a go-back that was stopped half-way
    if pid.isdigit() and int(pid) != os.getpid() and (start is None or _proc_start(pid) == start):
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                if b"pgtrash" in f.read():
                    return None               # that go-back is still at work
        except OSError:
            pass
    db, was = str(m["db"]), m.get("was")
    if m.get("step") == "made":
        first = ("A go-back that put database %s back whole was stopped just before its end. The database is back as it "
                 "was at that moment%s." % (db, "; how it was just before that go-back is still beside it as database "
                                            "%s" % was if was else ""))
    else:
        first = ("A go-back that was putting database %s back whole was stopped half-way (it was killed, or the machine "
                 "went down), so %s may be missing or half made, and programs may not be able to connect to it."
                 % (db, db))
    return first + (" Nothing more is done about it until you ask. To finish it: sudo sk back --finish (it gives the "
                    "database its own name again and says what it found). The next go-back over a time does the same "
                    "first.")


def finish():
    """`sudo sk back --finish`: finish, on the person's word, a go-back that was stopped half-way while it put a
    database back whole (_mend_putback).  -> {"did": [what was found and done], "had": whether one was waiting}."""
    if os.geteuid() != 0:
        raise PgTrashError("This needs to be run as root.")
    if _load(PUTBACK, None) is None:
        return {"did": [], "had": False}
    if not _server_up():
        raise PgTrashError("The database server is not answering, so the go-back that was stopped half-way could not be "
                           "finished. Start the server, then run this again: sudo sk back --finish")
    with _Lock(alone=True, wait=False) as lk:
        if not lk.ok:
            raise PgTrashError("A go-back of the databases is running right now. Run this again when it has ended: "
                               "sudo sk back --finish")
        meta = _load(META, {})
        did = []
        stuck = _mend_putback(meta, did)
        if stuck:
            raise PgTrashError(stuck)
        try:
            _save(META, meta)
        except OSError:
            pass
    return {"did": did, "had": True}


def tend(keep_hours=24.0, hold_max=None):
    """Housekeeping, run by the service about once a minute.  Returns what was done and how things stand."""
    if os.geteuid() != 0:
        raise PgTrashError("This needs to be run as root.")
    did = []
    out = {"did": did, "state": "ok"}
    meta = _load(META, {})
    keep_s = max(60.0, float(keep_hours) * 3600)
    # A fresh base copy reads the whole cluster and writes it again: never more often than once an hour, however
    # short the keep time (the examiner's E4: with a keep time of two minutes one was taken every two minutes,
    # which on a real database is a defect).  So with a keep time under an hour a database change stays for up
    # to an hour more than the keep time; `sk keep` and `sk status` say so.
    renew_s = max(RENEW_FLOOR, keep_s)
    up = _server_up()
    if up:
        try:
            _note_dbs()
        except (PgTrashError, OSError, ValueError):
            pass
    gap = (_gap_now(meta) if up else meta.get("gap")) or None
    if gap is not None and not meta.get("gap"):
        meta["gap"] = gap           # known only from the missing slot so far: written down at the end, if there is room
    ust = ""        # the copier unit's state, in systemd's word
    try:
        # 0. the copier runs exactly when there is something for it to copy from
        ust = sh(["systemctl", "is-active", UNIT], check=False).stdout.strip()
        if gap is not None and ust in ("active", "activating"):
            # in a gap it has no slot to read from; a go-back or a restart of the machine may have started it
            _own_touch()
            subprocess.run(["systemctl", "stop", UNIT], capture_output=True, text=True, cwd="/", timeout=90)
        elif gap is None and up and ust in ("inactive", "failed") and _gens(meta, MAIN) and _slot_there():
            _own_touch()
            subprocess.run(["systemctl", "start", UNIT], capture_output=True, text=True, cwd="/", timeout=90)
            did.append("started the copier of database changes again: it was not running")
    except (PgTrashError, OSError, subprocess.SubprocessError):
        pass
    if up and gap is None:
        # 1. our hold on the live server's log must never fill that server's disk
        line = psql("select coalesce(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn), 0)::bigint || E'\\x1f' || "
                    "current_setting('data_directory') from pg_replication_slots where slot_name = '%s'" % SLOT)
        if line:
            held, datadir = line.split(SEP, 1)
            held = int(held)
            st = os.statvfs(os.path.join(datadir, "pg_wal"))
            free = st.f_bavail * st.f_frsize
            limit = hold_max if hold_max is not None else max(HOLD_FLOOR, min(HOLD_MAX, (free + held) // 4))
            out["held_by_server"] = held
            if held > limit:
                why = ("the live database server had kept %s of its own change log for ScriptKitty, whose copier %s"
                       % (_hb(held), "could not keep up or could not write" if ust in ("active", "activating") else "was not running"))
                # ("activating": it starts, fails and is started again every few seconds, which is what a copier
                # that cannot write to a full disk does)
                _let_go(meta, why)
                gap = meta.get("gap")
                did.append("stopped copying database changes, so that the live server's disk does not fill: " + why)
    if (gap is not None or not _gens(meta, MAIN)) and up:
        # 2. start over when there is room for a fresh base copy (also when a start-over stopped half-way and no
        #    base copy is held at all)
        need = _live_bytes() * 1.1 + (32 << 20)
        free, reserve = _room(ROOT)
        if free - need >= reserve:
            with _Lock(alone=True, wait=False) as lk:
                if lk.ok:
                    setup()
                    meta = _load(META, {})
                    gap = None
                    did.append("started a new copy of the databases; changes are copied again from now")
        else:
            out["needs_bytes"] = int(need + reserve)
    if gap is None and up:
        # 3. a fresh base copy once per keep time (and at most once an hour), so that the old one and the log
        #    before it can be let go
        gens = _gens(meta, MAIN)
        if gens and time.time() - gens[-1]["t1"] >= renew_s:
            need = _live_bytes() * 1.1 + (32 << 20)
            free, reserve = _room(ROOT)
            if free - need >= reserve:
                _take_base(meta)
                _save(META, meta)
                did.append("took a fresh base copy of the databases")
            else:
                out["cannot_renew_bytes"] = int(need + reserve)
    # 4. let go of what no moment inside the keep time needs
    with _Lock(alone=True, wait=False) as lk:
        if lk.ok:
            _prune(meta, time.time() - keep_s, did)
            try:
                _save(META, meta)
            except OSError:
                pass
    # 5. a go-back stopped half-way is said, never finished here (W50): `sudo sk back --finish` finishes it
    waiting = _putback_waiting()
    if waiting:
        out["putback_stuck"] = waiting
    if gap is not None:
        out["state"] = "gap"
        out["gap"] = dict(_gap_pub(gap), needs_bytes=out.get("needs_bytes"))
    out["held"] = held_view(meta)
    return out


# ----------------------------------------------------------------------------- setup

UNIT_TEXT = """[Unit]
Description=ScriptKitty: keep a copy of every PostgreSQL change (pg_receivewal)
After=postgresql.service

[Service]
User=postgres
ExecStart=%(bin)s/pg_receivewal -D %(wal)s -S %(slot)s --synchronous -h %(sock)s -U postgres
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
"""


def setup():
    """One-time (and safe to repeat) setup. Returns a dict with what was found and what it cost."""
    t0 = time.time()
    out = {"ok": False, "checks": {}, "notes": []}
    if os.geteuid() != 0:
        raise PgTrashError("Setup needs to be run as root (it installs a background service).")
    if not _server_up():
        raise PgTrashError("PostgreSQL is not answering on its local socket. Start it (systemctl start postgresql) and run setup again.")
    ver = psql("show server_version")
    checks = {k: psql("show " + k) for k in ("wal_level", "max_wal_senders", "max_replication_slots")}
    checks["server_version"] = ver
    out["checks"] = checks
    if checks["wal_level"] not in ("replica", "logical"):
        raise PgTrashError("The server keeps too little detail in its change log (wal_level=%s). It needs 'replica' or 'logical', "
                           "which means a configuration change and a restart. Nothing was changed." % checks["wal_level"])
    if int(checks["max_wal_senders"]) < 2 or int(checks["max_replication_slots"]) < 1:
        raise PgTrashError("The server allows too few replication connections (max_wal_senders=%s, max_replication_slots=%s). "
                           "It needs at least 2 and 1. Nothing was changed." % (checks["max_wal_senders"], checks["max_replication_slots"]))

    # directories: /var/lib/scriptkitty must be enterable by postgres
    os.makedirs("/var/lib/scriptkitty", exist_ok=True)
    mode = os.stat("/var/lib/scriptkitty").st_mode
    if not mode & 0o001:
        os.chmod("/var/lib/scriptkitty", mode | 0o001)
        out["notes"].append("Added 'enter' permission for everyone on /var/lib/scriptkitty so the postgres user can reach its own folder.")
    for d in (ROOT, MAIN, WAL, SAVED):
        _mkdir_pg(d)
    meta = _load(META, {})
    gap = _gap_now(meta)
    if gap is not None:
        # the copy we hold ends in a hole: it goes aside before the copier starts again (see the block above)
        _set_aside(meta, gap)
        out["notes"].append("The copy of the databases was started over; the one held until now was set aside.")

    # replication slot, so the server keeps every change until we have it
    run(["pg_receivewal", "-D", WAL, "-S", SLOT, "--create-slot", "--if-not-exists", "-h", SOCKDIR, "-U", "postgres"],
        what="Creating the replication slot (does the local 'replication' line in pg_hba.conf exist?)")

    # background service
    unit = UNIT_TEXT % {"bin": _bindir(), "wal": WAL, "slot": SLOT, "sock": SOCKDIR}
    try:
        old = open(UNIT_PATH).read()
    except OSError:
        old = None
    if old != unit:
        with open(UNIT_PATH, "w") as f:
            f.write(unit)
        sh(["systemctl", "daemon-reload"])
    sh(["systemctl", "enable", "--now", UNIT], what="Starting the background copier")
    if not _unit_active():
        sh(["systemctl", "restart", UNIT], check=False)

    # wait until the copier is connected and has flushed something
    deadline = time.time() + 40
    while time.time() < deadline:
        if psql("select count(*) from pg_stat_replication where application_name = 'pg_receivewal'") != "0":
            break
        time.sleep(1)
    else:
        raise PgTrashError("The background copier did not connect to the server within 40 seconds. "
                           "See: journalctl -u %s -n 30" % UNIT)

    # base backup: only once; it must exist BEFORE any damage
    meta = _load(META, {})
    have_base = bool(_gens(meta, MAIN))
    if have_base:
        out["notes"].append("A base backup already exists; it was kept (the service takes a fresh one once per keep time).")
    else:
        if os.path.exists(BASE):
            shutil.rmtree(BASE)  # leftover of an interrupted attempt, our own folder
        g = _take_base(meta)
        for b in meta.get("before") or []:
            if b.get("until") is None:
                b["until"] = g["t1"]            # the gap ends where the new copy becomes usable
    refresh_names()
    if not have_base:
        meta["base_taken_epoch"] = time.time()
        meta["server_version"] = ver
    meta["slot"] = SLOT
    meta["last_setup_epoch"] = time.time()
    _save(META, meta)
    out["ok"] = True
    out["seconds"] = round(time.time() - t0, 1)
    out["bytes_base"] = sum(_dir_bytes(MAIN + "/" + g["dir"]) for g in _gens(meta, MAIN))
    out["bytes_wal"] = _dir_bytes(WAL)
    out["base_was_new"] = not have_base
    return out


# ----------------------------------------------------------------------------- reading the copied change log

_SEG = re.compile(r"^([0-9A-F]{24})(\.partial)?$")
_REC = re.compile(r"rmgr: (\S+)\s+len \(rec/tot\):\s*(\d+)/\s*(\d+), tx:\s*(\d+), lsn: ([0-9A-F]+/[0-9A-F]+), prev [0-9A-F/]+, desc: (.*)$")
_BLK = re.compile(r"rel (\d+)/(\d+)/(\d+)")
_COMMIT_T = re.compile(r"^COMMIT (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?) (\S+)")
_RELS = re.compile(r"rels:((?: [a-z_]+/\d+/\d+(?:_\w+)?)+)")
_SUBX = re.compile(r"subxacts:((?: \d+)+)")


def _parse_time(txt, tz):
    base = datetime.datetime.strptime(txt.split(".")[0], "%Y-%m-%d %H:%M:%S")
    if "." in txt:
        base = base.replace(microsecond=int((txt.split(".")[1] + "000000")[:6]))
    if tz in ("UTC", "GMT"):
        return base.replace(tzinfo=datetime.timezone.utc)
    # a named zone: pg_waldump prints the server's zone name; treat as local time of this machine
    return base.astimezone()  # naive -> local


_END_T = re.compile(r"^(?:COMMIT|ABORT)(?:_PREPARED \d+:)? (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?) ([^\s;]+)")
_PT = {}


def _end_time(txt, tz):
    """_parse_time, remembered per whole second (a busy log has thousands of commits in one second)."""
    key = (txt[:19], tz)
    b = _PT.get(key)
    if b is None:
        _PT.clear()
        b = _PT[key] = _parse_time(txt[:19], tz)
    if len(txt) > 20:
        b = b + datetime.timedelta(microseconds=int((txt[20:] + "000000")[:6]))
    return b


def _own_segs():
    """Our copy of the change log: {log file name: the file's name in our folder} (a file still being filled ends
    in .partial)."""
    segs = {}
    for f in os.listdir(WAL):
        m = _SEG.match(f)
        if not m:
            continue
        name = m.group(1)
        if _no_log_in(WAL + "/" + f):
            continue
        if name not in segs or not m.group(2):
            segs[name] = f
    return segs


def _live_tail():
    """(how far the live server has written, {log file name: where that file lies in the live server's own folder})
    for the log files our copy does not hold complete yet.  The server keeps those files for us (that is what our
    slot is for), so a reading does not have to wait for the copier: it reads our copy as far as that is complete
    and the rest where it still lies.  Before this every list and every go-back waited for the copier; an ordinary
    user's go-back of their own files then took 5 s longer and ended with exit 1 whenever the copier could not
    write (the examiner's R36: 6.3 s on a full disk, where the commit before took 1.3 s)."""
    own = _own_segs()
    if not own:
        return None, None
    line = psql("select pg_current_wal_flush_lsn()::text || E'\\x1f' || pg_walfile_name(pg_current_wal_flush_lsn()) "
                "|| E'\\x1f' || current_setting('data_directory')")
    target, cur, datadir = line.split(SEP, 2)
    d = os.path.join(datadir, "pg_wal")
    lo = min(own)
    tail = {}
    for f in os.listdir(d):
        if not _SEG.match(f) or f.endswith(".partial") or f[:8] != cur[:8] or f > cur or f < lo:
            continue
        if f not in own or own[f].endswith(".partial"):
            tail[f] = os.path.join(d, f)
    return _lsn(target), tail


def _scan_wal(stop_time=None, tail=None):
    """Walk our WAL copy, and after it the files in `tail` (see _live_tail). Returns (commits, notes, last record read). commits: committed transactions that
    destroyed data, and also those that only added rows ("adds" filled, the rest empty): a go-back to a time has
    to know of both.  Left in _CAUGHT: "seqs", where each counter (sequence) was last written; and, when
    stop_time is given, "stop": where the record starts that follows the last transaction ended before that time
    (None: there is none, or nothing follows it)."""
    notes = []
    segs = {name: os.path.join(WAL, f) for name, f in _own_segs().items()}
    if not segs:
        raise PgTrashError("The saved change log is empty. Run setup first, or wait a few seconds if setup just ran.")
    for name, path in (tail or {}).items():
        segs[name] = path               # the live server's own file, where ours is missing or not complete yet
    # Each reading gets its own folder: two readings at once (a list typed while a go-back runs) must not empty
    # each other's.  Folders left by a reading that was killed are cleared here; they hold only pointers.  The
    # folder lies in /run (memory), so a reading writes nothing to the disk: a list must still work when the disk
    # of the store is full to the last block.
    scan = "%s-%d" % (SCAN, os.getpid())
    for old in glob.glob(SCAN + "-*") + glob.glob(MAIN + "/scan*"):
        pid = old.rsplit("-", 1)[-1]
        try:
            stale = old == scan or not (pid.isdigit() and os.path.exists("/proc/" + pid)) \
                or time.time() - os.lstat(old).st_mtime > 900
        except OSError:
            continue
        if stale:
            shutil.rmtree(old, ignore_errors=True)
    _mkdir_pg(scan)
    for name, src in segs.items():
        # A pointer by name.  The one file of ours that gets renamed while it is read (the newest, the moment the
        # copier has filled it) is read from the live server's folder instead whenever that server answers; when a
        # pointer does point at nothing in the middle of a reading, the reading falls short and is done again.
        os.symlink(src, os.path.join(scan, name))
    _chown_pg(scan)
    moved = set()    # system tables whose file was replaced (VACUUM FULL gives them a new, high number)
    for dbo, d in _load(NAMES, {"dbs": {}, "rels": {}})["rels"].items():
        for fno, v in d.items():
            qn, _sep, kind = v.partition("|")
            if kind == "r" and qn.startswith("pg_catalog.") and qn not in NOT_SHAPE and int(fno) >= FIRST_USER_OID:
                moved.add((int(dbo), int(fno)))
    last = None      # the last record read: (where it starts, how long it is, is it a "rest of this file is empty" record)
    stop, arm, frozen = None, False, False
    seqs = {}        # (database, file number of a counter) -> where its last record starts
    seqwait = {}     # counters moved since the last end of a transaction -> where the first such record starts
    names = sorted(segs)
    tl = int(names[0][:8], 16)
    names = [n for n in names if int(n[:8], 16) == tl]
    argv = ["pg_waldump", "-p", scan, "-t", str(tl), names[0], names[-1]]
    pending = {}   # xid -> {(db, fn): count}
    commits = []
    p = subprocess.Popen(_as_pg(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd="/", env=_env())
    for line in p.stdout:
        m = _REC.search(line)
        if not m:
            continue
        rmgr, _l1, _l2, xid, lsn, desc = m.groups()
        xid = int(xid)
        last = (lsn, _l2, rmgr == "XLOG" and desc.startswith("SWITCH"))
        if arm:
            stop, arm = lsn, False
        if rmgr == "Sequence":
            b = _BLK.search(desc)
            if b:
                k = (int(b.group(2)), int(b.group(3)))
                seqs[k] = lsn
                seqwait.setdefault(k, lsn)
            continue
        if seqwait and rmgr == "Transaction":
            tm1 = _END_T.match(desc)
            if tm1:
                # A counter moves outside any transaction (a rollback does not turn it back), so its record has no
                # time of its own.  It moved before the next transaction ended, whoever's that was: that end is its
                # time.  Without this a wreck that only moves a counter (setval) was not seen at all (R35).
                commits.append({"xid": 0, "lsn": min(seqwait.values(), key=_lsn), "time": _end_time(tm1.group(1), tm1.group(2)),
                                "deletes": {}, "updates": {}, "rels": [], "adds": {}, "shape": [], "dbdrops": [],
                                "seqs": sorted(seqwait)})
                seqwait = {}
        if stop_time is not None and not frozen and rmgr == "Transaction":
            tm0 = _END_T.match(desc)
            if tm0:
                if _end_time(tm0.group(1), tm0.group(2)) < stop_time:
                    stop, arm = None, True          # the stop is the record after this one
                elif desc.startswith("COMMIT"):
                    frozen = True                   # the first commit at or after the moment: nothing later counts
        if (rmgr == "Heap" and desc.startswith(("DELETE", "UPDATE", "HOT_UPDATE", "INSERT"))) or \
                (rmgr == "Heap2" and desc.startswith("MULTI_INSERT")):
            b = _BLK.search(desc)
            if b:
                db, fn = int(b.group(2)), int(b.group(3))
                if fn >= FIRST_USER_OID and (db, fn) not in moved:
                    d = pending.setdefault(xid, {})
                    # rows deleted, rows overwritten in place, or rows added
                    kind = "del" if desc.startswith("DELETE") else "add" if "INSERT" in desc.split(" ", 1)[0] else "upd"
                    n = 1
                    if kind == "add" and rmgr == "Heap2":
                        nt = re.search(r"ntuples: (\d+)", desc)
                        n = int(nt.group(1)) if nt else 1
                    k = (db, fn, kind)
                    d[k] = d.get(k, 0) + n
                elif db and fn not in NOT_SHAPE_FN:
                    pending.setdefault(xid, {})[(db, 0, "shape")] = 1
        elif rmgr == "Database" and desc.startswith("DROP"):
            for mm in re.finditer(r"(\d+)/(\d+)", desc):          # "DROP dir <tablespace>/<database>"
                pending.setdefault(xid, {})[(int(mm.group(2)), 0, "dbdrop")] = 1
        elif rmgr == "Transaction" and desc.startswith("COMMIT"):
            tm = _COMMIT_T.match(desc)
            subs = [xid]
            sm = _SUBX.search(desc)
            if sm:
                subs += [int(x) for x in sm.group(1).split()]
            deletes, updates, adds, shape, dbdrops = {}, {}, {}, set(), set()
            for s in subs:
                for (dbo, fno, kind), v in pending.pop(s, {}).items():
                    if kind == "shape":
                        shape.add(dbo)
                        continue
                    if kind == "dbdrop":
                        dbdrops.add(dbo)
                        continue
                    tgt = deletes if kind == "del" else adds if kind == "add" else updates
                    tgt[(dbo, fno)] = tgt.get((dbo, fno), 0) + v
            rels = []
            rm = _RELS.search(desc)
            if rm:
                for r in rm.group(1).split():
                    mm = re.match(r"base/(\d+)/(\d+)", r)
                    if mm and int(mm.group(2)) >= FIRST_USER_OID:
                        rels.append((int(mm.group(1)), int(mm.group(2))))
            if deletes or updates or rels or adds or shape or dbdrops:
                when = _parse_time(tm.group(1), tm.group(2)) if tm else None
                commits.append({"xid": xid, "lsn": lsn, "time": when, "deletes": deletes, "updates": updates, "rels": rels,
                                "adds": adds, "shape": sorted(shape - dbdrops), "dbdrops": sorted(dbdrops)})
        elif rmgr == "Transaction" and desc.startswith("ABORT"):
            pending.pop(xid, None)
    err = p.stderr.read()
    p.wait()
    for ln in err.splitlines():
        if re.search(r"invalid record length|invalid magic number|expected at least|got 0|out of order|zero|end of WAL", ln):
            continue
        if ln.strip():
            notes.append("pg_waldump said: " + ln.strip())
    shutil.rmtree(scan, ignore_errors=True)
    if seqwait:
        # moved, and no transaction has ended since: it is "no later than now"
        commits.append({"xid": 0, "lsn": min(seqwait.values(), key=_lsn), "time": datetime.datetime.now(datetime.timezone.utc),
                        "deletes": {}, "updates": {}, "rels": [], "adds": {}, "shape": [], "dbdrops": [],
                        "seqs": sorted(seqwait)})
    _CAUGHT["seqs"] = seqs
    _CAUGHT["stop"] = stop if stop_time is not None else None
    return commits, notes, last


def _reached(last, want):
    """Did the reading get as far as our copy goes?  Compared by log file (16 MB each), which is how a reading
    falls short: a whole file not read."""
    if last is None:
        return False
    seg = (_lsn(last[0]) + max(int(last[1]), 1) - 1) >> 24
    if last[2]:
        seg += 1
    return seg >= ((want - 1) >> 24)


def _scan_checked(stop_time=None, wait=None):
    """Our copy of the change log, read to its end: (commits, notes, a note when the live server is down).
    Waits until the copy holds everything the live server has written, reads it, and checks that the reading got as
    far as the copy goes.  A reading that stops one file short says "nothing happened" about the newest changes,
    and that is the one thing a list must never say (the examiner's PG10, bookmark kind, 11-12 07:29)."""
    # Since 12 Nov (branch next) nobody waits for the copier: what our copy does not hold yet is read from the live
    # server's own folder (_live_tail).  Only when that folder cannot be read does the old wait come back (wait: at
    # most that many seconds; it raises when the copier is not running or cannot catch up).
    lag_note, want, tail = None, None, None
    if "gap" not in _CAUGHT:
        _CAUGHT["gap"] = _gap_now()
    if _CAUGHT["gap"] is not None or GEN != MAIN:
        # Not copying just now, or reading a copy that was set aside: our copy as it is.  There is nothing to wait
        # for, and what the live server holds does not join on to it.
        _CAUGHT["tail"] = None
        commits, notes, _last = _scan_wal(stop_time, None)
        return commits, notes, None
    if not _server_up():
        lag_note = "The live server is not answering; using the saved log as it is."
    else:
        try:
            want, tail = _live_tail()
        except (PgTrashError, OSError, ValueError):
            want, tail = None, None
        if tail is None:
            lag_note = _wait_wal_caught_up(timeout=wait, stall=wait) if wait else _wait_wal_caught_up()
            want = _CAUGHT.get("lsn") if lag_note is None else None
    _CAUGHT["tail"] = tail
    last = None
    for _try in range(4):
        commits, notes, last = _scan_wal(stop_time, tail)
        if want is None or _reached(last, want):
            if tail is not None and not _unit_active():
                notes = notes + ["The trash can's own copy of the database change log is behind: its copier (%s) is not "
                                 "running or cannot write. The newest changes were read from the live server's own log, "
                                 "so nothing was missed this time." % UNIT]
            return commits, notes, lag_note
        time.sleep(0.5)
        if tail is not None:
            try:
                tail = _live_tail()[1] or tail
                _CAUGHT["tail"] = tail
            except (PgTrashError, OSError, ValueError):
                pass
    raise PgTrashError("The saved change log could not be read to its end just now (the reading stopped at %s; the copy "
                       "goes to %X/%X). Nothing was changed. Try again in a moment."
                       % (last[0] if last else "its first line", want >> 32, want & 0xffffffff))


def _fmt_time(t):
    return t.astimezone(datetime.timezone.utc).isoformat() if t else None


def _held_bytes():
    return sum(_dir_bytes(GEN + "/" + g["dir"]) for g in _gens()) + _dir_bytes(WAL)


def list_changes(since_epoch=None, adds=False, wait=None):
    """Committed transactions that destroyed data, oldest first. One dict per (transaction, kind).
    With adds=True also one line per database that only had rows ADDED to tables (kind "add"): those are not
    listed one by one (a busy database adds rows all day), but a go-back to a time has to know they are there."""
    names = refresh_names() or _load(NAMES, {"dbs": {}, "rels": {}})
    commits, notes, lag_note = _scan_checked(wait=wait)
    if lag_note:
        notes = [lag_note] + notes
    live = {}  # db oid -> set of qualified live table names
    out = []
    added = {}  # db oid -> {"t": first time, "lsn": first lsn, "rows": {table: n}}
    shaped = {}  # db oid -> {"t": first time, "lsn": first lsn}
    dropped_dbs = {}  # db oid -> {"t": time, "lsn": lsn}: the whole database was dropped
    moved_c = {}  # db oid -> {"t": first time, "lsn": first lsn, "fns": file numbers of the counters that were moved}
    for c in commits:
        if since_epoch is not None and c["time"] is not None and c["time"].timestamp() < float(since_epoch):
            continue
        for (db, fn) in c.get("seqs") or ():
            moved_c.setdefault(db, {"t": c["time"], "lsn": c["lsn"], "fns": set()})["fns"].add(fn)
        for db in c.get("shape") or ():
            shaped.setdefault(db, {"t": c["time"], "lsn": c["lsn"]})
        for db in c.get("dbdrops") or ():
            dropped_dbs.setdefault(db, {"t": c["time"], "lsn": c["lsn"]})
        for (db, fn), n in (c.get("adds") or {}).items():
            nm = names["rels"].get(str(db), {}).get(str(fn))
            if not nm or nm.split("|")[1] != "r" or nm.split("|")[0].startswith(("pg_catalog.", "information_schema.", "pg_toast.")):
                continue
            a = added.setdefault(db, {"t": c["time"], "lsn": c["lsn"], "rows": {}})
            a["rows"][nm.split("|")[0]] = a["rows"].get(nm.split("|")[0], 0) + n
        per_db = {}
        for (db, fn), n in c["deletes"].items():
            per_db.setdefault(db, {"del": {}, "upd": {}, "rels": []})["del"][fn] = n
        for (db, fn), n in c["updates"].items():
            per_db.setdefault(db, {"del": {}, "upd": {}, "rels": []})["upd"][fn] = n
        for (db, fn) in c["rels"]:
            per_db.setdefault(db, {"del": {}, "upd": {}, "rels": []})["rels"].append(fn)
        for db, info in sorted(per_db.items()):
            dbname = names["dbs"].get(str(db), "database #%d" % db)
            known = names["rels"].get(str(db), {})
            if db not in live:
                try:
                    live[db] = set(psql("select format('%I.%I', n.nspname, c.relname) from pg_class c join pg_namespace n on n.oid=c.relnamespace where c.relkind in ('r','p')",
                                        db=dbname).splitlines())
                except PgTrashError:
                    live[db] = set()
            deleted = {}
            for fn, n in info["del"].items():
                nm = known.get(str(fn))
                if nm and nm.split("|")[1] in ("i",):
                    continue
                if nm and nm.split("|")[0].startswith(("pg_catalog.", "information_schema.", "pg_toast.")):
                    continue
                label = nm.split("|")[0] if nm else GONE
                deleted[label] = deleted.get(label, 0) + n
            if deleted:
                out.append({"commit_time": _fmt_time(c["time"]), "xid": c["xid"], "lsn": c["lsn"], "database": dbname,
                            "kind": "delete", "rows_deleted": deleted})
            changed = {}
            for fn, n in info["upd"].items():
                nm = known.get(str(fn))
                if nm and nm.split("|")[1] in ("i",):
                    continue
                if nm and nm.split("|")[0].startswith(("pg_catalog.", "information_schema.", "pg_toast.")):
                    continue
                label = nm.split("|")[0] if nm else GONE
                changed[label] = changed.get(label, 0) + n
            if changed:
                out.append({"commit_time": _fmt_time(c["time"]), "xid": c["xid"], "lsn": c["lsn"], "database": dbname,
                            "kind": "update", "rows_changed": changed})
            dropped, replaced, unknown_files = [], [], 0
            for fn in info["rels"]:
                nm = known.get(str(fn))
                if not nm:
                    unknown_files += 1
                    continue
                qn, kind = nm.split("|")
                if kind not in ("r", "p", "m") or qn.startswith(("pg_catalog.", "information_schema.")):
                    continue
                (replaced if qn in live[db] else dropped).append(qn)
            if dropped:
                out.append({"commit_time": _fmt_time(c["time"]), "xid": c["xid"], "lsn": c["lsn"], "database": dbname,
                            "kind": "drop", "tables": sorted(set(dropped))})
            if replaced:
                out.append({"commit_time": _fmt_time(c["time"]), "xid": c["xid"], "lsn": c["lsn"], "database": dbname,
                            "kind": "truncate_or_rewrite", "tables": sorted(set(replaced)),
                            "note": "the table's file was replaced: TRUNCATE, or a rewrite such as VACUUM FULL"})
            if unknown_files and not dropped and not replaced and not info["del"] and not info["upd"]:
                out.append({"commit_time": _fmt_time(c["time"]), "xid": c["xid"], "lsn": c["lsn"], "database": dbname,
                            "kind": "drop", "tables": [GONE], "files": unknown_files})
    if adds:
        for db, a in sorted(added.items()):
            out.append({"commit_time": _fmt_time(a["t"]), "xid": None, "lsn": a["lsn"], "kind": "add",
                        "database": names["dbs"].get(str(db), "database #%d" % db), "rows_added": a["rows"]})
        for db, a in sorted(shaped.items()):
            nm = names["dbs"].get(str(db))
            if nm and nm not in ("template0", "template1") and db not in dropped_dbs:
                out.append({"commit_time": _fmt_time(a["t"]), "xid": None, "lsn": a["lsn"], "kind": "shape", "database": nm})
        for db, a in sorted(dropped_dbs.items()):
            out.append({"commit_time": _fmt_time(a["t"]), "xid": None, "lsn": a["lsn"], "kind": "dbdrop",
                        "database": names["dbs"].get(str(db), "database #%d" % db)})
        for dbname, tabs in sorted((names.get("unlogged") or {}).items()):
            if tabs:
                out.append({"commit_time": None, "xid": None, "lsn": "0/0", "kind": "unlogged", "database": dbname,
                            "tables": tabs})
        for db, a in sorted(moved_c.items()):
            nm = names["dbs"].get(str(db))
            if not nm or nm in ("template0", "template1") or db in dropped_dbs:
                continue
            known = names["rels"].get(str(db), {})
            cs = sorted({(known.get(str(fn)) or "a counter that no longer exists|S").split("|")[0] for fn in a["fns"]})
            out.append({"commit_time": _fmt_time(a["t"]), "xid": None, "lsn": a["lsn"], "kind": "counter", "database": nm,
                        "counters": cs})
    out.sort(key=lambda r: (_lsn(r["lsn"]), r["kind"]))
    for n in notes:
        out.append({"kind": "note", "text": n})
    if _CAUGHT.get("gap") is not None:
        g = _gap_pub(_CAUGHT["gap"])
        out.append({"kind": "gap", "from": g["from"], "why": g["why"],
                    "text": "database changes are not being recorded since %s (%s)" % (_clock(g["from"]), g["why"])})
    elif since_epoch is not None:
        # A list "since a moment" that lies before the end of a past gap: what this copy shows is not all there
        # is.  The row makes a go-back to that moment look (it reads the copy set aside) instead of finding an
        # empty list and passing the databases over.
        for b in sorted(_load(META, {}).get("before") or [], key=lambda b: b.get("from") or 0):
            if b.get("until") is None or float(since_epoch) < b["until"]:
                out.append({"kind": "gap", "from": b.get("from"), "until": b.get("until"), "why": b.get("why"),
                            "text": "database changes %s were not recorded (%s)" % (_gap_span(b), b.get("why"))})
                break
    return out


# ----------------------------------------------------------------------------- undo

def _wait_wal_caught_up(timeout=60, stall=10):
    """Wait until our copy has flushed everything the live server had flushed when we were called.
    Gives up after `timeout` seconds, and already after `stall` seconds in which the copier's place did not move
    at all: a copier that is catching up moves; one that cannot write (a full disk) does not, and a person should
    not wait a minute to be told so (the examiner's E1 at this tree's first form: 1 min 1 s)."""
    if not _server_up():
        return "The live server is not answering; using the saved log as it is."
    if not _unit_active():
        raise PgTrashError("The background copier (%s) is not running, so the saved log may be missing the newest changes. "
                           "Start it with: systemctl start %s" % (UNIT, UNIT))
    target = psql("select pg_current_wal_flush_lsn()")
    want = _lsn(target)
    # After a base copy or a switch to a new log file the server's place sits exactly on a file boundary.  The
    # copier then holds the whole file before it, but REPORTS that only at its next status tick (10 s) or with the
    # next record.  The complete file in our copy says the same thing at once (measured 12 Nov: a file go-back
    # right after a start waited 8.3 s for that tick while both files lay complete on disk).
    whole = None
    if want > 0 and want & 0xffffff == 0:
        try:
            whole = os.path.join(WAL, psql("select pg_walfile_name(%s::pg_lsn - 1)" % _q(target)))
        except PgTrashError:
            whole = None
    t0 = moved = time.time()
    got = seen = None
    while True:
        got = psql("select flush_lsn from pg_stat_replication where application_name = 'pg_receivewal' limit 1")
        if (got and _lsn(got) >= want) or (whole and os.path.isfile(whole)):
            _CAUGHT["lsn"] = want
            return None
        now = time.time()
        if got != seen:
            seen, moved = got, now
        if now - t0 >= timeout or (stall is not None and now - moved >= stall):
            break
        time.sleep(0.2)
    raise PgTrashError("The saved log did not catch up with the live server within %d seconds (server at %s, copy at %s). "
                       "Check that %s is running, then try again." % (round(time.time() - t0), target, got or "nothing", UNIT))


def _free_port():
    for p in range(54330, 54400):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise PgTrashError("No spare network port was free for the temporary server.")


def _q(name):
    return "'" + name.replace("'", "''") + "'"


class _Temp:
    """A temporary second server built from the base backup + saved log, stopped at a chosen moment."""

    def __init__(self, target_xid, target_time, target_lsn=None, base=None):
        self.base = base or {"dir": "base", "seg": None}
        self.target_lsn = target_lsn
        self.dir = "%s/tmp-%d" % (MAIN, os.getpid())
        self.data = self.dir + "/data"
        self.sock = self.dir + "/sock"
        self.walcopy = self.dir + "/wal"
        self.port = _free_port()
        self.target_xid = target_xid
        self.target_time = target_time
        self.started = False

    def build(self):
        """_build(), with "no room" said in plain words.  Nothing in the live databases has been touched yet."""
        try:
            self._build()
        except (OSError, PgTrashError) as e:
            if getattr(e, "errno", None) != 28 and "No space left" not in str(e):
                raise
            shutil.rmtree(self.dir, ignore_errors=True)
            need = _dir_bytes(GEN + "/" + self.base["dir"]) + _dir_bytes(WAL)
            try:
                st = os.statvfs(MAIN)
                free = _hb(st.f_bavail * st.f_frsize)
            except OSError:
                free = "an unknown amount"
            raise PgTrashError("There is no room to rebuild the databases as they were at that moment: that takes "
                               "about %s on the disk that holds ScriptKitty's copy of them, and %s are free there. "
                               "Make room and run the go-back again (`sk space` shows what is held). The databases "
                               "were left as they are." % (_hb(need), free))

    def _build(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        _mkdir_pg(self.dir)
        _mkdir_pg(self.sock)
        _mkdir_pg(self.walcopy)
        run(["cp", "-a", "--reflink=auto", GEN + "/" + self.base["dir"], self.data], what="Copying the base backup")
        first = self.base.get("seg")        # the log before this base copy's first file is not needed to rebuild from it
        # the saved log, partial segment renamed so recovery can read it
        have = {}
        for f in os.listdir(WAL):
            m = _SEG.match(f)
            if m:
                if _no_log_in(WAL + "/" + f):
                    continue
                if m.group(1) not in have or not m.group(2):
                    have[m.group(1)] = f
            elif f.endswith(".history"):
                have[f] = f
        # The newest part of the log may still lie only in the live server's own folder (our copier is a moment
        # behind, or cannot write): those files are taken from there, everything else from our copy.
        tail = _CAUGHT.get("tail") or {}
        for name in sorted(set(have) | set(tail)):
            if first and _SEG.match(name) and name[:8] == first[:8] and name < first:
                continue
            f = have.get(name)
            if name in tail and (f is None or f.endswith(".partial")):
                if run(["cp", tail[name], self.walcopy + "/" + name], check=False).returncode == 0:
                    continue
                # the live server let that file go in the meantime: what our copy holds of it has to do
            if f:
                run(["cp", WAL + "/" + f, self.walcopy + "/" + name], what="Copying the saved log")
        for f in ("postmaster.pid", "recovery.signal", "standby.signal"):
            p = self.data + "/" + f
            if os.path.exists(p):
                os.unlink(p)
        tgt = ("recovery_target_xid = '%d'\n" % self.target_xid) if self.target_xid is not None else \
              ("recovery_target_lsn = '%s'\n" % self.target_lsn) if self.target_lsn else \
              ("recovery_target_time = '%s'\n" % self.target_time)
        conf = ("listen_addresses = ''\nport = %d\nunix_socket_directories = '%s'\nshared_buffers = 16MB\n"
                "max_connections = 20\nhot_standby = off\nfsync = off\nsynchronous_commit = off\narchive_mode = off\n"
                "max_wal_senders = 0\nwal_level = replica\nautovacuum = off\nlog_line_prefix = '%%m '\n"
                "restore_command = 'cp %s/%%f \"%%p\"'\n%s"
                "recovery_target_inclusive = false\nrecovery_target_action = 'promote'\nrecovery_target_timeline = 'latest'\n"
                % (self.port, self.sock, self.walcopy, tgt))
        with open(self.data + "/postgresql.conf", "w") as f:
            f.write(conf)
        with open(self.data + "/pg_hba.conf", "w") as f:
            f.write("local all all trust\n")
        with open(self.data + "/pg_ident.conf", "w") as f:
            f.write("")
        with open(self.data + "/postgresql.auto.conf", "w") as f:
            f.write("")
        with open(self.data + "/recovery.signal", "w") as f:
            f.write("")
        for f in ("postgresql.conf", "pg_hba.conf", "pg_ident.conf", "postgresql.auto.conf", "recovery.signal"):
            _chown_pg(self.data + "/" + f)
        os.chmod(self.data, 0o700)

    def start(self):
        p = run(["pg_ctl", "-D", self.data, "-l", self.dir + "/log", "-w", "-t", "900", "start"], check=False, timeout=1000)
        self.started = True
        if p.returncode != 0:
            tail = ""
            try:
                tail = open(self.dir + "/log").read()[-1500:]
            except OSError:
                pass
            if "recovery ended before configured recovery target" in tail or "reached" in tail and "before" in tail:
                raise PgTrashError("The saved change log ends before the moment you asked to go back to, so nothing could be rebuilt. "
                                   "Wait a few seconds and try again; if it keeps happening the log copy has a gap.")
            raise PgTrashError("The temporary copy of the database would not start. Last lines of its log: " + tail.strip()[-700:])
        for _ in range(60):
            r = run(["psql", "-X", "-At", "-h", self.sock, "-p", str(self.port), "-d", "postgres", "-c", "select pg_is_in_recovery()"], check=False)
            if r.returncode == 0 and r.stdout.strip() == "f":
                return
            time.sleep(1)
        raise PgTrashError("The temporary copy of the database started but did not finish rebuilding in time.")

    def q(self, sql, db="postgres"):
        return psql(sql, db=db, host=self.sock, port=self.port)

    def stop(self):
        if self.started or os.path.exists(self.data + "/postmaster.pid"):
            run(["pg_ctl", "-D", self.data, "-m", "immediate", "-w", "stop"], check=False, timeout=120)
        if self.dir.startswith(MAIN + "/tmp-"):
            shutil.rmtree(self.dir, ignore_errors=True)


def _later_note(rep, names, commits, group, cutoff_lsn):
    """For the undo of ONE transaction: the tables go back whole to how they were just before it, so what OTHER
    transactions did to the same tables after it goes too.  Say which tables, and which transactions, by name:
    never more than asked without saying so."""
    keys = set()
    for c in group:
        keys |= set(c["deletes"]) | set(c["updates"]) | set(c["rels"])
    first = group[0]["xid"]

    def tab(k):
        nm = names["rels"].get(str(k[0]), {}).get(str(k[1]))
        return nm.split("|")[0] if nm else GONE

    def is_table(k):                        # not an index, a toast file or a catalog
        nm = names["rels"].get(str(k[0]), {}).get(str(k[1]))
        return bool(nm) and nm.split("|")[1] in ("r", "p", "m") and not nm.startswith(("pg_catalog.", "information_schema.", "pg_toast."))
    keys = {k for k in keys if is_table(k)}
    tables = sorted({tab(k) for k in keys})
    later = {}
    for c in commits:
        if c["xid"] == first or (cutoff_lsn is not None and _lsn(c["lsn"]) <= cutoff_lsn):
            continue
        for kind, src in (("rows deleted", c["deletes"]), ("rows overwritten", c["updates"]), ("rows added", c.get("adds") or {})):
            for k, n in src.items():
                if k in keys:
                    later.setdefault(tab(k), {}).setdefault(c["xid"], []).append("%d %s" % (n, kind))
        for k in c["rels"]:
            if k in keys:
                later.setdefault(tab(k), {}).setdefault(c["xid"], []).append("table file replaced or dropped")
    said = "Only transaction %d is undone, and it touched %s: %s go%s back whole, as %s just before it." % (
        first, "these tables" if len(tables) != 1 else "this table", ", ".join(tables) or "(tables no longer named)",
        "" if len(tables) != 1 else "es", "they were" if len(tables) != 1 else "it was")
    rep["messages"].append(said + " No other table is touched.")
    if later:
        parts = []
        for t, xs in sorted(later.items()):
            parts.append("%s: %s" % (t, "; ".join("transaction %d (%s)" % (x, ", ".join(w)) for x, w in sorted(xs.items()))))
        rep["messages"].append("These tables were changed again after it, and going back whole takes that with it (a copy of "
                               "each as it was just now is saved, see below): " + " | ".join(parts))
    else:
        rep["messages"].append("Nothing else changed these tables after it, so nothing later goes with them.")


def _cols(q, qname, db):
    return q("select coalesce(string_agg(attname || ' ' || format_type(atttypid, atttypmod), ',' order by attnum), '') "
             "from pg_attribute where attrelid = %s::regclass and attnum > 0 and not attisdropped" % _q(qname), db=db)


def undo(before_xid=None, to_time=None, db=None, only=False):
    """Bring back what destructive transactions removed. Returns a report dict (see report['text']).
    only=True (with before_xid): go back for THAT ONE transaction, not for it and every later one.  The tables it
    touched go back whole to how they were just before it; no other table is touched.  What later transactions did
    to those same tables goes with them, and the report says so by name (rep["messages"])."""
    t0 = time.time()
    if (before_xid is None) == (to_time is None):
        raise PgTrashError("Say where to go back to: give either --before-xid or --to-time (not both).")
    meta = _load(META, {})
    _CAUGHT.pop("locked_at", None)
    _CAUGHT.pop("swapped", None)
    dt = None
    if to_time is not None:
        try:
            dt = datetime.datetime.fromisoformat(to_time.replace("Z", "+00:00"))
        except ValueError:
            raise PgTrashError("I could not read the time '%s'. Use a form like 2026-11-11T14:05:00+00:00." % to_time)
        if dt.tzinfo is None:
            dt = dt.astimezone()  # naive = this machine's local time
    te = dt.timestamp() if dt is not None else None
    gap = _gap_now(meta)
    if gap is not None and te is not None and te >= (gap.get("from") or 0):
        raise PgTrashError("ScriptKitty was not keeping database changes at that moment: it stopped at %s (%s). "
                           "The databases were left as they are." % (_clock(gap.get("from")), gap.get("why")))
    if gap is None and te is not None:
        cur = _gens(meta, MAIN)
        if not cur or (cur[0]["t1"] and te <= cur[0]["t1"]):
            # before the copy we are making now: a copy set aside when a gap ended may reach back to that moment
            for b in sorted(meta.get("before") or [], key=lambda b: b.get("from") or 0):
                d = ROOT + "/" + b["dir"]
                if te < (b.get("from") or 0) and _gens(None, d):
                    _use(d)
                    gap = b
                    break
            else:
                inside = [b for b in meta.get("before") or [] if (b.get("from") or 0) <= te]
                if inside:
                    b = max(inside, key=lambda b: b.get("from") or 0)
                    c0, c1 = _two_clocks(b.get("from"), b.get("until"))
                    raise PgTrashError("ScriptKitty was not keeping database changes at that moment: it stopped at %s (%s) "
                                       "and started again at %s. The databases were left as they are."
                                       % (c0, b.get("why"), c1))
    _CAUGHT["gap"] = gap
    if not _gens():
        raise PgTrashError("There is no base backup yet. Run setup first (it has to be done before the damage happens).")
    names = refresh_names() or _load(NAMES, {"dbs": {}, "rels": {}})
    commits, scan_notes, lag_note = _scan_checked(stop_time=dt)

    target_xid, target_time, cutoff_lsn, cutoff_time = None, None, None, None
    if before_xid is not None:
        target_xid = int(before_xid)
        mine = [c for c in commits if c["xid"] == target_xid]
        if mine:
            cutoff_lsn = _lsn(mine[0]["lsn"])
        if only:
            group = [c for c in mine if c["deletes"] or c["updates"] or c["rels"]]
            if not group:
                raise PgTrashError("I found no deleted, overwritten or dropped data from transaction %d in the saved log. "
                                   "Run 'list' to see what was recorded." % target_xid)
        else:
            group = [c for c in commits if (_lsn(c["lsn"]) >= cutoff_lsn if cutoff_lsn is not None else c["xid"] >= target_xid)]
            group = [c for c in group if c["deletes"] or c["updates"] or c["rels"]]     # one change undone: what was only added stays
    else:
        target_time = dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f+00")
        cutoff_time = dt
        group = [c for c in commits if c["time"] is not None and c["time"] >= dt]
    if not group and gap is not None:
        # nothing recorded since that moment, and after the gap began nothing was recorded at all: that is said
        rep = {"ok": True, "tables": [], "messages": list(scan_notes), "target_xid": None, "target_time": target_time,
               "gap": _gap_pub(gap)}
        _unlogged_all(rep, db)
        rep["seconds"] = round(time.time() - t0, 1)
        rep["bytes_held"] = _held_bytes()
        rep["text"] = _plain(rep, db)
        return rep
    if not group:
        if to_time is not None:
            # nothing in the log since that moment.  A table that keeps no log may still have changed: say so.
            rep = {"ok": True, "tables": [], "messages": list(scan_notes), "target_xid": None, "target_time": target_time}
            if lag_note:
                rep["messages"].insert(0, lag_note)
            _unlogged_all(rep, db)
            if rep.get("unlogged"):
                rep["seconds"] = round(time.time() - t0, 1)
                rep["bytes_held"] = _held_bytes()
                rep["text"] = _plain(rep, db)
                return rep
        raise PgTrashError("I found no added, deleted, overwritten or dropped data at or after that point in the saved log. Run 'list' to see what was recorded.")

    # what was touched: per database oid -> {filenode: deleted rows}, set of rels-only filenodes
    touched = {}
    for c in group:
        for (d, fn), n in list(c["deletes"].items()) + list(c["updates"].items()):       # rows gone, or rows overwritten
            t = touched.setdefault(d, {"del": {}, "rels": set(), "add": set()})
            t["del"][fn] = t["del"].get(fn, 0) + n
        for (d, fn) in c["rels"]:
            touched.setdefault(d, {"del": {}, "rels": set(), "add": set()})["rels"].add(fn)
        if to_time is not None:
            for (d, fn) in (c.get("adds") or {}):                                         # rows added since the moment
                touched.setdefault(d, {"del": {}, "rels": set(), "add": set()})["add"].add(fn)
            for d in list(c.get("shape") or ()) + list(c.get("dbdrops") or ()):          # the shape may have changed,
                touched.setdefault(d, {"del": {}, "rels": set(), "add": set()})           # or the whole database is gone
            for (d, _fn) in c.get("seqs") or ():                                          # a counter was moved
                touched.setdefault(d, {"del": {}, "rels": set(), "add": set()})
    if target_xid is None:
        target_xid_for_conf = None
    else:
        target_xid_for_conf = target_xid
        # recover to just before the EARLIEST destructive commit of the group
        earliest = min(c["xid"] for c in group)
        if earliest < target_xid:
            target_xid_for_conf = earliest

    rep = {"ok": False, "tables": [], "messages": [], "target_xid": target_xid_for_conf, "target_time": target_time}
    if only:
        _later_note(rep, names, commits, group, cutoff_lsn)
    if gap is not None:
        rep["gap"] = _gap_pub(gap)
    if te is None:
        mine_t = [c["time"] for c in group if c["time"] is not None]
        te = min(mine_t).timestamp() if mine_t else None
    base = _pick_base(te)
    if lag_note:
        rep["messages"].append(lag_note)
    rep["messages"] += scan_notes
    # A rebuild that stops at a TIME stops at the first commit after it, and lets through whatever lies before
    # that commit and is not part of one: a counter moved on by the wreck itself, and all of DROP DATABASE but its
    # last step (the database is marked unusable and its files are removed before the commit).  So a go-back to a
    # moment stops the rebuild at a PLACE in the log: the record after the last transaction that ended before the
    # moment.  What was committed by then is the same either way.
    target_lsn = _CAUGHT.get("stop") if to_time is not None else None
    _CAUGHT["stop_used"] = None
    tmp = _Temp(target_xid_for_conf, target_time, target_lsn, base=base)
    try:
        t_build = time.time()
        try:
            tmp.build()
            t_build = time.time()
            tmp.start()
            if target_lsn:
                _CAUGHT["stop_used"] = _lsn(target_lsn)
        except PgTrashError:
            if target_lsn is None:
                raise
            # the place lies before the point where the base copy becomes usable: go by the time instead
            tmp.stop()
            tmp = _Temp(target_xid_for_conf, target_time, base=base)
            tmp.build()
            t_build = time.time()
            tmp.start()
        rep["rebuild_seconds"] = round(time.time() - t_build, 1)
        dbnames = dict(names["dbs"])
        then = {}               # name -> number, of the databases that existed at that moment
        for line in tmp.q("select oid, datname from pg_database").splitlines():
            o, n = line.split("|", 1)
            dbnames[o] = n
            then[n] = o
        live_now = {}           # name -> number, of the databases that exist now
        for line in psql("select oid, datname from pg_database").splitlines():
            o, n = line.split("|", 1)
            live_now[n] = o
        if to_time is None:
            # one change undone: the database is the one with that number, then and now
            plans = []
            for dboid, info in sorted(touched.items()):
                dbname = dbnames.get(str(dboid))
                if dbname is None or dbname in ("template0", "template1"):
                    continue
                if db is not None and dbname != db:
                    continue
                if then.get(dbname) != str(dboid) or live_now.get(dbname) != str(dboid):
                    continue
                plans.append(_restore_plan(tmp, dbname, info, rep))
            _swap_all(tmp, plans, rep)          # every table locked first, in every database; then the refills
            for p in plans:
                _restore_finish(tmp, p, rep)
        else:
            # A go-back to a moment goes by NAME: a database that was put back whole by an earlier go-back, or
            # dropped and made again, has a new number, and it is still "that database" to the person asking.
            by_name = {}
            for dboid, info in sorted(touched.items()):
                dbname = dbnames.get(str(dboid))
                if dbname is None or dbname in ("template0", "template1"):
                    continue
                if db is not None and dbname != db:
                    continue
                m = by_name.setdefault(dbname, {"del": {}, "rels": set(), "add": set()})
                for fn, n in info["del"].items():
                    m["del"][fn] = m["del"].get(fn, 0) + n
                m["rels"] |= info["rels"]
                m["add"] |= info["add"]
            # Three passes.  First every database is looked at and its road decided, with nothing changed.  Then
            # every table that will be refilled, in all of them, is locked and refilled (_swap_all).  Only then
            # comes whatever else a database needs.  So everything this go-back changes lies after the one
            # moment at which its tables were locked, and that moment is what a take-back goes back to.
            roads, dropped = [], []
            for dbname, info in sorted(by_name.items()):
                if dbname not in then:
                    if dbname in live_now and re.search(r"__sk_(half|was)_[0-9]{9,11}$", dbname):
                        # our own leftover of an earlier go-back (stopped half-way, or its old database could not
                        # be dropped): named with what to do about it, not counted as something that is not back
                        rep.setdefault("messages", []).append(
                            "Database %s is a leftover of an earlier go-back, not part of how things were. Drop it "
                            "when you no longer need it: DROP DATABASE %s" % (dbname, _qi(dbname)))
                    elif dbname in live_now:
                        # the database itself was made after that moment: there is no old state of it to go back to
                        rep.setdefault("made_since", []).append({
                            "database": dbname, "table": None,
                            "why": "this database was made after that moment; it was left as it is"})
                    continue
                if dbname not in live_now:
                    dropped.append(dbname)
                    continue
                roads.append(_back_plan(tmp, dbname, info, rep, same=(then[dbname] == live_now[dbname])))
            _swap_all(tmp, [r["plan"] for r in roads if r["plan"] is not None], rep)
            for r in roads:
                _back_run(tmp, r, rep)
            for dbname in dropped:
                why = _rebuild_db(tmp, dbname, rep, "it was dropped since that moment", live=False)
                if why is not None:
                    rep.setdefault("shape", []).append({
                        "database": dbname,
                        "why": "it was dropped since that moment and could not be made again: %s" % why})
            _unlogged_all(rep, db)
        rep["ok"] = not any(t.get("mismatch") for t in rep["tables"])
    finally:
        tmp.stop()
    rep["seconds"] = round(time.time() - t0, 1)
    rep["bytes_held"] = _held_bytes()
    if not rep["tables"] and not rep.get("made_since") and not rep.get("rebuilt") and not rep.get("shape") \
            and not rep.get("unlogged") and not rep.get("counters") and not rep.get("gap"):
        rep["messages"].append("Nothing needed restoring%s." % ((" in database " + db) if db else ""))
    rep["text"] = _plain(rep, db)
    return rep


_HDR = re.compile(r"^-- Name: (.*); Type: (.*); Schema: (.*); Owner: ?(.*)$")
_KIND = {"TABLE": "table", "INDEX": "index", "VIEW": "view", "SEQUENCE": "sequence", "CONSTRAINT": "rule", "FK CONSTRAINT": "rule",
         "FUNCTION": "function", "TRIGGER": "trigger", "SCHEMA": "schema", "DEFAULT": "default value", "ACL": "permissions",
         "MATERIALIZED VIEW": "stored view", "TYPE": "type", "EXTENSION": "extension", "COMMENT": "comment"}


def _shape(dbname, tmp=None):
    """The shape of a database: {(kind, schema, name): its definition}, read from a schema dump (tables and their
    columns, indexes, rules, views, sequences, owners, permissions).  From the rebuilt old state when tmp is given."""
    argv = ["pg_dump", "-s", "-d", _dbarg(dbname)]
    if tmp is not None:
        argv += ["-h", tmp.sock, "-p", str(tmp.port)]
    out = run(argv, what="Reading the shape of database %s" % dbname, timeout=900).stdout
    objs, cur = {}, None
    for ln in out.splitlines():
        m = _HDR.match(ln)
        if m:
            cur = (m.group(2), m.group(3), m.group(1))
            objs.setdefault(cur, [])
            continue
        if cur is None or not ln.strip() or ln.startswith("--") or ln.startswith("\\"):
            continue
        objs[cur].append(ln)
    return {k: "\n".join(v) for k, v in objs.items()}


def _shape_diff(old, live):
    made = sorted(k for k in live if k not in old)
    gone = sorted(k for k in old if k not in live)
    changed = sorted(k for k in old if k in live and old[k] != live[k])
    return made, gone, changed


def _shape_words(made, gone, changed, limit=5):
    def nm(k):
        return "%s %s" % (_KIND.get(k[0], k[0].lower()), k[2] if k[1] in ("-", "", "public") else k[1] + "." + k[2])
    parts = []
    for label, lst in (("made since", made), ("gone since", gone), ("changed since", changed)):
        if lst:
            parts.append("%s: %s%s" % (label, ", ".join(nm(k) for k in lst[:limit]),
                                       "" if len(lst) <= limit else " and %d more" % (len(lst) - limit)))
    return "; ".join(parts)


def _qi(name):
    return '"' + name.replace('"', '""') + '"'


def _unlogged_tables(q, dbname):
    return q("select format('%I.%I', n.nspname, c.relname) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
             "where c.relpersistence = 'u' and c.relkind = 'r' order by 1", db=dbname).splitlines()


def _unlogged_all(rep, only=None):
    """A table made UNLOGGED writes no change log at all, so nothing that happens in it can be seen or rebuilt.
    Every go-back to a moment says so by name, for every database that holds one: it cannot know whether such a
    table is as it was, and saying nothing would be a miss that reports success."""
    names = refresh_names() or _load(NAMES, {})
    for dbname, tabs in sorted((names.get("unlogged") or {}).items()):
        if not tabs or (only is not None and dbname != only):
            continue
        rep.setdefault("unlogged", []).append({
            "database": dbname, "tables": tabs,
            "why": "%s no change log (made UNLOGGED), so what happened there since that moment cannot be seen or "
                   "brought back; left as %s" % (("this table keeps", "it is") if len(tabs) == 1 else
                                                 ("these tables keep", "they are"))})


def _counters(q, dbname):
    """{counter: (last number handed out or None, step, how many it takes at once, file number)}"""
    out = {}
    for ln in q("select format('%I.%I', schemaname, sequencename), coalesce(last_value::text, ''), increment_by, cache_size, "
                "pg_relation_filenode(format('%I.%I', schemaname, sequencename)::regclass) from pg_sequences order by 1",
                db=dbname).splitlines():
        qn, last, inc, cache, fn = ln.rsplit("|", 4)
        out[qn] = (int(last) if last else None, int(inc), int(cache), int(fn or 0))
    return out


COUNTER_WHY = ("now up to 32 ahead of where it was at that moment (the change log knows a counter's place only to within "
               "32 numbers); not behind any number that is in use")
COUNTER_LEFT = ("left where it stands now, ahead of where it was at that moment (numbers handed out since then are not "
                "handed out again)")


_OWNERS_SQL = (
    "select format('%I.%I', sn.nspname, s.relname) || E'\\x1f' || format('%I.%I', tn.nspname, t.relname) "
    "from pg_depend d join pg_class s on s.oid = d.objid and s.relkind = 'S' "
    "join pg_namespace sn on sn.oid = s.relnamespace join pg_class t on t.oid = d.refobjid "
    "join pg_namespace tn on tn.oid = t.relnamespace "
    "where d.classid = 'pg_class'::regclass and d.refclassid = 'pg_class'::regclass and d.deptype in ('a','i') "
    "union select format('%I.%I', sn.nspname, s.relname) || E'\\x1f' || format('%I.%I', tn.nspname, t.relname) "
    "from pg_depend d join pg_attrdef ad on ad.oid = d.objid "
    "join pg_class s on s.oid = d.refobjid and s.relkind = 'S' join pg_namespace sn on sn.oid = s.relnamespace "
    "join pg_class t on t.oid = ad.adrelid join pg_namespace tn on tn.oid = t.relnamespace "
    "where d.classid = 'pg_attrdef'::regclass and d.refclassid = 'pg_class'::regclass")


def _note_added(tmp, dbname, info):
    """For the counter pass, before anything is put back: the tables of this database that had rows added since
    the moment, and the counters each of them takes its numbers from."""
    added, owners = set(), {}
    try:
        for fn in sorted(info.get("add") or ()):
            r = _resolve(None, dbname, fn) or _resolve(tmp, dbname, fn)
            if r:
                added.add(r[1])
        if added:
            for ln in psql(_OWNERS_SQL, db=dbname).splitlines():
                if SEP in ln:
                    c, t = ln.split(SEP, 1)
                    owners.setdefault(c, set()).add(t)
    except (PgTrashError, ValueError):
        added, owners = set(), {}
    _CAUGHT.setdefault("added", {})[dbname] = added
    _CAUGHT.setdefault("owners", {})[dbname] = owners


def _ahead_most(dbname, qn, l, r, inc):
    """A counter the log holds nothing about since the moment stands where it stood then, or fewer than 32 numbers
    on: a counter writes to the log only every 32 numbers.  When rows were added since to a table that takes its
    numbers from it, it has very likely moved.  -> the most it can be ahead (the log's number r lies 32 numbers past
    the place where it was written; the counter stood at or past that place at the moment and stands at l now), or
    0 when no such table got rows.  A few rows added by mistake is the commonest wreck there is (the examiner's
    R34); such a counter is named and left where it stands, never turned back."""
    if l is None or r is None or not inc:
        return 0
    if not ((_CAUGHT.get("owners") or {}).get(dbname) or {}).get(qn, set()) & ((_CAUGHT.get("added") or {}).get(dbname) or set()):
        return 0
    return max(0, (l - (r - 32 * inc)) // inc)


def _counters_back(dbname, before, live_oid, rep):
    """Counters (sequences) of a database that was just made again from the rebuilt old state.  The log holds a
    counter's place only in steps of 32, so the rebuilt state has every counter at the END of its step: up to 32
    ahead of where it really was.  A counter that still existed just now, and was not written to the log since
    the moment, stood at the moment where it stood just now or lower, inside that step: it is set to where it
    stood just now (exact when it was not used since).  Any other counter (dropped since, restarted, set by hand,
    or moved on past its step) stays at the log's number and is named: nobody can vouch for its exact place."""
    seqs, stop = _CAUGHT.get("seqs"), _CAUGHT.get("stop_used")
    named, left = [], []
    for qn, (r, inc, cache, _fn) in sorted(_counters(lambda s, db: psql(s, db=db), dbname).items()):
        if r is None:
            continue                                   # not used yet at that moment
        l, linc, _c, lfn = (before or {}).get(qn, (None, None, None, None))
        span = (32 + max(cache, 1)) * abs(inc)
        quiet = False
        if l is not None and linc == inc and seqs is not None and stop is not None and live_oid is not None:
            at = seqs.get((live_oid, lfn))
            quiet = at is None or _lsn(at) < stop      # nothing written about it since the moment
        if quiet and ((inc > 0 and r - span <= l <= r) or (inc < 0 and r <= l <= r + span)):
            if l != r:
                psql("select setval(%s, %d, true)" % (_q(qn), l), db=dbname)
            n = _ahead_most(dbname, qn, l, r, inc)
            if n:
                left.append("%s (up to %d ahead)" % (qn, n))
            continue
        named.append(qn)
    if named:
        rep.setdefault("counters", []).append({"database": dbname, "counters": named, "why": COUNTER_WHY})
    if left:
        rep.setdefault("counters", []).append({"database": dbname, "counters": left, "why": COUNTER_LEFT})


def _counters_road(tmp, dbname, rep):
    """Table-by-table road: the counters (sequences) that still exist.  One that was written to the log since the
    moment and now stands BEHIND the rebuilt old state was started again or set back since (TRUNCATE ... RESTART
    IDENTITY, setval): with the old rows back it would hand out a number that is in use.  It is set to the log's
    number (up to 32 ahead, never behind) and named.  One that was written since and stands past the log's number
    only handed out numbers: it is left alone (a counter is never turned back past a number somebody may hold)
    and named with how far ahead.  One that was not written since is where it was, or fewer than 32 numbers on;
    nothing can tell which, and it is left alone."""
    seqs, stop = _CAUGHT.get("seqs"), _CAUGHT.get("stop_used")
    if stop is None and _CAUGHT.get("stop"):
        stop = _lsn(_CAUGHT["stop"])                   # the rebuild fell back to the time; the place is still known
    if seqs is None or stop is None:
        return
    try:
        live_oid = int(psql("select oid from pg_database where datname = %s" % _q(dbname)))
        old = _counters(tmp.q, dbname)
        live = _counters(lambda s, db: psql(s, db=db), dbname)
        done = {c for x in rep.get("counters") or [] if x.get("database") == dbname for c in x.get("counters") or []}
        setback, ahead = [], []
        for qn, (r, inc, cache, _fn) in sorted(old.items()):
            if qn in done or qn not in live:
                continue
            l, _linc, _c, lfn = live[qn]
            at = seqs.get((live_oid, lfn))
            if at is None or _lsn(at) < stop:
                n = _ahead_most(dbname, qn, l, r, inc)   # nothing written about it since the moment
                if n:
                    ahead.append("%s (up to %d ahead)" % (qn, n))
                continue
            if r is not None and (l is None or (l - r) * (1 if inc > 0 else -1) < 0):
                psql("select setval(%s, %d, true)" % (_q(qn), r), db=dbname, what="Setting a counter that was started again")
                setback.append(qn)
            elif l is not None and r is not None and l != r:
                n = abs(l - r) // max(abs(inc), 1)
                ahead.append("%s (%d to %d ahead)" % (qn, n, n + 32 + max(cache, 1)))
            elif l is not None and r is None:
                ahead.append("%s (it had handed out no number yet)" % qn)
    except (PgTrashError, ValueError) as e:
        rep.setdefault("shape", []).append({
            "database": dbname,
            "why": "its counters could not be looked at (%s); one that was started again or set back since that moment "
                   "may hand out a number that is in use" % str(e).strip()[-200:]})
        return
    if setback:
        rep.setdefault("counters", []).append({"database": dbname, "counters": setback, "why": COUNTER_WHY})
    if ahead:
        rep.setdefault("counters", []).append({"database": dbname, "counters": ahead, "why": COUNTER_LEFT})


def _closed_while_filling(script, qd):
    """Put one line into the script that makes a database again: right after the database is made, and before
    anything is put into it, its limit of connections is set to 0.  True when the line went in."""
    try:
        with open(script) as f:
            lines = f.readlines()
        for i, ln in enumerate(lines):
            if ln.startswith("\\connect "):
                lines.insert(i, "ALTER DATABASE %s CONNECTION LIMIT 0;\n" % qd)
                with open(script, "w") as f:
                    f.writelines(lines)
                return True
    except OSError:
        pass
    return False


def _note_locked(rep, t):
    """The earliest moment at which this run closed a database or locked the tables it refills.  A take-back of the
    go-back goes to that moment: everything this run changed was still untouched then."""
    cur = _CAUGHT.get("locked_at")
    rep["locked_at"] = _CAUGHT["locked_at"] = round(t if cur is None else min(cur, t), 6)


def _move_aside(dbname, was, adm):
    """Give the database another name, and return the moment it was closed (seconds on the server's clock; None
    when the rename is done and the moment could not be read).

    One session of ours renames it inside a transaction.  The rename first takes the database's own lock: from
    then on a program that connects waits, and is told afterwards that the database is not there.  Then the
    server waits (up to 5 s, its own rule) for the sessions inside to leave, and we end them from here meanwhile.
    The moment is read once nobody is inside and nobody can get in, and BEFORE the rename is made final.  So the
    change log replayed up to that moment has the database under its own name, open, holding every row a program
    was told is saved, and none of ours: that is where a take-back of this go-back goes (_note_locked).
    (Before, the database was first marked as taking no connections.  That mark was itself a change in the log,
    made before the last programs were out, so no moment had both all their rows and an open database.)

    Raises PgTrashError when it could not be moved; then nothing about it was changed."""
    # The moment is read 2 ms after the last program left and 5 ms before the rename is made final, so it lies
    # strictly between the last row a program saved and our first change, whichever way a replay treats a stamp
    # that is exactly equal to its target (ours stops just before one: recovery_target_inclusive = false).
    sql = ("begin;\n"
           "alter database %s rename to %s;\n"
           "select pg_sleep(0.002);\n"
           "select 'closed_at=' || (extract(epoch from clock_timestamp()))::numeric(20,6);\n"
           "select pg_sleep(0.005);\n"
           "commit;\n" % (_qi(dbname), _qi(was)))
    kick = ["psql", "-X", "-q", "-At", "-d", _dbarg(adm), "-c",
            "select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()" % _q(dbname)]
    last = "no details"
    for _try in range(3):
        run(kick, check=False)
        try:
            p = subprocess.Popen(_as_pg(["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", _dbarg(adm)]),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 cwd="/", env=_env())
        except FileNotFoundError as e:
            raise PgTrashError("A needed program is missing (%s)." % e.filename)
        out = err = ""
        try:
            try:
                p.stdin.write(sql)
                p.stdin.close()
            except OSError:
                pass
            t_end = time.time() + 30
            while p.poll() is None:
                if time.time() > t_end:
                    p.kill()
                    break
                run(kick, check=False)
                time.sleep(0.05)
            out, err = p.stdout.read(), p.stderr.read()
        finally:
            for f in (p.stdout, p.stderr):
                try:
                    f.close()
                except OSError:
                    pass
            p.wait()
        m = re.search(r"closed_at=([0-9]+(?:\.[0-9]+)?)", out or "")
        if p.returncode == 0 and m:
            return float(m.group(1))
        try:
            if _db_there(was, adm) and not _db_there(dbname, adm):
                return None                     # renamed after all (our session was cut off after it was made final)
        except PgTrashError:
            pass
        last = (err or out or "").strip()[-200:] or "no details"
    raise PgTrashError(last)


def _rows_notes(rep):
    """In plain words, for every database put back whole: what became of the rows programs saved in it while the
    go-back ran.  They are in the file of how it was just now.  A take-back goes to the earliest moment this run
    closed or locked anything, so it returns them for the database closed at that moment and for no other."""
    la = rep.get("locked_at")
    for x in rep.get("rebuilt") or []:
        if x.get("was_gone") or not x.get("saved"):
            continue
        c = x.get("closed_at") if x.get("closed_exact") else None
        if c and la and c <= la + 0.000002:
            x["rows_back"] = True
            x["rows_note"] = ("Rows that programs saved in it while this go-back ran, until it was closed at %s, are in "
                              "that file too, and taking this go-back back returns them." % _clock(c, True))
        else:
            x["rows_back"] = False
            x["rows_note"] = ("Rows that programs saved in it while this go-back ran%s are only in that file: taking "
                              "this go-back back will not return them%s."
                              % (", until it was closed at %s," % _clock(c, True) if c else "",
                                 " (it goes to %s, when something else in this go-back was closed first)" % _clock(la, True)
                                 if (c and la) else ""))
    late = [t for t in rep.get("table_locks") or [] if la and t > la + 0.001]
    if late and not rep.get("tables_noted"):
        rep["tables_noted"] = True
        rep.setdefault("messages", []).append(
            "Tables put back one by one were locked at %s, after something else in this go-back was closed at %s. "
            "Taking this go-back back goes to the earlier moment: rows that programs saved in those tables between "
            "the two are only in the copies saved for those tables, and the take-back will not return them."
            % (_clock(max(late), True), _clock(la, True)))


def _rebuild_db(tmp, dbname, rep, words, live=True):
    """Put ONE database back whole, as it was at the moment.  The database of just now steps aside under another
    name (programs connected to it are disconnected), is saved to one file, the database is made again from the
    rebuilt old state, and only then is the one that stepped aside dropped.  live=False: it was dropped since, so
    there is nothing to move aside or save.  Returns None when done, or the reason in plain words why it was not
    done; in that case the database is as it was just now."""
    t1 = time.time()
    qd = _qi(dbname)
    # our own commands go through the database "postgres"; when that is the one being put back, through template1
    adm = "template1" if dbname == "postgres" else "postgres"
    lq = lambda s, db: psql(s, db=db)
    if _unlogged_tables(tmp.q, dbname) or (live and _unlogged_tables(lq, dbname)):
        return "it holds a table that keeps no change log (an UNLOGGED table), and the rows of such a table cannot be rebuilt"
    need = int(tmp.q("select pg_database_size(%s)" % _q(dbname)))
    now_size = int(psql("select pg_database_size(%s)" % _q(dbname))) if live else 0
    os.makedirs(SAVED, exist_ok=True)
    _chown_pg(SAVED)
    wants = {}      # disk -> [a folder on it, bytes wanted]
    for path, n in ((psql("show data_directory"), need),       # the database made again
                    (MAIN, now_size + 2 * need)):               # the file of how it was just now, the script, and our log copy growing
        w = wants.setdefault(os.stat(path).st_dev, [path, 0])
        w[1] += n
    for path, n in wants.values():
        st = os.statvfs(path)
        free = st.f_bavail * st.f_frsize
        if free < n + (256 << 20):
            return ("there is not enough room to do it safely (about %d MB wanted on the disk that holds %s, %d MB free)"
                    % ((n + (256 << 20)) >> 20, path, free >> 20))
    before, live_oid = None, None
    if live:
        try:
            live_oid = int(psql("select oid from pg_database where datname = %s" % _q(dbname)))
            before = _counters(lq, dbname)
        except (PgTrashError, ValueError):
            before, live_oid = None, None            # then every counter is named afterwards
    ts = int(time.time())
    was = "%s__sk_was_%d" % (dbname[:40], ts)
    qw = _qi(was)
    saved = None
    # the steps are written down before the first one is taken: if this run is killed between them, `sk status`
    # says so, and `sudo sk back --finish` or the next go-back gives the database its name back (_mend_putback)
    mark = {"db": dbname, "was": was if live else None, "ts": ts, "step": "aside", "pid": os.getpid(),
            "start": _proc_start(os.getpid())}
    try:
        _note_putback(mark)
    except OSError as e:
        return "its steps could not be written down first (%s), so nothing was begun" % str(e)[-120:]
    closed_at, t_pre = None, time.time()       # t_pre: nothing of this database was touched yet
    if live:
        try:
            closed_at = _move_aside(dbname, was, adm)
        except PgTrashError as e:
            _forget_putback()
            return "programs kept it open, so it could not be moved aside (%s)" % str(e)[-200:]
    try:
        if live:
            saved = "%s/%s-whole-%d.dump" % (SAVED, re.sub(r"[^A-Za-z0-9_.-]", "_", dbname), ts)
            run(["pg_dump", "-Fc", "-d", _dbarg(was), "-f", saved], what="Saving database %s as it was just now" % dbname, timeout=7200)
            _save_how(saved, _load_cmd(saved))
        script = "%s/create-%d.sql" % (tmp.dir, ts)
        run(["pg_dump", "--create", "-h", tmp.sock, "-p", str(tmp.port), "-d", _dbarg(dbname), "-f", script],
            what="Reading database %s from the rebuilt copy" % dbname, timeout=7200)
        # While it is being filled, nobody but us gets in: a program that came back at once would find a database
        # with half its tables, and a row it wrote there could make the filling fail.  (A limit of 0 keeps
        # ordinary programs out; the server's own administrator account is not counted, and that is us.)
        limit = tmp.q("select datconnlimit from pg_database where datname = %s" % _q(dbname)).strip() or "-1"
        closed = _closed_while_filling(script, qd)
        run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", adm, "-f", script],
            what="Making database %s again as it was" % dbname, timeout=7200)
        if closed:
            psql("alter database %s connection limit %d" % (qd, int(limit)), db=adm)
        try:
            _note_putback(dict(mark, step="made"))
        except OSError:
            pass          # then a kill from here on is mended as "half made": the database of just now gets its name back
    except (PgTrashError, ValueError) as e:
        # take away what was half made and give the database of just now its name back; nothing in it was touched.
        # A program may have connected to the half-made one already: WITH (FORCE) disconnects it (PostgreSQL 13 on).
        if run(["psql", "-X", "-q", "-d", adm, "-c", "drop database if exists %s with (force)" % qd], check=False).returncode != 0:
            run(["psql", "-X", "-q", "-d", adm, "-c", "drop database if exists %s" % qd], check=False)
        if live:
            try:
                psql("alter database %s rename to %s" % (qw, qd), db=adm)
            except PgTrashError as e2:
                raise PgTrashError("Database %s could not be made again as it was (%s), and giving the database of just now "
                                   "its name back failed too (%s). It is whole, under the name %s. To give it its name "
                                   "back: ALTER DATABASE %s RENAME TO %s" % (dbname, str(e)[-300:], str(e2)[-200:], was, qw, qd))
            _forget_putback()
            return "making it again failed, so the database of just now was given its name back (%s)" % str(e)[-300:]
        _forget_putback()
        return "making it again failed (%s)" % str(e)[-300:]
    try:
        _counters_back(dbname, before, live_oid, rep)
    except (PgTrashError, ValueError) as e:
        rep.setdefault("counters", []).append({"database": dbname, "counters": ["all of them"],
                                               "why": "they could not be looked at after it was made again (%s); " % str(e)[-160:] + COUNTER_WHY})
    left = None
    if live:
        if run(["psql", "-X", "-q", "-d", adm, "-c", "drop database %s with (force)" % qw], check=False).returncode != 0:
            p = run(["psql", "-X", "-q", "-d", adm, "-c", "drop database %s" % qw], check=False)
            if p.returncode != 0:
                left = (p.stderr or p.stdout).strip()[-200:]
    refresh_names()
    if left is not None:
        # the database is back as it was, but the one of just now is still there under its other name: said, exit 1
        rep.setdefault("shape", []).append({
            "database": dbname,
            "why": "it was put back whole, but the database of just now could not be dropped afterwards and is still "
                   "there under the name %s (%s). Drop it when you no longer need it: DROP DATABASE %s" % (was, left, qw)})
    _forget_putback()
    rep.setdefault("rebuilt", []).append({"database": dbname, "what": words, "saved": saved, "was_gone": not live,
                                          "how": _load_cmd(saved) if saved else None,
                                          "closed_at": round(closed_at if closed_at is not None else t_pre, 6),
                                          "closed_exact": closed_at is not None,
                                          "seconds": round(time.time() - t1, 2)})
    # Where a take-back of this go-back goes: the moment this database was closed.  When that could not be read
    # (or the database was gone and was only made again) the time just before we began on it stands in: nothing
    # of ours had changed then either, it is only earlier than it had to be.
    _note_locked(rep, closed_at if closed_at is not None else t_pre)
    _CAUGHT["swapped"] = True                  # if the run stops later, the reply still carries the moment
    return None


# what the table-by-table road can make again when a table is gone: the table and what hangs on it
_TABLE_ROAD = ("TABLE", "INDEX", "CONSTRAINT", "FK CONSTRAINT", "DEFAULT", "SEQUENCE", "SEQUENCE OWNED BY", "ACL",
               "COMMENT", "TRIGGER")


def _back_plan(tmp, dbname, info, rep, same=True):
    """A go-back to a moment for one database, first half: which road it takes.  Nothing is changed here.
    When only rows are concerned, and tables that are gone, the tables are put back one by one and nobody is
    disconnected.  When something was MADE or CHANGED in its shape since the moment (a new table or index, a
    dropped column), when something other than a table is gone (a view, a schema), when the table road leaves the
    shape different, or when the database is not the same one as then (same=False: it was dropped and made again),
    the database is put back whole.  -> what _back_run needs; "plan" is the table road's plan, or None."""
    _note_added(tmp, dbname, info)
    road = {"db": dbname, "info": info, "same": same, "old": None, "diff": None, "whole": False, "err": None, "plan": None}
    try:
        road["old"] = _shape(dbname, tmp)
        road["diff"] = _shape_diff(road["old"], _shape(dbname))
    except PgTrashError as e:
        road["err"] = str(e)
        road["plan"] = _restore_plan(tmp, dbname, info, rep)
        return road
    made, gone, changed = road["diff"]
    road["whole"] = (not same) or bool(made or changed) or any(k[0] not in _TABLE_ROAD for k in gone)
    if not road["whole"]:
        road["plan"] = _restore_plan(tmp, dbname, info, rep)
    return road


def _back_run(tmp, road, rep):
    """Second half: after the tables of the table road were refilled (_swap_all), the rest of this database."""
    dbname, info, same, old, whole = road["db"], road["info"], road["same"], road["old"], road["whole"]
    if road["err"] is not None:
        _restore_finish(tmp, road["plan"], rep)
        _counters_road(tmp, dbname, rep)
        rep.setdefault("shape", []).append({
            "database": dbname,
            "why": "its tables, columns and indexes could not be compared with how they were (%s); only rows were "
                   "looked at" % road["err"][-200:]})
        return
    made, gone, changed = road["diff"]
    if not whole:
        _restore_finish(tmp, road["plan"], rep)
        if not gone:
            _counters_road(tmp, dbname, rep)
            return
        made, gone, changed = _shape_diff(old, _shape(dbname))
        if not (made or gone or changed):
            _counters_road(tmp, dbname, rep)
            return
    words = _shape_words(made, gone, changed) or "it is not the same database as then: it was dropped and made again since"
    why = _rebuild_db(tmp, dbname, rep, words)
    if why is None:
        return
    if whole:
        _restore_db(tmp, dbname, info, rep)         # what can still be done table by table
    _counters_road(tmp, dbname, rep)
    if whole:
        made, gone, changed = _shape_diff(old, _shape(dbname))
        if same and not (made or gone or changed):
            return
        words = _shape_words(made, gone, changed) or words
    rep.setdefault("shape", []).append({
        "database": dbname,
        "why": "it is not as it was at that moment (%s), and it could not be put back whole: %s" % (words, why)})


def _resolve(tmp, dbname, fn):
    """filenode (from before the damage) -> (table oid, quoted name) or None; looked up in the temp copy,
    or in the live database when tmp is None."""
    sql = ("select t.oid, format('%%I.%%I', n.nspname, t.relname) from pg_class c "
           "join pg_class t on t.oid = case c.relkind when 'i' then (select indrelid from pg_index where indexrelid = c.oid) "
           "when 't' then (select p.oid from pg_class p where p.reltoastrelid = c.oid) else c.oid end "
           "join pg_namespace n on n.oid = t.relnamespace "
           "where c.relfilenode = %d and t.relkind in ('r','p') and n.nspname not in ('pg_catalog','information_schema') limit 1" % fn)
    r = tmp.q(sql, db=dbname) if tmp is not None else psql(sql, db=dbname)
    if not r:
        return None
    oid, qn = r.split("|", 1)
    return oid, qn


SEP = "\x1f"


def _arr(qns):
    return "array[%s]::regclass[]" % ",".join(_q(q) for q in qns)


def _rules_lost(tmp, dbname, missing):
    """Rules in OTHER tables that pointed at the lost tables (foreign keys): DROP ... CASCADE takes them along and
    the lost table's own dump does not hold them.  -> [(table, rule name, definition)] as they were."""
    if not missing:
        return []
    out = tmp.q("select c.conrelid::regclass::text || E'\\x1f' || c.conname || E'\\x1f' || pg_get_constraintdef(c.oid) "
                "from pg_constraint c where c.contype = 'f' and c.conparentid = 0 and c.confrelid = any(%s) "
                "and not (c.conrelid = any(%s))" % (_arr(missing), _arr(missing)), db=dbname)
    return [tuple(line.split(SEP, 2)) for line in out.splitlines() if line.count(SEP) == 2]


def _rules_back(dbname, lost, rep):
    for tbl, name, definition in lost:
        try:
            if psql("select to_regclass(%s) is not null" % _q(tbl), db=dbname) != "t":
                continue                       # that table is gone too and was not ours to bring back
            if psql("select count(*) from pg_constraint where conrelid = %s::regclass and conname = %s" % (_q(tbl), _q(name)),
                    db=dbname) != "0":
                continue
            psql("alter table %s add constraint %s %s" % (tbl, '"' + name.replace('"', '""') + '"', definition), db=dbname,
                 what="Putting a rule between two tables back")
            rep["messages"].append("The rule %s on table %s (rows must point at a row that exists) was put back." % (name, tbl))
        except PgTrashError as e:
            rep.setdefault("loose", []).append({
                "database": dbname, "table": tbl, "rule": name,
                "why": "the rule %s (rows must point at a row that exists) was taken away with the lost table and could not "
                       "be put back: %s" % (name, str(e).strip().splitlines()[-1][-300:])})


def _rows_loose(dbname, restored, rep):
    """Old rows went back with the database's own checks switched off (they are old rows, not new work).  So look
    afterwards: every rule that touches a restored table, count the rows that now point at nothing, and say so."""
    if not restored:
        return
    out = psql("select c.conname || E'\\x1f' || c.conrelid::regclass::text || E'\\x1f' || c.confrelid::regclass::text || E'\\x1f' || "
               "(select string_agg(format('c.%%I = p.%%I', a.attname, b.attname), ' and ' order by k.ord) "
               " from unnest(c.conkey, c.confkey) with ordinality k(ck, fk, ord) "
               " join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.ck "
               " join pg_attribute b on b.attrelid = c.confrelid and b.attnum = k.fk) || E'\\x1f' || "
               "(select string_agg(format('c.%%I is not null', a.attname), ' and ' order by k.ord) "
               " from unnest(c.conkey) with ordinality k(ck, ord) "
               " join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.ck) "
               "from pg_constraint c where c.contype = 'f' and c.conparentid = 0 "
               "and (c.conrelid = any(%s) or c.confrelid = any(%s))" % (_arr(restored), _arr(restored)), db=dbname)
    for line in out.splitlines():
        if line.count(SEP) != 4:
            continue
        name, child, parent, match, filled = line.split(SEP)
        try:
            n = int(psql("select count(*) from %s c where %s and not exists (select 1 from %s p where %s)"
                         % (child, filled, parent, match), db=dbname, what="Checking the rows that point at other rows"))
        except (PgTrashError, ValueError):
            rep["messages"].append("Could not check whether rows of %s still point at rows of %s that exist." % (child, parent))
            continue
        if n:
            rep.setdefault("loose", []).append({
                "database": dbname, "table": child, "rule": name, "rows": n,
                "why": "%d row%s of %s now point%s at rows of %s that are not there (the tables were put back as they were; "
                       "these rows were made or changed since). Nothing was removed: look at them before you rely on this "
                       "table." % (n, "" if n == 1 else "s", child, "s" if n == 1 else "", parent)})


def _restore_plan(tmp, dbname, info, rep):
    """The table road in one database, first part: which tables are gone and will be made again, and which are
    there and will have their old rows put back.  Nothing is changed here."""
    tables = {}  # qname -> {"deleted": bool}
    for fn in info["del"]:
        r = _resolve(tmp, dbname, fn)
        if r:
            tables.setdefault(r[1], {"deleted": False, "rels_only": True})["deleted"] = True
    for fn in info["rels"]:
        r = _resolve(tmp, dbname, fn)
        if r:
            tables.setdefault(r[1], {"deleted": False, "rels_only": True})
    # rows were added since the moment: the table goes back as it was, like a folder that got new files.  The file
    # number may be a new one (the table was emptied or rewritten since), so the table is then found by its name.
    for fn in sorted(info.get("add") or ()):
        r = _resolve(tmp, dbname, fn)
        if not r:
            try:
                lv = _resolve(None, dbname, fn)
            except PgTrashError:
                lv = None
            if not lv:
                continue                      # made and dropped again since: nothing of it is there now
            if tmp.q("select to_regclass(%s) is not null" % _q(lv[1]), db=dbname) == "t":
                r = lv
            else:
                if lv[1] not in [x["table"] for x in rep.setdefault("made_since", []) if x["database"] == dbname]:
                    rep["made_since"].append({"database": dbname, "table": lv[1],
                                              "why": "this table was made after that moment; it was left as it is, rows and all"})
                continue
        tables.setdefault(r[1], {"deleted": False, "rels_only": True})["added"] = True
    # which exist live
    missing, present = [], []
    for qn in sorted(tables):
        ex = psql("select to_regclass(%s) is not null" % _q(qn), db=dbname)
        (present if ex == "t" else missing).append(qn)

    lost_rules = _rules_lost(tmp, dbname, missing)
    swaps = []
    for qn in present:
        old_n = int(tmp.q("select count(*) from %s" % qn, db=dbname))
        live_n = int(psql("select count(*) from %s" % qn, db=dbname))
        if _cols(tmp.q, qn, dbname) != _cols(lambda s, db: psql(s, db=db), qn, dbname):
            rep["messages"].append("Table %s exists but its columns changed since; left alone (the old rows would not fit)." % qn)
            rep["tables"].append({"database": dbname, "table": qn, "action": "skipped: columns differ", "rows": live_n, "seconds": 0})
            continue
        if not tables[qn]["deleted"] and not tables[qn].get("added") and old_n <= live_n:
            continue  # only a file rewrite (e.g. VACUUM FULL): nothing was lost
        if old_n == live_n and tables[qn]["deleted"] and live_n == 0:
            continue
        # Old rows go back as they were: no triggers of the application fire for them.  A table that other tables
        # point at cannot be emptied in one stroke, so its rows are removed one by one instead.
        refd = psql("select count(*) from pg_constraint where contype = 'f' and confrelid = %s::regclass and conrelid <> confrelid" % _q(qn), db=dbname)
        hsql, old_hash, why_not = _copy_hash(tmp, qn, dbname, old_n)
        swaps.append({"qn": qn, "old_n": old_n, "empty": "TRUNCATE %s;\n" % qn if refd == "0" else "DELETE FROM %s;\n" % qn,
                      "hash_sql": hsql, "old_hash": old_hash, "unchecked": why_not})
    return {"db": dbname, "missing": missing, "lost_rules": lost_rules, "swaps": swaps, "restored": []}


def _made_again(tmp, plan, rep):
    """Tables that are gone are made again from the rebuilt copy, rows and all.  This comes AFTER the refill of the
    tables that are there: everything a go-back changes has to lie after the moment its tables were locked
    (_swap_all), or a take-back of the go-back would find the made-again table "already there" and leave it."""
    dbname, missing = plan["db"], plan["missing"]
    if missing:
        t1 = time.time()
        schemas = sorted({q.split(".")[0].strip('"') for q in missing})
        for s in schemas:
            psql("create schema if not exists %s" % ('"' + s.replace('"', '""') + '"'), db=dbname)
        argv = ["pg_dump", "-h", tmp.sock, "-p", str(tmp.port), "-d", _dbarg(dbname)]
        madeseqs = []
        for qn in missing:
            argv += ["-t", qn]
            for sq in tmp.q("select format('%%I.%%I', n.nspname, s.relname) from pg_class s join pg_depend d on d.objid = s.oid "
                            "and d.classid = 'pg_class'::regclass and d.refclassid = 'pg_class'::regclass and d.deptype in ('a','i') "
                            "join pg_namespace n on n.oid = s.relnamespace where s.relkind = 'S' and d.refobjid = %s::regclass" % _q(qn),
                            db=dbname).splitlines():
                argv += ["-t", sq]
                madeseqs.append(sq)
        dump = run(argv, what="Reading the lost tables from the rebuilt copy")
        run(["psql", "-X", "-q", "-1", "-v", "ON_ERROR_STOP=1", "-d", _dbarg(dbname)], input=dump.stdout,
            what="Putting the lost tables back (a table that points at another missing table may be the cause)")
        secs = round(time.time() - t1, 2)
        for qn in missing:
            n = int(psql("select count(*) from %s" % qn, db=dbname))
            row = {"database": dbname, "table": qn, "action": "recreated", "rows": n, "seconds": round(secs / len(missing), 2)}
            want_n = int(tmp.q("select count(*) from %s" % qn, db=dbname))
            hsql, want_h, why_not = _copy_hash(tmp, qn, dbname, want_n)
            got_h = None
            if want_h is not None:
                try:
                    got_h = psql(hsql, db=dbname) or None
                except PgTrashError:
                    got_h = None
            _judge_table(row, qn, dbname, want_n, n, want_h, got_h, why_not, rep)
            rep["tables"].append(row)
        if madeseqs:
            # a counter made again together with its table is known from the log alone
            rep.setdefault("counters", []).append({"database": dbname, "counters": sorted(set(madeseqs)), "why": COUNTER_WHY})



def _end_sessions(sess):
    """End sessions of ours that wait for a lock or were fed half-way.  On the server first: a session that waits
    for a lock does not notice that its program is gone, and while it waits everybody else queues behind it."""
    pids = [str(s["pid"]) for s in sess if s.get("pid")]
    if pids:
        try:
            run(["psql", "-X", "-q", "-At", "-d", "postgres", "-c",
                 "select pg_terminate_backend(p) from unnest(array[%s]::int[]) p" % ",".join(pids)], check=False, timeout=15)
        except PgTrashError:
            pass
    for s in sess:
        try:
            s["p"].kill()
        except OSError:
            pass
        try:
            s["p"].stdin.close()
        except OSError:
            pass
        s["p"].wait()


def _deadlock_words(s, said, tail):
    """The server ended OUR session to break a deadlock: another program held a table we were waiting for, and was
    itself waiting for a table we had locked already.  That took the server about a second, not our own limit, so
    the sentence has no seconds in it.  The table and the program are read from the server's own detail line
    ("Process A waits for ... on relation R of database D; blocked by process B"); when it cannot be read (the
    server speaks another language) they are left unnamed."""
    db = s["plan"]["db"]
    tbl, who = None, "another program"
    found = re.findall(r"Process (\d+) waits for \w+ on relation (\d+) of database \d+; blocked by process (\d+)", said)
    ours = [f for f in found if s.get("pid") and f[0] == str(s["pid"])] or found[:1]
    if ours:
        _mine, rel, other = ours[0]
        try:
            out = psql("select coalesce((select c.oid::regclass::text from pg_class c where c.oid = %s), '') || E'\\x1f' || "
                       "coalesce((select coalesce(a.application_name, '') || E'\\x1f' || coalesce(a.usename::text, '') "
                       "from pg_stat_activity a where a.pid = %s), E'\\x1f')" % (rel, other), db=db)
        except PgTrashError:
            out = ""
        if out.count(SEP) == 2:
            tbl, app, usr = out.split(SEP)
            who = "another program (%s%sprocess %s of the database server)" % (
                (app + ", ") if app else "", ("user %s, " % usr) if usr else "", other)
        else:
            who = "another program (process %s of the database server)" % other
    return ("%s in database %s is in use by %s. That program was at the same moment waiting for a table this go-back "
            "had already locked, so neither could go on, and the database server stopped the go-back's side.%s"
            % (("Table %s" % tbl) if tbl else "A table to put back", db, who, tail))


def _lock_refusal(sess, dead):
    """The words of the refusal when not every table could be locked in time.  The table that is waited for and the
    program that holds it are named when the server can tell."""
    tail = (" The go-back did not start on the databases: nothing in them was changed. Type the same command again "
            "when that program is done.")
    for s in dead:
        s["err"].seek(0)
        said = s["err"].read().decode("utf-8", "replace").strip()
        if "lock timeout" not in said and "deadlock" not in said:
            return ("The tables of database %s could not be locked for the go-back.%s%s%s"
                    % (s["plan"]["db"], tail, TOOL_SAID, said[-400:] or "no details"))
        if "deadlock detected" in said:
            return _deadlock_words(s, said, tail)
    for s in sess:
        if not s.get("pid") or s["p"].poll() is not None or os.path.exists(s["flag"]):
            continue
        try:
            out = psql("select l.relation::regclass::text || E'\\x1f' || coalesce(a.application_name, '') || E'\\x1f' || "
                       "coalesce(a.usename::text, '') || E'\\x1f' || coalesce(a.pid::text, '') || E'\\x1f' || "
                       "coalesce(extract(epoch from clock_timestamp() - a.xact_start)::int::text, '') "
                       "from pg_locks l left join lateral unnest(pg_blocking_pids(l.pid)) b(pid) on true "
                       "left join pg_stat_activity a on a.pid = b.pid "
                       "where l.pid = %d and not l.granted and l.locktype = 'relation' limit 1" % s["pid"], db=s["plan"]["db"])
        except PgTrashError:
            out = ""
        if out.count(SEP) == 4:
            tbl, app, usr, pid, age = out.split(SEP)
            who = "another program"
            if pid:
                who = "another program (%s%sprocess %s of the database server%s)" % (
                    (app + ", ") if app else "", ("user %s, " % usr) if usr else "", pid,
                    (", in a transaction open for %s seconds" % age) if age else "")
            return ("Table %s in database %s is in use by %s, which did not let go of it within %d seconds.%s"
                    % (tbl, s["plan"]["db"], who, int(LOCK_WAIT), tail))
    dbs = sorted({s["plan"]["db"] for s in (dead or sess)})
    return ("The tables to put back in database%s %s are in use by another program, which did not let go of them "
            "within %d seconds.%s" % ("" if len(dbs) == 1 else "s", ", ".join(dbs), int(LOCK_WAIT), tail))


def _swap_all(tmp, plans, rep, first=True):
    """Put the old rows back into every planned table, in all the databases of this go-back.

    Every table is locked BEFORE the first one is touched (one session per database), and the moment at which all
    of them were locked goes into the report as "locked_at".  A take-back of this go-back goes back to that
    moment: a row another program saved before it is in the tables as they were then, and a row saved after it
    waited for the lock and landed in the refilled table.  (Before, each table was locked when its turn came, in
    a transaction of its own, and the take-back went to the go-back's bookmark, which is seconds older: a row
    saved in between was taken out by the go-back and was not in the take-back either.  The examiner's PG26.)

    The wait for the locks has a limit, LOCK_WAIT.  When it runs out our sessions are ended and the go-back
    refuses: nothing in any database was changed.  Within one database the refills are one transaction: all of
    its tables are put back, or none.

    first=False: a later call, after this go-back already changed something (a database could not be put back
    whole and its tables are done one by one instead).  Its lock moment is written down like the first call's
    (decided 12 Nov), and the EARLIEST moment of the run stands (_note_locked): when this call is
    the first thing the go-back changed, a take-back goes to its lock; when something was closed or locked
    before it, the take-back goes there, and the reply says that rows saved in these tables in between are only
    in the copies saved for them (_rows_notes)."""
    plans = [p for p in plans if p["swaps"]]
    if not plans:
        return
    os.makedirs(SAVED, exist_ok=True)
    _chown_pg(SAVED)
    sess, t_start = [], time.time()
    try:
        for i, p in enumerate(plans):
            tag = "%s/.swap-%d-%d" % (SAVED, os.getpid(), i)
            s = {"plan": p, "pidfile": tag + ".pid", "flag": tag + ".locked", "pid": None, "done": False,
                 "err": tempfile.TemporaryFile()}
            for f in (s["pidfile"], s["flag"]):
                try:
                    os.remove(f)
                except OSError:
                    pass
            s["p"] = subprocess.Popen(_as_pg(["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", _dbarg(p["db"])]),
                                      stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=s["err"], cwd="/", env=_env())
            sess.append(s)
            # The server's own limit is the backstop (should this program be killed while its session waits); ours,
            # below, is shorter and can still ask the server who holds the table.  Old rows go back as they were:
            # no triggers of the application fire for them (session_replication_role).
            s["p"].stdin.write(("BEGIN;\n"
                                "SET LOCAL lock_timeout = '%dms';\n"
                                "SET LOCAL session_replication_role = replica;\n"
                                "\\o '%s'\nSELECT pg_backend_pid();\n\\o\n"
                                "LOCK TABLE %s IN ACCESS EXCLUSIVE MODE;\n"
                                "\\o '%s'\n\\qecho locked\n\\o\n"
                                % (int((LOCK_WAIT + 3) * 1000), s["pidfile"], ", ".join(x["qn"] for x in p["swaps"]),
                                   s["flag"])).encode())
            s["p"].stdin.flush()
        t_wait = None
        while True:
            for s in sess:
                if s["pid"] is None:
                    try:
                        with open(s["pidfile"]) as f:
                            v = f.read().strip()
                        if v.isdigit():
                            s["pid"] = int(v)
                    except OSError:
                        pass
            if all(os.path.exists(s["flag"]) for s in sess):
                break
            if t_wait is None and all(s["pid"] for s in sess):
                t_wait = time.time()            # all of them are connected and asking: the wait for the locks begins
            dead = [s for s in sess if s["p"].poll() is not None]
            if dead or (t_wait is not None and time.time() - t_wait >= LOCK_WAIT) or (t_wait is None and time.time() - t_start >= LOCK_WAIT + 20):
                raise PgTrashError(_lock_refusal(sess, dead))
            time.sleep(0.02)
        locked_at = time.time()
        _note_locked(rep, locked_at)           # the earliest moment of the run stands; a later call never moves it
        rep.setdefault("table_locks", []).append(round(locked_at, 6))
        for s in sess:
            _swap_one(tmp, s, rep)
            s["done"] = True
            if first:
                _CAUGHT["swapped"] = True
        n = sum(len(s["plan"]["swaps"]) for s in sess)
        rep["lock_seconds"] = round(time.time() - locked_at, 1)
        rep["messages"].append("Programs reading or writing %s waited while %s put back (%.1f seconds), and what they were "
                               "saving is in %s now." % ("this table" if n == 1 else "these tables",
                                                         "it was" if n == 1 else "they were", time.time() - locked_at,
                                                         "it" if n == 1 else "them"))
    finally:
        _end_sessions([s for s in sess if not s["done"]])
        for s in sess:
            for f in (s["pidfile"], s["flag"]):
                try:
                    os.remove(f)
                except OSError:
                    pass
            s["err"].close()


def _swap_one(tmp, s, rep):
    """One database: its session holds the locks.  Each table: the copy of how it is now, checked; the emptying; the
    refill from the rebuilt copy.  Then COMMIT.  Any failure before that leaves every table of it as it was."""
    p, cons = s["plan"], s["p"]
    dbname, stamp = p["db"], int(time.time())
    bad, perr, broke = None, "", False
    for x in p["swaps"]:
        qn, t1 = x["qn"], time.time()
        # only letters, digits and _ . - get into this name, so it can stand between quotes in the \o line below
        x["aside"] = aside = "%s/%s-%s-%d.copy" % (SAVED, re.sub(r"[^A-Za-z0-9_.-]", "_", dbname),
                                                   re.sub(r"[^A-Za-z0-9_.-]", "_", qn), stamp)
        prod = subprocess.Popen(_as_pg(["psql", "-X", "-h", tmp.sock, "-p", str(tmp.port), "-d", _dbarg(dbname), "-c", "COPY %s TO STDOUT" % qn]),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd="/", env=_env())
        try:
            # The copy is checked before the table is touched: as many lines in the file as rows in the table,
            # or the transaction ends there with nothing changed (a full disk can cut a small file short
            # without any command failing).
            cons.stdin.write(("SELECT count(*) AS sk_live FROM %s \\gset\n"
                              "\\o '%s'\nCOPY %s TO STDOUT;\n\\o\n"
                              "\\set sk_file `wc -l < '%s'`\n"
                              "SELECT (:sk_live = :sk_file) AS sk_same \\gset\n"
                              "\\if :sk_same\n\\else\nSELECT 'SK_COPY_SHORT'::int;\n\\endif\n"
                              % (qn, aside, qn, aside)
                              + x["empty"] + "COPY %s FROM STDIN;\n" % qn).encode())
            shutil.copyfileobj(prod.stdout, cons.stdin)
        except OSError:
            broke = True          # the loading side went away early; its own words are read below
            prod.kill()
        perr = prod.stderr.read().decode("utf-8", "replace")
        prod.wait()
        if not broke and prod.returncode == 0:
            try:
                cons.stdin.write(b"\\.\n")
                if x.get("hash_sql"):
                    # The refilled table is read once more, in the same transaction (the table is still locked, so
                    # no program has written to it) and BEFORE the commit.  It sits in a savepoint that is rolled
                    # back to straight away: a failing or slow read (the limit is HASH_SECONDS) must never cost
                    # the refill, and its own timeout setting goes with the rollback.
                    cons.stdin.write(("\\set ON_ERROR_STOP off\nSAVEPOINT sk_hash;\nSET LOCAL statement_timeout = '%ds';\n"
                                      "\\o '%s.sum'\n%s;\n\\o\nROLLBACK TO SAVEPOINT sk_hash;\n\\set ON_ERROR_STOP on\n"
                                      % (HASH_SECONDS, aside, x["hash_sql"])).encode())
            except OSError:
                broke = True
        x["seconds"] = round(time.time() - t1, 2)
        if broke or prod.returncode != 0:
            bad = qn
            break
    if bad is None:
        try:
            cons.stdin.write(b"COMMIT;\n")
            cons.stdin.close()
        except OSError:
            broke = True
        cons.wait()
    else:
        _end_sessions([s])        # before its end-of-data mark and its COMMIT: rolled back, the tables are as they were
    s["err"].seek(0)
    cerr = s["err"].read().decode("utf-8", "replace")
    if bad is not None or broke or cons.returncode != 0:
        # the table the loading side was at is the last one whose copy was begun (it may have stopped at an
        # earlier table than the one being fed to it)
        begun = [x["qn"] for x in p["swaps"] if x.get("aside") and os.path.exists(x["aside"])]
        bad = begun[-1] if begun else (bad or p["swaps"][0]["qn"])
        for x in p["swaps"]:
            for f in (x.get("aside") or "", (x.get("aside") or "") + ".sum"):
                try:
                    os.remove(f)
                except OSError:
                    pass
        more = "" if len(p["swaps"]) == 1 else ", and so were the other tables of database %s" % dbname
        if "No space left" in cerr + perr or "SK_COPY_SHORT" in cerr:
            raise PgTrashError("A copy of table %s as it is now could not be written whole, so the table was left as it is%s. "
                               "The disk that holds ScriptKitty's copies may be full: make room and run the go-back "
                               "again (`sk space` shows what is held)." % (bad, more))
        raise PgTrashError("Restoring the rows of %s failed (nothing was changed in that table%s): %s"
                           % (bad, more.replace(", and so were", " or in"), (cerr or perr).strip()[-400:]))
    for x in p["swaps"]:
        qn, aside = x["qn"], x["aside"]
        try:
            live_n = _count_lines(aside)
        except OSError:
            live_n = 0
        if live_n > 0:
            _chown_pg(aside)
            how = _load_cmd(aside, dbname, qn)
            _save_how(aside, how)
            rep["messages"].append("Table %s held %s as it was just now; it was put back to its %s of that moment, and a "
                                   "copy of how it was just now is in %s (to see those rows again, this makes a table "
                                   "beside it and loads them: %s)." % (qn, _rows(live_n), _rows(x["old_n"]), aside, how))
        else:
            try:
                os.remove(aside)
            except OSError:
                pass
        n = int(psql("select count(*) from %s" % qn, db=dbname))
        row = {"database": dbname, "table": qn, "action": "rows restored", "rows": n,
               "seconds": x["seconds"], "replaced_live_rows": live_n}
        got_h = None
        try:
            with open(aside + ".sum") as f:
                got_h = f.read().strip() or None
        except OSError:
            pass
        try:
            os.remove(aside + ".sum")
        except OSError:
            pass
        _judge_table(row, qn, dbname, x["old_n"], n, x.get("old_hash"), got_h, x.get("unchecked"), rep)
        rep["tables"].append(row)
        p["restored"].append(qn)


# THE LIMIT of the content check.  The rows are hashed in SQL, one md5 per row, then one md5 over those in key order, on
# the rebuilt copy before anything is written and on the refilled table before the commit.  That is a full read and a
# sort of the table, twice, while the table is locked for everyone else.  Up to 2,000,000 rows (64 MB of row hashes in
# memory, a few seconds to a minute on an ordinary disk) and 1 GiB of table file are hashed; a table past either limit is
# put back and said, in so many words, not to have had its rows checked (a count is still compared).  HASH_SECONDS cuts a
# read that runs long (the table is locked meanwhile): the table then also counts as "could not be checked".
HASH_MAX_ROWS = 2000000
HASH_MAX_BYTES = 1 << 30
HASH_SECONDS = 120


def _hash_sql(qn, keys):
    """One md5 for the whole table: md5 of each row's text, joined in key order (the primary key; a table with none:
    every column as text).  Same text on both sides, because both are the same server version and the columns were
    compared before."""
    order = ", ".join(keys) if keys else "sk_t::text"
    return "SELECT md5(coalesce(string_agg(md5(sk_t::text), '' ORDER BY %s), '')) FROM %s AS sk_t" % (order, qn)


def _copy_hash(tmp, qn, dbname, n):
    """-> (sql, hash of the copy's rows, why not).  why not = plain words when the table is not hashed."""
    try:
        size = int(tmp.q("select pg_relation_size(%s::regclass)" % _q(qn), db=dbname) or 0)
        if n > HASH_MAX_ROWS or size > HASH_MAX_BYTES:
            return None, None, "too big to check its rows (%s rows, %d MB; the limit is %s rows and %d MB)" % (
                format(n, ","), size >> 20, format(HASH_MAX_ROWS, ","), HASH_MAX_BYTES >> 20)
        keys = tmp.q("select coalesce(string_agg(format('%%I', a.attname), ', ' order by k.ord), '') from pg_index i "
                     "cross join lateral unnest(i.indkey::int2[]) with ordinality k(attnum, ord) "
                     "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.attnum "
                     "where i.indrelid = %s::regclass and i.indisprimary" % _q(qn), db=dbname)
        sql = _hash_sql(qn, [k.strip() for k in keys.split(", ")] if keys else [])
        h = tmp.q(sql, db=dbname)
        if not re.fullmatch(r"[0-9a-f]{32}", h or ""):
            return None, None, "its rows could not be read to check them"
        return sql, h, None
    except PgTrashError:
        return None, None, "its rows could not be read to check them"


def _copy_when(rep):
    """' from 14:02' (the moment asked for, in this machine's clock) or '' when the go-back was by number."""
    t = rep.get("target_time")
    if t:
        try:
            d = datetime.datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
            return " from " + d.astimezone().strftime("%H:%M")
        except ValueError:
            pass
    return ""


def _rows(n):
    """"1 row" / "N rows" (round 6: count sentences agree with their number)."""
    return "1 row" if n == 1 else "%d rows" % n


def _tbl_words(table, db):
    t = table[len("public."):] if table.startswith("public.") else table
    return "%s in %s" % (t, db) if db else t


def _judge_table(row, qn, dbname, want_n, n, want_h, got_h, unchecked, rep):
    """Put the verdict on a table's row of the report: "mismatch" (not restored, named), or, when the rows could not
    be compared, a note that says so ("put back; ..."), never a bare "back"."""
    why = rows_differ(qn, want_n, n, want_h, got_h, db=dbname, when=_copy_when(rep))
    if why:
        row["mismatch"] = why
        return
    if want_h is None or got_h is None:
        row["unchecked"] = unchecked or "its rows could not be read again to check them"
        rep["messages"].append("%s: put back; %s" % (_tbl_words(qn, dbname), row["unchecked"]))
    else:
        row["checked_rows"] = True


def rows_differ(table, want, got, want_hash=None, got_hash=None, db=None, when=""):
    """THE RULE (16 Nov): a table is "restored" only when it holds what the copy it came from held.  Two
    steps.  The row count (the copy's, read from the rebuilt copy before anything was written, against the live table
    after the refill), then, when both hashes are given, the rows themselves (_hash_sql).  A table too big to hash
    comes with no hash: its count is compared and the caller says it was not checked further.  -> None when equal,
    else the plain words (a table the adapter reports as not restored)."""
    if want != got:
        return ("%s came back different from the copy: the copy held %s and the table now holds %d" % (table, _rows(want), got))
    if want_hash is not None and got_hash is not None and want_hash != got_hash:
        return ("%s came back different from the copy%s: it holds the same %s, but %s not the copy's"
                % (_tbl_words(table, db), when, "row" if want == 1 else "%d rows" % want,
                   "its values are" if want == 1 else "their values are"))
    return None


def _restore_finish(tmp, plan, rep):
    """The table road, last part, after the refills: tables that are gone are made again, rules between tables are
    put back, and rows that now point at nothing are counted and said."""
    _made_again(tmp, plan, rep)
    _rules_back(plan["db"], plan["lost_rules"], rep)
    _rows_loose(plan["db"], plan["restored"], rep)


def _restore_db(tmp, dbname, info, rep):
    """The table road for one database on its own (used where a database could not be put back whole)."""
    plan = _restore_plan(tmp, dbname, info, rep)
    _swap_all(tmp, [plan], rep, first=False)
    _restore_finish(tmp, plan, rep)


def _plain(rep, db):
    _rows_notes(rep)
    lines = []
    if rep["tables"]:
        lines.append("Undo finished in %s seconds. Rebuilding the old state took %s seconds." % (rep["seconds"], rep.get("rebuild_seconds")))
        for t in rep["tables"]:
            lines.append("  %s.%s: %s, %s now there." % (t["database"], t["table"], t["action"], _rows(t["rows"])))
    for m in rep["messages"]:
        lines.append("Note: " + m)
    for x in rep.get("loose") or []:
        lines.append("Look at this: %s.%s: %s" % (x["database"], x["table"], x["why"]))
    for x in rep.get("made_since") or []:
        lines.append("Left in place: %s%s: %s" % (x["database"], ("." + x["table"]) if x.get("table") else "", x["why"]))
    for x in rep.get("rebuilt") or []:
        if x.get("was_gone"):
            lines.append("Database %s was dropped since that moment; it was made again as it was, in %s seconds."
                         % (x["database"], x["seconds"]))
        else:
            lines.append("Database %s was put back whole in %s seconds (%s). Programs connected to it were disconnected. "
                         "How it was just now is saved in %s (to see it again, this makes a database beside it and loads "
                         "the copy: %s).%s"
                         % (x["database"], x["seconds"], x["what"], x["saved"], x.get("how") or _load_cmd(x["saved"]),
                            (" " + x["rows_note"]) if x.get("rows_note") else ""))
    for x in rep.get("unlogged") or []:
        lines.append("Could not look into: database %s, %s: %s" % (x["database"], ", ".join(x["tables"]), x["why"]))
    for x in rep.get("counters") or []:
        lines.append("Note: database %s, counter %s: %s" % (x["database"], ", ".join(x["counters"]), x["why"]))
    for x in rep.get("shape") or []:
        lines.append("Look at this: database %s: %s" % (x["database"], x["why"]))
    if rep.get("gap"):
        lines.append("Not looked at: " + rep["gap"]["say"] + ".")
    lines.append("Bytes held by the trash can (base backup + saved log): %d." % rep["bytes_held"])
    return "\n".join(lines)


def drop_slot():
    """Let go of the live server's change log: drop our slot. Run by the uninstall, after the copier is stopped:
    a slot left behind makes Postgres keep every change-log file from then on, until its disk is full."""
    try:
        if _server_up() and _slot_there():
            psql("select pg_drop_replication_slot('%s')" % SLOT)
            return True
    except (PgTrashError, OSError, subprocess.SubprocessError):
        pass
    return False


def reset():
    """Undo setup(): stop and disable the copier, drop its slot, delete the saved copy. Never fails loudly."""
    done = []
    try:
        p = subprocess.run(["systemctl", "disable", "--now", UNIT], capture_output=True, text=True, cwd="/", timeout=60)
        if p.returncode == 0:
            done.append("stopped and disabled " + UNIT)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        if _server_up():
            if psql("select count(*) from pg_replication_slots where slot_name = '%s'" % SLOT).strip() not in ("", "0"):
                psql("select pg_drop_replication_slot('%s')" % SLOT)
                done.append("dropped replication slot " + SLOT)
    except (PgTrashError, OSError, subprocess.SubprocessError):
        pass
    try:
        if os.path.exists(ROOT):
            shutil.rmtree(ROOT, ignore_errors=True)
            done.append("deleted " + ROOT)
    except OSError:
        pass
    return done


# ----------------------------------------------------------------------------- command line

def _plain_change(r):
    if r.get("kind") in ("note", "gap"):
        return "Note: " + r["text"]
    when = r["commit_time"]
    if r["kind"] == "unlogged":
        return "(no time)  %s in %s keeps no change log (UNLOGGED): what happens in it cannot be seen here" % (
            ", ".join(r["tables"]), r["database"])
    if r["kind"] == "dbdrop":
        return "%s  since then database %s was dropped" % (when, r["database"])
    if r["kind"] == "counter":
        return "%s  since then a counter was moved in %s: %s" % (when, r["database"], ", ".join(r["counters"]))
    if r["kind"] == "shape":
        return "%s  since then something that holds the shape of %s was written (tables, columns, indexes, views)" % (when, r["database"])
    if r["kind"] == "add":
        return "%s  since then rows were added in %s: %s" % (when, r["database"], ", ".join(
            "%d to %s" % (n, t) for t, n in sorted(r["rows_added"].items())))
    if r["kind"] == "delete":
        parts = ", ".join("%d row(s) from %s" % (n, t) for t, n in r["rows_deleted"].items())
        return "%s  transaction %d in %s deleted %s" % (when, r["xid"], r["database"], parts)
    if r["kind"] == "update":
        parts = ", ".join("%d row(s) in %s" % (n, t) for t, n in r["rows_changed"].items())
        return "%s  transaction %d in %s overwrote %s" % (when, r["xid"], r["database"], parts)
    if r["kind"] == "drop":
        return "%s  transaction %d in %s dropped %s" % (when, r["xid"], r["database"], ", ".join(r["tables"]))
    return "%s  transaction %d in %s emptied or rewrote %s" % (when, r["xid"], r["database"], ", ".join(r["tables"]))


def _login_roles(user):
    """The accounts in the database server that a person logged in to this machine as `user` could be working
    under, by the server's own login rules.  A set of names; None when it cannot be told.  A login by the
    machine's own user name gives the account of that name.  A password login gives any account that has a
    password: whether this person knows it cannot be seen from here, so it counts.  "trust" gives any account.
    A name map, or a way of logging in this does not know, is "cannot tell"."""
    kinds = set()
    rows = psql("select auth_method, coalesce(array_to_string(options, ' '), ''), "
                "coalesce(array_to_string(database, ' '), '') from pg_hba_file_rules where error is null",
                fs="\t", what="reading the login rules")
    for ln in rows.splitlines():
        meth, opts, dbs = (ln.split("\t") + ["", "", ""])[:3]
        if dbs.strip() == "replication" or meth == "reject":
            continue
        if meth in ("peer", "ident"):
            if "map=" in opts:
                return None
            kinds.add("same")
        elif meth in ("md5", "scram-sha-256", "password"):
            kinds.add("pw")
        elif meth == "trust":
            kinds.add("any")
        else:
            return None
    conds = ["false"]
    if "same" in kinds:
        conds.append("rolname = %s" % _q(user))
    if "pw" in kinds:
        conds.append("rolpassword is not null")
    if "any" in kinds:
        conds.append("true")
    return set(psql("select rolname from pg_authid where rolcanlogin and (%s)" % " or ".join(conds),
                    what="reading the accounts").splitlines())


def _mark_mine(changes, user):
    """Each change gets "mine": True when the person logged in as `user` could have made it by hand (an account
    they can work under may change that table), False when no account of theirs could have, None when it cannot
    be told.  The caller treats None like True: unknown is never "somebody else's".  Never raises."""
    def all_(v):
        for c in changes:
            if c.get("kind") != "note":
                c["mine"] = v
        return changes
    try:
        roles = _login_roles(user)
        if roles is None:
            return all_(None)
        if not roles:
            return all_(False)             # no account at all: nothing in any database can be theirs
        arr = "array[%s]::name[]" % ", ".join(_q(r) for r in sorted(roles))
        if psql("select count(*) from pg_roles where rolname = any(%s) and rolsuper" % arr).strip() != "0":
            return all_(True)
    except Exception:
        return all_(None)
    seen = {}

    def look(db):
        """(may connect, tables they may write) for one database, or None when it cannot be asked (dropped, closed)."""
        if db not in seen:
            try:
                con = psql("select coalesce(bool_or(has_database_privilege(r.oid, d.oid, 'CONNECT')), false) "
                           "from pg_roles r, pg_database d where r.rolname = any(%s) and d.datname = current_database()"
                           % arr, db=db).strip() == "t"
                tabs = set()
                if con:
                    tabs = set(psql(
                        "select distinct format('%%I.%%I', n.nspname, c.relname) from pg_class c "
                        "join pg_namespace n on n.oid = c.relnamespace, pg_roles r where r.rolname = any(%s) "
                        "and c.relkind in ('r', 'p') and n.nspname !~ '^pg_' and n.nspname <> 'information_schema' "
                        "and (pg_has_role(r.oid, c.relowner, 'USAGE') "
                        "or has_table_privilege(r.oid, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE'))" % arr, db=db).splitlines())
                seen[db] = (con, tabs)
            except Exception:
                seen[db] = None
        return seen[db]
    for c in changes:
        k = c.get("kind")
        if k == "note":
            continue
        if k == "gap" or not c.get("database"):
            c["mine"] = None               # they have an account, and what happened then was not recorded
            continue
        got = look(c["database"])
        if got is None:
            c["mine"] = None
            continue
        con, tabs = got
        if not con:
            c["mine"] = False              # none of their accounts may even connect to this database
            continue
        if k in ("delete", "update", "add", "truncate_or_rewrite", "unlogged"):
            named_ = list(c.get("rows_deleted") or c.get("rows_changed") or c.get("rows_added") or c.get("tables") or [])
            if named_ and GONE not in named_:
                c["mine"] = any(t in tabs for t in named_)
                continue
        # a dropped table, a change of shape, a moved counter: whose it was cannot be read off any more
        c["mine"] = None
    return changes


def _mb(n):
    return "%.0f MB" % (n / 1048576.0) if n >= 1048576 else "under 1 MB"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pgtrash", description="Trash can for a local PostgreSQL server")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    sub.add_parser("reset")
    sub.add_parser("drop-slot", help="drop our replication slot (the uninstall runs it); prints what it did")
    sub.add_parser("up", help="exit 0 when the live server answers, 1 when it does not; prints nothing")
    pl = sub.add_parser("list")
    pl.add_argument("--since", type=float, default=None, help="only changes committed after this Unix time")
    pl.add_argument("--plain", action="store_true")
    pl.add_argument("--adds", action="store_true", help="also one line per database whose tables only had rows added")
    pl.add_argument("--for-user", default=None,
                    help="mark each change: could the person logged in to this machine under this name have made it by hand")
    pl.add_argument("--wait", type=float, default=None,
                    help="wait at most this many seconds for the log copy to hold everything (default: up to 60)")
    pt = sub.add_parser("tend", help="housekeeping; the service runs it about once a minute")
    pt.add_argument("--keep-hours", type=float, default=24.0)
    pt.add_argument("--hold-max-mb", type=float, default=None,
                    help="the most of its own log the live server may keep for us (default: 1 GiB, or a quarter of the room on its disk)")
    sub.add_parser("finish", help="finish a go-back that was stopped half-way; prints JSON (sudo sk back --finish)")
    pu = sub.add_parser("undo")
    pu.add_argument("--before-xid", type=int)
    pu.add_argument("--to-time")
    pu.add_argument("--db")
    pu.add_argument("--only", action="store_true",
                    help="with --before-xid: undo only that one transaction, not it and everything after it")
    pu.add_argument("--json", action="store_true", help="print only the JSON report")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "setup":
            r = setup()
            # Words a person reads during install: no settings dump, no JSON, sizes in MB (the try of 11-21).
            print("Undo for Postgres is on: a copy of its databases (%s) and its change log (%s) is held." % (
                _mb(r["bytes_base"]), _mb(r["bytes_wal"])))
            for n in r["notes"]:
                print("Note: " + n)
        elif a.cmd == "drop-slot":
            if drop_slot():
                print("Postgres no longer keeps its change log for ScriptKitty.")
        elif a.cmd == "up":
            # asked by the service as a go-back starts: it decides which side goes first.  Short, so that a
            # server that hangs counts as one that does not answer.
            p = run(["psql", "-X", "-At", "-d", "postgres", "-c", "select 1"], check=False, timeout=8)
            return 0 if p.returncode == 0 else 1
        elif a.cmd == "reset":
            done = reset()
            print("Reset done: " + ("; ".join(done) if done else "nothing was there to remove") + ".")
        elif a.cmd == "tend":
            print(json.dumps(tend(a.keep_hours, None if a.hold_max_mb is None else int(a.hold_max_mb * 1048576))))
        elif a.cmd == "finish":
            print(json.dumps(finish()))
        elif a.cmd == "list":
            with _Lock():
                rows_ = list_changes(a.since, adds=a.adds, wait=a.wait)
                if a.for_user:
                    rows_ = _mark_mine(rows_, a.for_user)
                for r in rows_:
                    print(_plain_change(r) if a.plain else json.dumps(r))
        else:
            if os.path.exists(PUTBACK) and os.geteuid() == 0 and _server_up():
                # a go-back before this one may have died half-way through putting a database back whole.  The
                # lock is waited for: if that go-back is in fact still running, its note is gone by the time we
                # hold the folder alone, and nothing is mended.
                with _Lock(alone=True) as lk:
                    if lk.ok:
                        meta = _load(META, {})
                        stuck = _mend_putback(meta, [])
                        if stuck:
                            raise PgTrashError(stuck)
                        try:
                            _save(META, meta)
                        except OSError:
                            pass
            with _Lock():
                r = undo(before_xid=a.before_xid, to_time=a.to_time, db=a.db, only=a.only)
            if not a.json:
                print(r["text"])
            print(("" if a.json else "JSON: ") + json.dumps({k: v for k, v in r.items() if k != "text"}))
    except PgTrashError as e:
        if getattr(a, "cmd", None) == "undo" and getattr(a, "json", False) and _CAUGHT.get("swapped"):
            # tables were refilled before it stopped: a take-back still has to know the moment they were locked
            print(json.dumps({"ok": False, "locked_at": _CAUGHT.get("locked_at")}))
        print("pgtrash: " + str(e), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("pgtrash: stopped.", file=sys.stderr)
        return 130
    except Exception as e:  # last resort: never show a stack trace
        print("pgtrash: something unexpected went wrong (%s: %s). Nothing was left half-done by pgtrash itself; "
              "check the database state and try again." % (type(e).__name__, e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
