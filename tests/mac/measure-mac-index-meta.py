#!/usr/bin/env python3
"""What it costs the Mac engine's index to also hold each file's permissions, uid and gid (23 Nov).

Measured on the Pi (CPython as installed here, 64-bit), with real lstat results of up to N files under /usr: the
memory (tracemalloc) of the index's VALUES in three shapes, for the same paths:
  old   (dev, ino, size, mtime_ns)                                    skd/mac.py at ff5c05f
  new   (dev, ino, size, mtime_ns, meta), meta one shared tuple per distinct (permissions, uid, gid)   Engine._meta
  naive (dev, ino, size, mtime_ns, permissions, uid, gid)             three more numbers per file
and the time Engine._set takes per file in the new shape against the old one.  The keys (paths) are the same in all
three and are not counted.  What a Mac's CPython (/usr/bin/python3 3.9 on macOS 15) gives is NOT measured: the sizes of
tuples and ints are CPython's, the same layout on arm64, but not run there.  No extra system call: the walk and every
notice already lstat each file, and st_mode/st_uid/st_gid come in that same result."""
import importlib.util
import os
import sys
import time
import tracemalloc

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("mac", os.path.join(HERE, "..", "..", "skd", "mac.py"))
mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 100000


def stats():
    out = []
    for d, dirs, files in os.walk("/usr"):
        for f in files:
            try:
                st = os.lstat(os.path.join(d, f))
            except OSError:
                continue
            out.append(st)
            if len(out) >= N:
                return out
    return out


def mem(build, sts):
    tracemalloc.start()
    a = tracemalloc.take_snapshot()
    vals = build(sts)
    b = tracemalloc.take_snapshot()
    tracemalloc.stop()
    n = sum(x.size_diff for x in b.compare_to(a, "filename"))
    del vals
    return n


def old(sts):
    return [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns) for s in sts]


def new(sts):
    metas = {}
    out = []
    for s in sts:
        m = (s.st_mode & 0o7777, s.st_uid, s.st_gid)
        out.append((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, metas.setdefault(m, m)))
    return out


def naive(sts):
    return [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_mode & 0o7777, s.st_uid, s.st_gid) for s in sts]


sts = stats()
n = len(sts)
distinct = len({(s.st_mode & 0o7777, s.st_uid, s.st_gid) for s in sts})
print("python %s, %d files under /usr, %d distinct (permissions, uid, gid)" % (sys.version.split()[0], n, distinct))
res = {}
for name, f in (("old", old), ("new", new), ("naive", naive)):
    res[name] = mem(f, sts)
    print("%-6s values: %10d bytes, %6.1f bytes per file" % (name, res[name], res[name] / n))
print("new - old: %+.1f bytes per file (%+.1f MB per million files); naive - old: %+.1f bytes per file"
      % ((res["new"] - res["old"]) / n, (res["new"] - res["old"]) / n, (res["naive"] - res["old"]) / n))


class E:                 # Engine._set as it is now, and as it was at ff5c05f
    def __init__(self):
        self.index, self.ino_path, self._metas = {}, {}, {}
    _meta = mac.Engine._meta
    _set = mac.Engine._set

    def _set_old(self, path, st):
        self.index[path] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        self.ino_path[(st.st_dev, st.st_ino)] = path


paths = ["/p/%d" % i for i in range(n)]
for name in ("_set_old", "_set", "_set_old", "_set"):
    e = E()
    fn = getattr(e, name)
    t0 = time.perf_counter()
    for p, s in zip(paths, sts):
        fn(p, s)
    dt = time.perf_counter() - t0
    print("%-8s %d files: %.3f s (%.2f us per file)" % (name, n, dt, dt / n * 1e6))
