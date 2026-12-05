#!/usr/bin/env python3
"""Linux engine: a go-back that leaves a torn file (written on both sides of the moment asked for) does not load the
whole diary to say which `sk undo` line holds the file's earlier copy (gbc gate, VM 119, 4 Dec, run fix-1: diary
247 MB / 1.39M lines; the service's RSS went 672 -> 1,742 MB 30 s into the go-back and stayed there to the end; its
preview, which writes no settle_open lines and so has no torn file, stayed at 663-693 MB; 1,000 s in, the VM stalled
10 s and the service's watchdog killed it).
Cause: run_undo, `if torn: gs = groups(read_journal())`: the whole diary as a list of dicts (the daemon's own measure:
a 118 MB diary took 637 MB), held to the end of run_undo, and one walk of every group per torn file for its id.
Fix: group_ids(), the same grouping (_grouping, shared with groups()) going through the diary once, one line at a time,
only for the torn files whose row names an earlier copy.
REAL: skd/daemon.py (handle_ctl "mark" and "undo", settle_open, the scan, run_undo, groups, group_ids, iter_journal,
read_journal: the diary is a real file read by the daemon's own readers) and skd/cli.py (cmd_back), the harness of
check-held-writer-goback-linux.py (a sqlite file one connection holds open; its stand-ins: the disk, open by handle,
the content-changed reader, the open hook's lines, writers_remain, the lease calls).  The diary is padded with N
lines of other files' changes before the scenario (STAND-IN for months of use; --pad N, default 60,000).
Checks:
  t1 torn_no_whole_diary: the go-back's peak of Python memory (tracemalloc) is under 25 % of what the diary costs as a
     list (read_journal, measured in the same run).  FAIL on 893b02e: the go-back's peak is the whole list and more.
  t2 torn_named: the file is named, left as it is, rc not 0 (the held-writer row's h1, so the shape is the one that
     goes through the torn rows).
  t3 undo_line_right: the `sk undo N` the row gives for the earlier copy is the id of the group (groups() over the
     whole diary, computed by this row after the go-back) that holds the file's line.  Passes on 893b02e and the fix.
NOT covered: the real service's RSS (glibc arena, not tracemalloc), the VM's memory pressure, the watchdog."""
import argparse, contextlib, hashlib, io, json, os, random, re, sqlite3, sys, tempfile, time, tracemalloc

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else
                    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
