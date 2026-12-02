#!/usr/bin/env python3
"""Linux engine, the saveoff VM gate's crash (1 Dec; the journal of the gate VM): with `mount --bind / /mnt/rootview` the
first walk ended in 9.2 s, and the OOM killer came 42 s later, on the first events.  The bind's root has the top
folder's handle, so the top's place in S.dirs got a parent (mnt/), whose parent is the top: dir_path walked up that
circle forever, one name a step, until the memory was gone.  The walk now skips the bind (rows b1-b6 of
check-bind-self-linux.py), but any other route into S.dirs could make a circle too.  So dir_path itself now walks
up at most DIR_DEPTH_MAX steps (a Linux path is at most 4096 bytes, so no real folder is that deep), says so in the
log once, and answers None ("place unknown"), as it does for a missing parent; pjoin follows it.

b7a  the bind's own shape (top -> mnt -> top), forced into S.dirs: dir_path answers None, at once
b7b  a longer circle (five folders) and a folder under a circle: None, and pjoin(folder, name) is None
b7c  the circle is logged once, however many times it is met; the count of circles met goes up each time
b7d  no false refusal: a real chain 400 folders deep still gets its whole path
b7e  memory: 2000 walks into a circle stay under 1 MB of Python memory at the peak
b7f  through the real on_create: a new file in a circled folder is not learned, and nothing raises

Runs on the Pi, no VM, no root, no namespaces.  REAL: skd/daemon.py dir_path, pjoin, on_create.  STAND-IN: the
circle is written into S.dirs by hand (the bind made it on the VM; check-bind-self-linux.py makes it with a real bind
where namespaces exist).  CONTROL: on main every b7 row but b7d fails (each is stopped by a 2 s timer, not left to
eat the memory).
"""
import os, signal, sys, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


LOG = []
daemon.log = lambda *a, **k: LOG.append(" ".join(str(x) for x in a))
daemon.lease_want = lambda *a, **k: None


class Late(Exception):
    pass


def _late(*a):
    raise Late()


signal.signal(signal.SIGALRM, _late)


def timed(fn, *a):
    """-> (answer, seconds, error name or None); stopped after 2 s, so a circle on main cannot eat the memory."""
    t0 = time.monotonic()
    signal.setitimer(signal.ITIMER_REAL, 2.0)
    try:
        return fn(*a), time.monotonic() - t0, None
    except Late:
        return None, time.monotonic() - t0, "still going after 2 s"
    except MemoryError:
        return None, time.monotonic() - t0, "MemoryError"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def h(n):
    return b"\x00" + n.to_bytes(8, "big")


def fresh():
    daemon.S = daemon.State()
    return daemon.S


# b7a: the bind's shape.  TOP is the watched top; its place was written over by the bind's root, a child of mnt/.
S = fresh()
TOP, MNT, SUB = h(1), h(2), h(3)
S.dirs[TOP] = [MNT, "rootview", True, 0]
S.dirs[MNT] = [TOP, "mnt", True, 0]
S.dirs[SUB] = [TOP, "home", True, 0]
LOG.clear()
c0 = getattr(daemon, "DIR_CIRCLES", [0])[0]
p, secs, err = timed(daemon.dir_path, SUB)
check("b7a_bind_shape: top -> mnt -> top answers None at once", p is None and err is None and secs < 0.5,
      "answer %r, %.3f s, %s" % (p, secs, err or "returned"))

# b7b: a five-folder circle, and a folder hanging under it.
S = fresh()
for i in range(5):
    S.dirs[h(10 + i)] = [h(10 + (i + 1) % 5), "c%d" % i, True, 0]
S.dirs[h(20)] = [h(12), "under", True, 0]
p1, s1, e1 = timed(daemon.dir_path, h(20))
p2, s2, e2 = timed(daemon.pjoin, h(13), "f.txt")
check("b7b_long_circle: a five-folder circle and a folder under it: dir_path None, pjoin None",
      p1 is None and p2 is None and e1 is None and e2 is None and s1 + s2 < 1.0,
      "dir_path %r (%s), pjoin %r (%s)" % (p1, e1 or "returned", p2, e2 or "returned"))

# b7c: logged once, counted every time.
said0 = len([x for x in LOG if "circle" in x])
for _ in range(50):
    timed(daemon.dir_path, h(20))
said = len([x for x in LOG if "circle" in x])
c1 = getattr(daemon, "DIR_CIRCLES", [0])[0]
check("b7c_logged_once: the circle is said in the log once, and counted each time it is met",
      said == 1 and said0 == 1 and c1 - c0 >= 52, "log lines about a circle %d, circles counted %d" % (said, c1 - c0))

# b7d: a real deep chain still resolves.
S = fresh()
S.dirs[h(1000)] = [None, "/top", True, 0]
for i in range(1, 401):
    S.dirs[h(1000 + i)] = [h(1000 + i - 1), "d%d" % i, True, 0]
want = "/top/" + "/".join("d%d" % i for i in range(1, 401))
p, secs, err = timed(daemon.dir_path, h(1400))
check("b7d_deep_chain_ok: a real chain 400 folders deep gets its whole path", p == want,
      "%d chars, %s" % (len(p or ""), err or "returned"))

# b7e: memory stays small however often the circle is met.
S = fresh()
S.dirs[TOP] = [MNT, "rootview", True, 0]
S.dirs[MNT] = [TOP, "mnt", True, 0]
tracemalloc.start()
err = None
try:
    for i in range(2000):
        _, _, err = timed(daemon.dir_path, TOP)
        if err:
            break
    peak = tracemalloc.get_traced_memory()[1]
finally:
    tracemalloc.stop()
check("b7e_memory_bounded: 2000 walks into a circle stay under 1 MB at the peak", err is None and peak < (1 << 20),
      "peak %d bytes, %s" % (peak, err or "returned"))

# b7f: the real on_create in a circled folder.
S = fresh()
S.dirs[TOP] = [MNT, "rootview", True, 0]
S.dirs[MNT] = [TOP, "mnt", True, 0]
FILE = h(99)
try:
    _, secs, err = timed(daemon.on_create, None, TOP, "new.txt", FILE, "test")
    raised = None
except Exception as e:
    raised, err = repr(e), None
check("b7f_on_create: a new file in a circled folder is not learned, nothing raises",
      raised is None and err is None and (TOP, "new.txt") not in S.names,
      "raised %s, %s, learned %s" % (raised, err or "returned", (TOP, "new.txt") in S.names))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
