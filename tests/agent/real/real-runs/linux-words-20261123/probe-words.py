#!/usr/bin/env python3
# On the VM, as root, ScriptKitty installed from the branch and running (row 13): the promise probe of
# tests/agent/real/real-runs/linux-promise-20261122/probe-promise.py, rounds 1 and 2 unchanged in what they do, with round 2
# now EXPECTING the second preview's words for the agent's rename that the first go-back undid: d.txt and d-renamed.txt
# "left as it is", no "moved back" line for d.txt, no "taken away" line for d-renamed.txt, and no "Moved N things back"
# in that go-back.  ROUND 3 (a new bookmark, the checker's points on 195fba9):
#   (a) the chain: F/x.txt renamed F/y.txt, the folder F moved to G, then G/y.txt renamed back to G/x.txt (from the
#       folder's new path); expected: "moved back: F (from G)", "moved back with its folder: F/x.txt (from G/x.txt)",
#       "moved away: G (back to F)", and the go-back counts it as one thing moved;
#   (b) a file made inside a folder that is then moved (H -> H2, H2/new.txt made): "taken away: H2/new.txt" (where it is
#       now), "moved back: H (from H2)", "moved away: H2 (back to H)"; and a file made and deleted after the bookmark
#       (n.txt): no line names it.
#   A judge reads every printed preview line against two pictures of the folder (per place: inode, kind, SHA-256) taken
#   just before and just after the go-back, and counts "Moved N things back" against the things whose (folder inode,
#   name) differ between them.  File by file, every file after the go-back is its SHA-256 at the bookmark.
# Prints one RESULT line per round and exits 0 only when all three rounds are as said.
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


PREVIEW_WORDS = {}


def preview(tag):
    """The dry run, words then --json; -> (token, plan json, wrote-nothing)."""
    before = snap()
    rc, words, err = sk("back", MARK, "--dry-run")
    show("%s: %s back %s --dry-run" % (tag, " ".join(SUDO + ["sk"]), MARK), rc, words, err)
    PREVIEW_WORDS[tag] = words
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
w2 = PREVIEW_WORDS["ROUND 2"]
want2 = {"left as it is: %s/d.txt (SHA-256 %s)" % (D, sha(orig["d.txt"])[:16]): "d.txt left as it is",
         "left as it is: %s/d-renamed.txt (nothing is there now)" % D: "d-renamed.txt left as it is"}
nbad2 = 0
for ln, what in want2.items():
    ok = any(l.strip() == ln for l in w2.splitlines())
    nbad2 += 0 if ok else 1
    print("%-5s ROUND 2 words: %s: %s" % ("OK" if ok else "WRONG", what, ln if ok else "NOT SAID"))
wrong2 = [l.strip() for l in w2.splitlines() if ("moved back" in l and "/d.txt" in l) or ("taken away" in l and "d-renamed" in l)]
print("%-5s ROUND 2 words: no moved-back line for d.txt, no taken-away line for d-renamed.txt: %s"
      % ("OK" if not wrong2 else "WRONG", wrong2 or "none"))
moved2 = re.findall(r"^Moved \d+ things? back.*$", words2, re.M)
print("%-5s ROUND 2 go-back: no `Moved N things back` line: %s" % ("OK" if not moved2 else "WRONG", moved2 or "none"))
nbad2 += (1 if wrong2 else 0) + (1 if moved2 else 0)
r2 = quiet2 and not said_more and not fbad2 and not nbad2
print("RESULT ROUND 2: %s; %d places in the preview, %d not as said file by file; nothing about the preview said: %s; "
      "the move words as expected: %s; exit %d"
      % ("PASS" if r2 else "FAIL", len(plan2), fbad2, "yes" if not said_more else "NO", "yes" if not nbad2 else "NO", rc2))


