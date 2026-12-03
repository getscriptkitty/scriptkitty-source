#!/usr/bin/env python3
"""Linux engine: expire off the events thread, and no diary line lost or counted early across its rename.  expire ran
on the events thread (the 5-minute timer and `sk expire` go through ctl), so the copy and fsync of a big diary held
every open of a covered file behind it; and it renamed journal.new into place with no fsync of the new file, while
an fsync of the old file had already let the map changes for its last lines into state.log.  Now the copy and its
fsyncs run on a thread of their own with no lock held, the rename and fd swap are the only work under the diary
lock, and a line counts as on the disk (JSYNC) only once the file that will hold it after the rename was fsynced.

e1  expire_start with every fsync of the new diary held 2 s: it comes back in under 0.5 s, and journal() from
    another thread never waits 0.5 s while the expire runs (it takes the held seconds on its own thread)
e2  no line lost across the rename: every line written during e1 is in the new diary once, in order, and the old
    lines are gone
e3  fsync order: lines written just before the last pass (and fsynced through the old diary's fd right then) count
    as done only after the new file's own fsync after the rename, never from the old fd's fsync; the store folder
    is fsynced after the rename too
e4  flush racing the swap: diary_flush in a tight loop on another thread through a rename flood and the swap: it
    fsyncs both the old and the new diary, never counts a last-pass line through the old one, nothing is logged,
    every line is in the new diary, and one write-out after it counts every line
e5  CONTROL: with the old rule (an fsync of the old diary counts in full), e3's check fails

Runs on the Pi, no VM, no root.
REAL: skd/daemon.py journal, jsync_now, jsync_done, diary_flush, expire_start, expire_rewrite, expire_finish,
handle_ctl; a real diary in a temp store.
STAND-IN: the new diary's fsync held for a set time (FSYNC_HOOK, a slow disk); ctl calls handle_ctl directly (no
events loop runs here).
"""
import json, os, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, nok = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if ok:
        nok[0] += 1
    else:
        fails.append(name)


W = tempfile.mkdtemp(prefix="expireoff.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
JPATH = MNT + "/.sk/journal.jsonl"
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, idx = b"\x00", False, "ext4", 0, 0
    mnt, root = MNT, MNT + "/.sk"
    skip = set()

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)

    def free(self):
        return 1 << 40

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
S = daemon.S
S.fss = [FS]
S.all_fs = [FS]
S.by_dev = {FS.dev: FS}
S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
S.watching = True
S.idle_at = time.time() - 100000
S.started = time.time() - 1000
S.rules = [("/", (True, None))]
LOGGED = []
daemon.log = lambda *a, **k: LOGGED.append(" ".join(str(x) for x in a))
daemon.ctl = lambda kind, *a, **k: daemon.handle_ctl(kind, a)

EV, EL = [], threading.Lock()
HOLD = {}                                         # tag -> seconds the fsync is held
AT_FINAL = [None]


def hook(event, tag, gen, n):
    with EL:
        EV.append((event, tag, gen, n))
    if event == "fsync" and HOLD.get(tag):
        time.sleep(HOLD[tag])
    if event == "final" and AT_FINAL[0]:
        AT_FINAL[0]()


daemon.FSYNC_HOOK[0] = hook
CUT = time.time() - 3600


def add_old(k):
    """k lines from long ago, as a diary left from before the keep time holds them."""
    with S.jlock:
        for _ in range(k):
            S.seq += 1
            os.write(S.jfd, (json.dumps({"n": S.seq, "t": 1000.0, "op": "change", "path": H + "/old"}) + "\n").encode())
    daemon.JSYNC[0] = S.seq


def diary_ns():
    out = []
    with open(JPATH, "rb") as f:
        for raw in f:
            try:
                out.append(json.loads(raw)["n"])
            except ValueError:
                pass
    return out


def writer(stop, got, lat):
    i = 0
    while not stop.is_set():
        t0 = time.monotonic()
        # stamped now: with S.idle_at far back and no event read, journal() would stamp a change line with idle_at,
        # older than the cutoff, and the bulk pass would drop it as old (the Pi run of 2 Dec counted those as lost)
        e = daemon.journal("change", H + "/w%d" % (i % 10), t=time.time())
        lat.append(time.monotonic() - t0)
        got.append(e["n"])
        i += 1
        time.sleep(0.001)


def run_expire():
    done, box = threading.Event(), {}

    def fin(r):
        box["r"] = r
        done.set()
    t0 = time.monotonic()
    r = daemon.expire_start(CUT, fin)
    back = time.monotonic() - t0
    return r, back, done, box


# e1 + e2
add_old(2000)
for i in range(50):
    daemon.journal("change", H + "/pre%d" % i, t=time.time())
daemon.jsync_now()
HOLD.update({"expire-bulk": 2.0, "expire-new": 2.0})
stop, got, lat = threading.Event(), [], []
wt = threading.Thread(target=writer, args=(stop, got, lat), name="events-stand-in")
wt.start()
time.sleep(0.1)
t0 = time.monotonic()
r1, back, done, box = run_expire()
done.wait(60)
took = time.monotonic() - t0
time.sleep(0.1)
stop.set()
wt.join(10)
HOLD.clear()
check("e1_expire_off_the_events_thread",
      r1.get("started") and back < 0.5 and took >= 3.9 and max(lat) < 0.5 and box.get("r", {}).get("dropped") == 2000,
      "expire_start came back in %.3f s; expire took %.1f s; journal() at most %.3f s over %d lines; result %r"
      % (back, took, max(lat), len(lat), box.get("r")))
