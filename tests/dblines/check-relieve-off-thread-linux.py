#!/usr/bin/env python3
"""Linux engine, relieve stall (the twin of the save stall of 1 Dec): when a disk was nearly full, relieve() let go of
in-between copies and then ran syncfs on the events thread, so every open of a covered file waited until the whole
disk was written out.  Now the syncfs runs on a thread of its own (sync_later) and relieve() comes back at once.

r1  in-between copies let go while syncfs is held 2 s: relieve() comes back in under 0.5 s, having let go of 2
r2  the syncfs it asked for still runs, on that disk's store folder, after relieve() came back
r3  the newest copy of the file whose next copy waits for the room (relieve's second loop) is let go while syncfs is
    held 2 s: relieve() comes back in under 0.5 s, and that syncfs runs after it
r4  three asks made while one syncfs is held are folded: they come back at once, and when sync_wait() says done
    every ask has run in at most two more passes
r5  CONTROL: with drop_later put back to an unlink and a syncfs on the calling thread (as on main), the same
    relieve() takes the whole held second, so r1's check can fail
r6  sk free (free_kept) lets go of a file's copies while syncfs is held 2 s: it comes back in under 0.5 s, having
    let go of all 3, and that disk's syncfs runs after it
r7  a big copy (SK_RT_BIG_MB, 256 MB by default) is let go while its unlink is held 2 s (the D state of the relieve
    gate, 2 Dec): relieve() comes back in under 0.5 s; the calling thread then sits in poll and is never seen in
    unlinkat (read from /proc/self/task/<tid>/syscall); the unlink ran once, on the "drop" thread
r8  while that unlink is on its way, room_soon() counts the copy's bytes and fs.free() does not yet
r9  tmp/ is empty after a start: a copy left in tmp/ (a power cut before its unlink) is gone after the real
    start-up clear (FS.tmp_clear, which FS.__init__ calls)
r10 a copy let go while a syncfs of the same disk is held 3 s is unlinked in under 1 s: drops never wait behind a
    syncfs (re-gate 3 Dec, finding A: 23 to 31 s there, and the go-back's drop_wait with them)
r11 the calling thread makes no rename at all: the copy is unlinked straight from obj/ on the "drop" thread
    (re-gate 3 Dec, finding B: let_go's rename into tmp/ sat 3.87 s in __ext4_find_entry)
r12 a copy whose "released" line is written but whose unlink never landed (a stop in between) is asked for again
    by the next relieve() and unlinked

Runs on the Pi, no VM, no root.
REAL: skd/daemon.py relieve() and its let_go, drop_later, sync_later, sync_wait, the "drop" and "syncfs" threads;
real files unlinked in
a temp store; a real syncfs after the hold.
STAND-IN: sysx.syncfs is held for a set time (a slow disk).  read_journal, journal and thin_note are stand-ins (the
diary is not what this row is about).  fs.free() is BASE plus the bytes of the copies already unlinked (not those
still in tmp/); for r1-r6 it first waits for the unlinks asked for (drop_wait), so the counts there do not race the
"drop" thread.  os.unlink of a let-go copy is held UHOLD seconds in r7 (a slow disk).  fs.tmp and fs.tmp_clear are
the real FS methods.
CONTROL: on main before this change r1, r2 and r3 fail (relieve() comes back only after the held syncfs).
"""
import inspect, os, platform, select, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx

fails, nok = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if ok:
        nok[0] += 1
    else:
        fails.append(name)


sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import blocks_now                              # noqa: E402  the stand-in disk counts st_blocks right after a write
BASE_DIR = blocks_now.base()
if BASE_DIR is None:
    print("SKIP no folder here counts a file's blocks as it is written (blocks_now.py): the stand-in disk cannot be measured")
    sys.exit(0)
W = tempfile.mkdtemp(prefix="relievestall.", dir=BASE_DIR)
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
BASE = 0                           # bytes; set before each row so the room is short by what the row needs
BIG = int(os.environ.get("SK_RT_BIG_MB") or 256) << 20


