# Keeps a check from leaving processes behind (round 1's skeptic found `python3 -I -c ... cloud.serve()` engines, parent 1, left
# by check-cloud-mac-extra.py). Used by the checks that start the cloud engine as a process of its own. Every process started
# through here is tracked in LIVE and stopped on EVERY way out:
#   - the check ends, or ends on a FAIL/exit: an atexit hook;
#   - an uncaught exception: the interpreter still runs atexit hooks;
#   - SIGTERM / SIGINT / SIGHUP (a `timeout` from pi-suites, Ctrl-C, a closed terminal): a handler stops them, then re-raises the signal;
#   - the check killed outright (SIGKILL, nothing of it can run): the engine asks Linux to kill it when its parent dies
#     (PR_SET_PDEATHSIG), and exits at once if its parent is already gone.
# The checks' stand-ins (the fake API, sockets) are threads of the check's own process and go with it.
# tests/cloud/check-cloud-leftovers-extra.py runs the checks and counts what is left.
import os, sys, subprocess, signal, atexit

LIVE = []

def stop_one(p, grace=10):
    try:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(timeout=grace)
    except Exception:
        pass
    if p in LIVE:
        LIVE.remove(p)

def stop_all():
    while LIVE:
        stop_one(LIVE[-1], grace=5)

def _on_signal(sig, frame):
    try:
        print("FAIL  the check was stopped by signal %d; the processes it started are stopped too" % sig, flush=True)
    finally:
        stop_all()
        signal.signal(sig, signal.SIG_DFL)
        os.kill(os.getpid(), sig)

def install():
    atexit.register(stop_all)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, _on_signal)

_ENGINE = ("import os, sys\n"
           "try:\n"
           "    import ctypes; ctypes.CDLL(None).prctl(1, 9)      # PR_SET_PDEATHSIG, SIGKILL: no check, no engine\n"
           "except Exception:\n"
           "    pass\n"
           "if os.getppid() != %d: sys.exit(1)\n"
           "sys.path.insert(0, %r); import cloud; cloud.%s = True; cloud.serve()")

def start_engine(skd_dir, platform, env, err=subprocess.DEVNULL):
    """`cloud.py serve` as launchd / the scheduled task would run it, on the `platform` path ('MAC' or 'WIN'); tracked."""
    p = subprocess.Popen([sys.executable, "-I", "-c", _ENGINE % (os.getpid(), skd_dir, platform)], env=env, stdout=subprocess.DEVNULL, stderr=err)
    LIVE.append(p)
    return p

def run_tracked(argv, timeout, **kw):
    """subprocess.run(capture_output, text), but the child is in LIVE while it runs, and killed on a timeout."""
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
    LIVE.append(p)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException:
        p.kill(); p.wait()
        raise
    finally:
        if p in LIVE:
            LIVE.remove(p)
    return subprocess.CompletedProcess(argv, p.returncode, out, err)
