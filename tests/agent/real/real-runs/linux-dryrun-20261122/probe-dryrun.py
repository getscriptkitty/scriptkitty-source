#!/usr/bin/env python3
# On the VM, as root, with ScriptKitty installed and running (row 13, 22 Nov).  Makes a world in /home/dev/dr owned by dev,
# reads T, does what an agent might (deletes, in-place writes, a new file, a new folder with a file, a rename, a folder
# deleted with files in it, a delete whose kept copy is then let go with `sk free`), then:
#   1. `sk back @T --dry-run` (words) and `sk --json back @T --dry-run` (the reply)       -> the preview
#   2. SHA-256 of every file under /home/dev/dr before and after the preview              -> it wrote nothing
#   3. `sk --json back @T`                                                                -> the real go-back
#   4. per place: the preview's `after` and SHA-256 against what is there after the go-back; every changed place in
#      the preview; the not-put-back rows (path, why) of preview and go-back the same.
import hashlib, json, os, pwd, shutil, subprocess, sys, time

D = "/home/dev/dr"
dev = pwd.getpwnam("dev")
shutil.rmtree(D, ignore_errors=True)


def as_dev(p):
    os.chown(p, dev.pw_uid, dev.pw_gid)


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)
    as_dev(p)


def sk(*a):
    r = subprocess.run(["sk"] + list(a), capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def snap():
    out = {}
    for root, dirs, files in os.walk(D):
        for d in dirs:
            out[os.path.join(root, d)] = "folder"
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
    return out


os.makedirs(D)
as_dev(D)
orig = {"a.txt": os.urandom(300), "b.bin": os.urandom(20000), "big.bin": os.urandom(3000000), "c.txt": os.urandom(800),
        "d.txt": os.urandom(500), "e.txt": os.urandom(4000), "f.txt": os.urandom(9000), "keep.txt": os.urandom(100)}
for n, b in orig.items():
    wr(os.path.join(D, n), b)
os.makedirs(D + "/sub")
as_dev(D + "/sub")
for n in ("s1.txt", "s2.txt"):
    orig["sub/" + n] = os.urandom(1500)
    wr(D + "/sub/" + n, orig["sub/" + n])
time.sleep(1.5)
sk("wait")
T = time.time()
print("T = %.6f" % T)
time.sleep(0.05)
# what an agent did, after T
os.unlink(D + "/a.txt")
os.unlink(D + "/big.bin")
with open(D + "/b.bin", "r+b") as f:
    f.write(os.urandom(20000))                         # in place
with open(D + "/c.txt", "r+b") as f:
    f.write(b"AGENT" * 10)
wr(D + "/new.txt", b"made by the agent")
os.mkdir(D + "/newdir")
as_dev(D + "/newdir")
wr(D + "/newdir/x.txt", b"x by the agent")
os.rename(D + "/d.txt", D + "/d-renamed.txt")
shutil.rmtree(D + "/sub")
os.unlink(D + "/f.txt")
time.sleep(1.0)
sk("wait")
print("sk free f.txt:", sk("free", D + "/f.txt")[1].strip().replace("\n", " | ")[:200])     # its kept copy let go on purpose
time.sleep(0.5)
sk("wait")

before = snap()
rc, words, err = sk("back", "@%.6f" % T, "--dry-run")
print("---- sk back @T --dry-run (rc %d)" % rc)
print(words.rstrip())
if err.strip():
    print("stderr:", err.strip()[:500])
rc, raw, err = sk("--json", "back", "@%.6f" % T, "--dry-run")
dry = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
mid = snap()
changed = sorted(p for p in set(before) | set(mid) if before.get(p) != mid.get(p))
print("PREVIEW WROTE NOTHING: %s (%d of %d places differ after the preview)" % ("yes" if not changed else "NO", len(changed), len(before)))
plan = dry.get("plan") or []
print("preview: dry=%s, %d places, %d not put back, unplanned %s" % (dry.get("dry"), len(plan), len(dry.get("not_restored") or []),
                                                                   dry.get("unplanned")))
rc, raw, err = sk("--json", "back", "@%.6f" % T)
real = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
after = snap()
print("---- the real go-back: restored %s removed %s renamed %s folders %s, not put back %s" % (
    real.get("restored"), real.get("removed"), real.get("renamed"), real.get("folders"),
    [(x.get("path"), x.get("why")) for x in real.get("not_restored") or []]))
print("---- place by place (inside %s)" % D)
byp = {x["path"]: x for x in plan}
bad = 0
for p in sorted(set(byp) | {q for q in set(mid) | set(after) if mid.get(q) != after.get(q)}):
    if not p.startswith(D):
        continue
    x = byp.get(p)
    got = after.get(p)
    if x is None:
        ok, said = False, "NOT IN THE PREVIEW"
    else:
        a = x.get("after")
        want = x.get("sha256") if a in ("file", "moved back") else "folder" if a == "folder" else None
        ok = (got == want) if want is not None or a == "nothing" else got is not None
        said = "%s %s" % (a, (x.get("sha256") or "")[:16])
    o = os.path.relpath(p, D)
    origin = orig.get(o) if o in orig else orig.get("d.txt") if o == "d.txt" else None
    om = ""
    if origin is not None and got not in (None, "folder"):
        om = "; equals the bytes before the agent: %s" % ("yes" if hashlib.sha256(origin).hexdigest() == got else "no")
    bad += 0 if ok else 1
    print("%-5s %-22s preview: %-30s after: %s%s" % ("EQUAL" if ok else "DIFF", o, said, (got or "nothing")[:16], om))
nr_d = sorted((x.get("path"), x.get("why")) for x in dry.get("not_restored") or [] if str(x.get("path", "")).startswith(D))
nr_r = sorted((x.get("path"), x.get("why")) for x in real.get("not_restored") or [] if str(x.get("path", "")).startswith(D))
print("not put back, preview: %s" % nr_d)
print("not put back, go-back: %s" % nr_r)
print("RESULT: %d places in the preview, %d differ from the go-back; not-put-back rows %s; preview wrote nothing: %s"
      % (len(byp), bad, "the same" if nr_d == nr_r else "DIFFERENT", "yes" if not changed else "NO"))
sys.exit(0 if not bad and nr_d == nr_r and not changed and plan else 1)
