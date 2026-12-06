#!/usr/bin/env python3
"""Linux engine, save stall (1 Dec, test VM, slow disk, a 4 GB file being kept): while the service wrote down what
exists (save_state: state.tmp written and fsynced on the events thread), every open of a covered file waited behind
it, 5 to 22 s.  Now the maps are read on the events thread and the write and the fsync run on a thread of their own;
until the new write-down is renamed into place every change goes to the old change log as well.

s1  with the fsync of state.tmp held 2 s, save_state() comes back in under 0.5 s, the events thread can change the
    maps meanwhile, and after the write lands the new pair (state.snap + state.log) holds the change
s2  kill -9 while the fsync of state.tmp is held, after a change made since the save began: the next start reads the
    old write-down and the old log, and has the change (and the one before the save)
s3  kill -9 after the write landed, with one more change after it: the next start has all three changes
s4  CONTROL: s2 with the old log let go at the hand-off (as if changes went only to the new log): the change made
    during the save is lost, so s2's check can fail
s5  a second save asked while one is on its way is not started (no two writers on state.tmp); one with wait=True
    waits for it and then writes
s6  state_ms says how long the write took on its own thread (at least the 2 s the fsync was held)
s7  a save of the real maps (each a Kept) lands: save_state(wait=True) returns True, state.snap and state.log exist,
    and the next start reads the change back (restart-peak 86f1dc1 handed marshal the live Kept maps, which it
    refuses, so every save returned False and nothing was written, and no row said so)

Each case runs in its own process and folder (this file, given the case name).  Runs on the Pi, no VM, no root.
REAL: skd/daemon.py (save_state, its writer, StateLog, Kept, load_state), real files and a real fsync.
STAND-IN: os.fsync of state.tmp is held by this test for a set time (a slow disk); the disk is a temp folder.
CONTROL: on main before this change, s1 and s6 fail (save_state comes back only after the held fsync).
"""
import subprocess, sys
CASES = ("s1", "s2", "s3", "s4", "s5", "s6", "s7")
if len(sys.argv) < 2:
    import os as _o
    bad, nok = [], 0
    for c in CASES:
        p = subprocess.run([sys.executable, _o.path.abspath(__file__), c], capture_output=True, text=True, timeout=300)
        lines = [l for l in p.stdout.strip().splitlines() if l.startswith(("ok   ", "FAIL "))]
        for l in lines:
            print(l, flush=True)
            if l.startswith("ok   "):
                nok += 1
            else:
                bad.append(l[5:].split(":")[0])
        if p.returncode not in (0, 1) or not lines:
            bad.append(c + "_ran")
            print("FAIL %s_ran: the case did not finish (rc %s): %s" % (c, p.returncode, (p.stderr or "")[-600:]
                  .replace("\n", " | ")), flush=True)
    print("%d ok, %d failed%s" % (nok, len(bad), (": " + ", ".join(bad)) if bad else ""))
    sys.exit(1 if bad else 0)
CASE = sys.argv[1]

import os, signal, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="savestall.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")


class FakeFS:
    tag, cow, type, floor, idx = b"\x00", False, "ext4", 0, 0
    mnt, root = MNT, MNT + "/.sk"

    def __init__(self):
        self.sfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)

    def write_all(self, fd, data):
        mv = memoryview(data)
        while mv:
            mv = mv[os.write(fd, mv):]


