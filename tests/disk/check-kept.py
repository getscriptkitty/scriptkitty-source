# Quick check of daemon.kept_measured (the "holding" figure of sk status's Disks row), on the Pi.
# Real: the function, os.stat of real files in a temporary folder standing in for a disk's store.
# Made up: the diary lines and the service's state (S.fss, S.shadow, S.seq).
# NOT shown: a real store on a real full disk, the window, the size of the cost on a diary of 100k lines.
import os, sys, tempfile
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import daemon as D

ok = bad = 0
def check(name, cond, got=None):
    global ok, bad
    if cond:
        ok += 1; print("ok   ", name)
    else:
        bad += 1; print("FAIL ", name, got)

W = tempfile.mkdtemp()
store = os.path.join(W, "store"); os.mkdir(store)
sfd = os.open(store, os.O_RDONLY)
class FS: pass
fs = FS(); fs.mnt = "/data"; fs.sfd = sfd; fs.tag = b"T"
class St: pass
D.S = St(); D.S.fss = [fs]; D.S.shadow = set(); D.S.seq = 10

def put(obj, nbytes, links=1):
    p = os.path.join(store, D.obj_path(obj))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(os.urandom(nbytes))
    for i in range(links - 1):
        os.link(p, p + ".live%d" % i)
    return os.stat(p).st_blocks * 512

A, B, C, E, G = "o:" + "a" * 32, "o:" + "b" * 32, "c:" + "c" * 32, "c:" + "e" * 32, "o:" + "9" * 32
a = put(A, 300000)                 # an old version, named by two diary lines
c = put(C, 50000)                  # a deleted file kept by its second name only
put(E, 70000, links=2)             # a file still alive: the store holds nothing beyond it
put(G, 90000)                      # let go of on purpose (a "released" line)
ents = [
    {"n": 1, "op": "delete", "fs": "/data", "obj": A, "size": 300_000_000, "t": 1},
    {"n": 2, "op": "change", "fs": "/data", "before": A, "bs": 300_000_000, "t": 2},
    {"n": 3, "op": "delete", "fs": "/data", "obj": B, "size": 9_000_000, "t": 3},     # store made again: gone
    {"n": 4, "op": "delete", "fs": "/data", "obj": C, "size": 50000, "t": 4},
    {"n": 5, "op": "change", "fs": "/data", "before": E, "bs": 70000, "t": 5},
    {"n": 6, "op": "delete", "fs": "/data", "obj": G, "size": 90000, "t": 6},
    {"n": 7, "op": "released", "fs": "/data", "ref": 6, "t": 7},
    {"n": 8, "op": "delete", "fs": "/other", "obj": A, "size": 5, "t": 8},              # another disk's line
]
gone = {e.get("ref") for e in ents if e["op"] == "released"}
got = D.kept_measured(ents, gone)
diary_sum = 300_000_000 * 2 + 9_000_000 + 50000 + 70000
check("held = blocks of each kept copy once (%d), not the diary's %d" % (a + c, diary_sum), got.get("/data") == a + c, got)
check("CONTROL: the diary's own sum would be wrong here", diary_sum != a + c)
first = got
check("cached while the diary is unchanged", D.kept_measured(ents, gone) is first)
os.unlink(os.path.join(store, D.obj_path(C)))
D.S.seq += 1
check("measured again after the diary moves on (a copy let go: %d)" % a, D.kept_measured(ents, gone).get("/data") == a)
print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
