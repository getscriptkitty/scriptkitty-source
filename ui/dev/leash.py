"""Keeps the dev/check helpers' child processes (the stand-in engine, headless Chromium) from outliving the check that started them.

`popen(...)` is subprocess.Popen, but the child is tracked, and stopped on EVERY way out of the parent: it ends; an uncaught
exception (atexit still runs); SIGTERM / SIGINT / SIGHUP (a `timeout` from tests/pi-suites.sh, Ctrl-C, a closed terminal: a
handler stops the children, then re-raises the signal); the parent killed outright (SIGKILL: the child asks Linux to kill it when
its parent dies, PR_SET_PDEATHSIG). The first popen() installs the handlers (and only if the program has none of its own).
Why: round 1's skeptic found stand-in engines left behind, parent 1; a 10-day-old fake_engine.py was still running.
"""
import atexit
import os
import signal
import subprocess
import sys

LIVE = []
_installed = False
try:
    import ctypes
    _prctl = ctypes.CDLL(None, use_errno=True).prctl
except Exception:        # not Linux: the other ways out still work
    _prctl = None


def _die_with_parent():
    if _prctl:
        _prctl(1, signal.SIGKILL)      # PR_SET_PDEATHSIG


def stop(p, grace=5):
    try:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=grace)
    except Exception:
        pass
    if p in LIVE:
        LIVE.remove(p)


def stop_all():
    while LIVE:
        stop(LIVE[-1])


def _on_signal(sig, frame):
    try:
        stop_all()
    finally:
        signal.signal(sig, signal.SIG_DFL)
        os.kill(os.getpid(), sig)


def _install():
    global _installed
    if _installed:
        return
    _installed = True
    atexit.register(stop_all)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            if signal.getsignal(s) in (signal.SIG_DFL, None):      # never take over a handler the program set itself
                signal.signal(s, _on_signal)
        except ValueError:                                         # not the main thread
            pass


def popen(argv, **kw):
    _install()
    if _prctl and "preexec_fn" not in kw:
        kw["preexec_fn"] = _die_with_parent
    p = subprocess.Popen(argv, **kw)
    LIVE.append(p)
    return p
