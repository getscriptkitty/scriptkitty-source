#!/usr/bin/env python3
"""Linux engine: coalescing of capped copies (slice 2 of the disk-burn fix, on top of the copy cap).
A file changed again inside its copy gap (PIC_GAP) gets no copy at that change; its newest bytes get ONE copy when the
gap ends, and at a bookmark at once.  So the versions inside one gap become one version, the last, and a go-back to a
bookmark has the file's bytes at that bookmark.  Its unkept row ends only once that copy exists.
Rows:
  c1  inside the gap, room_back does not end the file's unkept row (before this, it wrote "kept again" within 5 s
      although no copy existed; CONTROL on the cap alone: FAIL)
  c2  inside the gap, the sweep makes no copy (the cap still holds)
  c3  when the gap ends, the sweep makes one copy, of the newest bytes, and ends the row
  c4  at a bookmark inside the gap, one copy of the newest bytes is made at once (past the cap)
  c5  a file that got a picture of its own again is not pictured over (nothing owed for it)
  c6  the store still grows by under 2.4 times the file over 140 appends in one gap plus its sweep
  c7  CONTROL: with the sweep switched off the newest bytes have no copy after the gap (c3 would fail)
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, pic_capped, pic_owed_sweep, room_back, noroom_note,
noroom_map, kept_again, take_shadow, journal).  STAND-IN: the disk (a tiny FS object over a temp folder), the clock
(daemon._now), opening by handle (no root here: oread/open_handle open the path), and the open (the steps heavy()
takes).  NOT covered: the real bookmark call (handle_ctl "mark" calls the sweep before its line: the VM row), a real
fanotify open, a copy-on-write disk (never capped)."""
import json, os, sys, tempfile, time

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
W = tempfile.mkdtemp(prefix="coal.")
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

    def tmp(self):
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
SWEEP = getattr(daemon, "pic_owed_sweep", None)
OWED = getattr(daemon, "PIC_OWED", None)


def store_bytes():
    seen, n = set(), 0
    for d in ("obj", "shd"):
        for root, _ds, fs_ in os.walk(MNT + "/.sk/" + d):
            for f in fs_:
                st = os.stat(os.path.join(root, f))
                if st.st_ino not in seen:
                    seen.add(st.st_ino)
                    n += st.st_blocks * 512
    return n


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


def sweep(at_mark=False):
    return SWEEP(at_mark=at_mark) if SWEEP else 0


if hasattr(daemon, "PIC_BIG"):
    daemon.PIC_BIG = 8 << 20                      # the 16 MiB file stands in for the 500 MB one (cap from 64 MiB)
SIZE = 16 << 20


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


check("coalesce: the sweep exists (CONTROL on the cap alone: absent)", SWEEP is not None and OWED is not None)

# c1-c3, c6: one file appended every 2 s inside one gap
p, fd, hk = new_file("transcript.log")
first = daemon.make_shadow(FS, hk, fd, os.fstat(fd), path=p)
base = store_bytes()
made = 0
for i in range(10):
    CLOCK[0] += 2.0
    append(p, i)
    if open_for_write(p, fd, hk) is True:
        made += 1
check("c0 the cap holds: no copy at the appends", first is True and made == 0, "copies=%d" % made)
CLOCK[0] += 5.0
daemon.room_back()
check("c1 inside the gap room_back leaves the unkept row (no false kept-again)",
      hk in daemon.noroom_map() and not again_lines(hk), "row=%s again=%d" % (hk in daemon.noroom_map(), len(again_lines(hk))))
check("c2 inside the gap the sweep makes no copy", sweep() == 0 and hk not in S.shadow)
for i in range(10, 140):
    CLOCK[0] += 2.0
    append(p, i)
    open_for_write(p, fd, hk)
CLOCK[0] = 1000.0 + daemon.PIC_GAP + 1.0
daemon.room_back()                                   # its turn runs the sweep once the gap has ended
now_bytes = open(p, "rb").read()
pic = picture_bytes(hk)
check("c3 at the gap's end one copy of the newest bytes is made", pic is not None and pic == now_bytes,
      "picture=%s file=%d" % (None if pic is None else len(pic), len(now_bytes)))
check("c3 and the unkept row ends with a kept-again line", hk not in daemon.noroom_map() and len(again_lines(hk)) == 1,
      "row=%s again=%d" % (hk in daemon.noroom_map(), len(again_lines(hk))))
check("c3 nothing owed for it after", OWED is not None and hk not in OWED)
final = os.fstat(fd).st_size
grew = store_bytes() - base
check("c6 the store grows by under 2.4 times the file over 140 appends and the sweep", grew < 2.4 * final,
      "grew=%d file=%d" % (grew, final))

# c4: a bookmark inside the gap
p2, fd2, hk2 = new_file("chat2.log")
daemon.make_shadow(FS, hk2, fd2, os.fstat(fd2), path=p2)
CLOCK[0] += 2.0
append(p2, 900)
open_for_write(p2, fd2, hk2)
CLOCK[0] += 2.0
append(p2, 901)
open_for_write(p2, fd2, hk2)
n4 = sweep(at_mark=True)
if hasattr(daemon, "owed_wait"):
    daemon.owed_wait(60.0)                       # a file of PIC_BIG or more is copied on the "owedcopy" thread
pic2 = picture_bytes(hk2)
check("c4 at a bookmark inside the gap one copy of the newest bytes is made (a big file's off the events thread)",
      (n4 >= 1 or S.stats.get("owed_bg_made", 0) >= 1) and pic2 == open(p2, "rb").read(),
      "made=%d picture=%s" % (n4, None if pic2 is None else len(pic2)))
check("c4 its row ends", hk2 not in daemon.noroom_map())

# c5: a file that got its own picture again is not pictured over
p3, fd3, hk3 = new_file("chat3.log")
daemon.make_shadow(FS, hk3, fd3, os.fstat(fd3), path=p3)
CLOCK[0] += 2.0
append(p3, 950)
open_for_write(p3, fd3, hk3)
CLOCK[0] += daemon.PIC_GAP + 1.0
append(p3, 951)
open_for_write(p3, fd3, hk3)                        # past the gap: its own change pictures it
held = picture_bytes(hk3)
append(p3, 952)                                      # changed again, not opened yet: its picture is the one before
sweep()
check("c5 a file with a picture of its own is not pictured over", picture_bytes(hk3) == held and
      (OWED is None or hk3 not in OWED))

# c7 CONTROL: no sweep, no copy of the newest bytes after the gap
p4, fd4, hk4 = new_file("chat4.log")
daemon.make_shadow(FS, hk4, fd4, os.fstat(fd4), path=p4)
CLOCK[0] += 2.0
append(p4, 960)
open_for_write(p4, fd4, hk4)
CLOCK[0] += daemon.PIC_GAP + 1.0
saved = daemon.pic_owed_sweep if SWEEP else None
if SWEEP:
    daemon.pic_owed_sweep = lambda at_mark=False: 0
try:
    daemon.room_back()
finally:
    if saved:
        daemon.pic_owed_sweep = saved
check("c7 CONTROL: with the sweep off the newest bytes have no copy after the gap", picture_bytes(hk4) is None)
print("check-copy-coalesce-linux: %d FAIL" % len(fails))
sys.exit(1 if fails else 0)
