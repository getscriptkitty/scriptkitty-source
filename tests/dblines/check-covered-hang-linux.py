#!/usr/bin/env python3
"""Linux engine, walk-skips: sysx.covered_dirs forks a child to read the folders under mount points.  The daemon
forks with other threads running (events, statesave); a lock one of them held at the fork stays held forever in the
child's copy.  A child that touches such a lock hangs, and the parent must not hang with it (a walk or a
folder-move scan would stop for good).

h1  a child stuck on a lock held by another thread at the fork: covered_dirs answers {} within COVERED_WAIT plus 3 s
h2  the stuck child is killed and reaped: no child of this process is left, not even a zombie
h3  for COVERED_BACKOFF after a hang, covered_dirs answers {} at once, with no new child
h4  after the backoff, with no hook, covered_dirs runs a child again and answers within COVERED_WAIT (a dict; {} when
    no namespace can be made here)

Runs anywhere, no root, no VM: the hook hangs the child before it asks for a namespace.
REAL: skd/sysx.py covered_dirs.  STAND-IN: the stuck lock (a threading.Lock held by a helper thread over the fork,
taken by the hook that runs first in the child).
CONTROL: on 13a5ddd h1 never ends (the parent reads the pipe with no time limit); the run's own time limit fails it.
"""
import os, sys, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def children_left():
    try:
        pid, _ = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
        return False
    return True                                  # a live child (pid 0) or one just reaped here


if not hasattr(X, "COVERED_WAIT"):
    check("h1_stuck_child_bounded: covered_dirs has a time limit on its child", False,
          "no COVERED_WAIT: the parent reads the child's pipe with no limit")
    print("%d ok, %d FAIL" % (NOK[0], len(fails)))
    sys.exit(1)

X.COVERED_WAIT = 1.0
X._covered_stuck_until = 0.0
held = threading.Lock()
taken, release = threading.Event(), threading.Event()


def holder():
    with held:
        taken.set()
        release.wait()


t = threading.Thread(target=holder, daemon=True)
t.start()
taken.wait()
X._covered_child_hook = lambda: held.acquire()   # the child's copy of the lock is held for good
try:
    t0 = time.monotonic()
    got = X.covered_dirs(["/mnt/nothing-here-a", "/mnt/nothing-here-b"])
    took = time.monotonic() - t0
finally:
    release.set()
    t.join()
check("h1_stuck_child_bounded: a child stuck on a lock held at the fork, covered_dirs answers {} in time",
      got == {} and took < X.COVERED_WAIT + 3, "answer %r in %.2f s (limit %.1f s)" % (got, took, X.COVERED_WAIT))
check("h2_child_reaped: the stuck child is killed and reaped, none left", not children_left())

t0 = time.monotonic()
got3 = X.covered_dirs(["/mnt/nothing-here-a"])
took3 = time.monotonic() - t0
check("h3_backoff: right after a hang covered_dirs answers {} at once, with no new child",
      got3 == {} and took3 < 0.2 and not children_left(), "answer %r in %.3f s" % (got3, took3))

X._covered_child_hook = None
X._covered_stuck_until = 0.0
t0 = time.monotonic()
got4 = X.covered_dirs(["/mnt/nothing-here-a"])
took4 = time.monotonic() - t0
check("h4_runs_again: after the backoff a child runs and answers in time",
      isinstance(got4, dict) and took4 < X.COVERED_WAIT and not children_left(), "answer %r in %.2f s" % (got4, took4))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
