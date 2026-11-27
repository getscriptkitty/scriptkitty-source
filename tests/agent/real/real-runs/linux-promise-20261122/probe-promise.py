#!/usr/bin/env python3
# On the VM, as root, ScriptKitty installed from the branch and running (row 13's newest part, 25758ff).
# The preview kept to, on a real Linux: `sudo sk back mN --dry-run` prints a promise; `sudo sk back mN --as-tried P`
# says where the go-back was not what the preview said, and nothing more when they agree.
#   world: /home/dev/pr owned by dev; `sk mark` -> mN; a wreck after it (deletes, in-place writes, a rename, a folder
#   deleted with files, a new file).
#   ROUND 1 (differ): the dry run (words + --json), every file's SHA-256 before and after it (it wrote nothing); then
#     after the preview: c.txt (in the preview) written again in place; keep.txt (not touched by the wreck, so NOT in
#     the preview) edited; big.bin's kept copy let go with `sk free` (the preview said it comes back; now it cannot;
#     run 1 tried a.txt, 300 B, which is held in a pack record: sk free said "not holding anything that takes room");
#     then `sudo sk back mN --as-tried P`: its words (each NOT AS PREVIEWED line) and, file by file, the SHA-256 after.
#   ROUND 2 (agree): a second wreck, the dry run, at once `sudo sk back mN --as-tried P2`: no NOT AS PREVIEWED line,
#     no "Not checked" line; file by file the SHA-256 after equal to the preview's.
# Prints one RESULT line per round and exits 0 only when both rounds are as said.
import hashlib, json, os, pwd, re, shutil, subprocess, sys, time

D = "/home/dev/pr"
dev = pwd.getpwnam("dev")
SUDO = ["sudo", "-n"] if shutil.which("sudo") else []
shutil.rmtree(D, ignore_errors=True)


def as_dev(p):
    os.chown(p, dev.pw_uid, dev.pw_gid)


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)
    as_dev(p)


def inplace(p, data):
    with open(p, "r+b") as f:
        f.write(data)


def sk(*a):
    r = subprocess.run(SUDO + ["sk"] + list(a), capture_output=True, text=True)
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


def sha(b):
    return hashlib.sha256(b).hexdigest()


def show(title, rc, out, err):
    print("---- %s (rc %d)" % (title, rc))
    print(out.rstrip())
    if err.strip():
        print("stderr: " + err.rstrip())


def preview(tag):
    """The dry run, words then --json; -> (token, plan json, wrote-nothing)."""
    before = snap()
    rc, words, err = sk("back", MARK, "--dry-run")
    show("%s: %s sk back %s --dry-run" % (tag, " ".join(SUDO + ["sk"]), MARK), rc, words, err)
    m = re.search(r"--as-tried (\S+)\s*$", words, re.M)
    tok = m.group(1) if m else None
    rc2, raw, err2 = sk("--json", "back", MARK, "--dry-run")
    dry = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
    mid = snap()
    changed = sorted(p for p in set(before) | set(mid) if before.get(p) != mid.get(p))
    print("%s: PREVIEW WROTE NOTHING: %s (%d of %d places differ after the two previews); promise printed: %s (%d chars)"
          % (tag, "yes" if not changed else "NO", len(changed), len(before), "yes" if tok else "NO", len(tok or "")))
    return tok, dry, not changed and rc == 0 and rc2 == 0


