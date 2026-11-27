#!/usr/bin/env python3
"""Linux engine, rename flood: the hole the second gate found (the second rename-flood gate report,
section R-A).  A fold's closing line cut part way (a stop mid-line, or a full disk while it is written) left a
go-back over the flood stretch answering ok, exit 0, nothing named.

r3b  (gate k3b) the service stops with the close line half written, then starts: the start's own close for the stretch
     is readable (not glued onto the half line), and a real go-back into the stretch says ok false, names the folder
     as cut, and sk's exit code is not 0
r3c  (gate k3c) no stop at all: the disk is full while the close line is written (half of it written, then ENOSPC).
     fold_close does not raise (the event loop goes on), the fold stays in memory (its close is written again), the
     next line is readable (not glued), and a real go-back in the same run names the folder, exit not 0
r3f  the disk stays full through the go-back itself (every try at the close line fails, the last one inside the
     go-back): the go-back still names the folder as cut, from the open line and the fold still in memory, exit not 0
r3a  the open line is among the lines gone back over and no readable close exists anywhere in the diary (the memory of
     the fold lost too): the go-back names the folder as cut, exit not 0; and with --only on a file inside it
r3d  `sk undo <number>` whose range holds the fold-open line but not the close written after the group: named
r3e  a start over a diary that ends in half a line (any line, not only a fold's): its first line is readable

Each case runs in its own process and folder (this file, given the case name).  Runs on the Pi, no VM, no root.
REAL: skd/daemon.py (on_rename, fold_move, fold_close, journal, open_diary, handle_ctl "undo", run_undo, pick),
skd/cli.py (after_report, for the exit code).  The exchanges are real renameat2(RENAME_EXCHANGE) calls on real files.
STAND-IN: the kernel's events are the on_rename calls this test makes; open_by_handle_at is a path table (WHERE); a
stop is dropping the service's memory (a fresh State) with the name maps kept, then the real open_diary and the
restart gap line written as main() writes it when gap_pass found nothing (exact); a stop mid-line is half the line's
bytes written by this test; a full disk is a write_all that writes half and raises ENOSPC.
CONTROL: on branch rename-flood-2 7f3bd3c (SK_RT_TREE=<a 7f3bd3c tree>) every check here fails.
"""
import subprocess
CASES = ("r3a", "r3b", "r3c", "r3d", "r3e", "r3f")
if len(__import__("sys").argv) < 2:
    import os as _o, sys as _s
    bad = []
    nok = 0
    for c in CASES:
        p = subprocess.run([_s.executable, _o.path.abspath(__file__), c], capture_output=True, text=True, timeout=600)
        out = p.stdout.strip().splitlines()
        lines = [l for l in out if l.startswith(("ok   ", "FAIL "))]
        for l in lines:
            print(l, flush=True)
            if l.startswith("ok   "):
                nok += 1
            else:
                bad.append(l[5:].split(":")[0])
        if p.returncode not in (0, 1) or not lines:
            bad.append(c + "_ran")
            print("FAIL %s_ran: the case did not finish (rc %s): %s" % (c, p.returncode, (p.stderr or "")[-600:]
                  .replace("\n", " | ")), flush=True)
    print("%d ok, %d failed%s" % (nok, len(bad), (": " + ", ".join(bad)) if bad else ""))
    _s.exit(1 if bad else 0)
CASE = __import__("sys").argv[1]

import contextlib, ctypes, io, json, os, sys, tempfile, time, tracemalloc, types


R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="flood.")
os.chmod(W, 0o755)                         # so the made-up user can pass through to the folders a user could list
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"          # where the real read_journal looks: nothing in this test replaces it
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
    packs = {}
    skip = set()

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_put(self, data):
        pid = "P0.%d.%d" % (len(self.packs), len(data))
        self.packs[pid] = bytes(data)
        return pid

    def pack_get(self, pid):
        return self.packs[pid]

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.all_fs = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
S = daemon.S
S.rules = [("/", (True, None))]


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


