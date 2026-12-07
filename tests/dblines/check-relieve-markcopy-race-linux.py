#!/usr/bin/env python3
"""Linux engine: a bookmark's copy (mark_copy_run, in the "markcopy" thread) ends while relieve() goes through the
diary.  relieve() reads the diary twice inside one call on the events thread; the bookmark's line is written on
that thread too (mark_finish), so no mark line lands between the two passes.  The copy itself does not wait for
the events thread: it ends, and takes its room or lets its partial copy go, whenever its thread gets there.
This row holds the copy until relieve() has finished its first pass, lets it end, and only then lets the second
pass start.
Rows:
  r1  the copy lands between the passes and takes room: relieve() counts that room and lets go of enough
      in-between versions to make the room asked for (two here, not one), and the disk then has that room
  r2  relieve() never touches the waiting copy in the store's tmp/: it is still there, whole, after the unlinks
      relieve() asked for have landed; the first and last versions of the file stay
  r3  no line is written to the diary by the copy thread; the only new lines are relieve()'s own "released" lines
  r4  the copy is given up between the passes (the file is written while it is copied): its partial copy is gone
      from tmp/, and relieve() lets go of only what the room asks for (one here, not two)
  r5  the bookmark's line, written after relieve() came back, comes after every line relieve() read, and a later
      relieve() keeps the version that holds the state at that bookmark while it lets an unpinned one go
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (relieve and its two diary passes, let_go, drop_later, room_soon,
drop_wait, the "drop" thread, mark_copy_run, mark_write, the diary).  STAND-IN: the disk (a tiny FS object over a
temp folder whose free room is a fixed size less what is kept under .sk/obj and .sk/tmp), the copy job (built here
as mark_copy_start builds it, for a 1 MiB file), X.copy_file (held in the "markcopy" thread until relieve()'s first
pass is done), JournalPass (counts the passes to let the copy end before the second), mod_drain.  The changes are
diary lines written by hand.  NOT covered: a real sk mark through handle_ctl and mark_finish taking the copy as the
picture; real disk speeds; a copy that takes room past the disk's floor (the real disk then says no space).
"""
import atexit, json, os, shutil, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.dont_write_bytecode = True
import daemon
if os.environ.get("SK_RELIEVE_HOLD_SYNC"):     # r1b: hold the window between a drop's unlink and its count falling open
    _rs = daemon.sync_later                    # on purpose (0.3 s before each sync_later), so the race is met every run
    daemon.sync_later = lambda fs: (time.sleep(0.3), _rs(fs))[1]
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import blocks_now                              # noqa: E402  the stand-in disk counts st_blocks right after a write
BASE = blocks_now.base()
if BASE is None:
    print("SKIP no folder here counts a file's blocks as it is written (blocks_now.py): the stand-in disk cannot be measured")
    sys.exit(0)
W = tempfile.mkdtemp(prefix="relmarkcopy.", dir=BASE)
atexit.register(shutil.rmtree, W, True)
open(W + "/.disposable", "w").close()
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
for d in ("obj", "cur", "shd", "packs", "tmp"):
    os.makedirs(MNT + "/.sk/" + d)
os.makedirs(MNT + "/home")
MB = 1 << 20
NEED = MB


def used(sub):
    n = 0
    for dp, _, fn in os.walk(MNT + "/.sk/" + sub):
        for f in fn:
            try:
                n += os.lstat(os.path.join(dp, f)).st_blocks * 512
            except OSError:
                pass
    return n


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root = MNT + "/.sk"
    cap = 0                            # free room = cap less what is kept in obj/ and tmp/

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.size = 1 << 34
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return self.cap - used("obj") - used("tmp")

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = 0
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
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.mod_drain = lambda: time.time()


def kept(oid):
    rel = "obj/%s/%s" % (oid[-2:], oid)
    os.makedirs(MNT + "/.sk/" + os.path.dirname(rel), exist_ok=True)
    with open(MNT + "/.sk/" + rel, "wb") as f:
        f.write(os.urandom(MB))
    return rel


def change(path, h, oid, t):
    kept(oid)
    return daemon.journal("change", path, None, t=t, fs=MNT, h=h, before="o:" + oid, bs=MB, size=MB)


