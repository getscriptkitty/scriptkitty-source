# Do the checks that start a helper process (the cloud engine: tests/cloud/check-cloud-mac-extra.py, check-cloud-win-extra.py; the stand-in
# engine and headless Chromium: ui/dev/room_smoke.py, tests/win/check-win-room-cloud.py) leave one behind? (round 1's skeptic found `python3 -I -c ... cloud.serve()` engines, parent 1, after the Mac one ran.) Real: the check is run as a real child process from a COPY of the tree under a path of its
# own, so every process whose command line holds that path was started by that run and nobody else's; they are counted after
# the run ends. Four ways out are tried: it ends normally, it dies on an exception half way (the copy gets one `raise` put
# in), it is sent SIGTERM (what `timeout` does to it), it is sent SIGKILL. Plus: run without its work-dir argument it says
# how to use it instead of an IndexError.
# Usage: python3 check-cloud-leftovers-extra.py [TREE]   (TREE: a tree holding skd/ ui/ tests/cloud/; default: the one this file is in)
# The control is this same test run on the tree before the fix: `git archive <parent> | tar -x -C DIR` and pass DIR.
import sys, os, shutil, subprocess, tempfile, time, signal
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.abspath(os.path.join(HERE, "..", ".."))
# (tag, script, takes a work-dir argument, the line a `raise` is put in before (or None), what must be running before a signal is sent, folders it reads)
ENGINE_DIRS = ("skd", "ui", "tests/cloud", "packaging", "tools")       # packaging/bundle.sh tars install.sh skd ui packaging tools
BROWSER_DIRS = ("skd", "ui", "tests/win", "tests/cloud", "fixtures", "tools")
CHECKS = [("mac", "tests/cloud/check-cloud-mac-extra.py", True, 'code, st = run_cli("status")', ("cloud.serve",), ENGINE_DIRS),
          ("win", "tests/cloud/check-cloud-win-extra.py", True, 'code, st = sk("status")', ("cloud.serve",), ENGINE_DIRS),
          ("room-smoke", "ui/dev/room_smoke.py", False, None, ("fake_engine", "--headless"), BROWSER_DIRS),
          ("win-room-cloud", "tests/win/check-win-room-cloud.py", False, None, ("fake_engine", "--headless"), BROWSER_DIRS)]
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, "" if cond else extra), flush=True)

