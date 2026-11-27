#!/usr/bin/env python3
# On the VM, as root (sbx run), this branch's ScriptKitty installed (vm-install.sh), the lab packages built by
# vm-facts.sh (sk-race-test) and vm-bigdeb.sh (sk-race-big).  The VM's disk has a Proxmox snapshot (w20pkgpre) taken
# before the install, rolled back after this run.  23 Nov 2026: the go-back holds dpkg's locks.
# R1   round 11's R1 again: a dpkg loop of the 1-file package (each run holding the locks about 1 s) from before a
#      bookmark through a whole-disk `sudo sk back mN`.
# R4.k round 11's R4 again, three times: the same with the 4,000-file package.
# R5   the bound: one dpkg run that holds the locks 90 s (postinst sleeps) across a whole-disk go-back: the go-back waits
#      60 s, then goes back over everything except /var/lib/dpkg and /var/lib/apt and says so; then, once the dpkg has
#      finished, the same go-back again (as the reply says to), with the locks free.
# After each: dpkg --audit, dpkg --verify (all packages), apt-get check, with their exit codes, once no dpkg runs.
import hashlib, json, os, re, subprocess, sys, threading, time

print("vm-pkglock sha256 %s" % hashlib.sha256(open(__file__, "rb").read()).hexdigest())


def run(argv, user=None, env=None, timeout=None):
    if user:
        argv = ["runuser", "-u", user, "--"] + argv
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout,
                       env=dict(os.environ, TERM="dumb", COLUMNS="160", **(env or {})))
    return r.returncode, r.stdout, r.stderr


def sk(*a, user=None):
    return run((["sk"] if user else ["sudo", "-n", "sk"]) + list(a), user=user)


def hm(t=None):
    return time.strftime("%H:%M:%S", time.gmtime(t if t is not None else time.time()))


def db(title, full=False):
    st = os.stat("/var/lib/dpkg/status")
    txt = open("/var/lib/dpkg/status", "rb").read().decode("utf-8", "replace")
    pk = len(re.findall(r"^Package: ", txt, re.M))
    inst = len(re.findall(r"^Status: install ok installed$", txt, re.M))
    rc, out, err = run(["dpkg", "--audit"])
    line = ("DB %s: status %d bytes, %d packages (%d 'install ok installed'), dpkg --audit rc %d %s"
            % (title, st.st_size, pk, inst, rc, "(clean)" if not (out + err).strip() else repr((out + err).strip()[:400])))
    res = {"audit": rc, "audit_out": (out + err).strip()}
    if full:
        rc2, out2, err2 = run(["dpkg", "--verify"])
        v = (out2 + err2).strip().splitlines()
        rc3, out3, err3 = run(["apt-get", "check"])
        line += ("; dpkg --verify rc %d, %d lines%s; apt-get check rc %d (%s)"
                 % (rc2, len(v), (" " + repr(v[:6])) if v else "", rc3, (out3 + err3).strip().splitlines()[-1:]))
        res.update(verify=rc2, verify_lines=len(v), check=rc3)
    print(line)
    return res


class Loop:
    """dpkg -i / dpkg -r of one lab package, again and again, each its own process, until stopped."""
    def __init__(self, tag, deb, pkg):
        self.tag, self.deb, self.pkg, self.stop, self.runs = tag, deb, pkg, False, []
        self.th = threading.Thread(target=self.go, daemon=True)

    def go(self):
        i = 0
        while not self.stop:
            argv = ["dpkg", "-i", self.deb] if i % 2 == 0 else ["dpkg", "-r", self.pkg]
            t0 = time.time()
            rc, out, err = run(argv, env={"SKRT_SLEEP": "1"})
            self.runs.append((t0, time.time(), " ".join(argv[:2]), rc, err.strip().replace("\n", " | ")[:300]))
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
                print("  %s-%s %s exit %d: %s" % (hm(r[0]), hm(r[1]), r[2], r[3], r[4]))
        return self.runs


def settle(pkg, deb):
    """Leave the lab package installed and configured, with no dpkg running, before the checks."""
    rc, out, err = run(["dpkg", "--configure", "-a"])
    if rc:
        print("  dpkg --configure -a rc %d %s" % (rc, (out + err).strip()[:300]))


def mark():
    sk("wait")
    rc, out, err = sk("mark")
    m = out.strip().split()[0] if out.strip() else ""
    print("bookmark %s at %s" % (m, hm()))
    return m


PLACE = re.compile(r"^\s*(put back|taken away|already as it was|settings put back|moved back|folder made again|left as it is|"
                   r"link put back|would NOT be put back): ")


def words(title, argv, keep=12):
    t0 = time.time()
    rc, out, err = sk(*argv)
    t1 = time.time()
    lines = out.rstrip().splitlines()
    print("---- %s (rc %d, %s-%s, %.1f s, %d lines; %s)" % (title, rc, hm(t0), hm(t1), t1 - t0, len(lines),
                                                          "all" if len(lines) <= keep else
                                                          "the first %d and every line that is not a place" % keep))
    for i, ln in enumerate(lines):
        if i < keep or not PLACE.match(ln):
            print("  " + ln[:700])
    for ln in err.strip().splitlines()[:40]:
        print("  stderr: " + ln[:700])
    return rc, out, err, t0, t1


