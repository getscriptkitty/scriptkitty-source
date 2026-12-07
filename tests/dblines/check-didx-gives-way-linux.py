#!/usr/bin/env python3
"""Linux engine, the diary index's own thread while a request is being answered.
A real PC, 7 Dec (faadf31): the first sk after a restart took 2.26 and 2.64 s; the gbleft warm-up gave way, but
the diaryidx thread, idle before the request, burned 0.4 s of CPU beside the list thread answering it.
  d1  while a request is being answered (Busy), a sweep over 3,000 kept copies stops after its first 999 looks
  d2  once the request is over, the same sweep looks at all 3,000
  d3  a request that never ends holds a sweep of 2,000 at most about 2 s per give-way (it ends within 6 s)
  d4  CONTROL: with nothing being answered, a sweep of 3,000 ends within 2 s
Runs anywhere Linux, no VM, no root, no disk.  REAL: skd/daemon.py DiaryIndex.sweep, Busy.  STAND-IN: _look (no
stat), S (a fresh State, no diary open), S.fss (one disk record with mnt only).
CONTROL (expected, not yet run): on faadf31 d1 fails (no give-way: all 3,000 looked at while Busy); d2, d3, d4 pass.
"""
import os, sys, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


class FS:
    mnt = "/didx-row"


looks = [0]


def look(fs, o):
    looks[0] += 1
    return (8, 1, 0, looks[0]), True


daemon.DiaryIndex._look = staticmethod(look)
daemon.S = daemon.State()
daemon.S.fss = [FS()]


def index(n):
    x = daemon.DiaryIndex()
    x.refs[FS.mnt] = {"c:%06x" % i: 1 for i in range(n)}
    return x


def sweep_in_thread(x):
    t = threading.Thread(target=lambda: x.sweep(True), daemon=True)
    t.start()
    return t


# d1 / d2
looks[0] = 0
x = index(3000)
with daemon.Busy():
    t = sweep_in_thread(x)
    time.sleep(0.5)
    mid = looks[0]
check("d1 a sweep gives way while a request is answered", mid == 999, "looked at %d of 3000 while Busy" % mid)
t.join(10)
check("d2 the sweep finishes once the request is over", not t.is_alive() and looks[0] == 3000, "%d" % looks[0])

# d3
looks[0] = 0
x = index(2000)
t0 = time.monotonic()
with daemon.Busy():
    t = sweep_in_thread(x)
    t.join(8)
    took = time.monotonic() - t0
check("d3 a request that never ends holds it 2 s per give-way at most", not t.is_alive() and looks[0] == 2000
      and took < 6.0, "%.2f s, %d looks" % (took, looks[0]))

# d4
looks[0] = 0
x = index(3000)
t0 = time.monotonic()
x.sweep(True)
took = time.monotonic() - t0
check("d4 CONTROL with nothing answered a sweep is not held", looks[0] == 3000 and took < 2.0, "%.2f s" % took)

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