ns = diary_ns()
missing = [n for n in got if n not in ns]
check("e2_no_line_lost_across_the_rename",
      not missing and len(ns) == len(set(ns)) and ns == sorted(ns) and min(ns) > 2000,
      "%d lines written during expire, %d missing; diary %d lines, %d twice, in order %s, oldest %s"
      % (len(got), len(missing), len(ns), len(ns) - len(set(ns)), ns == sorted(ns), min(ns) if ns else None))


# e3
def final_lines():
    for i in range(3):
        LAST.append(daemon.journal("change", H + "/last%d" % i, t=time.time())["n"])
    daemon.jsync_now()                            # through the old diary's fd, right before the last pass


def order_check(res, ev):
    lo = res.get("final_from")
    top = max(LAST)
    old_gen = min(g for e, t, g, n in ev if e == "fsync" and t.startswith("expire"))
    i_new = next((i for i, x in enumerate(ev) if x[:2] == ("fsynced", "expire-new")), None)
    i_dir = next((i for i, x in enumerate(ev) if x[:2] == ("fsynced", "expire-dir")), None)
    i_done = next((i for i, x in enumerate(ev) if x[0] == "done" and x[3] >= top), None)
    by_old = [x for x in ev if x[0] == "done" and x[1] == "diary" and x[2] == old_gen and x[3] >= min(LAST)]
    ok = (lo is not None and lo <= min(LAST) and i_new is not None and i_done is not None and i_done > i_new
          and ev[i_done][1] == "expire-new" and not by_old and i_dir is not None and i_dir > i_new)
    return ok, ("last-pass lines %s (last pass from %s); new-file fsync at event %s, store folder at %s, first done "
                "covering them at %s %r; done through the old diary's fd covering them: %r"
                % (LAST, lo, i_new, i_dir, i_done, ev[i_done] if i_done is not None else None, by_old))


add_old(500)
del EV[:]
LAST = []
AT_FINAL[0] = final_lines
res3 = daemon.expire(CUT)
AT_FINAL[0] = None
with EL:
    ev3 = list(EV)
ok3, why3 = order_check(res3, ev3)
check("e3_last_lines_done_only_after_the_new_files_fsync", ok3, why3)

# e4
add_old(1500)
del EV[:]
del LOGGED[:]
stop, got, lat = threading.Event(), [], []
wt = threading.Thread(target=writer, args=(stop, got, lat), name="events-stand-in")
fl_stop = threading.Event()


def flusher():
    while not fl_stop.is_set():
        daemon.diary_flush()


ft = threading.Thread(target=flusher, name="flush")
wt.start()
ft.start()
time.sleep(0.2)
HOLD.update({"expire-tail": 0.3})
LAST = []
AT_FINAL[0] = final_lines
gen0 = daemon.JGEN[0]
res4 = daemon.expire(CUT)
AT_FINAL[0] = None
HOLD.clear()
time.sleep(0.2)
stop.set()
wt.join(10)
fl_stop.set()
ft.join(10)
daemon.jsync_now()
with EL:
    ev4 = list(EV)
gens = {g for e, t, g, n in ev4 if e == "fsync" and t == "diary"}
late = [x for x in ev4 if x[0] == "done" and x[1] == "diary" and x[2] == gen0 and res4.get("final_from") is not None
        and x[3] >= res4["final_from"]]
ns = diary_ns()
missing = [n for n in got + LAST if n not in ns]
check("e4_flush_racing_the_swap",
      gen0 in gens and gen0 + 1 in gens and not late and not LOGGED and not missing
      and daemon.JSYNC[1] >= daemon.JSYNC[0] and res4.get("dropped") == 1500,
      "diary fsyncs through gens %s (swap %d -> %d); last-pass done through the old one %r; logged %r; %d lines "
      "missing; JSYNC %s; dropped %s" % (sorted(gens), gen0, gen0 + 1, late[:3], LOGGED[:2], len(missing),
                                          daemon.JSYNC, res4.get("dropped")))


# e5 CONTROL
def old_rule(want, tag, gen=None):
    with daemon.JSYNC_LOCK:
        if want > daemon.JSYNC[1]:
            daemon.JSYNC[1] = want
            daemon.FSYNC_HOOK[0]("done", tag, daemon.JGEN[0] if gen is None else gen, want)
    return True


add_old(500)
del EV[:]
LAST = []
AT_FINAL[0] = final_lines
saved = daemon.jsync_done
daemon.jsync_done = old_rule
try:
    res5 = daemon.expire(CUT)
finally:
    daemon.jsync_done = saved
    AT_FINAL[0] = None
with EL:
    ev5 = list(EV)
ok5, why5 = order_check(res5, ev5)
check("e5_CONTROL_old_fd_fsync_counting_in_full_fails_e3", not ok5, why5)

daemon.FSYNC_HOOK[0] = None
import shutil
shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d failed%s" % (nok[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
