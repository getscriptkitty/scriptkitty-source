#!/usr/bin/env python3
"""Linux engine: limits.html line 63 (a program that empties a big file by path waited at most the system's
fs.lease-break-time, 45 s by default, and a file too big to copy in that time was lost).
Now: sysx.LeaseCap raises that limit while the service runs, to what the biggest file under a lease needs at the
copy rate measured here (x MARGIN + EXTRA s), never past the ceiling from the settings (lease_wait_max_seconds) and
never lower than the system's own.  The system's own value is written down (fsync'd) before the first raise, a
clean stop puts it back, a start that finds it written down (crash, kill -9, power cut) puts it back first, and a
value somebody else set while it ran is left as theirs.  The lease is given up the moment the copy is done.
Runs on the Pi, no VM, no root: the limit is a stand-in file (the real one needs root), and the copy against it
is a real copy (sysx.copy_file) slowed to a known rate with the same give-up-in-time test as daemon.lease_broken.
REAL: skd/sysx.py (LeaseCap, copy_file, standing_lease, lease_asked_for), skd/daemon.py and skd/cli.py read as text.
Rows: leasecap_*, with a control (the ceiling held at the stand-in limit: the same copy is given up).
NOT covered: writing the real /proc/sys/fs/lease-break-time (root; checked as text that the service uses it), a
kernel that refuses leases here (printed as a NOT COVERED row, not a quiet skip).
On a tree with no sysx.LeaseCap (main before the fix) every row that needs it prints FAIL, the control included,
and the file runs to its end."""
import errno, json, os, re, signal, sys, tempfile, shutil, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import sysx as X

fails = []
HAS = hasattr(X, "LeaseCap")
MISSING = "this tree has no sysx.LeaseCap"


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="lcap.", dir=os.environ.get("SK_CHECK_DIR"))
PROC, STATE, RATE = W + "/lease-break-time", W + "/lease-break-time.json", W + "/copy-rate"
MB, GB = 1 << 20, 1 << 30
said = []


def fresh(v=45, rate=None):
    for p in (STATE, RATE):
        try:
            os.unlink(p)
        except OSError:
            pass
    with open(PROC, "w") as f:
        f.write("%d\n" % v)
    if rate:
        with open(RATE, "w") as f:
            f.write("%d\n" % rate)