def judge(tag, plan, after, expect_over):
    """Per place inside D: what the preview said against what is there now (SHA-256); expect_over: {path: (want, why)}
    for the places this run changed after the preview on purpose. -> number of places not as expected."""
    byp = {x["path"]: x for x in plan if str(x.get("path", "")).startswith(D)}
    bad = 0
    print("---- %s: place by place (inside %s): the preview said / expected now / now" % (tag, D))
    for p in sorted(set(byp) | set(expect_over)):
        x = byp.get(p)
        a = x.get("after") if x else None
        said = ("%s %s" % (a, (x.get("sha256") or "")[:16])) if x else "NOT IN THE PREVIEW"
        if p in expect_over:
            want, why = expect_over[p]
        else:
            want = x.get("sha256") if a in ("file", "moved back") else "folder" if a == "folder" else None
            why = "as the preview said"
        got = after.get(p)
        ok = got == want
        o = os.path.relpath(p, D)
        om = ""
        if o in orig and got not in (None, "folder"):
            om = "; equals the bytes at the bookmark: %s" % ("yes" if sha(orig[o]) == got else "no")
        bad += 0 if ok else 1
        print("%-5s %-14s preview: %-28s expected: %-16s (%s) now: %s%s" % (
            "OK" if ok else "WRONG", o, said, (want or "nothing")[:16], why, (got or "nothing")[:16], om))
    return bad


# ---- the world and the bookmark
os.makedirs(D)
as_dev(D)
orig = {"a.txt": os.urandom(300), "b.bin": os.urandom(20000), "big.bin": os.urandom(3000000), "c.txt": os.urandom(800),
        "d.txt": os.urandom(500), "e.txt": os.urandom(4000), "keep.txt": os.urandom(100)}
for n, b in orig.items():
    wr(os.path.join(D, n), b)
os.makedirs(D + "/sub")
as_dev(D + "/sub")
for n in ("s1.txt", "s2.txt"):
    orig["sub/" + n] = os.urandom(1500)
    wr(D + "/sub/" + n, orig["sub/" + n])
time.sleep(1.5)
sk("wait")
rc, out, err = sk("mark")
MARK = out.strip().split()[0] if out.strip() else ""
print("bookmark: %s (rc %d) %s" % (MARK, rc, err.strip()))
if not re.match(r"^m\d+$", MARK):
    print("RESULT: no bookmark")
    sys.exit(1)
time.sleep(0.3)

# ---- the wreck (after the bookmark)
os.unlink(D + "/a.txt")
os.unlink(D + "/big.bin")
inplace(D + "/b.bin", os.urandom(20000))
inplace(D + "/c.txt", b"AGENT" * 10)
wr(D + "/new.txt", b"made by the agent")
os.rename(D + "/d.txt", D + "/d-renamed.txt")
shutil.rmtree(D + "/sub")
time.sleep(1.0)
sk("wait")

# ==== ROUND 1: the preview, then changes it did not see, then the go-back as tried
tok, dry, quiet = preview("ROUND 1")
plan1 = dry.get("plan") or []
print("ROUND 1 preview: dry=%s, %d places, not put back %s" % (dry.get("dry"), len(plan1),
      [(x.get("path"), x.get("why")) for x in dry.get("not_restored") or []]))
said = {x["path"]: x for x in plan1}
time.sleep(1.2)                                           # the later changes fall in a later second than the preview
c_new = b"WRITTEN AFTER THE PREVIEW " * 20
inplace(D + "/c.txt", c_new)                              # (A) a previewed place changed after the preview
k_new = b"keep.txt edited after the preview"
inplace(D + "/keep.txt", k_new)                           # (B) a change the preview did not name
time.sleep(1.0)
sk("wait")
rc, out, err = sk("free", D + "/big.bin")                 # (C) a previewed place whose kept copy is let go
print("after the preview: c.txt written in place at %s; keep.txt edited; sudo sk free big.bin (rc %d): %s" % (
    time.strftime("%H:%M:%S"), rc, (out + err).strip().replace("\n", " | ")[:200]))
print("in the preview: c.txt %s, keep.txt %s, big.bin %s" % (D + "/c.txt" in said, D + "/keep.txt" in said, D + "/big.bin" in said))
time.sleep(0.5)
sk("wait")
if not tok:
    print("RESULT ROUND 1: the dry run printed no promise")
    sys.exit(1)