PAD = int(sys.argv[sys.argv.index("--pad") + 1]) if "--pad" in sys.argv else 60000
CONTROL = CONTROL2 = False
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="heldwriter.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
JPATH = MNT + "/.sk/journal.jsonl"           # where the daemon's own readers look (S.fss[0].root)
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
APP = H + "/app"
os.makedirs(APP)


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

    def squeeze(self):
        return False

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
daemon.S.by_dev = {FS.dev: FS}
daemon.S.all_fs = {FS.tag[0]: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
S = daemon.S


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.mod_drain = lambda: time.time()
for f in ("lease_want", "lease_drop", "left_out_view"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
WHERE = {}                                        # STAND-IN for open_by_handle_at: file id -> its path now


def open_by_path(mfd, h, fl=os.O_RDONLY | os.O_CLOEXEC):
    p = WHERE.get(FS.tag + h)
    if p is None:
        raise OSError(2, "no such file id here")
    return os.open(p, fl)


X.open_handle = open_by_path
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


S.started = time.time() - 1000
for p, parent, name in ((H, None, H), (APP, H, "app")):
    D = hk_of(p)
    S.dirs[D] = [None if parent is None else hk_of(parent), name, True, os.stat(p).st_mtime_ns]
    WHERE[D] = p
DAPP = hk_of(APP)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def mod_event(path, hk):
    """STAND-IN for the kernel's content-changed reader (pump_mod), its branch for a file no open was seen for."""
    if hk in S.wopen or hk in S.nohold:
        return
    hot = S.modhot.get(hk)
    if hot is not None:
        hot[2] = time.time()
        return
    if hk not in S.files:
        S.modhot[hk] = [path, FS, time.time(), 0.0, None]
    elif daemon.mod_settle(FS, path, hk, None):
        S.modhot[hk] = [path, FS, time.time(), time.time(), None]


def loop_tick():
    """What the main loop does between events (its sweeps)."""
    daemon.mod_sweep()
    daemon.young_sweep()


# -- the go-back, through sk back
STATUS, REPLIES = [], []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        if not STATUS:
            STATUS.append(daemon.request(dict(req), UID, [GID]))
        return STATUS[0]
    r = daemon.handle_ctl("undo", (req, CRED))
    REPLIES.append(json.loads(json.dumps(r)))
    return r


cli.ask = via_engine
ctx = argparse.Namespace(json=False)
cli.SHOW_ALL[0] = True


def sk_back(when, only=None):
    args = argparse.Namespace(time=when, only=only, all=True, dry_run=False, as_tried=None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue()


def mark():
    r = daemon.handle_ctl("mark", None)
    return r["mark"], r["t"]


if CONTROL:
    # CONTROL: the look's diary number left out of its change line, as main writes it (lines of a making, mk=1, as
    # they are)
    real = daemon.journal

    def no_sn(op, path, who=None, t=None, **kw):
        if op == "change" and "since" in kw and not kw.get("mk"):
            kw["sn"] = None
        return real(op, path, who, t=t, **kw)
    daemon.journal = no_sn


def held_db(name, close_before, second_open=False):
    """The program: makes APP/name after start (one sqlite connection, journal_mode delete), 60 commits that append
    rows and rewrite pages in the middle, bookmarks after commits 15, 30 and 45.  close_before: the connection is
    closed before the go-back (r7's order on VM 115), else it is still open at the go-back.  second_open: after m2's
    bookmark and 5 more commits, a second program opens it for writing (the open hook's heavy(), REAL, called with the
    open fd as the hook would; it answers and closes that fd itself), then the go-back to m2 comes at once."""
    db = APP + "/" + name
    pre = os.open(db, os.O_RDWR | os.O_CREAT, 0o644)      # the open of an empty file by its writer:
    os.close(pre)
    hk = hk_of(db)
    WHERE[hk] = db
    HELD.add(hk)
    S.wnew.add(hk)                                        # the open hook's lines for it (perm_loop, st_size == 0)
    S.mk.setdefault(hk, (time.time(), S.seq, os.getpid()))
    daemon.on_create(FS, DAPP, name, hk, None)
    con = sqlite3.connect(db, isolation_level=None)
    con.execute("pragma journal_mode=delete")
    con.execute("create table t (id integer primary key, v blob)")
    time.sleep(0.02)
    mod_event(db, hk)                                     # the first content-changed event: the file is 8 KB
    first = os.path.getsize(db)
    rnd, rows = random.Random(7), [0]

    def step():
        con.execute("begin")
        for _ in range(3):
            con.execute("insert into t (v) values (?)", (rnd.randbytes(12000),))
            rows[0] += 1
        for _ in range(4):                                # pages in the middle rewritten
            con.execute("update t set v = ? where id = ?", (rnd.randbytes(12000), rnd.randint(1, rows[0])))
        con.execute("commit")
        time.sleep(0.012)
        mod_event(db, hk)
        loop_tick()

    for _ in range(15):
        step()
    m1, _t = mark()
    for _ in range(15):
        step()
    m2, _t = mark()
    at = (sha(db), os.path.getsize(db))
    time.sleep(0.05)
    t_mid = time.time()                                   # a clock time inside the making, after m2
    time.sleep(0.05)
    if second_open:
        for _ in range(5):
            step()
        fd = os.open(db, os.O_RDWR | os.O_CLOEXEC)
        daemon.heavy(fd, os.getpid(), FS, hk, os.fstat(fd), retry={"sure": True, "go": True})
        m3 = None
    else:
        for _ in range(15):
            step()
        m3, _t = mark()
        for _ in range(15):
            step()
    if close_before:
        con.close()
        HELD.discard(hk)
        daemon.settle(FS, db, hk, None)                   # what the saved event (FAN_CLOSE_WRITE) calls
        con = None
    now = (sha(db), os.path.getsize(db))
    print("%s: after create table %d bytes; bookmarks m%d m%d m%s; at m%d %d bytes; now %d bytes; %s" % (
        name, first, m1, m2, m3, m2, at[1], now[1], "closed" if close_before else "still open"))
    rc, out = sk_back("m%d" % m2, only=db)
    got = (sha(db), os.path.getsize(db))
    named = name in out and "Could not put back" in out
    print("---- sk back m%d --only %s (rc %s)\n%s" % (m2, name, rc, out.rstrip().replace(H + "/", "~/")))
    if "--lines" in sys.argv:
        for e in read_j():
            if e.get("path") == db or e["op"] in ("mark", "undo"):
                print("  line", json.dumps({k: e.get(k) for k in ("n", "op", "t", "before", "bs", "size", "since",
                                                                  "sn", "mk", "live", "torn") if k in e}))
    print("after: %d bytes (bookmark: %d, before the go-back: %d)" % (got[1], at[1], now[1]))
    right = got == at
    ok = right or (named and rc not in (0, None))
    detail = "rc %s, %d bytes, %s, %s" % (rc, got[1], "the bookmark's bytes" if right else "NOT the bookmark's bytes",
                                          "named" if named else "not named")
    return dict(db=db, hk=hk, con=con, ok=ok, right=right, named=named, got=got, now=now, detail=detail,
                t_mid=t_mid, rows=rows)


# -- the padding: other files' changes before the scenario, written as the diary holds them
t0 = time.time() - 900.0
with open(JPATH, "ab") as f:
    for i in range(1, PAD + 1):
        f.write((json.dumps({"n": i, "t": round(t0 + i * 0.001, 4), "op": "change", "path": "/srv/other/f%06d.dat" % i,
                             "w": None, "fs": MNT, "h": "%032x" % i, "size": 4096, "before": None, "lost": True},
                            separators=(",", ":")) + "\n").encode())
S.seq = PAD
print("diary padded: %d lines, %.1f MB" % (PAD, os.path.getsize(JPATH) / 1e6))

PEAK = []
_sk_back = sk_back


def sk_back(when, only=None):
    """The go-back, with Python's own memory traced (tracemalloc) from its start to its reply."""
    tracemalloc.start()
    tracemalloc.reset_peak()
    try:
        return _sk_back(when, only)
    finally:
        PEAK.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()


HELD = set()
daemon.writers_remain = lambda fs, hk: hk in HELD   # STAND-IN: the connection holds the file open until closed
A = held_db("data.db", close_before=False)
A["con"].close()
tracemalloc.start()
tracemalloc.reset_peak()
L = daemon.read_journal()
LIST = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
gs = daemon.groups(L)
del L
print("go-back peak %.1f MB; the diary as a list %.1f MB (%d lines)" % (PEAK[0] / 1e6, LIST / 1e6, S.seq))
check("t1_torn_no_whole_diary", PEAK[0] < 0.25 * LIST,
      "go-back peak %.1f MB against %.1f MB for the whole diary" % (PEAK[0] / 1e6, LIST / 1e6))
check("t2_torn_named", A["named"] and A["got"] == A["now"] and A["ok"], A["detail"])
out = REPLIES[-1] if REPLIES else {}
says = json.dumps(out)
m = re.search(r"sk undo (\d+) puts that back", says)
want = {g["id"] for g in gs if any(x.get("path") == A["db"] and x["op"] == "change" and x.get("before")
                                    for x in g["e"])}
check("t3_undo_line_right", m is not None and int(m.group(1)) in want,
      "reply says %s; groups holding the file's change lines: %s" % (m.group(0) if m else "no sk undo line",
                                                                     sorted(want)[:6]))
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