FS = FakeFS()
daemon.S = daemon.State()
S = daemon.S
S.fss = [FS]
S.jfd = os.open(MNT + "/.sk/journal.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.log = lambda *a, **k: None

REAL_FSYNC = os.fsync
HOLD_S = [0.0]
HELD = threading.Event()


def fsync_stand_in(fd):
    """STAND-IN for a slow disk: the fsync of state.tmp takes HOLD_S seconds."""
    try:
        name = os.readlink("/proc/self/fd/%d" % fd)
    except OSError:
        name = ""
    if name.endswith("/state.tmp") and HOLD_S[0] > 0:
        HELD.set()
        time.sleep(HOLD_S[0])
    return REAL_FSYNC(fd)


os.fsync = fsync_stand_in
H = lambda i: b"\x00" + bytes([i]) * 8          # noqa: E731  a handle on disk 0
D = H(1)


def change(name, i):
    S.names[(D, name)] = H(i)
    daemon.SLOG.flush()


def idle(t=30.0):
    ev = getattr(daemon, "STATE_IDLE", None)
    return ev.wait(t) if ev is not None else True


def names_after_restart():
    st = daemon.load_state(FS)
    return None if st is None else {k[1] for k in st["maps"]["names"] if k[0] == D}


def child_then_kill(during, control=False):
    """Fork: in the child, save, change a, save again with the fsync held, change b (during), then SIGKILL."""
    pid = os.fork()
    if pid == 0:
        try:
            daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state()
            change("a", 2)
            HOLD_S[0] = 5.0 if during else 0.0
            daemon.save_state()
            if during:
                HELD.wait(5)
                if control:
                    daemon.SLOG.fd = -1          # CONTROL: the old log let go at the hand-off
            else:
                idle()
            change("b", 3)
            if not during:
                change("c", 4)
            os.kill(os.getpid(), signal.SIGKILL)
        finally:
            os._exit(3)
    _, status = os.waitpid(pid, 0)
    return os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL


if CASE in ("s1", "s6"):
    daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state()
    change("a", 2)
    HOLD_S[0] = 2.0
    t0 = time.monotonic()
    r = daemon.save_state()
    took = time.monotonic() - t0
    change("b", 3)                             # the events thread goes on while the write is on its way
    landed = idle(30.0)
    if CASE == "s1":
        got = names_after_restart()
        check("s1_back_at_once: with the fsync of state.tmp held 2 s, save_state() comes back in under 0.5 s (%.2f s) "
              "and the change made meanwhile is in the new pair after it lands" % took,
              r is True and took < 0.5 and landed and got is not None and {"a", "b"} <= got,
              "returned %s after %.2f s, landed %s, names after restart %s" % (r, took, landed, got))
    else:
        ms = S.stats.get("state_ms", 0)
        check("s6_time_said: state_ms says how long the write took on its own thread (%s ms, the fsync held 2 s)" % ms,
              landed and ms >= 1900 and took < 0.5, "state_ms %s, save_state back after %.2f s" % (ms, took))
elif CASE in ("s2", "s4"):
    killed = child_then_kill(True, control=(CASE == "s4"))
    got = names_after_restart()
    if CASE == "s2":
        check("s2_kill_during_write: kill -9 while state.tmp's fsync is held; the next start reads the old pair and "
              "has the change made before the save and the one made during it",
              killed and got is not None and {"a", "b"} <= got, "killed %s, names after restart %s" % (killed, got))
    else:
        check("s4_control_loses_it: with the old log let go at the hand-off, the change made during the save is lost "
              "(so s2 can fail)", killed and (got is None or "b" not in got),
              "killed %s, names after restart %s" % (killed, got))
elif CASE == "s3":
    killed = child_then_kill(False)
    got = names_after_restart()
    check("s3_kill_after_write: kill -9 after the write landed, with changes after it: the next start has all three",
          killed and got is not None and {"a", "b", "c"} <= got, "killed %s, names after restart %s" % (killed, got))
elif CASE == "s5":
    daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state()
    HOLD_S[0] = 2.0
    r1 = daemon.save_state()
    HELD.wait(5)
    n0 = S.stats.get("state_saves", 0)
    r2 = daemon.save_state()
    HOLD_S[0] = 0.0
    t0 = time.monotonic()
    r3 = daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else False
    took = time.monotonic() - t0
    n1 = S.stats.get("state_saves", 0)
    check("s5_one_writer: a save asked while one is on its way is not started; one with wait=True waits for it, then "
          "writes", r1 is True and r2 is False and r3 is True and took >= 1.0 and n1 == n0 + 2,
          "r1 %s r2 %s r3 %s (waited %.1f s), saves %s -> %s" % (r1, r2, r3, took, n0, n1))
elif CASE == "s7":
    kept = all(type(getattr(S, t)) is daemon.Kept for t in daemon.STATE_MAPS)
    change("a", 2)
    S.wopen[H(2)] = 1
    r = daemon.save_state(wait=True) if "wait" in daemon.save_state.__code__.co_varnames else daemon.save_state()
    idle(30.0)
    have = {n: os.path.exists(os.path.join(FS.root, n)) for n in ("state.snap", "state.log")}
    st = daemon.load_state(FS)
    got = None if st is None else {k[1] for k in st["maps"]["names"] if k[0] == D}
    wo = None if st is None else H(2) in st["maps"]["wopen"]
    check("s7_save_lands: a save of the real Kept maps returns True, state.snap and state.log exist, and the next "
          "start reads the change back", kept and r is True and all(have.values()) and got is not None and "a" in got
          and wo is True, "maps all Kept %s, returned %s, files %s, names after restart %s, wopen kept %s"
          % (kept, r, have, got, wo))
sys.exit(1 if fails else 0)