def overlapping(runs, t0, t1):
    return ["%s %s-%s exit %d%s" % (x[2], hm(x[0]), hm(x[1]), x[3], (": " + x[4][:120]) if x[3] else "")
            for x in runs if x[1] >= t0 and x[0] <= t1]


RESULTS = []


def race(tag, deb, pkg, before, after):
    print("==== %s: a dpkg loop of %s from before the bookmark through a whole-disk go-back" % (tag, pkg))
    L = Loop(tag, deb, pkg)
    L.start()
    time.sleep(before)
    M = mark()
    time.sleep(after)
    rc, out, err, t0, t1 = words("%s sudo sk back %s --dry-run (the loop running)" % (tag, M), ["back", M, "--dry-run"], keep=4)
    m = re.search(r"--as-tried (\S+)\s*$", out, re.M)
    rc, out, err, t0, t1 = words("%s sudo sk back %s%s (the loop running)" % (tag, M, " --as-tried ..." if m else ""),
                                 ["back", M] + (["--as-tried", m.group(1)] if m else []))
    time.sleep(4)
    runs = L.end()
    print("%s dpkg runs that overlapped the go-back (%s-%s): %s" % (tag, hm(t0), hm(t1), overlapping(runs, t0, t1)))
    settle(pkg, deb)
    r = db("%s after the go-back and the loop's end" % tag, full=True)
    r.update(tag=tag, rc=rc, waited="A package install is running" in err, said_left="package list were left alone" in out
             or "package list was left alone" in out)
    RESULTS.append(r)


subprocess.run(["systemctl", "stop", "apt-daily.timer", "apt-daily-upgrade.timer"])
print("unattended-upgrades / apt running at the start: %r" % run(["pgrep", "-af", "unattended-upgrade|apt-get|dpkg"])[1].strip())
db("at the start", full=True)

race("R1", "/root/sk-race-test.deb", "sk-race-test", 3, 20)
for k in (1, 2, 3):
    race("R4.%d" % k, "/root/sk-race-big.deb", "sk-race-big", 2 + k, 25)

# ---- R5: the bound, with the service's own 60 s
print("==== R5: one dpkg run holding the locks 90 s across a whole-disk go-back (the 60 s bound)")
run(["dpkg", "-r", "sk-race-test"])
M = mark()
rc_i, o_, e_ = run(["dpkg", "-i", "/root/sk-race-big.deb"], env={"SKRT_SLEEP": "0"})   # a change for the go-back to undo
print("R5 sk-race-big installed after the bookmark: rc %d" % rc_i)
sk("wait")
holder = subprocess.Popen(["dpkg", "-i", "/root/sk-race-test.deb"], env=dict(os.environ, SKRT_SLEEP="90"),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
th0 = time.time()
time.sleep(3)
print("R5 the holder: dpkg -i sk-race-test (postinst sleeps 90 s), pid %d, started %s" % (holder.pid, hm(th0)))
rc, out, err, t0, t1 = words("R5 sudo sk back %s (a dpkg holding the locks)" % M, ["back", M], keep=8)
nverify = run(["dpkg", "--verify", "sk-race-big"])
print("R5 right after the go-back, the holder still running (%s): dpkg --verify sk-race-big rc %d, %d lines (%s)"
      % ("yes" if holder.poll() is None else "no", nverify[0], len((nverify[1] + nverify[2]).splitlines()),
         "the package's files were put back, its database entry left alone" if nverify[1].strip() else "no difference"))
hout, herr = holder.communicate()
print("R5 the holder dpkg ended %s, exit %d (%.0f s)" % (hm(), holder.returncode, time.time() - th0))
r5 = db("R5 after the holder ended", full=True)
r5.update(tag="R5", rc=rc, waited="A package install is running" in err, said_left="package list were left alone" in out
          or "package list was left alone" in out, took=t1 - t0)
RESULTS.append(r5)
rc, out, err, t0b, t1b = words("R5 again, as the reply says, once the dpkg finished: sudo sk back %s" % M, ["back", M], keep=8)
r5b = db("R5 after the second go-back", full=True)
r5b.update(tag="R5 again", rc=rc, waited="A package install is running" in err, said_left="left alone" in out)
RESULTS.append(r5b)
rc, out, err = run(["dpkg", "--purge", "sk-race-big", "sk-race-test"])
print("purge the lab packages: rc %d" % rc)
db("at the end", full=True)
print("==== SUMMARY")
for r in RESULTS:
    print("%-9s go-back rc %s; waited and said so: %s; said the package list was left alone: %s; dpkg --audit rc %s%s, "
          "dpkg --verify rc %s (%s lines), apt-get check rc %s"
          % (r["tag"], r["rc"], r["waited"], r["said_left"], r["audit"], "" if not r["audit_out"] else " " + repr(r["audit_out"][:80]),
             r.get("verify"), r.get("verify_lines"), r.get("check")))
# R5's first go-back leaves the package list out on purpose while the files go back: its dpkg --verify lines are the
# measured cost of the fallback (FACTS.md option 3), not a failure; the go-back run again afterwards must be clean.
clean = all(r["audit"] == 0 and not r["audit_out"] and r.get("verify") == 0 and r.get("check") == 0
            for r in RESULTS if r["tag"] != "R5")
print("RESULT: %s (R1, R4.1-3, R5 again; R5's first go-back is the left-out case, counted above)"
      % ("CLEAN after every run" if clean else "NOT CLEAN after every run"))
