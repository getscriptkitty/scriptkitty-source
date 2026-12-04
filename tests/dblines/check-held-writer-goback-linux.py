#!/usr/bin/env python3
"""Linux engine: a go-back over a file that one writer made after start and still holds open (F2 of the pair gate,
3 Dec, VM 115, rows r7 and r7d).
On VM 115 a sqlite data.db was made after install (8 KB), one connection was held open and made 100 commits, up to
103 MB, with bookmarks at 60, 120 and 180 s.  A go-back to the 120 s bookmark wrote the 8,192-byte creation-time copy
over the 105 MB database, rc 0, nothing named; `pragma integrity_check` said ok (an empty database is valid).  Main
210eb68 (no cap) and f83f79c (0 capped) alike.
Cause (lane sk-held-writer2, 4 Dec): the file's first content-changed look, at 8 KB, pictured it part-way while it
was being made (settle1 sets mkpic).  Every later look found it over small_file_bytes and still written by the
program that made it (mod_settle: wnew, a tracker, no picture).  So nothing of it is kept after 8 KB.  The go-back's
own look (settle_open) writes its change line with before = that 8 KB picture.  The part-way picture is not the
empty file, so _settle does not treat it as a making (`making = ... and not bsize`); its "since" is only the clock
time of the 8 KB look (sn None, "so bookmarks go on as before").  pick marks a change torn for a bookmark only by sn,
so a go-back to any bookmark after that look took the 8 KB picture for the file's bytes at the bookmark.
Checks:
  h1  the go-back to the middle bookmark: the file holds the bookmark's bytes (sha), or it is named and rc is not 0.
      Never rc 0 with other bytes.  (FAIL on main 806578d: rc 0, 8,192 bytes, nothing named.)
  h2  the file is left as it is when it is named (no 8 KB copy written over it)
  h3  a go-back to a bookmark the file had not changed since its last picture (taken at that bookmark) is not named:
      the picture is the file at that bookmark (no false alarm; passes on main and on the fix)
  h4  a go-back by clock time inside the making still names it (passes on main and on the fix)
  h5  h1's shape with the connection closed before the go-back (r7's order on VM 115: the line comes from the
      saved event, settle with closing, not from the go-back's own look): the same.  (FAIL on main 806578d.)
  h6  h1's shape, but between the middle bookmark and the go-back a second program opens the file for writing (a
      second sqlite connection; the open hook's heavy()): its change line has the same part-way picture as "before".
      The same.  (FAIL on main 806578d.)
  c1  CONTROL (--control): the same run with the look's diary number left out of its line (main's behaviour, set back
      by hand in this row): h1's and h5's checks fail (rc 0 with other bytes), so they can fail; h6's as well
  c2  CONTROL (--control-h3): the bookmark does not move the look's number on (as_pictured answers None at it): h3
      fails (the file is named although its picture is its bytes at the bookmark), so h3 tests that step
Runs with no root, no VM.  REAL: skd/daemon.py (on_create, mod_settle, settle, settle1, _settle, make_shadow,
ensure_tracker, young_sweep, mod_sweep, handle_ctl "mark" and "undo", settle_open, pick, run_undo, the diary) and
skd/cli.py (cmd_back, its exit code and words), and a real sqlite connection held open by this process.
STAND-IN: the disk (a tiny FS object over a temp folder), open by handle (no root: the file's path, as in
check-rename-flood-linux.py), the kernel's content-changed reader (pump_mod's branch for a file no open was seen
for: mod_settle, then modhot), the open hook's lines for an open of an empty file (S.wnew, S.mk), writers_remain
(True: the connection holds it) and the lease calls.  NOT covered: real fanotify timing, the 64 MiB copy cap on a
file this size (the row's file is 2 MB: the cap is never reached; F2 did not depend on it, r7d had 0 capped)."""
import argparse, contextlib, hashlib, io, json, os, random, sqlite3, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else
                    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CONTROL = "--control" in sys.argv
