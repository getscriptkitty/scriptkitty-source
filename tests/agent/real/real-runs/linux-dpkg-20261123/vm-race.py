#!/usr/bin/env python3
# On the VM, as root (sbx run), ScriptKitty installed, /root/sk-race-test.deb built by vm-facts.sh.  The VM's disk has a
# Proxmox snapshot (w30r11pre) taken before the install, rolled back after this run.  round 11, lane 784-2.
# R1  the race of round 10 run 4, made on purpose: a dpkg loop (install / remove the tiny package, each run holding the
#     locks about 1 s) runs from before a bookmark through a whole-disk go-back to it.  What the preview and the reply
#     say, and the package database after (status size, packages, dpkg --audit).
# R2  the scope questions: with the loop's lines in the diary, the preview of `sk back mN --only /home/dev` (root), and of
#     `sk back mN` as dev (no sudo): how many of their plan rows are under /var/lib/dpkg.
# R3  "take the lock" from outside, as a stand-in: a process waits for and holds /var/lib/dpkg/lock-frontend and lock
#     across a whole-disk go-back while the loop tries to run; the database after.
import fcntl, hashlib, json, os, re, struct, subprocess, sys, threading, time

print("vm-race sha256 %s" % hashlib.sha256(open(__file__, "rb").read()).hexdigest())
DEB = "/root/sk-race-test.deb"


def run(argv, user=None, env=None):
    if user:
        argv = ["runuser", "-u", user, "--"] + argv
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=dict(os.environ, TERM="dumb", COLUMNS="160", **(env or {})))
    return r.returncode, r.stdout, r.stderr


def sk(*a, user=None):
    return run((["sk"] if user else ["sudo", "-n", "sk"]) + list(a), user=user)


def db(title):
    st = os.stat("/var/lib/dpkg/status")
    txt = open("/var/lib/dpkg/status", "rb").read().decode("utf-8", "replace")
    pk = len(re.findall(r"^Package: ", txt, re.M))
    inst = len(re.findall(r"^Status: install ok installed$", txt, re.M))
    rc, out, err = run(["dpkg", "--audit"])
    rc2, out2, err2 = run(["dpkg-query", "-W", "-f", "${Status}\n", "libc6"])
    srt = re.search(r"Package: sk-race-test\n(?:.+\n)*?Status: (.+)", txt)
    print("DB %s: status %d bytes, %d packages (%d 'install ok installed'), libc6: %s, sk-race-test: %s, dpkg --audit rc %d %s"
          % (title, st.st_size, pk, inst, (out2.strip() or err2.strip()), srt.group(1) if srt else "not in status", rc,
             ("(clean)" if not out.strip() and not err.strip() else repr((out + err).strip()[:400]))))
    return st.st_size, pk


class Loop:
    """dpkg -i / dpkg -r of the tiny package, again and again, each its own process, until stopped."""
    def __init__(self, tag):
        self.tag, self.stop, self.runs = tag, False, []
        self.th = threading.Thread(target=self.go, daemon=True)

    def go(self):
        i = 0
        while not self.stop:
            argv = ["dpkg", "-i", DEB] if i % 2 == 0 else ["dpkg", "-r", "sk-race-test"]
            t0 = time.time()
            rc, out, err = run(argv, env={"SKRT_SLEEP": "1"})
            self.runs.append((t0, time.time(), " ".join(argv[:2]), rc, (err.strip().splitlines() or [""])[0][:110]))
            i += 1
            time.sleep(0.2)

    def start(self):
        self.th.start()

    def end(self):
        self.stop = True
        self.th.join()
        ok = sum(1 for r in self.runs if r[3] == 0)
        print("LOOP %s: %d dpkg runs, %d exit 0, %d not" % (self.tag, len(self.runs), ok, len(self.runs) - ok))
        for r in self.runs:
            if r[3] != 0:
                print("  %s-%s %s exit %d: %s" % (time.strftime("%H:%M:%S", time.gmtime(r[0])), time.strftime("%H:%M:%S", time.gmtime(r[1])),
                                                  r[2], r[3], r[4]))
        return self.runs


def mark():
    sk("wait")
    rc, out, err = sk("mark")
    m = out.strip().split()[0] if out.strip() else ""
    print("bookmark %s at %s" % (m, time.strftime("%H:%M:%SZ", time.gmtime())))
    return m


def plan_rows(args, user=None):
    rc, raw, err = sk("--json", "back", *args, "--dry-run", user=user)
    try:
        r = json.loads(raw.strip().splitlines()[0])
    except Exception:
        print("  (no JSON: rc %d %r %r)" % (rc, raw[:300], err[:300]))
        return None, []
    plan = r.get("plan") or []
    return r, plan


def under(plan, pre):
    return [x for x in plan if str(x.get("path", "")).startswith(pre) or str(x.get("from", "") or "").startswith(pre)]


PLACE = re.compile(r"^\s*(put back|taken away|already as it was|settings put back|moved back|folder made again|left as it is|"
                   r"link put back): ")


