#!/usr/bin/env python3
"""Check of sysx.copy_file alone (no service, no wreck): mostly empty files are copied as mostly empty, fresh and
in place, and come out byte-equal.  Usage: sparse_copy_check.py [folder for its temp files]  (default: $TMPDIR)"""
import os, sys, hashlib, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skd"))
import sysx as X
d = tempfile.mkdtemp(dir=sys.argv[1] if len(sys.argv) > 1 else None)
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]
def mk(p, size, parts):
    with open(p, "wb") as f:
        f.truncate(size)
        for off, n in parts:
            f.seek(off); f.write(os.urandom(n))
cases = {"all hole": (50 << 20, []), "data then hole": (50 << 20, [(0, 1 << 20)]), "hole then data": (50 << 20, [(49 << 20, 1 << 20)]),
         "two islands": (64 << 20, [(3 << 20, 1 << 20), (40 << 20, 2 << 20)]), "dense": (3 << 20, [(0, 3 << 20)]),
         "odd tail": ((5 << 20) + 123, [((5 << 20), 123)]), "empty": (0, [])}
bad = 0
for name, (size, parts) in cases.items():
    a, b, c = d + "/a", d + "/b", d + "/c"
    mk(a, size, parts)
    s = os.open(a, os.O_RDONLY); t = os.open(b, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    got = X.copy_file(s, t, size); os.close(t)
    # in place over a longer, fully written target
    with open(c, "wb") as f:
        f.write(os.urandom(size + 70000) if size < (60 << 20) else os.urandom(8 << 20))
    t = os.open(c, os.O_RDWR)
    X.copy_file(s, t, size, punch=True); os.ftruncate(t, size); os.close(t); os.close(s)
    ok = sha(a) == sha(b) == sha(c) and os.stat(b).st_size == size and got == size
    bad += not ok
    print("%-16s %s  size %d  blocks src %d fresh %d inplace %d  need %d" % (name, "SAME" if ok else "DIFFERENT", size,
          os.stat(a).st_blocks, os.stat(b).st_blocks, os.stat(c).st_blocks, X.need_bytes(os.stat(a))))
    for p in (a, b, c):
        os.unlink(p)
os.rmdir(d)
print("failures", bad)
