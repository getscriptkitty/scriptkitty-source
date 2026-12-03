#!/usr/bin/env python3
"""Linux engine, fold-open stall (the third of the 1 Dec stalls): fold_move fsynced the diary on the events thread.
On ext4 data=ordered that fsync commits every file's dirty data in the running transaction, so with a big file being
written it could take seconds, and every open of a covered file waited behind it.  Now the "syncfs" thread writes the
diary out, and gate R1 is kept by the order of what reaches the disk: no change to the name maps made after a
fold-open line reaches the disk before that line does.

f1  fold_move opening a fold while the diary's fsync and syncfs are held 2 s: it comes back in under 0.5 s, the
    fold-open line is in the diary, and the diary's fsync runs after it on the "syncfs" thread
f2  the map change it made is held: the change log (state.log) gets nothing while that fsync is held, even when it
    is flushed as each read of events flushes it; after the fsync the log has it, and the real load_state sees the
    file under its new name
f3  a write-down of the maps (save_state) asked while a fold-open line is not yet on the disk puts state.snap in place
    only after the diary's fsync finished
f4  a write-down with no fold-open line owed does not fsync the diary at all
f5  CONTROL: with the fsync put back on the calling thread (as before this change), the same fold_move takes the
    whole held second, so f1's check can fail

Runs on the Pi, no VM, no root.
REAL: skd/daemon.py fold_move, journal, StateLog, save_state, load_state, jsync_later, jsync_now and the "syncfs"
thread; a real diary, state.snap and state.log in a temp store.
STAND-IN: the diary's fsync (os.fsync on the diary's file) and sysx.syncfs are held for a set time (a slow disk).
CONTROL: on the code before this change, f1 fails (fold_move takes the held 2 s) and f2 fails (the change log
gets the move at the next flush, before the diary's fsync).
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


W = tempfile.mkdtemp(prefix="foldopen.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
JPATH = MNT + "/.sk/journal.jsonl"
H = MNT + "/home"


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
daemon.log = lambda *a, **k: None
JINO = os.fstat(S.jfd).st_ino

# STAND-INs for a slow disk
HOLD = [0.0]
JSYNCS, SL = [], threading.Lock()
REAL_FSYNC, REAL_SYNCFS, REAL_RENAME = os.fsync, X.syncfs, os.rename


def fsync_stand_in(fd):
    try:
        diary = os.fstat(fd).st_ino == JINO
    except OSError:
        diary = False
    if diary:
        time.sleep(HOLD[0])
        REAL_FSYNC(fd)
        with SL:
            JSYNCS.append((time.monotonic(), threading.current_thread().name))
        return
    REAL_FSYNC(fd)


def syncfs_stand_in(fd):
    time.sleep(HOLD[0])
    REAL_SYNCFS(fd)


RENAMES = []


def rename_stand_in(src, dst, *a, **k):
    REAL_RENAME(src, dst, *a, **k)
    RENAMES.append((src, time.monotonic()))


os.fsync = fsync_stand_in
X.syncfs = syncfs_stand_in
os.rename = rename_stand_in


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


def folder(name):
    p = H + "/" + name
    os.makedirs(p)
    D = hk_of(p)
    S.dirs[D] = [hk_of(H), name, True, os.stat(p).st_mtime_ns]
    with open(p + "/a.txt", "wb") as f:
        f.write(b"a" * 100)
    h = hk_of(p + "/a.txt")
    S.files[h] = daemon.meta_of(os.lstat(p + "/a.txt"))
    S.names[(D, "a.txt")] = h
    return p, D, h


os.makedirs(H)
S.dirs[hk_of(H)] = [None, H, True, os.stat(H).st_mtime_ns]
P1, D1, H1 = folder("one")
P2, D2, H2 = folder("two")
P3, D3, H3 = folder("three")


def drain():
    return daemon.sync_wait(15)


def log_size():
    return os.stat(MNT + "/.sk/state.log").st_size


def diary():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def jsync_after(t):
    with SL:
        return [x for x in JSYNCS if x[0] > t]


# a first write-down, so the change log is on (as after a start)
ok0 = (daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())
size0 = log_size()


def move(p, D, h):
    os.rename(p + "/a.txt", p + "/z.txt")
    t0 = time.monotonic()
    r = daemon.fold_move(FS, D, "a.txt", D, "z.txt", h)
    return r, time.monotonic() - t0, t0


# f1, f2
HOLD[0] = 2.0
r, took, t0 = move(P1, D1, H1)
opens = [e for e in diary() if e.get("op") == "gap" and e.get("kind") == "fold-open"]
daemon.SLOG.flush()                               # as the end of each read of events does
held_size = log_size()
held_names = (daemon.load_state(FS) or {}).get("maps", {}).get("names", {})
drained = drain()
after = jsync_after(t0 + took)
check("f1_fold_move_does_not_wait_for_the_diary_fsync",
      ok0 and r is True and took < 0.5 and len(opens) == 1 and drained and after and after[0][1] == "syncfs",
      "came back after %.2f s (diary fsync held %.1f s), fold-open lines %d, fsync after it %s"
      % (took, HOLD[0], len(opens), [a[1] for a in after]))
loaded = (daemon.load_state(FS) or {}).get("maps", {}).get("names", {})
check("f2_map_change_waits_for_the_line",
      held_size == size0 and held_names.get((D1, "z.txt")) is None and log_size() > size0
      and loaded.get((D1, "z.txt")) == H1 and (D1, "a.txt") not in loaded,
      "log %d -> %d while held, %d after; loaded new name %s, old name gone %s"
      % (size0, held_size, log_size(), loaded.get((D1, "z.txt")) == H1, (D1, "a.txt") not in loaded))

# f3
del RENAMES[:]
r, took, t0 = move(P2, D2, H2)
res = []
th = threading.Thread(target=lambda: res.append((daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())))
th.start()
th.join(15)
drain()
snap = [t for s, t in RENAMES if s == "state.tmp"]
js = jsync_after(t0)
check("f3_write_down_waits_for_the_line",
      took < 0.5 and res == [True] and snap and js and snap[0] >= js[0][0],
      "fold_move %.2f s; state.snap placed %s s after the diary fsync finished"
      % (took, ("%.3f" % (snap[0] - js[0][0])) if snap and js else "?"))

# f4
HOLD[0] = 0.0
t0 = time.monotonic()
ok4 = (daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state())
check("f4_no_line_owed_no_diary_fsync", ok4 and not jsync_after(t0),
      "diary fsyncs during the write-down: %d" % len(jsync_after(t0)))

# f5 CONTROL
HOLD[0] = 1.0
saved = daemon.jsync_later
daemon.jsync_later = daemon.jsync_now
try:
    r, took, t0 = move(P3, D3, H3)
finally:
    daemon.jsync_later = saved
check("f5_CONTROL_fsync_on_the_calling_thread_is_seen", took >= 1.0,
      "on the calling thread fold_move took %.2f s: f1's check can fail" % took)
HOLD[0] = 0.0
drain()

os.fsync, X.syncfs, os.rename = REAL_FSYNC, REAL_SYNCFS, REAL_RENAME
import shutil
shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d failed%s" % (nok[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