def words(title, argv, user=None, keep=40):
    rc, out, err = sk(*argv, user=user)
    lines = out.rstrip().splitlines()
    print("---- %s (rc %d, %d lines; %s)" % (title, rc, len(lines), "all" if len(lines) <= keep else
                                             "the first %d and every line that is not a place" % keep))
    for i, ln in enumerate(lines):
        if i < keep or not PLACE.match(ln):
            print("  " + ln)
    if err.strip():
        print("  stderr: " + err.strip()[:1500].replace("\n", "\n  stderr: "))
    return rc, out, err


subprocess.run(["systemctl", "stop", "apt-daily.timer", "apt-daily-upgrade.timer"])
db("at the start")
os.makedirs("/home/dev/r11", exist_ok=True)
os.chown("/home/dev/r11", 1001, 1001)

# ---- R1
print("==== R1: a dpkg loop from before the bookmark through a whole-disk go-back")
L = Loop("R1")
L.start()
time.sleep(3)
M = mark()
with open("/home/dev/r11/a.txt", "w") as f:
    f.write("a file of dev's, made after the bookmark\n")
os.chown("/home/dev/r11/a.txt", 1001, 1001)
time.sleep(20)
db("R1 after 20 s of the loop, before the preview")
r, plan = plan_rows([M])
dp = under(plan, "/var/lib/dpkg/")
print("R1 preview (JSON): %d plan rows, %d under /var/lib/dpkg/; unplanned: %s"
      % (len(plan), len(dp), json.dumps((r or {}).get("unplanned"))[:600]))
rc, out, err = words("R1 sudo sk back %s --dry-run (the loop still running)" % M, ["back", M, "--dry-run"], keep=25)
m = re.search(r"--as-tried (\S+)\s*$", out, re.M)
tok = m.group(1) if m else "x"
print("R1 the preview's promise: %s" % ("given" if m else "NONE (the go-back below runs with --as-tried x, as run 4 did)"))
t0 = time.time()
rc, out, err = words("R1 sudo sk back %s --as-tried ... (the loop still running)" % M, ["back", M, "--as-tried", tok], keep=30)
print("R1 go-back took %.1f s" % (time.time() - t0))
time.sleep(4)
runs = L.end()
during = [x for x in runs if x[1] >= t0 and x[0] <= t0 + 60]
print("R1 dpkg runs overlapping the go-back's start..+60 s: %d" % len(during))
db("R1 after the go-back and the loop's end")

# ---- R2
print("==== R2: which go-backs reach /var/lib/dpkg (the loop's lines in the diary)")
L = Loop("R2")
L.start()
time.sleep(2)
M2 = mark()
with open("/home/dev/r11/b.txt", "w") as f:
    f.write("another file of dev's\n")
os.chown("/home/dev/r11/b.txt", 1001, 1001)
time.sleep(12)
L.end()
sk("wait")
r, plan = plan_rows([M2])
print("R2 root, whole disk `sudo sk back %s --dry-run`: %d plan rows, %d under /var/lib/dpkg/" % (M2, len(plan), len(under(plan, "/var/lib/dpkg/"))))
r, plan = plan_rows([M2, "--only", "/home/dev"])
print("R2 root, `sudo sk back %s --only /home/dev --dry-run`: %d plan rows, %d under /var/lib/dpkg/, rows: %s"
      % (M2, len(plan), len(under(plan, "/var/lib/dpkg/")), [x.get("path") for x in plan][:8]))
r, plan = plan_rows([M2], user="dev")
print("R2 as dev (no sudo), whole disk `sk back %s --dry-run`: %s plan rows, %d under /var/lib/dpkg/; rows: %s; say: %s"
      % (M2, len(plan) if r else "no", len(under(plan, "/var/lib/dpkg/")), [x.get("path") for x in plan][:6], (r or {}).get("say")))
words("R2 as dev `sk back %s --dry-run`" % M2, ["back", M2, "--dry-run"], user="dev", keep=15)
db("R2 (nothing gone back)")

# ---- R3
print("==== R3: the locks held from outside across a whole-disk go-back (a stand-in for the engine taking them)")
L = Loop("R3")
L.start()
time.sleep(2)
M3 = mark()
time.sleep(12)
hold = []
tw = time.time()
for p in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
    fd = os.open(p, os.O_RDWR | os.O_CLOEXEC)
    fcntl.fcntl(fd, fcntl.F_SETLKW, struct.pack("hhqqi", fcntl.F_WRLCK, 0, 0, 0, 0))   # waits for the running dpkg
    hold.append(fd)
print("R3 both locks taken after waiting %.2f s for the running dpkg" % (time.time() - tw))
r, plan = plan_rows([M3])
print("R3 preview: %d plan rows, %d under /var/lib/dpkg/" % (len(plan), len(under(plan, "/var/lib/dpkg/"))))
rc, out, err = words("R3 sudo sk back %s --dry-run (locks held)" % M3, ["back", M3, "--dry-run"], keep=12)
m = re.search(r"--as-tried (\S+)\s*$", out, re.M)
t0 = time.time()
rc, out, err = words("R3 sudo sk back %s --as-tried ... (locks held)" % M3, ["back", M3, "--as-tried", m.group(1) if m else "x"], keep=12)
print("R3 go-back took %.1f s" % (time.time() - t0))
db("R3 after the go-back, locks still held")
time.sleep(3)
for fd in hold:
    os.close(fd)
print("R3 locks let go %.1f s after taking them" % (time.time() - tw))
time.sleep(4)
L.end()
db("R3 after the loop's end")
