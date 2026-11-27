#!/usr/bin/env python3
# Run 7 (round 11, lane 784-2): probe-held.py (run 6) with two changes, for the two cases run 6 did not meet:
#   line A truncates log.txt ONLY, so after `sudo sk undo A` exactly 1 file holds its bytes (the reply's singular
#   "...; 1 file already held those bytes."), and line C also chgrps log.txt to other, so that held file's GROUP (not its
#   permissions) changed: its preview line and its owner after are judged.  conf.txt is no longer truncated (only chmod 600
#   in line B: "its bytes do not change").  Everything else as run 6.
# The run 6 header, kept:
# On the VM, as root, ScriptKitty just installed from the branch (round 9, lane 823-1): the round 8 words on a
# real Linux, each judged by SHA-256, permissions and owner against before.
#   (1) the go-back's reply counts a file that already held its bytes apart ("Put back N files ...; M files already held
#       those bytes") after `sudo sk undo` already put it back, as many as the preview's "already holds those bytes" lines;
#   (2) a held file whose permissions changed: "settings put back: P (SHA-256 ...; it already holds those bytes, its
#       permissions go from 0600 to 0644)" in the preview, and its mode after;
#   (3) row 13's Linux cases not yet shown on a real machine: an owner change to another user and a group change (made by
#       root: dev cannot give a file away), a folder's own settings line, a file moved away and back with a chmod between.
# The world: /home/dev/held owned by dev.  `sudo sk mark` -> mN, every place's SHA-256, permissions and owner taken.
#   line A, as dev (setsid): log.txt and conf.txt truncated.   `sudo sk undo A`: both hold their bytes again.
#   line B, as dev (setsid, one python process, the "agent"): notes.txt deleted, data.csv written in place, conf.txt chmod
#     600, mv.txt renamed mv2.txt, chmod 600, renamed back, folder F chmod 700, src/ removed, out.txt made.
#   line C, as root (setsid): own.txt chown other:other, grp.txt chgrp other.
#   `sudo sk back mN --dry-run` (words, --json; writes nothing), then `sudo sk back mN --as-tried P`.
# Prints one RESULT line per step and RESULT ALL; exits 0 only when every step is as said.
import grp, hashlib, json, os, pwd, re, shutil, stat, subprocess, sys, time

D = "/home/dev/held"
SUDO = ["sudo", "-n"]
results = []


def result(name, ok, detail=""):
    results.append((name, ok))
    print("RESULT %s: %s%s" % (name, "PASS" if ok else "FAIL", (" (" + detail + ")") if detail else ""))


def run(argv, user=None):
    if user:
        argv = ["runuser", "-u", user, "--"] + argv
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=dict(os.environ, TERM="dumb", COLUMNS="160"))
    return r.returncode, r.stdout, r.stderr


def sk(*a):
    return run(SUDO + ["sk"] + list(a))


def show(title, rc, out, err=""):
    print("---- %s (rc %d)" % (title, rc))
    if out.strip():
        print(out.rstrip())
    if err.strip():
        print("stderr: " + err.rstrip())


def owner(st):
    try:
        u = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        u = str(st.st_uid)
    try:
        g = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        g = str(st.st_gid)
    return "%d:%d(%s:%s)" % (st.st_uid, st.st_gid, u, g)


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
            out[os.path.relpath(p, D)] = (h, "%04o" % stat.S_IMODE(st.st_mode), owner(st))
    return out


def fmt(v):
    return ("%s %s %s" % (v[0][:16], v[1], v[2])) if v else "NOTHING"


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
        print("%-5s %-14s before: %-40s now: %s" % ("OK" if ok else "WRONG", p, fmt(w), fmt(n)))
    for p in gone:
        ok = p not in now
        bad += 0 if ok else 1
        print("%-5s %-14s (made by the agent) now: %s" % ("OK" if ok else "WRONG", p, "gone" if ok else "STILL THERE"))
    for p in sorted(set(now) - set(want) - set(gone)):
        bad += 1
        print("WRONG %-14s not there before the wreck, there now" % p)
    return bad