REAL_DRAIN = daemon.drain
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: None
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
OTHER = (UID + 4242, [GID + 4242])
WHERE = {}                                   # STAND-IN for open_by_handle_at: file id -> its path now


def opath_stand_in(fs, hk):
    p = WHERE.get(hk)
    if p is None:
        return None
    try:
        return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None


daemon.opath = opath_stand_in
libc = ctypes.CDLL(None, use_errno=True)
AT_FDCWD, RENAME_EXCHANGE = -100, 2


def exchange(a, b):
    if libc.renameat2(AT_FDCWD, a.encode(), AT_FDCWD, b.encode(), RENAME_EXCHANGE) != 0:
        raise OSError(ctypes.get_errno(), "renameat2")


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


# -- the folder and its files, known as after the service's scan
F = H + "/flood"
os.makedirs(F)
os.chmod(H, 0o755)
os.chmod(F, 0o755)
for n in ("a.txt", "b.txt", "c.txt", "keep.txt"):
    wr(F + "/" + n, n.encode() * 100)
S.started = time.time() - 1000
for p in (H, F):
    D = hk_of(p)
    S.dirs[D] = [None if p == H else hk_of(H), H if p == H else "flood", True, os.stat(p).st_mtime_ns]
    WHERE[D] = p
D = hk_of(F)
HK = {}
for n in ("a.txt", "b.txt", "c.txt", "keep.txt"):
    h = HK[n] = hk_of(F + "/" + n)
    WHERE[h] = F + "/" + n
    S.files[h] = daemon.meta_of(os.lstat(F + "/" + n))
    S.names[(D, n)] = h
T0 = time.time() - 0.5
time.sleep(0.6)
n0 = len(read_j())


S.idle_at = time.time() - 100000


def flood(n, A="a.txt", B="b.txt", Dd=None, base=None):
    Dd = Dd or D
    base = base or F
    for i in range(n):
        pa, pb = base + "/" + A, base + "/" + B
        ha, hb = daemon.S.names.get((Dd, A)), daemon.S.names.get((Dd, B))
        exchange(pa, pb)
        WHERE[ha], WHERE[hb] = pb, pa
        daemon.on_rename(FS, (Dd, A), (Dd, B), ha, None)
        daemon.on_rename(FS, (Dd, B), (Dd, A), hb, None)




# ================================================================ the cases
import atexit, errno, shutil
atexit.register(shutil.rmtree, W, True)
import cli
REAL_J = daemon.journal


class Stop(BaseException):
    pass