def git_dir():          # the check reads one old commit of mac.py with git; a copy has no .git, so point it at the real one
    r = subprocess.run(["git", "-C", HERE, "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""
GD = git_dir()

def procs_with(marker):  # (pid, ppid, cmdline) of every process whose command line holds the marker; this test's own pid left out
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == os.getpid():
            continue
        try:
            cmd = open("/proc/%s/cmdline" % d, "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
            if marker in cmd:
                ppid = int(open("/proc/%s/stat" % d).read().rsplit(")", 1)[1].split()[1])
                out.append((int(d), ppid, cmd))
        except (OSError, ValueError, IndexError):
            pass
    return out

def leftovers(marker, wait=4.0):   # give a process that was just told to stop a moment to go, then count
    end = time.time() + wait
    while True:
        l = procs_with(marker)
        if not l or time.time() > end:
            return l
        time.sleep(0.2)

def copy_tree(top, check, anchor, dirs, inject=False):
    root = os.path.join(top, "tree"); os.makedirs(root)
    for sub in dirs:
        if os.path.isdir(os.path.join(TREE, sub)):
            shutil.copytree(os.path.join(TREE, sub), os.path.join(root, sub), ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.out"))
    shutil.copy(os.path.join(TREE, "install.sh"), root)
    if inject:
        f = os.path.join(root, check); s = open(f).read()
        assert s.count(anchor) == 1, "%s no longer has the line this test cuts in at" % check
        open(f, "w").write(s.replace(anchor, "raise RuntimeError('put in by the leftovers test')\n" + anchor))
    return root

def start(root, check, work, top, extra=None):
    env = dict(os.environ, GIT_DIR=GD) if GD else dict(os.environ)
    env.pop("SK_CHECK_ROOT", None)
    env.update(extra or {})
    os.makedirs(os.path.join(top, "tmp"), exist_ok=True)
    env["TMPDIR"] = os.path.join(top, "tmp")           # the temp folders the run makes (and Chromium's profile in them) carry the run's own path too
    log = open(os.path.join(top, "run.log"), "w")      # a file, not a pipe: a helper left behind would hold a pipe open and hang this test
    return subprocess.Popen([sys.executable, os.path.join(root, check)] + ([work] if work else []), env=env, cwd=top,
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, text=True)

def reap(marker):
    for pid, _, _ in procs_with(marker):          # only what carries this run's own path
        try: os.kill(pid, signal.SIGKILL)
        except OSError: pass

def scenario(check, anchor, dirs, wantsarg, ready, how, extra=None):
    top = tempfile.mkdtemp(prefix="skleft-")
    try:
        root = copy_tree(top, check, anchor, dirs, inject=(how == "raise"))
        work = os.path.join(top, "work") if wantsarg else None
        p = start(root, check, work, top, extra)
        up = False
        if how in ("term", "kill", "timeout"):
            end = time.time() + (180 if extra is None else 600)
            while time.time() < end and p.poll() is None:
                cmds = [c for _, _, c in procs_with(top)]
                if all(any(all(x in c for x in w.split("&")) for c in cmds) for w in ready):     # "a&b": both in one command line
                    up = True; break
                time.sleep(0.1)
            if up:
                time.sleep(0.5)
            if p.poll() is None and how != "timeout":
                p.send_signal(signal.SIGTERM if how == "term" else signal.SIGKILL)     # the check's own pid only, as a stray kill would
        try:
            p.wait(timeout=600)
        except subprocess.TimeoutExpired:
            p.kill(); p.wait()
        out = open(os.path.join(top, "run.log"), errors="replace").read()
        left = leftovers(top, wait=8.0)
        info = "; ".join("pid %d ppid %d %s" % (a, b, c[:60]) for a, b, c in left)
        reap(top)
        return p.returncode, out, left, info, up
    finally:
        shutil.rmtree(top, ignore_errors=True)

for tag, check, wantsarg, anchor, ready, dirs in CHECKS:
    if not os.path.exists(os.path.join(TREE, check)):
        continue
    rc, out, left, info, _ = scenario(check, anchor, dirs, wantsarg, ready, "normal")
    chk("%s: it runs to the end (exit 0, no FAIL line) and leaves 0 processes of its own tree behind" % tag, rc == 0 and not [l for l in out.splitlines() if l.startswith("FAIL")] and not left, "rc %s, %d left (%s); last: %s" % (rc, len(left), info, out.strip().splitlines()[-1:]))
    if anchor:
        rc, out, left, info, _ = scenario(check, anchor, dirs, wantsarg, ready, "raise")
        chk("%s: it dies on an exception half way (engine up): exit 1 and 0 processes of its tree left" % tag, rc == 1 and "RuntimeError" in out and not left, "rc %s, %d left (%s)" % (rc, len(left), info))
    rc, out, left, info, up = scenario(check, anchor, dirs, wantsarg, ready, "term")
    chk("%s: it is sent SIGTERM while its helpers run (a `timeout`): 0 processes of its tree left" % tag, up and not left, "helpers seen up: %s; %d left (%s)" % (up, len(left), info))
    rc, out, left, info, up = scenario(check, anchor, dirs, wantsarg, ready, "kill")
    chk("%s: it is sent SIGKILL while its helpers run (nothing in it can run): 0 processes of its tree left" % tag, up and not left, "helpers seen up: %s; %d left (%s)" % (up, len(left), info))
    if wantsarg:
        r = subprocess.run([sys.executable, os.path.join(TREE, check)], capture_output=True, text=True, timeout=60)
        chk("%s: run without its work-dir argument it says how to use it (exit 2, 'usage', no Traceback)" % tag, r.returncode == 2 and "usage" in r.stderr and "Traceback" not in r.stderr + r.stdout, "rc %s: %s" % (r.returncode, (r.stderr + r.stdout)[-150:]))
# check-win-room-cloud.py runs a control: ITSELF on the old ui/ (git archive), as a child (--old). That old tree has no leash, so its
# stand-in engine would outlive the control run if the run were timed out or this check stopped or killed. SK_ROOMCLOUD_OLD_HOLD
# holds the control run once its old engine is up, so each way out below is met with that engine running.
OLDRUN = "tests/win/check-win-room-cloud.py"
if os.path.exists(os.path.join(TREE, OLDRUN)):
    hold = {"SK_ROOMCLOUD_OLD_HOLD": "1"}
    old_up = ("sk-oldroom-&fake_engine.py",)
    rc, out, left, info, up = scenario(OLDRUN, None, BROWSER_DIRS, False, old_up, "timeout", dict(hold, SK_ROOMCLOUD_OLD_TIMEOUT="30"))
    chk("win-room-cloud: its control run is timed out with the old engine up: it says so, and 0 processes of its tree left", up and "did not end in" in out and not left, "old engine seen up: %s; %d left (%s); last: %s" % (up, len(left), info, out.strip().splitlines()[-1:]))
    for how in ("term", "kill"):
        rc, out, left, info, up = scenario(OLDRUN, None, BROWSER_DIRS, False, old_up, how, hold)
        chk("win-room-cloud: it is sent %s while its control run's old engine runs: 0 processes of its tree left" % ("SIGTERM" if how == "term" else "SIGKILL"), up and not left, "old engine seen up: %s; %d left (%s)" % (up, len(left), info))
print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