class FakeFS:
    tag, cow, type, floor, idx = b"\x00", False, "ext4", 100, 0
    mnt, root = MNT, MNT + "/.sk"
    dry_until = dry_from = 0.0

    def __init__(self):
        self.sfd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.objs = []
        self.size_of = {}
        self.tmpn = 0
        self.settle = True

    tmp = daemon.FS.tmp                # REAL: the name a let-go copy is moved to
    tmp_clear = daemon.FS.tmp_clear    # REAL: what a start does to tmp/

    def gained(self):
        """The bytes of this test's copies no longer in obj/ (moved to tmp/ or unlinked)."""
        return sum(self.size_of[o] for o in self.objs
                   if not os.path.exists(os.path.join(self.root, daemon.obj_path(o))))

    def on_way(self):
        """The bytes still in tmp/ (moved there, not yet unlinked)."""
        t = 0
        for n in os.listdir(self.root + "/tmp"):
            try:
                t += os.stat(os.path.join(self.root, "tmp", n)).st_blocks * 512
            except OSError:
                pass
        return t

    def free(self):
        """STAND-IN: the room is BASE plus the bytes of the copies of this test already unlinked.  The "drop" thread
        reads free() around each unlink (what the disk did not count); there it never waits for itself."""
        if self.settle and threading.current_thread().name != "drop":
            daemon.drop_wait(self, 15)
        return BASE + self.gained() - self.on_way()


FS = FakeFS()
daemon.S = daemon.State()
S = daemon.S
S.fss = [FS]
daemon.log = lambda *a, **k: None
ENTS, RELEASED = [], []
daemon.read_journal = lambda: list(ENTS)
daemon.journal = lambda op, path, who, **kw: RELEASED.append((op, path, kw.get("ref")))
daemon.thin_note = lambda *a, **k: None

REAL_SYNCFS = sysx.syncfs
HOLD = [0.0]
SYNCS = []
SL = threading.Lock()


def syncfs_stand_in(fd):
    """STAND-IN for a slow disk: syncfs takes HOLD seconds, then the real one runs."""
    time.sleep(HOLD[0])
    REAL_SYNCFS(fd)
    with SL:
        SYNCS.append((fd, time.monotonic()))


sysx.syncfs = syncfs_stand_in
NUM = [0]


def obj(size):
    NUM[0] += 1
    oid = "%040x" % (0xabc000 + NUM[0])
    p = os.path.join(FS.root, daemon.obj_name(oid))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        if size > (1 << 20):
            os.posix_fallocate(f.fileno(), 0, size)      # real blocks, no 256 MB string in memory
        else:
            f.write(b"k" * size)
    FS.size_of["o:" + oid] = os.stat(p).st_blocks * 512
    FS.objs.append("o:" + oid)
    return "o:" + oid


def file_with(h, count, size, t0):
    out = []
    for i in range(count):
        b = obj(size)
        out.append({"op": "change", "fs": MNT, "h": h, "before": b, "n": int(t0) * 100 + i, "t": t0 + i,
                    "path": "/home/p/" + h})
    return out


def drain():
    daemon.drop_wait(FS, 15)                       # the "drop" thread asks the syncfs once its unlinks are through
    w = getattr(daemon, "sync_wait", None)
    return w(15) if w else True


def timed(*a):
    t0 = time.monotonic()
    n = daemon.relieve(*a)
    return n, time.monotonic() - t0, t0


# r1, r2: the in-between loop
ENTS[:] = file_with("aa", 5, 1000, 10.0)
ONE = FS.size_of[ENTS[1]["before"]]
BASE = FS.floor - 2 * ONE          # two in-between copies make the room, one does not
HOLD[0] = 2.0
del SYNCS[:]
n, took, t0 = timed(FS, 0, None)
check("r1_relieve_does_not_wait_for_syncfs", took < 0.5 and n == 2,
      "came back after %.2f s with %d let go (syncfs held %.1f s)" % (took, n, HOLD[0]))
drained = drain()
after = [s for s in SYNCS if s[0] == FS.sfd and s[1] > t0 + took]
check("r2_its_syncfs_still_runs_after", drained and len(after) >= 1,
      "written out %d time(s) after relieve came back; done %s" % (len(after), drained))

# r3: the second loop (the newest copy of the file whose own next copy waits for the room)
ENTS[:] = file_with("bb", 2, 64 << 10, 20.0)
del SYNCS[:]
n, took, t0 = timed(FS, 1000, "bb")
drained = drain()
after = [s for s in SYNCS if s[0] == FS.sfd and s[1] > t0 + took]
check("r3_second_loop_does_not_wait_for_syncfs", took < 0.5 and n == 1 and drained and len(after) >= 1,
      "came back after %.2f s with %d let go; written out after it %d time(s)" % (took, n, len(after)))

# r4: asks folded
sl = getattr(daemon, "sync_later", None)
if sl is None:
    check("r4_asks_are_folded", False, "there is no sync_later")
