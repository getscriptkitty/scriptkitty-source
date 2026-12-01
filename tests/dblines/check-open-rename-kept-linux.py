#!/usr/bin/env python3
"""Linux engine, from the 26 Nov break test (site/limits.html, "Found by the break test"): a file renamed over
(or deleted) while another program still holds it open for writing, and written by that program afterwards, comes
back with the bookmark's bytes.
Before: the kept copy of such a file was the old file itself under the store's own name ("c:").  The program that
holds it open went on writing into it, so a go-back put back those later writes.  Since 30 Nov the go-back named
the file (tests/dblines/check-open-rename-linux.py), but the data was still the later bytes.  Now, when the last name
of a file kept by a second name goes while a program still holds it open for writing, the service takes a picture
of it as it is then ("s:"), before any later write can reach it: nobody can open it by name any more, so only the
programs that already hold it can change it.  When no picture can be made (no room, written while it was copied,
written before the service handled the rename) the line keeps "c:" and the go-back names the file as before.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (name_gone, picture_held, held_for_writing and the read lease,
make_shadow, run_undo, Undoer and DryUndoer, kept_later).  STAND-IN: the disk, as check-open-rename-linux.py (a tiny
FS object over a temp folder); the rename line's own undo is done by hand before the delete line runs.
Checks printed: kept_open_*, with controls.  NOT covered: a real fanotify event order (the gap between the rename and
the service handling it is only forced, below); a program writing through /proc/<pid>/fd after the rename.
"""
import errno, json, os, sys, tempfile, time, shutil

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
W = tempfile.mkdtemp(prefix="okl.")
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
HELD = getattr(daemon, "held_for_writing", None)
SHADOW = daemon.make_shadow


def read(path):
    with open(path, "rb") as f:
        return f.read()


def said(rep, path):
    return [x for x in rep["not_restored"] if x["path"] == path]


def cur_of(hx):
    return "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx)


def held(tag, how="replaced", hold=True, early=None, seen=True, shadow=None, pre=None):
    """A big file kept by a second name, opened for writing by "a program" (this test) when hold, then renamed over
    by a new file (how="replaced") or deleted.  early: bytes the program writes before the service handles the
    rename.  seen=False: the service does not see the writer (the old build's answer).  shadow: a stand-in for
    make_shadow.  Returns (place, its line, the program's open fd or None)."""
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
    w = os.open(p, os.O_WRONLY) if hold else None
    if pre is not None:
        pre(hk, p)
    if how == "replaced":
        q = p + ".new"
        with open(q, "wb") as f:
            f.write(NEWER)
        os.rename(q, p)
    else:
        os.unlink(p)
    if early is not None:
        time.sleep(0.01)
        os.pwrite(w, early, len(GOOD))
    D = FS.tag + X.handle_of(path=MNT + "/home")
    S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]
    S.names[(D, tag + ".bin")] = hk
    n0 = len(read_j())
    if not seen:
        daemon.held_for_writing = lambda fd: False
    if shadow is not None:
        daemon.make_shadow = shadow
    try:
        if how == "replaced":
            daemon.name_gone(FS, D, tag + ".bin", hk, None, how="replaced")
        else:
            daemon.name_gone(FS, D, tag + ".bin", hk, None)
    finally:
        if HELD is not None:
            daemon.held_for_writing = HELD
        daemon.make_shadow = SHADOW
    line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
    if how == "replaced":
        os.unlink(p)                              # STAND-IN: the rename line's own undo takes the new file away
    return p, line, w


def later(w, at=None):
    time.sleep(0.01)
    os.pwrite(w, LATER, len(GOOD) if at is None else at)
    os.close(w)


def run(entries, **kw):
    return daemon.run_undo(entries, CRED, "test", **kw)


def obj(line):
    return (line.get("obj") or "")[:2]


# ---- 1. the break test's shape: renamed over while held open, written after the rename
p, line, w = held("later")
later(w)
rep = run([line])
check("kept_open: renamed over while held open, written after: the bookmark's bytes come back, ok, no row",
      obj(line) == "s:" and rep["ok"] is True and rep["restored"] == 1 and read(p) == GOOD and not said(rep, p),
      "obj=%s ok=%s restored=%s good=%s rows=%s" % (line.get("obj"), rep["ok"], rep["restored"],
                                                    os.path.exists(p) and read(p) == GOOD, rep["not_restored"]))

# ---- 1c. CONTROL: the writer not seen (the build before): the later writes come back and the file is named
p, line, w = held("later-c", seen=False)
later(w)
rep = run([line])
check("kept_open CONTROL: the writer not seen: obj c:, the later writes come back, named (the old answer)",
      obj(line) == "c:" and rep["ok"] is False and read(p) == GOOD + LATER and len(said(rep, p)) == 1,
      "obj=%s ok=%s rows=%s" % (line.get("obj"), rep["ok"], rep["not_restored"]))

