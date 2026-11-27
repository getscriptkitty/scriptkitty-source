#!/usr/bin/env python3
# Round 8: the round 6 end-to-end probe (../linux-e2e-20261123/probe-e2e.py), the same steps, with the preview's
# words now judged (PREVIEW WORDS: the rename said once, log.txt -- already put back by `sk undo` -- said to already hold
# those bytes, the lines in name order) and the count words (COUNT WORDS: the `sk` line of files from the installed
# cli.py, and the installed cli.py / pgtrash.py / adapters.py called with 1 and 2 on this Linux's own python3).
# On the VM, as root, ScriptKitty just installed from the branch (round 6, item 3): an end-to-end use of it as a
# person would, after an agent wrecked their folder.
#   the look: `sk` in a terminal (a pty), as dev and with sudo; the escape codes counted, the words printed plain.
#   the world: /home/dev/e2e owned by dev (7 files, 3 MB among them, a folder src/ with 3 files and a subfolder);
#     `sudo sk mark` -> mN; every place's SHA-256, permissions and owner taken.
#   the wreck, as dev (not root), in two processes of their own (setsid), 5 s apart (more than the 4 s that end a line):
#     line A: `truncate -s 0 log.txt`
#     line B, the "agent" (one python process): deletes notes.txt and big.bin, writes into data.csv in place,
#       renames readme.md to README-old.md, chmod 600 keep.sh (bytes the same), removes the folder src/, makes out.txt.
#   `sudo sk` and `sudo sk list` (they must name the wreck); `sudo sk undo N` for line A only: log.txt back, the rest of
#   the wreck still there; `sudo sk back mN --dry-run` (words, --json; writes nothing); `sudo sk back mN --as-tried P`.
#   JUDGE: every place against its state before the wreck: SHA-256 (files), permissions and owner; the agent's new
#   names (README-old.md, out.txt) gone.
# Prints one RESULT line per step and RESULT ALL; exits 0 only when every step is as said.
import hashlib, json, os, pwd, re, shutil, stat, subprocess, sys, time

D = "/home/dev/e2e"
dev = pwd.getpwnam("dev")
SUDO = ["sudo", "-n"]
results = []


def result(name, ok, detail=""):
    results.append((name, ok))
    print("RESULT %s: %s%s" % (name, "PASS" if ok else "FAIL", (" (" + detail + ")") if detail else ""))


def run(argv, user=None, pty=False):
    if pty:
        argv = ["script", "-qc", " ".join(argv), "/dev/null"]
    if user:
        argv = ["runuser", "-u", user, "--"] + argv
    r = subprocess.run(argv, capture_output=True, text=True, env=dict(os.environ, TERM="xterm-256color", COLUMNS="100"))
    return r.returncode, r.stdout, r.stderr


def sk(*a):
    return run(SUDO + ["sk"] + list(a))


def show(title, rc, out, err=""):
    print("---- %s (rc %d)" % (title, rc))
    if out.strip():
        print(out.rstrip())
    if err.strip():
        print("stderr: " + err.rstrip())


def snap():
    out = {}
    for root, dirs, files in os.walk(D):
        for n in dirs + files:
            p = os.path.join(root, n)
            st = os.lstat(p)
            if stat.S_ISDIR(st.st_mode):
                h = "folder"
            else:
                with open(p, "rb") as f:
                    h = hashlib.sha256(f.read()).hexdigest()
            out[os.path.relpath(p, D)] = (h, "%04o" % stat.S_IMODE(st.st_mode), "%d:%d" % (st.st_uid, st.st_gid))
    return out


def wr(p, data, mode=0o644):
    with open(p, "wb") as f:
        f.write(data)
    os.chown(p, dev.pw_uid, dev.pw_gid)
    os.chmod(p, mode)


def judge(tag, want, now, gone=()):
    bad = 0
    print("---- %s: place by place: before the wreck / now (SHA-256, permissions, owner)" % tag)
    for p in sorted(want):
        w, n = want[p], now.get(p)
        ok = n == w
        bad += 0 if ok else 1
        print("%-5s %-22s before: %-16s %s %s   now: %s" % ("OK" if ok else "WRONG", p, w[0][:16], w[1], w[2],
                                                          ("%s %s %s" % (n[0][:16], n[1], n[2])) if n else "NOTHING"))
    for p in gone:
        ok = p not in now
        bad += 0 if ok else 1
        print("%-5s %-22s (made by the agent) now: %s" % ("OK" if ok else "WRONG", p, "gone" if ok else "STILL THERE"))
    extra = sorted(set(now) - set(want) - set(gone))
    for p in extra:
        bad += 1
        print("WRONG %-22s not there before the wreck, there now" % p)
    return bad


