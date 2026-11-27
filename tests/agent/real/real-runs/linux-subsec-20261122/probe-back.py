#!/usr/bin/env python3
# on the VM, as root.  Each trial: a file of SIZE random bytes made and left 1.2 s; then
#   mode pre  GAP ms: T=time.time(); sleep GAP; unlink; sk back @T        -> the file must come back, same SHA-256
#   mode post GAP ms: unlink; sleep GAP; T=time.time(); sk back @T        -> the file must NOT come back (changed before T)
import os, sys, time, hashlib, subprocess, re
N = int(sys.argv[1]); sizes = [int(x) for x in sys.argv[2].split(",")]
pre = [float(x) for x in sys.argv[3].split(",")]; post = [float(x) for x in sys.argv[4].split(",")] if len(sys.argv) > 4 and sys.argv[4] else []
D = "/home/dev/pb"; os.makedirs(D, exist_ok=True); os.chown(D, 1001, 1001)
def sha(p):
    try: return hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError: return None
res = {}
def trial(mode, gap, sz, i):
    p = "%s/f%d_%s%g_%d_%d" % (D, os.getpid(), mode, gap, sz, i)
    data = os.urandom(sz); open(p, "wb").write(data); want = hashlib.sha256(data).hexdigest()
    time.sleep(1.2)
    if mode == "pre":
        T = time.time(); time.sleep(gap / 1000); os.unlink(p)
    else:
        os.unlink(p); time.sleep(gap / 1000); T = time.time()
    r = subprocess.run(["sk", "back", "@%.6f" % T], capture_output=True, text=True)
    got = sha(p); out = (r.stdout + r.stderr).strip().replace("\n", " | ")
    # drop whatever the back wrote so the next trial is clean
    if os.path.exists(p): os.unlink(p)
    ok = (got == want) if mode == "pre" else (got is None)
    res.setdefault((mode, gap, sz), []).append(ok)
    return "%s gap %gms size %d: %s; %s | %s" % (mode, gap, sz, "SHA equal" if got == want else ("absent" if got is None else "DIFFERENT"), "ok" if ok else "WRONG", out[:110])
for i in range(N):
    for sz in sizes:
        for g in pre: print(trial("pre", g, sz, i), flush=True)
        for g in post: print(trial("post", g, sz, i), flush=True)
print("SUMMARY (right / trials)  pre = came back with equal SHA-256; post = correctly left alone")
for k in sorted(res): print("%s gap %gms size %d: %d of %d" % (k[0], k[1], k[2], sum(res[k]), len(res[k])))