rc, words, err = sk("back", MARK, "--as-tried", tok)
show("ROUND 1: %s back %s --as-tried <the promise above>" % (" ".join(SUDO + ["sk"]), MARK), rc, words, err)
after = snap()
nap = re.findall(r"^  NOT AS PREVIEWED: (.*)$", words, re.M)
head = re.findall(r"^This is not just what the preview said, in (\d+) places?:$", words + "\n" + err, re.M)
print("ROUND 1 words: %d NOT AS PREVIEWED lines, heading says %s" % (len(nap), head))
exp_words = {
    "c.txt": r"^c\.txt changed at \d\d:\d\d:\d\d, after the preview; the go-back put it back as the preview said, so that later change was undone too\.$",
    "keep.txt": r"^keep\.txt was not in the preview: it changed at \d\d:\d\d:\d\d, after the preview; the go-back took it in too\.$",
    "big.bin": r"^big\.bin: the preview said it would hold the version with SHA-256 %s; now nothing is there\. It was not put back: .*sk free\.$"
             % re.escape(((said.get(D + "/big.bin") or {}).get("sha256") or "?")[:12]),
}
wbad = 0
named = 0
for name, rx in exp_words.items():
    hit = [l for l in nap if re.match(rx, l)]
    print("%-5s words for %s: %s" % ("OK" if len(hit) == 1 else "WRONG", name, hit[0] if hit else "NOT SAID"))
    wbad += 0 if len(hit) == 1 else 1
    named += 1 if len(hit) == 1 else 0
extra = [l for l in nap if not any(re.match(rx, l) for rx in exp_words.values())]
print("%-5s nothing else named: %s" % ("OK" if not extra else "WRONG", extra or "none"))
wbad += 1 if extra else 0
over = {D + "/big.bin": (None, "its kept copy let go after the preview: cannot come back"),
        D + "/keep.txt": (sha(orig["keep.txt"]), "not in the preview, taken in: as at the bookmark"),
        D + "/c.txt": ((said.get(D + "/c.txt") or {}).get("sha256"), "as the preview said, the later write undone")}
fbad = judge("ROUND 1", plan1, after, over)
r1 = quiet and not wbad and not fbad and rc == 1
print("RESULT ROUND 1: %s; %d places in the preview, %d not as expected file by file; %d of 3 differences named "
      "rightly, nothing else named: %s; exit %d" % ("PASS" if r1 else "FAIL", len(plan1), fbad, named,
                                                     "yes" if not extra else "NO", rc))

# ==== ROUND 2: a second wreck, the preview, at once the go-back as tried: nothing extra may be said
time.sleep(0.5)
os.unlink(D + "/e.txt")
inplace(D + "/b.bin", os.urandom(20000))
wr(D + "/new2.txt", b"made by the agent, round 2")
time.sleep(1.0)
sk("wait")
tok2, dry2, quiet2 = preview("ROUND 2")
plan2 = dry2.get("plan") or []
print("ROUND 2 preview: dry=%s, %d places, not put back %s" % (dry2.get("dry"), len(plan2),
      [(x.get("path"), x.get("why")) for x in dry2.get("not_restored") or []]))
if not tok2:
    print("RESULT ROUND 2: the dry run printed no promise")
    sys.exit(1)
rc2, words2, err2 = sk("back", MARK, "--as-tried", tok2)
show("ROUND 2: %s back %s --as-tried <the promise above>" % (" ".join(SUDO + ["sk"]), MARK), rc2, words2, err2)
after2 = snap()
said_more = [l for l in (words2 + "\n" + err2).splitlines() if "preview" in l.lower()]
print("ROUND 2 lines naming the preview: %s" % (said_more or "none"))
fbad2 = judge("ROUND 2", plan2, after2, {})
r2 = quiet2 and not said_more and not fbad2
print("RESULT ROUND 2: %s; %d places in the preview, %d not as said file by file; nothing about the preview said: %s; exit %d"
      % ("PASS" if r2 else "FAIL", len(plan2), fbad2, "yes" if not said_more else "NO", rc2))
sys.exit(0 if r1 and r2 else 1)