# ---- 2. the same size written in place after the rename (only the modified time moves)
p, line, w = held("samesize")
later(w, at=0)
rep = run([line])
check("kept_open: the same size written in place after the rename: the bookmark's bytes, ok",
      rep["ok"] is True and read(p) == GOOD and not said(rep, p), "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))

# ---- 3. deleted while held open, written after
p, line, w = held("deleted", how="delete")
later(w)
rep = run([line])
check("kept_open: deleted while held open, written after: the bookmark's bytes, ok",
      obj(line) == "s:" and rep["ok"] is True and read(p) == GOOD and not said(rep, p),
      "obj=%s ok=%s rows=%s" % (line.get("obj"), rep["ok"], rep["not_restored"]))

# ---- 4. the preview: nothing to name, nothing written
p, line, w = held("dry")
later(w)
rep = run([line], dry=True)
check("kept_open: the preview does not name it and writes nothing", not said(rep, p) and not os.path.exists(p),
      "rows=%s exists=%s" % (rep["not_restored"], os.path.exists(p)))

# ---- 5. nobody holds it open: no picture is made (no copy cost), the kept file is the file itself, as before
n0 = S.stats["pictures"]
p, line, w = held("closed", hold=False)
rep = run([line])
check("kept_open: renamed over with nobody holding it: no picture, obj c:, the bookmark's bytes, ok",
      obj(line) == "c:" and S.stats["pictures"] == n0 and rep["ok"] is True and read(p) == GOOD,
      "obj=%s pictures=%d ok=%s" % (line.get("obj"), S.stats["pictures"] - n0, rep["ok"]))

# ---- 6. written before the service handled the rename: no picture of the line's bytes can be made; named
p, line, w = held("early", early=LATER)
os.close(w)
rep = run([line])
check("kept_open: written before the rename was handled: obj c: with drift, ok:false and named, never 'as it was'",
      obj(line) == "c:" and line.get("drift") and rep["ok"] is False and len(said(rep, p)) == 1,
      "obj=%s drift=%s ok=%s rows=%s" % (line.get("obj"), line.get("drift"), rep["ok"], rep["not_restored"]))


# ---- 7. no room for the picture: obj c:, and a later write is named as before
def no_room(*a, **k):
    raise OSError(errno.ENOSPC, "no room for a copy")


p, line, w = held("noroom", shadow=no_room)
later(w)
rep = run([line])
row = said(rep, p)
check("kept_open: no room for the picture: obj c:, the later writes named 'after it was renamed over'",
      obj(line) == "c:" and rep["ok"] is False and row and "after it was renamed over" in row[0]["why"]
      and not os.path.exists("%s/.sk/shd/%s/%s" % (MNT, line["h"][-2:], line["h"])),
      "obj=%s ok=%s rows=%s" % (line.get("obj"), rep["ok"], rep["not_restored"]))


# ---- 8. written while the picture was being copied: the picture is dropped, obj c:, named on a later write
def write_during(fs, hk, fd, st, **k):
    r = SHADOW(fs, hk, fd, st, **k)
    wfd = os.open(cur_of(hk[1:].hex()), os.O_WRONLY)   # STAND-IN: the program's write, landing during the copy
    try:
        time.sleep(0.01)
        os.pwrite(wfd, LATER, len(GOOD))
    finally:
        os.close(wfd)
    return r


p, line, w = held("during", shadow=write_during)
os.close(w)
rep = run([line])
check("kept_open: written while pictured: the picture is dropped, obj c:, ok:false and named",
      obj(line) == "c:" and not os.path.exists("%s/.sk/shd/%s/%s" % (MNT, line["h"][-2:], line["h"]))
      and rep["ok"] is False and len(said(rep, p)) == 1,
      "obj=%s ok=%s rows=%s" % (line.get("obj"), rep["ok"], rep["not_restored"]))

# ---- 9. a second go-back to the same bookmark: the bookmark's bytes again
p, line, w = held("again")
later(w)
run([line])
rep = run([line])
check("kept_open: a second go-back to the same bookmark: the bookmark's bytes, ok",
      rep["ok"] is True and read(p) == GOOD, "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))


# ---- 10. a picture already stands of these very bytes (taken while the file was open): it is the picture, no second
# whole copy.  On 30 Nov a 1 GiB held file renamed over counted pictures 2 and picture_bytes 2 GiB.
def standing(hk, p):
    r = os.open(p, os.O_RDONLY)
    try:
        SHADOW(FS, hk, r, os.fstat(r), path=p)
    finally:
        os.close(r)


n0, b0 = S.stats["pictures"], S.stats["picture_bytes"]
p, line, w = held("standing", pre=standing)
n1, b1 = S.stats["pictures"] - n0, S.stats["picture_bytes"] - b0
later(w)
rep = run([line])
check("kept_open: a picture already standing of the same bytes: no second copy (pictures 1, bytes once), "
      "the bookmark's bytes, ok",
      obj(line) == "s:" and n1 == 1 and b1 <= len(GOOD) + 4096 and rep["ok"] is True and read(p) == GOOD,
      "obj=%s pictures=%d picture_bytes=%d ok=%s" % (line.get("obj"), n1, b1, rep["ok"]))

# ---- 11. timing: a picture whose copy runs long is given up within the bound, so the events behind it wait no
# longer than that; the line keeps c: and the later write is named.  STAND-IN: a copy that takes 3 s.
BOUND = getattr(daemon, "HELD_PIC_SECS", 2.0)
REAL_COPY = X.copy_file


def slow_copy(src, dst, size, progress=None, punch=False):
    for _ in range(int((BOUND + 1.0) / 0.1)):
        time.sleep(0.1)
        if progress:
            progress(0)
    return REAL_COPY(src, dst, size, progress, punch)


X.copy_file = slow_copy
t0 = time.monotonic()
try:
    p, line, w = held("slow")
finally:
    X.copy_file = REAL_COPY
took = time.monotonic() - t0
later(w)
rep = run([line])
check("kept_open: a picture copy that runs long is given up within %.1f s: obj c:, the later write named" % BOUND,
      took < BOUND + 0.7 and obj(line) == "c:" and rep["ok"] is False and len(said(rep, p)) == 1
      and not os.path.exists("%s/.sk/shd/%s/%s" % (MNT, line["h"][-2:], line["h"])),
      "took=%.2f s obj=%s ok=%s rows=%s" % (took, line.get("obj"), rep["ok"], rep["not_restored"]))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
