#!/usr/bin/env python3
"""Linux engine, the noatime gate's should-fix (28 Nov, from-pi/noatime-gate-20261128.md): listing a folder moved
the folder's access time.

The earlier noatime fix reads files with O_NOATIME, so reading a file leaves its access time alone.  The folders were still
listed with os.scandir(path) (the first look over a tree) and os.listdir (the dry go-back's "is this folder
empty"), which open them without it, so every folder ScriptKitty looked through showed ScriptKitty as the last one
to look.  Now folders are opened with O_NOATIME too (sysx.open_dir_ro, sysx.scandir_ro).

n0  the disk here keeps folder access times: listing an aged folder the old way moves its time
    (if not, a noatime or nodiratime disk: SKIP, nothing can be shown here)
n1  sysx.scandir_ro lists the same names and leaves the folder's time alone
n2  an entry's stat() inside the with block is that entry's own (a link is not followed), and the folder is
    closed when the block ends
n3  the first look (daemon.scan_dir, real) over a small tree: every name learned, no folder's access time moved
n4  the dry go-back's "is this folder empty" (daemon.DryUndoer._empty, real): right answers, no time moved
n5  a folder the caller does not own (O_NOATIME refused there without root): still listed, as before; the detail
    says which open ran, from the opens themselves (watched): "the O_NOATIME open was refused and the plain open
    used", or, as root or the owner, that the O_NOATIME open was taken (no refusal to see)
n6  the fallback itself, shown wherever this runs (root too): with every O_NOATIME open refused, scandir_ro on a
    folder of ours still lists the same names, and the opens watched were one refused O_NOATIME open, then one plain

Runs on the Pi, no VM, no root.  REAL: skd/sysx.py, skd/daemon.py (scan_dir, DryUndoer._empty, Undoer.dirfd).
STAND-IN: the disk (a small FS object over a temp folder, as in check-late-change-linux.py).
CONTROL: on main before this commit n1, n2, n3, n4 and n5 fail (n1, n2, n5: there is no scandir_ro; n3, n4: the
folders' access times move); n0 passes on both.
"""
import os, sys, tempfile, time, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

NOAT = getattr(X, "DIR_NOATIME", getattr(os, "O_NOATIME", 0o1000000))
real_open = os.open


def watched(refuse=False):
    """Swap os.open (sysx calls it) for one that writes down each open: ("refused" or "opened", carried O_NOATIME).
    refuse: every open that carries O_NOATIME is refused, as the system does for a folder the caller may not touch.
    -> the list it writes to; put os.open back with os.open = real_open."""
    seen = []

    def spy(path, flags, mode=0o777, *, dir_fd=None):
        na = bool(flags & NOAT)
        try:
            if refuse and na:
                raise PermissionError(1, "Operation not permitted")
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
        except PermissionError:
            seen.append(("refused", na))
            raise
        seen.append(("opened", na))
        return fd

    os.open = spy
    return seen


def which(seen):
    if seen == [("refused", True), ("opened", False)]:
        return "the O_NOATIME open was refused and the plain open used"
    if seen == [("opened", True)]:
        return "the O_NOATIME open was taken (as root or the owner: no refusal to see)"
    return "opens seen: %s" % (seen,)

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = os.path.realpath(tempfile.mkdtemp(prefix="dirnoat."))
TOP = W + "/top"
DIRS = [TOP, TOP + "/a", TOP + "/a/b", TOP + "/c"]
for d in DIRS:
    os.makedirs(d)
for f in ("/f1", "/a/f2", "/a/b/f3"):
    with open(TOP + f, "w") as fh:
        fh.write("small " + f)
os.symlink("f1", TOP + "/ln")
DAY = 86400 * 10 ** 9


def age(*ps):
    """Each folder's access time 3 days ago (its changed-time is now, so even relatime moves it on a read)."""
    now = time.time_ns()
    for p in ps:
        os.utime(p, ns=(now - 3 * DAY, now - 4 * DAY))
    return {p: os.stat(p).st_atime_ns for p in ps}


def moved(was):
    return [os.path.relpath(p, W) for p, t in was.items() if os.stat(p).st_atime_ns != t]


# n0: does this disk keep folder access times at all?
was = age(TOP + "/a")
with os.scandir(TOP + "/a") as it:
    old_names = sorted(e.name for e in it)
if not moved(was):
    print("SKIP: listing a folder here does not move its access time (the disk is mounted noatime or nodiratime), "
          "so nothing can be shown on this disk")
    shutil.rmtree(W, ignore_errors=True)
    sys.exit(0)
check("n0_old_way_moves: os.scandir(path) on an aged folder moves its access time (the disk keeps them)", True)

