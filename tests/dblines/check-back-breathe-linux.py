#!/usr/bin/env python3
"""Linux engine: a go-back and its preview read the events waiting while they work, about every BREATH_EVERY seconds,
so the events thread is never held for the whole go-back (goback-hang gate, VM 119, 3 Dec: on a busy whole-disk cover
with BackScan in place, the go-back's own walk held the events thread 50 to 300 s (a syncfs per copied file, the sha
checks, the walk); folder opens waited the gate's 5 s and the kernel's queue grew; on a real Linux PC the same go-backs were
killed by the service's own watchdog).

REAL: skd/daemon.py request, ctl, handle_ctl ("undo"), run_undo, Undoer, breathe, syncfs_breathing, the real diary.
STAND-IN: the disk (a temp folder, the harness of check-back-stream-linux.py); the events thread (one thread that takes
the CTL queue the way notify_loop does, and is the thread allowed to breathe); the kernel's event queue (always some
waiting while a request runs) and pump (it counts the reads); X.syncfs (1.0 s, a busy disk); each put-back of a deleted
file made 0.06 s slower (a busy disk), 40 of them.
Checks:
  b1 longest_without_reading: during the real go-back's part on the events thread, the longest stretch with no read of
     the events waiting is under 0.5 s (main: the whole go-back, about 3.4 s).
  b2 preview_too: the same during the preview.
  b3 back_right: every file is back as it was at T and the one made after T is cleared away.
  b4 only_there: breathe() reads nothing outside a go-back's own work or off the events thread.
  b5 syncfs_error_kept: an error in a breathing syncfs reaches its caller.
CONTROL: lane/goback-big-cover 4217e8e (no breathe) fails b1, b2, b4, b5."""
import hashlib, json, os, shutil, sys, tempfile, threading, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []
NOK = [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)
    else:
        NOK[0] += 1


W = tempfile.mkdtemp(prefix="sk-stream.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"             # where the real read_journal / iter_journal look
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
S = daemon.S
assert daemon.read_journal is daemon._READ_JOURNAL, "this row needs the real diary reader"
daemon.drain = lambda *a, **k: None
if hasattr(daemon, "_drain"):
    daemon._drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
daemon.pkg_here = lambda *a, **k: False
UID, GID = os.getuid(), os.getgid()
NEXT = [100]


# --- the kernel's queue and pump: while a request runs, some events always wait; each pump reads some
Q = {"on": False, "reads": [], "depth": 0, "nested": 0}
real_qb = X.queued_bytes


def qb(fd):
    if fd == daemon.NOTIFY_FD and Q["on"]:
        return 4096
    return 0 if fd in (daemon.NOTIFY_FD, daemon.MOD_FD) else real_qb(fd)


X.queued_bytes = qb


def fake_pump():
    Q["depth"] += 1
    if Q["depth"] > 1:
        Q["nested"] += 1
    Q["reads"].append(time.monotonic())
    S.read_total += 4096
    Q["depth"] -= 1
    return 1


daemon.pump = fake_pump
if hasattr(daemon, "_pump"):
    daemon._pump = fake_pump
daemon.release_gate = lambda *a, **k: None
X.syncfs = lambda fd: time.sleep(1.0)
SPAN = {}


def events_loop():
    if hasattr(daemon, "EVT_TID"):
        daemon.EVT_TID[0] = threading.get_ident()
    while True:
        kind, args, ev, box = daemon.CTL.get()
        t0 = time.monotonic()
        Q["on"] = True
        try:
            box["r"] = daemon.handle_ctl(kind, args)
        except Exception as ex:
            box["r"] = {"ok": False, "say": "raised %r" % ex}
        Q["on"] = False
        SPAN[kind] = (t0, time.monotonic())
        try:
            os.read(daemon.ctl_r, 4096)
        except OSError:
            pass
        if ev:
            ev.set()


threading.Thread(target=events_loop, daemon=True, name="events").start()


def hx_of(path):
    return X.handle_of(path=path).hex()


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 100000]


def line(op, path, **kw):
    CLOCK[0] += 0.01
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def meta(p):
    st = os.lstat(p)
    return [st.st_mode, st.st_uid, st.st_gid]


S.started = CLOCK[0] - 1000
files = {"f%02d.bin" % i: os.urandom(3000 + i) for i in range(40)}
files["a.txt"] = os.urandom(100)
for n, b in files.items():
    wr(H + "/" + n, b)
want = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
ab = FS.pack_put(files["a.txt"])
with open(H + "/a.txt", "r+b") as f:
    f.write(os.urandom(100))
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=ab, uid=UID, size=100)
for n in files:
    if n.startswith("f"):
        p = H + "/" + n
        m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
        os.unlink(p)
        line("delete", p, h=h, obj=ob, meta=m, size=len(files[n]))
wr(H + "/new.txt", b"made after T")
line("create", H + "/new.txt", h=hx_of(H + "/new.txt"), uid=UID)

real_del = daemon.Undoer.delete


def slow_del(self, e):
    time.sleep(0.06)
    return real_del(self, e)


daemon.Undoer.delete = slow_del


def ask(req):
    return daemon.request(dict(req), UID, [GID])


def longest(kind):
    t0, t1 = SPAN[kind]
    pts = [t0] + [x for x in Q["reads"] if t0 <= x <= t1] + [t1]
    return max(b - a for a, b in zip(pts, pts[1:])), t1 - t0, len(pts) - 2


# b2: the preview (dry: nothing written)
Q["reads"].clear()
rp = ask({"cmd": "back", "t": T, "dry": True})
g, d, k = longest("undo")
check("b2 preview_too: the preview reads the events waiting at least every 0.5 s",
      isinstance(rp, dict) and rp.get("dry") is True and g < 0.5,
      "longest %.2f s of %.2f s, %d reads; reply ok=%s" % (g, d, k, rp.get("ok") if isinstance(rp, dict) else rp))

# b1 + b3: the real go-back
Q["reads"].clear()
r = ask({"cmd": "back", "t": T})
g, d, k = longest("undo")
check("b1 longest_without_reading: the go-back reads the events waiting at least every 0.5 s",
      isinstance(r, dict) and g < 0.5 and Q["nested"] == 0,
      "longest %.2f s of %.2f s, %d reads, nested %d; reply ok=%s" % (g, d, k, Q["nested"],
                                                                     r.get("ok") if isinstance(r, dict) else r))
got = {}
for n in files:
    try:
        got[n] = hashlib.sha256(open(H + "/" + n, "rb").read()).hexdigest()
    except OSError:
        got[n] = None
check("b3 back_right: every file as at T, the one made after T cleared away",
      r.get("ok") is True and got == want and not os.path.exists(H + "/new.txt"),
      "ok=%s, wrong %s, new.txt there %s, say %s" % (r.get("ok"), [n for n in files if got[n] != want[n]][:5],
                                                      os.path.exists(H + "/new.txt"), r.get("say")))

# b4: nothing read outside a go-back's work, nor off the events thread
Q["reads"].clear()
Q["on"] = True
has = hasattr(daemon, "breathe")
out_of_req = has and daemon.breathe(force=True)
box = {}
th = threading.Thread(target=lambda: box.update(r=daemon.breathe(force=True)))
if has:
    daemon._Breath.on = True
    th.start()
    th.join()
    daemon._Breath.on = False
Q["on"] = False
check("b4 only_there: breathe() reads nothing outside a go-back nor off the events thread",
      has and out_of_req is False and box.get("r") is False and not Q["reads"],
      "breathe there: %s; outside a go-back %s, other thread %s, reads %d" % (has, out_of_req, box.get("r"), len(Q["reads"])))

# b5: an error in the breathing syncfs reaches the caller (on the events thread, inside a go-back's work)
def boom(fd):
    raise OSError(5, "EIO from the stand-in")


res = {}
if hasattr(daemon, "syncfs_breathing"):
    X.syncfs = boom

    def try_it():
        daemon._Breath.on = True
        old = daemon.EVT_TID[0]
        daemon.EVT_TID[0] = threading.get_ident()
        try:
            daemon.syncfs_breathing(FS.sfd)
            res["r"] = "no error"
        except OSError as ex:
            res["r"] = "OSError %s" % ex.errno
        finally:
            daemon.EVT_TID[0] = old
            daemon._Breath.on = False
    t5 = threading.Thread(target=try_it)
    t5.start()
    t5.join()
check("b5 syncfs_error_kept: an error in a breathing syncfs reaches its caller", res.get("r") == "OSError 5",
      str(res.get("r")))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
