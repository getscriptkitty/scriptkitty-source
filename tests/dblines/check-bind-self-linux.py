#!/usr/bin/env python3
"""Linux engine, the saveoff VM gate's finding (1 Dec, from-pi/saveoff-gate-20261201.md, 'Correction, kept'): with
`mount --bind / /mnt/rootview` (same ext4), the first look went through the bind mount too: 255,932 files walked for
126,046, 1.6 GB, and the OOM killer.  A dev check does not stop it (the same disk has the same device number).

Now scan_dir skips every mount point inside the walk (mounts_under, from /proc/self/mountinfo), and, as a backstop
for a view mountinfo does not show, a folder whose handle it has already met in the same walk (a folder has one
name, so the same handle twice is a second view).

b1  the walk with the covered top bound onto a folder inside itself counts what it counts with no bind
b2  the top folder keeps no parent: its place is not written over by its second name (on main the bind's root has
    the top's handle, so the top became a child of mnt/ and dir_path went round in a circle; read here by a
    bounded walk up the parents, never dir_path itself)
b3  a folder the rules leave alone is not walked through its second name either
b4  every name learned is under its real path (what a go-back uses), none under the bind
b5  the walk's Python memory peak with the bind is about the no-bind peak (at most 1.25 times)
b6  backstop: with mountinfo hidden from the walk (mounts_under answers nothing), b1, b2 and b4 still hold
b7  the mount point's own name (mnt/view) is learned, with the handle of the folder underneath (the one the no-bind
    walk learns), not the mount's top; the walk does not go in (b1)
m1  (measure, always ok) Python memory peak per walked file, no bind, small files (packed data not kept here)

Runs on the Pi, no VM: in a mount namespace of its own (and a user namespace when not root), so the bind is never
seen outside this check.  SKIP when this place gives no namespaces (bubblewrap without them).
REAL: skd/daemon.py scan_dir, mounts_under; skd/sysx.py.  STAND-IN: the disk (FakeFS over a temp folder, as in
check-dir-noatime-linux.py); a bind of the top folder onto top/mnt/view stands in for / on /mnt/rootview.
CONTROL: on main b1, b2, b3, b4 fail (and b6, there being no backstop); b5 may fail too.
The real go-back after a restart through the real path is the VM gate's row, on a real disk.
"""
import ctypes, os, sys, tempfile, shutil, tracemalloc

libc = ctypes.CDLL(None, use_errno=True)
CLONE_NEWNS, CLONE_NEWUSER = 0x00020000, 0x10000000
MS_BIND, MS_REC, MS_PRIVATE = 4096, 16384, 1 << 18


def skip(why):
    print("SKIP: " + why)
    sys.exit(0)


uid, gid = os.getuid(), os.getgid()
flags = CLONE_NEWNS | (0 if uid == 0 else CLONE_NEWUSER)
if libc.unshare(flags) != 0:
    skip("no mount namespace here (unshare: %s), so no bind mount can be made without touching this machine"
         % os.strerror(ctypes.get_errno()))
if uid != 0:
    try:
        with open("/proc/self/setgroups", "w") as f:
            f.write("deny")
        with open("/proc/self/uid_map", "w") as f:
            f.write("0 %d 1" % uid)
        with open("/proc/self/gid_map", "w") as f:
            f.write("0 %d 1" % gid)
    except OSError as e:
        skip("the user namespace would not map this user (%s)" % e)
if libc.mount(b"none", b"/", None, MS_REC | MS_PRIVATE, None) != 0:
    skip("could not make the mounts private in the new namespace (%s)" % os.strerror(ctypes.get_errno()))

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = os.path.realpath(tempfile.mkdtemp(prefix="bindself."))
TOP = W + "/top"
VIEW = TOP + "/mnt/view"
SKIPD = TOP + "/skip"
os.makedirs(VIEW)
os.makedirs(SKIPD)
NF = 0
for i in range(40):
    d = "%s/d%02d/e%d" % (TOP, i, i % 3)
    os.makedirs(d)
    for j in range(50):
        with open("%s/f%d" % (d, j), "w") as fh:
            fh.write("x" * 100)
        NF += 1
for j in range(300):
    with open("%s/s%d" % (SKIPD, j), "w") as fh:
        fh.write("y" * 100)


class FakeFS:
    tag, cow, type, old = b"\x00", False, "ext4", None

    def __init__(self):
        self.dev = os.stat(TOP).st_dev
        self.mnt = TOP
        self.n = 0

    def pack_put(self, data):
        self.n += 1
        return "p:%d" % self.n                          # the data is not kept: the engine's own memory is measured


daemon.log = lambda *a, **k: None
daemon.lease_want = lambda *a, **k: None


def walk():
    """A fresh state, the rules leaving skip/ alone, then the first look over TOP. -> (count, peak bytes, S, top_hk)"""
    daemon.S = daemon.State()
    S = daemon.S
    S.rules = [(SKIPD, (False, None))]
    fs = FakeFS()
    top_hk = fs.tag + X.handle_of(path=TOP)
    S.dirs[top_hk] = [None, TOP, True, os.stat(TOP).st_mtime_ns]
    tracemalloc.start()
    try:
        n = daemon.scan_dir(fs, TOP, top_hk)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return n, peak, S, top_hk


def up(S, hk, limit=1000):
    """The path of a folder by following its parents, at most limit steps (None: a circle, or a missing parent)."""
    parts, cur = [], hk
    for _ in range(limit):
        d = S.dirs.get(cur)
        if d is None:
            return None
        if d[0] is None:
            return os.path.join(d[1], *reversed(parts)) if parts else d[1]
        parts.append(d[1])
        cur = d[0]
    return None


