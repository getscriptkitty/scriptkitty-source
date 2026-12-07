#!/usr/bin/env python3
"""Linux engine, the preview's room (found 28 Nov): on ext4 a go-back of a deleted file writes a new file from the kept
copy, so it needs room, and on a full disk it puts nothing back for that file and names it ("the disk is full").  The
preview (`sk back ... --dry-run`, run_undo(dry=True)) said it would come back.  Now it counts that room against the
room free on the disk plus the room the same go-back gave back before it (a file made after the time and taken away
first), in the order the go-back writes, and names each file that would not fit.

r1  a deleted 6000-byte file, 3000 bytes free: the preview names it, "the disk is full", with how much it needs and
    how much is free, and is not ok
r2  two deleted 6000-byte files, 10000 bytes free: one fits, the other is named (exactly one row)
r3  no false alarm: room for both: no row, ok (passes before and after)
r4  a disk that clones (cow): no room is counted, no row (passes before and after)
r5  the go-back itself, room for it: the file comes back whole (passes before and after)
r6  the gate's t2 shape: 0 bytes free, a 20000-byte file made after the time that the go-back takes away first, and
    a deleted 6000-byte file: the room the go-back frees is counted, so the deleted file is NOT named and the
    preview is ok (the real go-back put such a file back whole, ok True, on a full tmpfs)
r7  0 free, a 30000-byte file the go-back writes back to 1000 bytes first, and a deleted 6000-byte file: that room
    is not counted, so the row says the file "may not fit", never the sure "the disk is full"
r8  0 free, the made file has a second name (a hard link): taking it away gives no room back, so the deleted file
    is named "the disk is full" (no room counted twice; passes before and after)

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (run_undo dry and not, DryUndoer.create/change/delete,
Undoer.delete).  STAND-IN: the disk (a small FS object over a temp folder whose free() is set by the test, as in
check-late-change-linux.py); the diary lines are handed to run_undo directly.  CONTROL: on main before the room count
r1, r2 and r8 fail (no row: the preview promised the files) and r7 fails (no row); on the first room count, which
counted only put-backs, r6 fails (it named the file the go-back puts back) and r7 fails ("the disk is full").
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
W = tempfile.mkdtemp(prefix="proom.", dir=BASE_DIR)
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
HOME = MNT + "/home"
os.makedirs(HOME)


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


def content(p):
    try:
        return open(p, "rb").read()
    except OSError:
        return None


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
    return p, D, {"op": "delete", "path": p, "fs": MNT, "h": hx, "obj": obj, "size": size, "mt": mt,
                  "meta": [0o100644, UID, GID]}


def made(name, size):
    """A file made after the time and still there: the go-back takes it away (its create line)."""
    p = HOME + "/" + name
    with open(p, "wb") as f:
        f.write(os.urandom(size))
        f.flush()
        os.fsync(f.fileno())
    return p, {"op": "create", "path": p, "fs": MNT, "h": X.handle_of(path=p).hex(), "uid": UID}


def shrinks(name, now, then):
    """A file that is `now` bytes and was `then` bytes at the time: the go-back writes it back smaller."""
    p = HOME + "/" + name
    B = os.urandom(then)
    with open(p, "wb") as f:
        f.write(os.urandom(now))
    hx = X.handle_of(path=p).hex()
    st = os.stat(p)
    return p, {"op": "change", "path": p, "fs": MNT, "h": hx, "before": keep(name, B), "bs": then,
               "bm": st.st_mtime_ns - 10 ** 9, "size": now, "uid": UID}


def dry(lines):
    return daemon.run_undo(lines, CRED, "test", dry=True)


T = time.time() - 100

# r1: one file that does not fit
FREE[0] = 3000
p, D, e = gone("r1.bin", 6000)
rep = dry(numbered(dict(e, t=T + 1)))
w = rows(rep, p)
check("r1_full_named: the preview names a deleted file that would not fit, \"the disk is full\", and is not ok",
      len(w) == 1 and "the disk is full" in (w[0] or "") and "6.0 KB" in w[0] and "3.0 KB" in w[0]
      and rep.get("ok") is False and content(p) is None, "rows %s ok %s" % (w, rep.get("ok")))

# r2: two files, room for one
FREE[0] = 10000
p1, D1, e1 = gone("r2a.bin", 6000)
p2, D2, e2 = gone("r2b.bin", 6000)
rep = dry(numbered(dict(e1, t=T + 1), dict(e2, t=T + 2)))
named = [x for x in rep.get("not_restored") or [] if x.get("path") in (p1, p2)]
check("r2_one_fits: room for one of two: exactly one is named (the second the go-back writes, %s)" % "r2a.bin",
      len(named) == 1 and named[0]["path"] == p1 and "the disk is full" in (named[0].get("why") or ""),
      "rows %s" % named)

# r3: room for both
FREE[0] = 1 << 40
p1, D1, e1 = gone("r3a.bin", 6000)
p2, D2, e2 = gone("r3b.bin", 6000)
rep = dry(numbered(dict(e1, t=T + 1), dict(e2, t=T + 2)))
check("r3_room_no_row: room for both: no row, ok", not rows(rep, p1) and not rows(rep, p2) and rep.get("ok") is True,
      "rows %s" % rep.get("not_restored"))

# r4: a disk that clones takes no room
FREE[0] = 10
FS.cow = True
p, D, e = gone("r4.bin", 6000)
rep = dry(numbered(dict(e, t=T + 1)))
FS.cow = False
check("r4_cow_no_row: on a disk that clones, no room is counted: no row", not rows(rep, p), "rows %s" % rows(rep, p))

# r5: the go-back itself
FREE[0] = 1 << 40
p, D, e = gone("r5.bin", 6000)
rep = daemon.run_undo(numbered(dict(e, t=T + 1)), CRED, "test")
check("r5_goback_whole: the go-back itself, with room: the file comes back whole", content(p) == D and not rows(rep, p),
      "rows %s" % rows(rep, p))

# r6: the gate's t2: a made file taken away first frees the room the deleted one needs
FREE[0] = 0
pm, em = made("r6made.bin", 20000)          # made first, so the deleted file's place on the disk is not reused by it
p, D, e = gone("r6del.bin", 6000)
fst = os.stat(pm)
rep = dry(numbered(dict(e, t=T + 1), dict(em, t=T + 2)))
check("r6_freed_counted: 0 free, a 20000-byte file made after the time is taken away first: the deleted 6000-byte "
      "file is not named and the preview is ok",
      not rows(rep, p) and not rows(rep, pm) and rep.get("ok") is True and content(pm) is not None
      and X.need_bytes(fst) >= 6000,
      "rows %s ok %s need_bytes(made) %d" % (rep.get("not_restored"), rep.get("ok"), X.need_bytes(fst)))
os.unlink(pm)

# r7: a file written smaller first: that room is not counted, said as "may not fit"
FREE[0] = 0
ps, es = shrinks("r7small.bin", 30000, 1000)
p, D, e = gone("r7del.bin", 6000)
rep = dry(numbered(dict(e, t=T + 1), dict(es, t=T + 2)))
w = rows(rep, p)
check("r7_shrink_maybe: 0 free, a file written back smaller first: the deleted file is named \"may not fit\", "
      "not \"the disk is full\"",
      len(w) == 1 and "may not fit" in (w[0] or "") and "the disk is full" not in (w[0] or "") and "6.0 KB" in w[0]
      and not rows(rep, ps) and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))
os.unlink(ps)

# r8: a made file with a second name gives no room back
FREE[0] = 0
pm, em = made("r8made.bin", 20000)
os.link(pm, HOME + "/r8other.bin")
p, D, e = gone("r8del.bin", 6000)
rep = dry(numbered(dict(e, t=T + 1), dict(em, t=T + 2)))
w = rows(rep, p)
check("r8_link_no_room: 0 free, the made file has a second name: no room is counted, the deleted file is named "
      "\"the disk is full\"",
      len(w) == 1 and "the disk is full" in (w[0] or "") and rep.get("ok") is False,
      "rows %s ok %s" % (rep.get("not_restored"), rep.get("ok")))

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
