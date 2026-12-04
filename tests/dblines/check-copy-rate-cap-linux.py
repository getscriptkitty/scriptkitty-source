#!/usr/bin/env python3
"""Linux engine: a file changed again and again gets at most one whole copy per PIC_GAP (10 minutes).
Why: the first run on a real machine (a real machine, 3 Dec, 0.2.1117 covering /) found a chat transcript appended every 2 s
copied whole at each append: 490 GB written in 33 minutes.  This is the stopgap before the grown picture: past the
cap no copy is made, and the file is named the way a change with no room for a copy is (noroom_note).
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, pic_capped, noroom_note, noroom_map, take_shadow,
journal).  STAND-IN: the disk (a tiny FS object over a temp folder, as tests/dblines/check-kept-copy-linux.py), the
clock (daemon._now), and the open: the steps are the ones heavy() takes (take_shadow, its change line, make_shadow).
Scale: a 16 MiB file appended every 2 s for 5 minutes (150 appends) stands in for the 500 MB row; the store must grow
by under 2.4 times the file (1.2 GB for 500 MB).  NOT covered: a real fanotify open, a copy-on-write disk (clones are
not capped: they cost no room), a real 500 MB file (the VM row)."""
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
W = tempfile.mkdtemp(prefix="cap.")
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


daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CLOCK = [1000.0]
daemon._now = lambda: CLOCK[0]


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


SHIPPED_BIG = getattr(daemon, "PIC_BIG", None)   # the size from which a file is capped, as shipped
if SHIPPED_BIG is not None:
    daemon.PIC_BIG = 8 << 20                      # the 16 MiB file stands in for the 500 MB one
SIZE = 16 << 20
p = MNT + "/home/transcript.log"
with open(p, "wb") as f:
    f.write(os.urandom(SIZE))
fd = os.open(p, os.O_RDONLY)
hk = FS.tag + X.handle_of(path=p)
S.files[hk] = (0o100644, UID, os.getgid())
first = daemon.make_shadow(FS, hk, fd, os.fstat(fd), path=p)
check("cap: the first copy of a file is made", first is True)
base = store_bytes()
made = 0
for i in range(150):
    CLOCK[0] += 2.0
    with open(p, "ab") as f:
        f.write(os.urandom(64 << 10))
    os.utime(p, ns=(int((T + i) * 1e9),) * 2)
    if open_for_write(p, fd, hk) is True:
        made += 1
final = os.fstat(fd).st_size
grew = store_bytes() - base
check("cap: no whole copy inside the 10 minutes after the last", made == 0, "copies=%d of 150 appends" % made)
check("cap: the store grows by under 2.4 times the file (1.2 GB for 500 MB)", grew < 2.4 * final,
      "grew=%d file=%d (a copy at each append: about %d)" % (grew, final, 150 * final))
nr = daemon.noroom_map().get(hk)
check("cap: status names the file as going through unkept", nr is not None and nr.get("path") == p,
      repr(nr)[:200])
lines = [e for e in read_j() if e.get("op") == "unprotected" and e.get("h") == hk[1:].hex()]
check("cap: the diary names the file for the go-back", len(lines) >= 1 and all(e.get("noroom") for e in lines),
      "lines=%d" % len(lines))
check("cap: the diary says why", any(daemon.PIC_WHY in json.dumps(e) for e in lines))
check("cap: its row says capped, not short of room (status, the low-disk list)", bool(nr and nr.get("capped")),
      repr(nr)[:120])
again0 = len([e for e in read_j() if e.get("op") == "held" and e.get("again")])
for _ in range(5):
    CLOCK[0] += 5.0
    daemon.room_back()
again1 = len([e for e in read_j() if e.get("op") == "held" and e.get("again")])
check("cap: inside its 10 minutes the room pass writes no kept-again line and the row stays",
      again1 == again0 and hk in daemon.noroom_map(), "kept-again lines %d -> %d" % (again0, again1))
S.noroom = None
check("cap: a restart still names the file (read back from the diary)", hk in daemon.noroom_map())
check("cap: and still as capped", bool((daemon.noroom_map().get(hk) or {}).get("capped")))
CLOCK[0] += daemon.PIC_GAP
with open(p, "ab") as f:
    f.write(b"x" * 4096)
again = open_for_write(p, fd, hk)
check("cap: past the 10 minutes a whole copy is made again", again is True)
# not capped: a document or source file changed twice inside 10 minutes keeps its in-between version (pair gate
# 3 Dec, VM 115: with every file over 4 KB capped, a go-back lost 73 of 4,046 project files and two in-place edits)
if SHIPPED_BIG is not None:
    daemon.PIC_BIG = SHIPPED_BIG
for name, size in (("doc2m.bin", 2 << 20), ("data40m.bin", 40 << 20)):
    q = MNT + "/home/" + name
    with open(q, "wb") as f:
        f.write(os.urandom(size))
    qfd = os.open(q, os.O_RDONLY)
    qk = FS.tag + X.handle_of(path=q)
    S.files[qk] = (0o100644, UID, os.getgid())
    daemon.make_shadow(FS, qk, qfd, os.fstat(qfd), path=q)
    got = []
    for i in range(3):
        CLOCK[0] += 60.0
        with open(q, "r+b") as f:
            f.seek(4096 * (i + 1))
            f.write(os.urandom(4096))
        os.utime(q, ns=(int((T + 300 + i) * 1e9),) * 2)
        got.append(open_for_write(q, qfd, qk))
    os.close(qfd)
    check("small: a %d MB file edited in place 3 times a minute apart gets a copy each time" % (size >> 20),
          got == [True, True, True] and qk not in daemon.noroom_map(), "made=%r" % got)
# control: with the cap off, every append is a whole copy
daemon.PIC_GAP = 0.0
before = store_bytes()
made = 0
for i in range(5):
    CLOCK[0] += 2.0
    with open(p, "ab") as f:
        f.write(os.urandom(64 << 10))
    os.utime(p, ns=(int((T + 500 + i) * 1e9),) * 2)
    if open_for_write(p, fd, hk) is True:
        made += 1
check("cap control: without the cap each append is a whole copy", made == 5 and store_bytes() - before > 4 * final,
      "copies=%d grew=%d" % (made, store_bytes() - before))
import shutil
shutil.rmtree(W, ignore_errors=True)          # its files are hundreds of MB: never left in /tmp
print("check-copy-rate-cap-linux: %d FAIL" % len(fails))
sys.exit(1 if fails else 0)
