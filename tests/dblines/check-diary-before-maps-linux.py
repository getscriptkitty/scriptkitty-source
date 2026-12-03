#!/usr/bin/env python3
"""Linux engine: no change to the name maps reaches the disk ahead of the diary line it follows, for every line, not
only a fold-open one.  state.log is written with no fsync, and flush_loop used to fsync the diary only every 2 s, so
kernel writeback could land a map change in state.log before its diary line, and a power cut then left maps that
knew a change the diary never said.  Now every line moves JSYNC on, StateLog holds a change until its line is known to
be on the disk, and flush_loop writes the diary out through jsync_now (a dup and JGEN, so a diary swapped by expire is
never fsynced through a closed number) before it lets the held changes go.

d1  an ordinary diary line and its map change, with the diary's fsync held 2 s: state.log gets nothing before the
    fsync, nor while flush_loop's write-out is held; after it, state.log has the change and load_state sees it
d2  a flush from flush_loop or the "syncfs" thread never takes a change from buf: one made before its line is
    written stays out of state.log even with every written line on the disk
d3  a rename flood (5000 lines over 10 names) while a write-out is held: held never grows past the 10 names and the
    one change made before them, and nothing of the flood reaches state.log ahead of its own write-out
d4  the flood is not starved: one write-out after it, state.log holds the newest value of all 10 names
d5  save_state when copying the diary's fd fails (too many open files): the write-down is still put in place, the
    change log stays on, and the line counts as done (it is logged), as a failed fsync does
d6  the same failure while expire swaps the diary: jsync_now goes round again and writes the new one out
d7  CONTROL: with the line counted as on the disk at once (the old rule for an ordinary line), d1's change reaches
    state.log with no fsync, so d1's check can fail
d8  CONTROL: with the old jsync_now (the dup outside its try), the same failure drops the change log, so d5 can fail

Runs on the Pi, no VM, no root.
REAL: skd/daemon.py journal, StateLog, Kept, save_state, load_state, jsync_now, diary_flush.
STAND-IN: the diary's fsync held for a set time (a slow disk); os.dup failing once for the diary's fd; a temp store.
"""
import errno, os, sys, tempfile, threading, time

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


W = tempfile.mkdtemp(prefix="diarymaps.")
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
JINO = os.fstat(S.jfd).st_ino

# STAND-INs
HOLD = [0.0]
JSYNCS, SL = [], threading.Lock()
REAL_FSYNC, REAL_SYNCFS, REAL_DUP = os.fsync, X.syncfs, os.dup
DUP_FAIL = [0, False]                 # fail the next n dups of the diary's fd; bump JGEN as expire would


def fsync_stand_in(fd):
    try:
        diary = os.fstat(fd).st_ino == JINO
    except OSError:
        diary = False
    if diary:
        time.sleep(HOLD[0])
        REAL_FSYNC(fd)
        with SL:
            JSYNCS.append(time.monotonic())
        return
    REAL_FSYNC(fd)


def dup_stand_in(fd):
    if DUP_FAIL[0] and fd == S.jfd:
        DUP_FAIL[0] -= 1
        if DUP_FAIL[1]:
            daemon.JGEN[0] += 1
        raise OSError(errno.EMFILE, "Too many open files")
    return REAL_DUP(fd)


os.fsync = fsync_stand_in
X.syncfs = lambda fd: REAL_SYNCFS(fd)
os.dup = dup_stand_in

D = FS.tag + X.handle_of(path=H)
S.dirs[D] = [None, H, True, os.stat(H).st_mtime_ns]


def log_size():
    return os.stat(MNT + "/.sk/state.log").st_size


def loaded_names():
    return (daemon.load_state(FS) or {}).get("maps", {}).get("names", {})


def fsyncs_after(t):
    with SL:
        return [x for x in JSYNCS if x > t]


def change(name, v):
    S.names[(D, name)] = v                        # the map change first, then its line, as the events thread does
    daemon.journal("change", H + "/" + name)
    daemon.SLOG.flush()                           # as the end of each read of events does


ok0 = (daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())
size0 = log_size()

# d1
HOLD[0] = 2.0
change("d1.txt", b"\x00d1")
before = log_size()
th = threading.Thread(target=daemon.diary_flush, name="flush")
th.start()
time.sleep(0.5)
during = log_size()
th.join(15)
got = loaded_names().get((D, "d1.txt"))
check("d1_ordinary_line_change_waits_for_its_fsync",
      ok0 and before == size0 and during == size0 and log_size() > size0 and got == b"\x00d1",
      "state.log %d -> %d before, %d while the write-out was held, %d after; loaded %r"
      % (size0, before, during, log_size(), got))