def torn_close():
    """The next fold close is written half way, then the service stops (nothing after it runs)."""
    def j(op, path, who=None, t=None, **kw):
        if kw.get("kind") == "fold":
            daemon.journal = REAL_J
            line = (json.dumps({"n": daemon.S.seq + 1, "t": round(time.time(), 4), "op": op, "path": path,
                                "kind": "fold", "frm": kw.get("frm"), "to": kw.get("to"), "count": kw.get("count"),
                                "open": kw.get("open")}, separators=(",", ":")) + "\n").encode()
            os.write(daemon.S.jfd, line[:len(line) // 2])
            raise Stop()
        return REAL_J(op, path, who, t, **kw)
    daemon.journal = j


def disk_full_close():
    """The next fold close meets a full disk: write_all writes half of it, then raises ENOSPC, as it can."""
    real = FakeFS.write_all

    def wa(self, fd, data):
        if b'"kind":"fold"' in data:
            del FS.write_all
            os.write(fd, data[:len(data) // 2])
            raise OSError(errno.ENOSPC, "the disk is full")
        return real(self, fd, data)
    FS.write_all = types.MethodType(wa, FS)


def crash_and_start():
    """The service's memory is gone but for the name maps; then the real start and the restart gap line."""
    S0 = daemon.S
    alive = time.time() - 0.05
    keep = {k: getattr(S0, k) for k in ("dirs", "names", "files")}
    os.close(S0.jfd)
    S2 = daemon.State()
    S2.fss, S2.all_fs, S2.by_dev, S2.rules, S2.watching, S2.started = [FS], [FS], {FS.dev: FS}, S0.rules, True, time.time()
    S2.idle_at = alive
    for k, v in keep.items():
        setattr(S2, k, v)
    daemon.S = S2
    err = ""
    try:
        daemon.open_diary(FS)
    except Exception as e:
        err = "open_diary: %r" % (e,)
    S2.gap_from = None
    daemon.journal("gap", None, None, frm=round(alive, 2), to=round(time.time(), 2), exact=True, count=0, known=True)
    return err


def goback(req):
    """A real go-back (not a preview) through handle_ctl, and the exit code the sk command would give for it."""
    rep = daemon.handle_ctl("undo", (req, CRED))
    nr = rep.get("not_restored") or []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = cli.after_report(cli.Ctx(False), rep)
        except Exception as e:
            code = "exc %r" % (e,)
    named = [x for x in nr if x.get("path") == F and "faster than" in (x.get("why") or "")]
    cut = [x for x in named if "stopped while" in (x.get("why") or "")]
    return {"ok": rep.get("ok"), "named": bool(named), "cut": bool(cut), "exit": code,
            "nr": [((x.get("path") or "")[-30:], (x.get("why") or "")[:60]) for x in nr][:6]}


def fold_lines():
    return [{k: e.get(k) for k in ("n", "kind", "open", "cut", "count")} for e in read_j()
            if e["op"] == "gap" and e.get("kind") in ("fold", "fold-open")]


def flood_then_quiet():
    flood(3000)
    t_mid = time.time()
    time.sleep(0.01)
    flood(3001)
    time.sleep(1.1)                                  # the flood has stopped: fold_close will close it
    return t_mid


def named_nonzero(g):
    return g["ok"] is False and g["named"] and g["exit"] not in (0, None) and not str(g["exit"]).startswith("exc")


if CASE == "r3b":
    t_mid = flood_then_quiet()
    torn_close()
    try:
        daemon.fold_close()
        stopped = False
    except Stop:
        stopped = True
    daemon.journal = REAL_J
    err = crash_and_start()
    fl = fold_lines()
    op = [e for e in fl if e["kind"] == "fold-open"]
    closes = [e for e in fl if e["kind"] == "fold" and op and e["open"] == op[0]["n"]]
    check("r3b_start_close_readable: stopped with the close line half written, the start's close for the stretch "
          "is a readable line", stopped and not err and bool(closes) and all(e["cut"] for e in closes),
          "stopped %s %s; fold lines %s" % (stopped, err, fl))
    g = goback({"cmd": "back", "t": t_mid})
    check("r3b_goback_named: then a go-back into the stretch says ok false, names the folder as cut, exit not 0",
          named_nonzero(g) and g["cut"], "%s" % g)
elif CASE == "r3c":
    t_mid = flood_then_quiet()
    disk_full_close()
    try:
        daemon.fold_close()
        raised = None
    except OSError as e:
        raised = e.errno
    kept = len(daemon.S.folds)
    daemon.journal("mark", None, None, id=1)         # the next line, written after the full disk
    marks = [e for e in read_j() if e["op"] == "mark" and e.get("id") == 1]
    check("r3c_fold_kept_next_line_readable: a close cut by a full disk does not raise, leaves the fold open in "
          "memory, and the line after it is readable", raised is None and kept >= 1 and len(marks) == 1,
          "raised %s; folds still open %d; mark lines read %d" % (raised, kept, len(marks)))
    g = goback({"cmd": "back", "t": t_mid})
    fl = fold_lines()
    check("r3c_goback_named: a go-back into the stretch in the same run says ok false, names the folder, exit not 0",
          named_nonzero(g), "%s; fold lines %s" % (g, fl))
elif CASE == "r3f":
    t_mid = flood_then_quiet()
    tries = []

    def full(self, fd, data):
        if b'"kind":"fold"' in data:
            tries.append(len(data))
            os.write(fd, data[:len(data) // 3])
            raise OSError(errno.ENOSPC, "the disk is full")
        return FakeFS.write_all(self, fd, data)
    FS.write_all = types.MethodType(full, FS)
    try:
        daemon.fold_close()
    except OSError:
        pass                                         # 7f3bd3c raises here; the fix does not
    g = goback({"cmd": "back", "t": t_mid})
    check("r3f_disk_still_full: the close cannot be written even during the go-back: it names the folder as cut, "
          "exit not 0", named_nonzero(g) and g["cut"] and len(tries) >= 2,
          "%s; close tries %d; fold lines %s" % (g, len(tries), fold_lines()))
elif CASE == "r3a":
    t_mid = flood_then_quiet()
    disk_full_close()
    try:
        daemon.fold_close()
    except OSError:
        pass                                         # 7f3bd3c raises here; the fix does not
    daemon.S.folds.clear()                           # STAND-IN: the fold's memory is lost too, no start has run:
    daemon.S.fold_dirs.clear()                       # no readable close for the open line exists anywhere
    fl = fold_lines()
    g = goback({"cmd": "back", "t": t_mid})
    check("r3a_open_without_close: the open line has no readable close: a go-back names the folder as cut, exit not 0",
          named_nonzero(g) and g["cut"] and not any(e["kind"] == "fold" for e in fl),
          "%s; fold lines %s" % (g, fl))
    g2 = goback({"cmd": "back", "t": t_mid, "only": F + "/a.txt"})
    check("r3a_only: the same with --only on a file inside the folder", named_nonzero(g2) and g2["cut"], "%s" % g2)
elif CASE == "r3d":
    flood(3000)                                      # 20 moves written one by one (a group), then the fold opens
    c2 = F + "/c2.txt"
    os.rename(F + "/c.txt", c2)
    WHERE[HK["c.txt"]] = c2
    daemon.on_rename(FS, (D, "c.txt"), (D, "c2.txt"), HK["c.txt"], None)   # written in full, same group, after the open
    time.sleep(1.1)
    daemon.fold_close()                              # the close is written after the group's last line
    ents = daemon.read_journal()
    op = [e for e in ents if e["op"] == "gap" and e.get("kind") == "fold-open"]
    gs = daemon.groups(ents)
    g0 = next((g for g in gs if op and min(e["n"] for e in g["e"]) < op[0]["n"] < max(e["n"] for e in g["e"])), None)
    cl = [e for e in ents if e["op"] == "gap" and e.get("kind") == "fold" and op and e.get("open") == op[0]["n"]]
    setup = bool(g0) and bool(cl) and cl[0]["n"] > max(e["n"] for e in g0["e"])
    g = goback({"cmd": "undo", "id": g0["id"]}) if g0 else {}
    check("r3d_undo_number: sk undo <number> whose range holds the fold-open line but not the close after it names "
          "the folder, exit not 0", setup and named_nonzero(g),
          "group %s; open %s; close %s; %s" % (g0 and (g0["id"], [e["n"] for e in g0["e"]][-3:]), op[:1], cl[:1], g))
elif CASE == "r3e":
    daemon.journal("mark", None, None, id=7)
    os.write(daemon.S.jfd, b'{"n":999,"t":1.0,"op":"ma')             # a stop mid-line (any line)
    err = crash_and_start()
    gl = [e for e in read_j() if e["op"] == "gap" and e.get("exact") and not e.get("kind")]
    check("r3e_start_after_half_line: a start over a diary ending in half a line writes its first line readable",
          not err and len(gl) == 1, "%s; restart gap lines read %d" % (err, len(gl)))
print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
