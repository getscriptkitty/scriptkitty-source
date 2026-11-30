#!/usr/bin/env python3
"""Linux engine: a file renamed over (or deleted) while another program still holds it open, and written by that
program afterwards, is named by the go-back (break test 26 Nov, 6 of 6; site/limits.html, "Found by the break test").
Before: the kept copy of such a file is the old file itself under the store's own name.  The program that holds it
open goes on writing into it, so a go-back put back those later writes, compared them with the kept file (the same
later writes), and counted the file as back.  The reply only said a program still had an old copy open.  Now a kept
file whose size or modified time is not the line's is named with what happened, the file is not counted as back, and
the go-back ends with an error code.  The bytes from before the rename are not kept, so they cannot come back.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (name_gone, run_undo, Undoer and DryUndoer, kept_later, the
diary).  STAND-IN: the disk, as tests/dblines/check-kept-copy-linux.py (a tiny FS object over a temp folder); the
rename line's own undo (it takes the new file away from the name) is done by hand before the delete line runs.
Checks printed: open_rename_*, each with its control.  NOT covered: a real fanotify event order; a later write that
puts both the size and the modified time back exactly; a second go-back to the same bookmark after the first one
already put the later bytes back with the same size (that go-back finds the line's size and time and says nothing).
"""
import hashlib, json, os, sys, tempfile, time, shutil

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
W = tempfile.mkdtemp(prefix="orl.")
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
CRED = (UID, [os.getgid()])
GOOD = os.urandom(100000)          # the bookmark's bytes: over 64 KB, a file the daemon keeps by a second name
NEWER = os.urandom(3000)           # the new file renamed over it
LATER = os.urandom(5000)           # what the program that holds the old file open writes after the rename
NEW_LATER = daemon.kept_later
# These rows check the naming when no picture of the held file is kept (no room, or the writer not seen), so no
# writer is seen here.  The picture itself (the bookmark's bytes come back) is check-open-rename-kept-linux.py.
daemon.held_for_writing = lambda fd: False


def read(path):
    with open(path, "rb") as f:
        return f.read()


def said(rep, path):
    return [x for x in rep["not_restored"] if x["path"] == path]


def cur_of(hx):
    return "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx)


def held(tag, how="replaced"):
    """A big file kept by a second name, opened for writing by "a program" (this test), then renamed over by a new
    file (how="replaced") or deleted.  Returns (place, its line, the program's open fd)."""
    p = "%s/home/%s.bin" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(GOOD)
    os.utime(p, ns=(int((T - 7200) * 1e9),) * 2)
    st0 = os.stat(p)
    hx = X.handle_of(path=p).hex()
    hk = FS.tag + bytes.fromhex(hx)
    os.link(p, cur_of(hx))
    S.tsig[hk] = (st0.st_size, st0.st_mtime_ns)
    S.files[hk] = (0o100644, UID, os.getgid())
    w = os.open(p, os.O_WRONLY)                   # the program that keeps the old file open
    if how == "replaced":
        q = p + ".new"
        with open(q, "wb") as f:
            f.write(NEWER)
        os.rename(q, p)
    else:
        os.unlink(p)
    D = FS.tag + X.handle_of(path=MNT + "/home")
    S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]
    S.names[(D, tag + ".bin")] = hk
    n0 = len(read_j())
    if how == "replaced":
        daemon.name_gone(FS, D, tag + ".bin", hk, None, how="replaced")
    else:
        daemon.name_gone(FS, D, tag + ".bin", hk, None)
    line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
    if how == "replaced":
        os.unlink(p)                              # STAND-IN: the rename line's own undo takes the new file away
    return p, line, w


def run(entries, later=None, **kw):
    daemon.kept_later = later or NEW_LATER
    try:
        return daemon.run_undo(entries, CRED, "test", **kw)
    finally:
        daemon.kept_later = NEW_LATER


# ---- 1. control-clean: nobody writes after the rename
p, line, w = held("clean")
os.close(w)
rep = run([line])
check("open_rename control-clean: renamed over, held open, nothing written after: ok, the bookmark's bytes, no row",
      line.get("obj", "").startswith("c:") and line.get("how") == "replaced" and rep["ok"] and rep["restored"] == 1
      and read(p) == GOOD and not rep["not_restored"],
      "obj=%s how=%s ok=%s rows=%s" % (line.get("obj"), line.get("how"), rep["ok"], rep["not_restored"]))

# ---- 2. the break test's shape: the program writes after the rename
p, line, w = held("later")
os.pwrite(w, LATER, len(GOOD))                    # appends: the size moves
os.close(w)
rep = run([line])
row = said(rep, p)
check("open_rename: written after the rename by the program holding it: ok:false and the file is named",
      rep["ok"] is False and len(row) == 1, "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))
check("open_rename: the row says it came back with what a program wrote after it was renamed over",
      row and "after it was renamed over" in row[0]["why"] and "still had the old file open" in row[0]["why"],
      row[0]["why"] if row else "")
check("open_rename: the file is there with those later writes, and is not counted as back",
      os.path.exists(p) and read(p) == GOOD + LATER and rep["restored"] == 0,
      "exists=%s restored=%s" % (os.path.exists(p), rep["restored"]))

# ---- 3. control: the check cut out gives the old answer (ok, counted, with the later writes)
p, line, w = held("cut")
os.pwrite(w, LATER, len(GOOD))
os.close(w)
rep = run([line], later=lambda st, e: None)
check("open_rename control: the check cut out, the same steps say ok and count the file, with the later writes",
      rep["ok"] is True and rep["restored"] == 1 and read(p) == GOOD + LATER, "ok=%s" % rep["ok"])

# ---- 4. the same size written over (only the modified time moves)
p, line, w = held("samesize")
time.sleep(0.01)
os.pwrite(w, LATER, 0)
os.close(w)
rep = run([line])
check("open_rename: the same size written in place after the rename (only the modified time moved): named",
      rep["ok"] is False and len(said(rep, p)) == 1, "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))

# ---- 5. a delete, not a rename-over
p, line, w = held("deleted", how="delete")
os.pwrite(w, LATER, len(GOOD))
os.close(w)
rep = run([line])
row = said(rep, p)
check("open_rename: deleted while held open and written after: named, with 'after it was deleted'",
      rep["ok"] is False and row and "after it was deleted" in row[0]["why"], "rows=%s" % rep["not_restored"])

# ---- 6. the preview says the same, and writes nothing
p, line, w = held("dry")
os.pwrite(w, LATER, len(GOOD))
os.close(w)
rep = run([line], dry=True)
row = said(rep, p)
check("open_rename: the preview names that file too, and writes nothing",
      len(row) == 1 and "renamed over" in row[0]["why"] and not os.path.exists(p),
      "rows=%s exists=%s" % (rep["not_restored"], os.path.exists(p)))
rep = run([line], dry=True, later=lambda st, e: None)
check("open_rename control: the check cut out, the preview does not name it", not said(rep, p),
      "rows=%s" % rep["not_restored"])

# ---- 7. a second go-back to the same bookmark, after the first named it (the size moved): named again
p, line, w = held("again")
os.pwrite(w, LATER, len(GOOD))
os.close(w)
run([line])
rep = run([line])
check("open_rename: a second go-back to the same bookmark names it again, never 'as it was'",
      rep["ok"] is False and len(said(rep, p)) == 1, "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