# n1, n2: the helper
was = age(TOP + "/a")
try:
    fds0 = len(os.listdir("/proc/self/fd"))
    got, inos = [], {}
    with X.scandir_ro(TOP + "/a") as it:
        for e in it:
            got.append(e.name)
            inos[e.name] = e.stat(follow_symlinks=False).st_ino
    fds1 = len(os.listdir("/proc/self/fd"))
    m = moved(was)
    check("n1_helper_leaves_time: scandir_ro lists the same names and the folder's time stays",
          sorted(got) == old_names and not m, "names %s (old way %s), moved %s" % (sorted(got), old_names, m))
    with X.scandir_ro(TOP) as it:
        top = {e.name: e.stat(follow_symlinks=False) for e in it}
    ok_ino = all(inos[n] == os.lstat(TOP + "/a/" + n).st_ino for n in inos)
    ok_ln = "ln" in top and top["ln"].st_ino == os.lstat(TOP + "/ln").st_ino
    check("n2_stat_and_closed: each entry's stat is its own (the link not followed), and no folder is left open",
          ok_ino and ok_ln and fds1 == fds0, "inodes %s link %s open fds %d -> %d" % (ok_ino, ok_ln, fds0, fds1))
except Exception as ex:
    check("n1_helper_leaves_time: scandir_ro lists the same names and the folder's time stays", False, repr(ex))
    check("n2_stat_and_closed: each entry's stat is its own (the link not followed), and no folder is left open",
          False, repr(ex))


# n3: the first look over the tree, real scan_dir
class FakeFS:
    tag, cow, type, old = b"\x00", False, "ext4", None

    def __init__(self):
        self.dev = os.stat(TOP).st_dev
        self.mnt = W
        self.packed = []

    def pack_put(self, data):
        self.packed.append(data)
        return "p:%d" % len(self.packed)


daemon.S = daemon.State()
S = daemon.S
daemon.log = lambda *a, **k: None
daemon.lease_want = lambda *a, **k: None
FS = FakeFS()
top_hk = FS.tag + X.handle_of(path=TOP)
S.dirs[top_hk] = [None, TOP, True, os.stat(TOP).st_mtime_ns]
was = age(*DIRS)
try:
    n = daemon.scan_dir(FS, TOP, top_hk)
    learned = {k[1] for k in S.names}
    want = {"a", "b", "c", "f1", "f2", "f3", "ln"}
    m = moved(was)
    check("n3_first_look_leaves_folder_times: scan_dir learns every name and no folder's access time moves",
          want <= learned and n == 4 and not m, "learned %s, files %s, moved %s" % (sorted(learned), n, m))
except Exception as ex:
    check("n3_first_look_leaves_folder_times: scan_dir learns every name and no folder's access time moves", False,
          repr(ex))

# n4: the dry go-back's "is this folder empty"
U = daemon.DryUndoer((os.getuid(), [os.getgid()]))
was = age(TOP + "/a", TOP + "/c")
try:
    full, empty = U._empty(TOP + "/a"), U._empty(TOP + "/c")
    m = moved(was)
    check("n4_empty_check_leaves_time: a/ is not empty, c/ is, and neither folder's access time moved",
          full is False and empty is True and not m, "a empty %s, c empty %s, moved %s" % (full, empty, m))
except Exception as ex:
    check("n4_empty_check_leaves_time: a/ is not empty, c/ is, and neither folder's access time moved", False,
          repr(ex))
finally:
    for fd in list(U.dc.values()):
        try:
            os.close(fd)
        except OSError:
            pass

# n5: a folder the caller does not own: O_NOATIME is refused there (unless root), the listing still works
N5 = "n5_not_ours_still_listed: a folder owned by someone else is still listed (as root: no refusal to see)"
try:
    seen = watched()
    try:
        with X.scandir_ro("/") as it:
            rn = sorted(e.name for e in it)
    finally:
        os.open = real_open
    how = which(seen)
    ok = rn == sorted(os.listdir("/")) and not how.startswith("opens seen")
    if os.getuid() != 0 and os.stat("/").st_uid != os.getuid():
        ok = ok and how.startswith("the O_NOATIME open was refused")     # not root, not the owner: it must fall back
    check(N5, ok, "uid %d, %d names; %s" % (os.getuid(), len(rn), how))
except Exception as ex:
    os.open = real_open
    check(N5, False, repr(ex))

# n6: the fallback itself, with the refusal made here so it shows as root too
N6 = "n6_fallback_runs: every O_NOATIME open refused, scandir_ro still lists a folder, through a refused then a plain open"
try:
    seen = watched(refuse=True)
    try:
        with X.scandir_ro(TOP + "/a") as it:
            got = sorted(e.name for e in it)
    finally:
        os.open = real_open
    check(N6, got == old_names and seen == [("refused", True), ("opened", False)],
          "names %s (want %s); %s" % (got, old_names, which(seen)))
except Exception as ex:
    os.open = real_open
    check(N6, False, repr(ex))

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
