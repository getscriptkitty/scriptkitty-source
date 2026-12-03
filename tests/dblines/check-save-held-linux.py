#!/usr/bin/env python3
"""Linux engine, a change held for its diary line while a write-down is on its way (merge of save-off-thread and
relieve-off-thread).  save_state does not clear SLOG.held: the write-down holds those changes, but if it never
lands the old pair must still get them.  They go to the old log and the new one (tee) once their diary line is on
the disk, and state_write writes them out right after its own diary write-out (jsync_now), before the renames.

h1  a held change, save_state, kill -9 while state.tmp's fsync is held, after the diary went out (flush_loop's
    pass): the next start reads the old pair and has the change
h2  a held change, save_state, kill -9 at the rename of state.tmp (after state_write's own diary write-out), with no
    flush_loop pass between: the next start reads the old pair and has the change
h3  a held change, save_state, the write lands: the next start reads the new pair and has the change, and nothing
    is left held
h4  CONTROL: h1 with held cleared at save_state (as the first merge note had it): the change is lost, so h1 can fail

Each case runs in its own process and folder (this file, given the case name).  Runs on the Pi, no VM, no root.
REAL: skd/daemon.py journal, StateLog, Kept, save_state, state_write, load_state, jsync_now, diary_flush; real
files, a real fsync and real renames.
STAND-IN: os.fsync of state.tmp, or os.rename of state.tmp, is held by this test (a slow disk, a stop at that
moment); the disk is a temp folder.
CONTROL: h4.  On e8f24f4 (no write-out of held in state_write) h2 fails.
"""
import subprocess, sys
CASES = ("h1", "h2", "h3", "h4")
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
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="saveheld.")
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
        mv = memoryview(data)
        while mv:
            mv = mv[os.write(fd, mv):]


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

REAL_FSYNC, REAL_RENAME = os.fsync, os.rename
HOLD = {"fsync": 0.0, "rename": 0.0}
HELD = threading.Event()


def fsync_stand_in(fd):
    """STAND-IN for a slow disk: the fsync of state.tmp takes HOLD['fsync'] seconds."""
    try:
        name = os.readlink("/proc/self/fd/%d" % fd)
    except OSError:
        name = ""
    if name.endswith("/state.tmp") and HOLD["fsync"] > 0:
        HELD.set()
        time.sleep(HOLD["fsync"])
    return REAL_FSYNC(fd)


def rename_stand_in(src, dst, *a, **k):
    """STAND-IN for a stop at that moment: the rename of state.tmp waits HOLD['rename'] seconds first."""
    if src == "state.tmp" and HOLD["rename"] > 0:
        HELD.set()
        time.sleep(HOLD["rename"])
    return REAL_RENAME(src, dst, *a, **k)


os.fsync = fsync_stand_in
os.rename = rename_stand_in
D = FS.tag + X.handle_of(path=H)
S.dirs[D] = [None, H, True, os.stat(H).st_mtime_ns]
KEY = ("names", (D, "a.txt"))


def change(name, v):
    S.names[(D, name)] = v                        # the map change first, then its line, as the events thread does
    daemon.journal("change", H + "/" + name)
    daemon.SLOG.flush()                           # as the end of each read of events does


def names_after_restart():
    st = daemon.load_state(FS)
    return None if st is None else {k[1]: v for k, v in st["maps"]["names"].items() if k[0] == D}


def child(hold, flush_pass, control):
    """Fork: in the child, a first write-down, a held change, save_state with hold, then kill -9 at the hold.
    -> (killed, was held, what the child wrote to the pipe)"""
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            daemon.save_state(wait=True)
            change("a.txt", b"\x00aa")
            held = KEY in daemon.SLOG.held
            os.write(w, b"held" if held else b"not held")
            HOLD[hold] = 10.0
            daemon.save_state()
            HELD.wait(5)
            if control:
                with daemon.SLOG.lock:
                    daemon.SLOG.held.clear()      # CONTROL: held cleared at save_state, as the first merge note had it
            if flush_pass:
                daemon.diary_flush()              # flush_loop's pass (every 2 s): the diary, then what was held for it
            os.kill(os.getpid(), signal.SIGKILL)
        finally:
            os._exit(3)
    os.close(w)
    said = os.read(r, 64)
    os.close(r)
    _, status = os.waitpid(pid, 0)
    return os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, said == b"held"


if CASE in ("h1", "h4"):
    killed, held = child("fsync", True, CASE == "h4")
    got = names_after_restart()
    if CASE == "h1":
        check("h1_held_change_reaches_old_pair: kill -9 while state.tmp's fsync is held, after the diary went out; the "
              "next start reads the old pair and has the held change",
              killed and held and got is not None and got.get("a.txt") == b"\x00aa",
              "killed %s, held %s, names after restart %s" % (killed, held, got))
    else:
        check("h4_control_loses_it: with held cleared at save_state, the held change is not in the old pair (so h1 "
              "can fail)", killed and held and (got is None or "a.txt" not in got),
              "killed %s, held %s, names after restart %s" % (killed, held, got))
elif CASE == "h2":
    killed, held = child("rename", False, False)
    got = names_after_restart()
    check("h2_stop_at_rename: kill -9 at the rename of state.tmp, after state_write's own diary write-out and no "
          "flush_loop pass; the next start reads the old pair and has the held change",
          killed and held and got is not None and got.get("a.txt") == b"\x00aa",
          "killed %s, held %s, names after restart %s" % (killed, held, got))
elif CASE == "h3":
    daemon.save_state(wait=True)
    change("a.txt", b"\x00aa")
    held = KEY in daemon.SLOG.held
    t0 = time.time()
    r = daemon.save_state()
    landed = daemon.STATE_IDLE.wait(30)
    got = names_after_restart()
    snap_t = (daemon.load_state(FS) or {}).get("t")
    check("h3_lands_with_it: the write lands; the next start reads the new pair, has the held change, and nothing "
          "is left held", r is True and held and landed and snap_t is not None and snap_t >= t0 and got is not None
          and got.get("a.txt") == b"\x00aa" and KEY not in daemon.SLOG.held,
          "saved %s, held before %s, landed %s, new pair %s, names %s, still held %s"
          % (r, held, landed, snap_t is not None and snap_t >= t0, got, KEY in daemon.SLOG.held))
sys.exit(1 if fails else 0)