def num(p):
    try:
        with open(p) as f:
            return int(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def cap(**kw):
    kw.setdefault("ceiling", 300)
    return X.LeaseCap(proc=PROC, state=STATE, rate_path=RATE, log=lambda *a: said.append(" ".join(map(str, a))), **kw)


ROWS = [
    "leasecap: the wait asked for is the measured copy time x 1.5 + 5 s (2 GB at 50 MB/s: 67 s), at most the ceiling",
    "leasecap: a lease on a 2 GB file raises the limit from the system's 45 s to 67 s, the 45 s written down first",
    "leasecap: a smaller file after it changes nothing",
    "leasecap: a clean stop puts the system's 45 s back and removes the note",
    "leasecap: a start after a run that did not stop puts the system's 45 s back first and calls 45 s the system's own",
    "leasecap: a value somebody else set while it ran (90 s) is left as theirs at stop",
    "leasecap: never lowers a limit already above what is needed (120 s stays, nothing written down)",
    "leasecap: a file bigger than the ceiling allows gets the ceiling (300 s), not more",
    "leasecap: no limit to read (no such file) raises nothing and writes nothing down",
    "leasecap: a measured copy rate is remembered for the next start",
    "leasecap: with the stand-in limit 2 s, a copy that takes 3 s finishes once the limit is raised for it",
    "leasecap control: the ceiling held at the stand-in 2 s, the same copy is given up (the check can fail)",
]
if not HAS:
    for r in ROWS:
        check(r, False, MISSING)
else:
    fresh(45, rate=50 * MB)
    c = cap()
    check(ROWS[0], c.want(2 * GB) == 67 and c.want(100 * GB) == 300, "2 GB: %s, 100 GB: %s" % (c.want(2 * GB), c.want(100 * GB)))
    c.start()
    c.need(2 * GB)
    st = json.load(open(STATE)) if os.path.exists(STATE) else {}
    check(ROWS[1], num(PROC) == 67 and st.get("was") == 45 and 67 in st.get("sets", []) and c.view()["was"] == 45,
          "limit %s, note %s" % (num(PROC), st))
    c.need(1 * GB)
    check(ROWS[2], num(PROC) == 67, "limit %s" % num(PROC))
    c.stop()
    check(ROWS[3], num(PROC) == 45 and not os.path.exists(STATE), "limit %s, note left: %s" % (num(PROC), os.path.exists(STATE)))

    fresh(45, rate=50 * MB)
    c = cap()
    c.start()
    c.need(2 * GB)
    del c                                              # the run ends without stop(): a crash, kill -9, a power cut
    c2 = cap()
    was = c2.start()
    check(ROWS[4], num(PROC) == 45 and was == 45 and c2.view().get("found_left_raised") == "put back"
          and not os.path.exists(STATE), "limit %s, was %s, view %s" % (num(PROC), was, c2.view()))
    c2.stop()

    fresh(45, rate=50 * MB)
    c = cap()
    c.start()
    c.need(2 * GB)
    with open(PROC, "w") as f:
        f.write("90\n")
    c.stop()
    check(ROWS[5], num(PROC) == 90 and not os.path.exists(STATE), "limit %s" % num(PROC))

    fresh(120, rate=50 * MB)
    c = cap()
    c.start()
    c.need(2 * GB)
    check(ROWS[6], num(PROC) == 120 and not os.path.exists(STATE), "limit %s, note %s" % (num(PROC), os.path.exists(STATE)))
    c.stop()

    fresh(45, rate=50 * MB)
    c = cap()
    c.start()
    c.need(100 * GB)
    check(ROWS[7], num(PROC) == 300, "limit %s" % num(PROC))
    c.stop()

    os.unlink(PROC)
    c = X.LeaseCap(proc=W + "/no-such", state=STATE, rate_path=RATE, ceiling=300)
    c.start()
    check(ROWS[8], c.need(2 * GB) is None and not os.path.exists(STATE))
    c.stop()

    fresh(45)
    c = cap()
    c.saw_copy(64 * MB, 2.0)                           # 32 MB/s measured
    check(ROWS[9], cap().rate is not None and abs(cap().rate - 32 * MB) < MB, "saved %s" % num(RATE))

    def slow_copy(limit_s, rate):
        """A real copy of a 3 MB file at `rate` bytes a second, given up once the limit (read from the stand-in,
        as daemon.lease_broken reads the real one) has passed since the copy was asked for."""
        src, dst = W + "/big", W + "/copy"
        with open(src, "wb") as f:
            f.write(os.urandom(3 * MB))
        a, b = os.open(src, os.O_RDONLY), os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        t0 = time.monotonic()
        until = t0 + limit_s()

        def in_time(off=0):
            lag = off / float(rate) - (time.monotonic() - t0)
            if lag > 0:
                time.sleep(lag)
            if time.monotonic() > until:
                raise OSError(errno.ETIMEDOUT, "the system stopped waiting")
        try:
            X.copy_file(a, b, 3 * MB, in_time)
            in_time(3 * MB)
            return True, time.monotonic() - t0
        except OSError as ex:
            if ex.errno != errno.ETIMEDOUT:
                raise
            return False, time.monotonic() - t0
        finally:
            os.close(a)
            os.close(b)

    fresh(2, rate=MB)                                  # stand-in: the limit is 2 s, the copy rate 1 MB/s
    c = cap(ceiling=60)
    c.start()
    c.need(3 * MB)                                     # wants ceil(3 x 1.5) + 5 = 10 s
    done, took = slow_copy(lambda: num(PROC), MB)
    check(ROWS[10], done and num(PROC) == 10, "limit %s, copied %s in %.1f s" % (num(PROC), done, took))
    c.stop()
    fresh(2, rate=MB)
    c = cap(ceiling=2)
    c.start()
    c.need(3 * MB)
    done, took = slow_copy(lambda: num(PROC), MB)
    check(ROWS[11], not done and num(PROC) == 2, "limit %s, copied %s in %.1f s" % (num(PROC), done, took))
    c.stop()

# The lease is given up the moment the copy is done: a program cutting the file waits as long as the copy, not as
# long as the limit (a real kernel lease on a file of our own; no root needed).
P = W + "/leased"
with open(P, "wb") as f:
    f.write(b"x" * (1 * MB))
SIG = signal.SIGRTMIN + 5
signal.pthread_sigmask(signal.SIG_BLOCK, {SIG})
fd = os.open(P, os.O_RDONLY)
try:
    X.standing_lease(fd, SIG)
    leased = True
except OSError as ex:
    leased = False
    print("NOT COVERED: this kernel or disk refuses a read lease here (%r), so the row that a program waits only as "
          "long as the copy did not run" % (ex,))
if leased:
    pid = os.fork()
    if pid == 0:
        os.close(fd)                                   # the lease is the parent's open, not a copy of it here
        t = time.monotonic()
        try:
            os.truncate(P, 0)
        except OSError:
            os._exit(255)
        os._exit(min(254, int((time.monotonic() - t) * 10)))
    t = time.monotonic()
    while time.monotonic() - t < 5 and not X.lease_asked_for(fd):
        time.sleep(0.01)
    asked = X.lease_asked_for(fd)
    time.sleep(0.6)                                    # the copy
    os.close(fd)
    _, code = os.waitpid(pid, 0)
    ds = os.WEXITSTATUS(code)
    check("leasecap: a program cutting a leased file by path waits as long as the copy (0.6 s), not the whole limit",
          asked and 5 <= ds <= 30, "waited %.1f s, asked %s" % (ds / 10.0, asked))
else:
    os.close(fd)

d = open(R + "/skd/daemon.py").read()
cl = open(R + "/skd/cli.py").read()
body = lambda name: (re.search(r"\ndef %s\(.*?(?=\ndef |\Z)" % name, d, re.S) or re.search("$", "")).group(0)
check("leasecap: the service starts it before the lease thread, from the settings' ceiling",
      "X.LeaseCap(" in body("main") and "lease_wait_max_seconds" in d
      and body("main").find("LCAP.start()") < body("main").find("target=lease_loop") and "LCAP.start()" in body("main"))
check("leasecap: each lease taken asks for the wait its file needs", "LCAP.need(" in body("lease_take"))
check("leasecap: a full copy is timed for the rate", "saw_copy(" in body("make_shadow"))
check("leasecap: a clean stop and Ctrl-C put the system's value back", "lcap_stop()" in body("stop_clean")
      and re.search(r"SIGINT, lambda \*a: \(lcap_stop\(\)", d) is not None)
check("leasecap: sk-reset (wipe) puts a raise left behind back", "LeaseCap(" in body("wipe"))
check("leasecap: sk status gets the limit and says when it is raised", '"lease_wait":' in d and "lease_wait" in cl)

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
