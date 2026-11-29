#!/usr/bin/env python3
"""Linux engine, L1 (VM 115 gate, 28 Nov, big.bin): a change line written after its file's delete line.

The save of a big file keeps its copy before it writes its line (800 MB took about 2 s on VM 115), and a delete
handled meanwhile is written first.  The go-back undoes newest first: the change met no file ("it is not there any
more") and the delete then put back the file as it was AFTER the change, the bytes the go-back was asked to take
away.  On VM 115 under load the late change line's own time was AFTER the delete's (run 1: delete n11300 t432.144,
change n15221 t434.076; run 2: delete n12291 t499.063, change n17551 t502.895), so time cannot tell it from a real
later change.  Now the test is what cannot happen: a change of a handle written after a delete of its last name,
with no create of that handle between them, was made before that delete, and is undone right after it.

c1  the late line as VM 115 wrote it (run 1): change 1.932 s AFTER the delete, written after it: the file comes back
    as it was at T (the before-change bytes), no row names it
c2  no false move: the same lines in their usual order give the same result (passes before and after)
c3  the late line as run 2 wrote it: change 3.832 s after the delete, other files' deletes between: as c1
c4  the move keeps the newest-first order of other lines: a second file's delete between them is put back too
c5  a handle made again (a create of the same handle between the delete and the change: a new file with the old
    number) is a new life: its change stays where it is
c6  a hard link: a delete of one name of a file that lives on (linked) ends nothing: a change after it stays
c7  the earlier shape (change time before the delete's, written after it) still moves
c8  delete, made again, deleted again, then the late change: it goes after the second delete, not the first

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (run_undo, Undoer.delete / change, late_changes).  STAND-IN: the
disk (a small FS object over a temp folder, as in check-back-at-time-linux.py); the diary lines are handed to
run_undo directly, as check-putback-linux.py does; c5 to c8 hand lines to late_changes alone.  CONTROL: on
e99f034 (no late_changes) c1, c3 and c5 to c8 fail (c5 to c8 find no late_changes there);
with the time test of the first try, c1, c3 and c8 fail.  Counting what the rule moves on a real diary:
tests/dblines/late-change-count.py DIARY.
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


W = tempfile.mkdtemp(prefix="late.")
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
        return 1 << 40

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)
    packs = {}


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


def big_file(name):
    """A file as it was at T (A), written over in place (B), then deleted: its kept copies and its two lines."""
    p = HOME + "/" + name
    A, B = os.urandom(6000), os.urandom(7000)
    with open(p, "wb") as f:
        f.write(A)
    os.utime(p, ns=(int((time.time() - 7200) * 1e9),) * 2)
    a_mt = os.stat(p).st_mtime_ns
    hx = X.handle_of(path=p).hex()
    with open(p, "r+b") as f:            # in place: the same file, as dd conv=notrunc writes it
        f.write(B)
    b_mt = os.stat(p).st_mtime_ns
    objA, objB = keep(name + "a", A), keep(name + "b", B)
    os.unlink(p)
    chg = {"op": "change", "path": p, "fs": MNT, "h": hx, "before": objA, "bs": len(A), "bm": a_mt, "size": len(B),
           "uid": UID}
    dele = {"op": "delete", "path": p, "fs": MNT, "h": hx, "obj": objB, "size": len(B), "mt": b_mt,
            "meta": [0o100644, UID, GID]}
    return p, A, B, chg, dele


def numbered(*lines):
    out = []
    for e in lines:
        NEXT[0] += 1
        out.append(dict(e, n=NEXT[0]))
    return out


def run(lines):
    return daemon.run_undo(lines, CRED, "test")


def content(p):
    try:
        return open(p, "rb").read()
    except OSError:
        return None


def rows(rep, p):
    return [x.get("why") for x in rep.get("not_restored") or [] if x.get("path") == p]


T = time.time() - 100

# c1: the late line as VM 115 wrote it (run 1: the change 1.932 s after the delete, written after it)
p, A, B, chg, dele = big_file("c1.bin")
lines = numbered(dict(dele, t=T + 10), dict(chg, t=T + 10 + 1.932))     # the delete written first, the change after it
rep = run(lines)
check("c1_late_change_undone_after_delete: a change line written after its delete, its time after it too, comes back "
      "as it was at T",
      content(p) == A and not rows(rep, p), "got %s, rows %s, ok %s" % (
          {None: "nothing", A: "the before-change bytes", B: "the after-change bytes"}.get(content(p), "other bytes"),
          rows(rep, p), rep.get("ok")))

# c2: usual order
p, A, B, chg, dele = big_file("c2.bin")
rep = run(numbered(dict(chg, t=T + 9), dict(dele, t=T + 10)))
check("c2_usual_order_same: the same lines in their usual order give the before-change bytes, no row",
      content(p) == A and not rows(rep, p), "rows %s" % rows(rep, p))

# c3: run 2's shape: the change 3.832 s after the delete, other files' deletes written between them
p, A, B, chg, dele = big_file("c3.bin")
mid = []
for i in range(3):
    o = HOME + "/c3-other-%d.txt" % i
    O = os.urandom(3000)
    with open(o, "wb") as f:
        f.write(O)
    mid.append((o, O, {"op": "delete", "path": o, "fs": MNT, "h": X.handle_of(path=o).hex(), "obj": keep("c3o%d" % i, O),
                       "size": len(O), "mt": os.stat(o).st_mtime_ns, "meta": [0o100644, UID, GID]}))
    os.unlink(o)
rep = run(numbered(dict(dele, t=T + 10), *[dict(m[2], t=T + 11 + i) for i, m in enumerate(mid)],
                   dict(chg, t=T + 10 + 3.832)))
check("c3_late_change_any_time: run 2's late line, 3.8 s after the delete with other deletes between, comes back as "
      "it was at T, and the others too",
      content(p) == A and not rows(rep, p) and all(content(o) == O for o, O, _ in mid),
      "got %s rows %s others %s" % ({A: "A", B: "B"}.get(content(p), content(p) and "other"), rows(rep, p),
                                    [content(o) == O for o, O, _ in mid]))

# c4: another file's delete between the two lines
p, A, B, chg, dele = big_file("c4.bin")
q = HOME + "/c4-other.txt"
Q = os.urandom(5000)
with open(q, "wb") as f:
    f.write(Q)
qmt = os.stat(q).st_mtime_ns
qhx = X.handle_of(path=q).hex()
qobj = keep("c4other", Q)
os.unlink(q)
qdel = {"op": "delete", "path": q, "fs": MNT, "h": qhx, "obj": qobj, "size": len(Q), "mt": qmt,
        "meta": [0o100644, UID, GID]}
rep = run(numbered(dict(dele, t=T + 10), dict(qdel, t=T + 10.5), dict(chg, t=T + 9)))
check("c4_others_kept: with another file's delete between them, both files come back as they were at T",
      content(p) == A and content(q) == Q and not rows(rep, p) and not rows(rep, q),
      "p %s q %s rows %s" % (content(p) == A, content(q) == Q, rep.get("not_restored")))


# c5 to c8: the order late_changes gives (ents newest first), on lines alone
def L(n, op, t, h="u1", **kw):
    kw.setdefault("path", HOME + "/u.bin")
    return dict(op=op, n=n, t=t, h=h, fs=MNT, **kw)


def order(*lines):
    f = getattr(daemon, "late_changes", None)
    if f is None:
        return None
    return [e["n"] for e in f(sorted(lines, key=lambda e: -e["n"]))]


got = order(L(1, "delete", 10), L(2, "create", 11, path=HOME + "/new.bin"), L(3, "change", 12, path=HOME + "/new.bin"))
check("c5_made_again_new_life: delete, then a create of the same handle, then its change: nothing moves", got == [3, 2, 1],
      "order %s" % got)
got = order(L(1, "delete", 10, linked=True), L(2, "change", 12, path=HOME + "/other-name.bin"))
check("c6_hard_link_untouched: a delete of one name of a file that lives on, then a change: nothing moves",
      got == [2, 1], "order %s" % got)
got = order(L(1, "delete", 10), L(2, "change", 9))
check("c7_earlier_shape_moves: a change timed before the delete, written after it, goes right after it", got == [1, 2],
      "order %s" % got)
got = order(L(1, "delete", 10), L(2, "create", 11), L(3, "delete", 12), L(4, "change", 14), L(5, "delete", 13, h="u2"))
check("c8_newest_life: delete, made again, deleted again, then the late change: it goes after the second delete",
      got == [5, 3, 4, 2, 1], "order %s" % got)

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