CONTROL2 = "--control-h3" in sys.argv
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
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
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


daemon.read_journal = read_j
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


HELD = set()
daemon.writers_remain = lambda fs, hk: hk in HELD   # STAND-IN: the connection holds the file open until closed
A = held_db("data.db", close_before=False)
B = held_db("data2.db", close_before=True)
C = held_db("data3.db", close_before=False, second_open=True)
DB, HK, con, t_mid = A["db"], A["hk"], A["con"], A["t_mid"]
if CONTROL:
    check("c1_control_fails_h1", not A["ok"], A["detail"])
    check("c1_control_fails_h5", not B["ok"], B["detail"])
    check("c1_control_fails_h6", not C["ok"], C["detail"])
    con.close()
    print("CONTROL run: %s" % ("as expected (h1 and h5 fail with main's line)" if not fails else "FAIL"))
    sys.exit(1 if fails else 0)
check("h1_bookmark_bytes_or_named", A["ok"], A["detail"])
check("h2_left_as_it_is_when_named", (not A["named"]) or A["got"] == A["now"] or A["right"],
      "%d bytes after, %d before the go-back" % (A["got"][1], A["now"][1]))
check("h5_closed_before_back_bytes_or_named", B["ok"], B["detail"])
check("h6_second_writer_open_bytes_or_named", C["ok"], C["detail"])
C["con"].close()
try:
    integ = sqlite3.connect(DB).execute("pragma integrity_check").fetchone()[0]
except sqlite3.Error as ex:
    integ = "error: %s" % ex
print("integrity_check after: %s, rows %s" % (integ, A["rows"][0]))


if CONTROL2:
    daemon.as_pictured = lambda fs, hk: None     # CONTROL: the bookmark cannot tell the file is unchanged
# -- h3: a picture taken at a bookmark is the file at that bookmark: a go-back to it is not named
D2 = APP + "/small.log"
fd2 = os.open(D2, os.O_RDWR | os.O_CREAT, 0o644)
HK2 = hk_of(D2)
WHERE[HK2] = D2
S.wnew.add(HK2)
S.mk.setdefault(HK2, (time.time(), S.seq, os.getpid()))
HELD.add(HK2)
daemon.on_create(FS, DAPP, "small.log", HK2, None)
for i in range(3):
    os.write(fd2, ("line %d\n" % i).encode() * 50)
    time.sleep(0.012)
    mod_event(D2, HK2)
    loop_tick()
time.sleep(0.3)
loop_tick()                                       # quiet: its look is taken
a2, _ = mark()                                    # unchanged since that look
AT2 = sha(D2)
time.sleep(0.02)
os.write(fd2, b"after the bookmark\n" * 40)
time.sleep(0.012)
mod_event(D2, HK2)
loop_tick()
time.sleep(0.02)
rc3, out3 = sk_back("m%d" % a2, only=D2)
h3 = sha(D2) == AT2 and rc3 == 0 and "Could not put back" not in out3
check("c2_control_fails_h3" if CONTROL2 else "h3_unchanged_since_picture_not_named", (not h3) if CONTROL2 else h3,
      "rc %s, %s\n%s" % (rc3, "bytes as at the bookmark" if sha(D2) == AT2 else "other bytes", out3.rstrip()[-400:]))
os.close(fd2)
if CONTROL2:
    con.close()
    sys.exit(1 if fails else 0)

# -- h4: a clock time inside the making is named (data.db written again after h1's go-back left it)
for _ in range(3):
    con.execute("insert into t (v) values (?)", (os.urandom(12000),))
    time.sleep(0.012)
    mod_event(DB, HK)
    loop_tick()
before4 = sha(DB)
rc4, out4 = sk_back("@%.4f" % t_mid, only=DB)
check("h4_clock_time_inside_named", "data.db" in out4 and rc4 not in (0, None) and sha(DB) == before4,
      "rc %s; %s" % (rc4, out4.rstrip()[-300:].replace("\n", " | ")))
con.close()
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
