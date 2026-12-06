#!/usr/bin/env python3
"""Linux engine: at a bookmark, the whole copy owed to a big file is not made on the events thread.
Why: a bookmark copied an owed 1 GiB file whole on the events thread (pic_owed_sweep at the bookmark), and every
event waited for that copy (gate of 4 Dec, r3).  Now a file of PIC_BIG or more that a bookmark owes a whole copy is
copied on the "owedcopy" thread, one file at a time, and the copy is dropped if the file changes while it is made.
Until the copy exists the file stays owed and its unkept row stands, so a go-back to that bookmark names the file.
Rows:
  m1  the bookmark's sweep makes no copy of PIC_BIG or more on the calling (events) thread, and the copy is made
      after it on another thread (CONTROL fc87b48: copied on the events thread, FAIL)
  m2  that copy holds the file's bytes, nothing is owed for it after, and its unkept row ends with one kept-again
      line
  m3  a file written while its copy is made gets none: no picture, still owed, its row stands, no kept-again line,
      nothing left in tmp/
  m4  the next bookmark, the file unchanged since, gets it the copy
  m5  two owed files: their copies are made one at a time
  m6  the wiring: a go-back's own bookmark goes through the bookmark call, and the bookmark says how long it took
  m7  no write between the bookmark and its copy: the copy is made, and a go-back to that bookmark (after later
      writes) gives the file as it was at the bookmark, rc 0, nothing named
  m8  a write between the bookmark and its copy: no copy is made of the later bytes (CONTROL 2f1355a: it copies
      them, FAIL), the file stays owed and its row stands; a go-back to that bookmark names it once, rc 1, and
      leaves it as it is
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, picture_placed, pic_capped, pic_owed_sweep,
owed_later, owed_copy_one, owed_wait, kept_again, noroom_map, take_shadow, journal, run_undo).  STAND-IN: the disk
(a tiny FS object over a temp folder), the clock of the copy cap (daemon._now), opening by handle (oread/open_handle
open the path), the open (the steps heavy() takes), and PIC_BIG is 8 MiB with 16 MiB files (the cap is from 64 MiB).
X.copy_file is wrapped to see which thread copies, and in m3 to write the file as its copy starts; in m8
owed_copy_one is held until the write after the bookmark is done.  NOT covered: the real bookmark call on a real
disk and the go-back after it (the VM row).  The size here makes no timing claim."""
import atexit, hashlib, inspect, json, os, shutil, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
W = tempfile.mkdtemp(prefix="markowed.")
atexit.register(shutil.rmtree, W, True)
open(W + "/.disposable", "w").close()
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.makedirs(MNT + "/home")


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    packs = {}

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)
        self.lk = threading.Lock()

    def tmp(self):
        with self.lk:
            self.tmpn += 1
            return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000
S = daemon.S


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


PATHS = {}
daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
daemon.fs_by_mnt = lambda m: FS
daemon.writers_remain = lambda *a, **k: False
daemon.oread = lambda fs, hk: (os.open(PATHS[hk], os.O_RDONLY) if hk in PATHS and os.path.exists(PATHS[hk]) else None)
daemon.live_path = lambda hk: PATHS.get(hk)
X.open_handle = lambda mfd, h, fl: os.open(PATHS[FS.tag + h], fl)
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CLOCK = [1000.0]
daemon._now = lambda: CLOCK[0]
daemon.PIC_BIG = 8 << 20
SIZE = 16 << 20
WAIT = getattr(daemon, "owed_wait", lambda timeout=30.0: True)
MAIN = threading.current_thread().name

REAL_COPY = X.copy_file
CALLS = []                                   # (thread name, size) of every whole copy
ACT, MAXACT = [0], [0]
TEAR = [None]                                # a path to write as its copy starts, off the calling thread
CLK = threading.Lock()


def copy_watch(src, dst, size, progress=None, punch=False):
    with CLK:
        ACT[0] += 1
        MAXACT[0] = max(MAXACT[0], ACT[0])
        CALLS.append((threading.current_thread().name, size))
        p, TEAR[0] = TEAR[0], None
    try:
        if p is not None and threading.current_thread().name != MAIN:
            append(p, 999)
        time.sleep(0.05)
        return REAL_COPY(src, dst, size, progress, punch)
    finally:
        with CLK:
            ACT[0] -= 1


X.copy_file = copy_watch


def new_file(name):
    p = MNT + "/home/" + name
    with open(p, "wb") as f:
        f.write(os.urandom(SIZE))
    fd = os.open(p, os.O_RDONLY)
    hk = FS.tag + X.handle_of(path=p)
    S.files[hk] = (0o100644, UID, os.getgid())
    PATHS[hk] = p
    return p, fd, hk


