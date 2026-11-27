#!/usr/bin/env python3
# on the VM, as root: make a file, leave it, T=time.time(), unlink; then read the diary line's time against T and U.
import os, sys, time, json, hashlib, subprocess
N = int(sys.argv[1]); sizes = [int(x) for x in sys.argv[2].split(",")]; gap = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
D = "/home/dev/pp"; os.makedirs(D, exist_ok=True); os.chown(D, 1001, 1001)
rows = []
for i in range(N):
    for sz in sizes:
        p = "%s/f%d_%d_%d" % (D, os.getpid(), sz, i)
        open(p, "wb").write(os.urandom(sz))
        time.sleep(1.2)
        T = time.time()
        if gap: time.sleep(gap)
        os.unlink(p)
        U = time.time()
        rows.append((p, sz, T, U))
subprocess.run(["sk", "wait"], capture_output=True)
want = {r[0]: r for r in rows}
J = {}
import socket
def dump(after=0):
    c = socket.socket(socket.AF_UNIX); c.connect("/run/scriptkitty.sock")
    c.sendall((json.dumps({"cmd": "dump", "after": after, "limit": 100000}) + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        x = c.recv(1 << 20)
        if not x: break
        buf += x
    return json.loads(buf)["entries"]
for e in dump():
    if e.get("op") == "delete" and e.get("path") in want:
        J[e["path"]] = e
print("size  T->line(ms)  line->U(ms)  obj-kind")
lost = 0
for p, sz, T, U in rows:
    e = J.get(p)
    if not e: print(sz, "NO LINE"); continue
    d = (e["t"] - T) * 1000
    kind = "tracker" if str(e.get("obj", "")).startswith("c:") else ("small" if e.get("obj") else "none")
    print("%7d %+8.2f %+8.2f %s%s" % (sz, d, (U - e["t"]) * 1000, kind, "   <-- BEFORE T" if d <= 0 else ""))
    if d <= 0: lost += 1
print("lines stamped at or before T:", lost, "of", len(rows))
