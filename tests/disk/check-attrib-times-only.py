# A file held by its second name only (the tracker) gets new times and no new bytes while ScriptKitty runs (git
# freshening a pack with utime): the remembered (size, modified time) follows, so the next start does not take it
# for "changed while ScriptKitty was not running, and no copy from before that exists".
# Why: release-6 runs on the Linux test PC, 6-7 Dec: the pack (same inode, same bytes) got a lost line at every stop after a
#   commit; its mtime had moved 23:28:13 -> 00:21:20 at the build's commit step with no byte change.
# Real: daemon.on_attrib on a real file in a temp folder (real fstat, real os.utime); the check _settle makes
#   (ts == cur[:2], read from its source); real git freshening a pack, when git is on this machine.
# Made up: the remembered state; opath/writers_remain/journal/xget are stand-ins.
# NOT shown: a real stop and start of the service (the Linux test PC kill run does that).
import atexit, collections, inspect, os, shutil, subprocess, sys, tempfile, types
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import daemon as D

tmp = tempfile.mkdtemp(prefix="sk-attrib-")
atexit.register(shutil.rmtree, tmp, True)
open(os.path.join(tmp, ".disposable"), "w").close()

ok = bad = 0
def check(name, cond, got=None):
    global ok, bad
    if cond:
        ok += 1; print("ok   ", name)
    else:
        bad += 1; print("FAIL ", name, got)

class St: pass
def fresh():
    D.S = St()
    D.S.stats = collections.Counter()
    D.S.files, D.S.dirs, D.S.tsig, D.S.small, D.S.shadow, D.S.xat = {}, {}, {}, {}, {}, {}
    D.S.wopen, D.S.metas = set(), {}

p = os.path.join(tmp, "pack-1.pack")
with open(p, "wb") as f:
    f.write(b"PACK" + b"x" * 8000)
os.utime(p, ns=(10**18, 10**18))
hk = b"a" + b"\x01" * 8
fs = types.SimpleNamespace(mnt=tmp, tag=b"a", cow=False)
lines, writer = [], [False]
D.opath = lambda fs_, hk_: os.open(p, os.O_RDONLY)
D.pjoin = lambda d, n: p
D.journal = lambda *a, **k: lines.append((a, k)) or {}
D.xget = lambda fd: None
D.writers_remain = lambda fs_, hk_: writer[0]

def setup():
    fresh()
    st = os.stat(p)
    D.S.files[hk] = D.meta_of(st)
    D.S.tsig[hk] = (st.st_size, st.st_mtime_ns)
    return st

st0 = setup()
os.utime(p, ns=(st0.st_mtime_ns + 5 * 10**9, st0.st_mtime_ns + 5 * 10**9))
D.on_attrib(fs, b"d", "pack-1.pack", hk, None)
cur = D.sig_of(os.stat(p))
check("times set, same bytes: the remembered pair follows the new time", D.S.tsig[hk] == cur[:2], (D.S.tsig[hk], cur))
check("no line written for it", lines == [], lines)
check("counted", D.S.stats["tsig_times_only"] == 1, D.S.stats)
src = inspect.getsource(D._settle)
check("_settle still takes ts == (size, mtime) as not changed (so the next start writes no line)",
      "ts == cur[:2]" in src)

st0 = setup()
writer[0] = True
os.utime(p, ns=(st0.st_mtime_ns + 10**9, st0.st_mtime_ns + 10**9))
D.on_attrib(fs, b"d", "pack-1.pack", hk, None)
check("someone has it open for writing: left alone", D.S.tsig[hk] == (st0.st_size, st0.st_mtime_ns), D.S.tsig[hk])
writer[0] = False

st0 = setup()
D.S.tsig[hk] = (st0.st_size - 1, st0.st_mtime_ns - 1)
D.on_attrib(fs, b"d", "pack-1.pack", hk, None)
check("a different size: left alone (the gap pass still sees it)", D.S.tsig[hk] == (st0.st_size - 1, st0.st_mtime_ns - 1),
      D.S.tsig[hk])

st0 = setup()
D.S.shadow[hk] = (st0.st_size, st0.st_mtime_ns - 1, 0)
os.utime(p, ns=(st0.st_mtime_ns + 10**9, st0.st_mtime_ns + 10**9))
D.on_attrib(fs, b"d", "pack-1.pack", hk, None)
check("a file with a picture: not this path", D.S.tsig[hk] == (st0.st_size, st0.st_mtime_ns), D.S.tsig[hk])

git = shutil.which("git")
if git:
    r = os.path.join(tmp, "repo")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_NOSYSTEM="1", HOME=tmp)
    run = lambda *a: subprocess.run((git, "-C", r) + a, env=env, check=True, capture_output=True)
    os.mkdir(r); run("init", "-q")
    with open(os.path.join(r, "f"), "w") as f:
        f.write("hello\n")
    run("add", "f"); run("commit", "-qm", "one"); run("repack", "-adq")
    pd = os.path.join(r, ".git", "objects", "pack")
    pk = [os.path.join(pd, n) for n in os.listdir(pd) if n.endswith(".pack")][0]
    os.utime(pk, ns=(10**18, 10**18))
    b0 = open(pk, "rb").read(); s0 = os.stat(pk)
    run("hash-object", "-w", "f")              # an object the pack already holds
    s1 = os.stat(pk)
    check("real git: writing an object a pack holds moves the pack's mtime, same inode, same bytes",
          s1.st_mtime_ns != s0.st_mtime_ns and s1.st_ino == s0.st_ino and open(pk, "rb").read() == b0,
          (s0.st_mtime_ns, s1.st_mtime_ns))
else:
    print("skip  real git (no git here; not counted)")

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
