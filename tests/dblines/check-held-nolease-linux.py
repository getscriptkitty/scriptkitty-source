#!/usr/bin/env python3
"""Linux engine, row-70 fault 1 (30 Nov): held_for_writing on a filesystem with no leases.
Before: held_for_writing asked for a read lease and took ANY refusal as "a program has it open for writing".  Where
leases do not work at all (FUSE, NFS, overlay, leases turned off, a file we do not own without CAP_LEASE: EINVAL,
EACCES, ENOLCK) every kept-file delete then looked like one with a writer, and picture_held made a whole copy of
the file every time.  Now only EAGAIN (the kernel's own "open for writing") is a writer; any other refusal is
"cannot tell": no picture is made, the line keeps "c:" as for a file nobody holds, and kept_later names the file if
it changes later (the same answer as the build before row 70).
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (held_for_writing, picture_held), skd/sysx.py (writer_state,
drop_lease).  STAND-IN: the kernel's answer to the lease (a shim over fcntl that refuses F_SETLEASE with a chosen
errno); make_shadow (counts calls, makes nothing).  Checks printed: nolease_*, with controls; nolease_real_* uses the
real kernel and is skipped where leases do not work in the place the test runs.
"""
import errno, fcntl, os, shutil, sys, tempfile

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="nl.")
os.makedirs(W + "/.sk/cur")


class FakeFS:
    tag, cow, type, floor = b"\x00", False, "fuse", 0
    mnt = W

    def __init__(self):
        self.sfd = os.open(W + "/.sk", os.O_RDONLY | os.O_DIRECTORY)


FS = FakeFS()
daemon.S = daemon.State()
S = daemon.S
S.fss = [FS]
REAL_FCNTL = X.fcntl
SHADOW = daemon.make_shadow
calls = []


class Shim:
    """fcntl as sysx sees it, with F_SETLEASE refused with `err`."""

    def __init__(self, err):
        self.err = err

    def fcntl(self, fd, cmd, arg=0):
        if cmd == X.F_SETLEASE and arg == X.F_RDLCK and self.err is not None:
            raise OSError(self.err, os.strerror(self.err))
        return REAL_FCNTL.fcntl(fd, cmd, arg)


def kept(tag):
    hx = (tag.encode() * 8)[:16].hex()
    os.makedirs(W + "/.sk/cur/" + hx[-2:], exist_ok=True)
    p = W + "/.sk/" + daemon.cur_name(hx)
    with open(p, "wb") as f:
        f.write(os.urandom(100000))
    return FS.tag + bytes.fromhex(hx), os.stat(p), p


def fake_shadow(fs, hk, fd, tr, **k):
    calls.append(hk)
    return False


def under(err, tag):
    """picture_held for a kept file nobody writes, with the lease refused with err.  -> (held, picture_held, copies)"""
    hk, st, p = kept(tag)
    del calls[:]
    X.fcntl = Shim(err)
    daemon.make_shadow = fake_shadow
    try:
        fd = os.open(p, os.O_RDONLY)
        try:
            h = daemon.held_for_writing(fd)
        finally:
            os.close(fd)
        ph = daemon.picture_held(FS, hk, st, "/home/" + tag)
    finally:
        X.fcntl = REAL_FCNTL
        daemon.make_shadow = SHADOW
    return h, ph, len(calls)


for err, name in ((errno.EINVAL, "EINVAL (no leases on this filesystem)"),
                  (errno.EACCES, "EACCES (not the owner, no CAP_LEASE)"),
                  (errno.ENOLCK, "ENOLCK (leases turned off)")):
    n0 = S.stats["held_cannot_tell"]
    h, ph, n = under(err, "t%d" % err)
    check("nolease: lease refused with %s: cannot tell, no whole copy, line keeps c:" % name,
          h is None and ph is False and n == 0 and S.stats["held_cannot_tell"] == n0 + 1,
          "held=%r picture_held=%r copies=%d cannot_tell=+%d" % (h, ph, n, S.stats["held_cannot_tell"] - n0))

# CONTROL: EAGAIN is the kernel's "open for writing": still a writer, still pictured
h, ph, n = under(errno.EAGAIN, "eagain")
check("nolease CONTROL: lease refused with EAGAIN: a writer, a picture is tried", h is True and n == 1,
      "held=%r copies=%d" % (h, n))

# the real kernel, where leases work here
p = W + "/real.bin"
with open(p, "wb") as f:
    f.write(b"x" * 10)
fd = os.open(p, os.O_RDONLY)
try:
    probe = X.writer_state(fd) if hasattr(X, "writer_state") else False
    if probe is None:
        print("skip nolease_real: leases do not work where this test runs")
    else:
        if probe is False:
            X.drop_lease(fd)
        h = daemon.held_for_writing(fd)
        wfd = os.open(p, os.O_WRONLY | os.O_NONBLOCK)      # the lease was given up: this does not wait
        os.close(wfd)
        check("nolease_real CONTROL: nobody writing: not held, lease given up", h is False, "held=%r" % (h,))
        wfd = os.open(p, os.O_WRONLY)
        try:
            h = daemon.held_for_writing(fd)
        finally:
            os.close(wfd)
        check("nolease_real CONTROL: open for writing: held", h is True, "held=%r" % (h,))
finally:
    os.close(fd)


# writers_remain (making waits, the next before-picture, kept_later's re-picture) asks the same question and took
# any refusal as a writer too: on a filesystem without leases every big kept file kept a making wait open for good.
ORE = daemon.oread


def remain_under(err, tag):
    """writers_remain for a kept file nobody writes, with the lease refused with err.  -> its answer"""
    hk, st, p = kept(tag)
    X.fcntl = Shim(err)
    daemon.oread = lambda fs, k: os.open(p, os.O_RDONLY | os.O_NONBLOCK)
    try:
        return daemon.writers_remain(FS, hk)
    finally:
        X.fcntl = REAL_FCNTL
        daemon.oread = ORE


for err, name in ((errno.EINVAL, "EINVAL"), (errno.EACCES, "EACCES"), (errno.ENOLCK, "ENOLCK")):
    n0 = S.stats["writers_cannot_tell"]
    r = remain_under(err, "w%d" % err)
    check("nolease_remain: lease refused with %s: no writer kept, counted as cannot tell" % name,
          r is False and S.stats["writers_cannot_tell"] == n0 + 1,
          "writers_remain=%r cannot_tell=+%d" % (r, S.stats["writers_cannot_tell"] - n0))

# CONTROL: EAGAIN still means a writer is left
r = remain_under(errno.EAGAIN, "weagain")
check("nolease_remain CONTROL: lease refused with EAGAIN: a writer is left", r is True, "writers_remain=%r" % (r,))

# CONTROL: the lease granted: nobody, and the lease is given up again (a writer's open does not wait)
r = remain_under(None, "wnone")
hk, st, p = kept("wnone")
wfd = os.open(p, os.O_WRONLY | os.O_NONBLOCK)
os.close(wfd)
check("nolease_remain CONTROL: lease granted: nobody writing", r is False, "writers_remain=%r" % (r,))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
