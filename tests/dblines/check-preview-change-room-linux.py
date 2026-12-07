#!/usr/bin/env python3
"""Linux engine, the preview's room for a change (29 Nov).  On a disk that cannot clone (ext4 for one) the real
go-back (Undoer.change) first keeps a copy of how a changed file over 4 KB is now, so that the go-back can itself be
taken back, and then writes the older version over it, which takes room where the older version holds data that the
file there now does not (Undoer.fits, sysx.reserve: whole blocks, and the disk's own records of them).
The preview (run_undo(dry=True), DryUndoer) left both out of its room count, so it could say a deleted file further
on fits that the go-back then named "the disk is full"; then it counted only how much bigger the file comes back, so
it said a changed file fits that the go-back then left as it was (gate 29 Nov).  Now both are counted, in the
go-back's order, the write with the go-back's own count.

c1  the copy's room, the block writing it out may take on ext4 (sysx.sync_slack) and 2000 bytes free, a changed
    6000-byte file the go-back reaches first, then a deleted 6000-byte file: the copy takes its 6000 bytes in whole
    blocks (sysx.copy_room: 6 KB on 1 KB blocks, one page on a 16 KB tmpfs), so the deleted file is named "the disk
    is full", with 2.0 KB free, and the preview is not ok
c2  no false alarm: room for all: no row, ok (passes before and after)
c3  a block and 4000 bytes free, a 1000-byte file (no copy: up to 4 KB goes in a pack) written back to a block and
    3000 bytes first: the room it takes is counted, so the deleted 6000-byte file is named "the disk is full".  Sized
    from the disk's block size (statvfs f_bsize) so the growth takes one more block on every disk (on a 16 KB-page
    tmpfs 1000 -> 7000 stays in one block and rightly takes no room)
c4  the copy of how the changed file is now is kept already (the same size and times): no room counted for it, the
    deleted file fits, no row (passes before and after)
c5  3000 free, a changed 6000-byte file whose copy does not fit as it stands: the go-back lets go of in-between
    versions first, which is not counted here, so the deleted file is named "may not fit", never the sure
    "the disk is full"
c6  a disk that clones (cow): a change takes no room, no row (passes before and after)
c7  a 4096-byte file written back to a block and 4096 bytes (one more block on every disk) with one byte less free
    than the go-back's own count (sysx.room_needed over sysx.write_spans): the changed file is named "the disk is
    full", with those numbers, in exact bytes where the two would read the same (daemon.room_pair)
c8  the same with exactly that much free: no row, ok
c9  10000 free, a 6000-byte file written back to 20000 bytes where the go-back would let go of in-between versions
    first to keep its copy: the changed file is named "may not fit", never "the disk is full"

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (run_undo dry, DryUndoer.change/delete, _room, _change_room,
_write_room), skd/sysx.py (room_needed, write_spans).  STAND-IN: the disk's free room (a small FS object over a temp
folder whose free() is set by the test, as in check-preview-room-linux.py); the diary lines are handed to run_undo
directly.  CONTROL: on main c1 and c3 fail (no row: the preview promised the deleted file) and c5 fails (it says
"the disk is full"); without the go-back's own count c7 fails where the go-back counts more than the growth (no
row), and c9 says "the disk is full".
"""
import json, os, sys, tempfile, time, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import blocks_now                              # noqa: E402  the preview reads a kept copy's room from st_blocks
BASE_DIR = blocks_now.base()
if BASE_DIR is None:
    print("SKIP no folder here counts a file's blocks as it is written (blocks_now.py): the stand-in disk cannot be measured")
    sys.exit(0)
W = tempfile.mkdtemp(prefix="pcroom.", dir=BASE_DIR)
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
HOME = MNT + "/home"
os.makedirs(HOME)
BS = os.statvfs(MNT).f_bsize or 4096       # the disk's block size: 4 KB on ext4, 16 KB on a 16 KB-page tmpfs
CP = -(-6000 // BS) * BS                   # the room a dense 6000-byte copy takes there (sysx.copy_room, ext4-like)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return FREE[0]

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)
    packs = {}


