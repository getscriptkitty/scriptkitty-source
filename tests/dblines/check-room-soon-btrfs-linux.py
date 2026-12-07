#!/usr/bin/env python3
"""Linux engine, btrfs: does room_soon() undercount after a let-go copy's unlink lands?

On btrfs the room statfs reports rises only when the transaction that freed the extents commits (commit=30 by
default), not at the unlink.  room_soon() stops counting a let-go copy as soon as its name is gone from obj/
(_on_way), so between the unlink and that commit the copy's bytes may be counted nowhere, and a relieve() in that
window may let one more in-between picture go than the room asked for.  This row shows whether that happens, with
real numbers, before any fix.

The disk: a loop file (SK_RT_BTRFS_DIR, /var/tmp by default; 1 GiB, sparse) made with mkfs.btrfs (no options) and
mounted with -o commit=30 (the btrfs default, given out loud so the run says what it used).  Each copy is
SK_RT_BTRFS_COPY_MB (32 by default) of written data, not fallocate.  Before each phase the disk is written out
(syncfs) and free is read until it stays the same for 2 s, so the start is settled.

Phase A, the real sync_later (relieve's own syncfs, on the "syncfs" thread):
a1  a file with 4 pictures; the floor is free + half a copy: relieve() lets exactly 1 in-between picture go
a2  right after that copy's unlink has landed (drop_wait), a second relieve() lets 0 go
a3  from the landing until free has risen by the copy, room_soon() is never below the floor (sampled every 50 ms)
Phase B, the same with sync_later held SK_RT_BTRFS_HOLD s (12 by default; a syncfs of another disk ahead of it,
as the 3 Dec re-gate saw 23 to 31 s), so the copy's room waits for btrfs's own commit:
b1, b2, b3  as a1, a2, a3
c1  CONTROL: once free has risen, relieve() lets 0 go (the bar is one a right count meets)

Every phase prints its timeline: seconds after the unlink landed, free, room_soon, bytes of the copy still in obj/,
one line each time a value changes; and "info lag=" (unlink landed -> free rose).  A lag under 0.2 s means this run
did not meet the window, and a2/b2/a3/b3 prove nothing that run; it says so.

Needs root (mkfs.btrfs, a loop mount): SKIP without it.  One at a time on the Pi, free -m >= 1500 first.
REAL: skd/daemon.py relieve(), let_go, drop_later, _on_way, room_soon, drop_wait, sync_later and the "drop" and
"syncfs" threads; FS.free (statfs of the btrfs mount); real unlinks and syncfs on a real btrfs.
STAND-IN: the diary (JournalPass, journal and thin_note read and write a list here); in phase B sync_later sleeps
before it asks.  The FS object is a small class with the real FS.free.
CONTROL: c1.  On main a2/b2 and a3/b3 are expected to fail wherever lag >= 0.2 s.
"""
import atexit, os, shutil, subprocess, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
sys.dont_write_bytecode = True

fails, nok = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if ok:
        nok[0] += 1
    else:
        fails.append(name)


if os.geteuid() != 0:
    print("SKIP needs root (mkfs.btrfs and a loop mount)")
    sys.exit(0)
if not shutil.which("mkfs.btrfs"):
    print("SKIP no mkfs.btrfs here")
    sys.exit(0)

import daemon                                   # noqa: E402
import sysx                                     # noqa: E402

MB = 1 << 20
COPY = int(os.environ.get("SK_RT_BTRFS_COPY_MB") or 32) * MB
HOLD = float(os.environ.get("SK_RT_BTRFS_HOLD") or 12)
W = tempfile.mkdtemp(prefix="roomsoonbtrfs.", dir=os.environ.get("SK_RT_BTRFS_DIR") or "/var/tmp")
atexit.register(shutil.rmtree, W, True)
open(W + "/.disposable", "w").close()
IMG, MNT = W + "/disk.img", W + "/mnt"
os.makedirs(MNT)
with open(IMG, "wb") as f:
    f.truncate(1 << 30)
r = subprocess.run(["mkfs.btrfs", "-q", "-f", IMG], capture_output=True, text=True)
if r.returncode:
    print("SKIP mkfs.btrfs failed: " + (r.stderr or r.stdout).strip()[:300])
    sys.exit(0)
r = subprocess.run(["mount", "-o", "loop,commit=30", IMG, MNT], capture_output=True, text=True)
if r.returncode:
    print("SKIP loop mount failed (no loop device here?): " + (r.stderr or r.stdout).strip()[:300])
    sys.exit(0)
SFD = []


def unmount():
    for fd in SFD:
        try:
            os.close(fd)
        except OSError:
            pass
    for _ in range(5):
        if subprocess.run(["umount", MNT], capture_output=True).returncode == 0:
            return
        time.sleep(1)
    subprocess.run(["umount", "-l", MNT], capture_output=True)