def diary(since_id, title):
    """The service's own lines for this folder, as `sudo sk --json list --all` and `sudo sk --json show N` give them
    (the store itself is covered on the disk; its diary is read through the service): every line numbered after
    since_id that names a place in this folder, entry by entry (n, op, path, to)."""
    print("---- %s: the service's lines for %s numbered after %d (sk --json list --all, sk --json show N)" % (title, D, since_id))
    rc, raw, err = sk("--json", "list", "--all", "-n", "200")
    lst = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
    last = since_id
    for g in sorted(lst.get("groups") or [], key=lambda g: g.get("id", 0)):
        last = max(last, g.get("id", 0))
        if g.get("id", 0) <= since_id or not any(str(x).startswith(D) for x in g.get("paths") or []):
            continue
        rc, raw, err = sk("--json", "show", str(g["id"]))
        r = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
        print("  line %s: %s" % (g["id"], json.dumps({k: g.get(k) for k in ("counts", "undone") if k in g}, sort_keys=True)))
        for e in r.get("entries") or []:
            print("    " + json.dumps({k: v for k, v in e.items() if k != "t"}, sort_keys=True))
    return last


print("probe sha256 %s" % hashlib.sha256(open(__file__, "rb").read()).hexdigest())
dev = pwd.getpwnam("dev")
if subprocess.run(["id", "other"], capture_output=True).returncode != 0:
    subprocess.run(["useradd", "-M", "-s", "/usr/sbin/nologin", "other"], check=True)
oth = pwd.getpwnam("other")
print("users: dev %d:%d, other %d:%d (made for this run, removed after)" % (dev.pw_uid, dev.pw_gid, oth.pw_uid, oth.pw_gid))

# ---- the world and the bookmark
shutil.rmtree(D, ignore_errors=True)
os.makedirs(D + "/F")
os.makedirs(D + "/src")
for d in (D, D + "/F", D + "/src"):
    os.chown(d, dev.pw_uid, dev.pw_gid)
    os.chmod(d, 0o755)
wr(D + "/log.txt", b"".join(b"line %05d of the log\n" % i for i in range(500)))
wr(D + "/conf.txt", os.urandom(6000))
wr(D + "/notes.txt", os.urandom(2000))
wr(D + "/data.csv", b"".join(b"%d,%d,%s\n" % (i, i * i, os.urandom(8).hex().encode()) for i in range(2000)))
wr(D + "/own.txt", os.urandom(900))
wr(D + "/grp.txt", os.urandom(800))
wr(D + "/mv.txt", os.urandom(700))
wr(D + "/F/inner.txt", os.urandom(600))
wr(D + "/src/a.py", os.urandom(1500))
time.sleep(1.5)
# The go-back below is of the whole disk from the bookmark on (as a person's `sk back mN` is).  Run 4 met the VM's
# unattended-upgrades in the middle of its run, went back over its dpkg runs too, and a dpkg started during the
# go-back read the status file while the go-back had moved it away (README).  So: no package manager may be running.
for i in range(600):
    busy = subprocess.run(["pgrep", "-f", r"^(/usr/bin/)?(dpkg|apt-get|apt) |unattended-upgrade$|/usr/bin/unattended-upgrade( |$)"],
                          capture_output=True, text=True).stdout.split()
    if not busy:
        break
    time.sleep(1.0)
print("package manager running before the bookmark: %s (waited %d s)" % ("none" if not busy else busy, i))
if busy:
    result("ALL", False, "a package manager is still running; no bookmark taken, nothing gone back")
    sys.exit(1)
sk("wait")
rc, out, err = sk("mark")
MARK = out.strip().split()[0] if out.strip() else ""
print("bookmark: %s (rc %d) %s" % (MARK, rc, err.strip()))
if not re.match(r"^m\d+$", MARK):
    result("ALL", False, "no bookmark")
    sys.exit(1)
before = snap()
N0 = int(MARK[1:])
print("before the wreck: %d places" % len(before))
for p, v in sorted(before.items()):
    print("  %-14s %s %s %s" % (p, v[0], v[1], v[2]))
time.sleep(1.0)

# ---- line A, as dev; then `sudo sk undo A`
LINE_A = r'''
D = "/home/dev/held"
for n in ("log.txt",):
    with open(D + "/" + n, "r+b") as f:
        f.truncate(0)
'''
print("line A at %s: as dev, log.txt truncated (only)" % time.strftime("%H:%M:%S"))
subprocess.run(["setsid", "runuser", "-u", "dev", "--", "python3", "-c", LINE_A], check=True)
time.sleep(5.0)
sk("wait")
rc, raw, err = sk("--json", "list")
lst = json.loads(raw.strip().splitlines()[0]) if raw.strip() else {}
la = [g for g in (lst.get("groups") or []) if set(g.get("paths") or []) == {D + "/log.txt"}
      and g.get("t0", 0) >= time.time() - 120]
print("line A: %s" % (("%s, counts %s" % (la[-1].get("id"), la[-1].get("counts"))) if la else "NOT FOUND"))
if not la:
    result("ALL", False, "no line for line A")
    sys.exit(1)
