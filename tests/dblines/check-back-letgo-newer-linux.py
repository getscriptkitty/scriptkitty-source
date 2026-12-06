#!/usr/bin/env python3
"""Linux engine: a go-back leaves a file as it is now, and names it, when the copy from the moment asked for was let go
and only a newer copy is kept (next-2 gate r8s, 4 Dec).

Before this, the undo plan (skd/daemon.py run_undo, the per-file pick) took the first change with a usable copy.  When the
oldest change's copy had been let go to make room, that was a NEWER copy: the go-back wrote bytes from after the moment
and said nothing.  Now such a file is skipped whole, as a torn one is, and gets a not-put-back row saying why.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, Undoer and DryUndoer, the diary).
STAND-IN: the disk (a temp folder: store, ids from name_to_handle_at, no fanotify; diary lines written the way the
watcher writes them).
The world: x.txt changed twice after T; the copy from before the first change was kept, then let go; the copy from before
the second is in the pack.  y.txt changed twice after T with both copies kept (the plain case).
Checks (each one a line):
  letgo_never_wrong_bytes      x.txt does not hold the bytes from between the two changes
  letgo_left_as_now            x.txt holds what it held before the go-back
  letgo_named                  the reply names x.txt among what was not put back, saying the copy was let go
  letgo_preview_same           the dry run names it the same way and plans nothing for it
  plain_twice_changed_back     y.txt comes back as it was at T
CONTROL: fc87b48 (before the fix) writes the in-between bytes into x.txt and names nothing: the first four fail.
NOT covered: a real watcher, a real pack let go by the space keeper (the kept copy is removed by hand here).
"""
import atexit, hashlib, json, os, shutil, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="letgo.")
atexit.register(shutil.rmtree, W, True)
open(W + "/.disposable", "w").close()
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
    packs = {}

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
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000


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
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
NEXT = [100]


def hx_of(path):
    return X.handle_of(path=path).hex()


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def rd(p):
    with open(p, "rb") as f:
        return f.read()


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 600]


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def inplace(p, data):
    with open(p, "r+b") as f:
        f.write(data)


N = 4000
X0, Y0 = os.urandom(N), os.urandom(N)
XP, YP = H + "/x.txt", H + "/y.txt"
wr(XP, X0)
wr(YP, Y0)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
# x.txt: first change's copy kept, then let go; second change's copy in the pack
X1, X2 = os.urandom(N), os.urandom(N)
xb0 = keep(X0)
inplace(XP, X1)
line("change", XP, h=hx_of(XP), before=xb0, uid=UID, size=N)
xb1 = FS.pack_put(X1)
inplace(XP, X2)
line("change", XP, h=hx_of(XP), before=xb1, uid=UID, size=N)
os.unlink("%s/.sk/obj/%s/%s" % (MNT, xb0[2:][-2:], xb0[2:]))      # let go to make room
# y.txt: the plain case, both copies kept
yb0 = FS.pack_put(Y0)
Y1 = os.urandom(N)
inplace(YP, Y1)
line("change", YP, h=hx_of(YP), before=yb0, uid=UID, size=N)
yb1 = FS.pack_put(Y1)
inplace(YP, os.urandom(N))
line("change", YP, h=hx_of(YP), before=yb1, uid=UID, size=N)


def named(rep):
    return [x for x in rep.get("not_restored") or [] if x.get("path") == XP and "let go" in str(x.get("why") or "")]


try:
    dry = daemon.handle_ctl("undo", ({"cmd": "back", "t": T, "dry": True}, CRED)) or {}
except Exception as ex:
    dry = {"raised": "%s: %s" % (type(ex).__name__, ex)}
plan = dry.get("plan") if isinstance(dry.get("plan"), list) else []
try:
    real = daemon.handle_ctl("undo", ({"cmd": "back", "t": T}, CRED)) or {}
except Exception as ex:
    real = {"raised": "%s: %s" % (type(ex).__name__, ex)}
xa, ya = rd(XP), rd(YP)
sh = lambda b: hashlib.sha256(b).hexdigest()[:12]
check("letgo_never_wrong_bytes: x.txt does not get the bytes from after the moment asked for", xa != X1,
      "x.txt now %s, in-between %s" % (sh(xa), sh(X1)))
check("letgo_left_as_now: x.txt is left as it was before the go-back", xa == X2, "x.txt now %s, before %s" % (sh(xa), sh(X2)))
check("letgo_named: the reply names x.txt as not put back because its copy was let go", bool(named(real)),
      "not put back: %s%s" % ([(os.path.basename(x.get("path") or ""), x.get("why")) for x in real.get("not_restored") or []],
                              (" raised " + real["raised"]) if real.get("raised") else ""))
check("letgo_preview_same: the dry run names it the same way and plans nothing for it",
      bool(dry.get("dry")) and bool(named(dry)) and XP not in [x.get("path") for x in plan],
      "dry=%s, named=%s, planned=%s%s" % (dry.get("dry"), bool(named(dry)), XP in [x.get("path") for x in plan],
                                          (" raised " + dry["raised"]) if dry.get("raised") else ""))
check("plain_twice_changed_back: y.txt comes back as it was at the moment asked for", ya == Y0,
      "y.txt now %s, at T %s" % (sh(ya), sh(Y0)))
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