atexit.register(unmount)                        # runs before the rmtree (atexit is last in, first out)
opts = next((ln.split()[3] for ln in open("/proc/mounts") if ln.split()[1] == MNT), "?")
print("info mount btrfs %s options %s; copy %d MB; hold %.0f s; uname %s"
      % (MNT, opts, COPY // MB, HOLD, os.uname().release), flush=True)
os.makedirs(MNT + "/.sk/tmp")


class BFS:
    tag, cow, type, idx, tmpn, old = b"\x00", True, "btrfs", 0, 0, None
    mnt, root = MNT, MNT + "/.sk"
    dry_until = dry_from = 0.0
    floor = 0

    def __init__(self):
        self.sfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        SFD.append(self.sfd)

    free = daemon.FS.free                       # REAL: statvfs of the mount


FS = BFS()
daemon.S = daemon.State()
S = daemon.S
S.fss = [FS]
daemon.log = lambda *a, **k: print("log", *a, flush=True)
ENTS = []


class Pass:
    def __iter__(self):
        return iter(list(ENTS))


daemon.JournalPass = Pass
daemon.read_journal = lambda: list(ENTS)


def journal_stand_in(op, path, who, **kw):
    ENTS.append(dict(kw, op=op, path=path, n=10 ** 9 + len(ENTS)))


daemon.journal = journal_stand_in
daemon.thin_note = lambda *a, **k: None
NUM = [0]


def obj():
    NUM[0] += 1
    oid = "%040x" % (0xb7f000 + NUM[0])
    p = os.path.join(FS.root, daemon.obj_name(oid))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    chunk = os.urandom(MB)                      # incompressible, in case the mount compresses
    with open(p, "wb") as f:
        for _ in range(COPY // MB):
            f.write(chunk)
    return "o:" + oid


def file_with(h, count, t0):
    return [{"op": "change", "fs": MNT, "h": h, "before": obj(), "n": int(t0) * 100 + i, "t": t0 + i,
             "path": "/home/p/" + h} for i in range(count)]


def settle():
    sysx.syncfs(FS.sfd)
    last, same_since, end = FS.free(), time.monotonic(), time.monotonic() + 60
    while time.monotonic() < end:
        time.sleep(0.25)
        f = FS.free()
        if f != last:
            last, same_since = f, time.monotonic()
        elif time.monotonic() - same_since >= 2.0:
            break
    return last


def in_obj(e):
    try:
        return os.stat(daemon.obj_path(e["before"]), dir_fd=FS.sfd, follow_symlinks=False).st_blocks * 512
    except OSError:
        return 0


def phase(tag, h, t0):
    ents = file_with(h, 4, t0)
    ENTS[:] = ents
    f0 = settle()
    one = in_obj(ents[1])
    FS.floor = f0 + one // 2                    # one in-between picture makes the room, exactly
    FS.dry_until = 0.0
    n1 = daemon.relieve(FS, 0, None)
    landed = daemon.drop_wait(FS, 30)
    tl = time.monotonic()
    rs_at = daemon.room_soon(FS)
    n2 = daemon.relieve(FS, 0, None)            # the next open that asks for this room, right after the landing
    daemon.drop_wait(FS, 30)
    check(tag + "1_first_relieve_lets_one_go", n1 == 1 and landed,
          "%d let go (floor = free %d + %d); unlink landed %s" % (n1, f0, one // 2, landed))
    rows, low, t_rise = [], [], None
    prev = None
    end = tl + 45
    while time.monotonic() < end:
        f, rs = FS.free(), daemon.room_soon(FS)
        left = sum(in_obj(e) for e in ents[1:3])
        t = time.monotonic() - tl
        cur = (f, rs, left)
        if cur != prev:
            rows.append("  %6.2f s free %d room_soon %d in_obj %d" % (t, f, rs, left))
            prev = cur
        if rs < FS.floor:
            low.append((round(t, 2), rs))
        if f >= f0 + one * 9 // 10:
            t_rise = t
            break
        time.sleep(0.05)
    print("info %s timeline (s after the unlink landed; floor %d):" % (tag, FS.floor))
    print("\n".join(rows), flush=True)
    lag = t_rise if t_rise is not None else -1.0
    print("info %s lag=%.2f s (unlink landed -> free rose by the copy; -1 = not within 45 s); room_soon right "
          "after landing %d (floor %d)%s" % (tag, lag, rs_at, FS.floor,
                                            "; window not met this run, %s2/%s3 prove nothing" % (tag, tag)
                                            if 0 <= lag < 0.2 else ""), flush=True)
    check(tag + "2_second_relieve_right_after_landing_lets_none_go", n2 == 0,
          "%d more let go %.2f s after the unlink landed (room_soon then %d, floor %d)"
          % (n2, time.monotonic() - tl if n2 else 0.0, rs_at, FS.floor))
    check(tag + "3_room_soon_never_below_floor_until_free_rose", not low,
          "%d samples below the floor, first %s" % (len(low), low[:3]))
    return t_rise is not None


phase("a", "aa", 10.0)
real_sync_later = daemon.sync_later


def held_sync_later(fs):
    """STAND-IN: a syncfs of another disk ahead of this one, HOLD s."""
    threading.Thread(target=lambda: (time.sleep(HOLD), real_sync_later(fs)), daemon=True).start()


daemon.sync_later = held_sync_later
rose = phase("b", "bb", 20.0)
daemon.sync_later = real_sync_later
daemon.sync_wait(HOLD + 30)
FS.dry_until = 0.0
n3 = daemon.relieve(FS, 0, None)
daemon.drop_wait(FS, 30)
check("c1_CONTROL_after_free_rose_relieve_lets_none_go", rose and n3 == 0,
      "free rose within 45 s: %s; %d let go (free %d, floor %d)" % (rose, n3, FS.free(), FS.floor))
print("%d ok, %d failed%s" % (nok[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