A = la[-1]["id"]
rc, out, err = sk("undo", str(A))
show("sudo sk undo %s" % A, rc, out, err)
time.sleep(1.0)
sk("wait")
un = snap()
undo_ok = rc == 0 and un == before
print("after undo %s: %s" % (A, "every place as before the wreck (log.txt %s, conf.txt %s)" % (fmt(un.get("log.txt")), fmt(un.get("conf.txt")))
                              if undo_ok else "NOT as before: %s" % {p: (fmt(before.get(p)), fmt(un.get(p))) for p in set(before) | set(un) if before.get(p) != un.get(p)}))
result("UNDO A", undo_ok, "log.txt holds its bytes from before line A again")
time.sleep(1.0)

# ---- line B, as dev (the agent); line C, as root
LINE_B = r'''
import os, shutil
D = "/home/dev/held"
os.unlink(D + "/notes.txt")
with open(D + "/data.csv", "r+b") as f:
    f.seek(1000)
    f.write(b"THE AGENT WROTE HERE " * 40)
os.chmod(D + "/conf.txt", 0o600)
os.rename(D + "/mv.txt", D + "/mv2.txt")
os.chmod(D + "/mv2.txt", 0o600)
os.rename(D + "/mv2.txt", D + "/mv.txt")
os.chmod(D + "/F", 0o700)
shutil.rmtree(D + "/src")
with open(D + "/out.txt", "w") as f:
    f.write("made by the agent\n")
'''
print("line B at %s: as dev, one python process: notes.txt deleted, data.csv written in place, conf.txt chmod 600, mv.txt "
      "renamed away, chmod 600, renamed back, F chmod 700, src/ removed, out.txt made" % time.strftime("%H:%M:%S"))
subprocess.run(["setsid", "runuser", "-u", "dev", "--", "python3", "-c", LINE_B], check=True)
time.sleep(5.0)
LINE_C = r'''
import os, pwd
D = "/home/dev/held"
o, d = pwd.getpwnam("other"), pwd.getpwnam("dev")
os.chown(D + "/own.txt", o.pw_uid, o.pw_gid)
os.chown(D + "/grp.txt", -1, o.pw_gid)
os.chown(D + "/log.txt", -1, o.pw_gid)
'''
print("line C at %s: as root, own.txt chown other:other, grp.txt and log.txt chgrp other" % time.strftime("%H:%M:%S"))
subprocess.run(["setsid", "python3", "-c", LINE_C], check=True)
time.sleep(1.5)
sk("wait")
wrecked = snap()
print("after the wreck: %d places" % len(wrecked))
for p, v in sorted(wrecked.items()):
    print("  %-14s %s%s" % (p, fmt(v), "" if before.get(p) == v else "   (before: %s)" % fmt(before.get(p))))
rc, out, err = sk("list")
show("sudo sk list", rc, out, err)
N1 = diary(N0, "the wreck and the undo")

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
    print("  plan: %s" % json.dumps({k: (v[:16] if k == "sha256" and isinstance(v, str) else v) for k, v in x.items()}, sort_keys=True))
result("PREVIEW", rc == 0 and rc2 == 0 and pre == mid and bool(tok),
       "wrote nothing (%d places the same before and after the two previews), a promise of %d chars" % (len(pre), len(tok or "")))
lines = [ln.strip() for ln in words.splitlines()]


def said(prefix, rel, *parts):
    """The preview line for D/rel that starts with prefix and holds every part."""
    hit = [ln for ln in lines if ln.startswith(prefix + ": " + D + "/" + rel + " ") or ln == prefix + ": " + D + "/" + rel]
    ok = len(hit) == 1 and all(p in hit[0] for p in parts)
    return ok, hit


ok_log, h_log = said("settings put back", "log.txt", "SHA-256 %s; it already holds those bytes, its owner and group go from "
                     "dev:other to dev:dev" % before["log.txt"][0][:16])
ok_conf, h_conf = said("settings put back", "conf.txt", "SHA-256 %s; its bytes do not change, its permissions go from 0600 to 0644"
                       % before["conf.txt"][0][:16])
ok_own, h_own = said("settings put back", "own.txt", "SHA-256 %s; its bytes do not change" % before["own.txt"][0][:16],
                     "its owner and group go from other:other to dev:dev")
ok_grp, h_grp = said("settings put back", "grp.txt", "SHA-256 %s; its bytes do not change" % before["grp.txt"][0][:16],
                     "its owner and group go from dev:other to dev:dev")