FREE = [1 << 40]
FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
S = daemon.S
S.fss = [FS]
S.by_dev = {FS.dev: FS}
S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
S.watching = True
S.idle_at = time.time() - 100000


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
daemon.log = lambda *a, **k: None
daemon.lease_want = lambda *a, **k: None
UID = os.getuid()
GID = os.getgid()
CRED = (UID, [GID])
NEXT = [100]


def keep(name, data):
    oid = "%s%d" % (name.replace(".", ""), NEXT[0])
    NEXT[0] += 1
    with open("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), "wb") as f:
        f.write(data)
    return "o:" + oid


def numbered(*lines):
    out = []
    for e in lines:
        NEXT[0] += 1
        out.append(dict(e, n=NEXT[0]))
    return out


def rows(rep, p):
    return [x.get("why") for x in rep.get("not_restored") or [] if x.get("path") == p]


def gone(name, size):
    p = HOME + "/" + name
    D = os.urandom(size)
    with open(p, "wb") as f:
        f.write(D)
    mt = os.stat(p).st_mtime_ns
    hx = X.handle_of(path=p).hex()
    obj = keep(name, D)
    os.unlink(p)
    return p, {"op": "delete", "path": p, "fs": MNT, "h": hx, "obj": obj, "size": size, "mt": mt,
               "meta": [0o100644, UID, GID]}


def changed(name, now, then):
    """A file that is `now` bytes and was `then` bytes at the time: the go-back writes the older version back."""
    p = HOME + "/" + name
    with open(p, "wb") as f:
        f.write(os.urandom(now))
        f.flush()
        os.fsync(f.fileno())
    hx = X.handle_of(path=p).hex()
    st = os.stat(p)
    return p, hx, {"op": "change", "path": p, "fs": MNT, "h": hx, "before": keep(name, os.urandom(then)), "bs": then,
                   "bm": st.st_mtime_ns - 10 ** 9, "size": now, "uid": UID}


def dry(lines):
    return daemon.run_undo(lines, CRED, "test", dry=True)


def scene(tag, free, now, then, kept=False):
    """A deleted 6000-byte file (older) and a changed file (newer, so the go-back reaches it first)."""
    FREE[0] = free
    pc, hx, ec = changed(tag + "chg.bin", now, then)
    if kept:
        S.shadow[FS.tag + bytes.fromhex(hx)] = daemon.sig_of(os.stat(pc))
    p, e = gone(tag + "del.bin", 6000)
    T = time.time() - 100
    rep = dry(numbered(dict(e, t=T + 1), dict(ec, t=T + 2)))
    return pc, p, rep


# c1: the copy of how the changed file is now takes the room
SL = getattr(X, "sync_slack", lambda fd, kind=None: 0)(FS.sfd, FS.type)   # the block writing the copy out may take
pc, p, rep = scene("c1", CP + SL + 2000, 6000, 6000)
w = rows(rep, p)
check("c1_copy_counted: %d free, a changed 6000-byte file first (its copy takes %d in %d-byte blocks, and %d for "
      "writing it out): the deleted 6000-byte file is named \"the disk is full\" and the preview is not ok"
      % (CP + SL + 2000, CP, BS, SL),
      len(w) == 1 and "the disk is full" in (w[0] or "") and "6.0 KB" in w[0] and "2.0 KB" in w[0]
      and not rows(rep, pc) and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c2: room for all
pc, p, rep = scene("c2", 1 << 40, 6000, 6000)
check("c2_room_no_row: room for all: no row, ok", not rows(rep, p) and not rows(rep, pc) and rep.get("ok") is True,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c3: a bigger version takes room
pc, p, rep = scene("c3", BS + 4000, 1000, BS + 3000)
w = rows(rep, p)
check("c3_growth_counted: %d free, a 1000-byte file written back to %d bytes first (%d-byte blocks): the deleted "
      "6000-byte file is named \"the disk is full\"" % (BS + 4000, BS + 3000, BS),
      len(w) == 1 and "the disk is full" in (w[0] or "") and not rows(rep, pc) and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c4: the copy is kept already: no room for it
pc, p, rep = scene("c4", 8000, 6000, 6000, kept=True)
check("c4_kept_no_room: the copy of how it is now is kept already: the deleted file fits, no row",
      not rows(rep, p) and not rows(rep, pc) and rep.get("ok") is True,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c5: the copy fits only if in-between versions are let go of: "may not fit"
pc, p, rep = scene("c5", 3000, 6000, 6000)
w = rows(rep, p)
check("c5_unsure_maybe: 3000 free, the copy of a changed 6000-byte file does not fit as it stands: the deleted file "
      "is named \"may not fit\", not \"the disk is full\"",
      len(w) == 1 and "may not fit" in (w[0] or "") and "the disk is full" not in (w[0] or "") and "6.0 KB" in w[0]
      and not rows(rep, pc) and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c6: a disk that clones
FS.cow = True
pc, p, rep = scene("c6", 10, 6000, 7000)
FS.cow = False
check("c6_cow_no_row: on a disk that clones a change takes no room: no row", not rows(rep, p) and not rows(rep, pc),
      "rows %s" % rep.get("not_restored"))


def changed_only(tag, free, now, then):
    """Only a changed file: `now` bytes, written back to the `then`-byte version kept."""
    FREE[0] = free
    pc, hx, ec = changed(tag + "chg.bin", now, then)
    return pc, ec


def exact_need(pc, ec):
    """The go-back's own count for writing the kept version over pc (sysx.reserve's numbers)."""
    fd = os.open(pc, os.O_RDONLY)
    src = os.open("%s/.sk/obj/%s/%s" % (MNT, ec["before"][2:][-2:], ec["before"][2:]), os.O_RDONLY)
    try:
        return X.room_needed(fd, X.write_spans(os.fstat(src).st_size, src))
    finally:
        os.close(fd)
        os.close(src)


# c7/c8: the preview counts the very room the go-back counts (gate 29 Nov: with growth, or growth and one block,
# free the preview said fits and the go-back left the file as it was).  A 4096-byte file (no copy: it goes in a
# pack) written back to a block and 4096 bytes, so one more block on every disk: the go-back needs whole blocks and
# the disk's records of them.
pc, ec = changed_only("c7", 0, 4096, BS + 4096)
want = exact_need(pc, ec)
grow = X.need_bytes(os.stat("%s/.sk/obj/%s/%s" % (MNT, ec["before"][2:][-2:], ec["before"][2:]))) - X.need_bytes(os.stat(pc))
print("note c7: the go-back counts %d, the growth alone is %d%s" % (want, grow, " (the gate's case)" if want > grow else ""))
FREE[0] = want - 1
T = time.time() - 100
rep = dry(numbered(dict(ec, t=T)))
w = rows(rep, pc)
wn, wf = daemon.room_pair(want, want - 1)
check("c7_exact_refuse: one byte less free than the go-back counts: the changed file is named \"the disk is full\" "
      "with the go-back's own numbers (%s more, %s free)" % (wn, wf),
      len(w) == 1 and "the disk is full" in (w[0] or "") and wn != wf and wn in w[0] and wf in w[0]
      and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

pc, ec = changed_only("c8", 0, 4096, BS + 4096)
FREE[0] = exact_need(pc, ec)
rep = dry(numbered(dict(ec, t=T)))
check("c8_exact_fits: as much free as the go-back counts: no row, ok",
      not rows(rep, pc) and rep.get("ok") is True, "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

# c9: the copy of the changed file finds room only once in-between versions are let go of: the changed file itself is
# said "may not fit", never the sure "the disk is full"
FS.floor = 1 << 20
pc, ec = changed_only("c9", 10000, 6000, 20000)
rep = dry(numbered(dict(ec, t=T)))
FS.floor = 0
w = rows(rep, pc)
check("c9_unsure_change: 10000 free, a 6000-byte file written back to 20000 bytes where the go-back would let go of "
      "in-between versions first: named \"may not fit\", not \"the disk is full\"",
      len(w) == 1 and "may not fit" in (w[0] or "") and "the disk is full" not in (w[0] or "")
      and rep.get("ok") is False, "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