def there(oid):
    return os.path.exists("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid))


# ---- the diary passes, counted; the hook runs as the second one starts
REAL_PASS = daemon.JournalPass
PASSES, AT_SECOND, FIRED = [0], [], []


class CountedPass:
    def __iter__(self):
        PASSES[0] += 1
        if PASSES[0] == 2 and AT_SECOND:
            AT_SECOND.pop()()
            FIRED.append(PASSES[0])
        return iter(REAL_PASS())


daemon.JournalPass = CountedPass

# ---- the bookmark's copy, held in its thread until let go
REAL_COPY = X.copy_file
GO = threading.Event()
BEFORE_COPY = []                       # run in the copy thread once let go, before the bytes are copied


def held_copy(src_fd, dst_fd, size, progress=None, punch=False):
    if threading.current_thread().name == "markcopy":
        GO.wait(20)
        while BEFORE_COPY:
            BEFORE_COPY.pop()()
    return REAL_COPY(src_fd, dst_fd, size, progress, punch)


X.copy_file = held_copy


def copy_job(path):
    """The job mark_copy_start builds for one held file, and its thread."""
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    st = os.fstat(fd)
    job = {"hk": b"\x00held", "fs": FS, "fd": fd, "tmp": FS.tmp(), "sig": daemon.sig_of(st), "size": st.st_size,
           "need": st.st_blocks * 512, "path": path, "ev0": time.time(), "done": False, "ok": False, "why": None,
           "secs": 0.0, "bytes": 0, "abandon": False, "lock": threading.Lock()}
    th = threading.Thread(target=daemon.mark_copy_run, args=(job,), name="markcopy", daemon=True)
    th.start()
    return job, th


def let_copy_end(job):
    def go():
        GO.set()
        end = time.monotonic() + 20
        while not job["done"] and time.monotonic() < end:
            time.sleep(0.01)
    return go


def held_file(name):
    p = MNT + "/home/" + name
    with open(p, "wb") as f:
        f.write(os.urandom(MB))
    return p


def history(tag, h):
    """Four changes of one file, each 1 MiB kept: the first and last stay, the two between may go."""
    return [change(MNT + "/home/" + tag + ".img", h, "%s%02d" % (h[:6], i), T - 400 + 100 * i)
            for i in range(4)]


# ---- r1-r3: the copy lands between the passes and takes room
hA = "a1" * 8
la = history("a", hA)
oa = [e["before"][2:] for e in la]
FS.cap = used("obj") + NEED // 2       # half the room asked for: one version let go would do, before the copy
src = held_file("held-a.bin")
job, th = copy_job(src)
time.sleep(0.2)
check("r0 the copy is still held when relieve() starts", not job["done"] and not GO.is_set())
lines0 = len(read_j())
PASSES[0] = 0
AT_SECOND.append(let_copy_end(job))
n = daemon.relieve(FS, NEED)
th.join(20)
daemon.drop_wait(FS, 15)
tmp_a = MNT + "/.sk/" + job["tmp"]
check("r1 the copy ended between the two diary passes, and took its room",
      FIRED == [2] and job["done"] and job["ok"] and used("tmp") >= MB,
      "fired %s done %s ok %s why %s tmp %d" % (FIRED, job["done"], job["ok"], job["why"], used("tmp")))
check("r1 relieve() counted the copy's room: two in-between versions let go, and the room asked for is there",
      n == 2 and FS.free() >= FS.floor + NEED, "n=%s free %d need %d" % (n, FS.free(), NEED))
check("r2 the waiting copy in tmp/ is untouched and whole; the first and last versions stay",
      os.path.exists(tmp_a) and os.path.getsize(tmp_a) == MB and there(oa[0]) and there(oa[3]),
      "tmp %s first %s last %s" % (os.path.exists(tmp_a), there(oa[0]), there(oa[3])))
new = read_j()[lines0:]
check("r3 the only new diary lines are relieve()'s released lines, one for each version let go",
      len(new) == n and all(e["op"] == "released" and e.get("thin") for e in new),
      str([e["op"] for e in new]))
seen_n = max(e["n"] for e in read_j())

# ---- r5: the bookmark's line after relieve() came back; a later relieve() keeps the state at it
r = daemon.mark_write()
check("r5 the bookmark's line comes after every line relieve() read", r["mark"] > seen_n,
      "mark %s, last read %s" % (r["mark"], seen_n))
os.unlink(tmp_a)                       # STAND-IN for mark_finish taking or letting go of the copy
a5 = change(MNT + "/home/a.img", hA, "%s%02d" % (hA[:6], 5), time.time())    # its before: the state at the mark
time.sleep(0.01)
a6 = change(MNT + "/home/a.img", hA, "%s%02d" % (hA[:6], 6), time.time() + 1)
FS.cap = used("obj") - 2 * MB          # short by more than all it may let go of
n5 = daemon.relieve(FS, NEED)
daemon.drop_wait(FS, 15)
check("r5 a later relieve() keeps the version that holds the state at the bookmark and lets the unpinned one go",
      n5 == 1 and there(a5["before"][2:]) and not there(oa[3]) and there(oa[0]) and there(a6["before"][2:]),
      "n=%s pinned %s unpinned %s" % (n5, there(a5["before"][2:]), there(oa[3])))

# ---- r4: the copy is given up between the passes
GO.clear()
hB = "b2" * 8
lb = history("b", hB)
ob = [e["before"][2:] for e in lb]
FS.cap = used("obj") + NEED // 2
srcb = held_file("held-b.bin")
jobb, thb = copy_job(srcb)


def write_it():
    with open(srcb, "ab") as f:        # the program holding it writes it while it is copied
        f.write(os.urandom(4096))


BEFORE_COPY.append(write_it)
time.sleep(0.2)
PASSES[0] = 0
del FIRED[:]
AT_SECOND.append(let_copy_end(jobb))
nb = daemon.relieve(FS, NEED)
thb.join(20)
daemon.drop_wait(FS, 15)
check("r4 the copy was given up between the passes and its partial copy is gone from tmp/",
      FIRED == [2] and jobb["done"] and not jobb["ok"] and not os.path.exists(MNT + "/.sk/" + jobb["tmp"]),
      "fired %s done %s ok %s why %s" % (FIRED, jobb["done"], jobb["ok"], jobb["why"]))
check("r4 relieve() let go of only what the room asked for (one), the first and last versions stay",
      nb == 1 and FS.free() >= FS.floor + NEED and there(ob[0]) and there(ob[3]),
      "n=%s free %d" % (nb, FS.free()))

left = os.listdir(MNT + "/.sk/tmp")
check("no copy left behind in the store's tmp", not left, str(left[:5]))
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
