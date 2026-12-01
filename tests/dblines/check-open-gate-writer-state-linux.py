#!/usr/bin/env python3
"""Linux engine, open gate: who decides "is anyone writing" (30 Nov).
Before: the open gate asked sysx.no_writers_lease, a second reader of the same lease answer.  writers_remain and
held_for_writing ask writer_state, which tells EAGAIN (a writer) from any other refusal (cannot tell).  Now the open
gate asks writer_state too (open_nobody_writes), so the two paths cannot drift apart.  Cannot tell stays on the safe
side at the gate (treated as a writer, the file is pictured) and is counted as writers_cannot_tell.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (open_nobody_writes), skd/sysx.py (writer_state, drop_lease).
STAND-IN: the kernel's answer to the lease (a shim over fcntl that refuses F_SETLEASE with a chosen errno).
Rows 1-3 fail on a build without open_nobody_writes.
"""
import errno, os, shutil, sys, tempfile

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="og.")
daemon.S = daemon.State()
S = daemon.S
REAL_FCNTL = X.fcntl
gate = getattr(daemon, "open_nobody_writes", None)


class Shim:
    def __init__(self, err):
        self.err = err

    def fcntl(self, fd, cmd, arg=0):
        if cmd == X.F_SETLEASE and arg == X.F_RDLCK and self.err is not None:
            raise OSError(self.err, os.strerror(self.err))
        return REAL_FCNTL.fcntl(fd, cmd, arg)


def under(err):
    """open_nobody_writes with the lease refused with err.  -> (answer, cannot_tell added)"""
    p = W + "/f%s.bin" % err
    with open(p, "wb") as f:
        f.write(b"x" * 10)
    n0 = S.stats["writers_cannot_tell"]
    X.fcntl = Shim(err)
    fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
    try:
        r = gate(fd) if gate else "missing"
        if r is True:
            X.drop_lease(fd)
    finally:
        X.fcntl = REAL_FCNTL
        os.close(fd)
    return r, S.stats["writers_cannot_tell"] - n0


for i, (err, name) in enumerate(((errno.EINVAL, "EINVAL"), (errno.EACCES, "EACCES"), (errno.ENOLCK, "ENOLCK")), 1):
    r, n = under(err)
    check("opengate %d: lease refused with %s: safe side (pictured), counted as cannot tell" % (i, name),
          r is False and n == 1, "nobody_writes=%r cannot_tell=+%d" % (r, n))

r, n = under(errno.EAGAIN)
check("opengate CONTROL: lease refused with EAGAIN: a writer, not counted", r is False and n == 0,
      "nobody_writes=%r cannot_tell=+%d" % (r, n))

r, n = under(None)
check("opengate CONTROL: lease granted: nobody writes, not counted", r is True and n == 0,
      "nobody_writes=%r cannot_tell=+%d" % (r, n))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