else:
    del SYNCS[:]
    HOLD[0] = 1.0
    t0 = time.monotonic()
    for _ in range(3):
        sl(FS)
    asked = time.monotonic() - t0
    drained = drain()
    check("r4_asks_are_folded", asked < 0.2 and drained and 1 <= len(SYNCS) <= 2,
          "3 asks took %.3f s; %d syncfs pass(es); done %s" % (asked, len(SYNCS), drained))

# r6: sk free (free_kept) on the events thread
daemon.fs_by_mnt = lambda m: FS
ENTS[:] = file_with("dd", 3, 1000, 40.0)
HOLD[0] = 2.0
del SYNCS[:]
t0 = time.monotonic()
rep = daemon.free_kept("/home/p/dd")
took = time.monotonic() - t0
drained = drain()
after = [s for s in SYNCS if s[0] == FS.sfd and s[1] > t0 + took]
check("r6_sk_free_does_not_wait_for_syncfs",
      took < 0.5 and rep.get("ok") and rep.get("freed") == 3 and drained and len(after) >= 1,
      "came back after %.2f s, freed %s; written out after it %d time(s)" % (took, rep.get("freed"), len(after)))
HOLD[0] = 0.0

# r7, r8: a big copy's unlink held; the calling thread stays in poll
SYSNR = {"x86_64": ({263}, {7, 271}), "aarch64": ({35}, {73}), "armv7l": ({328}, {168, 336}),
         "armv6l": ({328}, {168, 336})}.get(platform.machine())
UHOLD = [0.0]
UNLINKS = []
REAL_UNLINK = os.unlink


def unlink_stand_in(path, *a, dir_fd=None, **k):
    """STAND-IN for a slow disk: the unlink of a let-go copy takes UHOLD seconds, then the real one runs."""
    if dir_fd == FS.sfd and isinstance(path, str) and path.startswith(("obj/", "tmp/")):
        UNLINKS.append((threading.get_ident(), threading.current_thread().name, path))
        time.sleep(UHOLD[0])
    return REAL_UNLINK(path, *a, dir_fd=dir_fd, **k)


RENAMES = []
REAL_RENAME = os.rename


def rename_stand_in(src, dst, *a, **k):
    RENAMES.append((threading.get_ident(), threading.current_thread().name, src, dst))
    return REAL_RENAME(src, dst, *a, **k)


os.unlink = unlink_stand_in
os.rename = rename_stand_in
ENTS[:] = file_with("ee", 1, 1000, 50.0) + file_with("ee", 1, BIG, 51.0)
ENTS[1]["n"] += 1
BIG_B = FS.size_of[ENTS[1]["before"]]
FS.settle = False
BASE = FS.floor - FS.gained() - BIG_B // 2      # short of room; the big copy makes it, the small one alone does not
UHOLD[0] = 2.0
del UNLINKS[:]
me, tid = threading.get_ident(), threading.get_native_id()
seen, stop = [], threading.Event()


def sample():
    while not stop.is_set():
        try:
            with open("/proc/self/task/%d/syscall" % tid) as f:
                seen.append(f.read().split()[0])
        except (OSError, IndexError) as ex:
            seen.append("unreadable:%s" % getattr(ex, "errno", ""))
        time.sleep(0.005)


sp = threading.Thread(target=sample, daemon=True)
sp.start()
n, took, t0 = timed(FS, 1000, "ee")
BIG_AT = os.path.join(FS.root, daemon.obj_path(ENTS[1]["before"]))
on_way = (BIG_B if os.path.exists(BIG_AT) else 0, FS.free(), daemon.room_soon(FS), getattr(FS, "drop_n", 0))
select.poll().poll(int(UHOLD[0] * 1000) + 500)  # the events thread's own wait
stop.set()
sp.join(2)
landed = daemon.drop_wait(FS, 15)
nums = [x for x in seen if x.lstrip("-").isdigit()]
if SYSNR is None or not nums:
    in_unlink, in_poll, how = False, True, "syscall not read (%s, %d samples, %s)" % (
        platform.machine(), len(seen), seen[:1])
else:
    in_unlink = any(int(x) in SYSNR[0] for x in nums)
    in_poll = any(int(x) in SYSNR[1] for x in nums)
    how = "%d samples, %d in poll, %d in unlinkat" % (len(seen), sum(1 for x in nums if int(x) in SYSNR[1]),
                                                      sum(1 for x in nums if int(x) in SYSNR[0]))