def places(S):
    """Every learned name's full path, by the bounded walk up its folder."""
    out = []
    for (dhk, name) in list(S.names):
        p = up(S, dhk)
        out.append(None if p is None else os.path.join(p, name))
    return out


n0, peak0, S0, th0 = walk()
check("m1_measure: Python memory peak per walked file, no bind", True,
      "%d files, peak %d bytes, %.0f bytes a file" % (n0, peak0, peak0 / max(n0, 1)))

if libc.mount(TOP.encode(), VIEW.encode(), None, MS_BIND, None) != 0:
    shutil.rmtree(W, ignore_errors=True)
    skip("the bind mount was refused here (%s)" % os.strerror(ctypes.get_errno()))
try:
    mi = daemon.mounts_under(TOP) if hasattr(daemon, "mounts_under") else None
    print("     mounts_under(TOP) = %s" % (mi,))
    n1, peak1, S1, th1 = walk()
    check("b1_count_same: the walk with the bind counts what it counts without it", n1 == n0 == NF,
          "no bind %d, bind %d, files made %d" % (n0, n1, NF))
    check("b2_top_keeps_no_parent: the top folder's place is not written over by its second name",
          S1.dirs[th1][0] is None and up(S1, th1) == TOP, "top entry %s" % (S1.dirs[th1][:2],))
    walked_skip = sum(1 for (dhk, nm) in S1.names if nm.startswith("s") and nm[1:].isdigit())
    check("b3_left_alone_stays_alone: no file of skip/ learned, by either name", walked_skip == 0,
          "%d names of skip/ files learned" % walked_skip)
    pl = places(S1)
    bad = [p for p in pl if p is None or p.startswith(VIEW + "/")]
    check("b4_real_paths: every name learned is under its real path, none under the bind, none in a circle",
          not bad and len(pl) == len(places(S0)), "%d names (no bind %d), %d bad, first %s"
          % (len(pl), len(places(S0)), len(bad), bad[:2]))
    check("b5_memory_same: the walk's peak with the bind is at most 1.25 times the no-bind peak",
          peak1 <= peak0 * 1.25, "no bind %d bytes, bind %d bytes (%.2fx)" % (peak0, peak1, peak1 / max(peak0, 1)))
    mnt_hk = b"\x00" + X.handle_of(path=TOP + "/mnt")
    v0, v1 = S0.names.get((mnt_hk, "view")), S1.names.get((mnt_hk, "view"))
    check("b7_mount_point_learned: mnt/view is learned with the folder underneath's handle, not the mount's top",
          v0 is not None and v1 == v0 and v1 != th1 and S1.dirs.get(v1, [None])[0] == mnt_hk,
          "no bind %s, bind %s, top %s, unlearned %d" % (v0 and v0.hex()[:16], v1 and v1.hex()[:16], th1.hex()[:16],
                                                       S1.stats.get("mount_points_unlearned", 0)))
    if hasattr(daemon, "mounts_under"):
        keep = daemon.mounts_under
        daemon.mounts_under = lambda top: set()
        try:
            n2, peak2, S2, th2 = walk()
        finally:
            daemon.mounts_under = keep
        bad2 = [p for p in places(S2) if p is None or p.startswith(VIEW + "/")]
        check("b6_backstop: with the mount table hidden from the walk, the count, the top's place and the paths hold",
              n2 == n0 and S2.dirs[th2][0] is None and not bad2, "count %d, top entry %s, %d bad paths"
              % (n2, S2.dirs[th2][:2], len(bad2)))
    else:
        check("b6_backstop: with the mount table hidden from the walk, the count, the top's place and the paths hold",
              False, "no mounts_under here")
    # b8: the child that reads the folders under the mounts hangs on a lock another thread held at the fork (as the
    # events or statesave thread may); the walk still ends, counts the same, and leaves the mount point unlearned.
    import threading, time
    if hasattr(X, "COVERED_WAIT"):
        kw, held, taken, release = X.COVERED_WAIT, threading.Lock(), threading.Event(), threading.Event()
        X.COVERED_WAIT, X._covered_stuck_until = 1.0, 0.0
        th = threading.Thread(target=lambda: (held.acquire(), taken.set(), release.wait(), held.release()), daemon=True)
        th.start()
        taken.wait()
        X._covered_child_hook = lambda: held.acquire()
        try:
            t0 = time.monotonic()
            n8, peak8, S8, th8 = walk()
            took8 = time.monotonic() - t0
        finally:
            X._covered_child_hook, X.COVERED_WAIT, X._covered_stuck_until = None, kw, 0.0
            release.set()
            th.join()
        bad8 = [p for p in places(S8) if p is None or p.startswith(VIEW + "/")]
        try:
            os.waitpid(-1, os.WNOHANG)
            left8 = True
        except ChildProcessError:
            left8 = False
        check("b8_stuck_child: a child hung on a lock held at the fork, the walk ends, counts the same, mnt/view unlearned",
              n8 == n0 and took8 < 1.0 + 30 and S8.stats.get("mount_points_unlearned", 0) >= 1 and not bad8
              and not left8, "count %d (no bind %d), %.1f s, unlearned %d, %d bad paths, child left %s"
              % (n8, n0, took8, S8.stats.get("mount_points_unlearned", 0), len(bad8), left8))
    else:
        check("b8_stuck_child: the walk has a time limit on the covered_dirs child", False, "no COVERED_WAIT")
finally:
    libc.umount2(VIEW.encode(), 2)
    shutil.rmtree(W, ignore_errors=True)

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
