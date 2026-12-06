#!/usr/bin/env python3
"""Linux engine, start memory: the service writes one log line at each step of its start, with its memory now and
highest so far, and its cgroup's now and peak, so a restart's peak can be put on the step that made it.

m1  mem_now reads this process's memory: now above 0, highest at least now
m2  each mem_phase call writes one line in the agreed shape, with the time since the first call
m3  around 96 MB taken and touched: the line after shows a highest at least 80 MB over the line before's now,
    and the line after that shows a highest no lower
m4  mem_phase never raises: with the reading broken it gives back four Nones and the start goes on
m5  main calls mem_phase at its eight steps, in order, each after the step it names
m6  the diary index says once, when its first read is done, how many lines it read and how many hold a copy

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py mem_now, mem_phase, main and DiaryIndex.loop (their source,
for m5 and m6).  STAND-IN: daemon.log, replaced by a list so the lines can be read back.
CONTROL: on 0a28639 there is no mem_phase and every row fails.
"""
import inspect, os, re, sys

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


if not hasattr(daemon, "mem_phase") or not hasattr(daemon, "mem_now"):
    check("m1_reads: the service has mem_now and mem_phase", False, "neither is there")
    print("check-start-mem-linux: %d FAIL" % len(fails))
    sys.exit(1)

LINES = []
daemon.log = lambda *a: LINES.append(" ".join(str(x) for x in a))
SHAPE = re.compile(r"^start memory: (.+) at ([0-9.]+) s: process ([0-9]+|-) MB \(highest ([0-9]+|-)\), "
                   r"cgroup ([0-9]+|-) MB \(peak ([0-9]+|-)\)$")

# m1
rss, hwm, cur, peak = daemon.mem_now()
check("m1_reads: process memory now above 0 and highest at least now",
      isinstance(rss, int) and isinstance(hwm, int) and rss > 0 and hwm >= rss, "now %r, highest %r" % (rss, hwm))

# m2, m3
a = daemon.mem_phase("before")
b_buf = bytearray(96 << 20)
for i in range(0, len(b_buf), 4096):
    b_buf[i] = 1
b = daemon.mem_phase("taken")
del b_buf
c = daemon.mem_phase("let go")
got = [SHAPE.match(l) for l in LINES]
check("m2_shape: three lines, each in the agreed shape, names in order",
      len(LINES) == 3 and all(got) and [m.group(1) for m in got] == ["before", "taken", "let go"], repr(LINES))
check("m3_highest: the highest after 96 MB is at least 80 MB over the now before, and drops at most 2 MB or 1% on re-read",
      None not in (a[0], b[1], c[1]) and b[1] - a[0] >= 80 and c[1] >= b[1] - max(2, b[1] // 100),
      "before now %r, after highest %r, then highest %r" % (a[0], b[1], c[1]))

# m4
real = daemon.mem_now
def broken():
    raise RuntimeError("cannot read")
daemon.mem_now = broken
try:
    r = daemon.mem_phase("broken")
    check("m4_never_raises: a broken read gives back four Nones", r == (None, None, None, None), repr(r))
except Exception as e:
    check("m4_never_raises", False, "%s: %s" % (type(e).__name__, e))
finally:
    daemon.mem_now = real

# m5
STEPS = [("begun", "sys.setswitchinterval("), ("rules built", "build_policy()"), ("disks taken up", "sync_mounts()"),
         ("startup walk done", "drain()"), ("time not running written down", "gap_pass()"),
         ("old state let go", "malloc_trim(0)"), ("helpers started", "adapters.start("),
         ("what exists written down", "save_state(wait=True)")]
src = inspect.getsource(daemon.main)
names = re.findall(r'mem_phase\("([^"]+)"\)', src)
check("m5_steps_named: main names the eight steps in order", names == [n for n, _ in STEPS], repr(names))
bad = [n for n, anchor in STEPS
       if src.find(anchor) < 0 or src.find('mem_phase("%s")' % n) < 0 or src.find(anchor) > src.find('mem_phase("%s")' % n)]
check("m5_after_steps: each line comes after the step it names", not bad, "out of place: %r" % bad)

# m6
lsrc = inspect.getsource(daemon.DiaryIndex.loop)
check("m6_diary_once: the diary index says once, after its first full read",
      lsrc.count("mem_phase(") == 1 and "said = True" in lsrc and "self.built" in lsrc)

print("check-start-mem-linux: %d FAIL" % len(fails))
sys.exit(1 if fails else 0)