print("probe sha256 %s" % hashlib.sha256(open(__file__, "rb").read()).hexdigest())
# ---- the look: `sk` in a terminal, as dev and with sudo
esc = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
look_ok = True
for who, argv, user in (("dev", ["sk"], "dev"), ("root (sudo sk)", ["sudo", "-n", "sk"], None)):
    rc, out, err = run(argv, user=user, pty=True)
    plain = esc.sub("", out).replace("\r", "")
    n_esc = len(esc.findall(out))
    show("the look: `%s` in a terminal, as %s; %d colour/escape codes, printed here without them" % (" ".join(argv), who, n_esc),
         rc, plain, err)
    look_ok = look_ok and rc == 0 and n_esc > 0 and "ScriptKitty is keeping old versions." in plain
rc, out, err = run(["sk"], user="dev")
n_esc = len(esc.findall(out))
print("through a pipe (not a terminal), as dev: rc %d, %d escape codes" % (rc, n_esc))
result("LOOK", look_ok and n_esc == 0, "colour in a terminal, none through a pipe, says it is keeping old versions")

# ---- round 8: count words.  The `sk` line of files, from the service's real count (never 1 on a whole disk), and the
# installed code called with 1 and 2 on this Linux's python3: cli.cmd_default with a status reply of 1 / 2 files,
# pgtrash._plain and adapters._db_report with a table of 1 / 2 rows (no Postgres on this VM: the reports are stand-ins).
rc, out, err = run(["sk"], user="dev")
fl = re.findall(r"^(?:.*\| )?([\d,]+) (files?)$", out, re.M)
print("`sk` as dev, its line of files: %s" % (fl,))
real_ok = rc == 0 and len(fl) == 1 and (fl[0][1] == "file") == (fl[0][0] == "1")
CW = r'''
import contextlib, io, json, sys, types
sys.path.insert(0, "/usr/local/lib/scriptkitty")
sys.dont_write_bytecode = True
import cli, pgtrash, adapters
out = {}
for n in (1, 2):
    cli.ask = lambda ctx, req, timeout=600.0, n=n: {"ok": True, "watching": True, "files": n}
    cli.call = lambda req, timeout=600.0: ({}, None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.OUT = cli.Style(buf)
        try:
            cli.cmd_default(types.SimpleNamespace(json=False), types.SimpleNamespace())
        except SystemExit:
            pass
    out["sk %d" % n] = [l for l in buf.getvalue().splitlines() if l.endswith(("file", "files"))]
    out["pgtrash %d" % n] = pgtrash._plain({"tables": [{"database": "shop", "table": "public.t", "action": "rows restored",
                                                        "rows": n, "seconds": 0}], "seconds": 1, "rebuild_seconds": 0,
                                            "messages": [], "bytes_held": 0}, "shop").splitlines()[1]
    r2 = {"steps": [], "not_restored": []}
    adapters._db_report(0, json.dumps({"tables": [{"database": "shop", "table": "t", "rows": n},
                                                  {"database": "shop", "table": "u", "rows": n, "unchecked": "x"}]}), "", r2, "db")
    out["adapters %d" % n] = r2["steps"]
print(json.dumps(out))
'''
r = subprocess.run(["python3", "-I", "-c", CW], capture_output=True, text=True)
try:
    cw = json.loads(r.stdout.strip().splitlines()[-1])
except Exception:
    cw = {}
    print("the installed code did not answer: rc %d %s %s" % (r.returncode, r.stdout[-300:], r.stderr[-600:]))
for k, v in sorted(cw.items()):
    print("installed code, %s: %s" % (k, v))
code_ok = (cw.get("sk 1") == ["1 file"] and cw.get("sk 2") == ["2 files"]
           and cw.get("pgtrash 1", "").endswith("rows restored, 1 row now there.")
           and cw.get("pgtrash 2", "").endswith("rows restored, 2 rows now there.")
           and cw.get("adapters 1") == ["restored shop.t in database shop (1 row now there)",
                                        "put back shop.u in database shop (1 row now there; its rows were not checked: x)"]
           and bool(cw.get("adapters 2")) and "(2 rows now there)" in cw["adapters 2"][0])
result("COUNT WORDS", real_ok and code_ok, "`sk` says %s; the installed cli.py, pgtrash.py and adapters.py say 1 file / 1 row "
       "now there and 2 files / 2 rows now there" % (" ".join(fl[0]) if fl else "NO line of files"))

# ---- the world and the bookmark
shutil.rmtree(D, ignore_errors=True)
os.makedirs(D + "/src/deep")
for d in (D, D + "/src", D + "/src/deep"):
    os.chown(d, dev.pw_uid, dev.pw_gid)
    os.chmod(d, 0o755)