ok_F, h_F = said("settings put back", "F", "its permissions go from 0700 to 0755")
ok_mv, h_mv = said("settings put back", "mv.txt", "SHA-256 %s; its bytes do not change, its permissions go from 0600 to 0644"
                   % before["mv.txt"][0][:16])
for nm, h in (("log.txt", h_log), ("conf.txt", h_conf), ("own.txt", h_own), ("grp.txt", h_grp), ("F", h_F), ("mv.txt", h_mv)):
    print("preview line for %-8s %s" % (nm + ":", h if h else "NONE"))
holds_n = sum(1 for ln in lines if "it already holds those bytes" in ln)
putback_n = sum(1 for ln in lines if ln.startswith("put back: "))
print("preview: %d lines say \"it already holds those bytes\", %d say \"put back:\"" % (holds_n, putback_n))

# ---- the go-back as tried (only with the preview's promise: without one the go-back is not this preview's)
if not tok or not mid == pre:
    result("ALL", False, "the preview gave no promise or changed something; the go-back was not run")
    sys.exit(1)
rc, reply, err = sk("back", MARK, "--as-tried", tok)
show("sudo sk back %s --as-tried <the promise above>" % MARK, rc, reply, err)
time.sleep(1.0)
sk("wait")
after = snap()
nap = re.findall(r"NOT AS PREVIEWED: (.*)$", reply + "\n" + err, re.M)
head = next((ln.strip() for ln in reply.splitlines() if ln.strip().startswith("Put back")), "")
mh = re.search(r"^Put back (\d+) files? .*; (1 file|\d+ files) already held those bytes\.$", head)
print("reply head: %r -> put back %s, already held %s" % (head, mh.group(1) if mh else "?", mh.group(2) if mh else "?"))
print("singular: %s" % ("the reply says \"1 file already held those bytes.\"" if head.endswith("; 1 file already held those bytes.") else "NOT met"))
diary(N1, "the go-back")
bad = judge("after the go-back", before, after, gone=("out.txt",))


def state(rel):
    return "before %s | wrecked %s | after %s" % (fmt(before.get(rel)), fmt(wrecked.get(rel)), fmt(after.get(rel)))


result("HELD REPLY", rc == 0 and ok_log and bool(mh) and mh.group(2) == "1 file" and holds_n == 1 and int(mh.group(1)) == putback_n
       and after.get("log.txt") == before["log.txt"] and wrecked["log.txt"][2].startswith("%d:%d" % (dev.pw_uid, oth.pw_gid))
       and wrecked["log.txt"][1] == before["log.txt"][1],
       "reply %r; the preview said %d \"already holds those bytes\" and %d \"put back:\"; log.txt %s"
       % (head, holds_n, putback_n, state("log.txt")))
result("HELD GROUP", ok_log and after.get("log.txt") == before["log.txt"], "log.txt (held, chgrp other) %s" % state("log.txt"))
result("SETTINGS ONLY", ok_conf and after.get("conf.txt") == before["conf.txt"] and wrecked["conf.txt"][1] == "0600",
       "conf.txt %s" % state("conf.txt"))
result("OWNER", ok_own and after.get("own.txt") == before["own.txt"] and wrecked["own.txt"][2].startswith("%d:%d" % (oth.pw_uid, oth.pw_gid)),
       "own.txt %s" % state("own.txt"))
result("GROUP", ok_grp and after.get("grp.txt") == before["grp.txt"] and wrecked["grp.txt"][2].startswith("%d:%d" % (dev.pw_uid, oth.pw_gid)),
       "grp.txt %s" % state("grp.txt"))
result("FOLDER SETTINGS", ok_F and after.get("F") == before["F"] and wrecked["F"][1] == "0700", "F %s" % state("F"))
result("MOVED BACK WITH CHMOD", ok_mv and after.get("mv.txt") == before["mv.txt"] and wrecked["mv.txt"][1] == "0600",
       "mv.txt %s" % state("mv.txt"))
result("BACK", rc == 0 and not nap and bad == 0,
       "exit %d, %d NOT AS PREVIEWED lines, %d places not as before the wreck (of %d, plus out.txt gone)" % (rc, len(nap), bad, len(before)))
allok = all(ok for _, ok in results)
result("ALL", allok, "%d of %d steps as said" % (sum(1 for _, ok in results if ok), len(results)))
shutil.rmtree(D, ignore_errors=True)
subprocess.run(["userdel", "other"])
print("cleaned: %s removed, user other removed" % D)
sys.exit(0 if allok else 1)