# d2
HOLD[0] = 0.0
daemon.diary_flush()
s2 = log_size()
S.names[(D, "d2.txt")] = b"\x00d2"                # its line is not written yet
daemon.SLOG.flush(held_only=True)
in_buf = any(r[1] == (D, "d2.txt") for r in daemon.SLOG.buf)
check("d2_background_flush_never_takes_buf", log_size() == s2 and in_buf,
      "state.log %d -> %d, the change still in buf: %s" % (s2, log_size(), in_buf))
daemon.journal("change", H + "/d2.txt")
daemon.SLOG.flush()
daemon.diary_flush()

# d3
s3 = log_size()
change("flood-start", b"\x00s")
HOLD[0] = 1.5
th = threading.Thread(target=daemon.diary_flush, name="flush")
th.start()
time.sleep(0.2)
most, last = 0, {}
for i in range(5000):
    k = "f%d" % (i % 10)
    last[k] = b"\x00" + str(i).encode()
    change(k, last[k])
    most = max(most, len(daemon.SLOG.held))
th.join(15)
flood_in_log = [k for k in last if (D, k) in loaded_names()]
check("d3_held_bounded_under_flood_and_nothing_ahead", most <= 11 and not flood_in_log,
      "held at most %d entries for 10 names and the change before them over 5000 lines; flood names in state.log "
      "before their write-out: %s" % (most, flood_in_log))

# d4
HOLD[0] = 0.0
daemon.diary_flush()
names = loaded_names()
wrong = [k for k, v in last.items() if names.get((D, k)) != v]
check("d4_flood_not_starved", not wrong and not daemon.SLOG.held,
      "after one write-out: names not at their newest value %s, still held %d" % (wrong, len(daemon.SLOG.held)))

# d5
change("d5.txt", b"\x00d5")
DUP_FAIL[0], DUP_FAIL[1] = 1, False
del LOGGED[:]
ok5 = (daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())
check("d5_dup_failure_keeps_the_change_log",
      ok5 is True and daemon.SLOG.on and daemon.JSYNC[1] >= daemon.JSYNC[0] and DUP_FAIL[0] == 0
      and any("could not be written out" in m for m in LOGGED)
      and loaded_names().get((D, "d5.txt")) == b"\x00d5",
      "save_state %r, change log on %s, JSYNC %s, logged %s" % (ok5, daemon.SLOG.on, daemon.JSYNC, LOGGED[-1:]))

# d6
change("d6.txt", b"\x00d6")
DUP_FAIL[0], DUP_FAIL[1] = 1, True
t6 = time.monotonic()
did = daemon.jsync_now()
check("d6_dup_failure_while_swapped_goes_round_again",
      did and DUP_FAIL[0] == 0 and len(fsyncs_after(t6)) == 1 and daemon.JSYNC[1] >= daemon.JSYNC[0],
      "diary fsyncs after the failed dup: %d" % len(fsyncs_after(t6)))
daemon.SLOG.flush(held_only=True)

# d7 CONTROL
s7 = log_size()
HOLD[0] = 2.0
S.names[(D, "d7.txt")] = b"\x00d7"
daemon.journal("change", H + "/d7.txt")
with daemon.JSYNC_LOCK:
    daemon.JSYNC[1] = daemon.JSYNC[0]             # the old rule: an ordinary line was never waited for
daemon.SLOG.flush()
check("d7_CONTROL_line_counted_at_once_reaches_state_log", log_size() > s7,
      "state.log %d -> %d with no fsync: d1's check can fail" % (s7, log_size()))
HOLD[0] = 0.0


# d8 CONTROL
def old_jsync_now():
    if daemon.JSYNC[1] >= daemon.JSYNC[0]:
        return False
    want = daemon.JSYNC[0]
    while True:
        with S.jlock:
            if S.jfd < 0:
                return False
            gen, fd = daemon.JGEN[0], os.dup(S.jfd)
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)
        if daemon.JGEN[0] == gen:
            break
    daemon.JSYNC[1] = max(daemon.JSYNC[1], want)
    return True


change("d8.txt", b"\x00d8")
DUP_FAIL[0], DUP_FAIL[1] = 1, False
saved = daemon.jsync_now
daemon.jsync_now = old_jsync_now
try:
    ok8 = (daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())
finally:
    daemon.jsync_now = saved
check("d8_CONTROL_old_dup_drops_the_change_log", ok8 is False and not daemon.SLOG.on,
      "save_state %r, change log on %s: d5's check can fail" % (ok8, daemon.SLOG.on))

os.fsync, X.syncfs, os.dup = REAL_FSYNC, REAL_SYNCFS, REAL_DUP
import shutil
shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d failed%s" % (nok[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
