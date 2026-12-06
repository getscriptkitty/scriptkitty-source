#!/usr/bin/env python3
"""sk status names the biggest copy a bookmark holds without walking every pinned line.
Why: in_the_way went through every before-picture a bookmark holds, under the index's lock, at each sk
status and each no-room row.  With 50 bookmarks over a busy disk that is 150,000 lines per ask, and the pinned map
kept the path and bookmark a second time beside the index's own line record.
Runs on Linux, no VM, no root.  REAL: skd/daemon.py (DiaryIndex._take and _drop, in_the_way).  STAND-IN: the diary
(its lines handed to a fresh DiaryIndex the way catch_up hands them, catch_up itself left out), and the disk (an
object with only its mount).  SK_PIN_LINES sets the pinned lines (150,000 by default).
Checks: an empty disk names nothing; while the lines are read (50 bookmarks, a third let go at random, some changes
of a file already changed since its bookmark, some with no size) the answer at 300 points is the old full pass's
(the biggest bytes, the newest line among equals, its path and bookmark); 2,000 asks, each after the biggest one is
let go, give the next one and average under 2 ms; after 80% of what is left is let go the answer is still the full
pass's; a second index read from the same lines (a restart) gives the same answer.  The read's time and peak
memory, and the memory the restarted index holds (tracemalloc), are printed.  The control is the tree before this change: its answers match and its asks are slower.
NOT covered: a real diary file and catch_up's reading of it (tests/dblines/check-status-fast-linux.py), sk free."""
import os, random, resource, sys, time, tracemalloc, types

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

N_PIN = int(os.environ.get("SK_PIN_LINES", "150000"))
MARKS = 50
LIMIT_MS = 2.0
MNT = "/disk"
fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    sys.stdout.flush()
    if not ok:
        fails.append(name)


def rss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def fresh():
    d = daemon.DiaryIndex()
    d.catch_up = lambda: None                  # the lines are handed to it here, as catch_up would
    return d


FS = types.SimpleNamespace(mnt=MNT)
D = fresh()
daemon.DIDX = D
ref = {}                                       # line -> (bs, path, bookmark), in line order: the old map
lines = []
n = [0]
cur = [0]
seen = set()


def feed(e):
    lines.append(e)
    D._take(e, -1)


def ref_pick():
    what, mark, best = None, None, 0
    for bs, path, m in list(ref.values()):
        if bs >= best:
            best, what, mark = bs, path, m
    return what, best, mark


def ask():
    what, best, mark, cmd = daemon.in_the_way(FS)
    return what, best, mark


def mark():
    n[0] += 1
    feed({"n": n[0], "t": float(n[0]), "op": "mark"})
    cur[0] = n[0]
    seen.clear()


def change(i):
    n[0] += 1
    h = "%016x" % i
    path = "%s/home/u/d%03d/f-%06d.txt" % (MNT, i % 97, i)
    e = {"n": n[0], "t": float(n[0]), "op": "change", "fs": MNT, "h": h, "before": "c:" + h, "path": path,
         "size": 10, "uid": 1000}
    if random.random() < 0.97:
        e["bs"] = random.randrange(1, 4000)    # few sizes: many equals, so the newest-line rule is tried
    feed(e)
    pinned = bool(cur[0]) and h not in seen
    if pinned:
        ref[n[0]] = (e.get("bs") or 0, path, cur[0])
    seen.add(h)
    return n[0], pinned


def release(ref_n):
    n[0] += 1
    feed({"n": n[0], "t": float(n[0]), "op": "released", "ref": ref_n, "fs": MNT})
    ref.pop(ref_n, None)


random.seed(11)
check("an empty disk names nothing", ask() == (None, 0, None), repr(ask()))

r0, t0 = rss_mb(), time.time()
live, i, made, bad, looked = [], 0, 0, None, 0
per, step, next_mark = max(1, N_PIN // MARKS), max(1, N_PIN // 300), 0
for _ in range(500):                           # before any bookmark: held by nothing
    i += 1
    live.append(change(i)[0])
while made < N_PIN:
    if made >= next_mark:
        mark()
        next_mark += per
    if random.random() < 0.05:
        ln, p = change(random.randrange(1, i + 1))  # maybe changed already since this bookmark: not pinned again
    else:
        i += 1
        ln, p = change(i)
    live.append(ln)
    if p:
        made += 1
        if made % step == 0:
            looked += 1
            got, want = ask(), ref_pick()
            if got != want and bad is None:
                bad = "at %d pinned: %r, the full pass %r" % (made, got, want)
    if random.random() < 0.33 and live:
        k = random.randrange(len(live))
        live[k], live[-1] = live[-1], live[k]
        release(live.pop())
read_s, read_mb = time.time() - t0, rss_mb() - r0
print("     read: %d lines, %d pinned (%d still held), %d bookmarks, %.2f s, peak memory +%.1f MB"
      % (len(lines), made, len(ref), MARKS, read_s, read_mb))
check("while the lines are read, the answer is the full pass's (%d looks)" % looked, bad is None, bad or "")

order = sorted(ref.items(), key=lambda kv: (kv[1][0], kv[0]), reverse=True)
asks = min(2000, len(order) - 1)
spent, bad = 0.0, None
for j in range(asks):
    release(order[j][0])
    a = time.perf_counter()
    got = ask()
    spent += time.perf_counter() - a
    bs, path, m = order[j + 1][1]
    if got != (path, bs, m) and bad is None:
        bad = "after %d let go: %r, want %r" % (j + 1, got, (path, bs, m))
mean_ms = spent * 1000.0 / max(1, asks)
check("each ask after the biggest is let go gives the next one (%d asks)" % asks, bad is None, bad or "")
check("an ask averages under %.0f ms with %d held" % (LIMIT_MS, len(ref)), mean_ms < LIMIT_MS, "%.3f ms" % mean_ms)

rest = list(ref)
random.shuffle(rest)
bad = None
for j, ln in enumerate(rest[: int(len(rest) * 0.8)]):
    release(ln)
    if j % 2000 == 0 and ask() != ref_pick() and bad is None:
        bad = "%r, the full pass %r" % (ask(), ref_pick())
check("after most are let go, the answer is still the full pass's (%d held)" % len(ref),
      bad is None and ask() == ref_pick(), bad or repr(ask()))

t1 = time.time()
tracemalloc.start()
D2 = fresh()
for e in lines:
    D2._take(e, -1)
held_mb, peak_mb = (x / 1048576.0 for x in tracemalloc.get_traced_memory())
tracemalloc.stop()
start_s = time.time() - t1
daemon.DIDX = D2
again = ask()
daemon.DIDX = D
print("     restart: %d lines read again in %.2f s; the index holds %.1f MB (peak %.1f MB) for %d pinned;"
      " whole process peak %.1f MB" % (len(lines), start_s, held_mb, peak_mb, len(ref), rss_mb()))
check("a restart over the same lines gives the same answer", again == ask() == ref_pick(), repr(again))

print("%d ok, %d FAIL" % (6 - len(fails), len(fails)))
sys.exit(1 if fails else 0)