def append(p, i, n=64 << 10):
    with open(p, "ab") as f:
        f.write(os.urandom(n))
    os.utime(p, ns=(int((T + i) * 1e9),) * 2)


def open_for_write(p, fd, hk):
    """What heavy() does at an open for writing of a big file whose picture is old."""
    st = os.fstat(fd)
    old = S.shadow.get(hk)
    if old is not None and old != daemon.sig_of(st):
        b = daemon.take_shadow(FS, hk)
        daemon.journal("change", p, None, fs=MNT, h=hk[1:].hex(), before=b, bs=old[0], bm=old[1],
                       size=st.st_size, uid=UID, lost=(b is None))
    if S.shadow.get(hk) != daemon.sig_of(st):
        return daemon.make_shadow(FS, hk, fd, st, path=p)
    return None


def picture_bytes(hk):
    try:
        fd = os.open(daemon.shd_name(hk[1:].hex()), os.O_RDONLY, dir_fd=FS.sfd)
    except OSError:
        return None
    try:
        return os.read(fd, 1 << 30)
    finally:
        os.close(fd)


def again_lines(hk):
    return [e for e in read_j() if e.get("op") == "held" and e.get("again") and e.get("h") == hk[1:].hex()]


def owed_file(name, i):
    """A big file with a picture, changed twice inside its copy gap: the second change is capped, so it is owed."""
    p, fd, hk = new_file(name)
    daemon.make_shadow(FS, hk, fd, os.fstat(fd), path=p)
    for k in (0, 1):
        CLOCK[0] += 2.0
        append(p, i + k)
        open_for_write(p, fd, hk)
    return p, fd, hk


def big_on_main():
    return [c for c in CALLS if c[0] == MAIN and c[1] >= daemon.PIC_BIG]


# m1, m2
p1, fd1, hk1 = owed_file("chat1.log", 100)
check("setup: the file is owed and has an unkept row", hk1 in daemon.PIC_OWED and hk1 in daemon.noroom_map())
del CALLS[:]
t0 = time.monotonic()
daemon.pic_owed_sweep(at_mark=True)
dt = time.monotonic() - t0
WAIT(60.0)
off = [c for c in CALLS if c[0] != MAIN and c[1] >= daemon.PIC_BIG]
check("m1 the bookmark's sweep copies nothing of PIC_BIG or more on the events thread (CONTROL: FAIL)",
      not big_on_main() and len(off) == 1, "on events=%d off=%d sweep=%.3fs" % (len(big_on_main()), len(off), dt))
pic = picture_bytes(hk1)
check("m2 the copy holds the file's bytes", pic is not None and pic == open(p1, "rb").read(),
      "picture=%s" % (None if pic is None else len(pic)))
check("m2 nothing is owed for it after, and its row ends with one kept-again line",
      hk1 not in daemon.PIC_OWED and hk1 not in daemon.noroom_map() and len(again_lines(hk1)) == 1,
      "owed=%s row=%s again=%d" % (hk1 in daemon.PIC_OWED, hk1 in daemon.noroom_map(), len(again_lines(hk1))))

# m3, m4
p2, fd2, hk2 = owed_file("chat2.log", 200)
del CALLS[:]
TEAR[0] = p2
daemon.pic_owed_sweep(at_mark=True)
WAIT(60.0)
TEAR[0] = None
torn = S.stats.get("owed_bg_torn", 0)
check("m3 written while its copy is made: no picture, still owed, its row stands, no kept-again line",
      not big_on_main() and picture_bytes(hk2) is None and hk2 in daemon.PIC_OWED and hk2 in daemon.noroom_map()
      and not again_lines(hk2) and torn >= 1,
      "on events=%d picture=%s owed=%s row=%s torn=%d" % (len(big_on_main()), picture_bytes(hk2) is not None,
                                                          hk2 in daemon.PIC_OWED, hk2 in daemon.noroom_map(), torn))
check("m3 nothing is left in tmp/", os.listdir(MNT + "/.sk/tmp") == [], repr(os.listdir(MNT + "/.sk/tmp")))
daemon.pic_owed_sweep(at_mark=True)
WAIT(60.0)
pic = picture_bytes(hk2)
check("m4 the next bookmark, the file unchanged since, gets it the copy",
      not big_on_main() and pic is not None and pic == open(p2, "rb").read() and hk2 not in daemon.PIC_OWED
      and len(again_lines(hk2)) == 1)