wr(D + "/notes.txt", os.urandom(2000))
wr(D + "/data.csv", b"".join(b"%d,%d,%s\n" % (i, i * i, os.urandom(8).hex().encode()) for i in range(2000)))
wr(D + "/big.bin", os.urandom(3000000))
wr(D + "/config.json", b'{"name": "e2e", "n": 3}\n')
wr(D + "/log.txt", b"".join(b"line %05d of the log\n" % i for i in range(500)))
wr(D + "/readme.md", os.urandom(1000))
wr(D + "/keep.sh", b"#!/bin/sh\necho kept\n", 0o755)
wr(D + "/src/a.py", os.urandom(1500))
wr(D + "/src/b.py", os.urandom(2500))
wr(D + "/src/deep/c.py", os.urandom(700))
time.sleep(1.5)
sk("wait")
rc, out, err = sk("mark")
MARK = out.strip().split()[0] if out.strip() else ""
print("bookmark: %s (rc %d) %s" % (MARK, rc, err.strip()))
if not re.match(r"^m\d+$", MARK):
    result("ALL", False, "no bookmark")
    sys.exit(1)
before = snap()
print("before the wreck: %d places" % len(before))
for p, v in sorted(before.items()):
    print("  %-22s %s %s %s" % (p, v[0], v[1], v[2]))
time.sleep(1.0)

# ---- the wreck, as dev
print("wreck line A at %s: as dev, truncate -s 0 log.txt" % time.strftime("%H:%M:%S"))
subprocess.run(["setsid", "runuser", "-u", "dev", "--", "truncate", "-s", "0", D + "/log.txt"], check=True)
time.sleep(5.0)
AGENT = r'''
import os, shutil
D = "/home/dev/e2e"
os.unlink(D + "/notes.txt")
os.unlink(D + "/big.bin")
with open(D + "/data.csv", "r+b") as f:
    f.seek(1000)
    f.write(b"THE AGENT WROTE HERE " * 40)
os.rename(D + "/readme.md", D + "/README-old.md")
os.chmod(D + "/keep.sh", 0o600)
shutil.rmtree(D + "/src")
with open(D + "/out.txt", "w") as f:
    f.write("made by the agent\n")
'''
print("wreck line B at %s: as dev, one python process: 2 deletes, an in-place write, a rename, a chmod, a folder removed, a new file"
      % time.strftime("%H:%M:%S"))
subprocess.run(["setsid", "runuser", "-u", "dev", "--", "python3", "-c", AGENT], check=True)
time.sleep(1.5)
sk("wait")
wrecked = snap()
print("after the wreck: %d places" % len(wrecked))
for p, v in sorted(wrecked.items()):
    print("  %-22s %s %s %s" % (p, v[0][:16], v[1], v[2]))

# ---- `sudo sk` and `sudo sk list`
rc, out, err = sk()
show("sudo sk", rc, out, err)
rc2, out2, err2 = sk("list")
show("sudo sk list", rc2, out2, err2)
rc3, raw, err3 = sk("--json", "list")
lst = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
gs = [g for g in (lst.get("groups") or []) if any(str(p).startswith(D) for p in g.get("paths") or [])
      and g.get("t0", 0) >= time.time() - 120]
for g in gs:
    print("line %s: counts %s, paths %s" % (g.get("id"), g.get("counts"), g.get("paths")))
la = [g for g in gs if set(g.get("paths") or []) == {D + "/log.txt"}]
lb = [g for g in gs if D + "/notes.txt" in (g.get("paths") or [])]
lb_ok = bool(lb) and all(D + "/" + n in lb[0].get("paths", []) for n in ("notes.txt", "big.bin", "data.csv"))
result("LIST", rc == 0 and rc2 == 0 and len(la) == 1 and lb_ok and str(la[0]["id"]) in out2 and str(lb[0]["id"]) in out2,
       "line A (log.txt only) %s, line B (the agent) %s, both in sudo sk list" % (
           la[0]["id"] if la else "NOT FOUND", lb[0]["id"] if lb else "NOT FOUND"))
if not la:
    result("ALL", False, "no line for the truncate alone")
    sys.exit(1)

# ---- `sudo sk undo N` for line A only
N = la[0]["id"]
rc, out, err = sk("undo", str(N))
show("sudo sk undo %s" % N, rc, out, err)
time.sleep(1.0)
sk("wait")
now = snap()
a_ok = now.get("log.txt") == before["log.txt"]
rest = {p: v for p, v in wrecked.items() if p != "log.txt"}
rest_ok = all(now.get(p) == v for p, v in rest.items()) and set(now) == set(wrecked)
print("after undo %s: log.txt %s; the rest of the wreck %s" % (
    N, "as before the wreck (SHA-256 %s)" % now.get("log.txt", ("nothing",))[0] if a_ok else "NOT as before: %s" % (now.get("log.txt"),),
    "left as it was (every other place as after the wreck)" if rest_ok else "CHANGED"))
