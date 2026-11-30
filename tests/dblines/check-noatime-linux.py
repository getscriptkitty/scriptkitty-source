#!/usr/bin/env python3
"""Linux engine: the service's reads of a person's files leave their access times alone (audit item 3, 28 Nov).
Before: every read it made (a look at a new file, a picture before a write, the preview's SHA-256) opened the file
without O_NOATIME, so the file's access time moved: a change to the person's file nobody asked for.
Now: sysx.open_ro and sysx.open_handle add O_NOATIME to a read-only open (and open again without it where the
system refuses it, rather than fail), and fanotify's own event fds are opened with it.
Runs on the Pi, no VM, no root.  REAL: skd/sysx.py, the call sites in skd/daemon.py (read as text).
Checks printed: noatime_*, with a control (O_NOATIME taken out: the same read moves the access time).
NOT covered: fanotify itself (needs root; its flag is checked as the default fanotify_init gets), open_by_handle_at
where this sandbox may not allow it, a disk mounted noatime (nothing moves).  Each is printed as a "NOT COVERED" row,
not a quiet skip, so a run that left one out says so; run this file as root to cover open_by_handle_at.
On a tree with no sysx.open_ro (main before the fix) every row that needs it prints FAIL, the control included, and
the file runs to its end instead of stopping on an AttributeError."""
import os, re, sys, tempfile, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import sysx as X

fails = []
HAS_RO = hasattr(X, "open_ro") and hasattr(X, "NOATIME") and hasattr(X, "_ro")
MISSING = "this tree has no sysx.open_ro / sysx.NOATIME / sysx._ro"


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="noat.", dir=os.environ.get("SK_CHECK_DIR"))
P = W + "/notes.txt"
with open(P, "wb") as f:
    f.write(b"x" * 9000)
RDF = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def aged():
    """Access time well before the modified time: any read on a relatime or strictatime disk moves it."""
    st = os.stat(P)
    old = st.st_mtime_ns - 100 * 10 ** 9
    os.utime(P, ns=(old, st.st_mtime_ns))
    return old


def read_with(opener):
    old = aged()
    fd = opener()
    try:
        os.pread(fd, 9000, 0)
    finally:
        os.close(fd)
    return old, os.stat(P).st_atime_ns


old, now = read_with(lambda: os.open(P, RDF))
keeps = now != old
if not keeps:
    print("NOT COVERED: this disk does not move access times on a read (mounted noatime), so the read rows below "
          "(open_ro, its control, open_handle) cannot be shown here")
try:
    check("noatime: the default fanotify_init asks the kernel for event fds with O_NOATIME",
          bool(X.fanotify_init.__defaults__[0] & X.NOATIME) and X.NOATIME == getattr(os, "O_NOATIME", X.NOATIME))
except Exception as ex:
    check("noatime: the default fanotify_init asks the kernel for event fds with O_NOATIME", False, repr(ex))
if keeps and not HAS_RO:
    check("noatime: a read through open_ro leaves the access time as it was", False, MISSING)
    check("noatime control: O_NOATIME taken out, the same read moves the access time (the check can fail)", False, MISSING)
elif keeps:
    old, now = read_with(lambda: X.open_ro(P, RDF))
    check("noatime: a read through open_ro leaves the access time as it was", now == old, "moved by %d ns" % (now - old))
    keep = X.NOATIME
    X.NOATIME = 0
    try:
        old, now = read_with(lambda: X.open_ro(P, RDF))
    finally:
        X.NOATIME = keep
    check("noatime control: O_NOATIME taken out, the same read moves the access time (the check can fail)", now != old)
    try:
        h = X.handle_of(path=P)
        mfd = os.open(W, os.O_RDONLY | os.O_DIRECTORY)
        try:
            old, now = read_with(lambda: X.open_handle(mfd, h))
            check("noatime: a read through open_handle leaves the access time as it was", now == old, "moved by %d ns" % (now - old))
        finally:
            os.close(mfd)
    except PermissionError:
        print("NOT COVERED: open_by_handle_at is not allowed here (it needs root's CAP_DAC_READ_SEARCH, uid %d), so "
              "the open_handle read row did not run; run this file as root to cover it" % os.getuid())

real_open = os.open


def refuse_noatime(path, flags, mode=0o777, *, dir_fd=None):
    if flags & getattr(X, "NOATIME", 0o1000000):
        raise PermissionError(1, "Operation not permitted")
    return real_open(path, flags, mode, dir_fd=dir_fd)


REFUSED = "noatime: where the system refuses O_NOATIME (not the owner, no CAP_FOWNER), open_ro still opens the file"
FOLDER = "noatime: a folder or an O_PATH open is left as it was asked"
if not HAS_RO:
    check(REFUSED, False, MISSING)
    check(FOLDER, False, MISSING)
else:
    os.open = refuse_noatime
    try:
        fd = X.open_ro(P, RDF)
        got = os.pread(fd, 10, 0)
        os.close(fd)
        check(REFUSED, got == b"x" * 10)
    finally:
        os.open = real_open
    fd = X.open_ro(W, os.O_RDONLY | os.O_DIRECTORY)
    os.close(fd)
    check(FOLDER, not X._ro(os.O_RDONLY | os.O_DIRECTORY) and not X._ro(X.O_PATH)
          and not X._ro(os.O_RDWR) and X._ro(RDF))

src = open(R + "/skd/daemon.py").read()
left = re.findall(r"os\.open\((child|p|q|path|x\[\"at\"\]), os\.O_RDONLY \| os\.O_NOFOLLOW", src)
check("noatime: the service's reads of a person's files go through open_ro (scan, pictures, preview, kind)",
      src.count("X.open_ro(") >= 7 and not left, "open_ro=%d left=%s" % (src.count("X.open_ro("), left))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