# m5
p3, fd3, hk3 = owed_file("chat3.log", 300)
p4, fd4, hk4 = owed_file("chat4.log", 400)
del CALLS[:]
MAXACT[0] = 0
daemon.pic_owed_sweep(at_mark=True)
WAIT(60.0)
check("m5 two owed files: both copies made, one at a time",
      not big_on_main() and MAXACT[0] == 1 and picture_bytes(hk3) == open(p3, "rb").read()
      and picture_bytes(hk4) == open(p4, "rb").read(), "most at once=%d" % MAXACT[0])

# m6
src = inspect.getsource(daemon.handle_ctl)
check("m6 a go-back's own bookmark goes through the bookmark call", 'handle_ctl("mark", None)' in src)
check("m6 the bookmark says how long it held the events thread", "mark_secs_last" in src)

# m7, m8: a go-back to the bookmark
S.all_fs = [FS]
FS.root = MNT + "/.sk"                   # as check-grow-sweep-linux.py, for the go-back
CRED = (UID, [os.getgid()])


def sha_of(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def reopen(p, fd, hk):
    """What heavy() does at an open for writing after the bookmark: an older picture is taken for a change line
    (with its number, pn), then a whole copy is tried (capped inside its gap: the change goes through unkept)."""
    st = os.fstat(fd)
    old, pn = S.shadow.get(hk), S.pseq.get(hk)
    if old is not None and old != daemon.sig_of(st):
        b = daemon.take_shadow(FS, hk)
        daemon.journal("change", p, None, fs=MNT, h=hk[1:].hex(), before=b, bs=old[0], bm=old[1], size=st.st_size,
                       uid=UID, lost=(b is None), **({"pn": pn} if pn is not None and b is not None else {}))
    if S.shadow.get(hk) != daemon.sig_of(st):
        daemon.make_shadow(FS, hk, fd, st, path=p)


def goback(p, mark_n):
    return daemon.run_undo([x for x in read_j() if x.get("path") == p and x["n"] > mark_n], CRED, "test")


def named(rep, p):
    return [x for x in rep.get("not_restored") or [] if x.get("path") == p]


REAL_ONE = daemon.owed_copy_one
GATE = threading.Event()
GATE.set()


def gated_one(*a):
    GATE.wait(60.0)
    return REAL_ONE(*a)


daemon.owed_copy_one = gated_one                 # the thread looks it up by name at each copy

p7, fd7, hk7 = owed_file("chat7.log", 700)
daemon.pic_owed_sweep(at_mark=True)
mk7 = daemon.journal("mark", None, None)
WAIT(60.0)
sha7 = sha_of(p7)
check("m7 setup: the copy the bookmark owed is made and holds the file", picture_bytes(hk7) == open(p7, "rb").read())
append(p7, 701)
reopen(p7, fd7, hk7)
append(p7, 702)
reopen(p7, fd7, hk7)
rep7 = goback(p7, mk7["n"])
check("m7 no write between the bookmark and its copy: the go-back gives the bookmark's file, rc 0, names nothing",
      rep7.get("ok") and sha_of(p7) == sha7 and not named(rep7, p7),
      "ok=%s same=%s named=%s" % (rep7.get("ok"), sha_of(p7) == sha7, named(rep7, p7)))

p8, fd8, hk8 = owed_file("chat8.log", 800)
GATE.clear()
daemon.pic_owed_sweep(at_mark=True)
mk8 = daemon.journal("mark", None, None)
sha8 = sha_of(p8)
torn0 = S.stats.get("owed_bg_torn", 0)
append(p8, 801)
reopen(p8, fd8, hk8)
GATE.set()
WAIT(60.0)
check("m8 written between the bookmark and its copy: no copy, still owed, its row stands (CONTROL 2f1355a: FAIL)",
      picture_bytes(hk8) is None and hk8 in daemon.PIC_OWED and hk8 in daemon.noroom_map()
      and S.stats.get("owed_bg_torn", 0) > torn0,
      "picture=%s owed=%s row=%s torn=%d" % (picture_bytes(hk8) is not None, hk8 in daemon.PIC_OWED,
                                             hk8 in daemon.noroom_map(), S.stats.get("owed_bg_torn", 0) - torn0))
now8 = sha_of(p8)
rep8 = goback(p8, mk8["n"])
check("m8 the go-back to that bookmark names the file once, rc 1, and leaves it as it is",
      not rep8.get("ok") and len(named(rep8, p8)) == 1 and sha_of(p8) == now8 and now8 != sha8,
      "ok=%s named=%d same=%s" % (rep8.get("ok"), len(named(rep8, p8)), sha_of(p8) == now8))
daemon.owed_copy_one = REAL_ONE

for fd in (fd1, fd2, fd3, fd4, fd7, fd8):
    os.close(fd)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