# ==== ROUND 3: the chain of (a), a file made in a moved folder and a file made and deleted (b); a new bookmark
def pic():
    out = {}
    for root, dirs, files in os.walk(D3):
        for n in dirs + files:
            q = os.path.join(root, n)
            st = os.lstat(q)
            h = None
            if os.path.isfile(q):
                with open(q, "rb") as f:
                    h = hashlib.sha256(f.read()).hexdigest()
            out[q] = (st.st_ino, "dir" if os.path.isdir(q) else "file", h, os.lstat(root).st_ino, n)
    return out


D3 = "/home/dev/pr3"
shutil.rmtree(D3, ignore_errors=True)
os.makedirs(D3 + "/F")
os.makedirs(D3 + "/H")
for q in (D3, D3 + "/F", D3 + "/H"):
    as_dev(q)
orig3 = {"F/x.txt": os.urandom(700), "F/z.txt": os.urandom(900), "H/h.txt": os.urandom(400), "top.txt": os.urandom(200)}
for n, b in orig3.items():
    wr(os.path.join(D3, n), b)
time.sleep(1.5)
sk("wait")
rc, out, err = sk("mark")
M3 = out.strip().split()[0] if out.strip() else ""
print("ROUND 3 bookmark: %s (rc %d) %s" % (M3, rc, err.strip()))
time.sleep(0.3)
os.rename(D3 + "/F/x.txt", D3 + "/F/y.txt")               # (a) a file renamed in F,
time.sleep(0.2)
os.rename(D3 + "/F", D3 + "/G")                           # its folder moved,
time.sleep(0.2)
os.rename(D3 + "/G/y.txt", D3 + "/G/x.txt")               # the file renamed back from the folder's new path
time.sleep(0.2)
os.rename(D3 + "/H", D3 + "/H2")                          # (b) a folder moved, then a file made in it
time.sleep(0.2)
wr(D3 + "/H2/new.txt", b"made in the moved folder")
time.sleep(0.2)
wr(D3 + "/n.txt", b"made and deleted after the bookmark")  # (b) a file made and deleted after the bookmark
time.sleep(0.3)
os.unlink(D3 + "/n.txt")
time.sleep(1.0)
sk("wait")
rc, w3, err = sk("back", M3, "--dry-run")
show("ROUND 3: %s back %s --dry-run" % (" ".join(SUDO + ["sk"]), M3), rc, w3, err)
m = re.search(r"--as-tried (\S+)\s*$", w3, re.M)
tok3 = m.group(1) if m else None
B = pic()
print("ROUND 3 before the go-back: %s" % json.dumps({os.path.relpath(k, D3): [v[1], (v[2] or "")[:16]] for k, v in sorted(B.items())}))
rc3, words3, err3 = sk("back", M3, "--as-tried", tok3 or "none")
show("ROUND 3: %s back %s --as-tried <the promise above>" % (" ".join(SUDO + ["sk"]), M3), rc3, words3, err3)
A = pic()
print("ROUND 3 after the go-back:  %s" % json.dumps({os.path.relpath(k, D3): [v[1], (v[2] or "")[:16]] for k, v in sorted(A.items())}))
bad3 = 0
lines3 = [l.strip() for l in w3.splitlines() if l.strip().startswith(("left as it is: ", "taken away: ", "moved back", "moved away: ",
                                                                       "put back: ", "folder made again: "))]
inos_after = {v[0] for v in A.values()}
print("---- ROUND 3: the judge, each printed place against the two pictures")
for l in lines3:
    mm = re.match(r"(left as it is|taken away|moved back with its folder|moved back|moved away|put back|folder made again): (\S+)(?: \((.*)\))?$", l)
    how, q, tail = mm.group(1), mm.group(2), mm.group(3) or ""
    b, a = B.get(q), A.get(q)
    if how == "left as it is":
        ok = (b is None and a is None) or (b is not None and a is not None and b[:3] == a[:3])
    elif how == "taken away":
        ok = b is not None and a is None and b[0] not in inos_after
    elif how.startswith("moved back"):
        f = tail[5:] if tail.startswith("from ") else None
        ok = f is not None and a is not None and B.get(f) is not None and B[f][0] == a[0]
    elif how == "moved away":
        t = tail[8:] if tail.startswith("back to ") else None
        ok = t is not None and b is not None and a is None and A.get(t) is not None and A[t][0] == b[0]
    elif how == "put back":
        ok = a is not None and a[2] is not None and tail.startswith("SHA-256 ") and a[2].startswith(tail[8:])
    else:
        ok = a is not None and a[1] == "dir"
    bad3 += 0 if ok else 1
    print("%-5s %s" % ("OK" if ok else "WRONG", l.replace(D3 + "/", "")))