result("UNDO ONE LINE", rc == 0 and a_ok and rest_ok, "log.txt back, the agent's line untouched")

# ---- the preview
time.sleep(1.0)
pre = snap()
rc, words, err = sk("back", MARK, "--dry-run")
show("sudo sk back %s --dry-run" % MARK, rc, words, err)
m = re.search(r"--as-tried (\S+)\s*$", words, re.M)
tok = m.group(1) if m else None
rc2, raw, err2 = sk("--json", "back", MARK, "--dry-run")
dry = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
mid = snap()
plan = [x for x in dry.get("plan") or [] if str(x.get("path", "")).startswith(D)]
for x in plan:
    print("  plan: %-12s %s %s %s" % (x.get("after"), os.path.relpath(x["path"], D), (x.get("sha256") or "")[:16],
                                      ("settings %s" % x["settings"]) if x.get("settings") else ""))
said_ok = True
for p in ("notes.txt", "big.bin", "data.csv", "src/a.py", "src/b.py", "src/deep/c.py"):
    x = next((x for x in plan if x["path"] == D + "/" + p), None)
    if not x or x.get("sha256") != before[p][0]:
        said_ok = False
        print("WRONG the preview for %s: %s (before the wreck %s)" % (p, x, before[p][0][:16]))
ks = next((x for x in plan if x["path"] == D + "/keep.sh"), None)
ks_ok = bool(ks) and bool(ks.get("settings")) and "keep.sh" in words and "0600" in words and "0755" in words
print("keep.sh (chmod 600 by the agent, bytes the same) in the preview: %s" % (ks if ks else "NOT THERE"))
result("PREVIEW", rc == 0 and rc2 == 0 and pre == mid and bool(tok) and said_ok,
       "wrote nothing (%d places the same), a promise of %d chars, every put-back file with its SHA-256 before the wreck"
       % (len(pre), len(tok or "")))
result("PREVIEW SAYS THE CHMOD", ks_ok, "keep.sh: its permissions go from 0600 to 0755")
# round 8: the words of each place's line
lines = []
for ln in words.splitlines():
    mm = re.match(r"\s+([a-zA-Z ]+): (/\S+)(?: \((.*)\))?$", ln)
    if mm and mm.group(2).startswith(D + "/"):
        lines.append((mm.group(1), os.path.relpath(mm.group(2), D), mm.group(3) or "", ln.strip()))
ren = [ln for how, p, t, ln in lines if "README-old.md" in ln]
ren_ok = (ren == ["moved back: %s/readme.md (from %s/README-old.md)" % (D, D)]
          and not any(how == "moved away" for how, p, t, ln in lines))
print("lines naming README-old.md: %s" % ren)
logl = [ln for how, p, t, ln in lines if p == "log.txt"]
log_ok = logl == ["already as it was: %s/log.txt (SHA-256 %s; it already holds those bytes)" % (D, before["log.txt"][0][:16])]
print("lines naming log.txt: %s" % logl)
order = [p for how, p, t, ln in lines]
order_ok = order == sorted(order) and "keep.sh" in order and len(order) == len(set(order))
print("the places in the order said: %s" % order)
result("PREVIEW WORDS", ren_ok and log_ok and order_ok,
       "the rename said once (%s), log.txt said to already hold its bytes (%s), the lines in name order, each place once (%s)"
       % ("yes" if ren_ok else "NO", "yes" if log_ok else "NO", "yes" if order_ok else "NO"))

# ---- the go-back as tried
rc, words, err = sk("back", MARK, "--as-tried", tok or "x")
show("sudo sk back %s --as-tried <the promise above>" % MARK, rc, words, err)
time.sleep(1.0)
sk("wait")
after = snap()
nap = re.findall(r"NOT AS PREVIEWED: (.*)$", words + "\n" + err, re.M)
bad = judge("after the go-back", before, after, gone=("README-old.md", "out.txt"))
result("BACK", rc == 0 and not nap and bad == 0,
       "exit %d, %d NOT AS PREVIEWED lines, %d places not as before the wreck (of %d, plus 2 that must be gone)"
       % (rc, len(nap), bad, len(before)))
allok = all(ok for _, ok in results)
result("ALL", allok, "%d of %d steps as said" % (sum(1 for _, ok in results if ok), len(results)))
sys.exit(0 if allok else 1)
