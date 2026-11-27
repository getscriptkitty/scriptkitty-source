#!/usr/bin/env python3
"""Probe: can a read lease make truncate-by-path wait for us?  Run as root on an ext4 folder, service stopped.
Every line printed is one measured fact (L1..).  Nothing here is ScriptKitty code."""
import ctypes, fcntl, os, select, signal, struct, subprocess, sys, time

D = sys.argv[1] if len(sys.argv) > 1 else "/home/bench/leaseprobe"
F_SETLEASE, F_GETLEASE, F_SETSIG = 1024, 1025, 10
F_RDLCK, F_UNLCK = 0, 2
SIG = signal.SIGRTMIN + 3
libc = ctypes.CDLL(None, use_errno=True)


def sfd(sigs):
    mask = bytearray(128)
    for s in sigs:
        mask[(s - 1) // 8] |= 1 << ((s - 1) % 8)
    buf = (ctypes.c_ubyte * 128).from_buffer(mask)
    fd = libc.signalfd(-1, buf, 0o4000 | 0o2000000)  # NONBLOCK | CLOEXEC
    if fd < 0:
        raise OSError(ctypes.get_errno(), "signalfd")
    return fd


def lease(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    fcntl.fcntl(fd, F_SETSIG, SIG)
    fcntl.fcntl(fd, F_SETLEASE, F_RDLCK)
    return fd


def wait_break(s, timeout):
    r, _, _ = select.select([s], [], [], timeout)
    if not r:
        return None
    b = os.read(s, 128)
    signo, _e, _c, _pid, _uid, fd = struct.unpack_from("IiiIIi", b)
    return signo, fd


def child(code, user="bench"):
    return subprocess.Popen(["runuser", "-u", user, "--", "python3", "-c", code], cwd=D)


def main():
    os.makedirs(D, exist_ok=True)
    os.chown(D, *[__import__("pwd").getpwnam("bench")[i] for i in (2, 3)])
    signal.pthread_sigmask(signal.SIG_BLOCK, {SIG, signal.SIGIO})
    s = sfd([SIG, signal.SIGIO])
    f = os.path.join(D, "big.bin")
    bu = __import__("pwd").getpwnam("bench")

    def fresh(n=1 << 20):
        try:
            os.unlink(f)
        except FileNotFoundError:
            pass
        with open(f, "wb") as h:
            h.write(os.urandom(n))
        os.chown(f, bu[2], bu[3])

    print("L0 kernel", os.uname().release, "lease-break-time", open("/proc/sys/fs/lease-break-time").read().strip())

    # L1: truncate by path waits for the lease holder
    fresh()
    fd = lease(f)
    t0 = time.time()
    p = child("import os; os.truncate('big.bin', 0)")
    got = wait_break(s, 5)
    t1 = time.time()
    size_at_break = os.fstat(fd).st_size
    state = fcntl.fcntl(fd, F_GETLEASE)
    old = os.pread(fd, 16, 0)
    time.sleep(0.5)
    still = p.poll() is None
    fcntl.fcntl(fd, F_SETLEASE, F_UNLCK)
    p.wait()
    t2 = time.time()
    print("L1 truncate-by-path: break signal", got, "our fd", fd, "after %.3fs" % (t1 - t0),
          "| size at break", size_at_break, "| old bytes readable", len(old) == 16,
          "| lease state at break (2=being released)", state, "| caller still waiting 0.5s later", still,
          "| caller done %.3fs after start, rc" % (t2 - t0), p.returncode, "| size after", os.stat(f).st_size)
    os.close(fd)

    # L2: lease again after the truncate
    try:
        fd = lease(f)
        print("L2 lease again after the truncate: ok")
        os.close(fd)
    except OSError as e:
        print("L2 lease again after the truncate: FAILED", e)

    # L3: things that must NOT wait
    fresh()
    fd = lease(f)
    for name, code in [
        ("read-open", "open('big.bin','rb').read(10)"),
        ("chmod", "import os; os.chmod('big.bin', 0o600)"),
        ("hard link", "import os; os.link('big.bin','big.lnk'); os.unlink('big.lnk')"),
        ("rename", "import os; os.rename('big.bin','big2.bin'); os.rename('big2.bin','big.bin')"),
        ("utime", "import os; os.utime('big.bin', (1,1))"),
        ("stat", "import os; os.stat('big.bin')"),
    ]:
        t0 = time.time()
        p = child(code)
        p.wait()
        dt = time.time() - t0
        got = wait_break(s, 0.05)
        print("L3", name, ": rc", p.returncode, "took %.3fs" % dt, "| break signal", got,
              "| lease still held", fcntl.fcntl(fd, F_GETLEASE) == F_RDLCK)
    # L4: delete while leased
    t0 = time.time()
    p = child("import os; os.unlink('big.bin')")
    p.wait()
    got = wait_break(s, 0.05)
    print("L4 delete: rc", p.returncode, "took %.3fs" % (time.time() - t0), "| break signal", got,
          "| our fd still reads", len(os.pread(fd, 16, 0)) == 16)
    os.close(fd)

    # L5: open for writing while leased (no fanotify in play here)
    fresh()
    fd = lease(f)
    t0 = time.time()
    p = child("f=open('big.bin','r+b'); f.write(b'x'); f.close()")
    got = wait_break(s, 5)
    t1 = time.time()
    fcntl.fcntl(fd, F_SETLEASE, F_UNLCK)
    p.wait()
    print("L5 open for writing: break signal", got, "after %.3fs" % (t1 - t0), "| rc", p.returncode,
          "done %.3fs" % (time.time() - t0))
    os.close(fd)

    # L6: a lease cannot be taken while someone has it open for writing
    fresh()
    w = open(f, "r+b")
    try:
        fd = lease(f)
        print("L6 lease while a writer has it open: TAKEN (unexpected)")
        os.close(fd)
    except OSError as e:
        print("L6 lease while a writer has it open: refused,", e.strerror)
    w.close()

    # L7: holder dies while a truncate waits
    fresh()
    r, wpipe = os.pipe()
    hp = os.fork()
    if hp == 0:
        os.close(r)
        fd = lease(f)
        os.write(wpipe, b"k")
        time.sleep(60)
        os._exit(0)
    os.close(wpipe)
    os.read(r, 1)
    t0 = time.time()
    p = child("import os; os.truncate('big.bin', 0)")
    time.sleep(0.3)
    waiting = p.poll() is None
    os.kill(hp, signal.SIGKILL)
    os.waitpid(hp, 0)
    p.wait()
    print("L7 holder killed while a truncate waits: was waiting", waiting, "| done %.3fs after start" % (time.time() - t0),
          "| size", os.stat(f).st_size)

    # L8: a forked child that inherited the fd keeps the lease alive after the parent dies
    fresh()
    r, wpipe = os.pipe()
    hp = os.fork()
    if hp == 0:
        os.close(r)
        fd = lease(f)
        gp = os.fork()
        if gp == 0:
            time.sleep(8)
            os._exit(0)
        os.write(wpipe, b"k")
        time.sleep(60)
        os._exit(0)
    os.close(wpipe)
    os.read(r, 1)
    os.kill(hp, signal.SIGKILL)
    os.waitpid(hp, 0)
    t0 = time.time()
    p = child("import os; os.truncate('big.bin', 0)")
    p.wait()
    print("L8 holder dead, its forked child still holds the descriptor: truncate took %.3fs" % (time.time() - t0),
          "(long = the lease outlived the holder)")

    # L9: many leases: time and kernel memory
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20000
    md = os.path.join(D, "many")
    os.makedirs(md, exist_ok=True)
    for i in range(n):
        with open(os.path.join(md, "f%05d" % i), "wb") as h:
            h.write(b"x" * 5000)

    def slab():
        d = {}
        for ln in open("/proc/meminfo"):
            k, v = ln.split(":")
            d[k] = int(v.split()[0])
        return d["Slab"], d["SUnreclaim"], d["MemAvailable"]
    import resource
    resource.setrlimit(resource.RLIMIT_NOFILE, (1 << 20, 1 << 20))
    s0 = slab()
    t0 = time.time()
    fds = [lease(os.path.join(md, "f%05d" % i)) for i in range(n)]
    t1 = time.time()
    s1 = slab()
    print("L9", n, "leases taken in %.2fs" % (t1 - t0), "| Slab kB", s0[0], "->", s1[0], "| SUnreclaim kB", s0[1], "->", s1[1],
          "| MemAvailable kB", s0[2], "->", s1[2], "| per lease about %.0f bytes of slab" % ((s1[0] - s0[0]) * 1024 / n))
    # one break among many: which fd?
    t0 = time.time()
    p = child("import os; os.truncate('many/f%05d', 0)" % (n // 2), user="root")
    got = wait_break(s, 5)
    t1 = time.time()
    if got:
        fcntl.fcntl(got[1], F_SETLEASE, F_UNLCK)
    p.wait()
    print("L10 one truncate among", n, "leases: signal named fd", got and got[1], "expected", fds[n // 2],
          "| heard after %.4fs" % (t1 - t0))
    # scan cost: F_GETLEASE over all
    t0 = time.time()
    k = sum(1 for x in fds if fcntl.fcntl(x, F_GETLEASE) != F_RDLCK)
    print("L11 asking every lease for its state: %.3fs for" % (time.time() - t0), n, "| not held:", k)
    t0 = time.time()
    for x in fds:
        os.close(x)
    print("L12 closing", n, "leases: %.2fs" % (time.time() - t0))
    subprocess.run(["rm", "-rf", D])


main()