expect3 = ["moved back: %s/F (from %s/G)" % (D3, D3), "moved back with its folder: %s/F/x.txt (from %s/G/x.txt)" % (D3, D3),
           "moved away: %s/G (back to %s/F)" % (D3, D3), "taken away: %s/H2/new.txt" % D3,
           "moved back: %s/H (from %s/H2)" % (D3, D3), "moved away: %s/H2 (back to %s/H)" % (D3, D3)]
for l in expect3:
    ok = l in lines3
    bad3 += 0 if ok else 1
    print("%-5s ROUND 3 expected line: %s" % ("OK" if ok else "WRONG", l.replace(D3 + "/", "")))
nline = [l for l in w3.splitlines() if "n.txt" in l]
print("%-5s ROUND 3: no line names n.txt (made and deleted after the bookmark): %s" % ("OK" if not nline else "WRONG", nline or "none"))
bad3 += 1 if nline else 0
ib = {v[0]: (v[3], v[4]) for v in B.values()}
ia = {v[0]: (v[3], v[4]) for v in A.values()}
truth = sum(1 for i in ib if i in ia and ib[i] != ia[i])
mm = re.search(r"^Moved (\d+) things? back", words3, re.M)
said_n = int(mm.group(1)) if mm else 0
print("%-5s ROUND 3 go-back: `Moved N things back` N=%d; things that end in another folder or under another name: %d"
      % ("OK" if said_n == truth else "WRONG", said_n, truth))
bad3 += 0 if said_n == truth else 1
gone = [q for q, v in B.items() if v[0] not in ia]
named = [q for q in gone if ("taken away: " + q) in lines3]
print("%-5s ROUND 3: each thing taken away is named where it is now: gone %s, named %s"
      % ("OK" if gone == named else "WRONG", [os.path.relpath(q, D3) for q in gone], [os.path.relpath(q, D3) for q in named]))
bad3 += 0 if gone == named else 1
files3 = {os.path.relpath(q, D3): v[2] for q, v in A.items() if v[1] == "file"}
want3 = {n: sha(b) for n, b in orig3.items()}
fb = 0
print("---- ROUND 3: file by file after the go-back (SHA-256) against the bytes at the bookmark")
for n in sorted(set(files3) | set(want3)):
    ok = files3.get(n) == want3.get(n)
    fb += 0 if ok else 1
    print("%-5s %-10s at the bookmark: %-16s now: %s" % ("OK" if ok else "WRONG", n, (want3.get(n) or "nothing")[:16],
                                                        (files3.get(n) or "nothing")[:16]))
nap3 = [l for l in (words3 + "\n" + err3).splitlines() if "preview" in l.lower()]
print("%-5s ROUND 3: the --as-tried go-back says nothing about the preview: %s" % ("OK" if not nap3 else "WRONG", nap3 or "none"))
r3 = bool(tok3) and rc == 0 and not bad3 and not fb and not nap3
print("RESULT ROUND 3: %s; %d printed places, %d judged wrong or missing; %d files not at the bookmark's SHA-256; "
      "nothing about the preview said: %s; exit %d" % ("PASS" if r3 else "FAIL", len(lines3), bad3, fb,
                                                      "yes" if not nap3 else "NO", rc3))
sys.exit(0 if r1 and r2 and r3 else 1)