check("r7_big_unlink_never_on_the_calling_thread",
      took < 0.5 and n == 1 and landed and not in_unlink and in_poll and len(UNLINKS) == 1
      and UNLINKS[0][0] != me and UNLINKS[0][1] == "drop",
      "came back after %.2f s with %d let go (unlink held %.1f s); %s; unlinks %s; landed %s"
      % (took, n, UHOLD[0], how, [(u[1], u[2]) for u in UNLINKS], landed))
check("r8_room_soon_counts_the_copy_on_its_way",
      on_way[3] == 1 and on_way[0] == BIG_B and on_way[2] - on_way[1] == BIG_B,
      "still in obj/ %d bytes, free %d, room_soon %d, drops on their way %d (copy %d bytes)"
      % (on_way[0], on_way[1], on_way[2], on_way[3], BIG_B))
check("r11_no_rename_on_the_calling_thread",
      not [r for r in RENAMES if r[0] == me] and not os.listdir(FS.root + "/tmp"),
      "renames %s; tmp/ now %s" % ([(r[1], r[2], r[3]) for r in RENAMES], os.listdir(FS.root + "/tmp")))
UHOLD[0] = 0.0
os.unlink = REAL_UNLINK
os.rename = REAL_RENAME
FS.settle = True

# r9: tmp/ empty after a start
with open(os.path.join(FS.root, FS.tmp()), "wb") as f:
    f.write(b"k" * 4096)                           # a let-go copy a power cut left before its unlink
left = len(os.listdir(FS.root + "/tmp"))
FS.tmp_clear()
called = "self.tmp_clear()" in inspect.getsource(daemon.FS.__init__)
check("r9_tmp_is_empty_after_a_start", left == 1 and os.listdir(FS.root + "/tmp") == [] and called,
      "%d left before, %d after; FS.__init__ calls tmp_clear: %s" % (left, len(os.listdir(FS.root + "/tmp")), called))

# r10: a drop never waits behind a syncfs of its disk
ENTS[:] = file_with("ff", 3, 1000, 60.0)
MID = FS.size_of[ENTS[1]["before"]]
FS.settle = False
BASE = FS.floor - FS.gained() - MID                # the middle copy makes the room, exactly
HOLD[0] = 3.0
daemon.sync_later(FS)
time.sleep(0.3)                                    # the "syncfs" thread is now inside the held syncfs
n, took, t0 = timed(FS, 0, None)
landed = daemon.drop_wait(FS, 1.0)
waited = time.monotonic() - t0 - took
held_on = not daemon._SYNC_IDLE.is_set()
check("r10_drop_does_not_wait_behind_a_syncfs", n == 1 and landed and waited < 1.0 and held_on,
      "%d let go; unlinked %s after %.2f s, while the 3 s syncfs was still on its way: %s" % (n, landed, waited, held_on))
FS.settle = True
HOLD[0] = 0.0
drain()

# r12: a copy whose "released" line was written but whose unlink never landed is asked for again
ENTS[:] = file_with("gg", 3, 1000, 70.0)
LEFT = ENTS[1]
LEFT_AT = os.path.join(FS.root, daemon.obj_path(LEFT["before"]))
ENTS.append({"op": "released", "ref": LEFT["n"], "fs": MNT, "thin": True, "path": LEFT["path"]})
BASE = FS.floor - FS.gained() - 1                  # short by a byte: the left-over copy's own room covers it
n, took, t0 = timed(FS, 0, None)
daemon.drop_wait(FS, 15)
check("r12_left_over_copy_is_unlinked_by_the_next_relieve", n == 0 and not os.path.exists(LEFT_AT),
      "%d let go; the left-over copy still there: %s" % (n, os.path.exists(LEFT_AT)))

# r5: CONTROL
saved = daemon.drop_later


def inline_drop(fs, name, nb):
    """As on main: the unlink and the syncfs on the calling thread."""
    os.unlink(name, dir_fd=fs.sfd)
    sysx.syncfs(fs.sfd)
    return True


daemon.drop_later = inline_drop
ENTS[:] = file_with("cc", 5, 1000, 30.0)
BASE = -(1 << 50)                  # still short of room, so relieve lets go again
HOLD[0] = 1.0
n, took, t0 = timed(FS, 0, None)
daemon.drop_later = saved
check("r5_CONTROL_syncfs_on_the_calling_thread_is_seen", took >= 1.0 and n >= 1,
      "on the calling thread relieve took %.2f s with %d let go: r1's check can fail" % (took, n))
drain()
import shutil
os.close(FS.sfd)
shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d failed%s" % (nok[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
