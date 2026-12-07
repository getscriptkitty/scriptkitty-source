#!/usr/bin/env python3
"""skd: the ScriptKitty service. Keeps a way back for every file on the local disks. See DESIGN.md.

How a file is held (nothing here reads command text, asks a model, or needs the agent to cooperate):
  small  (up to 4 KB)      a real copy in an hourly pack file. Never linked: a second link breaks cron and
                           link-count locks.
  shadow (4 KB .. 64 KB, and any size on btrfs/xfs)
                           a separate copy in the store (a free clone on btrfs/xfs).
  tracker (over 64 KB, and every file over 4 KB that was already there when we started)
                           a second hard-link name in the store, named after the file's own kernel identity.
                           It follows the bytes, so a file deleted while still being written comes back whole,
                           and bringing it back is one link call at any size.
One kernel hook (fanotify open-permission) makes an opener wait while we take a shadow of a file that is
about to be written and has none. Folder opens wait until we have caught up, so `rm -rf` cannot outrun us.
The diary (journal.jsonl) is a pure log; undo replays it backwards, and is itself recorded.

Threads: "perm" answers the kernel and NEVER opens a file or takes a lock another thread holds while
opening one. "events" (the main thread) owns the name maps, the diary order and every undo. A small pool
takes the pictures. "syncfs" writes a disk out after relieve() lets copies go, so the events thread never
waits on a slow disk for it. "drop" unlinks the copies relieve() let go of, on its own, never behind a syncfs.
Two tiny forked processes outside kill the service if it stops answering.
"""
import subprocess
subprocess._USE_VFORK = False          # Python would otherwise start programs while holding its global lock,
subprocess._USE_POSIX_SPAWN = False    # and the child's first open would wait for us forever (measured: probe run 1)
import array, base64, bisect, collections, errno, fcntl, gc, hashlib, heapq, itertools, json, marshal, os, queue, re, shlex, select, shutil, signal, socket, stat, struct, sys, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor
# Everything the service imports later, inside a function, is loaded here, before the kernel hook exists.  A module
# loaded later opens its file on a disk we may cover, and that open waits for the perm thread's answer.  A compiled
# one (.so) is opened by dlopen, which Python runs WITHOUT letting go of its global lock, so the perm thread can
# never answer it: the service stops answering every open until the watchdog kills it.  Measured on a real Linux PC,
# 6 Dec (Python 3.14.4, where hmac loads _hmac.so; on 3.13 it loads only hmac.py): the first preview or go-back of
# every start, at _promise_mac's "import hmac", main thread in fanotify_get_response, every other thread waiting
# for the lock, killed 3 s later, 13 times of 13.  Same family as subprocess._USE_VFORK above.
import grp, hmac, pickle, pwd, zlib
try:
    import tomllib
except ImportError:
    tomllib = None
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sysx as X
try:
    import adapters
    ADAPTER_ERR = None
except Exception:
    adapters, ADAPTER_ERR = None, traceback.format_exc()
if adapters:
    try:
        import cloud           # adapters imports it at a go-back's end (undo_settle): loaded now, before the hook (above)
    except Exception:
        pass

VERSION = "0.2"
DB_LINE, DB_OWN = "db.change", "db.own"      # adapters.DB_LINE / DB_OWN: a database change as a line of the diary
CONF_PATH = "/etc/scriptkitty/config.toml"
SOCK_PATH = os.environ.get("SK_SOCK", "/run/scriptkitty.sock")
RUN_DIR = "/run/scriptkitty"
SELF = os.getpid()
NULLFD = os.open("/dev/null", os.O_RDWR | os.O_CLOEXEC)
SMALL = 4096                 # up to here: copied into a pack
CMP_MAX = 1 << 20            # up to here "unchanged?" is settled by comparing bytes, not stamps
# A put-back is checked against the copy it chose (a rule since 16 Nov: never say "back" for a wrong copy).  Up to
# this size both files are read once, streaming, and their sha256 compared; above it reading both again would double
# a big put-back, so only the size and the modified-time are compared.  That is the honest limit of the check.
VERIFY_HASH_MAX = 256 << 20
WD_SECONDS = 3.0             # the outside watchdog kills us after this long without an answer
GAP = 4.0                    # seconds of quiet that end one group in `sk list`
def _coarse_tick():
    """The kernel stamps a file's modified-time and changed-time from its coarse clock, which moves once per
    timer tick (clock_getres of CLOCK_REALTIME_COARSE: 4 ms at HZ=250, 10 ms at HZ=100)."""
    try:
        return max(time.clock_getres(5), 0.001)          # 5 = CLOCK_REALTIME_COARSE on Linux
    except (OSError, ValueError, AttributeError):
        return 0.01


# A diary time is the file's own stamp, which is what the coarse clock read: the real moment of the change lies
# between that stamp and one tick after it (measured on a real VM, 22 Nov: the stamp was 0.4 to 5.3 ms BEFORE the
# real moment in 24 of 24 deletes, 3 KB to 3 MB alike).  Stamped as it stands, `sk back @T` with T read in the same
# breath as a change, up to a tick before it, took the change for older than T and put nothing back.  So the stamp
# is moved forward by two ticks (one for the clock, one for a tick that came late); journal() never lets a line
# be later than the moment it is written, and floors it by the last caught-up moment.  A change a program makes a
# tick or less BEFORE T is therefore a change after T for `sk back`: a time closer than that to a change cannot be
# told from it.
SLACK = max(2 * _coarse_tick(), 0.008)
DATA_OPS = {"create", "mkdir", "delete", "rmdir", "change", "rename", "attr", "xattr"}
# L3 (Duet's audit, 28 Nov): a line less than SLACK after the time asked for may be a change made just BEFORE it (its
# stamp is up to a tick early), so `sk back @T` cannot tell which side of T it is on.  Before this such a line was
# undone as if after T: a file made 0.2 to 5.1 ms before T was taken away, and one deleted later stayed gone, its
# make-and-delete pair left out as if it had never been there, named nowhere, exit 0.  Now every such line (pick:
# "edge") names its file NOT CHECKED (run_undo).  A file made there is not taken away, since it may have been there
# at T (and when it was deleted later, the delete is undone: it comes back); any other line there is undone as
# before (a delete in the same breath as T is put back, row l1 of 22 Nov), and said.  The window is from the line's
# "lo" to its time: "lo" is the last moment the queue was empty when that is later than t - SLACK (the change was
# queued after it, so it came after it: journal), else t - SLACK.
EDGE_WHY = {
    "create": "it was made at %s, within %d ms of the time you asked for, closer than the disk's clock can tell apart. "
              "Whether it was there at that time is not known, so it was not taken away",
    "undone": "it was %s at %s, within %d ms of the time you asked for, closer than the disk's clock can tell apart. "
              "Whether that came before that time is not known; it was undone as if it came after",
}
EDGE_VERB = {"delete": "deleted", "rmdir": "removed", "mkdir": "made", "change": "changed", "rename": "moved",
             "attr": "changed", "xattr": "changed"}


def ev_change(st):
    """When a file's content last changed. The modified-time, unless something set it back by hand
    (cp -p, tar, rsync, touch): then the changed-stamp, which a program cannot set."""
    m, c = st.st_mtime, st.st_ctime
    return m if 0 <= c - m < 1.0 else c


def ev_t(st):
    """The diary time of a change to this file: ev_change() moved on by SLACK (see SLACK)."""
    return ev_change(st) + SLACK
STORE_NOTE = """ScriptKitty keeps the old versions of files changed or deleted on this disk here, so they can be
brought back with sk back.

While it keeps them, the room they take is not free. Deleting a file on this disk does not give its room back
until ScriptKitty lets go of the old version: after the keep time, or when asked.

How much it keeps, and for how long:    sk status
To give the room back now:               sudo sk free /the/folder/or/file
Or all of it on this disk, oldest first: sudo sk free --disk /where/this/disk/is/mounted
  (it shows what that costs first; add --yes to do it, or --oldest 500MB to give back only that much)
What is let go of can no longer be brought back. Nothing under this folder can be read or changed by path.
"""
CFG = {"keep_hours": 24.0, "small_file_bytes": 65536, "min_free_percent": 5.0, "hide_store": True,
       "gate_wait_seconds": 5.0, "pkg_wait_seconds": 60.0, "fs_types": ["ext4", "xfs", "btrfs"], "exclude": [], "protect": [],
       "lease_max": 200000, "lease_wait_max_seconds": 300, "lease_wait_seconds": 0, "disks": {}}
EXCLUDES = [
    ("/var/log", "logs change all the time"),
    ("/var/cache", "caches can be made again"),
    ("/var/lib/postgresql", "database files: the database trash can looks after these"),
    ("/var/lib/mysql", "database files: this database is not covered yet"),
    ("/var/lib/docker", "Docker's own bookkeeping, and its images (volumes and container files are kept)"),
    ("/var/lib/containerd", "container runtime bookkeeping"),
    ("/var/lib/scriptkitty", "ScriptKitty's own notes"),
    ("/usr/local/lib/scriptkitty", "ScriptKitty's own program files"),
    ("/var/lib/systemd", "the system's own state"),
    ("/var/lib/apt/lists", "package lists can be downloaded again"),
    ("/var/lib/docker/volumes/metadata.db", "Docker's own index"),
    ("/var/lib/docker/volumes/backingFsBlockDev", "Docker's own device file"),
    ("/swapfile", "swap space"),
    ("/swap.img", "swap space"),           # Ubuntu's own name for it (a real machine, 3 Dec)
    ("/var/swap", "swap space"),           # dphys-swapfile (Raspberry Pi OS, Debian)
    ("/lost+found", "the disk's own recovery folder"),
]
INCLUDES = ["/var/lib/docker/volumes", "/var/lib/docker/overlay2"]
NOLINK = ("/etc/", "/var/spool/")     # never given a second hard-link name at any size (cron, mail, lock-by-link)
UNSUPPORTED = {"vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "nfs", "nfs4", "cifs", "zfs", "f2fs", "ext2", "ext3", "9p"}
MEDIATORS = {"systemd", "dockerd", "containerd", "containerd-shim", "runc", "postgres", "podman", "(sd-rmrf)"}
DESTRUCTIVE = {"delete", "change", "rmdir", "attr", "xattr", "rename"}
QUIET_OPS = {"start", "gap", "undo", "released", "mark", "unprotected", "held", "watch", "unwatch"}
# Red-team finding 7 (VM 115, 26 Nov): one ordinary user exchanged two of their own file names as fast as a loop can
# (17.6 million times in 60 s, measured).  Every move the service read became a "rename" line and a "replaced" line,
# so the diary grew to 118-361 MB in a minute, and every reader that loads the whole diary (sk status, a go-back, the
# start after a restart) then needed about 5 to 10 times that in memory: 1.4 GB on a 2 GB machine, the watchdog
# killed it and the kernel killed 72 other programs.  Now a file or folder that is moved more than CHURN_N times
# within CHURN_S seconds has its further moves followed in memory only (the maps stay right, every move still
# happens and nothing is held up) and, once it stops, the diary gets ONE line per folder that says how many moves in
# which stretch of time were not written down one by one (a "gap" line, kind "fold").  sk status lists it and a
# go-back over that stretch names the folder instead of claiming its names are back.  A move onto a name that was a
# file's last name is still written in full: that is a loss, not a move.
CHURN_N, CHURN_S = 20, 1.0
FOLD_WHY = ("its names were changed %s between %s and %s, faster than they could be written down one by one, "
            "so the names in it were left as they are now")
# Gate R1 (27 Nov): the fold record used to live only in memory until the flood stopped, so a crash, kill -9 or power
# cut while it was open lost it, and a go-back into that stretch answered "ok" with nothing named.  Now the diary
# gets a "fold-open" line BEFORE the first move that is not written one by one, and no change to the name maps made
# after it reaches the disk before that line does (JSYNC); the closing line names it ("open"); a start that finds an
# open one with no close writes the close itself, running to that start.
FOLD_CUT = ("ScriptKitty stopped while this was going on (it did not get to count the moves), so this stretch runs "
            "until it started again")
SELF_ID = "sk"
NO_BEFORE_OFF = "it was changed while ScriptKitty was not running, and no copy from before that exists"
LOST_WHY = "it was changed in a way that could not be saved first"
LOST_SHORT = "that change could not be saved first"
LETGO_WHY = ("the copy of how it was at that moment was let go to make room, and only a newer copy is kept. Putting the "
             "newer one back would not be how it was then, so it was left as it is now")

S = None
WHO = None
PERM_FD = NOTIFY_FD = MOD_FD = -1
MOD_EVERY, MOD_QUIET, MOD_MAX = 0.1, 1.0, 30.0   # content-changed events: read this often; a file counts as quiet after; settle a busy one at least this often
MOD_BURST, MOD_RATE = 10.0, 30.0     # ...but the first few events after a quiet spell are read at once, and then this many times a second
WAKE = 0.001                 # a content-changed event that arrives while we wait for one is taken to be this old at most
MK_SPAN = 0.1                # a file whose making took this long or longer (one MOD_EVERY) gets a diary line for it at its close
OPEN_PIC_MAX = 64 << 20      # a file some program keeps open, where a picture is a full copy: in-between pictures only up to this size
OPEN_PIC_RATE = 32 << 10     # and no more often than its size at this many bytes a second (16 MB: about every 9 minutes)
HELD_PIC_SECS = 2.0          # a picture taken as a held file's last name goes (picture_held) is copied while every other
                             # event waits: past this long it is given up, so one big copy never holds a folder open near
                             # the 5 s gate wait.  The line then keeps "c:" and a later write is named, never passed as
                             # "as it was".  A clone (btrfs, xfs) is not a copy and is not timed.  1 GiB took about 3.6 s
                             # on an ext4 VM, so a held file of more than about half a GiB falls back on such a disk.
MARK_COPY_SECS = 30.0        # at a bookmark asked for by sk mark, on a disk where a picture is a full copy: a file some
                             # program holds open, written since its picture and past OPEN_PIC_MAX, is copied in a
                             # thread of its own (mark_copy_run) while events and opens go on.  The bookmark is written
                             # when the copy is in.  A copy is given up when the speed measured so far says it would
                             # take longer than this, or when the file is written while it is copied; the file is then
                             # named by sk mark and stays marked as written before the bookmark, as before.
MARK_COPY_FIRST = 64 << 20   # speed is judged once this much is copied (or 1 s has gone)
MARK_COPY_SYNC = 128 << 20   # the copy is pushed to the disk every this many bytes: it never piles up a disk's worth of
                             # unwritten pages that every other writer would then wait behind
MARK_DEFER = object()        # handle_ctl("mark") -> this: the bookmark is written when its copies are in (mark_finish)
CTL = queue.Queue()
ctl_r, ctl_w = os.pipe()
os.set_blocking(ctl_w, False)                  # a full pipe must never stop a thread that answers the kernel
GATE, GLOCK = [], threading.Lock()
# Load loss (VM 115, 27 Nov): with the host busy, the service fell seconds behind the setup of a test; a folder open
# that waited the 5 s of gate_wait_seconds was let through, `rm -rf` emptied 5,000 files the service had not looked at
# yet, and when it got to their "made" events they were gone.  Each became a made-and-gone pair of lines stamped AFTER
# the time asked for (on_create, name_gone: "never seen alive"), so a go-back to before the rm put 1 of 5,021 back and
# named none of the rest, exit 1 only for another file.  The events carry no time; what is known is that an event was
# queued after the last moment the queue held fewer bytes than its place in the stream (S.qsamp).  A thing found gone
# when that moment is more than MISS_SPAN back may have been there at a time inside the stretch: a "gap" line, kind
# "missed", says so for its folder, and a go-back to a time inside the stretch names the folder and is not ok.
# Every thing found gone with no copy is noted, however short the wait (MISS_SPAN 0): whether it was there at the time
# asked for is decided by the go-back, from the thing's own moment and the line's end, not here.  A wait of 0.5 s once
# passed for a scratch file; with each moment sampled (QWATCH_S) that hid real losses: Duet's repro on VM 115 (28 Nov)
# put back 1,697 of 5,000 files on a52cb62 and the diary had no "missed" line at all.  sk status lists only stretches of
# MISS_SHOW or more as times it fell behind; a go-back names any line its time falls inside.
# Each thing keeps its own moment (the line's "at": [moment, how many]), read from its own place in the stream, and
# the queue is sampled every QWATCH_S by a thread of its own: a go-back names only the things that may have been
# there at the time asked for.  Without that (VM 115, 28 Nov, fix a), the 500 scratch files XB8D makes and deletes
# AFTER the time asked for took the earliest moment of their whole read, 12 s back, and the go-back said NOT CHECKED
# for 500 things none of which was there.
MISS_SPAN = 0.0
MISS_SHOW = 0.5
QWATCH_S = 0.01
MISS_AT_MAX = 2000           # moments kept per folder per read; past that, the line says "from" only (all counted)
MISSED_WHY = ("NOT CHECKED: ScriptKitty fell behind between %s and %s (the computer was busy), and %s in this folder "
              "had gone before it got to them, with no copy. Whether they were there at the time you asked for is not "
              "known, so they were not put back")
GATE_MAX = 60.0              # a folder open waits while the service is still catching up, but never longer than this
POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pic")
LPOOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lease")   # copies at a lease: never in the way of opens
# Standing leases (disks without free copies only).  A big file there is held by a second name that shares its
# bytes; emptying or cutting it BY PATH opens nothing, so the open hook never sees it coming.  The kernel does
# make that call wait for whoever holds a read lease on the file: so each such file gets one, and when the
# kernel says the lease is asked for we take a separate copy first and then give the lease up.
LEASE, LEASE_FD, LLOCK = {}, {}, threading.Lock()     # file id -> our descriptor holding the lease, and back
LEASE_Q = collections.deque()
LEASE_SIG = signal.SIGRTMIN + 5
LEASE_SFD, LEASE_WAKE = -1, [-1, -1]
NOLEASE = ("/var/lib/docker/overlay2/",)    # opens made inside a container do not pass our hook before the lease
# limits.html line 63: how long the system lets an emptying by path wait for our copy (fs.lease-break-time, 45 s by
# default) is raised while we run, for the biggest file under a lease at the measured copy rate, up to
# lease_wait_max_seconds (lease_wait_seconds: a fixed value instead), and put back at a stop or the next start.
LCAP = None                  # sysx.LeaseCap, made in main()
SUB, FIN, FIN_LOCK = [0], [0], threading.Lock()   # pictures asked for (answering thread only) / finished
KEEP_STATE = True            # remember what existed across a stop or a crash (state.snap + state.log, first store)
STATE_V = 2                  # 2: written one map at a time (STATE_MAGIC, then parts; state_unpack); 1 is still read
STATE_MAGIC = b"SKS2"
STATE_MAPS = ("names", "dirs", "files", "small", "shadow", "tsig", "xat", "sym", "rdev", "wopen")

# Gate R1 without a wait on the events thread (2 Dec).  fold_move used to fsync the diary itself, on the events thread.
# On ext4 data=ordered that fsync commits the whole running transaction, every file's dirty data in it: with a big file
# being written it took 5 to 80 s (the same cause as the state.tmp fsync, f43c gate), and every open of a covered file
# waited behind it.  Now the "syncfs" thread writes the diary out (jsync_later), and what R1 needs is kept here
# instead: [the newest fold-open line that must be on the disk before any map change made after it, the newest line
# known to be on it].  While the second is behind the first, StateLog holds every map change in memory, and
# save_state waits for the line (jsync_now) before it puts a new write-down in place, so the maps can reach the disk
# only after the line that says the stretch is open.
# Every diary line counts, not only a fold-open one: state.log is written without an fsync, so kernel writeback could
# land a map change ahead of the ordinary diary line it follows, and a power cut then leaves maps that know a change
# the diary never says.  journal() moves the first number on with each line; flush_loop (every 2 s) and the "syncfs"
# thread write the diary out and move the second; StateLog holds each change with the number of the newest line at the
# time (held, newest change of each entry only), and writes it once that line is known to be on the disk.
JSYNC = [0, 0]
JSYNC_LOCK = threading.Lock()                  # the second number only moves forward, whichever thread moves it


class StateLog:
    """Every change to the name maps, appended to a small file between two full write-downs (save_state), so
    that after a stop or a crash the service knows what existed and can write down what went missing or changed
    while it was not running (gap_pass).  If the file cannot be kept current it is removed: a restart must never
    trust an old one.  While a new write-down is on its way to the disk (its own thread), every change goes to the
    old log and to the new one (tee): a stop of any kind before the new pair is put in place leaves the old pair
    whole.  While a diary line is not yet known to be on the disk (JSYNC), changes are held in memory instead
    (held: the newest change of each map entry only, so a flood that moves the same few names again and again
    keeps it as small as the maps), and written after it, to both logs while a write-down is on its way."""
    def __init__(self):
        self.on, self.buf, self.fd, self.lock = False, [], -1, threading.Lock()
        self.resnap, self.size, self.at = False, 0, 0.0
        self.tee, self.tsize = -1, 0
        self.held = {}                             # (map, key) -> (the newest diary line at the time, the change, when held)
        self.seen = -1                             # JSYNC[1] when held was last gone through

    def flush(self, held_only=False):
        """Write the noted changes whose diary line is on the disk; hold the rest.  held_only: the "syncfs" thread and
        flush_loop, which never take a change from buf: the events thread makes a change before it writes its line, so
        a change in buf may have no line written yet at all."""
        if (self.fd < 0 and self.tee < 0) or not (self.held or (self.buf and not held_only)):
            return
        with self.lock:
            chunk, now = [], round(time.time(), 3)
            if not held_only:
                n = len(self.buf)
                chunk = self.buf[:n]
                del self.buf[:n]
            done = JSYNC[1]
            line = S.seq                           # the newest line written: every change in buf is covered by it
            cover, at = (line, now) if chunk else (-1, None)
            if chunk and done < JSYNC[0]:
                for rec in chunk:
                    self.held[rec[:2]] = (line, rec, now)   # (map, key): a later change of the same entry replaces it
                chunk, cover, at = [], -1, None
            if self.held and done != self.seen:
                # A change is held with a line newer than JSYNC[1] at that moment, so it can only come due when
                # JSYNC[1] moves: held is gone through once per move, not once per diary line (a flood writes many).
                self.seen = done
                due = [k for k, v in self.held.items() if v[0] <= done]
                out = [self.held.pop(k) for k in due]
                if out:
                    cover = max(cover, max(v[0] for v in out))
                    at = max([v[2] for v in out] + ([at] if at is not None else []))
                chunk = [v[1] for v in out] + chunk
            if not chunk:
                return
            # The chunk opens with the diary number its records are covered by (each record's own line, never S.seq
            # at this moment: a held change came due for an older line) and when the newest of them was taken from
            # buf.  A start after a power cut applies no chunk past the diary's own durable end (load_state), so what
            # is remembered never leads the diary (power-cut gate, 3 Dec), and the time tells a remembered picture
            # made after the last record applied (pic_vouched).  A reader that does not know the record passes over
            # it (no map has that name).
            chunk = [("@n", cover, at)] + chunk
            try:
                data = marshal.dumps(chunk)
                rec = struct.pack("<I", len(data)) + data
                if self.fd >= 0:
                    S.fss[0].write_all(self.fd, rec)
                    self.size += len(rec)
                if self.tee >= 0:
                    S.fss[0].write_all(self.tee, rec)
                    self.tsize += len(rec)
            except (OSError, ValueError) as e:
                self.drop(e)

    def drop(self, why=None):
        self.on = False
        self.tee = -1                    # a write-down on its way sees this and is not put in place
        del self.buf[:]
        self.held.clear()
        for n in ("state.snap", "state.log"):
            try:
                os.unlink(n, dir_fd=S.fss[0].sfd)
            except OSError:
                pass
        log("the list of what exists could not be kept up to date (%s); it will be written again later" % why)


SLOG = StateLog()


class Kept(dict):
    """One of the name maps.  A dict whose every change is also noted for the state file."""
    __slots__ = ("tag",)

    def __setitem__(self, k, v):
        if SLOG.on and dict.get(self, k) != v:
            SLOG.buf.append((self.tag, k, 1 if self.tag == "wopen" else v))
        dict.__setitem__(self, k, v)

    def __delitem__(self, k):
        dict.__delitem__(self, k)
        if SLOG.on:
            SLOG.buf.append((self.tag, k))

    def pop(self, k, *d):
        if SLOG.on and k in self:
            SLOG.buf.append((self.tag, k))
        return dict.pop(self, k, *d)

    def setdefault(self, k, v=None):
        if k in self:
            return dict.__getitem__(self, k)
        self[k] = v
        return v


def kept(tag):
    m = Kept()
    m.tag = tag
    return m


def busy():
    return SUB[0] - FIN[0]


def fin():
    with FIN_LOCK:
        FIN[0] += 1


def nolink(path):
    return path.startswith(NOLINK)


def log(*a):
    sys.stderr.write("%.3f %s\n" % (time.time(), " ".join(str(x) for x in a)))
    sys.stderr.flush()


def load_conf():
    if tomllib:
        try:
            with open(CONF_PATH, "rb") as f:
                d = tomllib.load(f)
            for k in ("keep_hours", "small_file_bytes", "min_free_percent", "hide_store", "gate_wait_seconds", "exclude",
                      "lease_max", "pkg_wait_seconds", "lease_wait_max_seconds", "lease_wait_seconds"):
                if k in d:
                    CFG[k] = d[k]
            for a in d.get("protect", []):
                if isinstance(a, dict) and a.get("path"):
                    CFG["protect"].append(a["path"])
                elif isinstance(a, str):
                    CFG["protect"].append(a)
        except FileNotFoundError:
            pass
        except Exception as e:
            log("the settings file could not be read, using defaults:", e)


# ------------------------------------------------------------------ one disk and its store
MARK_FILE = "owner"
PUBLIC_KINDS = ("unwatched", "disk", "boot", "memory")    # rows that name a mount: the mount table shows those to all
STOPPED_UNWATCH = "/var/lib/scriptkitty/unwatched-while-stopped"
_MARK = None


def my_mark():
    """This computer's mark.  It goes into every store this computer makes, so that a .scriptkitty folder that came
    in on a disk from another computer is never taken for one of ours: that folder is somebody's undo history, and
    neither `sk watch` (which tidies a store) nor sk-reset (which removes one) may touch it.  Made from the
    system's machine id, so it outlives an uninstall; where there is none, a random one kept beside our notes."""
    global _MARK
    if _MARK is None:
        mid = ""
        try:
            with open("/etc/machine-id") as f:
                mid = f.read().strip()
        except OSError:
            pass
        if len(mid) >= 16 and mid != "uninitialized":
            _MARK = hashlib.sha256(b"scriptkitty store owner\n" + mid.encode()).hexdigest()[:32]
        else:
            p, m = "/var/lib/scriptkitty/store-id", ""
            try:
                with open(p) as f:
                    m = f.read().strip()
            except OSError:
                pass
            if len(m) != 32:
                m = os.urandom(16).hex()
                os.makedirs(os.path.dirname(p), mode=0o755, exist_ok=True)
                fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                try:
                    os.write(fd, (m + "\n").encode())
                finally:
                    os.close(fd)
            _MARK = m
    return _MARK


def _mark_in(dfd):
    """The mark in the store folder open at dfd: "" when there is none, or one that root did not write."""
    try:
        fd = os.open(MARK_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except OSError:
        return ""
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != 0:
            return ""
        return os.read(fd, 64).decode("ascii", "replace").strip()
    except OSError:
        return ""
    finally:
        os.close(fd)


def store_mark(sp):
    """Whose store is the folder at this path?  -> the mark in it; "" for a store with no mark (made by a build
    from before the marks); None when no store is there (nothing, or a folder an ordinary user made, which
    proves nothing: anybody can make a folder, so only a root-owned one with a root-owned mark counts)."""
    try:
        dfd = os.open(sp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if os.fstat(dfd).st_uid != 0:
            return None
        return _mark_in(dfd)
    except OSError:
        return None
    finally:
        os.close(dfd)


def foreign_store(mnt):
    """Does the disk mounted at this folder carry another computer's store?  (Asked of a disk we do not watch:
    on a watched one the folder shows our cover.)"""
    m = store_mark(os.path.join(mnt, ".scriptkitty"))
    return bool(m) and m != my_mark()


def foreign_why(mnt):
    return ("it carries another computer's ScriptKitty folder, with the copies that computer kept. ScriptKitty here "
            "leaves that folder alone and does not keep the disk. If nobody needs those copies any more, delete "
            "%s as the administrator, then: sudo sk keep %s"
            % (os.path.join(mnt, ".scriptkitty"), shlex.quote(mnt)))


def open_store(sp, uid=0, gid=0):
    """Open the store folder <disk>/.scriptkitty, made 0700 if it is missing, as a real folder that uid (root) owns.
    Before 28 Nov it was made with makedirs, then chowned, chmodded and opened by its path, each
    step following a link.  So a link left there before ScriptKitty first kept the disk (by whoever may write to the
    disk's top folder) turned root's chown and chmod onto what it pointed at, /etc say, and made that the store; and a
    folder an ordinary user had made was taken over as root's store with everything they had put in it.  Now the
    folder is opened once without following a link, checked on what was opened, and changed only through that open
    folder.  -> the open folder (an fd).  A link, a file, or a folder root did not make: OSError(EPERM) whose words say
    so (sync_mounts shows them as why the disk is not kept), with nothing changed."""
    mnt = os.path.dirname(sp.rstrip("/")) or "/"
    after = ("If it is not yours, look at it as the administrator and remove it, then: sudo sk keep %s"
             % shlex.quote(mnt))
    try:
        os.mkdir(sp, 0o700)
    except FileExistsError:
        pass
    try:
        dfd = os.open(sp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise OSError(errno.EPERM, "%s is a link or a file, not a folder. ScriptKitty keeps its copies only in a "
                                       "real folder there that the administrator owns, so it left that alone and does "
                                       "not keep this disk. %s" % (sp, after))
        raise
    try:
        st = os.fstat(dfd)
        if st.st_uid != uid:
            raise OSError(errno.EPERM, "%s was made by someone other than the administrator (user %d), so ScriptKitty "
                                       "does not keep its copies in it, left it alone, and does not keep this disk. %s"
                                       % (sp, st.st_uid, after))
        os.fchown(dfd, uid, gid)
        os.fchmod(dfd, 0o700)
    except BaseException:
        os.close(dfd)
        raise
    return dfd


def our_cover(sp):
    """Is the mount on top at this folder one of our own covers (see FS.__init__)?"""
    r = mount_row(sp)
    return bool(r) and r[1] == "tmpfs" and mount_source(sp) == "scriptkitty"


def drop_cover(mnt):
    """A disk that is mounted and not watched must have nothing of ours on it.  A cover put on its store folder by
    an earlier run of the service outlives that run; if this run does not take the disk up (its fstab line went,
    a setting changed, the rules changed with an upgrade), the cover would go on making umount answer "target is
    busy" on a disk we say we do not watch.  Take it off."""
    sp = os.path.join(mnt, ".scriptkitty")
    try:
        if not os.path.ismount(sp):
            return
        n = 0
        while n < 8 and our_cover(sp):
            X.umount(sp)
            n += 1
        if n:
            log("took our cover off %s: the disk is not watched now" % mnt)
    except OSError as e:
        log("could not take our cover off", mnt, e)


NOTES_DIR = "/var/lib/scriptkitty"


class FS:
    def __init__(self, idx, mnt, fstype):
        self.idx, self.tag, self.mnt, self.type = idx, bytes([idx]), mnt, fstype
        self.dev = os.stat(mnt).st_dev
        self.fsid = X.fsid_of(mnt)
        self.mfd = os.open(mnt, os.O_RDONLY | os.O_DIRECTORY)
        sp = os.path.join(mnt, ".scriptkitty")
        try:
            while os.path.ismount(sp):                 # our own cover from an earlier run
                X.umount(sp)
            m = store_mark(sp) if idx else None
            # my_mark() only when there is a mark to weigh: without a machine id it writes under /var/lib
            if m and m != my_mark():
                # sync_mounts asks before it comes here; this is the second lock on the same door
                raise OSError(errno.EPERM, "it carries another computer's ScriptKitty folder")
            self.sfd = open_store(sp)              # A1: never through a link, never a folder root did not make
        except BaseException:
            os.close(self.mfd)
            raise
        self.sp = sp
        self.root = "/proc/self/fd/%d" % self.sfd  # still reaches the store after the cover goes on
        self.skip = {self.tag + X.handle_of(fd=self.sfd)}
        try:                                   # its own notes (LeaseCap's lease-break-time.json, the copy rate): never
            if os.stat(NOTES_DIR).st_dev == self.dev:        # written down, and not "an event in a folder the
                self.skip.add(self.tag + X.handle_of(path=NOTES_DIR))     # service does not know" (gate 30 Nov: 3
        except OSError:                                          # log lines for every raise of the lease time)
            pass
        for d in ("obj", "cur", "shd", "tmp", "packs"):
            self._mk(d)
        for d in ("obj", "cur", "shd"):
            for i in range(256):
                self._mk("%s/%02x" % (d, i))
        self.tmp_clear()
        self.cow = self._probe_clone()
        self.pack_n, self.pack_fd, self.pack_off = None, None, 0
        self.pack_old = None             # the pack closed at the turn of the hour, until packs_sync has written it out
        self.pack_lock = threading.Lock()
        self.pack_w = 0                  # records appended in this run (pack_put), and how many of them are known to be
        self.pack_done = 0               # written out: packs_sync skips its fdatasync when the two agree (packs_written)
        self.pack_cuts = self._load_cuts()  # hour -> [(was, to)]: stretches of a pack lost in a power cut (_pack_reopen)
        self.tmpn = 0
        v = os.statvfs(mnt)
        self.size = v.f_blocks * v.f_frsize
        self.floor = min(self.size * float(CFG["min_free_percent"]) / 100.0, 1 << 30)
        self.dry_until = 0.0                  # the low-disk pass found nothing it may let go: do not look again before this
        self.dry_from = 0.0                   # when that pass began (an open that began to wait later has not been looked at)
        self.asked = 0.0                      # when a let-through open last asked that pass to look again
        self.old = None                       # start-up only: what we knew of this disk when we were last running
        self.gone = False                     # let go of (sk unwatch, or its mount went away): nothing of it is open
        self.spare_fill()
        self.mark()
        if CFG.get("hide_store", True):
            try:
                # onto the store folder held open (self.sfd), not onto whatever sp leads to by now
                X.mount_tmpfs_over(sp, note=STORE_NOTE.replace("/where/this/disk/is/mounted", shlex.quote(mnt)),
                                   fd=self.sfd)
            except OSError as e:
                log("could not hide the store on", mnt, e)
        self.hidden = os.path.ismount(sp)

    def mark(self):
        """Write this computer's mark into the store, unless it is there (see my_mark)."""
        if _mark_in(self.sfd) == my_mark():
            return
        for again in (True, False):
            try:
                try:
                    os.unlink(MARK_FILE + ".new", dir_fd=self.sfd)
                except OSError:
                    pass
                fd = os.open(MARK_FILE + ".new", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                             dir_fd=self.sfd)
                try:
                    os.write(fd, (my_mark() + "\n").encode())
                finally:
                    os.close(fd)
                os.rename(MARK_FILE + ".new", MARK_FILE, src_dir_fd=self.sfd, dst_dir_fd=self.sfd)
                return
            except OSError as e:
                if not (again and e.errno == errno.ENOSPC and self.squeeze()):
                    # an unmarked store is still ours to use; sk-reset will leave it alone and say so
                    log("could not write this computer's mark into the store on", self.mnt, e)
                    return

    def spare_fill(self):
        """Room the store sets aside for itself (64 MB, less on a small disk) while the disk has plenty, so a disk
        that something else fills to the brim cannot stop it writing down what happens next."""
        want = int(min(64 << 20, self.size // 100))
        try:
            fd = os.open("spare-room", os.O_RDWR | os.O_CREAT, 0o600, dir_fd=self.sfd)
            try:
                if os.fstat(fd).st_size < want and self.free() > self.floor + 2 * want:
                    os.posix_fallocate(fd, 0, want)
            finally:
                os.close(fd)
        except OSError:
            pass

    def squeeze(self):
        """The disk is full and the store itself needs to write: hand back 8 MB of its spare room. -> True if it did."""
        try:
            fd = os.open("spare-room", os.O_RDWR, dir_fd=self.sfd)
        except OSError:
            return False
        try:
            size = os.fstat(fd).st_size
            if size <= 0:
                return False
            os.ftruncate(fd, max(0, size - (8 << 20)))
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def write_all(self, fd, data):
        """Write all of it or raise; a full disk gets one more try after the spare room is handed back."""
        mv, done, tried = memoryview(data), 0, 0
        while done < len(mv):
            try:
                n = os.write(fd, mv[done:])
            except OSError as e:
                if e.errno != errno.ENOSPC:
                    raise
                n = 0
            if n <= 0:
                tried += 1
                if tried > 8 or not self.squeeze():
                    raise OSError(errno.ENOSPC, "the disk is full")
            done += max(n, 0)

    def _mk(self, d):
        try:
            os.mkdir(d, 0o700, dir_fd=self.sfd)
        except FileExistsError:
            pass
        self.skip.add(self.tag + X.handle_of(path=d, dirfd=self.sfd))

    def _probe_clone(self):
        # Closed and removed whatever happens: on a full disk the write fails, and the two files used to stay open
        # for good, so that disk answered "target is busy" to umount even after sk unwatch (found by the real-agent
        # full-disk test, 13 Nov).  A full disk is taken as "no free clones" until the next start.
        a = b = None
        try:
            a = os.open("tmp/.probe-a", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600, dir_fd=self.sfd)
            b = os.open("tmp/.probe-b", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600, dir_fd=self.sfd)
            os.write(a, b"x" * 8192)
            try:
                X.clone_file(a, b)
                return True
            except OSError:
                return False
        except OSError:
            return False
        finally:
            for fd in (a, b):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            for n in ("tmp/.probe-a", "tmp/.probe-b"):
                try:
                    os.unlink(n, dir_fd=self.sfd)
                except OSError:
                    pass

    def free(self):
        v = os.statvfs(self.mnt)
        return v.f_bavail * v.f_frsize

    def tmp(self):
        self.tmpn += 1
        return "tmp/%d.%d.%d" % (SELF, threading.get_ident() & 0xffff, self.tmpn)

    def tmp_clear(self):
        """At a start: what is in tmp/ is a let-go copy whose unlink a power cut or a kill cut short (relieve's
        drop_later), or a half-made copy.  None of it is anyone's.  Its own method so a row can run the real one."""
        for n in os.listdir(self.root + "/tmp"):
            try:
                os.unlink("tmp/" + n, dir_fd=self.sfd)
            except OSError:
                pass

    def pack_put(self, data):
        # the record's check is taken from the bytes in hand, before they go anywhere (pack_rec, kept_vouch)
        h = pack_hash(data) if data else None
        with self.pack_lock:
            n = int(time.time()) // 3600
            if n != self.pack_n:
                if getattr(self, "pack_old", None) is not None:
                    os.close(self.pack_old)   # an hour on and never asked for: the 2 s flush's syncfs wrote it out
                self.pack_old = self.pack_fd  # written out by packs_sync before the next diary fsync, then closed
                self.pack_n = n
                self.pack_fd = os.open("packs/%d.pack" % n, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600, dir_fd=self.sfd)
                self.pack_off = os.fstat(self.pack_fd).st_size
                if hasattr(self, "_pack_reopen"):   # the checks' made-up disks borrow pack_put alone
                    self._pack_reopen(n)
            if data:
                self.pack_off = off = os.fstat(self.pack_fd).st_size     # a short write on a full disk moved the end
                self.write_all(self.pack_fd, data)
                self.pack_w = getattr(self, "pack_w", 0) + 1
            else:
                off = self.pack_off
            self.pack_off = off + len(data)
            if h is None:
                return "P%d.%d.%d" % (n, off, len(data))
            return "P%d.%d.%d.%s" % (n, off, len(data), h)

    def pack_get(self, pid):
        n, off, ln, _h = pack_rec(pid)
        if ln == 0:
            return b""
        fd = os.open("packs/%s.pack" % n, os.O_RDONLY, dir_fd=self.sfd)
        try:
            return os.pread(fd, ln, off)
        finally:
            os.close(fd)

    def pack_end(self, n):
        """Bytes in hour n's pack file as the disk holds it now (FileNotFoundError when it is gone).  A stat only."""
        return os.stat("packs/%s.pack" % n, dir_fd=self.sfd).st_size

    def _load_cuts(self):
        """packs/<hour>.cut, one "was to" line per stretch _pack_reopen found lost: hour (as text) -> [(was, to)]."""
        out = {}
        try:
            names = os.listdir(self.root + "/packs")
        except OSError:
            return out
        for x in names:
            if not x.endswith(".cut"):
                continue
            try:
                with open(self.root + "/packs/" + x, "rb") as f:
                    for line in f:
                        try:
                            a, b = line.split()
                            out.setdefault(x[:-4], []).append((int(a), int(b)))
                        except ValueError:
                            pass
            except OSError:
                pass
        return out

    def _pack_reopen(self, n):
        """Hour n's pack is opened for the first time in this run.  When a line of the diary, or the remembered maps,
        name records in it ending past where the file ends now (a power cut took the pack's tail and the lines that
        point there survived), no new record may be written over that stretch: an old line would then point at another
        file's bytes, and kept_vouch, which only compares ends, would vouch for them (pcbase control on main 659ca46,
        3 Dec: 4 of the wrong files, the A-reused shape).  The stretch is written down for good first (packs/<n>.cut,
        fsync'd), then the file is grown over it (a hole: no room taken), so new records start past every old one, and
        kept_vouch names any record that overlaps it.  Once per pack per start, and only after a stop that lost bytes."""
        v = PACK_V.pop((self.mnt, n), 0)
        was = self.pack_off
        if v <= was:
            return
        self._cut_write(n, was, v)
        os.ftruncate(self.pack_fd, v)
        os.fsync(self.pack_fd)
        self.pack_off = v
        log("pack %d ended at byte %d where the diary names records up to byte %d (lost when the system stopped): "
            "that stretch is written down as lost, and new records start after it" % (n, was, v))

    def _cut_write(self, n, was, to):
        fd = os.open("packs/%d.cut" % n, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600, dir_fd=self.sfd)
        try:
            self.write_all(fd, b"%d %d\n" % (was, to))
            os.fsync(fd)
        finally:
            os.close(fd)
        dfd = os.open("packs", os.O_RDONLY | os.O_DIRECTORY, dir_fd=self.sfd)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
        self.pack_cuts.setdefault(str(n), []).append((was, to))

    def pack_cut_hit(self, pk, off, ln):
        """(was, to) of a stretch lost in a power cut that the record P<pk>.<off>.<ln> overlaps, else None."""
        for was, to in getattr(self, "pack_cuts", {}).get(str(pk), ()):
            if off < to and off + ln > was:
                return (was, to)
        return None


def cur_name(hx):
    return "cur/%s/%s" % (hx[-2:], hx)


def shd_name(hx):
    return "shd/%s/%s" % (hx[-2:], hx)


def obj_name(oid):
    return "obj/%s/%s" % (oid[-2:], oid)


def obj_path(obj):
    """Store-relative file name of a kept thing (None for pack records)."""
    if obj.startswith("c:"):
        return cur_name(obj[2:])
    if obj.startswith("s:"):
        return shd_name(obj[2:])
    if obj.startswith("o:"):
        return obj_name(obj[2:])
    return None


def pack_rec(pid):
    """A pack record, "P<hour>.<offset>.<length>" or, written since 3 Dec, "P<hour>.<offset>.<length>.<check>" ->
    (hour as text, offset, length, check or None).  ValueError for anything else."""
    parts = pid[1:].split(".")
    if len(parts) not in (3, 4):
        raise ValueError("not a pack record: %r" % pid)
    return parts[0], int(parts[1]), int(parts[2]), (parts[3] if len(parts) == 4 else None)


def pack_hash(data):
    """The check a pack record carries: 8 bytes of blake2b over the record's bytes, as 16 hex letters."""
    return hashlib.blake2b(data, digest_size=8).hexdigest()


def pack_bytes_why(data, h):
    """The bytes read back for a record (already its full length) against the check it carries.  None when they can
    be vouched for, else the words for the file's row.  A record from before records carried a check (an older diary
    or remembered map, until expire carries it forward or drops it) is vouched for by its length alone, unless every
    byte reads as zero: that is the shape a power cut leaves (vouch gate 3 Dec, fix-pw2-1 chg.txt), and a small file
    of nothing but zeros is rare enough to be named rather than put back on a guess."""
    zeros = bool(data) and not data.strip(b"\0")
    if h is not None:
        if pack_hash(data) == h:
            return None
        return SHORT_WHY % ("its bytes are not the ones that were kept%s" % (": they read as zeros" if zeros else ""))
    if zeros:
        return SHORT_WHY % "its bytes read as zeros, and its record is from before kept copies carried a check"
    return None

# What the diary and the remembered maps name of each pack at this start: (disk, hour) -> the end of the furthest
# record any of them points at.  FS._pack_reopen grows a pack that ends short of it, so that no new record lands on
# bytes an old line still names (see there).  Filled by open_diary before any pack is opened.
PACK_V = {}
PACK_V_SKIP = ("path", "to", "who", "why", "op", "fs", "h")


def pack_v_note(mnt, v):
    """Fold every pack record ("P<hour>.<offset>.<length>") in v (a string, or lists of them) into PACK_V."""
    if isinstance(v, str):
        if v[:1] == "P":
            try:
                pk, off, ln, _h = pack_rec(v)
                k, end = (mnt, int(pk)), off + ln
            except ValueError:
                return
            if end > PACK_V.get(k, 0):
                PACK_V[k] = end
    elif isinstance(v, (list, tuple)):
        for x in v:
            pack_v_note(mnt, x)


def pack_v_state(O):
    """The remembered maps' small-file records (state.snap and state.log), each under the disk it was kept on."""
    try:
        mnts = O.get("mnts") or {}
        for k, rr in (O["maps"].get("small") or {}).items():
            m = mnts.get(k[0])
            if m and rr:
                pack_v_note(m, rr[0])
    except (KeyError, TypeError, AttributeError, IndexError):
        pass


# A go-back says it put a file back only from a kept thing it can vouch for (power-cut gate on VM 116, 3 Dec: a change
# line in the diary reached the disk while the pack bytes it points at did not; the record ended past the pack's end,
# the go-back wrote what it could read, 0 to 3840 bytes, and ended with 0).  Such a file is named and left as it is.
SHORT_WHY = ("its kept copy did not survive whole (%s): the system stopped before that copy was on the disk, so "
             "this go-back cannot vouch for it and leaves the file as it is now")


def kept_vouch(fs, obj, want=None):
    """None when the kept thing obj can be read whole, else the words for the file's row (SHORT_WHY).  A pack record
    ("P<pack>.<offset>.<length>") must lie inside its pack file, and want, the size the diary line wrote down for it (a
    change line's bs), must be the record's length: an empty record where the line says the file held bytes is named
    too.  Then the record's bytes (at most SMALL) are read and held against the check it carries (pack_bytes_why): a
    record inside its pack whose bytes never reached the disk (vouch gate 3 Dec, fix-pw2-1: the pack's length did, the
    stretch read as zeros, no .cut) is named too.  A picture ("o:", "s:") must not be shorter than want.  A tracker
    ("c:") is the live file itself, so its size says nothing here.  A picture that is not there at all is left to the
    caller (gone_msg says why it went).  Cost: a stat and one read of at most 4 KB per pack record, a stat per
    picture; the go-back reads the same record again a moment later, from the page cache."""
    if obj.startswith("P"):
        try:
            pk, off, ln, h = pack_rec(obj)
        except ValueError:
            return SHORT_WHY % "its record cannot be read"
        if want is not None and want != ln:
            return SHORT_WHY % ("the diary says %d bytes and the copy holds %d" % (want, ln))
        if ln == 0:
            return None
        hit = fs.pack_cut_hit(pk, off, ln) if hasattr(fs, "pack_cut_hit") else None
        if hit:
            return SHORT_WHY % ("the file that held it lost the stretch from byte %d to byte %d when the system stopped" % hit)
        end = getattr(fs, "pack_end", None)
        if end is None and hasattr(fs, "pack_get"):
            # a disk that keeps its packs some other way than files under packs/ (the checks' made-up disks keep them
            # in memory): its own pack_get is the only way to the record, so the record is read and its length counted
            # (Pi run 3 Dec: a stat of packs/ on such a disk named every kept copy as gone)
            try:
                data = fs.pack_get(obj)
            except (OSError, KeyError):
                return SHORT_WHY % "the file that held it is gone"
            if len(data) != ln:
                return SHORT_WHY % ("the copy is %d bytes where its record says %d" % (len(data), ln))
            return pack_bytes_why(data, h)
        try:
            if end is not None:
                size = end(pk)
            else:
                size = os.stat("packs/%s.pack" % pk, dir_fd=fs.sfd).st_size
        except FileNotFoundError:
            return SHORT_WHY % "the file that held it is gone"
        if off + ln > size:
            return SHORT_WHY % ("it ends at byte %d of a file %d bytes long" % (off + ln, size))
        try:
            data = fs.pack_get(obj)
        except OSError:
            return SHORT_WHY % "the file that held it is gone"
        if len(data) != ln:
            return SHORT_WHY % ("the copy is %d bytes where its record says %d" % (len(data), ln))
        return pack_bytes_why(data, h)
    p = obj_path(obj)
    if p is None or want is None or obj.startswith("c:"):
        return None
    try:
        size = os.stat(p, dir_fd=fs.sfd, follow_symlinks=False).st_size
    except FileNotFoundError:
        return None
    if size < want:
        return SHORT_WHY % ("the diary says %d bytes and the copy is %d" % (want, size))
    return None


# A picture remembered from before a stop, but made after the last record the start could apply (the record of it was
# lost with the diary's tail in a power cut): what it holds is not what the remembered record says, so a line written
# from it is marked nv and a go-back names the file instead of putting those bytes back (power-cut gate, 3 Dec, fix-pw-14:
# c13/c18 came back with the new bytes and the go-back ended 0).
NOVOUCH_WHY = ("its kept copy was made after the last thing written down about it before the system stopped, so this "
               "go-back cannot vouch for it and leaves the file as it is now")


def nv_why(e):
    return NOVOUCH_WHY if e.get("nv") else None


def pic_vouched(pst):
    """Is a remembered picture (its stat) the one the remembered state describes?  Only if it was made no later than
    the last state record the start applied (S.state_t; None: the log carries no times, nothing is said)."""
    return S.state_t is None or pst.st_ctime <= S.state_t + 0.05


def packs_sync():
    """The pack records written so far reach the disk (fdatasync of each disk's open pack, and of the one closed at
    the last turn of the hour).  jsync_now calls it before the diary's fsync, wherever that runs (state_write, the
    "syncfs" thread, flush_loop): a diary line made durable must not point past its pack's durable end (power-cut gate,
    3 Dec: fsync'd change lines pointed past their pack's end).  Never on the events thread.  Cheap: only the records
    appended since the last one are written.  The write-out runs outside pack_lock, through a dup, so pack_put on
    the events thread never waits behind a slow disk for it.  A disk with no record appended since its packs were last
    known written out (here, or by a syncfs: packs_written) gets no fdatasync at all: on ext4 data=ordered one can
    commit the running transaction with every file's dirty data in it, and the gated build paid one per 2 s flush on
    top of the diary's fsync and the syncfs (vouch gate 3 Dec: 1 MiB opens slower while dd writes)."""
    st = getattr(S, "stats", None)
    for f in list(S.fss):
        lock = getattr(f, "pack_lock", None)
        if lock is None:
            continue
        fds = []
        with lock:
            old = getattr(f, "pack_old", None)
            if old is not None:
                f.pack_old = None
                fds.append(old)                # ours now: closed below
            w = getattr(f, "pack_w", 0)
            pfd = getattr(f, "pack_fd", None)
            if pfd is not None and w != getattr(f, "pack_done", 0):
                try:
                    fds.append(os.dup(pfd))    # pack_put may close pfd at the hour's turn meanwhile
                except OSError:
                    pass
        if not fds:
            if st is not None:
                st["pack_sync_skipped"] += 1
            continue
        t0, whole = time.monotonic(), True
        for fd in fds:
            try:
                os.fdatasync(fd)
            except OSError:
                whole = False
            try:
                os.close(fd)
            except OSError:
                pass
        if st is not None:
            st["pack_syncs"] += 1
            st["pack_sync_ms"] += int((time.monotonic() - t0) * 1000)
        if whole:
            packs_written(f, w)


def packs_written(f, w):
    """The first w records appended to this disk's packs are on the disk (packs_sync, or a syncfs begun after they
    were written: w is read before the syncfs starts)."""
    if w > getattr(f, "pack_done", 0):
        f.pack_done = w


class State:
    def __init__(self):
        self.fss, self.by_dev, self.by_fsid = [], {}, {}
        self.all_fs = []              # every disk set up since start, by its number; one let go of stays here, marked gone
        self.dirs = kept("dirs")      # folder id -> [parent id or None, name (mount point for a root), kept?]
        self.names = kept("names")    # (folder id, name) -> id
        self.files = kept("files")    # id -> (mode, uid, gid)
        self.small = kept("small")    # id -> (pack record, size, mtime_ns, ctime_ns)
        self.shadow = kept("shadow")  # id -> (size, mtime_ns, ctime_ns)
        self.xat, self.sym, self.rdev = kept("xat"), kept("sym"), kept("rdev")
        self.oldstate, self.old_done = None, None        # what the maps held when we were last running (start-up only)
        self.gap_new, self.gap_moved, self.gap_changed = [], [], []
        self.gap_nobefore = []                # (disk, path, id, stat): changed while off, nothing of before held
        self.dlast, self.dlast_t = 0, 0.0      # the diary's last whole line at the start: its number and time
        self.state_t = None                   # the time of the last state record the start applied (pic_vouched)
        self.novouch = set()                  # remembered pictures made after that record: their lines say nv
        self.gapclamp = None                  # (from, to) while gap_pass writes its lines: their times stay inside
        self.born, self.young, self.stale, self.nohold = set(), {}, set(), set()
        self.swapf = {}                       # files carrying a swap header where copies are clones: never pictured (2.14)
        self.swapgone = None                  # path -> (when, what they held): copies let go because the file became swap
        self.bornt = {}                       # made-and-gone things: handle -> the moment written for their making
        self.live = False                     # True while settle_open writes down files still open for writing
        self.wnew = set()                     # files that were empty when somebody opened them to write, not closed yet
        self.mk = {}                          # a file in the making (empty when its writer opened it, not all writers gone) -> (time, diary number, pid)
                                              # with a 4th field, True, once a bookmark found it still empty (its start moves to that bookmark)
        self.mark_n = 0                       # diary number of the newest bookmark
        self.mkq = {}                         # a making that looked unfinished at a close -> [disk, look again at, step]
        self.mkq_at = 0.0
        self.mkpic = {}                       # a file in the making that a look pictured part-way -> (when that look began,
                                              # the diary number then; moved on to a bookmark that found it unchanged since)
        self.mark_t = 0.0                     # the newest bookmark's time
        self.mkdone = {}                      # file -> (path, since): a go-back to the newest bookmark finds it torn (it was being made then)
        self.spare = set()                    # diary lines whose kept copy an undo in progress still needs
        self.nopic = set()                    # files in use as disks: held against deletion, never pictured
        self.swapnow = set()                  # swap files in use now: not even held (the system will not let a
                                              # second name of one go while it is in use, 3 Dec)
        self.tsig = kept("tsig")      # id -> (size, mtime_ns) for files held by a tracker only
        self.gate_pause = 0.0
        self.wopen = kept("wopen")
        self.pseq = {}                        # file -> the diary number that was current when its standing picture was finished
        self.grow = {}                        # file -> how many grow lines share its standing picture (grow_picture)
        self.nr_stale = False                 # a disk was added after the no-room map was read: read the diary once more
        self.wtime = {}                       # still-open file -> (time, diary number) when its picture was last known to match it
        self.wdirty = {}                      # still-open file -> [time, diary number, last event, disk, folder, name]: written since then
        self.precopy = {}                     # file -> (store name, sig): a copy a bookmark made in its own thread (mark_copy_run)
        self.markp = None                     # a bookmark waiting for its copies: {"jobs", "reply", "until"}
        self.ctl_hold = []                    # bookmark and go-back requests that came while one waits: served after it
        self.mark_rate = {}                   # disk tag -> bytes a second the last bookmark copy there went at
        self.mark_spoilt = {}                 # file -> when a bookmark's copy of it was spoilt by a write (_now)
        self.mod_clear = (time.time(), 0)     # when, and at which diary number, no content-changed event was waiting
        self.mod_first = None                 # the same pair for the events waiting now: nothing among them is older
        self.mod_tok, self.mod_tok_at = MOD_BURST, time.time()
        self.wsweep_at = 0.0
        self.reborn, self.lin = {}, {}
        self.foreign = {}                     # folder inside a watched disk that is a volume of its own -> True (not watched)
        self.covered = set()                  # folders a mount of the same disk covered at the first look: learned, not walked
        self.deadrec = {}                     # file whose last name just went -> what its delete line said (see name_gone)
        self.held, self.heldn = {}, 0
        self.noroom = None                     # file -> row: its changes go through with no copy kept, for want of room
        #                                        (None: not read from the diary yet, see noroom_map)
        self.owed = []                        # diary lines about let-through changes that the diary had no room for
        self.again = []                        # the last files whose keeping began again when room came back
        self.thin = None                       # the last in-between versions let go to make room (relieve), newest
        #                                        last (None: not read from the diary yet, see thin_rows)
        self.hold_since = {}                   # (program, file) -> when its wait for room began
        self.gaps, self.unprot, self.undone = [], collections.deque(maxlen=50), set()
        self.churn, self.churn_at = {}, 0.0   # thing -> how often it moved in the CHURN_S window that began at churn_at
        self.churny = {}                      # things moving again and again: thing -> when it last moved (see CHURN_N)
        self.folds = {}                       # folder -> the moves in it not written one by one yet (see fold_close)
        self.fold_dirs = set()                # folders moved while folded: what is kept under them is looked at after
        self.lessgaps = collections.deque(maxlen=50)     # the "fold" gap lines written: shown by sk status
        self.missgaps = collections.deque(maxlen=500)    # the "missed" gap lines written: the long ones shown by sk status
        self.stats = collections.Counter()
        self.seq, self.jfd, self.jlock = 0, -1, threading.Lock()
        self.jtorn = False                    # the diary may end in half a line: the next line starts with a newline
        self.locks = [threading.Lock() for _ in range(256)]
        self.qlock = threading.Lock()
        self.read_total = self.done_total = 0
        self.qsamp = collections.deque()      # (time, bytes queued in all by then) on the events channel: see MISS_SPAN
        self.ev_lb = None                     # while a read's events are handled: they were queued after this moment
        self.missed = {}                      # folder -> the stretch in which things in it were found gone unseen
        self.ghosts = {}                      # made-and-gone things -> their path (events in a folder we never saw)
        self.ghosts_pruned = 0.0              # when the made-and-gone things were last looked over for age (ghost_put)
        self.snap_put_off_since = None        # when the save of what exists was first put off, while it still is
        self.done_mono = 0.0                  # when the events thread last handled an event (the gate's progress)
        self.saving = False                   # the events thread is writing down what exists: not stuck (release_gate)
        self.undoing = self.busy = False
        self.gate_on = self.watching = False
        self.scanning = True
        self.started = time.time()
        self.rules, self.file_ex, self.metas = [], set(), {}
        self.objn = self.undo_id = 0
        self.cur_undo = None
        self.gb_stopped, self.gb_live, self.gb_names = [], None, {}   # go-backs that did not finish (gb_begin)
        self.gb_warm = False                  # the start's own preview of them is still to come (gb_warm_run)
        self.pcache = {}
        self.alive_fd = -1
        self.other = []
        self.idle_at = self.last_ev = 0.0     # last moment the event queue was seen empty / last stamped event
        self.mod_at = 0.0                     # when content-changed events were last read
        self.modhot = {}                      # hk -> [path, fs, last event, last settle, who]: changing with no open we saw
        self.nofloor = False                  # the line being written is stamped by its own evidence only
        self.gap_from, self.gap_paths = None, []
        self.ran_before = False               # a disk's "alive" file was there at start: this is not the first run
        self.stopping = False

    def ilock(self, hk):
        return self.locks[hk[-1]]


# ------------------------------------------------------------------ what is kept and what is not
def disks_in_files():
    """Files the system is using as a disk right now (a mounted disk image, a swap file).  The kernel writes into
    them without opening them, so no before-picture can ever be current; what is ON a mounted image is kept through
    the place it is mounted.  The file itself is still held against being deleted."""
    out = set()
    try:
        for d in os.listdir("/sys/block"):
            if d.startswith("loop"):
                try:
                    with open("/sys/block/%s/loop/backing_file" % d) as f:
                        p = f.read().strip()
                    if p.startswith("/"):
                        out.add(p[:-10] if p.endswith(" (deleted)") else p)
                except OSError:
                    pass
    except OSError:
        pass
    return out | swaps_now()


def swaps_now(src="/proc/swaps"):
    """Files in use as swap space right now.  None of them is given a second name, not even to hold it against
    deletion: while a file is swap the system refuses to delete any name of it, so a name in the store could not be
    let go, and a store holding one could not be removed until a restart (a real machine, 3 Dec: /swap.img, 8 GB, EPERM on
    `rm -rf /.scriptkitty` after uninstall).  What a swap file holds is worth nothing after a restart anyway."""
    out = set()
    try:
        with open(src) as f:
            for ln in f.read().splitlines()[1:]:
                b = ln.split()
                if len(b) > 1 and b[1] == "file":
                    # the kernel writes a space, tab, newline or backslash in the name as \ooo
                    out.add(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), b[0]))
    except OSError:
        pass
    return out


def build_policy():
    S.nopic = disks_in_files()
    S.swapnow = swaps_now()
    rules = {}
    for p, why in EXCLUDES:
        rules[p] = (False, why)
    for p in INCLUDES:
        rules[p] = (True, None)
    for p in CFG["exclude"]:
        rules[os.path.normpath(p)] = (False, "you asked for this to be left out")
    for p in CFG["protect"]:
        rules[os.path.normpath(p)] = (True, None)
    for fs in S.fss:
        rules[fs.sp] = (False, "ScriptKitty's own store")
    S.rules = sorted(rules.items(), key=lambda kv: -len(kv[0]))
    S.file_ex = {p for p, (keep, _) in S.rules if not keep}


OVERLAY = "/var/lib/docker/overlay2/"


def docker_inner(path):
    """Docker's folder for one container or layer keeps its files under diff.  "work" is the system's own
    scratch folder and "merged" is only where the container's view is mounted: nothing of a person's."""
    if not path or not path.startswith(OVERLAY):
        return False
    part = path[len(OVERLAY):].split("/", 2)
    return len(part) > 1 and part[1] in ("work", "merged")


def policy(path):
    if docker_inner(path):
        return False
    for pre, (keep, _) in S.rules:
        if path == pre or path.startswith(pre + "/") or pre == "/":
            return keep
    return True


def leads_to_keep(path):
    pre = path.rstrip("/") + "/"
    return any(keep and p.startswith(pre) for p, (keep, _) in S.rules)


# A Linux path is at most 4096 bytes, so no real folder is more than 2048 folders deep.  A walk up the parents in
# S.dirs that goes further is going round a circle: the saveoff gate (1 Dec) made one with `mount --bind / /mnt/rootview`
# (the bind's root has the top's handle, so the top got mnt/ as its parent), and dir_path walked it, a name a step,
# until the OOM killer came.  Now the walk stops, says so in the log once, counts it, and answers None (place
# unknown), as for a missing parent; pjoin and every caller already treat None so.
DIR_DEPTH_MAX = 2048
DIR_CIRCLES = [0]


def dir_circle(hk, cur):
    DIR_CIRCLES[0] += 1
    if DIR_CIRCLES[0] == 1:
        log("dir_path: the parents of folder %s go round in a circle (met at %s); its place is treated as unknown "
            "(said once; later circles are only counted)" % (hk[1:].hex(), cur[1:].hex()))


def dir_path(hk):
    p = S.pcache.get(hk)
    if p is not None:
        return p
    parts, cur = [], hk
    while True:
        d = S.dirs.get(cur)
        if d is None:
            return None
        if d[0] is None:
            base = d[1]
            break
        if len(parts) >= DIR_DEPTH_MAX:
            dir_circle(hk, cur)
            return None
        parts.append(d[1])
        cur = d[0]
    parts.reverse()
    p = os.path.join(base, *parts) if parts else base
    if len(S.pcache) > 20000:
        S.pcache.clear()
    S.pcache[hk] = p
    return p


def meta_of(st):
    m = (st.st_mode, st.st_uid, st.st_gid)
    return S.metas.setdefault(m, m)


def sig_of(st):
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def opath(fs, hk):
    try:
        return X.open_handle(fs.mfd, hk[1:], X.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError:
        return None


def oread(fs, hk):
    try:
        return X.open_handle(fs.mfd, hk[1:], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None


def oread_gone(fs, hk):
    """After oread gave None: True only when the file is no more (ENOENT, ESTALE, as room_back reads it); False
    for any other reason (too many open files, say), so the caller keeps it and looks again later."""
    try:
        fd = X.open_handle(fs.mfd, hk[1:], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as ex:
        return ex.errno in (errno.ESTALE, errno.ENOENT)
    os.close(fd)
    return False


def xget(fd):
    """Extended attributes (ACLs live here too) of an O_PATH fd, as {name: base64}. None when there are none."""
    p = "/proc/self/fd/%d" % fd
    try:
        names = os.listxattr(p)
    except OSError:
        return None
    if not names:
        return None
    out, total = {}, 0
    for n in names:
        try:
            v = os.getxattr(p, n)
        except OSError:
            continue
        total += len(v)
        if total > 65536:
            break
        out[n] = base64.b64encode(v).decode()
    return out or None


def tracker_stat(fs, hx):
    try:
        return os.stat(cur_name(hx), dir_fd=fs.sfd, follow_symlinks=False)
    except OSError:
        return None


# ------------------------------------------------------------------ the diary
def journal(op, path, who=None, t=None, **kw):
    own = kw.pop("_own", False)                # this one line is stamped by its own evidence (see S.nofloor)
    with S.jlock:
        S.seq += 1
        now = time.time()
        if S.gapclamp is not None and op in DATA_OPS:
            lo, hi = S.gapclamp                # it happened while we were not running: some time in that stretch
            t = min(max(t if t is not None else lo, lo), hi)
            kw["off"] = 1
        elif op in DATA_OPS and (S.nofloor or own) and t is not None:
            t = min(t, now)                    # read late on purpose (content-changed events): its own stamp stands
        elif op in DATA_OPS:
            # everything read after the last moment the queue was empty happened after that moment
            if t is not None and t - SLACK < S.idle_at < t:
                kw.setdefault("lo", round(S.idle_at, 4))   # where its window of doubt starts (see EDGE_WHY)
            t = max(t, S.idle_at) if t is not None else max(S.idle_at, S.last_ev)
            t = min(t, now) if t else now
            S.last_ev = t
        e = {"n": S.seq, "t": round(t if t is not None else now, 4), "op": op}
        if path is not None:
            e["path"] = path
        if who:
            e["w"] = who["id"]
            if who["id"] == SELF_ID and S.cur_undo:
                e["u"] = S.cur_undo
        for k, v in kw.items():
            if v is not None and v is not False:
                e[k] = v
        line = (json.dumps(e, separators=(",", ":")) + "\n").encode()
        if S.jtorn:
            # The last write stopped part way (a full disk, or a start after a stop mid-line): half a line may sit at
            # the end.  Without this newline the line below would be glued onto it and neither could be read (gate
            # R-A, 27 Nov: a cut-short fold close swallowed the next line, so a go-back over the flood named nothing).
            # A newline after a whole line is an empty line, which every reader of the diary skips.
            line = b"\n" + line
        try:
            if S.fss:
                S.fss[0].write_all(S.jfd, line)     # the diary must still be written on a disk that is full
                S.jtorn = False
            else:
                S.jtorn = os.write(S.jfd, line) != len(line)
        except BaseException:
            S.jtorn = True                      # how much of it reached the file is not known
            raise
        JSYNC[0] = S.seq                        # no map change after it reaches the disk before it does (see JSYNC)
        if SLOG.buf:
            SLOG.flush()                        # what the maps now hold follows the diary line, never leads it
    return e


def iter_journal():
    """The diary one line at a time.  For the readers that only need to go through it (sk status, the start, the
    hourly and 5-minute jobs): loading a 118 MB diary as a list took 637 MB, going through it this way 6 MB
    (measured on VM 115, 26 Nov, the diary a 60 s rename flood left)."""
    if read_journal is not _READ_JOURNAL:      # a test put its own diary in place
        yield from read_journal()
        return
    try:
        f = open(S.fss[0].root + "/journal.jsonl", "rb")
    except (OSError, IndexError):
        return
    with f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:
                pass


class JournalPass:
    """The diary, gone through again from the start each time it is iterated (see iter_journal)."""
    def __iter__(self):
        return iter_journal()


JGEN = [0]                                     # moves on each time expire writes the diary again


def read_journal():
    out = []
    try:
        with open(S.fss[0].root + "/journal.jsonl", "rb") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


_READ_JOURNAL = read_journal


HEAVY_CMDS = {"status", "list", "show", "space", "dump", "back", "undo", "free", "expire", "held"}
TRIM_AT = [0.0]


def trim_heap():
    """After a request that went through the diary: hand the freed memory back to the system.  Measured on VM 115
    (finding 7): after a go-back and some sk status calls over a 118 MB diary the service sat at 810 MB with nothing
    to do, because the freed pieces lay between ones still in use.  At most once a second."""
    now = time.monotonic()
    if now - TRIM_AT[0] < 1.0:
        return
    TRIM_AT[0] = now
    try:
        X.libc.malloc_trim(0)
    except (AttributeError, OSError):
        pass


MEM_T0 = [None]                                # when the first start memory line was written (monotonic)


def _mem_mb(text, key):
    for line in text.splitlines():
        if line.startswith(key + ":"):
            return int(line.split()[1]) // 1024
    return None


def mem_now():
    """This process's memory now and its highest so far (VmRSS, VmHWM), and its cgroup's now and peak, in MB.
    None for any that cannot be read (no cgroup v2, or no memory.peak on an older kernel)."""
    rss = hwm = cur = peak = None
    try:
        with open("/proc/self/status") as f:
            t = f.read()
        rss, hwm = _mem_mb(t, "VmRSS"), _mem_mb(t, "VmHWM")
    except (OSError, ValueError, IndexError):
        pass
    try:
        cg = None
        with open("/proc/self/cgroup") as f:
            for line in f:
                if line.startswith("0::"):
                    cg = line[3:].strip()
        if cg is not None:
            base = "/sys/fs/cgroup" + cg.rstrip("/")
            got = []
            for name in ("memory.current", "memory.peak"):
                try:
                    with open(base + "/" + name) as f:
                        got.append(int(f.read().split()[0]) >> 20)
                except (OSError, ValueError, IndexError):
                    got.append(None)
            cur, peak = got
    except (OSError, ValueError):
        pass
    return rss, hwm, cur, peak


def mem_phase(name):
    """One service-log line at a step of the start: memory now and highest, the process's and its cgroup's, so a
    restart's peak can be put on the step that made it.  Only a log line: never raises, changes nothing else."""
    try:
        now = time.monotonic()
        if MEM_T0[0] is None:
            MEM_T0[0] = now
        vals = mem_now()
        rss, hwm, cur, peak = ("-" if v is None else v for v in vals)
        log("start memory: %s at %.1f s: process %s MB (highest %s), cgroup %s MB (peak %s)"
            % (name, now - MEM_T0[0], rss, hwm, cur, peak))
        return vals
    except Exception:
        return None, None, None, None


NOTE_EVERY = 30.0                              # a long request: a line to the client this often (ctl, note=)


def ctl(kind, *args, wait=True, timeout=600, note=None):
    """note: for a client that asked for interim lines (sk back sends "notes": true), one every NOTE_EVERY seconds
    while this waits, so a long go-back is never taken for a service that stopped answering (sk gives up on a
    request after 600 s with no line at all: the 150,000-file go-back of the goback-hang gate, 3 Dec)."""
    ev, box = (threading.Event(), {}) if wait else (None, {})
    CTL.put((kind, args, ev, box))
    try:
        os.write(ctl_w, b"c")                  # only a wake-up: when the pipe is full, one is on its way already
    except BlockingIOError:
        pass
    if not wait:
        return None
    if note is None:
        done = ev.wait(timeout)
    else:
        t0 = time.monotonic()
        while True:
            left = timeout - (time.monotonic() - t0)
            done = ev.wait(max(0.0, min(NOTE_EVERY, left)))
            if done or left <= NOTE_EVERY:
                break
            try:
                note("Still working on it (%d s so far)." % int(time.monotonic() - t0))
            except Exception:
                pass
    if not done:
        return {"ok": False, "say": "ScriptKitty is busy and did not get to this in time. Try again in a moment."}
    return box.get("r")


# ------------------------------------------------------------------ holders
def read_all(fs, hk, size):
    """A small file's content for its look.  None: it is gone, or another program's lease stands in the way
    (EAGAIN; passed over as before).  Any other failure is raised: the look failed and settle1 writes that down."""
    try:
        fd = X.open_handle(fs.mfd, hk[1:])     # for reading, as oread
    except OSError as e:
        if e.errno in (errno.ESTALE, errno.ENOENT, errno.EAGAIN):
            return None
        raise
    try:
        return os.pread(fd, size + 1, 0)[:size + 1]
    finally:
        os.close(fd)


def new_oid():
    S.objn += 1
    return "%x%04x" % (int(time.time() * 1000), S.objn & 0xffff)


# A file that only grows (a log, a chat transcript written a line at a time) was copied whole at each save: the first
# run on a real machine (a real machine, 3 Dec, 0.2.1117 covering /) wrote 490 GB in 33 minutes for one transcript appended
# every 2 s.  Where the standing picture is the start of the file as it is now, the picture is grown instead: the
# change line gets a second name of that same picture as its "before" (marked gr: only its first bs bytes are that
# version), and only the new tail is copied onto the picture.  A picture is never written but at its end, so every
# earlier line's first bs bytes stay what they were.  A picture shared with anything but this file's own grow lines is
# never grown (the count is kept in memory only: after a restart, or when anything else links it, the whole copy is
# made as before).
GROW_MIN = 1 << 20           # a picture smaller than this is copied whole, as before
GROW_FULL_CMP = 64 << 20     # up to here the start of the file is compared byte for byte with the picture
GROW_PROBE = 64 << 10        # beyond it: the first and last 64 KiB and GROW_PROBES stretches between (the line says gs)
GROW_PROBES = 14


def _same_start(src_fd, pfd, n):
    """Are the first n bytes of the file (src_fd) the picture (pfd)?  -> (same, whole): whole is False when only the
    probes were compared (n over GROW_FULL_CMP): a change between two probes is not seen, and the line says gs."""
    if n <= GROW_FULL_CMP:
        off = 0
        while off < n:
            k = min(1 << 20, n - off)
            a, b = os.pread(src_fd, k, off), os.pread(pfd, k, off)
            if a != b or len(a) != k:
                return False, True
            off += k
        return True, True
    spots = [0, n - GROW_PROBE] + [(n - GROW_PROBE) * i // (GROW_PROBES + 1) for i in range(1, GROW_PROBES + 1)]
    for off in spots:
        a, b = os.pread(src_fd, GROW_PROBE, off), os.pread(pfd, GROW_PROBE, off)
        if a != b or len(a) != GROW_PROBE:
            return False, False
    return True, False


def _copy_tail(src_fd, pfd, frm, to):
    """The file's bytes frm..to written onto the picture at the same place (the picture is frm bytes long)."""
    off = frm
    while off < to:
        k = min(8 << 20, to - off)
        try:
            w = os.copy_file_range(src_fd, pfd, k, off, off)
        except (OSError, AttributeError):
            w = 0
        if not w:
            data = os.pread(src_fd, k, off)
            if not data:
                raise OSError(errno.EIO, "the file ended while its new tail was copied")
            w = os.pwrite(pfd, data, off)
        off += w


def grow_links_ok(hk, pst):
    """Is every name of the standing picture (pst) but its own one of this file's grow lines?  The count in S.grow
    only ever went up.  A name lets go when its line's copy is let go (expire, relieve): the picture then has fewer
    names than the count says, and every refusal from then on copied the file whole (the burn of 3 Dec came back that
    way).  Fewer names is only ever ours going: the count is brought down to them.  More names than the count is
    something else sharing the picture (a kept copy put back over it): never grown, as before."""
    g = S.grow.get(hk, 0)
    if 1 <= pst.st_nlink < 1 + g:
        S.grow[hk] = g = pst.st_nlink - 1
        S.stats["grow_resynced"] = S.stats.get("grow_resynced", 0) + 1
    return pst.st_nlink == 1 + g


def grow_picture(fs, hk, src_fd, st, old):
    """The standing picture (old: its sig) is the start of the file as it is now (st), and the file is longer: give
    the picture a second name for the change line and copy only the new tail onto it.  -> (obj, whole) for the line
    (obj "o:<id>" holds the old version in its first old[0] bytes; whole: the start was compared byte for byte), or
    None when it cannot be grown (the caller then takes the picture and copies the file whole, as before).  The
    caller holds the file's lock and has read S.pseq for its line."""
    if fs.cow or old is None or hk in S.novouch or old[0] < GROW_MIN or st.st_size <= old[0]:
        return None
    if fs.free() - (st.st_size - old[0]) < fs.floor:
        return None                            # the whole-copy path says what there is to say about room
    hx = hk[1:].hex()
    own = src_fd is None
    if own:
        src_fd = oread(fs, hk)
        if src_fd is None:
            return None
    pfd = -1
    try:
        try:
            pfd = os.open(shd_name(hx), os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fs.sfd)
        except OSError:
            return None
        pst = os.fstat(pfd)
        if pst.st_size != old[0] or not stat.S_ISREG(pst.st_mode) or not grow_links_ok(hk, pst):
            S.stats["grow_refused"] += 1
            return None
        same, whole = _same_start(src_fd, pfd, old[0])
        if not same:
            S.stats["grow_not_start"] += 1
            return None
        oid = new_oid()
        os.link(shd_name(hx), obj_name(oid), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd, follow_symlinks=False)
        try:
            _copy_tail(src_fd, pfd, old[0], st.st_size)
            now = os.fstat(src_fd)
            if (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                raise OSError(errno.EAGAIN, "written while its tail was copied")
        except OSError:
            # back as it was: the second name goes first, then the picture is cut back to the old version
            try:
                os.unlink(obj_name(oid), dir_fd=fs.sfd)
            except OSError:
                pass
            try:
                os.ftruncate(pfd, old[0])
            except OSError:
                S.shadow.pop(hk, None)         # it cannot be cut back: never left standing as the old version
                S.pseq.pop(hk, None)
            S.stats["grow_failed"] += 1
            return None
        S.grow[hk] = S.grow.get(hk, 0) + 1
        S.shadow[hk] = sig_of(st)
        S.pseq[hk] = S.seq
        S.stats["grown"] += 1
        S.stats["grown_bytes"] += st.st_size - old[0]
        whole = whole and hk not in PIC_PROBED  # caught up by probes only (stand_catch_up): its start was not compared
        if not whole:
            S.stats["grown_probed"] += 1
        return "o:" + oid, whole
    finally:
        if pfd >= 0:
            os.close(pfd)
        if own:
            os.close(src_fd)


def make_shadow(fs, hk, src_fd, st, progress=None, path=None, any_kind=False):
    """Take a separate picture of the file as it is now. src_fd: any readable fd of it (None: open it ourselves).
    progress: called as the copy goes; it may raise OSError to give the copy up (nothing is left behind).
    Where the picture is a clone, a file that carries a swap header gets none (-> False, section 2.14): the
    system refuses to use a file as swap while another file shares its blocks, and where a clone cannot be made
    (btrfs wants such a file without copy-on-write) each look would copy it whole.  any_kind: picture it all the
    same (a go-back is about to overwrite it, and that must stay undoable)."""
    hx = hk[1:].hex()
    pre = S.precopy.pop(hk, None) if S.precopy else None
    if pre is not None:
        # A bookmark copied this file in its own thread a moment ago (mark_copy_run), and nothing wrote to it while
        # it did.  If the file is still exactly that (same size and stamps), that copy is the picture: none again.
        if not fs.cow and pre[1] == sig_of(st):
            try:
                os.rename(pre[0], shd_name(hx), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)
            except OSError:
                pass
            else:
                S.shadow[hk] = sig_of(st)
                S.grow.pop(hk, None)
                S.pseq[hk] = S.seq
                S.stats["pictures"] += 1
                S.stats["picture_bytes"] += X.need_bytes(st)
                S.stats["mark_copy_used"] += 1
                return True
        try:
            os.unlink(pre[0], dir_fd=fs.sfd)
        except OSError:
            pass
    if not any_kind and not fs.cow and st.st_size >= PIC_BIG and pic_capped(fs, hk, path, st.st_size):
        return False                           # a whole copy of it is under PIC_GAP old: none now, the file is named
    if not any_kind and not fs.cow and SMALL < st.st_size < PIC_BIG and pic_budget_capped(fs, hk, path, st.st_size):
        return False                           # its copy budget is spent for now: none now, the file is named and owed
    own = src_fd is None
    if own:
        src_fd = oread(fs, hk)
        if src_fd is None:
            return False
    tmp = fs.tmp()
    dst = -1
    try:
        if fs.cow and not any_kind and st.st_size > SMALL:
            if X.swap_header(src_fd, st.st_size):
                S.swapf[hk] = path or S.swapf.get(hk) or ""
                S.stats["swap_not_pictured"] += 1
                return False
            S.swapf.pop(hk, None)
        dst = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fs.sfd)
        done = False
        if fs.cow:
            try:
                X.clone_file(src_fd, dst)
                done = True
            except OSError:
                pass
        if not done:
            if fs.free() < X.need_bytes(st):
                raise OSError(errno.ENOSPC, "no room for a copy")
            t_copy = time.monotonic()
            X.copy_file(src_fd, dst, st.st_size, progress)
            if LCAP is not None:
                LCAP.saw_copy(st.st_size, time.monotonic() - t_copy)   # the rate the lease wait is worked out from
        os.rename(tmp, shd_name(hx), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)
        picture_placed(fs, hk, st, fs.cow and done, path)
        return True
    except OSError:
        try:
            os.unlink(tmp, dir_fd=fs.sfd)
        except OSError:
            pass
        raise
    finally:
        if dst >= 0:
            os.close(dst)
        if own:
            os.close(src_fd)


def picture_placed(fs, hk, st, cloned, path=None):
    """A new standing picture of the file as st says it was has just been put in place (renamed to its shd name):
    the books that go with it.  make_shadow, and the "owedcopy" thread (owed_copy_one) under the file's lock.
    cloned: a copy-on-write clone (it costs no room, and no copy cap or budget counts it)."""
    S.shadow[hk] = sig_of(st)
    S.grow.pop(hk, None)                       # a new picture: no grow line shares it
    STAND.pop(hk, None)                        # the picture left standing for it (stand_picture) is no longer its own
    PIC_PROBED.discard(hk)
    S.pseq[hk] = S.seq                         # finished: no diary line written after this one has its bytes in it
    S.stats["pictures"] += 1
    S.stats["picture_bytes"] += 0 if cloned else X.need_bytes(st)
    if not cloned:
        if len(PIC_LAST) > 200000:
            PIC_LAST.clear()
        PIC_LAST[hk] = _now()
        if st.st_size < PIC_BIG:
            pic_budget_spent(pic_budget_key(fs, hk, path), st.st_size)   # a copy at a bookmark or a go-back counts too: its bytes are real
    PIC_OWED.pop(hk, None)                     # its newest bytes have a copy now: nothing is owed for it


def swap_still(fs, hk, size):
    """Does this file carry a swap header right now?"""
    fd = oread(fs, hk)
    if fd is None:
        return False
    try:
        return X.swap_header(fd, size)
    finally:
        os.close(fd)


PIC_GAP = 600.0          # seconds: at most one whole copy of the same file this often.  A chat transcript appended
#                          every 2 s was copied whole at each append on a real machine: 490 GB in 33 minutes (3 Dec)
PIC_LAST = {}            # file -> when its last whole copy was made (_now)
PIC_BIG = 64 << 20       # only a file this big or bigger is capped: the burn was a 477 MB file, and a document,
#                          source file or git object changed twice in 10 minutes must keep its in-between version
#                          (pair gate of 3 Dec on VM 115: with every file over 4 KB capped, a go-back after rm -rf
#                          lost 73 of 4,046 project files, and a 2 MB file edited in place could not be put back)
PIC_OWED = {}            # file -> (fs, path): a change of it went through capped, so its newest bytes have no copy.
#                          They get one when its gap ends (room_back's turn) or at the next bookmark, whichever comes
#                          first (pic_owed_sweep): the versions inside one gap become one version, the last
PIC_WHY = "it changed again within 10 minutes of its last whole copy, and one whole copy of a file is kept per 10 minutes"
PIC_BUDGET = 128 << 20   # bytes: whole copies of ONE file under PIC_BIG come to at most this much per PIC_BUDGET_SECS
#                          (a leaky bucket per file; the gate tunes this one number).  Files under PIC_BIG were never
#                          capped: one of 60 MB rewritten in place every 2 s would be copied at about 1.8 GB a minute
#                          (computed, 3 Dec).  At 128 MB a 2 MB document gets its first 64 copies at once and then one
#                          about every 9 s, so edits made by hand keep every version.  A file's first copy is never
#                          capped, and a capped file is owed (PIC_OWED): its newest bytes get one copy as soon as its
#                          bucket allows, and at a bookmark at once.  No ceiling across files here: the disk floor holds
PIC_BUDGET_SECS = 600.0
PIC_BKT = {}             # place (pic_budget_key: disk and path, not file id) -> (bytes in its bucket, when that was
#                          worked out (_now)); drains at PIC_BUDGET per 600 s
PIC_WHY_B0 = "it changes often, and whole copies of one file are kept up to "
_now = time.monotonic
STAND = {}               # file -> the sig its standing picture is of, where a change went through capped and the
#                          picture was left standing with a second name for the change line (stand_picture) instead
#                          of being taken.  Not its "before" for anything (it is not in S.shadow): the next bookmark,
#                          or its gap's end, copies the new tail onto it when the file only grew (stand_catch_up).
PIC_PROBED = set()       # files whose standing picture was caught up by probes only: their grow lines say gs


def pic_why_b():
    return PIC_WHY_B0 + "%d MB per 10 minutes" % (PIC_BUDGET >> 20)


def pic_why_capped(why):
    """Is this unkept line's reason one of the copy caps (not a disk short of room)?"""
    return why == PIC_WHY or str(why or "").startswith(PIC_WHY_B0)


def pic_budget_key(fs, hk, path=None):
    """The bucket a file's whole copies draw on: its place (its disk and its path), not its file id.  A program that
    saves by writing a new file and renaming it over the old one gives the file a new id at every save; keyed by
    file id, every such save was a first copy and never capped.  The file id only when no path is known.  A file
    moved to another path starts a bucket of its own there."""
    if not path or path == "?":
        try:
            path = live_path(hk)
        except Exception:
            path = None
    if not path or path == "?":
        return hk
    return ("p", fs.mnt, path)


def pic_budget_level(key):
    """Bytes in this bucket now (key: pic_budget_key), or None when it has had no whole copy yet: the first copy at
    a place is never capped."""
    b = PIC_BKT.get(key)
    if b is None:
        return None
    lvl = b[0] - (_now() - b[1]) * PIC_BUDGET / PIC_BUDGET_SECS
    return lvl if lvl > 0 else 0.0


def pic_budget_fits(key, size):
    """May a whole copy of size bytes be made now from this bucket (key: pic_budget_key)?  An empty bucket always
    takes one, so a file bigger than the budget is still copied once per drain."""
    lvl = pic_budget_level(key)
    return lvl is None or lvl <= 0 or lvl + size <= PIC_BUDGET


def pic_budget_spent(key, size):
    lvl = pic_budget_level(key) or 0.0
    if len(PIC_BKT) > 200000:
        PIC_BKT.clear()
    PIC_BKT[key] = (lvl + size, _now())


def pic_budget_capped(fs, hk, path, size):
    """True when this file's whole copies have used its budget for now: no copy is made now.  The change goes
    through as a capped one does (pic_capped): the diary line and status name the file and the moment, and the
    file is owed, so its newest bytes get one copy when the bucket allows it or at a bookmark (pic_owed_sweep)."""
    if pic_budget_fits(pic_budget_key(fs, hk, path), size):
        return False
    S.stats["pictures_budget_capped"] = S.stats.get("pictures_budget_capped", 0) + 1
    if len(PIC_OWED) > 200000:
        PIC_OWED.clear()
    PIC_OWED[hk] = (fs, path)
    try:
        noroom_note(fs, hk, path, size, why=pic_why_b())
    except Exception as ex:
        log("pic_budget_capped: could not write it down for", path, repr(ex))
    return True


def pic_capped(fs, hk, path, size):
    """True when this file had a whole copy made less than PIC_GAP ago: no copy is made now.  The change goes
    through the way a change with no room for a copy does (noroom_note): the diary line and status name the file
    and the moment, a go-back over that time names it as not put back unless an older kept copy of it is put back,
    and the next copy made after the gap ends that (kept_again).  Clones on a copy-on-write disk are never capped:
    they cost no room."""
    t = PIC_LAST.get(hk)
    if t is None or _now() - t >= PIC_GAP:
        return False
    S.stats["pictures_capped"] = S.stats.get("pictures_capped", 0) + 1
    if len(PIC_OWED) > 200000:
        PIC_OWED.clear()
    PIC_OWED[hk] = (fs, path)
    try:
        noroom_note(fs, hk, path, size, why=PIC_WHY)
    except Exception as ex:
        log("pic_capped: could not write it down for", path, repr(ex))
    return True


def stand_picture(fs, hk, st, old, path):
    """The standing picture (old: its sig) cannot be grown, and the whole copy that would follow is capped (a file
    of PIC_BIG or more copied whole under PIC_GAP ago).  Taking the picture there left nothing standing, and the next
    copy of the file was a whole one again; on a 200 MB log that is the burn.  Instead the picture gets a second name
    for the change line (the version before this change is all of it, so the line is marked gr with bs its size) and
    is left standing, outside S.shadow, for stand_catch_up.  The change goes through capped as before (pic_capped:
    PIC_OWED, the line naming the file).  -> (obj, whole) as grow_picture, or None (the caller takes the picture).
    The caller holds the file's lock and has read S.pseq for its line."""
    if fs.cow or old is None or st.st_size < PIC_BIG:
        return None
    t = PIC_LAST.get(hk)
    if t is None or _now() - t >= PIC_GAP:
        return None                            # not capped: the whole copy is made as before
    hx = hk[1:].hex()
    oid = new_oid()
    try:
        pst = os.stat(shd_name(hx), dir_fd=fs.sfd, follow_symlinks=False)
        if pst.st_size != old[0] or not stat.S_ISREG(pst.st_mode):
            return None
        os.link(shd_name(hx), obj_name(oid), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd, follow_symlinks=False)
    except OSError:
        return None
    S.grow[hk] = S.grow.get(hk, 0) + 1         # one more of its own lines shares it
    S.shadow.pop(hk, None)
    S.pseq.pop(hk, None)
    STAND[hk] = tuple(old)
    whole = hk not in PIC_PROBED
    S.stats["stood"] = S.stats.get("stood", 0) + 1
    pic_capped(fs, hk, path, st.st_size)       # owed, and the file named, as for any capped change
    return "o:" + oid, whole


def stand_catch_up(fs, hk, fd, st):
    """A picture left standing (STAND) is the start of the file as it is now (st): copy only the new tail onto it,
    and it is the file's standing picture again (S.shadow), so the bookmark has the file's newest bytes and its next
    change is grown.  The same rules as grow_picture: every other name of it is one of this file's grow lines, the
    picture is only ever written past its end, and a write while the tail is copied cuts it back.  Past
    GROW_FULL_CMP only probes are compared: the file is then in PIC_PROBED and its grow lines say gs.  -> True when
    caught up; False leaves the whole copy to pic_owed_sweep (a rewrite inside the old bytes, a shared picture)."""
    old = STAND.get(hk)
    if old is None or fs.cow or not stat.S_ISREG(st.st_mode) or st.st_size < old[0]:
        return False
    hx = hk[1:].hex()
    try:
        pfd = os.open(shd_name(hx), os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fs.sfd)
    except OSError:
        STAND.pop(hk, None)
        return False
    try:
        pst = os.fstat(pfd)
        if pst.st_size != old[0] or not stat.S_ISREG(pst.st_mode) or not grow_links_ok(hk, pst):
            S.stats["stand_refused"] = S.stats.get("stand_refused", 0) + 1
            return False
        if fs.free() - (st.st_size - old[0]) < fs.floor:
            return False
        same, whole = _same_start(fd, pfd, old[0])
        if not same:
            S.stats["stand_not_start"] = S.stats.get("stand_not_start", 0) + 1
            return False
        try:
            _copy_tail(fd, pfd, old[0], st.st_size)
            now = os.fstat(fd)
            if (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                raise OSError(errno.EAGAIN, "written while its tail was copied")
        except OSError:
            try:
                os.ftruncate(pfd, old[0])
            except OSError:
                STAND.pop(hk, None)            # cannot be cut back: never caught up again (its lines read only bs)
            S.stats["stand_failed"] = S.stats.get("stand_failed", 0) + 1
            return False
        STAND.pop(hk, None)
        S.shadow[hk] = sig_of(st)
        S.pseq[hk] = S.seq
        if not whole:
            PIC_PROBED.add(hk)
        PIC_OWED.pop(hk, None)
        S.stats["stand_caught_up"] = S.stats.get("stand_caught_up", 0) + 1
        S.stats["stand_caught_bytes"] = S.stats.get("stand_caught_bytes", 0) + st.st_size - old[0]
        return True
    finally:
        os.close(pfd)


def pic_owed_sweep(at_mark=False):
    """Coalescing: a file whose changes went through capped gets one copy of its newest bytes once its gap ends,
    and at a bookmark at once, so a go-back to the bookmark has them.  Outside bookmarks that is still at most one
    whole copy per file per PIC_GAP.  Only a file with no standing picture is pictured here: one that has a picture
    again got it from its own next change, and a new picture over a different standing one would drop that one with
    no diary line.  The file's unkept row ends (kept_again) only once the copy exists.  A copy the file changed under
    while it was made is dropped and owed again (looked at after the next gap or bookmark).  A file whose picture
    was left standing (stand_picture) and that only grew since gets its new tail copied onto it instead, at once
    (it costs the new bytes only); one that did not only grow gets the whole copy as above.  Returns the copies
    made, tails included."""
    n = 0
    for hk, (fs, path) in list(PIC_OWED.items()):
        t = PIC_LAST.get(hk)
        gap_on = not at_mark and t is not None and _now() - t < PIC_GAP
        if gap_on and hk not in STAND and pic_budget_key(fs, hk, path) not in PIC_BKT:
            continue                           # (a file under PIC_BIG goes by its copy budget, looked at below)
        fd = oread(fs, hk)
        if fd is None:
            if not oread_gone(fs, hk):
                continue                       # not gone (too many open files, say): still owed, looked at later
            PIC_OWED.pop(hk, None)             # gone: nothing is left to copy (room_back ends its row)
            STAND.pop(hk, None)
            continue
        made = False
        try:
            with S.ilock(hk):
                st = os.fstat(fd)
                if hk in S.shadow or not stat.S_ISREG(st.st_mode) or st.st_size <= SMALL:
                    PIC_OWED.pop(hk, None)
                    if hk not in S.shadow:
                        STAND.pop(hk, None)
                    continue
                if st.st_size < PIC_BIG:
                    gap_on = not at_mark and not pic_budget_fits(pic_budget_key(fs, hk, path), st.st_size)   # its
#                                                                    budget, not the gap
                if hk in STAND and stand_catch_up(fs, hk, fd, st):
                    made = True                # the new tail only: the picture is the file as of now
                    n += 1
                elif at_mark and not fs.cow and st.st_size >= PIC_BIG:
                    # A whole copy this big is not made on the events thread at a bookmark: one of 1 GiB held it
                    # there for the whole copy (gate of 4 Dec, r3).  The "owedcopy" thread makes it, one file at a
                    # time, of the bytes this bookmark saw (the stamps read here, under the file's lock), and drops
                    # it if the file is not as it was here when the copy opens it, or changes meanwhile.  Until it
                    # exists the file stays owed and its unkept row stands, so a go-back to this bookmark names the
                    # file as changed while it was being written, as for any capped change (decided 4 Dec).
                    owed_later(fs, hk, path, sig_of(st))
                    continue
                elif gap_on:
                    continue                   # did not only grow: the whole copy waits for its gap's end
                elif fs.free() - X.need_bytes(st) < fs.floor:
                    continue                   # no room: the low-disk rules decide, and the row stays
                # any_kind: past the cap at a bookmark (one copy per bookmark).  Capped files are never on a
                # copy-on-write disk, so it skips nothing else here.
                elif not make_shadow(fs, hk, fd, st, path=path, any_kind=at_mark):
                    continue
                elif sig_of(os.fstat(fd)) != sig_of(st):
                    S.shadow.pop(hk, None)     # written while it was copied: not a picture of any moment
                    S.pseq.pop(hk, None)
                    try:
                        os.unlink(shd_name(hk[1:].hex()), dir_fd=fs.sfd)
                    except OSError:
                        pass
                    PIC_OWED[hk] = (fs, path)
                    S.stats["coalesce_torn"] = S.stats.get("coalesce_torn", 0) + 1
                    continue
                else:
                    made = True
                    n += 1
                    S.stats["pictures_coalesced"] = S.stats.get("pictures_coalesced", 0) + 1
        except OSError:
            continue                           # no room after all, or it went away under us: looked at again later
        finally:
            os.close(fd)
        if made:
            kept_again(fs, hk, live_path(hk) or path)
    return n


# ------------------------------------------------------------------ whole copies a bookmark owes, on a thread of its own
_OWED_LOCK = threading.Lock()
_OWED_Q = collections.deque()        # (fs, hk, path): owed files of PIC_BIG or more a bookmark left for the thread
_OWED_ON = set()                     # files asked for and not yet done: never asked twice
_OWED_SIG = {}                       # file -> its stamps (sig_of) as the last bookmark that asked for it saw them
_OWED_EV = threading.Event()
_OWED_THREAD = [None]
_OWED_N = [0]                        # asked for and not yet done (owed_wait)


def owed_later(fs, hk, path, sig):
    """Have the whole copy a bookmark owes this file made on the "owedcopy" thread (owed_copy_one), and come back
    at once.  Called by pic_owed_sweep at a bookmark, with the file's lock held: this takes only _OWED_LOCK, which
    the thread never holds while it waits for a file's lock.  sig: the file's stamps as this bookmark saw them; the
    copy is made only of the file as it was then.  A later bookmark's ask gives the stamps it saw, which replace
    these.  -> False if it was already asked for."""
    with _OWED_LOCK:
        _OWED_SIG[hk] = sig
        if hk in _OWED_ON:
            return False
        _OWED_ON.add(hk)
        _OWED_Q.append((fs, hk, path))
        _OWED_N[0] += 1
        if _OWED_THREAD[0] is None or not _OWED_THREAD[0].is_alive():
            _OWED_THREAD[0] = threading.Thread(target=_owed_loop, name="owedcopy", daemon=True)
            _OWED_THREAD[0].start()
        _OWED_EV.set()
    S.stats["owed_off_thread"] = S.stats.get("owed_off_thread", 0) + 1
    return True


def owed_wait(timeout=30.0):
    """Wait until the copies owed_later() was asked for are made or dropped.  -> False if timeout came first."""
    end = time.monotonic() + timeout
    while _OWED_N[0] > 0:
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)
    return True


def _owed_loop():
    while True:
        with _OWED_LOCK:
            item = _OWED_Q.popleft() if _OWED_Q else None
            if item is None:
                _OWED_EV.clear()
        if item is None:
            _OWED_EV.wait()
            continue
        sig, made = None, False
        try:
            with _OWED_LOCK:
                sig = _OWED_SIG.get(item[1])
            made = owed_copy_one(*item, sig)
        except Exception as ex:
            log("owedcopy thread: could not copy", item[2], repr(ex))
        finally:
            with _OWED_LOCK:
                if not made and _OWED_SIG.get(item[1]) not in (None, sig):
                    _OWED_Q.append(item)        # a later bookmark asked meanwhile, with newer stamps: tried for it
                else:
                    _OWED_ON.discard(item[1])
                    _OWED_SIG.pop(item[1], None)
                    _OWED_N[0] = max(0, _OWED_N[0] - 1)


def owed_copy_one(fs, hk, path, sig):
    """The "owedcopy" thread: one whole copy of an owed file of PIC_BIG or more, made with no lock held, so the
    events thread goes on meanwhile.  sig: the stamps the bookmark that asked saw.  A file not as it was then when
    the copy opens it gets no copy: those are not that bookmark's bytes, and a go-back to it would give them as if
    they were.  The stamps are looked at again as the copy goes and once more under its lock before the copy is put
    in place: one written meanwhile gets no copy (it is not a picture of any moment).  Either way it stays owed, for
    the next bookmark or its gap's end, and its unkept row stands.  So does one with no room for the copy.  One that
    got a picture of its own meanwhile, or is no longer owed, is left alone.  The unkept row ends (kept_again) once
    the copy is in place.  -> True when the copy was made."""
    if hk not in PIC_OWED or hk in S.shadow:
        return False
    fd = oread(fs, hk)
    if fd is None:
        return False                           # gone, or not to be opened now: pic_owed_sweep looks at it again
    tmp, dst, made = None, -1, False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= SMALL:
            return False
        if sig is None or sig_of(st) != sig:
            S.stats["owed_bg_torn"] = S.stats.get("owed_bg_torn", 0) + 1
            S.stats["owed_bg_since_mark"] = S.stats.get("owed_bg_since_mark", 0) + 1
            return False                       # written since the bookmark: stays owed, the row stands
        if fs.free() - X.need_bytes(st) < fs.floor:
            S.stats["owed_bg_noroom"] = S.stats.get("owed_bg_noroom", 0) + 1
            return False                       # no room: the low-disk rules decide, and the row stays

        def still(_off):
            if sig_of(os.fstat(fd)) != sig:
                raise OSError(errno.EAGAIN, "written while it was copied")

        tmp = fs.tmp()
        dst = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fs.sfd)
        t_copy = time.monotonic()
        X.copy_file(fd, dst, st.st_size, still)
        if LCAP is not None:
            LCAP.saw_copy(st.st_size, time.monotonic() - t_copy)
        os.close(dst)
        dst = -1
        with S.ilock(hk):
            if hk in S.shadow or hk not in PIC_OWED:
                S.stats["owed_bg_moot"] = S.stats.get("owed_bg_moot", 0) + 1
                return False
            still(None)
            os.rename(tmp, shd_name(hk[1:].hex()), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)
            tmp = None
            picture_placed(fs, hk, st, False, path)
            made = True
            S.stats["pictures_coalesced"] = S.stats.get("pictures_coalesced", 0) + 1
            S.stats["owed_bg_made"] = S.stats.get("owed_bg_made", 0) + 1
    except OSError as ex:
        k = "owed_bg_torn" if ex.errno == errno.EAGAIN else "owed_bg_failed"
        S.stats[k] = S.stats.get(k, 0) + 1
        return False
    finally:
        if dst >= 0:
            os.close(dst)
        if tmp is not None:
            try:
                os.unlink(tmp, dir_fd=fs.sfd)
            except OSError:
                pass
        os.close(fd)
    if made:
        kept_again(fs, hk, live_path(hk) or path)
    return made


def take_shadow(fs, hk):
    """The standing picture becomes a numbered thing the diary can point at."""
    hx = hk[1:].hex()
    oid = new_oid()
    S.shadow.pop(hk, None)
    S.pseq.pop(hk, None)                       # (the caller read it first, for its diary line)
    S.grow.pop(hk, None)                       # taken: nothing grows it any more
    PIC_PROBED.discard(hk)
    try:
        os.rename(shd_name(hx), obj_name(oid), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)
    except OSError:
        return None
    return "o:" + oid


def grow_rebuild(src=None):
    """At start, off the events thread: the grow counts (S.grow) are kept in memory only, so after a restart every
    grown picture had more names than its count and was copied whole at its next change (one whole copy per file
    per restart, then capped: its versions inside the gap were not kept).  The diary says which copies were grow
    lines of which file: those still sharing the standing picture are counted, and where that count is every other
    name of the picture it is the file's grow count again.  Anything else sharing the picture leaves it uncounted
    (never grown, as before).  The diary is read a line at a time, and only lines marked gr are parsed."""
    try:
        src = src or (S.fss[0].root + "/journal.jsonl")
        by_mnt = {fs.mnt: fs for fs in S.fss}
        want = {}
        with open(src, "rb") as f:
            for line in f:
                if b'"gr"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                b = e.get("before")
                if e.get("op") != "change" or not e.get("gr") or not isinstance(b, str) or not b.startswith("o:"):
                    continue
                fs = by_mnt.get(e.get("fs"))
                try:
                    hk = fs.tag + bytes.fromhex(e.get("h") or "") if fs is not None else None
                except ValueError:
                    hk = None
                if hk is None or len(hk) < 2:
                    continue
                want.setdefault(hk, (fs, set()))[1].add(b)
        n = 0
        for hk, (fs, objs) in want.items():
            if hk not in S.shadow or S.grow.get(hk):
                continue
            with S.ilock(hk):
                if hk not in S.shadow or S.grow.get(hk):
                    continue
                try:
                    pst = os.stat(shd_name(hk[1:].hex()), dir_fd=fs.sfd, follow_symlinks=False)
                except OSError:
                    continue
                if pst.st_nlink < 2:
                    continue
                k = 0
                for o in objs:
                    try:
                        ost = os.stat(obj_path(o), dir_fd=fs.sfd, follow_symlinks=False)
                    except OSError:
                        continue
                    if (ost.st_dev, ost.st_ino) == (pst.st_dev, pst.st_ino):
                        k += 1
                if k and pst.st_nlink == 1 + k:
                    S.grow[hk] = k
                    n += 1
        S.stats["grow_rebuilt"] = n
        if n:
            log("grow counts found again for %d files" % n)
        return n
    except Exception:
        log("could not count grow lines again:", traceback.format_exc())
        return None


def ensure_tracker(fs, hk, fd):
    hx = hk[1:].hex()
    try:
        try:
            X.linkat_fd(fd, fs.sfd, cur_name(hx))
        except OSError as e:
            if e.errno != errno.ENOSPC or not fs.squeeze():
                raise
            X.linkat_fd(fd, fs.sfd, cur_name(hx))
    except OSError as e:
        if e.errno == errno.EEXIST:
            return True
        return False
    S.stats["trackers"] += 1
    sh = S.shadow.get(hk)
    if sh is not None:                     # our link moved the "changed" stamp; the picture is still good
        try:
            st = os.fstat(fd)
            if (st.st_size, st.st_mtime_ns) == sh[:2]:
                S.shadow[hk] = sig_of(st)
        except OSError:
            pass
    return True


def files_equal(fs, hk, name, size):
    a = oread(fs, hk)
    if a is None:
        return False
    try:
        b = os.open(name, os.O_RDONLY, dir_fd=fs.sfd)
    except OSError:
        os.close(a)
        return False
    try:
        off = 0
        while off < size:
            x, y = os.pread(a, 1 << 18, off), os.pread(b, 1 << 18, off)
            if x != y:
                return False
            if not x:
                break
            off += len(x)
        return os.fstat(b).st_size == size
    finally:
        os.close(a)
        os.close(b)


def lease_want(fs, hk, path=None):
    """This file is held by a second name only: ask the lease thread to stand in front of an emptying by path."""
    if fs.cow or LEASE_WAKE[1] < 0 or hk in LEASE:
        return
    if path is not None and path.startswith(NOLEASE):
        return
    LEASE_Q.append((fs, hk))
    try:
        os.write(LEASE_WAKE[1], b".")
    except OSError:
        pass


def lease_take(fs, hk):
    if hk in LEASE or hk not in S.tsig or hk in S.wopen or hk in S.nohold:
        return
    if len(LEASE) >= int(CFG["lease_max"]):
        S.stats["lease_skipped"] += 1
        return
    fd = oread(fs, hk)
    if fd is None:
        return
    try:
        X.standing_lease(fd, LEASE_SIG)
    except OSError:
        os.close(fd)                           # a program has it open for writing: the open hook covers that one
        return
    with LLOCK:
        if hk in LEASE:
            dup = True
        else:
            LEASE[hk], LEASE_FD[fd], dup = fd, (fs, hk), False
    if dup:
        os.close(fd)
    else:
        S.stats["leases_taken"] += 1
        if LCAP is not None:
            try:
                LCAP.need(os.fstat(fd).st_size)  # the system's wait must give this file's copy time (line 63)
            except Exception as e:
                log("lease wait:", repr(e))


def lease_drop(hk):
    """Give the lease up (closing does it).  Whoever was waiting for it goes on."""
    if hk not in LEASE:
        return
    with LLOCK:
        fd = LEASE.pop(hk, None)
        if fd is not None:
            LEASE_FD.pop(fd, None)
    if fd is not None:
        try:
            os.close(fd)
        except OSError:
            pass


def live_path(hk):
    """A name the file has now (slow: only for the rare line that has to name it)."""
    try:
        for (D, name), h in list(S.names.items()):
            if h == hk:
                p = pjoin(D, name)
                if p:
                    return p
    except Exception:
        pass
    return None


def lease_wait_s():
    """How long the system makes a caller wait for a lease (its owner can change it while we run)."""
    try:
        with open("/proc/sys/fs/lease-break-time") as f:
            return max(1, int(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return 45


def lcap_stop():
    """Put the system's own lease wait back (a stop, Ctrl-C).  A crash leaves it to the next start."""
    try:
        if LCAP is not None:
            LCAP.stop()
    except Exception:
        pass


def lease_broken(lfd, seen=None, slack=1.5):
    """The kernel says somebody waits for this lease: a program is emptying or cutting the file by path (or
    opening it for writing by a way that did not pass our hook).  They wait in the kernel until we give the
    lease up, at most the system's own limit (45 s by default).  Take the separate copy first.
    seen: when the lease thread learned of it; slack: how much earlier the wait may really have begun.  Past the
    limit the caller has gone on and the file may already be cut: what is there then is not a picture of
    anything, and that is said, not guessed."""
    seen = time.monotonic() if seen is None else seen
    until = seen + lease_wait_s() - slack

    def in_time(_off=0):
        if time.monotonic() > until:
            raise OSError(errno.ETIMEDOUT, "the system stopped waiting")
    with LLOCK:
        ent = LEASE_FD.get(lfd)
        if ent is None:
            return
        try:
            if not X.lease_asked_for(lfd):
                return                         # an old signal: this descriptor now holds another, quiet lease
        except OSError:
            pass
        fs, hk = ent
        LEASE_FD.pop(lfd, None)                # ours alone from here on: nobody else closes it under us
        LEASE.pop(hk, None)
    path = None
    try:
        st = os.fstat(lfd)
        if st.st_size > SMALL and fs.free() - X.need_bytes(st) < fs.floor and S.shadow.get(hk) != sig_of(st):
            ctl("relieve", fs, X.need_bytes(st), hk[1:].hex(), timeout=15)   # only in-between pictures may make the room
        with S.ilock(hk):
            st = os.fstat(lfd)
            cur, size, hx = sig_of(st), st.st_size, hk[1:].hex()
            if hk not in S.wopen and hk not in S.nohold and S.shadow.get(hk) != cur and time.monotonic() > until:
                # too late (the copy before ours took long, or we were asked late): the caller has gone on
                path = live_path(hk) or "?"
                note_unprotected(path, "it was emptied or cut before a copy could be made", hk, fs)
                return
            if size > SMALL and hk not in S.wopen and hk not in S.nohold and S.shadow.get(hk) != cur:
                if fs.free() - X.need_bytes(st) < fs.floor // 4:
                    path = live_path(hk) or "?"
                    noroom_note(fs, hk, path, size, None, "there was no room on the disk to keep a copy before it was emptied")
                    return
                old = S.shadow.get(hk)
                if old is not None and hk not in S.born:
                    if not (old[0] == size and size <= CMP_MAX and files_equal(fs, hk, shd_name(hx), size)):
                        path = live_path(hk) or "?"
                        pn = S.pseq.get(hk)
                        b = take_shadow(fs, hk)
                        journal("change", path, None, t=ev_t(st), fs=fs.mnt, h=hx, before=b, bs=old[0],
                                bm=old[1], size=size, uid=st.st_uid, lost=(b is None),
                                **({"pn": pn} if pn is not None and b is not None else {}))
                t0 = time.monotonic()
                try:
                    make_shadow(fs, hk, lfd, st, in_time)
                except OSError as ex:
                    if ex.errno != errno.ETIMEDOUT:
                        raise
                    path = live_path(hk) or "?"
                    note_unprotected(path, "it is too big to copy in the %d s the system waits before it lets a "
                                     "file be emptied" % lease_wait_s(), hk, fs)
                    return
                if sig_of(os.fstat(lfd)) != cur:
                    # The system stopped waiting for us (the file is too big to copy in the time it allows) and
                    # the file changed under the copy: that copy is not a picture of anything.
                    S.shadow.pop(hk, None)
                    try:
                        os.unlink(shd_name(hx), dir_fd=fs.sfd)
                    except OSError:
                        pass
                    path = live_path(hk) or "?"
                    note_unprotected(path, "it was emptied before a copy could be finished", hk, fs)
                    return
                S.stats["lease_pictures"] += 1
                if S.noroom and hk in S.noroom:
                    kept_again(fs, hk, live_path(hk) or None)
                S.stats["lease_wait_ms"] += int((time.monotonic() - t0) * 1000)
    except Exception as e:
        try:
            note_unprotected(path or live_path(hk) or "?", "a copy could not be made first", hk, fs)
            log("picture at a lease failed:", repr(e))
        except Exception:
            pass
    finally:
        try:
            os.close(lfd)                      # gives the lease up: the caller goes on
        except OSError:
            pass


def lease_loop():
    scan_at = time.monotonic()
    while True:
        try:
            rl = X.readable([LEASE_SFD, LEASE_WAKE[0]], 0 if LEASE_Q else 5.0)
        except OSError:
            time.sleep(0.05)
            continue
        try:
            if LEASE_WAKE[0] in rl:
                try:
                    os.read(LEASE_WAKE[0], 65536)
                except OSError:
                    pass
            if LEASE_SFD in rl:
                for fd in X.signal_fd_read(LEASE_SFD):
                    LPOOL.submit(lease_broken, fd, time.monotonic())
            n = 0
            while LEASE_Q and n < 500:
                fs, hk = LEASE_Q.popleft()
                n += 1
                try:
                    lease_take(fs, hk)
                except Exception:
                    S.stats["lease_errors"] += 1
            now = time.monotonic()
            if now - scan_at >= 5.0:           # a signal can be lost when very many wait at once: ask each lease
                scan_at = now
                for hk, fd in list(LEASE.items()):
                    try:
                        if X.lease_asked_for(fd):
                            LPOOL.submit(lease_broken, fd, now, 6.5)   # found by asking: it may have waited 5 s already
                    except OSError:
                        pass
        except Exception:
            S.stats["lease_errors"] += 1


def wopen_set(hk, who=None):
    """A program has this file open for writing, and the picture we hold matches the file as of now."""
    S.wopen[hk] = who if isinstance(who, dict) else 1
    S.wtime[hk] = (time.time(), S.seq)
    S.wdirty.pop(hk, None)


def settle(fs, path, hk, who, closing=True):
    """A file was just saved (or first seen): bring what we hold up to date and write down what changed.
    For a file its writer kept open a while, the line also says since when it was being written ("since", "sn"):
    the picture in "before" is how the file was up to then, and nothing is known about the time in between."""
    if not (closing and hk in S.mk):
        return settle1(fs, path, hk, who, closing)
    try:
        return settle1(fs, path, hk, who, closing)
    finally:
        making_end(fs, hk)


def mk_since(mk):
    """Up to when a file in the making is KNOWN to have been empty: its start (its writer opened it, empty; or
    the bookmark that looked and found it still empty).  A go-back to a moment before this puts the empty file
    back, which is exact; from here on, up to the file's last change, the file is torn: named and left.  Cut
    down to the millisecond, never rounded up.  Nothing later is known without a look: the kernel raises a
    content-changed event when a write call returns, and the bytes land during the call, so an empty queue of
    those events does not prove an empty file."""
    return int(mk[0] * 1000) / 1000.0


def making_end(fs, hk):
    """A writer of a file in the making has closed it.  The making is over when no writer is left.  That is
    asked only where it can matter (a big file, or one a bookmark fell inside the making of): an ordinary new
    file is finished at its close and pays nothing here."""
    mk = S.mk.get(hk)
    if mk is None:
        return
    try:
        if (S.mark_n > mk[1] or hk in S.tsig or hk in S.shadow) and hk in S.files and writers_remain(fs, hk):
            # Another writer has it, or the kernel has not finished this close yet: it tells of a close before
            # it counts the writer out, and on ext4 a file that was cut to nothing at its open is flushed in
            # between.  Look again shortly (making_recheck), so a finished file is not called unfinished.
            S.stats["making_waits"] += 1
            S.mkq[hk] = [fs, time.time() + 0.2, 0.2]
            S.mkq_at = min(q[1] for q in list(S.mkq.values()))
            return
    except Exception:
        S.stats["event_errors"] += 1
    S.mk.pop(hk, None)
    S.mkq.pop(hk, None)
    S.mkpic.pop(hk, None)


def torn_note(hk, path, e):
    """A line for a file in the making was written.  When a go-back to the newest bookmark would find it torn
    (the same test as pick's), status and held name the file from now on, also after its making is over."""
    try:
        if S.mark_n and e.get("sn", S.mark_n) < S.mark_n < e["n"] and not (e.get("live") and e["t"] <= S.mark_t):
            if len(S.mkdone) >= 1000:
                S.mkdone.clear()
            S.mkdone[hk] = (path, e.get("since"))
    except Exception:
        S.stats["event_errors"] += 1


def making_recheck(force=False):
    """Makings that looked unfinished at a close: over by now?  Each is asked again after 0.2 s, then at twice
    the wait each time, up to every 30 s (a real second writer may hold a file for hours)."""
    now, nxt = time.time(), None
    for hk, q in list(S.mkq.items()):
        if hk in S.mk and not force and now < q[1]:
            nxt = q[1] if nxt is None else min(nxt, q[1])
            continue
        over = hk not in S.mk or hk not in S.files
        if not over:
            try:
                over = not writers_remain(q[0], hk)
            except Exception:
                S.stats["event_errors"] += 1
                over = True
        if over:
            S.stats["making_wait_over"] += 1
            S.mk.pop(hk, None)
            S.mkq.pop(hk, None)
            S.mkpic.pop(hk, None)
        else:
            q[2] = min(q[2] * 2, 30.0)
            q[1] = now + q[2]
            nxt = q[1] if nxt is None else min(nxt, q[1])
    S.mkq_at = nxt if nxt is not None else 0.0


def still_empty(hk):
    fs = next((f for f in S.fss if f.tag == hk[:1]), None)
    fd = opath(fs, hk) if fs is not None else None
    if fd is None:
        return False
    try:
        return os.fstat(fd).st_size == 0
    except OSError:
        return False
    finally:
        os.close(fd)


def _drop_pictures(fs, path, hk):
    """look_failed's half that drops what we hold of the file.  Caller holds the file's lock."""
    S.small.pop(hk, None)
    if hk in S.shadow:
        # A big file's standing picture is how the file was BEFORE the change this look came for.  Left
        # standing, the file's next change would carry it as "how the file was before", and a go-back to a
        # moment between the two would put the older content back and say done.  Taken out, it lies in the
        # store under no diary line (room only), and the next change finds no picture and is written down as
        # one that cannot be put back: named and left.  If it cannot be moved it must still not stand.
        # (Decided 13 Nov.)
        try:
            if take_shadow(fs, hk) is None:
                os.unlink(shd_name(hk[1:].hex()), dir_fd=fs.sfd)
        except Exception as ex:
            log("a standing picture could not be taken out after a failed look:", path, ex)
        S.shadow.pop(hk, None)
        S.pseq.pop(hk, None)
        S.stats["pictures_set_aside"] += 1


def look_failed(fs, path, hk, e):
    """The look at a changed file could not be made, and not because the file is gone: drop the small picture
    and write the could-not-protect note (settle1 says why)."""
    with S.ilock(hk):                          # under the file's lock, as every picture is made: never called with it held
        _drop_pictures(fs, path, hk)
    try:
        note_unprotected(path, "the copy failed (%s)" % (os.strerror(e.errno) if e.errno else e), hk, fs)
    except Exception as ex:
        log("a failed look could not be written down:", path, ex)


def opath_look(fs, path, hk):
    """opath for a look.  A file that cannot be opened for it, and is not gone (no file handle left), is a look
    that failed: written down, not passed over in silence as it was until 13 Nov."""
    try:
        return X.open_handle(fs.mfd, hk[1:], X.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError as e:
        if e.errno not in (errno.ESTALE, errno.ENOENT):
            S.stats["settle_errors"] += 1
            look_failed(fs, path, hk, e)
        return None


def settle1(fs, path, hk, who, closing=True):
    fresh = hk in S.wnew
    wd, wt = S.wdirty.get(hk), S.wtime.get(hk)
    since = (wd[0], wd[1]) if wd else (None if closing else wt)
    if since is None and hk in S.mkpic and hk in S.mk and hk not in S.wopen:
        # In the making, and a look pictured it part-way (a content-changed event, or the look before a go-back):
        # that picture is the file as of that look, and nothing is known of the time since.  The line says so: a
        # go-back to a time from that look on finds the file torn, names it and leaves it.  Without this the
        # part-way picture was put back as if it were the file at that time (the cut files of the examiner's
        # second look, 13 Nov).  The line carries the look's diary number too, moved on to the newest bookmark
        # that found the file still as pictured (handle_ctl "mark"): a go-back to a LATER bookmark finds it torn
        # as well.  Without the number every bookmark took the part-way picture for the file's bytes: a database
        # its program made and held open was pictured once at 8 KB, never again (mod_settle waits for the save of
        # a big new file), and a go-back to a bookmark minutes later wrote those 8 KB over 105 MB and said done
        # (F2, pair gate of 3 Dec, VM 115).
        since = S.mkpic[hk]
    t0 = (time.time(), S.seq)
    if closing:
        S.mkpic.pop(hk, None)
        S.wopen.pop(hk, None)
        S.wnew.discard(hk)
        S.wdirty.pop(hk, None)
        S.wtime.pop(hk, None)
    if path in S.file_ex or hk in S.nohold:
        return
    fd = opath_look(fs, path, hk)
    if fd is None:
        if hk in S.small or hk in S.shadow:
            S.stale.add(hk)
        return
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return
        with S.ilock(hk):
            r = _settle(fs, path, hk, fd, st, who, fresh, since, mid=not closing)
            if S.noroom and hk in S.noroom and hk in S.shadow:
                kept_again(fs, hk, path, who)  # there was room for this picture: from here on it is kept
        if not closing and r is not False and hk in S.wopen:
            S.wtime[hk] = t0                   # the picture we hold is the file as of this look
            S.wdirty.pop(hk, None)
        elif not closing and r is not False and hk in S.mk:
            S.mkpic[hk] = t0                   # the same, for a file in the making that no program is known to hold
    except OSError as e:
        S.stats["settle_errors"] += 1
        if e.errno == errno.ENOSPC:
            note_unprotected(path, "there was no room to keep a copy", hk, fs)
        elif e.errno not in (errno.ESTALE, errno.ENOENT):
            # The look failed for another reason (an I/O error, no file handle left): the change is not in the
            # diary and no picture of it is kept.  Say so, as for no room: a go-back over it then names the file,
            # leaves it and does not end with 0.  Nothing is guessed about its content.  Before this the look
            # only counted the failure, and a go-back said nothing (the examiner, 13 Nov, from reading).  A
            # file that is gone (the two errors left out) has a line of its own for that.
            # The small picture we hold is from before that change, and no newer one could be kept: it must not
            # stand as how the file was before its NEXT change (a go-back to a moment between the two put that
            # older content back and said done).  Dropped: the next change is written down as lost.
            look_failed(fs, path, hk, e)
    finally:
        os.close(fd)


def settle_open():
    """Before going back.  A file some program still has open for writing has had no "saved" moment, so what
    was written to it since it was opened is not in the diary yet: compare each with the picture taken at its
    open and write the change down now.  (Without this a file changed by a program that never closes it, a
    database or a long-running job, stayed changed after an undo and nothing said so.)  The line is stamped
    with when the file last changed and marked live, so a go-back to a moment after that leaves it alone.
    The same for a file still being made (S.mk): of a big one nothing is pictured until it is closed, and
    without its line here a go-back to a moment inside its making left it alone and said nothing (R51)."""
    n = 0
    if not S.wopen and not S.mk:
        return 0
    want, where = set(S.wopen) | set(S.mk), {}
    for (D, name), h in S.names.items():       # the name it has now (asking the kernel could answer with our own
        if h in want and h not in where:       # link to it in the store)
            where[h] = (D, name)
    for hk in want:
        w = S.wopen.get(hk)
        fs = next((f for f in S.fss if f.tag == hk[:1]), None)
        path = pjoin(*where[hk]) if hk in where else None
        if fs is None or path is None:
            continue
        was = S.nofloor
        S.nofloor, S.live = True, True
        try:
            settle(fs, path, hk, w if isinstance(w, dict) else None, closing=False)
            n += 1
        except Exception:
            S.stats["event_errors"] += 1
        finally:
            S.nofloor, S.live = was, False
        if hk in S.wopen and isinstance(w, dict):
            S.wopen[hk] = w
    return n


def writers_remain(fs, hk):
    """Has some program a kept file open for writing?  True only when the read lease is refused with EAGAIN (the
    kernel's own answer, held_for_writing).  False: nobody, or cannot tell (no leases on this filesystem: EINVAL,
    EACCES, ENOLCK).  Cannot tell was True before, so on a filesystem without leases every big kept file looked
    held: a making wait was kept open on it (making_recheck, up to every 30 s for good) and each change made a whole
    picture.  Now it is counted (writers_cannot_tell) and handled as a file nobody holds (row-70 fault 1, 30 Nov)."""
    fd = oread(fs, hk)
    if fd is None:
        return False
    try:
        w = held_for_writing(fd)
        if w is None:
            S.stats["writers_cannot_tell"] += 1
            return False
        return w
    finally:
        os.close(fd)


def held_for_writing(fd):
    """Does some program still have this file open for writing?  (A read lease is refused with EAGAIN while it
    does.)  True / False, or None: cannot tell, the lease is refused for another reason (a filesystem without
    leases).  None is not a writer: picture_held makes no whole copy for it (row-70 fault 1, 30 Nov)."""
    w = X.writer_state(fd)
    if w is False:
        X.drop_lease(fd)
    return w


def fd_equals(fs, fd, name, size):
    """Does the store file name hold the same bytes as the open fd, both size long?"""
    try:
        b = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fs.sfd)
    except OSError:
        return False
    try:
        if os.fstat(b).st_size != size:
            return False
        off = 0
        while off < size:
            x, y = os.pread(fd, 1 << 18, off), os.pread(b, 1 << 18, off)
            if x != y:
                return False
            if not x:
                break
            off += len(x)
        return off == size
    finally:
        os.close(b)


def open_nobody_writes(fd):
    """The open gate's question: does nobody, this opener included, mean to write this file?  Asked through
    writer_state, the same reader as writers_remain and held_for_writing, so the paths cannot drift apart.
       True  = nobody writes, and we now hold a read lease until drop_lease(fd).
       False = somebody writes (EAGAIN), or cannot tell (no leases here: EINVAL, EACCES, ENOLCK).  Cannot tell stays
               on the safe side at the open gate (the file is treated as having a writer, so it is pictured), but it
               is counted (writers_cannot_tell), so the stats show how often that side costs a picture."""
    w = X.writer_state(fd)
    if w is None:
        S.stats["writers_cannot_tell"] += 1
        return False
    return w is False


def picture_held(fs, hk, tr, path):
    """From the 26 Nov break test (limits.html, "Found by the break test"): a big file kept by a second name
    (the tracker, "c:") is renamed over or deleted while a program still holds it open for writing.  The kept file
    is the old file itself, so what that program writes after the rename lands in the kept copy, and a go-back put
    those later writes back (since 30 Nov it names the file, but the bytes were still the later ones).  Its last
    name is gone now, so no new writer can open it by name: a picture taken here, while it still is what the line
    writes down (tr), is the bytes of that moment.  True: the picture is kept (shd, "s:"), the same as one taken
    while a writer was open.  False: nobody holds it for writing, or no picture could be made (no room, or it was
    written while we copied, or the copy ran past HELD_PIC_SECS); the line then keeps "c:" and kept_later names the
    file if it changes later.
    A picture already standing (one taken while the file was open, say) that holds these very bytes is used as it
    is: no second copy.  Before, a 1 GiB held file renamed over was copied twice (pictures 2, picture_bytes 2 GiB)."""
    hx = hk[1:].hex()
    try:
        fd = os.open(cur_name(hx), os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fs.sfd)
    except OSError:
        return False
    try:
        h = held_for_writing(fd)
        if h is None:
            # no leases here: who holds it cannot be told, so it is handled as a file nobody holds ("c:", and
            # kept_later names it if it changes later), never with a whole copy on every delete
            S.stats["held_cannot_tell"] += 1
            return False
        if not h:
            return False
        sh = S.shadow.get(hk)
        if sh is not None and tuple(sh[:2]) == (tr.st_size, tr.st_mtime_ns) and \
                (tr.st_size > CMP_MAX or fd_equals(fs, fd, shd_name(hx), tr.st_size)):
            # The standing picture is of the state the line writes down.  Its change time moved when the name went,
            # so size and modified time are compared, and up to CMP_MAX the bytes themselves.
            st = os.fstat(fd)
            if (st.st_size, st.st_mtime_ns) != (tr.st_size, tr.st_mtime_ns):
                S.stats["held_not_pictured"] += 1
                return False                   # written since the line's look: nothing pictures that state
            S.stats["held_pictured"] += 1
            S.stats["held_reused"] += 1
            return True
        t0 = time.monotonic()

        def bounded(_off=0):
            # After each piece of the copy: give it up when it has run too long (every other event waits for it),
            # or as soon as the file is written (that picture would be dropped below anyway).
            if time.monotonic() - t0 > HELD_PIC_SECS:
                S.stats["held_too_slow"] += 1
                raise OSError(errno.ETIMEDOUT, "the picture took too long")
            now = os.fstat(fd)
            if (now.st_size, now.st_mtime_ns) != (tr.st_size, tr.st_mtime_ns):
                raise OSError(errno.EAGAIN, "written while it was pictured")
        try:
            if not make_shadow(fs, hk, fd, tr, progress=bounded, path=path, any_kind=True):
                return False
            st = os.fstat(fd)
        except OSError:
            S.stats["held_not_pictured"] += 1
            return False
        if (st.st_size, st.st_mtime_ns) == (tr.st_size, tr.st_mtime_ns):
            S.stats["held_pictured"] += 1
            return True
        # written while we copied: the picture may hold some of the later bytes, so it is not the line's
        S.shadow.pop(hk, None)
        S.pseq.pop(hk, None)
        try:
            os.unlink(shd_name(hx), dir_fd=fs.sfd)
        except OSError:
            pass
        S.stats["held_not_pictured"] += 1
        return False
    finally:
        os.close(fd)


def _settle(fs, path, hk, fd, st, who, fresh=False, since=None, mid=False):
    hx = hk[1:].hex()
    cur, size = sig_of(st), st.st_size
    srec, sh, ts = S.small.get(hk), S.shadow.get(hk), S.tsig.get(hk)
    if srec is not None and sh is not None and srec[3] <= sh[2]:
        # Two pictures of one file, and the small one is the older: the file was pictured big since (at an
        # open, while it was being made).  Only the newer one is how the file last was.  Left standing, the
        # old one was taken for "how it was before" by a later look, and an empty file was put back over
        # content (G9: a save with no room, a cut by path, a save of under 4 KB).
        S.small.pop(hk, None)
        srec = None
    isnew = hk in S.born or (srec is None and sh is None and ts is None and hk not in S.files)
    S.files[hk] = meta_of(st)
    if fs.cow and hk in S.swapf and sh is None and srec is None and size > SMALL and swap_still(fs, hk, size):
        # A swap file, and nothing of it is held (2.14): a save of it (mkswap again, the kernel closing it at
        # swapoff) is not a change with nothing kept, it is a file that is not kept.  Its row says so.
        S.swapf[hk] = path
        S.born.discard(hk)
        S.young.pop(hk, None)
        return
    if path in S.nopic:
        # Held against deletion by a second name, where second names are still made.  Not on btrfs and xfs: a
        # file in use as a disk is not kept there (a clone of it would never be current, a swap file cannot be
        # cloned at all).  What is ON a mounted image is kept through the place it is mounted.
        if not fs.cow and path not in S.swapnow and ensure_tracker(fs, hk, fd):
            S.tsig[hk] = cur[:2]
            lease_want(fs, hk, path)
        S.born.discard(hk)
        S.young.pop(hk, None)
        return
    before = bsize = bm = pn = None
    held, noroom = False, None
    grown, whole, stood = False, True, False
    big = size > CFG["small_file_bytes"] and not nolink(path) and not fs.cow    # big: it gets a second name
    if size <= SMALL:
        data = read_all(fs, hk, size)
        if data is None or len(data) > size:   # gone, or grew while we looked: the next save settles it
            return False
        if srec is not None and srec[1] == len(data) and fs.pack_get(srec[0]) == data:
            if srec[1:] != cur:
                S.small[hk] = (srec[0],) + cur
            S.born.discard(hk)
            S.young.pop(hk, None)
            return
        if srec is not None:
            before, bsize, bm = srec[0], srec[1], srec[2]
        elif sh is not None:
            pn = S.pseq.get(hk)
            before, bsize, bm = take_shadow(fs, hk), sh[0], sh[1]
        S.small[hk] = (fs.pack_put(data),) + cur
        S.tsig.pop(hk, None)
    else:
        if sh is not None:
            if srec is not None:
                S.small.pop(hk, None)           # big, with a big picture: a small one is of no use from here on
                srec = None
            # a remembered picture made after the last record of it (pic_vouched) may hold the new bytes: never taken as
            # "not changed"; its line is written, marked nv, and a go-back names the file
            if hk not in S.novouch and sh[0] == size and (files_equal(fs, hk, shd_name(hx), size) if size <= CMP_MAX
                                                          else sh == cur):
                if sh != cur:
                    S.shadow[hk] = cur
                S.born.discard(hk)
                S.young.pop(hk, None)
                if big:
                    ensure_tracker(fs, hk, fd)
                return
            pn = S.pseq.get(hk)
            gp = grow_picture(fs, hk, None, st, sh) if big else None
            if gp is None and big:
                gp = stand_picture(fs, hk, st, sh, path)
                stood = gp is not None         # left standing, not the file as of now: no picture of now (capped)
            if gp is not None:
                (before, whole), bsize, bm, grown = gp, sh[0], sh[1], True
            else:
                before, bsize, bm = take_shadow(fs, hk), sh[0], sh[1]
        elif srec is not None:
            before, bsize, bm = srec[0], srec[1], srec[2]
            S.small.pop(hk, None)
        elif ts is not None and ts == cur[:2] and not isnew and not fs.cow:
            lease_want(fs, hk, path)
            return                              # held by a tracker and not changed since we last looked
        has_tr = tracker_stat(fs, hx) is not None
        if big and not has_tr:
            has_tr = ensure_tracker(fs, hk, fd)
        shot = not big or fs.cow or not has_tr
        if not shot and not isnew:
            shot = held = writers_remain(fs, hk)
        if shot and grown:
            if has_tr and not stood:
                wopen_set(hk, S.wopen.get(hk))  # the grown picture is the file as of now
        elif shot:
            try:
                make_shadow(fs, hk, None, st, path=path)   # someone may still be writing: this is the next before-picture
            except OSError as e:
                if e.errno != errno.ENOSPC or (before is None and (hk not in S.mk or bsize)):
                    raise
                # No room for this picture.  Two cases still get their line, and the error is raised after it:
                # a file in the making (it must be named), and a file whose earlier picture was just taken out
                # of the store above (before): without the line nothing points at that picture any more, the
                # go-back cannot use it, and its room stays taken under no name (I8, I12).
                noroom = e
            else:
                if big and not fs.cow and has_tr:
                    wopen_set(hk, S.wopen.get(hk))
        if has_tr:
            S.tsig[hk] = cur[:2]
            if hk not in S.wopen:
                lease_want(fs, hk, path)
        elif ts is not None:
            S.tsig.pop(hk, None)
    S.born.discard(hk)
    S.young.pop(hk, None)
    S.stale.discard(hk)
    mk = S.mk.get(hk)
    # In the making: it was empty when its writer opened it, its writers have not all closed it, and nothing
    # of it is kept but that empty state.  (A making that has a real picture goes on like any open file.)
    making = mk is not None and not bsize
    # A making that a bookmark found still EMPTY (the 4th field of its record) needs a line for its first content
    # too: without one a go-back to that bookmark left the content in the file, said "put nothing back" and
    # ended with 0 (G3, G6, G7).  Its line says before = empty and sn = that bookmark, so it is not torn for
    # it: the go-back puts the empty file back, which is exactly what was there.
    # Two more need that line with no bookmark at all (13 Nov; the rows G10C and G12 at a clock time and the cut
    # files): a look part-way through the making (mid), because whatever it pictured must never stand as "how
    # the file was before" with nothing saying it began empty; and a making that took MK_SPAN or longer, because
    # a go-back to a clock time inside it left the finished file and said nothing.
    # And a making that was going on at a whole second, however short: a clock time typed as 14:32 or 10m is a
    # whole second (cli.parse_time), so such a time inside a making always finds this line.
    span = bool(making and size and (mk[3:] or mid or ev_change(st) - mk[0] >= MK_SPAN
                                     or int(ev_change(st)) > int(mk[0])))
    if (isnew or (fresh and before is None)) and not (making and (S.mark_n > mk[1] or held or span)):
        if noroom is not None:
            raise noroom
        return                                  # fresh: it was empty when its writer opened it; this save is its making
    kw = {"since": round(since[0], 3), "sn": since[1]} if since else {}
    live = S.live
    if making:
        # A bookmark fell inside the making (or a picture was just taken while a writer still has it: held),
        # and no copy of the file was taken at that bookmark (none is, of a big file that is still being
        # made).  The line says since when it was being made; "before" is the empty
        # file it began as.  A go-back to a moment inside that stretch finds the line torn (pick): it names
        # the file and leaves it.  A go-back to a moment before the making puts the empty file back, which
        # is what was there.  The line carries the file's own last change and is marked live: a go-back to
        # a moment the file has not changed since has nothing to say about it.  (Decided 12 and 13 Nov,
        # R51 and G9: a go-back never says less than the tool knows, and never puts an empty file back
        # over content.)
        if before is None:
            before, bsize, bm = fs.pack_put(b""), 0, None
        kw.update(since=mk_since(mk), sn=mk[1], mk=1, _own=True)
        live = True
    if pn is not None and before is not None:
        kw["pn"] = pn                           # the picture in "before" was finished at this diary number (run_undo)
    if grown and before is not None:
        kw["gr"] = 1                            # a grown picture: only its first bs bytes are that version
        if not whole:
            kw["gs"] = 1                        # the start of the file was compared with it in probes only
    if hk in S.novouch:
        S.novouch.discard(hk)
        if before is not None and not making:
            kw["nv"] = 1                        # the remembered picture came after the last record of it (pic_vouched)
    e = journal("change", path, who, t=ev_t(st), fs=fs.mnt, h=hx, before=before, bs=bsize,
                bm=bm, size=size, uid=st.st_uid, lost=(before is None), live=live, **kw)
    if making:
        torn_note(hk, path, e)
    if before is None:
        S.stats["lost"] += 1
    if noroom is not None:
        raise noroom


def note_unprotected(path, why, hk=None, fs=None, who=None, row=True, **kw):
    """row: status lists it under "Could not protect" (a file with a row of its own elsewhere is not listed twice)."""
    S.stats["unprotected"] += 1
    e = journal("unprotected", path, who, why=why, fs=fs.mnt if fs else None, h=hk[1:].hex() if hk else None, **kw)
    if row:
        S.unprot.append({"t": e["t"], "path": path, "why": why})
    return e


# ------------------------------------------------------------------ the kernel hook (answering thread)
def answer(fd, resp=X.FAN_ALLOW):
    try:
        os.write(PERM_FD, X.RESP.pack(fd, resp))
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def perm_loop():
    meta, fstat, small_max = X.META, os.fstat, SMALL
    while True:
        try:
            buf = os.read(PERM_FD, 32768)
        except OSError as e:
            if e.errno == errno.EINTR:
                continue
            log("permission channel closed:", e)
            os._exit(1)
        off, n = 0, len(buf)
        while off + meta.size <= n:
            ev_len, _v, _r, _ml, mask, fd, pid = meta.unpack_from(buf, off)
            off += ev_len
            if fd < 0:
                continue
            try:
                if pid == SELF or pid in FRIENDS:
                    answer(fd)
                    continue
                st = fstat(fd)
                m = st.st_mode
                if stat.S_ISDIR(m):
                    if S.gate_on and not S.undoing and st.st_dev in S.by_dev and time.monotonic() > S.gate_pause:
                        with S.qlock:
                            t0 = time.time()
                            target = S.read_total + X.queued_bytes(NOTIFY_FD)
                            qsample(target, t0)
                        if target > S.done_total:
                            m0 = time.monotonic()
                            with GLOCK:
                                GATE.append((target, fd, m0 + float(CFG["gate_wait_seconds"]), m0))
                            S.stats["gate_waits"] += 1
                            continue
                    answer(fd)
                    continue
                if not stat.S_ISREG(m):
                    answer(fd)
                    continue
                fs = S.by_dev.get(st.st_dev)
                if fs is None:
                    answer(fd)
                    continue
                if st.st_size == 0:
                    # Nothing to picture.  But if the opener means to write, the empty record we hold of it is
                    # about to be old: remember that until the file is saved, so a delete in between says so.
                    if open_nobody_writes(fd):
                        X.drop_lease(fd)
                    else:
                        if len(S.wnew) > 200000:
                            S.wnew.clear()
                        if len(S.mk) > 200000:
                            S.mk.clear()
                            S.mkq.clear()
                            S.mkpic.clear()
                        hk0 = fs.tag + X.handle_of(fd=fd)
                        S.wnew.add(hk0)
                        # Its making begins here, empty, and ends when its writers have closed it (making_end).
                        if hk0 not in S.mk:
                            S.mkpic.pop(hk0, None)
                        S.mk.setdefault(hk0, (time.time(), S.seq, pid))
                    answer(fd)
                    continue
                if st.st_size <= small_max and S.read_total == S.done_total and X.queued_bytes(NOTIFY_FD) == 0:
                    answer(fd)                 # caught up: every small file already has its own copy
                    continue
                if open_nobody_writes(fd):     # nobody, this opener included, means to write
                    X.drop_lease(fd)
                    answer(fd)
                    continue
                hk = fs.tag + X.handle_of(fd=fd)
                if fs.cow and st.st_size > small_max:
                    # Before every short way out below: is this the swapon call opening a swap file (2.14)?  The
                    # header is looked for in memory only (mkswap or swapon just had the page in its hands); the
                    # caller's state is read only when the header is there, or the file is known to carry one.
                    sw = X.swap_header(fd, st.st_size, here=True)
                    how = X.in_swapon(pid) if (sw or (sw is None and hk in S.swapf)) else None
                    if how:
                        S.stats["swap_seen_by_" + how] += 1
                        SUB[0] += 1
                        POOL.submit(swap_open, fd, pid, fs, hk, st)
                        continue
                if hk in S.wopen or hk in S.nohold:
                    lease_drop(hk)
                    answer(fd)
                    continue
                cur = (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                if st.st_size <= small_max:
                    rec = S.small.get(hk)
                    ok = rec is not None and rec[1:] == cur
                else:
                    ok = S.shadow.get(hk) == cur
                if ok:
                    wopen_set(hk)
                    lease_drop(hk)             # or this opener would wait for the lease next
                    answer(fd)
                    continue
                SUB[0] += 1
                POOL.submit(heavy, fd, pid, fs, hk, st)
            except Exception:
                S.stats["perm_errors"] += 1
                answer(fd)


def heavy(fd, pid, fs, hk, st, retry=None):
    """An open on a file somebody has open for writing (this opener, or another program), and we have no current
    picture of it.  The opener waits in the kernel.  An open that is certainly for reading is answered at once,
    before any copy or wait, and nothing is written down: a read changes nothing, so there is nothing to copy
    first (decided 12 Nov, review row R50).  sure: the opener certainly means to write; when
    that could not be told, the open is treated as a write and the words about it say only that it was opened."""
    hold = False
    path = who = None
    sure = bool(retry.get("sure")) if retry else False
    try:
        if not retry:
            kind = X.opener_kind(pid)
            if kind == "read":
                S.stats["reads_passed"] += 1
                return
            sure = kind == "write"
            if not sure:
                S.stats["opens_not_told_apart"] += 1
        try:
            path = os.readlink("/proc/self/fd/%d" % fd)
        except OSError:
            path = "?"
        if not policy(path) or path in S.file_ex:
            if len(S.nohold) > 200000:
                S.nohold.clear()
            S.nohold.add(hk)
            return
        if path in S.nopic:
            return
        who = WHO.get(pid)
        # What is found changed at an open that could not be told apart is put down to no program: the
        # change is real (the file differs from its last picture), who made it is not known.
        by = who if sure else None
        with S.ilock(hk):
            st = os.fstat(fd)
            cur, size = sig_of(st), st.st_size
            if size == 0:
                return
            if size <= SMALL:
                rec = S.small.get(hk)
                if rec is None or rec[1:] != cur:
                    data = os.pread(fd, size, 0)
                    if rec is not None and hk not in S.born and fs.pack_get(rec[0]) != data:
                        journal("change", path, by, t=ev_t(st), fs=fs.mnt, h=hk[1:].hex(),
                                before=rec[0], bs=rec[1], bm=rec[2], size=size, uid=st.st_uid)
                    S.small[hk] = (fs.pack_put(data),) + cur
            elif S.shadow.get(hk) != cur:
                if not room_for_copy(fs, X.need_bytes(st)) and not (retry and retry.get("go")):
                    hold = True
                    if hk in noroom_map():
                        # Its last change already went through for want of room, and there is still none: this
                        # one does not wait again.  The low-disk pass is asked to look once more, for the next.
                        if time.monotonic() >= fs.dry_until and time.monotonic() - fs.asked >= 1.0:
                            fs.asked = time.monotonic()
                            ctl("relieve", fs, X.need_bytes(st), wait=False)
                        let_through(fd, fs, hk, st, path, who, sure)
                    else:
                        park(fd, pid, fs, hk, st, path, who, sure)
                    return
                old = S.shadow.get(hk)
                grown = False
                stood = False
                if old is not None and hk not in S.born:
                    if not (old[0] == size and size <= CMP_MAX and files_equal(fs, hk, shd_name(hk[1:].hex()), size)):
                        pn = S.pseq.get(hk)
                        gp = grow_picture(fs, hk, fd, st, old)
                        if gp is None:
                            gp = stand_picture(fs, hk, st, old, path)
                            stood = gp is not None
                        gx = {}
                        if gp is not None:
                            b, grown = gp[0], not stood
                            gx = {"gr": 1} if gp[1] else {"gr": 1, "gs": 1}
                        else:
                            b = take_shadow(fs, hk)
                        # A part-way picture of a file in the making (settle1): its line says since that look, as
                        # settle1's does, or a go-back to a later bookmark put the part-way picture back (F2, 3 Dec:
                        # a second connection to a database its program still held).  The picture taken below is
                        # the file as of now: the part-way one is done with.
                        mp = S.mkpic.pop(hk, None) if hk in S.mk else None
                        if mp is not None:
                            gx = dict(gx, since=round(mp[0], 3), sn=mp[1])
                        journal("change", path, by, t=ev_t(st), fs=fs.mnt, h=hk[1:].hex(),
                                before=b, bs=old[0], bm=old[1], size=size, uid=st.st_uid, lost=(b is None),
                                **({"pn": pn} if pn is not None and b is not None else {}), **gx)
                rec0 = S.small.pop(hk, None)   # big now: a small picture of it is old from here on.  Left beside
                                               # the picture taken below, a later look took it for how the
                                               # file last was, and it was put back over the file (G9)
                mk = S.mk.get(hk)
                if old is None and mk is not None and not (rec0 and rec0[1]):
                    # Still being made, and nothing of it is kept but the empty file it began as.  The picture
                    # taken below is the file as of NOW; of the time since its making began nothing is known.
                    # This line says so before that picture exists: a go-back to a moment inside that time
                    # finds it torn, names the file and leaves it.  (It used to put back whatever picture was
                    # at hand, the empty one included: R51's third state.)  Put down to no program: the opener
                    # did not make it.
                    torn_note(hk, path, journal(
                        "change", path, None, t=time.time(), fs=fs.mnt, h=hk[1:].hex(),
                        before=rec0[0] if rec0 else fs.pack_put(b""), bs=0, bm=rec0[2] if rec0 else None,
                        size=size, uid=st.st_uid, since=mk_since(mk), sn=mk[1], mk=1))
                    S.born.discard(hk)         # its making is written down: from here on an open file like any other
                    S.young.pop(hk, None)
                elif old is None and rec0 is not None and hk not in S.born:
                    # Not new, and it grew past its small picture with no save seen in between: that step has
                    # no line yet, and the picture below would hide it.
                    journal("change", path, by, t=ev_t(st), fs=fs.mnt, h=hk[1:].hex(),
                            before=rec0[0], bs=rec0[1], bm=rec0[2], size=size, uid=st.st_uid)
                t0 = time.monotonic()
                # grown: the picture is the file as of now.  stood: capped, nothing of now is copied (pic_capped)
                made = grown or (not stood and make_shadow(fs, hk, fd, st, path=path))
                S.stats["hook_wait_ms"] += int((time.monotonic() - t0) * 1000)
                S.stats["hook_pictures"] += 1
                if made and S.noroom and hk in S.noroom:
                    kept_again(fs, hk, path, who)      # there is room again: from this picture on it is kept
            wopen_set(hk, who)
    except Exception as e:
        try:
            if isinstance(e, OSError) and e.errno == errno.ENOSPC and path and not (retry and retry.get("go")):
                # The disk filled while the copy was being made.  Nothing kept is thrown away for it: this one
                # open waits while the low-disk pass looks for room, and goes through unkept when there is none
                # (at once when it ran out a second time, or when this file's last change went the same way).
                hold = True
                if retry or hk in noroom_map():
                    let_through(fd, fs, hk, st, path, who, sure)
                else:
                    park(fd, pid, fs, hk, st, path, who, sure)
            else:
                note_unprotected(path, "a copy could not be made first", hk, fs)
                log("picture failed for", path, repr(e))
        except Exception:
            pass
    finally:
        if not hold:
            lease_drop(hk)                     # the picture is taken; this opener must not wait for the lease next
            answer(fd)
            fin()


SWAP_WAIT = 5.0          # seconds the swapon call may wait for its file to read unshared (measured: 3 ms, hwU)
SWAP_NOT_KEPT = ("it carried a swap header (swap space): such a file is not kept on this disk, where a kept copy "
                 "would share its blocks and the system refuses a swap file whose blocks are shared")
SWAP_WHY = "the file was made into swap space, and the system refuses a swap file while a copy shares its blocks"
_SWAP_RANK = {None: 0, "zeros": 1, "zeros?": 2, "data": 3}


def swap_worse(a, b):
    return a if _SWAP_RANK.get(a, 3) >= _SWAP_RANK.get(b, 3) else b


def swap_open(fd, pid, fs, hk, st):
    """The swapon system call is opening this file (section 2.14).  The system refuses a swap file while another
    file shares its blocks, and the copies we hold of a file share its blocks.  So before the answer: what
    already happened is written down, the copies of this file that lie on its blocks are let go (each written
    down, with what it held), and we look until the file reads unshared, SWAP_WAIT seconds at most.  The caller
    waits in the kernel meanwhile; when the time runs out it is let through and a line says so."""
    path = None
    try:
        try:
            path = os.readlink("/proc/self/fd/%d" % fd)
        except OSError:
            path = "?"
        if not policy(path) or path in S.file_ex:
            return
        t0 = time.monotonic()
        S.stats["swap_opens"] += 1
        S.swapf[hk] = path
        ext = X.extents(fd)
        if not ext or not any(s for _p, _n, s in ext):
            return                             # none of its blocks is shared with anything
        found = ctl("swapfind", fs, hk, path, ext, timeout=30)
        if not isinstance(found, list) or not found:
            return                             # shared with nothing of ours (somebody's own cp --reflink copy)
        what = None
        for nums, o, size, _x in found:
            if not nums:
                continue                       # the standing picture: the file as it is now, nothing older
            w = "data"
            try:
                ofd = os.open(obj_path(o), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fs.sfd)
                try:
                    w = X.what_it_holds(ofd, size)
                finally:
                    os.close(ofd)              # closed before it is let go: an open copy keeps its blocks shared
            except OSError:
                pass
            what = swap_worse(what, w)
        ctl("swapfree", fs, hk, path, [f[:3] for f in found], what, WHO.get(pid), timeout=30)
        mine = [x for f in found for x in (f[3] or [])]
        n = 0
        while True:
            ext = X.extents(fd)
            if not X.share_blocks(ext, mine):
                break
            waited = time.monotonic() - t0
            if waited >= SWAP_WAIT:
                # Let through all the same; if the system refuses the file, this line is where a person finds why.
                note_unprotected(path, "ScriptKitty was still holding copies that share this file's blocks %.1f s "
                                 "after swapon asked for it (it waits %d s at most); if swapon refused the file, "
                                 "typing the same swapon again will work" % (waited, int(SWAP_WAIT)), hk, fs, WHO.get(pid))
                break
            n += 1
            time.sleep(0.002 if n < 50 else 0.02)
        S.stats["swap_wait_ms"] += int((time.monotonic() - t0) * 1000)
    except Exception as e:
        log("swap file: could not make way for", path, repr(e))
    finally:
        lease_drop(hk)
        answer(fd)
        fin()


def swap_find(fs, hk, path, ext):
    """Events thread.  Which copies of this file lie on its shared blocks?
    -> [(the diary lines that point at it ([] for the standing picture), its name, its length, its extents)]"""
    drain()                                    # mkswap's close may be waiting to be written down
    hx = hk[1:].hex()

    def lies(name):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fs.sfd)
        except (OSError, TypeError):
            return None
        try:
            x = X.extents(fd)
            return (os.fstat(fd).st_size, x) if X.share_blocks(ext, x) else None
        finally:
            os.close(fd)
    out = []
    if hk in S.shadow:
        r = lies(shd_name(hx))
        if r:
            out.append(([], "s:" + hx, r[0], r[1]))
    ents = read_journal()
    gone = {e.get("ref") for e in ents if e["op"] == "released"}
    refs = {}
    for e in ents:
        if e["op"] not in ("change", "delete") or e["n"] in gone or e.get("fs") != fs.mnt:
            continue
        if e.get("h") != hx and e.get("path") != path:
            continue
        o = e.get("obj") or e.get("before")
        if not isinstance(o, str) or o[:2] not in ("o:", "s:"):
            continue
        if o.startswith("s:") and (fs.tag + bytes.fromhex(o[2:])) in S.shadow:
            continue                           # a living file's standing picture (this file's own was looked at above)
        refs.setdefault(o, []).append(e["n"])
    for o, nums in refs.items():
        r = lies(obj_path(o))
        if r:
            out.append((nums, o, r[0], r[1]))
    return out


def swap_free(fs, hk, path, found, what, who):
    """Events thread.  Let go of these copies; every diary line that pointed at one gets its "released" line."""
    hx = hk[1:].hex()
    n = 0
    with S.ilock(hk):
        for nums, o, size in found:
            try:
                if not nums:
                    S.shadow.pop(hk, None)
                    os.unlink(shd_name(hx), dir_fd=fs.sfd)
                else:
                    os.unlink(obj_path(o), dir_fd=fs.sfd)
            except OSError:
                continue
            n += 1
            for num in nums:
                e = journal("released", path, who, ref=num, bytes=size, fs=fs.mnt, why=SWAP_WHY, swap=what or "data")
                if S.swapgone is not None:
                    old = S.swapgone.get(path)
                    S.swapgone[path] = (e["t"], swap_worse(old[1] if old else None, what or "data"))
    S.swapf[hk] = path
    S.stats["swap_let_go"] += n
    return n


def swap_gone():
    """path -> (when, what they held) for copies let go because their file became swap space; from the diary."""
    if S.swapgone is None:
        m = {}
        for e in DIDX.lines("swap"):
            if e["op"] == "released" and e.get("swap") and e.get("path"):
                old = m.get(e["path"])
                m[e["path"]] = (e["t"], swap_worse(old[1] if old else None, e["swap"]))
        S.swapgone = m
    return S.swapgone


def room_for_copy(fs, need):
    """May a copy of `need` bytes be taken at an open?  It may use at most half of the room above the floor: the
    program writing the file needs room too, and a tool that breaks normal work is worse than one that cannot undo
    something (his rule).  Before 13 Nov a copy could take all of it, and the writer was told \"No space left on
    device\" for a write that fits without the tool (the examiner's G11).  A cow disk's copy costs no room."""
    return fs.cow or fs.free() - 2 * need >= fs.floor


def park(fd, pid, fs, hk, st, path, who, sure=True):
    """No room for the picture: this one open waits. Nothing older is thrown away to make room for it."""
    with S.jlock:
        S.heldn += 1
        hid = S.heldn
    now_ = time.time()
    for k_ in [k_ for k_, v_ in list(S.hold_since.items()) if now_ - v_ > hold_end() + 30]:
        S.hold_since.pop(k_, None)
    since_ = S.hold_since.setdefault((pid, hk), now_)
    S.held[hid] = {"id": hid, "t": round(since_, 2), "path": path, "size": st.st_size, "by": (who or {}).get("comm"),
                   "pid": pid, "why": "there is no room on the disk to keep a copy first",
                   "m": time.monotonic(), "who": who, "sure": sure, "_": (fd, pid, fs, hk, st)}
    S.stats["held"] += 1
    # From here on the open is in the list and will be answered from there, exactly once.  Nothing below may
    # raise into the caller: it would park or answer the same event a second time, and the kernel hands a
    # closed number to the next event, so a second answer could let some other program's open through.
    try:
        journal("held", path, who, size=st.st_size, fs=fs.mnt)
    except Exception as ex:
        log("park: the diary line could not be written for", path, repr(ex))
    fs.dry_until = 0.0
    try:
        ctl("relieve", fs, 0 if fs.cow else X.need_bytes(st), wait=False)   # in-between pictures may make the room; then it is retried
    except Exception as ex:
        log("park: could not ask for room for", path, repr(ex))


def public_held(cred=None):
    """The writes waiting for room -> (the ones this caller may be told about, how many more there are).
    A path is named only where the caller could list its folder by hand."""
    out, more, seen = [], 0, {}
    for h in list(S.held.values()):
        if cred is not None and cred[0] != 0 and not can_list(cred, os.path.dirname(h["path"] or "/") or "/", seen):
            more += 1
            continue
        out.append({k: v for k, v in h.items() if k not in ("_", "m", "who")})
    return out, more


HOLD_END = 30.0


def hold_end():
    """The longest a write waits for room, in seconds (hold_seconds in the settings).  It is a backstop: the wait
    ends as soon as the low-disk pass has looked and found nothing it may let go, about a second.  Then, and at
    this limit, the change goes through with no copy kept (let_through)."""
    try:
        return max(1.0, float(CFG.get("hold_seconds") or HOLD_END))
    except (TypeError, ValueError):
        return HOLD_END


def pinned_by_marks(ents, fs):
    """Diary number of a change -> the bookmark its before-picture is kept for, on this disk.  The state at a
    bookmark is the before-picture of a file's first change after it (exam/REVIEW.md R30); such a picture never
    gives way on its own.  When several bookmarks point at one picture the newest is named."""
    marks = sorted(e["n"] for e in ents if e["op"] in ("mark", "undo"))
    last_n, pin = {}, {}
    for e in ents:
        if e["op"] == "change" and e.get("fs") == fs.mnt and e.get("h"):
            i = bisect.bisect_right(marks, last_n.get(e["h"], -1))
            if i < len(marks) and marks[i] < e["n"]:
                pin[e["n"]] = marks[bisect.bisect_left(marks, e["n"]) - 1]
            last_n[e["h"]] = e["n"]
    return pin


NOROOM_WHY = "there was no room on the disk to keep a copy first"
NRLOCK = threading.Lock()


def in_the_way(fs):
    """The biggest copy a bookmark holds on this disk -> (its file, its bytes, the bookmark, the command that lets
    it go), or (None, 0, None, None).  A copy that holds the state at a bookmark never gives way on its own
    (exam/REVIEW.md R30), so it is what a person can free when a file's changes go through unkept."""
    what, mark, cmd, best = None, None, None, 0
    try:
        with DIDX.lock:                        # the pinned changes not let go, kept current (no whole pass)
            DIDX.catch_up()
            top = DIDX.biggest_pinned(fs.mnt)  # the top of a heap, not a walk of every pinned line under the lock
            if top is not None:
                best, what, mark = top
        if what:
            cmd = "sudo sk free " + shlex.quote(what)
    except Exception as ex:
        log("in_the_way: could not read what is in the way", repr(ex))
    return what, best, mark, cmd


def noroom_map():
    """file -> its row, for the files whose changes are going through with no copy kept because the disk has no
    room for one.  A file in here does not wait a second time, and status names it with the moment it began.
    Read from the diary the first time, so a restart forgets none of them."""
    if S.noroom is None or S.nr_stale:
        if not S.fss or S.jfd < 0:
            return S.noroom if S.noroom is not None else {}    # the disks are not known yet: nothing counts as read
        if DIDX.busy():
            return S.noroom if S.noroom is not None else {}    # read at the next call, once the index has the diary
        with NRLOCK:
            if S.noroom is None or S.nr_stale:
                m = {}
                tags = {fs.mnt: fs.tag for fs in S.fss}
                try:
                    lines = DIDX.lines("noroom")       # only its own lines, read where they are (no whole pass)
                except Exception as ex:
                    log("noroom_map: could not read the diary", repr(ex))
                    return S.noroom if S.noroom is not None else {}
                for e in lines:
                    try:                       # one line that does not read must not hide the files after it
                        if e.get("op") not in ("unprotected", "held") or not e.get("h") or e.get("fs") not in tags:
                            continue
                        hk = tags[e["fs"]] + bytes.fromhex(e["h"])
                        if e["op"] == "unprotected" and e.get("noroom"):
                            t = e.get("late") or e["t"]
                            r = m.get(hk)
                            if r is None:
                                m[hk] = {"t": t, "last": t, "path": e.get("path"), "size": e.get("size") or 0,
                                         "fs": e["fs"], "times": 1, "unsure": 1 if e.get("unsure") else 0,
                                         "capped": pic_why_capped(e.get("why")),
                                         "budget": str(e.get("why") or "").startswith(PIC_WHY_B0)}
                            else:
                                r["last"], r["times"], r["path"] = t, r["times"] + 1, e.get("path") or r["path"]
                                r["capped"] = pic_why_capped(e.get("why"))
                                r["budget"] = str(e.get("why") or "").startswith(PIC_WHY_B0)
                                r["unsure"] = r.get("unsure", 0) + (1 if e.get("unsure") else 0)
                            m[hk]["short"] = m[hk].get("short") or not m[hk]["capped"]   # some of it for want of room
                        elif e["op"] == "held" and e.get("again"):
                            m.pop(hk, None)
                    except Exception:
                        continue
                S.nr_stale = False
                if S.noroom is None:
                    S.noroom = m
                else:
                    for hk, r in m.items():    # in place: other threads hold this very map
                        S.noroom.setdefault(hk, r)
    return S.noroom


def noroom_note(fs, hk, path, size, who=None, why=NOROOM_WHY, sure=True):
    """Write down that a change of this file is going through with no copy kept, for want of room, and remember
    the file.  One diary line for every such open (a go-back over any of them has to name the file); one row."""
    m = noroom_map()
    now = round(time.time(), 2)
    with NRLOCK:
        r = m.get(hk)
        first = r is None
        if first:
            r = m[hk] = {"t": now, "last": now, "path": path, "size": size, "fs": fs.mnt, "times": 0, "unsure": 0,
                         "by": (who or {}).get("comm")}
        r["times"] += 1
        r["capped"] = pic_why_capped(why)          # a copy cap (gap or budget), not short of room
        r["budget"] = str(why or "").startswith(PIC_WHY_B0)
        r["short"] = r.get("short") or not r["capped"]   # some of these changes went unkept for want of room
        if not sure:
            r["unsure"] = r.get("unsure", 0) + 1       # opened; whether to be changed could not be told
        r["last"], r["path"], r["size"] = now, path, size
    S.stats["let_through"] += 1
    kw = {"first": True} if first else {}
    if not sure:
        kw["unsure"] = True
    try:
        return note_unprotected(path, why, hk, fs, who, row=False, noroom=True, size=size, **kw)
    except Exception as ex:
        # The diary itself has no room (the system disk is full to the last block and the spare is used up).
        # The change goes through all the same and status names the file from the row above; the line is owed,
        # and is written with the moment it belongs to as soon as the diary takes a line again (owed_lines).
        log("no room in the diary for the line about", path, repr(ex))
        with NRLOCK:
            S.owed.append((path, why, hk, fs, who, dict(kw, noroom=True, size=size, late=now)))
            del S.owed[:-2000]
        return None


def owed_lines():
    """Write the diary lines that could not be written when their change went through (the diary had no room).
    Each says when it belongs to ("late").  Stops at the first that still cannot be written."""
    while S.owed:
        with NRLOCK:
            if not S.owed:
                return
            path, why, hk, fs, who, kw = S.owed[0]
        try:
            note_unprotected(path, why, hk, fs, who, row=False, **kw)
        except Exception:
            return
        with NRLOCK:
            if S.owed and S.owed[0][2] == hk and S.owed[0][5] is kw:
                S.owed.pop(0)


def let_through(fd, fs, hk, st, path, who=None, sure=True):
    """No room for the picture, and nothing in the store may give way for it: the change goes through.  The
    program sees no error; the diary and status name the file and the moment, and a go-back over that moment
    names it as not put back unless an older kept picture of it is put back.  (Decided 12 Nov on
    I5 and E6: "a tool that breaks normal work is worse than one that cannot undo something".  Until then such a
    change waited 30 s and was refused.)  Nothing kept is let go for it.  sure=False: it could not be told whether
    this open means to change the file (X.opener_kind); the diary line and status then say "opened", not "changed"."""
    try:
        noroom_note(fs, hk, path, st.st_size, who, sure=sure)
    except Exception as ex:
        log("let_through: could not write it down for", path, repr(ex))
    finally:
        lease_drop(hk)                         # this opener must not wait for the lease next
        answer(fd)
        fin()


def kept_again(fs, hk, path, who=None, gone=False):
    """Room came back and a picture of this file exists again (or its next change will get one): from this moment
    on it is kept.  A quiet diary line says so, and status says from which moment.  gone: the file is no more."""
    if not S.noroom:
        return
    with NRLOCK:
        r = S.noroom.pop(hk, None)
    if r is None:
        return
    short = r.get("short", not r.get("capped"))   # a row from before this field: read as noroom_view reads it
    why = {} if short else ({"capped": True, "budget": True} if r.get("budget") else {"capped": True})
    try:
        e = journal("held", path or r.get("path"), who, fs=fs.mnt, h=hk[1:].hex(), again=True, frm=r["t"],
                    times=r.get("times"), **why, **({"gone": True} if gone else {}))
    except Exception as ex:
        # not written: after a restart the file is remembered as unkept once more, which errs toward naming it
        log("kept_again: the diary line could not be written for", path or r.get("path"), repr(ex))
        e = {"t": round(time.time(), 2)}
    if not gone:
        S.stats["kept_again"] += 1
        S.again.append({"t": e["t"], "path": path or r.get("path"), "from": r["t"], "times": r.get("times"), "fs": fs.mnt,
                        **why})                 # why its copies stopped: a copy cap is not a full disk
        del S.again[:-20]


def noroom_view(cred):
    """The files whose changes are going through unkept for want of room, as this caller may see them: since
    when, how many times, what a bookmark holds on that disk and the command that lets it go."""
    out, seen, way = [], {}, {}
    rows = sorted(list(noroom_map().values()), key=lambda r: r["t"])
    for r in rows[-10:]:
        if cred[0] != 0 and not can_list(cred, os.path.dirname(r.get("path") or "/") or "/", seen):
            continue
        r = dict(r)
        if r.get("capped"):
            out.append(r)                      # nothing is in its way: one whole copy per 10 minutes is the rule
            continue
        if r["fs"] not in way:
            try:
                way[r["fs"]] = in_the_way(fs_by_mnt(r["fs"]))
            except Refuse:
                way[r["fs"]] = (None, 0, None, None)
        what, best, mark, cmd = way[r["fs"]]
        if what and (cred[0] == 0 or can_list(cred, os.path.dirname(what) or "/", seen)):
            r.update({"in_the_way": what, "in_the_way_bytes": best, "bookmark": mark, "free_cmd": cmd})
        elif what:
            r.update({"in_the_way": None, "bookmark": mark, "free_cmd": None})
        out.append(r)
    return {"files": out, "more": max(0, len(rows) - 10)}


def making_view(cred):
    """Files a program is still making that are too big to be copied at every bookmark (over small_file_bytes,
    on a disk where a copy is a full copy), as this caller may see them.  A go-back to a moment inside such a
    making leaves the file and names it; status and held say so before anybody needs it."""
    cand = []
    for hk, mk in list(S.mk.items()):
        fs = next((f for f in S.fss if f.tag == hk[:1]), None)
        if fs is None or fs.cow or hk in S.nohold:
            continue
        fd = opath(fs, hk)
        if fd is None:
            continue
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        finally:
            os.close(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= CFG["small_file_bytes"]:
            continue
        if hk in S.shadow and st.st_size <= OPEN_PIC_MAX and (S.pseq.get(hk) or 0) <= S.mark_n:
            continue                           # pictured, and a bookmark came since: bookmarks keep its picture current
        cand.append((mk[0], hk, mk, st.st_size))
    done = [(hk, v) for hk, v in list(S.mkdone.items()) if hk not in S.mk and hk in S.files]
    if not cand and not done:
        return {"files": [], "more": 0, "was": [], "was_more": 0}
    want, where, out, seen, was = {x[1] for x in cand} | {x[0] for x in done}, {}, [], {}, []
    try:
        for (D, name), h in list(S.names.items()):
            if h in want and h not in where:
                where[h] = (D, name)
    except Exception:
        pass
    for t0, hk, mk, size in sorted(cand, key=lambda x: x[0]):
        path = pjoin(*where[hk]) if hk in where else None
        if path is None or not policy(path) or path in S.file_ex or path in S.nopic or nolink(path):
            continue
        if cred[0] != 0 and not can_list(cred, os.path.dirname(path) or "/", seen):
            continue
        by = None
        try:
            if mk[2] and os.stat("/proc/%d" % mk[2]).st_mtime <= mk[0] + 1:   # the same program, not a later one with its number
                with open("/proc/%d/comm" % mk[2]) as fh:
                    by = fh.read().strip() or None
        except (OSError, ValueError):
            pass
        out.append({"path": path, "t": round(t0, 2), "size": size, "by": by})
    for hk, (p0, since) in done:               # finished since, and it was being made at the newest bookmark
        path = pjoin(*where[hk]) if hk in where else p0
        if not path or not policy(path) or path in S.file_ex or path in S.nopic:
            continue
        if cred[0] != 0 and not can_list(cred, os.path.dirname(path) or "/", seen):
            continue
        was.append({"path": path, "t": since})
    return {"files": out[-10:], "more": max(0, len(out) - 10), "was": was[-10:], "was_more": max(0, len(was) - 10)}


def again_view(cred):
    """The last files whose keeping began again, as this caller may see them (only what the keep time still reaches)."""
    out, seen = [], {}
    lo = time.time() - float(CFG["keep_hours"]) * 3600
    for r in list(S.again)[-10:]:
        if r["t"] < lo:
            continue
        if cred[0] != 0 and not can_list(cred, os.path.dirname(r.get("path") or "/") or "/", seen):
            continue
        out.append(dict(r))
    return out


def thin_rows():
    """The last in-between versions let go to make room (relieve), newest last: the file, the stretch of time its
    copy held (from: the file's change before it, to: its own change) and when it went.  Read from the diary once
    after a start, so a restart does not make sk status forget them."""
    if S.thin is None:
        if DIDX.busy():
            return []                          # read at the next call, once the index has the diary
        rows = []
        try:
            for e in DIDX.lines("thin"):
                if e.get("op") == "released" and e.get("thin"):
                    rows.append({"t": e.get("t"), "path": e.get("path"), "fs": e.get("fs"), "from": e.get("frm"),
                                 "to": e.get("upto"), "bytes": e.get("bytes")})
                    del rows[:-50]
        except Exception as ex:
            log("thin_rows: the diary could not be read", repr(ex))
        if S.thin is None:
            S.thin = rows
    return S.thin


def thin_note(fs, e, frm, size):
    """relieve has just let go of the copy that diary line e kept: sk status and sk held say so from now on, with
    the file and the time it held (exam case E6: which file, from which moment, when it happens, not
    first at a go-back).  Its own diary line is already written, so a first read of the diary finds it there."""
    if S.thin is None:
        thin_rows()
        return
    S.thin.append({"t": round(time.time(), 2), "path": e.get("path"), "fs": fs.mnt, "from": frm, "to": e.get("t"),
                   "bytes": size})
    del S.thin[:-50]


def thin_view(cred):
    """The in-between versions let go to make room that the keep time still reaches, as this caller may see them.
    Those in folders the caller cannot list are counted, never named."""
    out, seen, hidden = [], {}, 0
    lo = time.time() - float(CFG["keep_hours"]) * 3600
    for r in list(thin_rows()):
        if (r.get("t") or 0) < lo:
            continue
        if cred[0] != 0 and not can_list(cred, os.path.dirname(r.get("path") or "/") or "/", seen):
            hidden += 1
            continue
        out.append(dict(r))
    return {"files": out[-10:], "more": max(0, len(out) - 10), "hidden": hidden}


def room_back():
    """Events thread, every few seconds while some file's changes go through unkept.  Where there is room for a
    copy of the file again, keeping begins again at this moment: a program that still has the file open gets its
    picture now (no open is coming that could ask for one), any other file gets it at its next change as usual."""
    owed_lines()
    if PIC_OWED:
        pic_owed_sweep()
    for hk, r in list(noroom_map().items()):
        if hk in PIC_OWED or (r.get("capped") and hk in PIC_LAST and _now() - PIC_LAST[hk] < PIC_GAP):
            continue                           # capped, not short of room: kept again only once its copy exists
        try:
            fs = fs_by_mnt(r["fs"])
        except Refuse:
            continue                           # that disk is not watched just now: the row stays
        try:
            fd = X.open_handle(fs.mfd, hk[1:], os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as ex:
            if ex.errno in (errno.ESTALE, errno.ENOENT):
                kept_again(fs, hk, r.get("path"), gone=True)    # the file is no more: nothing is left to keep
            continue                           # any other reason (too many open files): looked at again next time
        try:
            with S.ilock(hk):
                st = os.fstat(fd)
                if st.st_nlink == 0 or (st.st_nlink == 1 and tracker_stat(fs, hk[1:].hex()) is not None):
                    # Deleted: the only name left is our own in the store (it holds the deleted file for an undo).
                    # Seen here when the delete happened while the service was not running.
                    kept_again(fs, hk, r.get("path"), gone=True)
                    continue
                if st.st_size > SMALL and S.shadow.get(hk) != sig_of(st):
                    if not fs.cow and fs.free() - X.need_bytes(st) < fs.floor:
                        continue               # still no room for a copy of it
                    if hk not in S.wopen and writers_remain(fs, hk):
                        if make_shadow(fs, hk, fd, st, path=r.get("path")):
                            wopen_set(hk)
        except OSError:
            continue                           # no room after all, or it went away under us: looked at again next time
        finally:
            os.close(fd)
        kept_again(fs, hk, live_path(hk) or r.get("path"))


def retry_held():
    for hid, h in list(S.held.items()):
        fd, pid, fs, hk, st = h["_"]
        if not h.get("go") and not os.path.exists("/proc/%d" % pid):
            if S.held.pop(hid, None) is not None:      # the program that was waiting has gone: nothing waits any more
                S.hold_since.pop((pid, hk), None)
                answer(fd)
                fin()
            continue
        if h.get("go") or room_for_copy(fs, X.need_bytes(st)):
            if S.held.pop(hid, None) is None:
                continue                       # another thread took it a moment ago
            S.hold_since.pop((pid, hk), None)  # this wait ended well: a later one starts its own clock
            if h.get("go"):
                try:
                    note_unprotected(h["path"], "you let it through with sk release", hk, fs)
                except Exception as ex:
                    log("release: the diary line could not be written for", h["path"], repr(ex))
                finally:
                    lease_drop(hk)             # the program must get its answer whatever the diary does
                    answer(fd)
                    fin()
            else:
                POOL.submit(heavy, fd, pid, fs, hk, st, {"again": True, "sure": h.get("sure", True)})
        elif (time.monotonic() < fs.dry_until and fs.dry_from >= h.get("m", 0.0)) or time.time() - h["t"] >= hold_end():
            # The low-disk pass has looked since this open began to wait and found nothing it may let go (or the
            # backstop is over): waiting longer makes no room.  The change goes through, and that is written down.
            if S.held.pop(hid, None) is not None:
                S.hold_since.pop((pid, hk), None)
                let_through(fd, fs, hk, st, h["path"], h.get("who"), h.get("sure", True))
        elif time.monotonic() - h.get("asked", h.get("m", 0.0)) >= 1.0:
            h["asked"] = time.monotonic()      # the pass let something go and it was not enough: it looks again
            ctl("relieve", fs, 0 if fs.cow else X.need_bytes(st), wait=False)


def release_gate(force=False):
    if not GATE:
        return
    now, out = time.monotonic(), []
    with GLOCK:
        keep = []
        for w in GATE:
            if force or w[0] <= S.done_total:
                out.append(w)
            elif w[2] <= now and ((not S.saving and now - max(S.done_mono, w[3] if len(w) > 3 else 0.0)
                                   >= float(CFG["gate_wait_seconds"]))
                                  or now - (w[3] if len(w) > 3 else w[2]) >= GATE_MAX):
                # Load loss (VM 115, 27 Nov): a fixed 5 s let `rm -rf` through while the service, busy but still
                # reading, was seconds from the files it emptied.  Now an open waits as long as events keep being
                # handled (none for gate_wait_seconds: stuck, let go), and never past GATE_MAX.
                S.stats["gate_timeouts"] += 1
                S.gate_pause = now + 15.0      # we are badly behind: stop making folder listings wait for a while
                out.append(w)
                if S.stats["gate_timeouts"] <= 20:
                    gate_note(now - max(S.done_mono, w[3] if len(w) > 3 else 0.0))
            else:
                keep.append(w)
        GATE[:] = keep
    for w in out:
        answer(w[1])


def slow_ctl(kind, took):
    """A request handled on the events thread holds every event behind it: one that took long is counted and said in
    the log by kind, and the gate's line names it (VM 115, 28 Nov: 34 of 34 opens let through were let go right after
    a request, with 6 to 14 s of no event handled)."""
    if took >= 2.0:
        S.stats["slow_requests"] += 1
        S.last_slow = (kind, round(took, 1))
        if S.stats["slow_requests"] <= 50:
            log("a %s request took %.1f s on the events thread" % (kind, took))


GHOSTS_SOFT = 50000         # past this many made-and-gone things, those older than the longest go-back are let go
GHOSTS_HARD = 1000000       # past this many, the oldest go anyway (memory), counted and said in the log
SNAP_PUT_OFF_MAX = 120.0    # the save of what exists is put off at most this long (seconds), then written anyway


def ghost_put(k, path, D):
    """A thing made and gone before we looked, kept so that what is made inside it is counted in the nearest folder we
    know (D).  Gate F2, 28 Nov: at 50,001 of them all were cleared at once, so a folder made and gone just before was
    forgotten and everything made in it went uncounted.  Past GHOSTS_SOFT, those older than the longest go-back window
    (keep_hours) are let go, looked over at most once every 10 s: a go-back can never reach back to them.  Past
    GHOSTS_HARD the oldest go too, so memory stays bounded; that is counted (ghosts_let_go) and said in the log."""
    now = time.time()
    S.ghosts[k] = (path, D, now)
    n = len(S.ghosts)
    if n <= GHOSTS_SOFT or (n <= GHOSTS_HARD and now - S.ghosts_pruned < 10.0):
        return
    S.ghosts_pruned = now
    try:
        keep = float(CFG["keep_hours"]) * 3600.0
    except Exception:
        keep = 7 * 86400.0
    cut = now - keep
    S.ghosts = {a: b for a, b in S.ghosts.items() if (b[2] if len(b) > 2 else now) >= cut}
    if len(S.ghosts) > GHOSTS_HARD:
        old = sorted(S.ghosts.items(), key=lambda x: x[1][2] if len(x[1]) > 2 else now)
        drop = len(old) - GHOSTS_HARD // 2
        S.ghosts = dict(old[drop:])
        S.stats["ghosts_let_go"] += drop
        log("%d made-and-gone things still inside the go-back window let go (over %d kept): what is made in them "
            "later is counted as in a folder never known" % (drop, GHOSTS_HARD))


def gate_note(idle):
    """A folder open was let through with no event handled for a while: where the events thread was, in the log
    (VM 115, 28 Nov: timeouts went on after the state snapshot was put off, and the counts did not say why)."""
    try:
        f = sys._current_frames().get(threading.main_thread().ident)
        where = " < ".join("%s:%d" % (x.name, x.lineno) for x in reversed(traceback.extract_stack(f)[-6:])) if f else "?"
    except Exception:
        where = "?"
    ls = getattr(S, "last_slow", None)
    log("a folder open was let through: no event handled for %.1f s; the events thread was at %s%s"
        % (idle, where, "; the last slow request: %s, %.1f s" % ls if ls else ""))


# ------------------------------------------------------------------ name events (events thread)
def dir_seen(fs, D):
    """-> the folder's modified-time as we knew it BEFORE this event; refreshes what we know."""
    d = S.dirs.get(D)
    if d is None:
        return None
    old = d[3] if len(d) > 3 else None
    fd = opath(fs, D)
    if fd is not None:
        try:
            now = os.fstat(fd).st_mtime_ns
            if len(d) > 3:
                if d[3] != now:
                    d[3] = now
                    if SLOG.on:
                        SLOG.buf.append(("dirs", D, d))
            else:
                d.append(now)
                if SLOG.on:
                    SLOG.buf.append(("dirs", D, d))
        except OSError:
            pass
        finally:
            os.close(fd)
    return old


def folder_changed(fs, D):
    """-> when something was last added to or taken out of this folder (seconds), read from the folder itself.
    When the folder is already gone (a whole tree is being removed and we are a step behind), read the nearest
    folder above it that is still there: that one changed when the folder under it went, which was later.
    So the answer is never earlier than the event we are handling by more than one clock tick. The folder's
    modified-time as we REMEMBER it is not evidence of anything: it was read before this event."""
    cur = D
    for _ in range(256):
        d = S.dirs.get(cur)
        if d is None:
            return None
        fd = opath(fs, cur)
        if fd is not None:
            try:
                return os.fstat(fd).st_mtime
            except OSError:
                pass
            finally:
                os.close(fd)
        cur = d[0]
        if cur is None:
            return None
    return None


def pjoin(D, name):
    dp = dir_path(D)
    return None if dp is None else os.path.join(dp, name)


def nameback_debug():
    """SK_DEBUG_NAMEBACK=1: one line to the service's log wherever a create event for a name is let go without a
    create line, and wherever a go-back writes a name-back's create line itself (see Undoer._named_back)."""
    return os.environ.get("SK_DEBUG_NAMEBACK") == "1"


def nameback_dropped(dfid, name, fid, why):
    try:
        path = pjoin(dfid, name) if dfid is not None and dfid in S.dirs else None
    except Exception:
        path = None
    log("nameback: create event let go (%s): path %s folder %s name %s h %s go-back %s"
        % (why, path, dfid[1:].hex() if dfid else None, name, fid[1:].hex() if fid else None, S.cur_undo))


NB_PENDING = {}     # (folder, name) -> (disk, file id, path, the line's fields): a name-back's create line not yet written


def nameback_flush():
    """Write the create lines of the names a go-back gave back to files it already holds (Undoer._named_back), AFTER
    the lines its own deletes and renames get.  Those come from their events, which reach the diary only when the
    go-back drains them; a name-back's line written at once came before them, so the diary's last word on the place
    was the go-back's own move away (VM 115 gate on 65b7a40, 2 Dec, fix-C-rename-1 go-back 2: n385 create big.bin,
    then n386 delete big.bin, n387/n388 renames; go-back 3 refused "something else is at the old place now").
    Called at the end of every drain and by run_undo after its last one.  A place that no longer holds the file it
    was given back to gets no line here: whatever came after it wrote its own."""
    if not NB_PENDING:
        return
    items = list(NB_PENDING.items())
    NB_PENDING.clear()
    me = getattr(WHO, "me", None) or {"id": SELF_ID}
    for (D, name), (fs, hk, path, kw) in items:
        try:
            fd = os.open(path, X.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            fd = None
        same = False
        if fd is not None:
            try:
                same = X.handle_of(fd=fd) == hk[1:]
            except OSError:
                same = False
            finally:
                os.close(fd)
        if not same:
            if nameback_debug():
                log("nameback: no create line, the place no longer holds the file given back: path %s h %s go-back %s"
                    % (path, hk[1:].hex(), S.cur_undo))
            continue
        journal("create", path, me, **kw)
        if D in S.dirs:
            S.names[(D, name)] = hk
        if nameback_debug():
            log("nameback: create line written by the go-back itself, after its own lines: path %s h %s go-back %s"
                % (path, hk[1:].hex(), S.cur_undo))


def on_create(fs, D, name, hk, who, moved_in=False):
    p_ = NB_PENDING.get((D, name))
    if p_ is not None and p_[1] == hk:
        # a go-back gave this name back to a file it holds: that go-back writes the line, after its own (nameback_flush)
        if nameback_debug():
            log("nameback: create event let go, the go-back writes its line after its own (on_create, pending): "
                "path %s h %s go-back %s" % (p_[2], hk[1:].hex(), S.cur_undo))
        return
    old = S.names.get((D, name))
    if old == hk:
        if nameback_debug():
            log("nameback: create event let go, the place already holds this file (on_create, names): path %s h %s "
                "go-back %s" % (pjoin(D, name), hk[1:].hex(), S.cur_undo))
        return
    path = pjoin(D, name)
    if path is None:
        if nameback_debug():
            log("nameback: create event let go, its folder has no path (on_create, no path): name %s h %s go-back %s"
                % (name, hk[1:].hex(), S.cur_undo))
        return
    if old is not None:
        name_gone(fs, D, name, old, who, how="replaced")
    S.names[(D, name)] = hk
    hx = hk[1:].hex()
    re = S.reborn.pop(hk, None)
    if re:
        S.lin[(fs.mnt, hx)] = re
    pm = dir_seen(fs, D)
    fd = opath(fs, hk)
    if fd is None:
        try:
            stp = os.lstat(path)
        except OSError:
            stp = None
        if stp is not None and stp.st_dev == fs.dev:
            # The handle would not open, but the name is there (Duet's read, 27 Nov: opath answers None for any
            # error, so a folder that was there could be taken for made-and-gone and every event under it dropped).
            # The same file by its name: handled as alive.
            try:
                fd2 = os.open(path, X.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
            except OSError:
                fd2 = None
            if fd2 is not None:
                try:
                    same = X.handle_of(fd=fd2) == hk[1:]
                except OSError:
                    same = False
                if same:
                    fd = fd2
                    S.stats["opath_by_name"] += 1
                else:
                    os.close(fd2)
        if stp is not None and stp.st_dev != fs.dev and stat.S_ISDIR(stp.st_mode):
            foreign_note(fs, path, stp)              # a new volume of its own: not watched, and said so
            return
    if fd is None:                                   # made and gone again before we looked
        if stp is not None and stat.S_ISDIR(stp.st_mode) and stp.st_dev == fs.dev:
            S.stats["made_gone_while_named"] += 1    # its name is there with another file id: replaced since
        S.born.add(hk)
        ghost_put(hk, path, D)                       # D: the nearest folder we know, for what was made inside it
        missed_note(fs, D)                           # ...unless we were behind: then it may be older than it looks
        e = journal("create", path, who, fs=fs.mnt, h=hx, re=re, pm=pm)
        S.bornt[hk] = e["t"]                         # its removal gets the same moment: see name_gone
        if len(S.bornt) > 20000:
            S.bornt.clear()
        return
    try:
        st = os.fstat(fd)
        if st.st_dev != fs.dev and stat.S_ISDIR(st.st_mode):
            foreign_note(fs, path, st)               # a new volume of its own: not watched, and said so
            return
        bt = X.btime(fd)
        t = min(time.time(), (bt if bt and not moved_in else st.st_ctime) + SLACK)
        known = hk in S.files
        S.files[hk] = meta_of(st)
        m = st.st_mode
        if stat.S_ISDIR(m):
            keep = policy(path)
            S.dirs[hk] = [D, name, keep, st.st_mtime_ns]
            S.pcache.pop(hk, None)
            x = xget(fd)
            if x:
                S.xat[hk] = x
            journal("mkdir", path, who, t=t, fs=fs.mnt, h=hx, re=re, uid=st.st_uid, pm=pm)
            return
        if stat.S_ISLNK(m):
            try:
                S.sym[hk] = (os.readlink("", dir_fd=fd), st.st_mtime_ns)
            except OSError:
                S.sym[hk] = ("", st.st_mtime_ns)
            journal("create", path, who, t=t, fs=fs.mnt, h=hx, k="l", re=re, uid=st.st_uid, pm=pm)
            return
        if not stat.S_ISREG(m):
            S.rdev[hk] = st.st_rdev
            journal("create", path, who, t=t, fs=fs.mnt, h=hx, k="o", re=re, uid=st.st_uid, pm=pm)
            return
        x = xget(fd)
        if x:
            S.xat[hk] = x
        held = known or hk in S.small or hk in S.shadow or hk in S.tsig or tracker_stat(fs, hx) is not None
        if not held:
            S.born.add(hk)
            S.young[hk] = path
            if st.st_size == 0 and policy(path) and path not in S.file_ex:
                # An empty file needs no copy to come back.  One made with no write-open (a placeholder, a lock,
                # what a container runtime lays down) is never "saved", so without this its removal read as a loss.
                S.small[hk] = (fs.pack_put(b""),) + sig_of(st)
        journal("create", path, who, t=t, fs=fs.mnt, h=hx, re=re, link=known, uid=st.st_uid, pm=pm)
    finally:
        os.close(fd)
    if st.st_size > 0 or moved_in:
        settle(fs, path, hk, who, closing=False)


def name_gone(fs, D, name, hk, who, how="delete"):
    old = fs.old
    if old is not None and S.gapclamp is None and old["names"].get((D, name)) == hk:
        # Start-up, before the comparison with what we knew last time.  Every removal of a thing we knew then is
        # left to gap_pass, whether or not this run's first look had reached it: one place writes the lines, in
        # the order an undo needs (a folder's own removal after everything that was in it).
        if S.names.get((D, name)) == hk:
            S.names.pop((D, name), None)
            if S.dirs.pop(hk, None) is not None:
                S.pcache.clear()
        return
    path = pjoin(D, name)
    if S.names.get((D, name)) == hk:
        S.names.pop((D, name), None)
    if path is None:
        return
    hx = hk[1:].hex()
    if path in S.foreign:
        S.foreign.pop(path, None)
        S.stats["lost"] += 1
        journal("delete", path, who, fs=fs.mnt, h=hx, lost=True, why=FOREIGN_GONE, pm=dir_seen(fs, D))
        return
    meta = S.files.get(hk)
    xdead = None
    pm = dir_seen(fs, D)
    pnow = folder_changed(fs, D)
    if hk in S.dirs:
        own = S.dirs.pop(hk, None)
        S.pcache.clear()
        S.files.pop(hk, None)
        journal("rmdir", path, who, t=min(time.time(), pnow + SLACK) if pnow else None, fs=fs.mnt, h=hx,
                meta=list(meta) if meta else None, x=S.xat.pop(hk, None), pm=pm,
                mt=own[3] if own and len(own) > 3 else None)
        return
    tr = tracker_stat(fs, hx)
    alive = None
    if tr is not None:
        dead = tr.st_nlink <= 1
    else:
        alive = opath(fs, hk)
        dead = alive is None
        if alive is not None:
            os.close(alive)
    # The wrong-copy shape found on Windows (16 Nov): the file held by a second name was written in place after the last
    # state the diary has for it (S.tsig = its size and modified-time then) and the delete came before any line for
    # that write.  The held file is then the new bytes, not the version the diary chose.  When a kept picture of the
    # last diaried state exists (S.shadow / S.small made while a writer was still open) THAT is the copy; when none
    # does, the line says "drift" and an undo reports the file as not put back as it was, never as back.
    drift, snap = None, None
    if tr is not None and hk in S.tsig and tuple(S.tsig[hk][:2]) != (tr.st_size, tr.st_mtime_ns):
        ts_ = tuple(S.tsig[hk][:2])
        if hk in S.shadow and tuple(S.shadow[hk][:2]) == ts_:
            snap = "shadow"
        elif hk in S.small and tuple(S.small[hk][1:3]) == ts_:
            snap = "small"
        else:
            drift = ts_
    kw = {"fs": fs.mnt, "h": hx, "how": None if how == "delete" else how, "linked": not dead, "pm": pm}
    t = None
    if hk in S.sym:
        kw.update(k="l", target=S.sym[hk][0], mt=S.sym[hk][1])
    elif hk in S.rdev:
        kw.update(k="o", rdev=S.rdev[hk])
    elif tr is not None and not snap:
        # still held open for writing by a program: keep a picture of it as it is now, not the file itself
        pic = dead and not drift and picture_held(fs, hk, tr, path)
        kw.update(obj=("s:" if pic else "c:") + hx, size=tr.st_size, mt=tr.st_mtime_ns)
        if drift:
            kw["drift"] = [drift[0], drift[1]]
        t = min(time.time(), tr.st_ctime + SLACK)
        meta = (tr.st_mode, tr.st_uid, tr.st_gid)
    elif hk in S.shadow and snap != "small":
        sh = S.shadow[hk]
        # ct: the kept picture's change time, so a go-back to a bookmark can check a "stale" line against what the
        # bookmark found (mark_pics, pick) instead of naming a file that came back exact (limits.html, 26 Nov F5)
        kw.update(obj="s:" + hx, size=sh[0], mt=sh[1], stale=(hk in S.stale or hk in S.wopen or hk in S.wnew),
                  nv=1 if hk in S.novouch else None, ct=sh[2] if len(sh) > 2 else None, **stale_since(hk))
    elif hk in S.small:
        r = S.small[hk]
        kw.update(obj=r[0], size=r[1], mt=r[2], stale=(hk in S.stale or hk in S.wopen or hk in S.wnew),
                  ct=r[3] if len(r) > 3 else None, **stale_since(hk))
    elif hk in S.deadrec:
        # Another name of a file whose names were all gone by the time the first removal was handled (rm -rf of a
        # folder holding two names of one small file).  It has the same kept copy; an undo makes them one file again.
        meta, more, xdead = S.deadrec[hk]
        kw.update(more)
    else:
        kw.update(lost=True)
        if hk in S.swapf:
            kw.update(why=SWAP_NOT_KEPT)
        if hk not in S.born:
            S.stats["lost"] += 1
    ghost = S.bornt.pop(hk, None)
    if ghost is not None and kw.get("lost"):
        # Never seen alive: it was made and removed between two looks, so it was already gone when we handled
        # its making.  Both lines carry one moment, so going back to any time takes both or neither, and a
        # program's own short-lived scratch file (Docker makes one per copy) is not reported as a loss.
        was, S.nofloor = S.nofloor, True
        try:
            journal("delete", path, who, t=ghost, meta=None, ghost=True, **kw)
        finally:
            S.nofloor = was
    else:
        if t is None and pnow:
            t = min(time.time(), pnow + SLACK)
        journal("delete", path, who, t=t, meta=list(meta) if meta else None, x=S.xat.get(hk) or xdead, **kw)
    if dead:
        if not kw.get("lost") and tr is None and hk not in S.deadrec:
            more = {k: v for k, v in kw.items() if k not in ("fs", "h", "how", "linked", "pm")}
            S.deadrec[hk] = (tuple(meta) if meta else None, more, S.xat.get(hk))
            if len(S.deadrec) > 20000:
                for k in list(S.deadrec)[:10000]:
                    S.deadrec.pop(k, None)
        for m in (S.files, S.small, S.shadow, S.xat, S.sym, S.rdev, S.wopen, S.tsig, S.young, S.wtime, S.wdirty,
                  S.swapf, S.pseq, S.mk, S.mkq, S.mkdone, S.mkpic):
            m.pop(hk, None)
        for dead_set in (S.born, S.stale, S.wnew):
            dead_set.discard(hk)
        if S.noroom and hk in S.noroom:
            kept_again(fs, hk, path, who, gone=True)   # its last name is gone: no change of it is coming any more
        lease_drop(hk)                         # no name is left to empty it by; our open would only pin its room


def any_path(fs, D, name):
    p = pjoin(D, name)
    if p is not None:
        return p
    fd = opath(fs, D)
    if fd is None:
        return None
    try:
        return os.path.join(os.readlink("/proc/self/fd/%d" % fd), name)
    except OSError:
        return None
    finally:
        os.close(fd)


def on_rename(fs, old, new, hk, who):
    (D1, N1), (D2, N2) = old, new
    if D1 in fs.skip or D2 in fs.skip:
        return
    O = fs.old
    if O is not None and S.gapclamp is None and O["names"].get((D1, N1)) == hk:
        del O["names"][(D1, N1)]         # written down here; nothing is left for gap_pass to say about this move
        O["names"][(D2, N2)] = hk
    if S.gapclamp is None and churning(hk) and fold_move(fs, D1, N1, D2, N2, hk):
        return
    ok1, ok2 = kept_dir(D1), kept_dir(D2)
    if not ok1 and not ok2:
        return
    p1, p2 = any_path(fs, D1, N1), any_path(fs, D2, N2)
    if p1 is None or p2 is None:
        return
    if p1 in S.foreign:
        S.foreign[p2] = S.foreign.pop(p1)
    if ok2:
        victim = S.names.get((D2, N2))
        if victim is not None and victim != hk:
            name_gone(fs, D2, N2, victim, who, how="replaced")
    if S.names.get((D1, N1)) == hk:
        S.names.pop((D1, N1), None)
    isdir = hk in S.dirs
    t = uid = None
    st = None
    fd = opath(fs, hk)
    if fd is not None:
        try:
            st = os.fstat(fd)
            t = min(time.time(), st.st_ctime + SLACK)
            isdir, uid = stat.S_ISDIR(st.st_mode), st.st_uid
            if stat.S_ISLNK(st.st_mode) and hk not in S.sym:
                S.sym[hk] = (os.readlink("", dir_fd=fd), st.st_mtime_ns)
            elif not stat.S_ISREG(st.st_mode) and not isdir:
                S.rdev.setdefault(hk, st.st_rdev)
        except OSError:
            pass
        os.close(fd)
    if t is None:                                    # renamed and already gone: the folder it left tells us when
        t = folder_changed(fs, D1)
    journal("rename", p1, who, t=t, to=p2, fs=fs.mnt, h=hk[1:].hex(), dir=isdir, uid=uid,
            pm=dir_seen(fs, D1), pm2=dir_seen(fs, D2) if D2 != D1 else None)
    fresh = hk not in S.files
    if st is not None and (ok2 or not fresh):
        m1, m2 = S.files.get(hk), meta_of(st)
        if m1 is not None and m2 != m1:
            # Its owner or permissions changed and the event that says so is still queued behind this move: the look
            # above already reads the new ones, so on_attrib would find nothing changed and no line would be written.
            # Written here, at the place it was moved to (VM 119, 23 Nov: mv.txt renamed away, chmod 600, renamed
            # back had no attr line, and the go-back left it 0600: tests/agent/real/real-runs/linux-held-20261123/).
            journal("attr", p2, who, t=t, fs=fs.mnt, h=hk[1:].hex(), before=list(m1), after=list(m2))
        S.files[hk] = m2
    if ok2:
        S.names[(D2, N2)] = hk
    if isdir:
        S.pcache.clear()
        known = hk in S.dirs
        S.dirs[hk] = [D2, N2, bool(ok2 and policy(p2)) if D2 in S.dirs else False, st.st_mtime_ns if st else None]
        if known:
            reflag(hk)
        elif ok2:
            scan_dir(fs, p2, hk)                # a folder that came in from a place we do not keep: baseline
    elif ok2 and fresh and st is not None and stat.S_ISREG(st.st_mode):
        settle(fs, p2, hk, who, closing=False)  # first sight of this file: give it a holder


def churning(hk, now=None):
    """Is this thing being moved again and again (more than CHURN_N times in CHURN_S seconds)?  Once it is, it stays
    so while it keeps moving.  Counts only the last window, so what this holds is bounded by what moved in it."""
    now = time.time() if now is None else now
    if hk in S.churny:
        S.churny[hk] = now
        return True
    if now - S.churn_at >= CHURN_S:
        S.churn.clear()
        S.churn_at = now
    c = S.churn.get(hk, 0) + 1
    S.churn[hk] = c
    if c > CHURN_N:
        S.churny[hk] = now
        return True
    return False


def still_named(fs, hk):
    """Has this file another name left (it was moved, or exchanged), or was that its last one?  The same test
    name_gone makes: our own second name does not count."""
    tr = tracker_stat(fs, hk[1:].hex())
    if tr is not None:
        return tr.st_nlink > 1
    fd = opath(fs, hk)
    if fd is None:
        return False
    try:
        return os.fstat(fd).st_nlink > 0
    except OSError:
        return False
    finally:
        os.close(fd)


def fold_move(fs, D1, N1, D2, N2, hk, now=None):
    """One more move of a thing that is moving again and again (see CHURN_N).  The maps follow it, the diary does not
    get a line for it: the folder's fold record counts it, and fold_close writes the one line that says so.  -> False
    when this move has to be written in full after all: into or out of a place not kept, a folder not known yet, or a
    move onto a name that was another file's last name (that file is gone: a loss is never folded)."""
    if D1 in fs.skip or D2 in fs.skip:
        return False
    if not (kept_dir(D1) and kept_dir(D2)):
        return False
    isdir = hk in S.dirs
    victim = S.names.get((D2, N2))
    if victim is not None and victim != hk and not still_named(fs, victim):
        return False
    now = time.time() if now is None else now
    for D in ((D1,) if D1 == D2 else (D1, D2)):
        if D not in S.folds:
            # The diary says the stretch is open before the maps hold the first move it leaves out (gate R1): a stop
            # of any kind from here on still leaves a line a go-back finds.  One line per folder per fold, so the diary
            # stays bounded however long the flood goes on.  The line goes to the disk on the "syncfs" thread, not
            # here (see JSYNC): until it has, no map change made from here on reaches the disk either.
            p = dir_path(D)
            e = journal("gap", p, None, t=now, kind="fold-open", frm=round(now, 3), exact=False, fs=fs.mnt,
                        h=D[1:].hex())
            JSYNC[0] = max(JSYNC[0], e["n"])
            jsync_later()
            S.folds[D] = {"fs": fs, "path": p, "frm": now, "to": now, "n": 0, "open": e["n"]}
    if S.names.get((D1, N1)) == hk:
        S.names.pop((D1, N1), None)
    S.names[(D2, N2)] = hk
    if isdir:
        S.dirs[hk] = [D2, N2] + list(S.dirs[hk][2:])
        S.pcache.clear()
        S.fold_dirs.add(hk)                   # flags under it: kept_dir reads them from the path until folding stops
        kept_dir(hk)                          # its own, at once (gate R2)
    for D in ((D1,) if D1 == D2 else (D1, D2)):
        f = S.folds[D]
        f["to"] = now
        f["n"] += 1
    S.stats["moves_not_written"] += 1
    return True


def fold_close(force=False):
    """Write the gap line for each folder whose folded moves have stopped (no move for CHURN_S), or for all of them
    when force (a bookmark or a go-back is being made: the diary must say so before it is read)."""
    if not S.folds and not S.churny and not S.fold_dirs:
        return
    now = time.time()
    for hk, t in list(S.churny.items()):
        if now - t >= CHURN_S:
            S.churny.pop(hk, None)
    for D, f in list(S.folds.items()):
        if not force and now - f["to"] < CHURN_S:
            continue
        p = f["path"] or dir_path(D)
        try:
            journal("gap", p, None, t=f["to"], kind="fold", frm=round(f["frm"], 3), to=round(f["to"], 3),
                    count=f["n"], exact=False, fs=f["fs"].mnt, h=D[1:].hex(), open=f.get("open"))
        except OSError as ex:
            # Out of memory only once its closing line is in the diary (gate R-A, 27 Nov): a line that fails part
            # way (a full disk) leaves the fold open, so the next fold_close writes it again, expire keeps its open
            # line, and a go-back meanwhile names the folder from that open line (run_undo).  Not raised: the
            # event loop goes on (pump's release_gate is after this), and the next pass tries again.
            if not f.get("failed"):
                f["failed"] = True
                log("the closing line for moves in %s could not be written (%s): kept open, tried again" % (p, ex))
            continue
        S.folds.pop(D, None)
        S.lessgaps.append({"kind": "fold", "path": p, "from": round(f["frm"], 3), "to": round(f["to"], 3),
                           "count": f["n"]})
        log("moves in %s were not written down one by one from %.3f to %.3f (%d of them): written as one gap line"
            % (p, f["frm"], f["to"], f["n"]))
    if not S.folds:
        for hk in list(S.fold_dirs):
            if hk not in S.churny:
                S.fold_dirs.discard(hk)
                if hk in S.dirs:
                    p = dir_path(hk)
                    S.dirs[hk][2] = bool(p) and policy(p)
                    reflag(hk)


def kept_dir(D):
    """Is what happens in folder D kept?  Its flag, except while folder moves are being folded (S.fold_dirs): then
    the flags under a moved folder are only fixed when the folding stops (fold_close), so the flag is read again
    from where the folder is now, the way reflag would set it.  Gate R2 (27 Nov): a folder at a path not kept,
    exchanged with a kept one 20+ times a second, kept its "not kept" flag while any fold was open, so deletes under
    it at a kept path were not kept.  Costs one path walk and one rule test per event, only while that is so."""
    d = S.dirs.get(D)
    if d is None:
        return False
    if S.fold_dirs:
        p = dir_path(D)
        f = bool(p) and policy(p)
        if f != d[2]:
            d[2] = f
            SLOG.resnap = True               # flags are changed in place
    return bool(d[2])


def reflag(top):
    """A folder moved: fix the kept / not kept flag of everything under it."""
    SLOG.resnap = True                   # flags are changed in place below
    kids = collections.defaultdict(list)
    for h, d in S.dirs.items():
        kids[d[0]].append(h)
    stack = [top]
    while stack:
        cur = stack.pop()
        for h in kids.get(cur, ()):
            p = dir_path(h)
            S.dirs[h][2] = bool(p) and policy(p)
            stack.append(h)


def on_attrib(fs, D, name, hk, who):
    old = S.files.get(hk)
    if old is None and hk not in S.dirs:
        return
    fd = opath(fs, hk)
    if fd is None:
        return
    try:
        st = os.fstat(fd)
        new = meta_of(st)
        path = dir_path(hk) if hk in S.dirs else pjoin(D, name)
        if path is None:
            return
        t = min(time.time(), st.st_ctime + SLACK)
        if old is not None and new != old:
            journal("attr", path, who, t=t, fs=fs.mnt, h=hk[1:].hex(), before=list(old), after=list(new))
        S.files[hk] = new
        ts = S.tsig.get(hk)
        if (ts is not None and hk not in S.dirs and stat.S_ISREG(st.st_mode) and hk not in S.small
                and hk not in S.shadow and hk not in S.wopen and ts[0] == st.st_size
                and tuple(ts[:2]) != (st.st_size, st.st_mtime_ns) and not writers_remain(fs, hk)):
            # Times set, bytes not written (7 Dec, release-6 runs on the Linux test PC): git "freshens" a pack it already has an
            # object in with utime(), so a commit moves the pack's modified time with no write and no "saved" event,
            # only this one.  The tracker's remembered (size, modified time) kept the old time, and the next start's
            # gap pass took the difference for a change made while ScriptKitty was not running: a "could not put
            # back" line with no copy, at every stop after such a commit.  Same size, nobody has it open for
            # writing, and a write that closed came here first as a "saved" (settle): the remembered pair follows
            # the new time.  A new size is left alone (the gap pass still sees it).
            S.tsig[hk] = (st.st_size, st.st_mtime_ns)
            S.stats["tsig_times_only"] += 1
        d = S.dirs.get(hk)
        if d is not None and len(d) > 3:
            d[3] = st.st_mtime_ns
        if stat.S_ISLNK(st.st_mode):
            return
        xo, xn = S.xat.get(hk), xget(fd)
        if xo != xn:
            journal("xattr", path, who, t=t, fs=fs.mnt, h=hk[1:].hex(), before=xo or {}, after=xn or {}, uid=st.st_uid)
            S.stats["xattr_changes"] += 1
            if xn:
                S.xat[hk] = xn
            else:
                S.xat.pop(hk, None)
    except OSError:
        pass
    finally:
        os.close(fd)


def handle_event(mask, pid, infos):
    fid = dfid = name = old = new = fs = None
    for t, fsid, h, n in infos:
        f = S.by_fsid.get(fsid)
        if f is None:
            return
        fs = f
        hk = f.tag + h
        if t == X.INFO_FID:
            fid = hk
        elif t == X.INFO_DFID_NAME:
            dfid, name = hk, n
        elif t == X.INFO_DFID:
            dfid = hk
        elif t == X.INFO_OLD_DFID_NAME:
            old = (hk, n)
        elif t == X.INFO_NEW_DFID_NAME:
            new = (hk, n)
    if fs is None:
        return
    if mask & X.FAN_RENAME and old and new and fid:
        S.stats["events"] += 1
        on_rename(fs, old, new, fid, WHO.get(pid))
        return
    if dfid is None or dfid in fs.skip:
        if mask & (X.FAN_CREATE | X.FAN_MOVED_TO) and nameback_debug():
            nameback_dropped(dfid, name, fid, "no folder or a folder not covered")
        return
    if dfid not in S.dirs:
        # A folder we never saw: nearly always one made and gone before we got to it (S.ghosts), whose own "missed"
        # line covers what was in it.  Counted either way, never dropped without a trace.
        S.stats["events_unknown_folder" if dfid not in S.ghosts else "events_in_gone_folder"] += 1
        g = S.ghosts.get(dfid)
        if g is not None and mask & (X.FAN_CREATE | X.FAN_MOVED_TO) and g[1] in S.dirs:
            # Made inside a folder that was made and gone: one more thing gone before we got to it, counted in the
            # nearest folder we know (VM 115, 28 Nov: the line said 502 things, 5,020 files were missing).  A folder
            # made in it is a ghost too, so what is made in that one counts as well.
            missed_note(fs, g[1])
            if mask & X.FAN_ONDIR and fid is not None and name:
                ghost_put(fid, os.path.join(g[0] or "", name), g[1])
        if dfid not in S.ghosts and S.stats["events_unknown_folder"] <= 20:
            log("an event in a folder the service does not know (%s): not written down" % (name,))
        if mask & (X.FAN_CREATE | X.FAN_MOVED_TO) and nameback_debug():
            nameback_dropped(dfid, name, fid, "a folder the service does not know")
        return
    if not kept_dir(dfid):
        if mask & (X.FAN_CREATE | X.FAN_MOVED_TO) and nameback_debug():
            nameback_dropped(dfid, name, fid, "a folder not kept")
        return
    if name == ".":                                # about the folder itself (measured: no child record comes)
        if mask & X.FAN_ATTRIB:
            S.stats["events"] += 1
            on_attrib(fs, dfid, name, dfid, WHO.get(pid))
        return
    if fid is None or name is None:
        if mask & (X.FAN_CREATE | X.FAN_MOVED_TO) and nameback_debug():
            nameback_dropped(dfid, name, fid, "no file id or no name")
        return
    S.stats["events"] += 1
    who = WHO.get(pid)
    if mask & X.FAN_CREATE:
        on_create(fs, dfid, name, fid, who)
    if mask & X.FAN_CLOSE_WRITE:
        path = pjoin(dfid, name)
        if path:
            if S.names.get((dfid, name)) is None and not (mask & X.FAN_DELETE):
                # A "saved" can arrive after the file's removal was already handled (a program that removes its
                # lock file and closes it afterwards: git does).  Only a name that is really there is learned.
                try:
                    if fs.tag + X.handle_of(path=path) == fid:
                        S.names[(dfid, name)] = fid
                except OSError:
                    pass
            settle(fs, path, fid, who)
    if mask & X.FAN_ATTRIB:
        on_attrib(fs, dfid, name, fid, who)
    if mask & X.FAN_DELETE:
        name_gone(fs, dfid, name, fid, who)


# ------------------------------------------------------------------ what existed, kept across a stop or a crash
STATE_IDLE = threading.Event()     # set while no write-down is on its way to the disk
STATE_IDLE.set()
STATE_WAIT_MAX = 120.0             # a save with wait=True waits at most this long for one on its way (seconds)


def save_state(wait=False):
    """Write down everything the name maps hold (events thread only); the change log starts empty after it.
    The maps are read here, on the events thread.  Writing them out and the fsync run on a thread of their own
    unless wait (1 Dec, test VM, slow disk, a 4 GB file being kept: done here they held every open of a covered
    file 5 to 22 s).  Until the new pair is renamed into place every change also goes to the old log, so a stop
    of any kind meanwhile leaves the old write-down and a log that has everything.  A save asked while one is on
    its way is not started (False; the timer asks again); with wait it waits for that one first."""
    if not KEEP_STATE or not S.fss or S.jfd < 0:
        return False
    if not STATE_IDLE.is_set():
        if not wait or not STATE_IDLE.wait(STATE_WAIT_MAX):
            return False
    fs0, t0 = S.fss[0], time.time()
    lg = -1
    try:
        if SLOG.buf or SLOG.held:
            SLOG.flush()                 # what the old log is owed and may have reaches it, in case the new pair never lands
        with SLOG.lock:
            del SLOG.buf[:]
            # held is NOT cleared here (merge of save-off-thread and relieve-off-thread, ScriptKitty session): the
            # write-down holds these changes, but if it never lands the old pair must still get them, so they go to
            # the old log and the new one (tee) once their diary line is on the disk.  Written twice is harmless:
            # each is the newest change of its entry, replayed in order.
        sid = "%x.%x" % (int(t0 * 1000), SELF)
        # One map at a time (restart-peak F3, fixed after the rows of 3 Dec).  Every map is a Kept, a dict subclass,
        # and marshal takes only plain dicts ("unmarshallable object"), so each map is copied to a plain dict, turned
        # into bytes and the copy let go before the next: the peak is the largest single map's copy, not a copy of
        # every map at once.  The write-down is a list of parts (state_unpack reads it back): STATE_MAGIC, then a
        # head and one part per map in STATE_MAPS, each as its length and its marshal bytes.
        data = [STATE_MAGIC]

        def part(b):
            data.append(struct.pack("<I", len(b)))
            data.append(b)
        part(marshal.dumps({"v": STATE_V, "id": sid, "seq": S.seq, "t": t0,
                            "mnts": {fs.idx: fs.mnt for fs in S.fss}, "tags": list(STATE_MAPS)}))
        for tag in STATE_MAPS:
            m = getattr(S, tag)
            part(marshal.dumps(dict.fromkeys(m, 1) if tag == "wopen" else dict(m)))
        del m
        lg = os.open("state.log.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_APPEND, 0o600, dir_fd=fs0.sfd)
        head = marshal.dumps([("id", sid)])
        fs0.write_all(lg, struct.pack("<I", len(head)) + head)
    except (OSError, ValueError) as e:
        if lg >= 0:
            os.close(lg)
        SLOG.drop(e)
        return False
    with SLOG.lock:
        SLOG.tee, SLOG.tsize = lg, 0
        SLOG.at, SLOG.resnap, SLOG.on = t0, False, True
    STATE_IDLE.clear()
    S.stats["state_bytes"] = sum(map(len, data))
    if wait:
        return state_write(fs0, data, lg, t0)
    try:
        threading.Thread(target=state_write, args=(fs0, data, lg, t0), name="statesave", daemon=True).start()
    except RuntimeError as e:
        return state_write(fs0, data, lg, t0, why_inline=e)
    return True


def state_write(fs0, data, lg, t0, why_inline=None):
    """The disk part of save_state: state.tmp written and fsynced, then the new pair put in place and the change
    log switched to it, all only if the log was not dropped meanwhile."""
    placed = False
    try:
        if why_inline is not None:
            log("the save of what exists runs on the events thread: no thread for it (%s)" % why_inline)
        fd = os.open("state.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600, dir_fd=fs0.sfd)
        try:
            for b in data:
                fs0.write_all(fd, b)
            os.fsync(fd)
        finally:
            os.close(fd)
        jsync_now()                      # gate R1: the maps in it never reach the disk ahead of a diary line
        # The changes held for those lines go out now, to the old log and the new one (tee), so a stop before the
        # renames below leaves them in the old pair even if no flush_loop pass came between (save-held row h2).
        SLOG.flush(held_only=True)
        with SLOG.lock:
            if SLOG.tee != lg:
                raise OSError(errno.ECANCELED, "the change log was dropped while this write-down was on its way")
            placed = True
            os.rename("state.tmp", "state.snap", src_dir_fd=fs0.sfd, dst_dir_fd=fs0.sfd)
            os.rename("state.log.tmp", "state.log", src_dir_fd=fs0.sfd, dst_dir_fd=fs0.sfd)
            old, SLOG.fd, SLOG.tee = SLOG.fd, lg, -1
            SLOG.size, SLOG.tsize = SLOG.tsize, 0
            if old >= 0:
                os.close(old)
        S.stats["state_saves"] += 1
        S.stats["state_ms"] = int((time.time() - t0) * 1000)
        return True
    except (OSError, ValueError) as e:
        with SLOG.lock:
            mine = SLOG.tee == lg
            if mine:
                SLOG.tee, SLOG.tsize = -1, 0
            if SLOG.fd != lg:
                os.close(lg)
            if not placed:
                for n in ("state.tmp", "state.log.tmp"):
                    try:
                        os.unlink(n, dir_fd=fs0.sfd)
                    except OSError:
                        pass
            if mine or placed:
                SLOG.drop(e)             # as before: a log that may not match its write-down is never trusted
        return False
    finally:
        STATE_IDLE.set()


def state_unpack(raw):
    """-> the write-down in raw as one dict {"v", "id", "seq", "t", "mnts", "maps"}, or None when it cannot be
    trusted.  Two forms: the one save_state writes (STATE_MAGIC, then a head and one part per map, each as its length
    and its marshal bytes), and the single marshal dict of STATE_V 1, so a write-down from before is still used."""
    if raw[:4] != STATE_MAGIC:
        snap = marshal.loads(raw)
        if not isinstance(snap, dict) or snap.get("v") not in (1, STATE_V) or not isinstance(snap.get("maps"), dict):
            return None
        return snap
    mv, i, parts = memoryview(raw), 4, []
    while i + 4 <= len(raw):
        ln = struct.unpack_from("<I", raw, i)[0]
        if i + 4 + ln > len(raw):
            return None                          # cut short: not trusted (it is renamed into place only whole)
        parts.append(marshal.loads(mv[i + 4:i + 4 + ln]))
        i += 4 + ln
    if i != len(raw) or not parts or not all(isinstance(p, dict) for p in parts):
        return None
    snap, maps = parts[0], parts[1:]
    tags = snap.pop("tags", None)
    if snap.get("v") != STATE_V or not isinstance(tags, list) or len(tags) != len(maps):
        return None
    snap["maps"] = dict(zip(tags, maps))
    return snap


def load_state(fs0, upto=None):
    """-> what the maps held when we were last running (the full write-down plus every change noted after it),
    or None when there is nothing we can trust.  upto: the diary's last whole line at this start.  A power cut can
    leave the state files ahead of the diary (the kernel writes them out in its own order): no chunk past upto is
    applied, and a write-down past it is not trusted at all, so what is remembered never says more than the diary
    (power-cut gate, 3 Dec: R1 broke in 7 runs, state.log name records with no diary line).  "at": the time of the
    last record applied (None when the log carries no times), for pic_vouched."""
    try:
        with open(fs0.root + "/state.snap", "rb") as f:
            snap = state_unpack(f.read())
        if snap is None:
            return None
        if upto is not None and snap.get("seq", 0) > upto:
            log("the list of what existed was written after the diary's last line (%s > %s); not used"
                % (snap.get("seq"), upto))
            return None
        maps, n, first = snap["maps"], 0, True
        at, cut = snap.get("t"), 0
        with open(fs0.root + "/state.log", "rb") as f:
            while True:
                h = f.read(4)
                if len(h) < 4:
                    break
                ln = struct.unpack("<I", h)[0]
                data = f.read(ln)
                if len(data) < ln:
                    break                               # cut short by a crash: everything before it stands
                try:
                    chunk = marshal.loads(data)
                except (ValueError, EOFError, TypeError):
                    break
                if first:
                    first = False
                    if chunk != [("id", snap["id"])]:
                        break                           # the log of an older write-down: the write-down alone stands
                    continue
                if chunk and chunk[0][0] == "@n":
                    if upto is not None and chunk[0][1] > upto:
                        cut = 1
                        break                           # its diary lines did not reach the disk: nor does this
                    at = chunk[0][2]
                else:
                    at = None                           # a log from before the times: nothing said of pictures
                for rec in chunk:
                    m = maps.get(rec[0])
                    if m is None:
                        continue
                    if len(rec) == 3:
                        m[rec[1]] = rec[2]
                    else:
                        m.pop(rec[1], None)
                    n += 1
        snap["applied"], snap["at"], snap["cut"] = n, at, cut
        if cut:
            log("the list of what existed ran past the diary's last line (%s); the rest is left out" % upto)
        return snap
    except (OSError, ValueError, EOFError, TypeError, KeyError):
        return None


def old_for(fs):
    """The part of the remembered state that is about this disk, under the number the disk has in this run."""
    O = S.oldstate
    if O is None:
        return None
    oi = next((i for i, m in O["mnts"].items() if m == fs.mnt), None)
    if oi is None:
        return None
    ot, nt, M = bytes([oi]), fs.tag, O["maps"]
    tags = ("files", "small", "shadow", "tsig", "xat", "sym", "rdev", "wopen")
    if ot == nt and len(O["mnts"]) == 1 and all(k[:1] == ot for tag in tags + ("dirs",) for k in M[tag]) \
            and all(D[:1] == ot for D, _n in M["names"]):
        # Only this disk was remembered, under the number it has now (restart-peak F1): every entry is already
        # what the copy below would make, so the maps are used as they are and the largest part of the startup
        # peak is not doubled.  The one change made to them (on_rename's names) is one no one else reads, and
        # S.oldstate goes when gap_pass is done.
        out = {tag: M[tag] for tag in tags + ("dirs", "names")}
    else:
        def rk(h):
            return nt + h[1:]
        out = {tag: {rk(k): v for k, v in M[tag].items() if k[:1] == ot} for tag in tags}
        out["dirs"] = {rk(k): [rk(v[0]) if v[0] is not None else None] + list(v[1:])
                       for k, v in M["dirs"].items() if k[:1] == ot}
        out["names"] = {(rk(D), n): rk(h) for (D, n), h in M["names"].items() if D[:1] == ot}
    try:
        out["packs"] = {int(x[:-5]) for x in os.listdir(fs.root + "/packs") if x.endswith(".pack")}
    except (OSError, ValueError):
        out["packs"] = set()
    return out


def gap_seen(fs, old, D, name, hk):
    """First look after a restart: a name we did not know last time is either a new thing or a known thing in a
    new place.  Noted here, written down by gap_pass."""
    if old["names"].get((D, name)) != hk:
        (S.gap_moved if hk in old["files"] else S.gap_new).append((fs, D, name, hk))


def adopt(fs, old, hk, st, path, gap):
    """First look after a restart, for a file we held last time: carry its holder over instead of making a new
    one.  If the file is not what the holder shows, it changed while we were not running: the OLD holder stays
    and the file is queued, so gap_pass writes the change down with the old content as its before-picture.
    -> True when a holder was carried over."""
    hx = hk[1:].hex()
    cur = sig_of(st)
    rec, sh, ts = old["small"].get(hk), old["shadow"].get(hk), old["tsig"].get(hk)
    if rec is not None:
        try:
            if int(rec[0][1:].split(".")[0]) not in old["packs"]:
                rec = None
        except (ValueError, IndexError):
            rec = None
    if sh is not None:
        try:
            if not pic_vouched(os.stat(shd_name(hx), dir_fd=fs.sfd, follow_symlinks=False)):
                S.novouch.add(hk)
        except OSError:
            sh = None
    if ts is not None and tracker_stat(fs, hx) is None:
        ts = None
    if rec is None and sh is None and ts is None:
        if gap is not None and hk in old["files"] and st.st_ctime >= gap - 2.0:
            # Known last run, nothing of it held, and changed after the last moment written down: the first look
            # below pictures it as it is NOW, and with no line a go-back to before the stop took that picture for
            # its old content.  gap_pass writes a change line with no before for it (gap_nobefore_lines).
            S.gap_nobefore.append((fs, path, hk, st))
        return False
    # a program had it open for writing when we stopped, or it changed in the last moments before: not trusted
    same = hk not in old["wopen"] and not (gap is not None and st.st_ctime >= gap - 2.0)
    if rec is not None:
        same = same and tuple(rec[1:]) == cur
    elif sh is not None:
        same = same and tuple(sh) == cur
    else:
        same = same and tuple(ts) == cur[:2]
    if sh is not None and hk in S.novouch:
        same = False                          # gap_pass writes its line, marked nv: a go-back names it
    if same and fs.cow and rec is None and sh is None:
        return False                          # where a separate picture is free the usual first look makes one
    if rec is not None:
        S.small[hk] = tuple(rec)
    if sh is not None:
        S.shadow[hk] = tuple(sh)
    if ts is not None:
        S.tsig[hk] = tuple(ts)
        lease_want(fs, hk, path)
    if not same:
        S.gap_changed.append((fs, path, hk))
    S.stats["carried_over"] += 1
    return True


def really_gone(fs, D, name, hk):
    """A name we knew is not in this run's maps.  Gone, or only not looked at (left out now, another disk mounted
    over it)?  Gone when something else we keep has the name, or when nothing at all is there."""
    cur = S.names.get((D, name))
    if cur is not None:
        return cur != hk
    path = pjoin(D, name)
    if path is None:
        return False
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def carry_covered(fs, old):
    """At the first look after a start: folders we knew, that a mount covers now.  The look cannot see what is under
    them (it goes round a mount point of the same disk, and another disk's files answer to another device), so the
    names under them are not in this run's maps, and gap_pass took them for gone (VM gate, 2 Dec: a bind over a
    folder of 2,000 files, a restart, a bookmark, an umount; 2,000 delete and 2 rmdir lines while it was covered,
    2,000 create lines after the next look, and a go-back to the bookmark emptied the folder though nothing on disk
    had changed).  They are not gone, only not looked at: they stay in the maps as they were, with what we held for
    them, so no line is written for them while covered and none once the mount goes.
    Two kinds of covered folder: one the look learned under the mount (the same disk mounted there again,
    S.covered), and one with another disk on it, whose name the look does not learn (put back here when its path is
    a mount point now).  A thing really removed under the mount before it came is written down at the first look
    that sees the folder again.  -> how many names were kept as they were."""
    roots = [hk for hk in S.covered if hk[:1] == fs.tag and hk in old["dirs"]]
    for (D, name), hk in old["names"].items():
        if hk in S.dirs or hk not in old["dirs"] or D not in S.dirs or S.names.get((D, name)) is not None:
            continue
        p = pjoin(D, name)
        if p is None or not os.path.ismount(p):
            continue
        S.names[(D, name)] = hk
        S.dirs[hk] = list(old["dirs"][hk])
        for tag in ("files", "xat"):
            v = old[tag].get(hk)
            if v is not None:
                getattr(S, tag)[hk] = v
        roots.append(hk)
    if not roots:
        return 0
    kids = collections.defaultdict(list)
    for (D, name), hk in old["names"].items():
        kids[D].append((name, hk))
    stack, seen, n = list(roots), set(roots), 0
    while stack:
        D = stack.pop()
        for name, hk in kids.get(D, ()):
            if S.names.get((D, name)) is not None:
                continue
            S.names[(D, name)] = hk
            n += 1
            if hk in old["dirs"]:
                if hk not in S.dirs:
                    S.dirs[hk] = list(old["dirs"][hk])
                if hk not in seen:
                    seen.add(hk)
                    stack.append(hk)
            if hk in S.files:
                continue                        # a second name of a thing already in the maps
            for tag in ("files", "xat", "sym", "rdev"):
                v = old[tag].get(hk)
                if v is not None:
                    getattr(S, tag)[hk] = v
            ts = old["tsig"].get(hk)
            if ts is not None and tracker_stat(fs, hk[1:].hex()) is not None:
                S.tsig[hk] = tuple(ts)          # held by its second name in the store, as adopt carries it
            rec, sh = old["small"].get(hk), old["shadow"].get(hk)
            try:
                if rec is not None and int(rec[0][1:].split(".")[0]) in old["packs"]:
                    S.small[hk] = tuple(rec)
            except (ValueError, IndexError):
                pass
            if sh is not None:
                try:
                    os.stat(shd_name(hk[1:].hex()), dir_fd=fs.sfd, follow_symlinks=False)
                    S.shadow[hk] = tuple(sh)
                except OSError:
                    pass
            if hk in old["wopen"]:
                S.stale.add(hk)                 # being written when we stopped: the copy is from before that
    S.pcache.clear()
    return n


def gap_nobefore_lines():
    """For each file adopt() found changed while we were not running, with nothing of its old content held: a
    change line with no before.  gap_pass runs it with its clamp on, so the line is "off" and a go-back to before
    it says NO_BEFORE_OFF instead of putting back the picture the first look took of the file as it is now.
    -> how many lines it wrote."""
    n = 0
    for fs, path, hk, st in S.gap_nobefore:
        if hk not in S.files:
            continue
        journal("change", path, None, t=st.st_ctime, fs=fs.mnt, h=hk[1:].hex(), before=None,
                size=st.st_size, uid=st.st_uid)
        n += 1
    return n


def gap_pass():
    """Once, after the first look that follows a stop or a crash.  Compares what is there now with what was there
    when we were last running and writes down what happened in between, with the copies we were already holding
    as the way back: things moved, removed, changed, given other rights, and made.  Lines are written in the order
    an undo needs (it works from the newest back): moves first, then removals (files, then folders from the
    deepest up), then changes, then new things.  -> how many lines it wrote."""
    n0 = S.seq
    lo = S.gap_from if S.gap_from is not None else S.started
    was = S.nofloor
    S.gapclamp, S.nofloor = (lo, max(lo, S.started)), True
    done = S.old_done or {"gone": set(), "made": set(), "moved": set()}
    touched, grafted = set(), []
    moved = collections.defaultdict(list)
    for fs, D, name, hk in S.gap_moved:
        moved[hk].append((D, name))

    def touch(old, D):
        """A folder about to get its first line here: what we remember of its own time is from before the stop."""
        if D not in touched:
            touched.add(D)
            d, od = S.dirs.get(D), old["dirs"].get(D)
            if d is not None and od is not None and len(d) > 3 and len(od) > 3 and od[3] is not None:
                d[3] = od[3]
    try:
        for fs in S.fss:
            old = fs.old
            if old is None:
                continue
            carried = carry_covered(fs, old)
            if carried:
                S.stats["covered_carried"] += carried
                log("%d names under folders a mount covers on %s kept as they were (not looked at, not gone)"
                    % (carried, fs.mnt))
            cand = [(D, name, hk) for (D, name), hk in old["names"].items() if S.names.get((D, name)) != hk]
            # folders that are gone go back into the map first (from the top down), so every path under them can
            # still be spelled; a folder that is still there but was not looked at takes everything under it out
            gone, left = [], cand
            while True:
                later, grew = [], False
                for D, name, hk in left:
                    od = old["dirs"].get(D)
                    if D not in S.dirs:
                        later.append((D, name, hk))
                        continue
                    if od is None or not od[2] or not S.dirs[D][2] or not really_gone(fs, D, name, hk):
                        continue
                    gone.append((D, name, hk))
                    if hk in old["dirs"] and hk not in S.dirs:
                        S.dirs[hk] = list(old["dirs"][hk])
                        grafted.append(hk)
                        grew = True
                if not grew or not later:
                    break
                left = later
                S.pcache.clear()
            S.pcache.clear()
            rest = []
            for D, name, hk in gone:
                new = moved.get(hk)
                if new and hk in S.files and (hk not in old["dirs"] or hk not in grafted):
                    D2, N2 = new.pop(0)
                    p2 = pjoin(D2, N2)
                    if p2 is not None and (fs.mnt, hk[1:].hex(), p2) not in done["moved"]:
                        touch(old, D)
                        touch(old, D2)
                        on_rename(fs, (D, name), (D2, N2), hk, None)
                    continue
                rest.append((D, name, hk))
            for D, name, hk in rest:
                if hk in old["dirs"]:
                    continue
                path, hx = pjoin(D, name), hk[1:].hex()
                if path is None or (fs.mnt, hx, path) in done["gone"]:
                    continue
                if hk not in S.files:               # the file itself is gone, not only this name: what we held for it
                    for tag in ("files", "xat", "sym", "rdev"):
                        v = old[tag].get(hk)
                        if v is not None:
                            getattr(S, tag)[hk] = v
                    rec, sh, ts = old["small"].get(hk), old["shadow"].get(hk), old["tsig"].get(hk)
                    try:
                        if rec is not None and int(rec[0][1:].split(".")[0]) in old["packs"]:
                            S.small[hk] = tuple(rec)
                    except (ValueError, IndexError):
                        pass
                    if sh is not None:
                        try:
                            if not pic_vouched(os.stat(shd_name(hx), dir_fd=fs.sfd, follow_symlinks=False)):
                                S.novouch.add(hk)
                            S.shadow[hk] = tuple(sh)
                        except OSError:
                            pass
                    if ts is not None:
                        S.tsig[hk] = tuple(ts)
                    if hk in old["wopen"]:
                        S.stale.add(hk)             # being written when we stopped: the copy is from before that
                heir = S.names.get((D, name))       # something new has the name now: it keeps it
                S.names[(D, name)] = hk
                touch(old, D)
                name_gone(fs, D, name, hk, None)
                if heir is not None and heir != hk:
                    S.names[(D, name)] = heir
            dirs = [g for g in rest if g[2] in old["dirs"]]
            dirs.sort(key=lambda g: -(dir_path(g[2]) or "").count("/"))
            for D, name, hk in dirs:
                path = pjoin(D, name)
                if path is None or hk not in S.dirs or (fs.mnt, hk[1:].hex(), path) in done["gone"]:
                    continue
                heir = S.names.get((D, name))
                S.names[(D, name)] = hk
                if old["files"].get(hk) is not None:
                    S.files[hk] = old["files"][hk]
                if old["xat"].get(hk):
                    S.xat[hk] = old["xat"][hk]
                touch(old, D)
                name_gone(fs, D, name, hk, None)
                if heir is not None and heir != hk:
                    S.names[(D, name)] = heir
        for hk in grafted:                          # anything put back into the map only to spell a path
            if hk in S.dirs:
                fd = opath(next(f for f in S.fss if f.tag == hk[:1]), hk)
                if fd is None:
                    S.dirs.pop(hk, None)
                else:
                    os.close(fd)
        S.pcache.clear()
        for fs, path, hk in S.gap_changed:          # the holder is the old content: this writes the change down
            if hk in S.files:
                settle(fs, path, hk, None, closing=False)
        gap_nobefore_lines()                        # changed, and nothing of the old content held: said so
        want = {}
        for fs in S.fss:                            # rights, owner, extra attributes
            old = fs.old
            if old is None:
                continue
            for hk, om in old["files"].items():
                cm = S.files.get(hk)
                if cm is None:
                    continue
                ox, cx = old["xat"].get(hk) or None, S.xat.get(hk) or None
                if tuple(om) == tuple(cm) and ox == cx:
                    continue
                want[hk] = (fs, om, ox)
        # A name for each of those (restart-peak F2): looked up for them alone, not a second map of every name on
        # the disk.  The passes above leave every such file's names as they found them (a gone name is put back
        # only for its own line and taken out again; a move's new name was already there), so these are the
        # names the old map built at the top would have given, bar which of a hard link's names comes first.
        where = {}
        if want:
            for key, h in S.names.items():
                if h in want and h not in where:
                    where[h] = key
        for hk, (fs, om, ox) in want.items():
            if hk in S.dirs:
                if not S.dirs[hk][2]:
                    continue
                D, name = hk, "."
            else:
                key = where.get(hk)
                pd = S.dirs.get(key[0]) if key else None
                if pd is None or not pd[2]:
                    continue
                D, name = key
            S.files[hk] = tuple(om)
            if ox:
                S.xat[hk] = ox
            else:
                S.xat.pop(hk, None)
            on_attrib(fs, D, name, hk, None)
        del want, where
        seen = set()
        extra = [(fs, D, name, hk) for fs, D, name, hk in S.gap_moved
                 if (D, name) in moved.get(hk, ()) and hk not in S.dirs]
        for fs, D, name, hk in S.gap_new + extra:   # new things, in the order the look met them: parents first
            old = fs.old
            if old is None or S.names.get((D, name)) != hk or D not in S.dirs or old["names"].get((D, name)) == hk:
                continue
            if (fs.mnt, hk[1:].hex()) in done["made"]:
                continue
            S.names.pop((D, name), None)
            if hk not in seen and hk not in old["files"]:
                S.files.pop(hk, None)
            seen.add(hk)
            touch(old, D)
            on_create(fs, D, name, hk, None)
    finally:
        S.gapclamp, S.nofloor = None, was
        S.novouch.clear()
        for fs in S.fss:
            fs.old = None
        S.gap_new, S.gap_moved, S.gap_changed, S.gap_nobefore = [], [], [], []
        S.oldstate = S.old_done = None
    return S.seq - n0


FOREIGN_NOW = "a separate volume inside this disk (a btrfs subvolume): nothing in it is kept yet"
FOREIGN_GONE = "it was a separate volume inside the disk (a btrfs subvolume); those are not kept yet, so nothing in it was kept"


def foreign_note(fs, child, st):
    """A folder inside a watched disk that is a volume of its own and is not mounted by itself: nothing in it is
    watched (its files answer to another device number, and a second name cannot cross into it).  Remembered so
    that status says so and so that its removal is written down with the real reason."""
    if fs.type != "btrfs" or not stat.S_ISDIR(st.st_mode) or child in S.foreign or len(S.foreign) >= 500:
        return
    if any(m[0] == child for m in list_mounts()):
        return                                       # mounted by itself: it is its own line in the disk list
    S.foreign[child] = True


def mi_path(b):
    """A mount point as /proc/self/mountinfo writes it (space, tab, newline and backslash as \\ooo) -> the path."""
    out, i, n = bytearray(), 0, len(b)
    while i < n:
        if b[i] == 92 and i + 4 <= n and all(48 <= c <= 55 for c in b[i + 1:i + 4]):
            out.append(int(b[i + 1:i + 4], 8))
            i += 4
        else:
            out.append(b[i])
            i += 1
    return os.fsdecode(bytes(out))


def mounts_under(top):
    """Every mount point strictly inside top, as this process sees them.  The first look does not go into any of
    them.  A different disk mounted there is passed over by its device number anyway; the same disk mounted again
    is not (a bind mount of / at /mnt/rootview, a chroot's, a container's or a backup tool's view, the same
    partition mounted twice): it has the same device number, so the walk went through every file a second time
    under the other name, wrote the second name over the folder's real place (the bind of / made the top folder a
    child of /mnt, so dir_path went round in a circle), and walked folders the rules leave alone because their
    second names match no rule (saveoff gate, 1 Dec: 255,932 files walked for 126,046, 1.6 GB, the OOM killer)."""
    pre = top.rstrip("/") + "/"
    out = set()
    try:
        with open("/proc/self/mountinfo", "rb") as f:
            for line in f:
                a = line.split()
                if len(a) > 4:
                    p = mi_path(a[4])
                    if p.startswith(pre):
                        out.add(p)
    except OSError:
        pass
    return out


# ------------------------------------------------------------------ first look at a folder tree
def scan_dir(fs, top, top_hk):
    """Learn every name under top and give every file a holder. Writes nothing in the diary: this is the baseline."""
    stack = [(top, top_hk)]
    small_max, cmax = SMALL, CFG["small_file_bytes"]
    n = 0
    gap = S.gap_from if S.scanning else None
    old = fs.old if S.scanning else None
    mpts = mounts_under(top)
    dseen = {top_hk}              # a folder has one name: the same folder again in one walk is a second view of it
    covered = None                # mount point -> the folder it covers (X.covered_dirs), read once, when first needed
    while stack:
        path, dhk = stack.pop()
        keep_here = S.dirs[dhk][2]
        nl = nolink(path + "/")
        try:
            it = X.scandir_ro(path)        # the folder's access time is left alone (noatime gate's should-fix)
        except OSError:
            continue
        with it as ents:
            for ent in ents:
                child = os.path.join(path, ent.name)
                try:
                    st = ent.stat(follow_symlinks=False)
                    if st.st_dev != fs.dev:
                        foreign_note(fs, child, st)
                        continue                       # something else is mounted here, or a volume of its own
                    under = None
                    if child in mpts:
                        # The same disk mounted here again: its files are walked once, under their real names
                        # (mounts_under), and the walk does not go in.  The mount point is still a real folder of
                        # its parent (an rm -r of the parent after an umount must be undoable), but its path and
                        # its handle both lead to the mount's top, so the folder underneath is read in a namespace
                        # of a helper process with the mounts taken off (X.covered_dirs).  Where that cannot be done,
                        # its name is not learned (counted), rather than learned under the mount's top.
                        S.stats["mounts_skipped"] += 1
                        if covered is None:
                            covered = X.covered_dirs(mpts, FRIENDS)       # its opens are answered at once
                        under = covered.get(child)
                        if under is None:
                            S.stats["mount_points_unlearned"] += 1
                            continue
                        hk, st = fs.tag + under[0], under[1]
                    else:
                        hk = fs.tag + X.handle_of(path=child)
                except OSError:
                    continue
                m = st.st_mode
                if gap is not None and old is None and keep_here and st.st_ctime > gap and child not in S.file_ex and child not in S.nopic \
                        and (not stat.S_ISDIR(m) or policy(child)):
                    S.gap_paths.append((child, st.st_uid))
                if stat.S_ISDIR(m):
                    if hk in dseen:
                        S.stats["dir_seen_twice"] += 1
                        continue                       # a second view mountinfo did not show (another namespace's)
                    dseen.add(hk)
                    keep = policy(child)
                    if not keep and not leads_to_keep(child):
                        continue
                    S.names[(dhk, ent.name)] = hk
                    S.dirs[hk] = [dhk, ent.name, keep, st.st_mtime_ns]
                    S.files[hk] = meta_of(st)
                    if old is not None and keep_here:
                        gap_seen(fs, old, dhk, ent.name, hk)
                    if under is not None:
                        S.covered.add(hk)              # gap_pass: what was under it is not looked at, not gone
                        if keep and under[2]:
                            S.xat[hk] = {a: base64.b64encode(v).decode() for a, v in under[2].items()}
                        continue                       # a mount point: its name is learned, the walk does not go in
                    if keep:
                        try:
                            xs = os.listxattr(child, follow_symlinks=False)
                            if xs:
                                S.xat[hk] = {a: base64.b64encode(os.getxattr(child, a, follow_symlinks=False)).decode() for a in xs}
                        except OSError:
                            pass
                    stack.append((child, hk))
                    continue
                if not keep_here or child in S.file_ex:
                    continue
                S.names[(dhk, ent.name)] = hk
                known = hk in S.files
                S.files[hk] = meta_of(st)
                n += 1
                if old is not None:
                    gap_seen(fs, old, dhk, ent.name, hk)
                if stat.S_ISLNK(m):
                    try:
                        S.sym[hk] = (os.readlink(child), st.st_mtime_ns)
                    except OSError:
                        pass
                    continue
                if not stat.S_ISREG(m):
                    S.rdev[hk] = st.st_rdev
                    continue
                if known:
                    continue                           # a second name of a file we already hold
                try:
                    xs = os.listxattr(child, follow_symlinks=False)
                    if xs:
                        S.xat[hk] = {a: base64.b64encode(os.getxattr(child, a, follow_symlinks=False)).decode() for a in xs}
                except OSError:
                    pass
                if old is not None and adopt(fs, old, hk, st, child, gap):
                    continue
                try:
                    if st.st_size <= small_max:
                        fd = X.open_ro(child, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                        try:
                            data = os.pread(fd, small_max + 1, 0)
                        finally:
                            os.close(fd)
                        if len(data) <= small_max:
                            S.small[hk] = (fs.pack_put(data), len(data), st.st_mtime_ns, st.st_ctime_ns)
                    else:
                        hx = hk[1:].hex()
                        linked = False
                        if not nl and not fs.cow and child not in S.swapnow:
                            try:
                                os.link(child, cur_name(hx), dst_dir_fd=fs.sfd, follow_symlinks=False)
                                S.stats["trackers"] += 1
                                linked = True
                            except FileExistsError:
                                linked = True
                            except OSError:
                                pass
                        if linked:
                            S.tsig[hk] = (st.st_size, st.st_mtime_ns)
                            lease_want(fs, hk, child)
                            if fs.cow and hk not in S.shadow:
                                # where a separate picture costs no room, take one now: a second name alone
                                # does not survive the file being emptied by path (no open, so no warning)
                                fd = X.open_ro(child, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                                try:
                                    make_shadow(fs, hk, fd, os.fstat(fd), path=child)
                                finally:
                                    os.close(fd)
                        else:
                            fd = X.open_ro(child, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                            try:
                                make_shadow(fs, hk, fd, os.fstat(fd), path=child)
                            finally:
                                os.close(fd)
                except OSError:
                    S.stats["scan_errors"] += 1
    S.stats["scanned"] += n
    return n


def list_mounts():
    out = []
    try:
        with open("/proc/self/mountinfo") as f:
            for line in f:
                a = line.split()
                try:
                    i = a.index("-")
                except ValueError:
                    continue
                mnt = a[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
                out.append((mnt, a[i + 1], a[3], "rw" in a[5].split(",")))
    except OSError:
        pass
    return out


def mount_source(mnt):
    """What the mount table names as the device of the mount at this folder (the one on top, if several)."""
    src = ""
    try:
        with open("/proc/self/mountinfo") as f:
            for line in f:
                a = line.split()
                try:
                    i = a.index("-")
                    if a[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\") == mnt:
                        src = a[i + 2]
                except (ValueError, IndexError):
                    continue
    except OSError:
        pass
    return src


def fstab_lists(mnt):
    """Does /etc/fstab name this folder as a disk the computer mounts by itself at start-up?  Not when its line
    says noauto (mounted by hand), user or users (anybody may mount and unmount it) or x-systemd.automount
    (mounted when first used, unmounted again when idle): those are disks meant to come and go."""
    try:
        with open("/etc/fstab", encoding="utf-8", errors="replace") as f:
            for line in f:
                a = line.split()
                if len(a) < 4 or a[0].startswith("#"):
                    continue
                at = a[1].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
                if not at.startswith("/") or os.path.normpath(at) != mnt:
                    continue
                opts = {o.split("=", 1)[0] for o in a[3].split(",")}
                return not (opts & {"noauto", "user", "users", "x-systemd.automount"})
    except OSError:
        pass
    return False


def whole_disks(rdev, depth=0):
    """The whole disks under a device number, as folders in /sys: from a partition to its disk, and through
    layers put on top of disks (encryption, LVM, RAID) down to what they sit on."""
    out = set()
    p = os.path.realpath("/sys/dev/block/%d:%d" % (os.major(rdev), os.minor(rdev)))
    if not os.path.isdir(p) or depth > 8:
        return out
    if os.path.exists(p + "/partition"):
        p = os.path.dirname(p)
    try:
        under = os.listdir(p + "/slaves")
    except OSError:
        under = []
    for s in under:
        try:
            with open("%s/slaves/%s/dev" % (p, s)) as f:
                ma, mi = f.read().strip().split(":")
            out |= whole_disks(os.makedev(int(ma), int(mi)), depth + 1)
        except (OSError, ValueError):
            pass
    if not under:
        out.add(p)
    return out


def disks_of(mnt):
    """The whole disks a mounted folder lives on (empty when that cannot be worked out)."""
    for dev in (mount_source(mnt), mnt):
        try:
            st = os.stat(dev)
        except OSError:
            continue
        d = whole_disks(st.st_rdev if stat.S_ISBLK(st.st_mode) else st.st_dev)
        if d:
            return d
    return set()


def comes_out(p):
    """Can this whole disk (a folder in /sys) be taken out while the computer runs?  It says so itself (its
    removable flag), or it hangs on a USB port, or it is an SD card."""
    try:
        with open(p + "/removable") as f:
            if f.read().strip() == "1":
                return True
    except OSError:
        pass
    parts = p.split("/")
    if any(x.startswith("usb") and x[3:].isdigit() for x in parts):
        return True
    if "mmc_host" in parts:
        try:
            with open(p + "/device/type") as f:
                return f.read().strip() == "SD"
        except OSError:
            pass
    return False


CAN_COME_OUT = ("a disk that can be taken out (USB, a card): not kept unless you ask, so that it unmounts and "
                "ejects as it always does")
NOT_FSTAB = ("not a disk this computer mounts by itself at start-up (/etc/fstab does not list it, or lists it as "
             "mounted by hand): not kept unless you ask, so that it unmounts as it always does")
LEFT_ALONE = "you told ScriptKitty to let go of this disk"
TOO_MANY = "ScriptKitty has set up 250 disks since it started and cannot take another until it is restarted"


def disk_default(mnt):
    """Is a disk other than the system's watched without being asked?  -> (yes or no, why not in words).
    Yes for a disk that stays: /etc/fstab mounts it at start-up and it cannot be taken out.  A watched disk is
    held (umount answers "target is busy"), and a disk somebody will unmount or pull must not be held behind
    their back: so everything else waits for `sk watch`."""
    mine = disks_of(mnt)
    if mine and not (mine & disks_of("/")) and any(comes_out(p) for p in mine):
        return False, CAN_COME_OUT
    if not fstab_lists(mnt):
        return False, NOT_FSTAB
    return True, None


def open_on(dev, pid="self"):
    """What a process (this one, by default) has open on the disk with this device number: where each such
    descriptor leads."""
    out = []
    try:
        names = os.listdir("/proc/%s/fd" % pid)
    except OSError:
        return out
    for n in names:
        try:
            if os.stat("/proc/%s/fd/%s" % (pid, n)).st_dev != dev:
                continue
        except OSError:
            continue
        try:
            out.append(os.readlink("/proc/%s/fd/%s" % (pid, n)))
        except OSError:
            out.append("?")
    return out


def write_probe():
    try:
        with open(RUN_DIR + "/probe.tmp", "w") as f:
            f.write("\n".join(fs.mnt for fs in S.fss))
        os.rename(RUN_DIR + "/probe.tmp", RUN_DIR + "/probe")
    except OSError:
        pass


def let_go_disk(fs, why):
    """Stop watching one disk and let go of everything held on it.  Main loop only.
    When this answers with "held" empty, nothing of ScriptKitty's is open on the disk and no mount of its own
    is on it: an ordinary umount works again, and waits for the person's last writes exactly as it does without
    ScriptKitty.  What was kept stays in the disk's own store; the diary names a disk by its folder, so those
    copies are found again when the disk is watched again."""
    t0 = time.time()
    fs.gone = True
    S.fss = [f for f in S.fss if f is not fs]
    S.by_dev.pop(fs.dev, None)
    S.by_fsid.pop(fs.fsid, None)
    # By descriptor, never by the folder's path: when the mount is already gone the path leads to another disk.
    for fan, mask in ((PERM_FD, X.FAN_OPEN_PERM | X.FAN_ONDIR),
                      (NOTIFY_FD, X.FAN_CREATE | X.FAN_DELETE | X.FAN_RENAME | X.FAN_CLOSE_WRITE | X.FAN_ATTRIB | X.FAN_ONDIR),
                      (MOD_FD, X.FAN_MODIFY)):
        try:
            X.fanotify_mark(fan, X.FAN_MARK_REMOVE | X.FAN_MARK_FILESYSTEM, mask, None, dirfd=fs.mfd)
        except OSError as e:
            log("could not take a watch off %s: %s" % (fs.mnt, e))
    for hid, h in list(S.held.items()):            # opens waiting for room on it: nothing waits any more
        if h["_"][2] is fs and S.held.pop(hid, None) is not None:
            S.hold_since.pop((h["_"][1], h["_"][3]), None)
            answer(h["_"][0])
            fin()
    tag, forgot = fs.tag, 0

    def its(k):
        if isinstance(k, tuple) and k:
            k = k[0]
        return isinstance(k, bytes) and len(k) > 1 and k[:1] == tag

    for name, m in list(vars(S).items()):
        if name in ("by_dev", "by_fsid") or not isinstance(m, (dict, set)):
            continue
        for k in [k for k in list(m) if its(k)]:
            if isinstance(m, set):
                m.discard(k)
            else:
                m.pop(k, None)
            forgot += 1
    pre = fs.mnt.rstrip("/") + "/"
    for p in [p for p in list(S.foreign) if p.startswith(pre)]:
        S.foreign.pop(p, None)
    for p in [p for p in list(S.nopic) if p.startswith(pre)]:
        S.nopic.discard(p)
    with fs.pack_lock:
        for pfd in (fs.pack_fd, getattr(fs, "pack_old", None)):
            if pfd is not None:
                try:
                    os.close(pfd)
                except OSError:
                    pass
        fs.pack_n, fs.pack_fd, fs.pack_old = None, None, None
    try:
        n = 0
        while os.path.ismount(fs.sp) and n < 8:    # our cover over the store folder is a mount on this disk too
            X.umount(fs.sp, fd=fs.sfd)             # only a cover of ours over the store folder held open
            n += 1
    except OSError as e:
        log("could not take the cover off the store on %s: %s" % (fs.mnt, e))
    t1 = time.time()
    try:
        X.syncfs(fs.mfd)                           # our own last writes; the person's own are umount's to wait for
    except OSError:
        pass
    t2 = time.time()
    # The numbers of the two folder descriptors stay taken (now naming /dev/null), so a thread that still has
    # one in hand gets an error and can never write into some other file that was given the same number.
    for fd in (fs.mfd, fs.sfd):
        try:
            os.dup2(NULLFD, fd, inheritable=False)
        except OSError:
            pass
    build_policy()
    write_probe()
    # The helper process that opens a folder on every watched disk twice a second reads that list afresh each
    # round: after this pause it no longer opens anything here.
    time.sleep(0.7)
    end, held, closed = time.time() + 20, [], 0
    while True:
        with GLOCK:                                # folder listings we were making wait: let them through
            mine = [w for w in GATE if _dev_of(w[1]) == fs.dev]
            if mine:
                GATE[:] = [w for w in GATE if w not in mine]
        for w in mine:
            answer(w[1])
        with LLOCK:                                # in the loop: the lease thread may have been in the middle of one
            leases = [(hk, fd) for hk, fd in LEASE.items() if hk[:1] == tag]
            for hk, fd in leases:
                LEASE.pop(hk, None)
                LEASE_FD.pop(fd, None)
        for hk, fd in leases:
            try:
                os.close(fd)
            except OSError:
                pass
        closed += len(leases)
        held = open_on(fs.dev)
        for pid in list(FRIENDS):
            held += open_on(fs.dev, pid)
        if not held or time.time() > end:
            break
        time.sleep(0.05)                           # a copy for a program's open is still running: it ends by itself
    covered = os.path.ismount(fs.sp)
    t3 = time.time()
    journal("unwatch", fs.mnt, None, why=why)
    log("let go of %s (%s) in %.2f s (%.2f s of that writing what was not yet on the disk; %d open files closed, "
        "%d things forgotten)%s"
        % (fs.mnt, why, t3 - t0, t2 - t1, closed + 2, forgot,
           "" if not held and not covered else "; STILL HELD: %s%s" % (", ".join(held[:8]), " and the cover mount" if covered else "")))
    return {"mnt": fs.mnt, "seconds": round(t3 - t0, 2), "held": held[:20], "covered": covered}


def _dev_of(fd):
    try:
        return os.fstat(fd).st_dev
    except OSError:
        return None


def mount_row(mnt):
    """The mount table's line for this folder (the one on top, if several): (folder, kind, root, writable)."""
    row = None
    for r in list_mounts():
        if r[0] == mnt:
            row = r
    return row


def mount_holding(path):
    """The folder of the mount a path lies in."""
    best = "/"
    for mnt, _t, _root, _rw in list_mounts():
        if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
            best = mnt
    return best


def cannot_watch(mnt):
    """Why the disk mounted at this folder cannot be watched at all, or None."""
    row = mount_row(mnt)
    if row is None:
        at = mount_holding(mnt)
        if any(f.mnt == at for f in S.fss):
            return "%s is not the top folder of a disk. It is on the disk at %s, which ScriptKitty keeps" % (mnt, at)
        return ("%s is not the top folder of a disk. It is on the disk at %s. To include that disk: sudo sk keep %s"
                % (mnt, at, shlex.quote(at)))
    _m, typ, root, rw = row
    if typ in ("tmpfs", "ramfs"):
        return "%s is a memory disk (%s), and only ext4, xfs and btrfs disks can be kept" % (mnt, typ)
    if typ in ("vfat", "msdos", "exfat"):
        return "%s is a FAT disk (the kind a USB stick has), and only ext4, xfs and btrfs disks can be kept" % mnt
    if typ not in CFG["fs_types"]:
        return "%s is a kind of disk (%s) that cannot be kept; only ext4, xfs and btrfs disks can" % (mnt, typ)
    if not rw:
        return "%s is mounted read-only: nothing can change on it, so there is nothing to keep" % mnt
    if (root != "/" and typ != "btrfs") or "/.scriptkitty" in mnt or "/docker/" in mnt:
        return "%s is a folder of another disk shown a second time, not a disk of its own" % mnt
    if not policy(mnt):
        return "%s is left out by a setting. sudo sk protect %s takes that back" % (mnt, shlex.quote(mnt))
    if foreign_store(mnt):
        return ("%s carries another computer's ScriptKitty folder, with the copies that computer kept, and ScriptKitty "
                "here leaves that folder alone. If nobody needs those copies any more, delete %s as the "
                "administrator and run this again" % (mnt, os.path.join(mnt, ".scriptkitty")))
    if len(S.all_fs) >= 250:
        return TOO_MANY
    return None


def caught_up(seconds):
    """Wait until everything that already happened is written down. -> False when that did not come in time."""
    end = time.time() + seconds
    while time.time() < end:
        r = ctl("flush", timeout=max(0.1, end - time.time()))
        if r is True and busy() <= len(S.held) and X.queued_bytes(NOTIFY_FD) == 0 and X.queued_bytes(MOD_FD) == 0:
            return True
        time.sleep(0.02)
    return False


def cannot_keep(path):
    """Why nothing in this folder can be kept (it is not on a disk we watch), or None when it can.
    `sk protect` asks this before it answers, so it never says yes for a place whose files would not come back
    (exam/REVIEW.md R29: a memory disk and a FAT disk were answered "Now protecting")."""
    try:
        dev = os.stat(path).st_dev
    except OSError:
        return "it could not be looked at"
    if dev in S.by_dev:
        return None
    best, typ = "", ""
    for mnt, t, _root, _rw in list_mounts():
        if (mnt == "/" or path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) >= len(best):
            best, typ = mnt, t
    if typ in ("tmpfs", "ramfs"):
        return "it is on a memory disk (%s), and only ext4, xfs and btrfs disks can be kept" % typ
    if typ == "btrfs":
        return "it is a separate volume inside its disk (a btrfs subvolume), and those are not kept yet"
    if typ in CFG["fs_types"]:
        if any(x.get("kind") == "unwatched" and x.get("path") == best for x in S.other):
            return ("it is on a disk ScriptKitty is not keeping (%s). To include that disk: sudo sk keep %s"
                    % (best, shlex.quote(best)))
        return ("it is on a disk that is not being kept (a read-only disk, or a folder of another disk shown "
                "a second time)")
    if typ in ("vfat", "msdos", "exfat"):
        return "it is on a FAT disk (the kind a USB stick has), and only ext4, xfs and btrfs disks can be kept"
    return "it is on a kind of disk (%s) that cannot be kept; only ext4, xfs and btrfs disks can" % (typ or "unknown")


ESP_TYPES = ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef")


def boot_part(mnt):
    """Is this the computer's own start-up partition?  By where it sits (/boot, /efi, anything under them), or
    by what the partition table calls it (an EFI system partition mounted somewhere else)."""
    if mnt in ("/boot", "/efi") or mnt.startswith(("/boot/", "/efi/")):
        return True
    try:
        d = os.stat(mnt).st_dev
        with open("/run/udev/data/b%d:%d" % (os.major(d), os.minor(d)), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("E:ID_PART_ENTRY_TYPE="):
                    return line.split("=", 1)[1].strip().lower() in ESP_TYPES
    except (OSError, ValueError):
        pass
    return False


def sync_mounts():
    """Start watching the disks that are to be watched: the system's, every other disk that stays (see
    disk_default), and each one somebody asked for with `sk watch`.  The rest are named under what is not kept,
    each with the command that starts watching it.  Main loop only."""
    added = []
    for fs in list(S.fss[1:]):
        # A watched disk whose mount is gone all the same (umount -l, a forced unmount, the disk pulled): what we
        # hold of it would keep its device in use for good.  Let go of it.
        try:
            here = os.stat(fs.mnt).st_dev == fs.dev
        except OSError:
            here = False
        if not here:
            let_go_disk(fs, "its mount went away")
    S.other = []
    for mnt, typ, root, rw in sorted(list_mounts(), key=lambda m: len(m[0])):
        if typ in UNSUPPORTED and not mnt.startswith(("/proc", "/sys", "/dev", "/run")):
            if boot_part(mnt):
                # marked apart: the machine starts from it and system updates write it; nobody keeps work there
                S.other.append({"path": mnt, "kind": "boot",
                                "why": "the computer's own start-up partition: nothing on it is kept "
                                       "(this kind of disk, %s, cannot be)" % typ})
            else:
                S.other.append({"path": mnt, "why": "this kind of disk (%s) is not supported yet" % typ})
        elif typ in ("tmpfs", "ramfs") and mnt in ("/tmp", "/dev/shm", "/run"):
            # the system's own memory disks at their standard places (/run stands for everything under it too):
            # named under what is left out, and marked apart so that nobody takes them for a disk gone unwatched
            S.other.append({"path": mnt, "kind": "memory",
                            "why": "the system's own memory disk: nothing in it is kept, and a restart empties it"})
        elif (typ in ("tmpfs", "ramfs") and not mnt.startswith(("/proc", "/sys", "/dev", "/run"))
              and "/.scriptkitty" not in mnt and "/docker/" not in mnt):
            # (not our own store folders, which we cover with a memory disk ourselves; not docker's own)
            S.other.append({"path": mnt, "kind": "volume",
                            "why": "a memory disk inside a kept place: nothing in it is kept, and a restart empties it"})
        if typ not in CFG["fs_types"] or not rw or (root != "/" and typ != "btrfs"):
            continue
        if "/.scriptkitty" in mnt or "/docker/" in mnt:
            continue
        try:
            dev = os.stat(mnt).st_dev
        except OSError:
            continue
        if dev in S.by_dev:
            continue
        if S.fss and not policy(mnt):
            continue
        if S.fss and foreign_store(mnt):
            drop_cover(mnt)
            S.other.append({"path": mnt, "kind": "unwatched", "why": foreign_why(mnt)})
            continue
        if S.fss:
            choice = CFG["disks"].get(mnt)
            ok, why = ((True, None) if choice == "watch" else (False, LEFT_ALONE) if choice == "leave"
                       else disk_default(mnt))
            if ok and len(S.all_fs) >= 250:
                ok, why = False, TOO_MANY
            if not ok:
                drop_cover(mnt)
                S.other.append({"path": mnt, "kind": "unwatched", "why": why,
                                "cmd": "sudo sk keep " + shlex.quote(mnt)})
                continue
        try:
            fs = FS(len(S.all_fs), mnt, typ)
        except OSError as e:
            log("could not set up", mnt, e)
            S.other.append({"path": mnt, "kind": "unwatched", "why": "ScriptKitty could not set it up (%s)" % e.strerror})
            continue
        S.all_fs.append(fs)
        S.fss.append(fs)
        if S.noroom is not None:
            S.nr_stale = True                  # its files that go through unkept are in the diary: read them in
        if fs.idx == 0:
            open_diary(fs)
        build_policy()
        if S.scanning and S.oldstate is not None:
            try:
                fs.old = old_for(fs)
            except Exception:
                log("could not read what was remembered about %s:" % mnt, traceback.format_exc())
        if S.jfd >= 0:
            tidy_store(fs, mnt)
        S.by_dev[fs.dev] = fs
        S.by_fsid[fs.fsid] = fs
        X.fanotify_mark(PERM_FD, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM, X.FAN_OPEN_PERM | X.FAN_ONDIR, mnt)
        X.fanotify_mark(NOTIFY_FD, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM,
                        X.FAN_CREATE | X.FAN_DELETE | X.FAN_RENAME | X.FAN_CLOSE_WRITE | X.FAN_ATTRIB | X.FAN_ONDIR, mnt)
        X.fanotify_mark(MOD_FD, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM, X.FAN_MODIFY, mnt)
        rh = fs.tag + X.handle_of(path=mnt)
        S.dirs[rh] = [None, mnt, policy(mnt), os.stat(mnt).st_mtime_ns]
        S.files[rh] = meta_of(os.stat(mnt))
        t0 = time.time()
        n = scan_dir(fs, mnt, rh)
        if fs.cow:
            untrack(fs)
        log("watching %s (%s, free clones: %s, store hidden: %s): %d files in %.1f s"
            % (mnt, typ, "yes" if fs.cow else "no", fs.hidden, n, time.time() - t0))
        added.append(mnt)
        if not S.scanning and CFG["disks"].get(mnt) == "watch":
            # A disk somebody asked for, taken up while running (sk watch, or it was plugged in again): a go-back
            # to before this moment says what it cannot know of this disk.  Not for a disk of the computer's own
            # that /etc/fstab happened to mount a little after the service started.
            journal("watch", mnt, None)
    write_probe()
    return added


def merge_stopped_unwatch():
    """`sudo sk unwatch DISK`, run while the service was stopped, left the disk's folder in a note (the sk command
    cannot reach the settings then: they are in the store, under its cover).  Remember each one the way the
    running service would have."""
    try:
        fd = os.open(STOPPED_UNWATCH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return
    try:
        s = os.fstat(fd)
        lines = os.read(fd, 1 << 20).decode("utf-8", "replace").splitlines() if (
            stat.S_ISREG(s.st_mode) and s.st_uid == 0) else []
    except OSError:
        lines = []
    finally:
        os.close(fd)
    for line in lines:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if not isinstance(m, str) or not m.startswith("/") or m == "/":
            continue
        if disk_default(m)[0]:
            CFG["disks"][m] = "leave"
        else:
            CFG["disks"].pop(m, None)
    try:
        save_settings()
        os.unlink(STOPPED_UNWATCH)
    except OSError as e:
        log("could not remember the disks let go of while stopped:", e)


def open_diary(fs):
    try:
        with open(fs.root + "/settings.json") as f:
            d = json.load(f)
        for k in ("keep_hours", "db_hold_max_mb"):
            if k in d:
                CFG[k] = d[k]
        for k in ("protect", "exclude"):
            for p in d.get(k, []):
                if p not in CFG[k]:
                    CFG[k].append(p)
        if isinstance(d.get("disks"), dict):       # what the person said about single disks: sk watch, sk unwatch
            CFG["disks"].update({str(k): v for k, v in d["disks"].items() if v in ("watch", "leave")})
    except (OSError, ValueError):
        pass
    merge_stopped_unwatch()
    S.jfd = os.open("journal.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600, dir_fd=fs.sfd)
    try:
        # The last run may have stopped part way through a line (power cut, kill, a full disk): the diary then ends
        # in half a line, and the first line this start writes (the cut close below, say) would be glued onto it, so
        # neither could be read (gate R-A, 27 Nov).  A newline first; journal() writes it before the next line.
        st = os.fstat(S.jfd)
        if st.st_size:
            rfd = os.open("journal.jsonl", os.O_RDONLY, dir_fd=fs.sfd)
            try:
                S.jtorn = S.jtorn or os.pread(rfd, 1, st.st_size - 1) != b"\n"
            finally:
                os.close(rfd)
    except OSError:
        S.jtorn = True                         # not known how the diary ends: a newline costs one empty line
    ents = JournalPass()                       # gone through, never held whole (finding 7: a restart over a big diary)
    lastline = 0.0
    opened = {}                                # fold-open lines with no close yet (gate R1): bounded by open folds
    for e in ents:
        S.seq = max(S.seq, e["n"])
        lastline = e.get("t") or 0.0
        if e.get("fs"):
            pack_v_note(e["fs"], [x for k, x in e.items() if k not in PACK_V_SKIP])
        if e.get("re"):
            S.lin[(e.get("fs"), e["h"])] = e["re"]
        if e["op"] == "undo":
            S.undone.update(e.get("groups") or [])
            S.undone.difference_update(e.get("redo") or [])
            S.undo_id = max(S.undo_id, e.get("id") or 0)
        if e.get("u"):
            # a go-back stopped before its own undo line: the next one gets a new number, not the stopped one's
            S.undo_id = max(S.undo_id, e["u"])
        if e["op"] == "gap" and e.get("kind") == "fold-open":
            opened[e["n"]] = e
        elif e["op"] == "gap" and e.get("kind") == "fold":
            opened.pop(e.get("open"), None)
            S.lessgaps.append({"kind": "fold", "path": e.get("path"), "from": e.get("frm"), "to": e.get("to"),
                               "count": e.get("count")})
        elif e["op"] == "gap" and e.get("kind") == "missed":
            S.missgaps.append({"path": e.get("path"), "fs": e.get("fs"), "from": e.get("frm"), "to": e.get("to"),
                               "count": e.get("count")})
        elif e["op"] == "gap":
            S.gaps.append([e.get("frm"), e.get("to")])
    S.dlast, S.dlast_t = S.seq, lastline       # the diary's durable end: what is remembered never goes past it
    gb_load()
    now = time.time()
    for n, e in sorted(opened.items()):
        # A fold the last run never closed: it stopped (crash, kill, power cut) with moves not written one by one.
        # When it stopped is not known, so the stretch runs to this start; the go-back names the folder.
        journal("gap", e.get("path"), None, t=now, kind="fold", frm=e.get("frm"), to=round(now, 3), cut=True,
                exact=False, fs=e.get("fs"), h=e.get("h"), open=n)
        S.lessgaps.append({"kind": "fold", "path": e.get("path"), "from": e.get("frm"), "to": round(now, 3),
                           "count": None, "cut": True})
        log("moves in %s were being followed, not written one by one, when ScriptKitty last stopped: written as one "
            "gap line from %.3f to this start" % (e.get("path"), e.get("frm") or 0))
    WHO.load(fs)
    last = 0.0
    try:
        with open(fs.root + "/alive") as f:
            last = float(f.read().strip() or 0)
    except (OSError, ValueError):
        pass
    S.alive_fd = os.open("alive", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fs.sfd)
    if last:
        S.ran_before = True
        S.gap_from = max(last, lastline)         # everything up to here was seen and written down
    O = load_state(fs, S.dlast) if KEEP_STATE else None
    if O is not None:
        S.state_t = O.get("at")
        pack_v_state(O)
        base = O.get("seq", 0)
        S.seq = max(S.seq, base)
        if S.gap_from is not None:
            # lines the diary already has from after the full write-down: never written a second time
            done = {"gone": set(), "made": set(), "moved": set()}
            # A thing renamed and then removed after the full write-down is gone from the name the write-down has,
            # though its delete line names the later one.  A go-back does exactly that to every file it clears away
            # (renamed aside, then removed): killed part-way, the start wrote each such delete a second time from the
            # old name, and the go-back typed again undid that second delete and put the file back (test-machine repro
            # 6 Dec: 393 of 1,166 restart lines; the retry left the gc's pack files there).
            was = {}                           # (disk, handle, name now) -> the names it had since the write-down
            for e in ents:
                if e["n"] <= base or "h" not in e:
                    continue
                k = (e.get("fs"), e["h"], e.get("path"))
                if e["op"] in ("delete", "rmdir"):
                    done["gone"].add(k)
                    for p0 in was.pop(k, ()):
                        done["gone"].add((e.get("fs"), e["h"], p0))
                elif e["op"] in ("create", "mkdir"):
                    done["made"].add((e.get("fs"), e["h"]))
                elif e["op"] == "rename":
                    done["moved"].add((e.get("fs"), e["h"], e.get("to")))
                    was[(e.get("fs"), e["h"], e.get("to"))] = was.pop(k, set()) | {e.get("path")}
            S.oldstate, S.old_done = O, done
            log("remembered from last time: %d names (%d changes after the last full write-down)"
                % (len(O["maps"]["names"]), O.get("applied", 0)))


def save_settings():
    fs = S.fss[0]
    d = {"keep_hours": CFG["keep_hours"], "protect": CFG["protect"], "exclude": CFG["exclude"],
         "disks": CFG["disks"]}
    if CFG.get("db_hold_max_mb"):
        d["db_hold_max_mb"] = CFG["db_hold_max_mb"]
    with open(fs.root + "/settings.tmp", "w") as f:
        json.dump(d, f)
    os.rename("settings.tmp", "settings.json", src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)


# ------------------------------------------------------------------ putting things back
class Refuse(Exception):
    pass


class Notice(Refuse):
    """The thing IS back, with something the user must be told.  Never tried a second time: a second try would
    find the thing there, count it as done and the word would be lost."""


class Differs(Notice):
    """What this undo wrote is not the copy it chose.  Said by name; the thing is never counted as put back."""


class NeedSudo(Exception):
    pass


def digest_fd(fd, size):
    """sha256 of the first `size` bytes of an open file, streaming (1 MiB at a time, nothing held)."""
    h, off = hashlib.sha256(), 0
    while off < size:
        b = os.pread(fd, min(1 << 20, size - off), off)
        if not b:
            break
        h.update(b)
        off += len(b)
        breathe()                              # on the events thread (a go-back's sha checks): events are read meanwhile
    return h.hexdigest()


def mt_equal(have, want):
    """Equal, or equal as a coarse disk (whole seconds, FAT's two) would have written it."""
    return have == want or any(have == want - want % g for g in (10 ** 9, 2 * 10 ** 9))


def copy_time(e):
    try:
        return time.strftime("%H:%M", time.localtime(float(e["t"])))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def plain_err(ex):
    m = {errno.ENOSPC: "the disk is full", errno.EACCES: "the system would not allow it", errno.EPERM: "the system would not allow it",
         errno.ENOENT: "the folder it was in is gone", errno.EEXIST: "something else is there now",
         errno.ENOTEMPTY: "it has things in it that were not there before", errno.ELOOP: "the folder is not where it was (a link is in the way)",
         errno.ENOTDIR: "the folder is not where it was", errno.EROFS: "the disk is read-only", errno.EXDEV: "it is on a different disk now",
         errno.EBUSY: "it is in use"}
    return m.get(getattr(ex, "errno", None), "the system said: %s" % (getattr(ex, "strerror", None) or ex))


def stale_since(hk):
    """A delete line's picture is stale only because a program still holds the file, and a write to it was seen
    since that picture: from when.  -> {"ss": the diary number, "sst": the time} after which that write came (the
    same lower bound S.wdirty keeps, and pick's "torn" uses for a change line), or {} when nothing more is known.
    pick lets a go-back to a bookmark or time before that write put the picture back as the file then, rc 0: the
    picture is the file as of that look, and the one write not caught came after it.  Before this, a go-back to
    the bookmark of a held file written after the bookmark put back the bookmark's bytes and named the file all
    the same (rc 1, lane held-bounded4).  A file in S.stale or S.wnew (picture from before a stop, or made while
    held) is not judged so: it stays named."""
    wd = S.wdirty.get(hk)
    if wd is None or hk not in S.wopen or hk in S.stale or hk in S.wnew:
        return {}
    return {"ss": wd[1], "sst": round(wd[0], 4)}


def fs_by_mnt(mnt):
    for fs in S.fss:
        if fs.mnt == mnt:
            return fs
    raise Refuse("the disk it was on is not here now, or is not being kept now")


def root_of(mnt, hx):
    seen = 0
    while (mnt, hx) in S.lin and seen < 64:
        hx = S.lin[(mnt, hx)]
        seen += 1
    return hx


STALE_WHY = "it came back as it was when last saved; a later change was not caught in time"
HELD_LEFT = "; it was left as it is now"
HELD_STUCK_WHY = ("this go-back set it aside to put its place back and could not give it its name back: ScriptKitty "
                  "still holds it")
DRIFT_WHY = ("it came back different from the last copy the diary has%s: the kept file was changed in place after "
             "that, and no older copy of it is kept")
KEPT_ITSELF_WHY = ("it is the kept file itself, put back by a go-back made before 28 Nov, and it was changed in place "
                   "since: the bytes of that time are not kept any more")
LATER_WHY = ("it came back with what a program wrote to it after it was %s (last written %s): that program still had "
             "the old file open and went on writing to it, and no copy of how it was before that is kept")


def kept_later(st, e):
    """The kept file of a delete or rename-over line ("c:", the old file itself under the store's own name), looked
    at now (st), is not the size or modified time the line wrote down.  That is a program that still held the old
    file open after it was deleted or renamed over and went on writing to it (break test 26 Nov, 6 of 6; limits.html,
    "Found by the break test"): a put-back from it holds those later writes, and checking the put-back against the
    kept file cannot see it, since both are the later bytes.  Returns the words for the file's row, or None.  A line
    that already says the kept file drifted (DRIFT_WHY) is said there, not here."""
    obj = e.get("obj") or ""
    if not obj.startswith("c:") or e.get("drift") or e.get("size") is None or not e.get("mt"):
        return None
    if st.st_size == e["size"] and mt_equal(st.st_mtime_ns, e["mt"]):
        return None
    return LATER_WHY % ("renamed over" if e.get("how") == "replaced" else "deleted",
                        time.strftime("%H:%M:%S", time.localtime(st.st_mtime_ns / 1e9)))


# The preview's word for a deleted file that would not fit (found 28 Nov: on a full ext4 disk the go-back puts
# nothing back for it and says "the disk is full", while the preview said it would come back): the same words the
# go-back itself says, with how much it needs and how much is free, and that the same go-back works later.
ROOM_WHY = ("the disk is full: putting it back needs %s and %s is free there. The kept copy stays: once there is room "
            "(sudo sk free lets go of older copies), the same go-back puts it back")
# ...and when it would not fit only because a change earlier in the same go-back makes a file smaller first.  That
# room is not counted: the real go-back keeps how that file is now before it writes it smaller, when there is room
# for that copy, so how much comes free is not known here.  Said as "may not fit", never as a sure loss.
ROOM_MAYBE_WHY = ("it may not fit: putting it back needs %s and %s is free there, not counting the room that a file "
                  "this go-back makes smaller first gives back. The kept copy stays: if there is no room when the "
                  "go-back gets to it, it names it, and once there is room (sudo sk free lets go of older copies) the "
                  "same go-back puts it back")
# ...and a changed file the go-back writes back bigger than the room left (gate case E, 28 Nov): it is left exactly
# as it is now, never half written.
CHANGE_ROOM_WHY = ("the disk is full: putting it back needs %s more and %s is free there. It was left exactly as it "
                   "is now and the kept copy stays: once there is room (sudo sk free lets go of older copies), the "
                   "same go-back puts it back")
# ...and a deleted file whose place holds a file this same go-back set aside (_set_aside; VM 115, 1 Dec, a second
# go-back to the same bookmark after the file was written in place): that file keeps its place, said once, whole.
HELD_ROOM_WHY = ("the disk is full: putting it back needs %s and %s is free there. The file is left as it is now and "
                 "the kept copy stays: once there is room (sudo sk free lets go of older copies), the same go-back "
                 "puts it back")
# ...and when it would not fit only where the go-back, keeping a copy of a changed file before it, may let go of
# in-between versions to find the room for that copy (relieve): how much that gives is not known here.
ROOM_UNSURE_WHY = ("it may not fit: putting it back needs %s and %s is free there, not counting older copies the "
                   "go-back may let go of to keep a copy of a changed file first. The kept copy stays: if there is "
                   "no room when the go-back gets to it, it names it, and once there is room (sudo sk free lets go "
                   "of older copies) the same go-back puts it back")
# The same two for a changed file the go-back writes back: said as "may not fit", never as a sure "the disk is full",
# where room the preview does not count may be there when the go-back gets to it.
CHANGE_ROOM_UNSURE_WHY = ("it may not fit: putting it back needs %s more and %s is free there, not counting older "
                          "copies the go-back may let go of to keep a copy of a changed file first. If there is no "
                          "room when the go-back gets to it, it leaves it exactly as it is now and names it; the kept "
                          "copy stays, and once there is room (sudo sk free lets go of older copies) the same go-back "
                          "puts it back")
CHANGE_ROOM_MAYBE_WHY = ("it may not fit: putting it back needs %s more and %s is free there, not counting the room "
                         "that a file this go-back makes smaller first gives back. If there is no room when the "
                         "go-back gets to it, it leaves it exactly as it is now and names it; the kept copy stays, and "
                         "once there is room (sudo sk free lets go of older copies) the same go-back puts it back")


def room_words(n):
    """Bytes in the words cli.hsize uses (1000s; one decimal under 100)."""
    n = float(max(0, n))
    if n < 1000:
        return "%d B" % n
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1000.0
        if n < 1000 or unit == "PB":
            return ("%.1f %s" if n < 100 else "%.0f %s") % (n, unit)


def room_pair(need, free):
    """room_words for the room a file needs and the room free, side by side.  Where the two would read the same
    (4112 and 4111 are both "4.1 KB"), each is said in exact bytes, so a refusal never reads as needing what is free."""
    a, b = room_words(need), room_words(free)
    if a == b:
        return "%d B" % max(0, int(need)), "%d B" % max(0, int(free))
    return a, b


def kept_relink(e):
    """May a delete's put-back give the name back to the store's own kept file (its cur/ name), instead of making a
    new file from it?  Only when the line says that kept file drifted: it is then given back as it is, and named.
    Otherwise the put-back file and the kept copy would be ONE file (one inode, two names), so a write in place to
    the put-back file would change the kept copy too, and a second go-back to the same bookmark would hand back the
    new bytes and say it worked (break test XB3, 26 Nov, 4 of 4; limits.html, "Found by the break test").  The Mac
    had the same shape and was fixed the same way (mac.py _put_link makes a new file; tests/open-list.py)."""
    return bool(e.get("drift"))


class Undoer:
    """Reverses diary lines. Never follows a path it was given: every folder on the way is opened one step at a
    time and links are refused, so a swapped-in symlink cannot send root's hands somewhere else."""

    def __init__(self, cred):
        self.cred = cred
        # attrs counts every file AND folder whose settings were put back; attrs_folders says how many of them are
        # folders, so the reply can count them apart (real Linux run 7, VM 119, 23 Nov: "Fixed settings on 6 files"
        # for 5 files and folder F)
        self.rep = {"restored": 0, "removed": 0, "renamed": 0, "folders": 0, "attrs": 0, "attrs_folders": 0, "bytes": 0,
                    "not_restored": [], "still_open": [], "steps": []}
        self.dc = {}
        self.touched = set()
        self.cleared = set() # paths of things made after the moment that this go-back removed
        self.dmt = {}        # folder -> the modified-time it had before the oldest thing we reversed in it
        self.alive = {}      # (disk, a deleted file's identity) -> the file this undo put back for it
        self.gone = {}       # diary line -> the line that says its kept copy was let go, and why
        self.moved = {}      # where a thing this go-back moved is now -> where it was when the go-back began
        self.settled = set() # disks this go-back wrote out before its first room count there (settle)
        self.hold = set()    # create lines whose file is set aside, never lost, until an older line puts the place back
        self.held = {}       # place -> (disk, its name in the store's tmp, its identity): a file set aside now (_set_aside)
        self.tb = {}         # place -> the bytes counted when this go-back gave a file set aside its name back

    def gone_msg(self, e):
        r = self.gone.get(e.get("n"))
        if r is None:
            return "the kept copy is gone (the time it is kept for ended)"
        if r.get("thin"):
            return "that in-between version was let go to make room when the disk was nearly full"
        if "sk free" in (r.get("why") or ""):
            return "its kept copy was let go on purpose with sk free"
        return "the kept copy was let go (%s)" % (r.get("why") or "no reason was written down")

    def note(self, path, pm):
        if pm:
            self.dmt[os.path.dirname(path) or "/"] = pm

    def settle(self, fs):
        """Write the disk out once, before this go-back's first room count on it (Undoer.change) and the preview's
        (DryUndoer._change_room), so both count against the same room free.  A file a program has just written takes
        some of its room only when the disk writes it out (an ext4 file's extent tree): before that the room free does
        not show it, and the write-out right after the go-back's copy took it from under the count (gate 30 Nov: a
        file with data in every 3rd block, just written, no sync, 4 KB blocks: the preview said it fits at a free room
        where the go-back then left it as it was).  Written out first, both read the room free with it taken.  The
        preview writes nothing of its own here: syncfs writes out only what programs wrote already.
        Only on ext4: it is the one disk counted here that puts off choosing a file's blocks until it writes it out
        (delayed allocation); ext2, ext3 and vfat take them as the file is written, tmpfs has nothing to write out,
        and a disk that clones counts no room.  So a preview or go-back on those disks does not wait for a write-out
        (gate 30 Nov: it ran on every disk that cannot clone).  Its cost on ext4, measured there on the Pi's nvme:
        about 0.06 s on a quiet disk, up to about 1 s with 60 to 120 MB not yet written out; more where more waits.
        Not with no store open."""
        sfd = getattr(fs, "sfd", None)
        if fs.cow or sfd is None or getattr(fs, "type", None) != "ext4" or fs in self.settled:
            return
        self.settled.add(fs)
        syncfs_breathing(sfd)

    def check_written(self, e, wfd, want_size, want_mt=None, src_fd=None, data=None):
        """THE RULE (16 Nov): a put-back says "back" only for what it wrote is the copy it chose.  wfd is the file
        just written, the chosen copy is src_fd (a kept file) or data (a kept small record).  Size, the sha256 of
        both (up to VERIFY_HASH_MAX, streaming) and the modified-time.  A difference raises Differs, which the
        report turns into a not_restored row; nothing here is counted as put back."""
        st = os.fstat(wfd)
        bad = []
        if st.st_size != want_size:
            bad.append("it is %d bytes long and the copy is %d" % (st.st_size, want_size))
        elif want_size <= VERIFY_HASH_MAX:
            want = hashlib.sha256(data).hexdigest() if data is not None else digest_fd(src_fd, want_size)
            if digest_fd(wfd, want_size) != want:
                bad.append("its bytes are not the copy's")
        if want_mt and not mt_equal(st.st_mtime_ns, want_mt):
            bad.append("its modified time is not the copy's")
        if bad:
            at = copy_time(e)
            raise Differs("it came back different from the copy%s: %s" % ((" from " + at) if at else "", "; ".join(bad)))

    def finish(self):
        """Folders get their old modified-time back, deepest first (our own work in them moved it)."""
        uid = self.cred[0]
        for path in sorted(self.dmt, key=lambda p: -p.count("/")):
            try:
                fd = self.dirfd(path)
                st = os.fstat(fd)
                if uid == 0 or st.st_uid == uid:
                    os.utime("/proc/self/fd/%d" % fd, ns=(st.st_atime_ns, self.dmt[path]))
            except (OSError, Refuse):
                pass

    def close(self):
        for fd in self.dc.values():
            try:
                os.close(fd)
            except OSError:
                pass
        self.dc = {}

    def dirfd(self, path):
        fd = self.dc.get(path)
        if fd is not None:
            return fd
        cur = os.open("/", X.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            for comp in path.strip("/").split("/"):
                if not comp:
                    continue
                if comp in (".", ".."):
                    raise Refuse("the place is not a plain path")
                nxt = os.open(comp, X.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=cur)
                os.close(cur)
                cur = nxt
        except OSError:
            os.close(cur)
            raise
        if len(self.dc) > 512:
            self.close()
        self.dc[path] = cur
        return cur

    def parent(self, path):
        d, name = os.path.split(path)
        if not name:
            raise Refuse("the place is not a plain path")
        return self.dirfd(d or "/"), name

    def forget(self, path):
        pre = path.rstrip("/") + "/"
        for k in [k for k in self.dc if k == path or k.startswith(pre)]:
            try:
                os.close(self.dc.pop(k))
            except OSError:
                pass

    def may(self, pfd, then, now=None):
        """A caller who is not root may undo only what they could have changed by hand: the thing was theirs
        when it was changed, is theirs now (if it exists), and they can write the folder it sits in."""
        uid, gids = self.cred
        if uid == 0:
            return
        if then != uid or (now is not None and now != uid):
            raise NeedSudo()
        st = os.fstat(pfd)
        m = st.st_mode
        ok = (m & 0o300) == 0o300 if st.st_uid == uid else (m & 0o030) == 0o030 if st.st_gid in gids else (m & 0o003) == 0o003
        if not ok:
            raise NeedSudo()

    def may_attrs(self, pfd, meta, x):
        """...and never comes back with a group, a set-group bit or a system attribute they could not set."""
        uid, gids = self.cred
        if uid == 0:
            return
        if meta:
            pst = os.fstat(pfd)
            inherit = bool(pst.st_mode & stat.S_ISGID) and pst.st_gid == meta[2]
            if meta[2] not in gids and not inherit:
                raise NeedSudo()
            if meta[0] & stat.S_ISGID and meta[2] not in gids and not stat.S_ISDIR(meta[0]):
                raise NeedSudo()
        for k in (x or {}):
            if not k.startswith(("user.", "system.posix_acl_")):
                raise NeedSudo()

    def look(self, pfd, name):
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except FileNotFoundError:
            return None, None
        fs = S.by_dev.get(st.st_dev)
        if fs is None:
            raise Refuse("it is on a disk ScriptKitty is not keeping")
        return st, X.handle_of(path=name, dirfd=pfd).hex()

    def same(self, e, hx):
        return root_of(e.get("fs"), hx) == root_of(e.get("fs"), e["h"])

    def kept_moved(self, e, st, hx):
        """A delete line whose place already holds the very file it names (put back by an earlier go-back, or the
        same file come back): nothing needs to be made.  But when that file's size or modified time is not the
        line's, a write reached it after that time with no line of its own in this stretch (break test XB3, 26 Nov:
        put back, written in place, and a second go-back to the same bookmark said it worked).  Then the kept bytes
        are put back as for a change line: the change line to run is returned, never "already as it was".  None
        when the file holds the line's state, or when the place is only in a dry run's picture (an earlier step of
        the same go-back put it there).  A place that is the store's kept file itself (a put-back made before
        kept_relink) is said, with KEPT_ITSELF_WHY: what it held at that time is not kept any more."""
        obj = e.get("obj")
        if (isinstance(st, _VSt) or not obj or e.get("k", "f") != "f" or not stat.S_ISREG(st.st_mode)
                or e.get("size") is None):
            return None
        if st.st_size == e["size"] and (not e.get("mt") or mt_equal(st.st_mtime_ns, e["mt"])):
            return None
        if obj.startswith("c:"):
            fs = fs_by_mnt(e["fs"])
            try:
                kt = os.stat(obj_path(obj), dir_fd=fs.sfd, follow_symlinks=False)
            except OSError:
                kt = None
            if kt is not None and (kt.st_dev, kt.st_ino) == (st.st_dev, st.st_ino):
                self.touched.add(e["path"])
                raise Differs(KEPT_ITSELF_WHY)
            # the kept file itself was written after the line (a program held the old file open): what a change line
            # would put back here is those later writes, not the line's bytes
            later = kept_later(kt, e) if kt is not None else None
            if later:
                self.touched.add(e["path"])
                raise Differs(later)
        meta = e.get("meta")
        return {"n": e.get("n"), "op": "change", "path": e["path"], "fs": e["fs"], "h": hx, "before": obj,
                "bm": e.get("mt"), "uid": meta[1] if meta else st.st_uid, "t": e.get("t")}

    # each of these reverses one kind of diary line
    def create(self, e):
        try:
            pfd, name = self.parent(e["path"])
        except FileNotFoundError:
            return                             # the folder it was made in is gone, and it with it: nothing to remove
        st, hx = self.look(pfd, name)
        if st is None:
            return
        self.may(pfd, e.get("uid"), st.st_uid)
        if stat.S_ISDIR(st.st_mode) or not self.same(e, hx):
            raise Refuse("a different thing is there now")
        self._set_aside(e, pfd, name, st, hx)
        os.unlink(name, dir_fd=pfd)
        self._uncount(e["path"])
        self.rep["removed"] += 1
        self.cleared.add(e["path"])
        self.moved.pop(e["path"], None)     # a thing moved here and then taken away did not end elsewhere

    def _set_aside(self, e, pfd, name, st, hx):
        """A file a go-back made, whose place an older delete line of this same go-back puts back (run_undo's swap),
        is given a second name in the store's tmp before its own name is taken away (VM 115, 1 Dec, gate report
        f43c-gate-20261201 finding 3: a second go-back to the same bookmark took away a 4 GiB file that already
        held the bookmark's bytes, then ran out of room writing a new copy of those same bytes, and said only \"the
        disk is full\" while the folder was left without the file; 8 of 8 runs, main and fix alike).  When the older
        line comes, a file that already holds that line's state is given its name back: nothing is copied, no room
        is taken (_take_back_held).  Otherwise the put-back is written as before, and the file set aside is let go
        only once its place holds something (unhold); if the put-back fails, the file gets its name back and the
        place is left as it is now.  Its room stays taken while it is set aside: the preview counts it that way
        (DryUndoer.create gives no room back for it).  Where the store cannot be reached on its disk nothing is set
        aside and the file is taken away as before."""
        if e.get("n") not in self.hold or not stat.S_ISREG(st.st_mode):
            return
        fs = S.by_dev.get(st.st_dev)
        if fs is None or getattr(fs, "sfd", None) is None:
            return
        tmp = fs.tmp()
        try:
            os.link(name, tmp, src_dir_fd=pfd, dst_dir_fd=fs.sfd, follow_symlinks=False)
        except OSError:
            return
        self.held[e["path"]] = (fs, tmp, hx)

    @staticmethod
    def _holds_line(e, st):
        """Does the file st already hold this delete line's state (its kept copy's length and modified time, as
        kept_moved judges a place that holds the line's own file)?  A line that says its copy drifted or is stale
        is never judged so: it goes the usual way and is named as before."""
        return (bool(e.get("obj")) and e.get("k", "f") == "f" and not e.get("drift") and not e.get("stale")
                and e.get("size") is not None and not isinstance(st, _VSt) and stat.S_ISREG(st.st_mode)
                and st.st_size == e["size"] and (not e.get("mt") or mt_equal(st.st_mtime_ns, e["mt"])))

    def _take_back_held(self, e, pfd, name):
        """A delete line whose place is empty because this go-back set its file aside (_set_aside): when that file
        is the line's own file and already holds the line's state, it is given its name back and counted as put
        back.  True when done; False, and the put-back goes on as for any delete line, otherwise."""
        h = self.held.get(e["path"])
        if h is None or not self.same(e, h[2]):
            return False
        fs, tmp, hx = h
        try:
            st = os.stat(tmp, dir_fd=fs.sfd, follow_symlinks=False)
        except OSError:
            return False
        if not self._holds_line(e, st):
            return False
        before = self._names_now(fs, pfd, name)
        os.link(tmp, name, src_dir_fd=fs.sfd, dst_dir_fd=pfd, follow_symlinks=False)
        del self.held[e["path"]]
        try:
            os.unlink(tmp, dir_fd=fs.sfd)
        except OSError:
            pass
        # The file given its name back is the line's file again, as the copy route says of the file it makes: its
        # handle maps to the line's (S.reborn / S.lin), a later name of the same file goes to it (alive), and its
        # owner and permissions are known.  Without this the diary held the place as a different file, and a further
        # go-back to the same bookmark refused "something else is at the old place now" (VM 115 gate on 86c134c).
        self._reborn(fs, pfd, name, e)
        self._named_back(fs, pfd, name, e, before)
        try:
            fd = os.open(name, X.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
            try:
                hk2 = fs.tag + X.handle_of(fd=fd)
                self.alive[(e["fs"], root_of(e["fs"], e["h"]))] = hk2
                S.files[hk2] = meta_of(os.fstat(fd))
            finally:
                os.close(fd)
        except OSError:
            pass
        self.rep["restored"] += 1
        self.rep["bytes"] += e.get("size") or 0
        self.touched.add(e["path"])
        self.tb[e["path"]] = e.get("size") or 0
        return True

    def _uncount(self, path):
        """A place this go-back gave a file set aside its name back (_take_back_held), taken away again by an older
        line of the same go-back: that put-back is not how the go-back ends, so it is not counted.  Case C on VM 115
        (gate nameback2, 2 Dec): go-back 3 gave big.bin its name back twice, from go-back 2's delete line and from
        the bookmark's, and said \"restored 2, 8.6 GB\" for one 4.3 GB file, the preview too."""
        b = self.tb.pop(path, None)
        if b is not None:
            self.rep["restored"] -= 1
            self.rep["bytes"] -= b

    def unhold(self):
        """At the end of the go-back, every file still set aside (_set_aside): where its place is empty, its older
        line did not put the place back, and the file is given its name back (left as it is now); where the place
        holds something, the file set aside is let go.  Returns the places given back."""
        back = []
        for path, (fs, tmp, hx) in list(self.held.items()):
            done = False
            try:
                pfd, name = self.parent(path)
                try:
                    os.stat(name, dir_fd=pfd, follow_symlinks=False)
                except FileNotFoundError:
                    before = self._names_now(fs, pfd, name)
                    os.link(tmp, name, src_dir_fd=fs.sfd, dst_dir_fd=pfd, follow_symlinks=False)
                    back.append(path)
                    # Left as it is now (a put-back refused for room, or no older line put the place back): a name given
                    # back like any other, so its create line too.  Without it the diary ended the place with the
                    # go-back's own move away (VM 115 gate on 65b7a40, 2 Dec: written-after go-back 2, twice go-back 3).
                    self._named_back(fs, pfd, name, {"path": path, "h": S.lin.get((fs.mnt, hx), hx)}, before)
                done = True
            except (OSError, Refuse):
                self.rep["not_restored"].append({"path": path, "why": HELD_STUCK_WHY})
            if done:
                try:
                    os.unlink(tmp, dir_fd=fs.sfd)
                except OSError:
                    pass
        self.held = {}
        return back

    def mkdir(self, e):
        try:
            pfd, name = self.parent(e["path"])
        except FileNotFoundError:
            return                             # the folder it was made in is gone, and it with it: nothing to remove
        st, hx = self.look(pfd, name)
        if st is None:
            return
        self.may(pfd, e.get("uid"), st.st_uid)
        if not stat.S_ISDIR(st.st_mode) or not self.same(e, hx):
            raise Refuse("a different thing is there now")
        self.forget(e["path"])
        os.rmdir(name, dir_fd=pfd)
        self.rep["removed"] += 1
        self.cleared.add(e["path"])
        self.moved.pop(e["path"], None)     # a thing moved here and then taken away did not end elsewhere

    def rmdir(self, e):
        pfd, name = self.parent(e["path"])
        meta = e.get("meta") or [0o40755, 0, 0]
        self.may(pfd, meta[1])
        self.may_attrs(pfd, meta, e.get("x"))
        st, hx = self.look(pfd, name)
        if st is not None:
            if stat.S_ISDIR(st.st_mode):
                return
            raise Refuse("something else is there now")
        os.mkdir(name, 0o700, dir_fd=pfd)
        fd = os.open(name, X.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
        try:
            try:
                set_meta(fd, meta, e.get("x"))
            except OSError:
                try:
                    os.rmdir(name, dir_fd=pfd)     # half made: a later look must not take it for the folder that was there
                except OSError:
                    pass
                raise
            fs = S.by_dev.get(os.fstat(fd).st_dev)
            if fs:
                nh = X.handle_of(fd=fd)
                S.reborn[fs.tag + nh] = e["h"]
                S.lin[(fs.mnt, nh.hex())] = e["h"]   # known at once: a later line of this same undo may name it
        finally:
            os.close(fd)
        if e.get("mt"):
            self.dmt.setdefault(e["path"], e["mt"])
        self.rep["folders"] += 1

    def delete(self, e):
        pfd, name = self.parent(e["path"])
        meta = e.get("meta")
        self.may(pfd, meta[1] if meta else None)
        self.may_attrs(pfd, meta, e.get("x"))
        meta = meta or [0o100644, 0, 0]
        st, hx = self.look(pfd, name)
        if st is not None:
            if self.same(e, hx):
                fix = self.kept_moved(e, st, hx)
                if fix is not None:
                    self.change(fix)
                return
            raise Refuse("something else is there now")
        if self._take_back_held(e, pfd, name):
            return
        fs = fs_by_mnt(e["fs"])
        k = e.get("k", "f")
        if k == "l":
            os.symlink(e.get("target", ""), name, dir_fd=pfd)
            os.chown(name, meta[1], meta[2], dir_fd=pfd, follow_symlinks=False)
            if e.get("mt"):
                os.utime(name, ns=(e["mt"], e["mt"]), dir_fd=pfd, follow_symlinks=False)
            self._reborn(fs, pfd, name, e)
            if os.readlink(name, dir_fd=pfd) != e.get("target", ""):
                raise Differs("it came back pointing somewhere other than the link that was kept")
            self.rep["restored"] += 1
            return
        if k == "o":
            os.mknod(name, meta[0], e.get("rdev", 0), dir_fd=pfd)
            fd = os.open(name, X.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
            try:
                set_meta(fd, meta, None)
            finally:
                os.close(fd)
            self._reborn(fs, pfd, name, e)
            self.rep["restored"] += 1
            return
        obj = e.get("obj")
        if not obj:
            raise Refuse(e.get("why") or "it was gone before a copy could be kept")
        if e.get("linked") or (obj.startswith("c:") and kept_relink(e)):
            # The very same file is still alive under another name: give it this name back too (instant at any size).
            # The store's own kept file is given back only when the line says it drifted (kept_relink); otherwise a
            # new file is made from it below (a clone where the disk can, else a copy), so the kept copy stays the
            # bookmark's bytes whatever is written to the put-back file afterwards.
            done = False
            later = None
            before = self._names_now(fs, pfd, name)
            if e.get("linked"):
                fd = opath(fs, fs.tag + bytes.fromhex(e["h"]))
                if fd is not None:
                    try:
                        later = kept_later(os.fstat(fd), e)
                        X.linkat_fd(fd, pfd, name)
                        done = True
                    except OSError:
                        pass
                    os.close(fd)
            if not done and obj.startswith("c:") and kept_relink(e):
                try:
                    os.link(obj_path(obj), name, src_dir_fd=fs.sfd, dst_dir_fd=pfd, follow_symlinks=False)
                    done = True
                except FileNotFoundError:
                    raise Refuse(self.gone_msg(e))
            if done:
                # a name given to a file already held: its create line, as the copy route's event writes one
                self._named_back(fs, pfd, name, e, before)
                if e.get("drift"):
                    # The file held for this name is the very file that was deleted, and it was written in place
                    # after the last state the diary has for it (size / modified-time moved, no line was written and
                    # no older copy is kept): what came back is not the version this line chose.  Said, not counted.
                    self.touched.add(e["path"])
                    raise Differs(DRIFT_WHY % (" (from " + time.strftime("%H:%M", time.localtime(e["drift"][1] / 1e9)) + ")"))
                if later:
                    # written after the line by a program that held it open: back with those writes.  Said, not
                    # counted.
                    self.touched.add(e["path"])
                    raise Differs(later)
                if obj.startswith("c:"):
                    try:
                        st2 = os.stat(name, dir_fd=pfd, follow_symlinks=False)
                        S.tsig[fs.tag + bytes.fromhex(e["h"])] = (st2.st_size, st2.st_mtime_ns)
                        lease_want(fs, fs.tag + bytes.fromhex(e["h"]), e["path"])
                    except OSError:
                        pass
                self.rep["restored"] += 1
                self.rep["bytes"] += e.get("size") or 0
                self.touched.add(e["path"])
                return
        root = (e["fs"], root_of(e["fs"], e["h"]))
        twin = self.alive.get(root)
        if twin is not None:
            # another name of this same file was put back a moment ago: this name goes to that very file
            fd = opath(fs, twin)
            if fd is not None and not self._twin_moved_on(e, fd):
                done = False
                try:
                    X.linkat_fd(fd, pfd, name)
                    done = True
                except OSError:
                    done = False
                finally:
                    os.close(fd)
                if done:
                    self.rep["restored"] += 1
                    self.touched.add(e["path"])
                    if e.get("stale") and not e.get("pic_at"):   # pic_at: checked exact at the bookmark (pic_at_mark)
                        raise Notice(STALE_WHY)
                    return
            elif fd is not None:
                os.close(fd)
        why = kept_vouch(fs, obj) or nv_why(e)
        if why:
            raise Refuse(why)
        tmp = fs.tmp()
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fs.sfd)
        try:
            src = -1
            data = None
            later = None
            if obj.startswith("P"):
                data = fs.pack_get(obj)
                os.write(fd, data)
            else:
                try:
                    src = os.open(obj_path(obj), os.O_RDONLY, dir_fd=fs.sfd)
                except FileNotFoundError:
                    raise Refuse(self.gone_msg(e))
                sst = os.fstat(src)
                later = kept_later(sst, e)
                ok = False
                if fs.cow:
                    try:
                        X.clone_file(src, fd)
                        ok = True
                    except OSError:
                        pass
                if not ok:
                    held = e["path"] in self.held      # its place holds a file set aside: it gets its name back
                    if held:
                        need, free = X.need_bytes(sst), fs.free()
                        if need > free:                # said before a byte is written, with the preview's numbers
                            os.close(src)
                            raise Refuse(HELD_ROOM_WHY % room_pair(need, free))
                    try:
                        X.copy_file(src, fd, sst.st_size)
                    except OSError as ex:
                        if not held or ex.errno not in (errno.ENOSPC, errno.EDQUOT):
                            raise
                        os.close(src)
                        raise Refuse(HELD_ROOM_WHY % room_pair(X.need_bytes(sst), fs.free()))
            p = "/proc/self/fd/%d" % fd
            set_meta(fd, meta, e.get("x"), p)
            if e.get("mt"):
                os.utime(p, ns=(e["mt"], e["mt"]))
            try:
                # checked BEFORE it is given its name: a wrong copy is never left standing under the old name
                self.check_written(e, fd, len(data) if data is not None else sst.st_size, e.get("mt"),
                                   src_fd=src if src >= 0 else None, data=data)
            except Differs:
                if src >= 0:
                    os.close(src)
                raise
            os.link(tmp, name, src_dir_fd=fs.sfd, dst_dir_fd=pfd, follow_symlinks=False)
            os.unlink(tmp, dir_fd=fs.sfd)
            tmp = None
            st2 = os.fstat(fd)
            hk2 = fs.tag + X.handle_of(fd=fd)
            S.reborn[hk2] = e["h"]
            S.lin[(fs.mnt, hk2[1:].hex())] = e["h"]
            self.alive[root] = hk2
            S.files[hk2] = meta_of(st2)
            if obj.startswith("P"):
                S.small[hk2] = (obj,) + sig_of(st2)
            elif src >= 0 and st2.st_size > SMALL:
                try:
                    os.link(obj_path(obj), shd_name(hk2[1:].hex()), src_dir_fd=fs.sfd, dst_dir_fd=fs.sfd)
                    S.shadow[hk2] = sig_of(st2)
                    S.grow.pop(hk2, None)      # shared with the kept copy: never grown (grow_picture)
                except OSError:
                    pass
            if src >= 0:
                os.close(src)
        finally:
            os.close(fd)
            if tmp:
                try:
                    os.unlink(tmp, dir_fd=fs.sfd)
                except OSError:
                    pass
        self.touched.add(e["path"])
        if later:
            # The kept file was written after the line (a program held the old file open and went on writing): the
            # file is put back, with those writes, and named; it is not counted as back.
            raise Differs(later)
        self.rep["restored"] += 1
        self.rep["bytes"] += e.get("size") or 0
        if e.get("stale") and not e.get("pic_at"):   # pic_at: checked exact at the bookmark (pic_at_mark)
            raise Notice(STALE_WHY)

    def _reborn(self, fs, pfd, name, e):
        try:
            nh = X.handle_of(path=name, dirfd=pfd)
            if nh.hex() == e["h"]:
                # The line's own file (go-back 2's delete line of the file it set aside, met again by go-back 3): it is
                # not its own ancestor.  Mapped to itself, root_of lost the bookmark's file behind it, the older line
                # of the same go-back found "a different file" set aside, and a new 4 GB copy was written for a file
                # already right (gate nameback2, 2 Dec: every case C go-back 3, 26 to 50 s on the events thread).
                return
            S.reborn[fs.tag + nh] = e["h"]
            S.lin[(fs.mnt, nh.hex())] = e["h"]
        except OSError:
            pass

    @staticmethod
    def _twin_moved_on(e, fd):
        """The file this go-back already gave the line's file a name (alive) is the same file by lineage, but its bytes
        moved on after the line: a write came between (VM 115 gate nameback3 on d339575, 2 Dec, written-after: go-back
        3 gave go-back 2's file its name back from go-back 2's delete line, took it away again for an older create
        line, and the bookmark's delete line then linked big.bin to that same file, 4,296,015,872 bytes with the
        appended MiB, \"restored 1, 0 bytes\" in 0.08 s, while the preview counted the 4 GiB copy).  Such a file is no
        twin of this line: the line's kept bytes are written as for any delete line, as the preview counts them."""
        if e.get("k", "f") != "f" or e.get("size") is None:
            return False
        try:
            st = os.fstat(fd)
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode):
            return False
        return st.st_size != e["size"] or bool(e.get("mt") and not mt_equal(st.st_mtime_ns, e["mt"]))

    @staticmethod
    def _names_now(fs, pfd, name):
        """What S.names holds for this place before a name is given back to a file already held (_named_back)."""
        try:
            return S.names.get((fs.tag + X.handle_of(fd=pfd), name))
        except OSError:
            return None

    def _named_back(self, fs, pfd, name, e, before):
        """A name given back to a file this go-back already holds (the file set aside, the same file alive under
        another name, the store's kept file, a file left as it is now by unhold): the create line the copy route gets
        from its event (ScriptKitty's own, link true, this go-back's id).  On VM 115 (1 Dec, run2-aae.txt) go-back 2
        gave big.bin its name back and no create line came after it, so go-back 3 to the same bookmark refused
        "something else is at the old place now".  The line is queued here and written by nameback_flush once the
        go-back's own deletes and renames are in the diary, so it is the place's last word (gate on 65b7a40, 2 Dec:
        written at once, it came before them).  Its create event is let go while the line waits (on_create), so it is
        written once.  When the event came first and wrote the line (S.names changed to this file since `before`),
        nothing is queued."""
        try:
            nh = X.handle_of(path=name, dirfd=pfd)
            D = fs.tag + X.handle_of(fd=pfd)
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except OSError:
            return
        hk = fs.tag + nh
        if before != hk and S.names.get((D, name)) == hk:
            return                                       # its own event came first and wrote the line
        hx = nh.hex()
        re = S.reborn.pop(hk, None)
        if re == hx:
            re = None
        if re is None and hx != e["h"]:
            re = e["h"]
        if re is None:
            re = S.lin.get((fs.mnt, hx))     # the line's own file: what it came from stays as it is (_reborn)
            if re == hx:
                re = None
        if re:
            S.lin[(fs.mnt, hx)] = re
        S.files[hk] = meta_of(st)
        NB_PENDING[(D, name)] = (fs, hk, e["path"], dict(fs=fs.mnt, h=hx, re=re, link=True, uid=st.st_uid,
                                                         pm=dir_seen(fs, D)))
        if nameback_debug():
            log("nameback: create line queued by the go-back: path %s h %s go-back %s (the place held %s)"
                % (e["path"], hx, S.cur_undo, "this file" if before == hk else (before[1:].hex() if before else None)))

    def no_takeback(self, path):
        """Put back with no copy of how it was just before (no room): this go-back cannot be taken back for it."""
        lst = self.rep.setdefault("no_takeback", [])
        if path not in lst:
            lst.append(path)
        S.stats["no_takeback"] += 1

    def fits(self, e, fd, st, n, fs, src_fd=None):
        """Hold the room the copy takes before a byte of the file changes (gate case E, 28 Nov: a 10000-byte file
        written back from a 30000-byte kept copy with one page free was left 16384 bytes, neither as it was nor as
        the copy).  A full disk leaves the file exactly as it is now (bytes, length, modified time), named, and its
        kept copy stays for the same go-back later."""
        try:
            X.reserve(fd, n, src_fd)
        except OSError as ex:
            if ex.errno not in (errno.ENOSPC, errno.EDQUOT):
                raise
            try:
                now = os.fstat(fd)
                if now.st_mtime_ns != st.st_mtime_ns:      # a disk that marks even a failed hold as a change
                    os.utime("/proc/self/fd/%d" % fd, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass
            lst = self.rep.get("no_takeback") or []
            if e["path"] in lst:
                lst.remove(e["path"])          # nothing of it was written, so nothing of it needs taking back
            if getattr(ex, "need", None) is not None:          # the very numbers the count used
                raise Refuse(CHANGE_ROOM_WHY % room_pair(ex.need, ex.free))
            raise Refuse(CHANGE_ROOM_WHY % room_pair(max(0, n - X.need_bytes(st)), fs.free()))

    def change(self, e):
        pfd, name = self.parent(e["path"])
        st, hx = self.look(pfd, name)
        if st is None:
            raise Refuse("it is not there any more")
        self.may(pfd, e.get("uid"), st.st_uid)
        if not self.same(e, hx):
            raise Refuse("a different file is there now")
        looked = st
        obj = e.get("before")
        if not obj:
            raise Refuse(NO_BEFORE_OFF if e.get("off") else LOST_WHY)
        fs = fs_by_mnt(e["fs"])
        why = kept_vouch(fs, obj, e.get("bs")) or nv_why(e)     # before anything of the file is kept or written
        if why:
            raise Refuse(why)
        hk = fs.tag + bytes.fromhex(hx)
        # The disk written out before its room is read (settle). It sits here, before the lease is dropped, so the
        # window with no lease stays short; between it and the room count only lease_drop and our own O_RDWR open
        # happen, and neither writes, so the room still reads a written-out disk.
        self.settle(fs)
        for _try in range(40):
            lease_drop(hk)                     # our own write would otherwise be turned away by our own lease
            try:
                fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=pfd)
                break
            except BlockingIOError:            # the lease thread took it again in between
                time.sleep(0.005)
        else:
            raise Refuse("it is busy right now. Try again in a moment")
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise Refuse("a different thing is there now")
            # The file opened must be the very file looked at and allowed above, not whatever holds the name now
            # (red-team R7/R8, 26 Nov: a read lease made this open wait, the caller renamed another user's mode-600
            # file onto the name, and the retry opened that file: the go-back wrote the caller's bytes into it, and
            # kept its old bytes as the caller's, which a second go-back then handed to the caller).
            if ((st.st_dev, st.st_ino) != (looked.st_dev, looked.st_ino) or st.st_uid != looked.st_uid
                    or X.handle_of(fd=fd).hex() != hx):
                raise Refuse("a different file is there now")
            # keep what is there now first, so this undo can itself be undone
            copied = False                     # a copy was made on a disk that does not clone: written out below
            with S.ilock(hk):
                if st.st_size <= SMALL:
                    r = S.small.get(hk)
                    if r is None or r[1:] != sig_of(st):
                        try:
                            S.small[hk] = (fs.pack_put(os.pread(fd, st.st_size, 0)),) + sig_of(st)
                        except OSError as ex:
                            if ex.errno != errno.ENOSPC:
                                raise
                            S.small.pop(hk, None)
                            self.no_takeback(e["path"])
                elif S.shadow.get(hk) != sig_of(st):
                    room = True
                    if not fs.cow and fs.free() - X.need_bytes(st) < fs.floor:
                        relieve(fs, X.need_bytes(st), hx)  # only in-between versions may make the room (this file's
                        #                                    newest counts: what is kept next becomes its latest)
                        drop_wait(fs, 30.0)            # what it let go of is unlinked on the "drop" thread (never
                        #                                behind a syncfs): this go-back reads the room just below
                        room = fs.free() - X.need_bytes(st) >= fs.floor // 4
                    old = S.shadow.get(hk)
                    if old is not None:
                        b = take_shadow(fs, hk)
                        journal("change", e["path"], WHO.me, fs=fs.mnt, h=hx, before=b, bs=old[0], bm=old[1], size=st.st_size, uid=st.st_uid)
                    if room:
                        try:
                            make_shadow(fs, hk, fd, st, any_kind=True)
                        except OSError as ex:
                            if ex.errno != errno.ENOSPC:
                                raise
                            room = False
                        else:
                            copied = not fs.cow
                    if not room:
                        # No room to keep how it is now (G9C).  The person asked for this go-back: it goes on, and
                        # the reply names the file as one this go-back cannot take back.  Nothing of the file as
                        # it is now is kept; no picture of it stands, so its next change is named, never wrong.
                        S.shadow.pop(hk, None)
                        S.pseq.pop(hk, None)
                        self.no_takeback(e["path"])
            if copied:
                # The copy's own records on the disk (an ext4 copy's extent tree) are taken only when the disk writes
                # it out.  Before that the room free does not show them, so the hold below found them free or not by
                # timing (gate 29 Nov: on 4 KB blocks, 200 extents, the preview counted the copy's leaf and refused at
                # a free room the go-back then managed; the edge moved 0 to 3 blocks between runs).  Written out now,
                # the room free holds them as the preview counts them (copy_room), and the copy is on the disk before
                # a byte of the file changes.  Out from under the file's lock: that lock is one of 256 shared by
                # every file whose handle ends in the same byte, and a write-out takes up to about 1 s with 60 to
                # 120 MB not yet written; under it, every open of those other files waited for its picture.
                syncfs_breathing(fs.sfd)
            held = False
            if obj.startswith("P"):
                data = fs.pack_get(obj)
                # the file there already holds these very bytes (the preview's "already as it was ... it already holds
                # those bytes", VM 119, 23 Nov: its reply still counted it in "Put back 8 files"): counted apart.
                # It is written again all the same: that write is what puts its modified time back (bm), and its
                # owner and permissions are put back by their own lines (tests/dblines/check-back-held-reply-linux.py)
                held = st.st_size == len(data) and digest_fd(fd, st.st_size) == hashlib.sha256(data).hexdigest()
                self.fits(e, fd, st, len(data), fs)
                os.pwrite(fd, data, 0)         # written over, then cut to its length: never emptied first
                os.ftruncate(fd, len(data))
                n = len(data)
                if e.get("bm"):
                    os.utime("/proc/self/fd/%d" % fd, ns=(e["bm"], e["bm"]))
                self.check_written(e, fd, n, e.get("bm"), data=data)
            else:
                try:
                    src = os.open(obj_path(obj), os.O_RDONLY, dir_fd=fs.sfd)
                except FileNotFoundError:
                    raise Refuse(self.gone_msg(e))
                try:
                    n = os.fstat(src).st_size
                    if e.get("gr") and e.get("bs") is not None and e["bs"] < n:
                        n = e["bs"]            # a grown picture: that version is its first bs bytes (grow_picture)
                    held = st.st_size == n and digest_fd(fd, n) == digest_fd(src, n)     # as above
                    ok = False
                    if fs.cow:
                        try:
                            X.clone_file(src, fd)
                            ok = True
                        except OSError:
                            pass
                    if not ok:
                        self.fits(e, fd, st, n, fs, src_fd=src)
                        X.copy_file(src, fd, n, punch=True)
                    os.ftruncate(fd, n)        # a clone or a copy leaves a longer old tail in place
                    if e.get("bm"):
                        os.utime("/proc/self/fd/%d" % fd, ns=(e["bm"], e["bm"]))
                    self.check_written(e, fd, n, e.get("bm"), src_fd=src)
                finally:
                    os.close(src)
            if held:
                self.rep["held"] = self.rep.get("held", 0) + 1
            else:
                self.rep["restored"] += 1
                self.rep["bytes"] += n
            self.touched.add(e["path"])
        finally:
            os.close(fd)

    def rename(self, e):
        sfd, sname = self.parent(e["to"])
        st, hx = self.look(sfd, sname)
        if st is None:
            raise Refuse("it is not where it was moved to any more")
        self.may(sfd, e.get("uid"), st.st_uid)
        if not self.same(e, hx):
            raise Refuse("a different thing is there now")
        dfd, dname = self.parent(e["path"])
        self.may(dfd, e.get("uid"), st.st_uid)
        st2, _ = self.look(dfd, dname)
        if st2 is not None:
            raise Refuse("something else is at the old place now")
        self.forget(e["to"])
        os.rename(sname, dname, src_dir_fd=sfd, dst_dir_fd=dfd)
        self.rep["renamed"] += 1
        self.moved_to(e["to"], e["path"])

    def moved_to(self, frm, to):
        """The thing at frm is moved to to.  self.moved stays keyed by where each moved thing is NOW: what this
        go-back moved inside a folder it moves goes along with it (a checker on 195fba9: a folder moved
        and then a file in it moved from its new path left the file's entry under the folder's old name)."""
        was = self.start_of(frm)
        self.moved.pop(frm, None)
        pre = frm.rstrip("/") + "/"
        for k in [k for k in self.moved if k.startswith(pre)]:
            self.moved[to.rstrip("/") + "/" + k[len(pre):]] = self.moved.pop(k)
        self.moved[to] = was

    def start_of(self, p):
        """Where the thing at p now was when this go-back began (itself or a folder it is in may have been moved)."""
        a, rest = p, ""
        while a not in ("/", ""):
            if a in self.moved:
                return self.moved[a].rstrip("/") + ("/" + rest if rest else "")
            a, tail = os.path.split(a)
            rest = tail if not rest else tail + "/" + rest
        return p

    def net_moved(self):
        """How many things this go-back moved end somewhere else than where they were when it began: in another
        folder or under another name.  A second go-back to the same bookmark undoes both the agent's rename and
        the first go-back's rename back: two renames, and the file ends where it was (Linux run on VM 119, 22 Nov:
        "Moved 2 things back" over a file that did not move).  A thing moved twice is one thing; a thing that
        rides inside a moved folder with its own name is the folder's move, not one more; a thing moved and then
        taken away (made after the time) is not one."""
        n = 0
        for now, was in self.moved.items():
            d, name = os.path.split(now)
            if os.path.join(self.start_of(d), name) != was:
                n += 1
        return n

    def attr(self, e):
        pfd, name = self.parent(e["path"])
        st, hx = self.look(pfd, name)
        if st is None:
            raise Refuse("it is not there any more")
        uid = self.cred[0]
        if uid != 0:
            b, a = e.get("before"), e.get("after")
            if e["op"] == "xattr":
                # labels and access lists on their own file: an owner can set both by hand (setfattr, setfacl)
                if st.st_uid != uid or e.get("uid") != uid or any(
                        not k.startswith(("user.", "system.posix_acl_")) for k in list(b or {}) + list(a or {})):
                    raise NeedSudo()
            elif not (b and a and b[1] == a[1] == uid == st.st_uid and b[2] == a[2]):
                raise NeedSudo()                # only a plain permission change on their own file
        if not self.same(e, hx):
            raise Refuse("a different thing is there now")
        fd = os.open(name, X.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
        try:
            # the thing opened must be the very thing looked at and allowed above (R7: a name swapped in between
            # would have had another user's file take this caller's owner and permissions)
            fst = os.fstat(fd)
            if ((fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino) or fst.st_uid != st.st_uid
                    or X.handle_of(fd=fd).hex() != hx):
                raise Refuse("a different thing is there now")
            if "after" in e and e["op"] == "xattr":
                p = "/proc/self/fd/%d" % fd
                want, have = e.get("before") or {}, e.get("after") or {}
                for k in have:
                    if k not in want:
                        try:
                            os.removexattr(p, k)
                        except OSError:
                            pass
                for k, v in want.items():
                    os.setxattr(p, k, base64.b64decode(v))
            else:
                set_meta(fd, e["before"], None)
                st3 = os.stat("/proc/self/fd/%d" % fd)
                want = e["before"]
                if (st3.st_mode & 0o7777, st3.st_uid, st3.st_gid) != (want[0] & 0o7777, want[1], want[2]):
                    raise Differs("its owner or permissions came back different from how they were kept")
        finally:
            os.close(fd)
        self.rep["attrs"] += 1
        if stat.S_ISDIR(st.st_mode):
            self.rep["attrs_folders"] += 1

    xattr = attr


class _VSt:
    """A stat-like answer for a thing that is only in a dry run's picture (made or moved by an earlier step)."""
    def __init__(self, mode, uid, gid=0, size=0, dev=0):
        self.st_mode, self.st_uid, self.st_gid, self.st_size, self.st_dev = mode, uid, gid, size, dev


class DryUndoer(Undoer):
    """The same go-back, with nothing written (row 13, 22 Nov: the preview was a count of diary lines, not a
    promise).  run_undo(dry=True) walks exactly the lines the real go-back walks, in the same order, through the
    same checks (who may, is the same thing there, is the kept copy still there, is the folder empty) and raises
    the same refusals.  Where the real one writes, this one changes a picture of the disk instead (self.v:
    place -> what is there after the step, None for nothing), so a later step sees what an earlier one did.
    plan() gives, per place, what is there when the go-back ends: a file with the SHA-256 of the copy it is put
    back from, a folder, a link, or nothing.
    NOT foreseen, said with the plan: a write that goes wrong after it began (a full disk, a copy that comes out
    different), a file changed between the preview and the go-back, and the databases and services (their side
    is not walked here)."""

    def __init__(self, cred):
        Undoer.__init__(self, cred)
        self.v = {}          # place -> None (nothing there after this step) or {"k": file|dir|link|node|real, ...}
        self.shas = {}       # (disk, root identity) -> (SHA-256, size) of what a put-back of that file writes
        self.took = {}       # place in the picture -> where the thing a step took away from it is on the disk now
        self.meta = {}       # place on the disk now -> [mode, uid, gid] an owner/permissions line puts back on it
        self.need = {}       # disk -> the room the put-back files written so far in this go-back take there
        self.freed = {}      # disk -> the room the files this go-back took away so far give back there
        self.shrunk = set()  # disks where a change so far in this go-back writes a file smaller (that room: not counted)
        self.unsure = set()  # disks where the copy a change keeps first may need room let go of (_change_room)

    # -- the picture
    def state(self, p):
        """("gone",) | ("v", entry) | ("real", the place on the disk now that holds it)."""
        if p in self.v:
            x = self.v[p]
            if x is None:
                return ("gone",)
            if x["k"] == "real":
                return ("real", x["at"])
            return ("v", x)
        a, rest = p, ""
        while a not in ("/", ""):
            a, tail = os.path.split(a)
            rest = tail if not rest else tail + "/" + rest
            if a in self.v:
                x = self.v[a]
                if x is None or x["k"] != "real":
                    return ("gone",)       # inside a thing that is gone, or a folder made new and empty
                return ("real", x["at"].rstrip("/") + "/" + rest)
        return ("real", p)

    def _dstat(self, d):
        s = self.state(d)
        if s[0] == "gone":
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), d)
        if s[0] == "v":
            x = s[1]
            if x["k"] != "dir":
                raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), d)
            return _VSt(x["mode"], x["uid"], x["gid"])
        return os.fstat(self.dirfd(s[1]))

    def parent(self, path):
        d, name = os.path.split(path)
        if not name:
            raise Refuse("the place is not a plain path")
        self._dstat(d or "/")
        return (d or "/"), name

    def look(self, d, name):
        p = os.path.join(d, name)
        s = self.state(p)
        if s[0] == "gone":
            return None, None
        if s[0] == "v":
            x = s[1]
            mode = {"dir": stat.S_IFDIR, "link": stat.S_IFLNK, "node": stat.S_IFIFO}.get(x["k"], stat.S_IFREG) | (x["mode"] & 0o7777)
            return _VSt(mode, x["uid"], x["gid"], x.get("size") or 0), x["h"]
        rd, rn = os.path.split(s[1])
        try:
            pfd = self.dirfd(rd or "/")
        except FileNotFoundError:
            return None, None
        return Undoer.look(self, pfd, rn)

    def _take_back_held(self, e, d, name):
        """As Undoer._take_back_held, in the picture: the file set aside is the line's own and holds its state, so
        the place holds it again, as it is on the disk now; no room is counted for it."""
        h = self.held.get(e["path"])
        if h is None or not self.same(e, h[2]) or not self._holds_line(e, h[1]):
            return False
        del self.held[e["path"]]
        self.v[e["path"]] = {"k": "real", "at": h[0]}
        self.rep["restored"] += 1
        self.rep["bytes"] += e.get("size") or 0
        self.touched.add(e["path"])
        self.tb[e["path"]] = e.get("size") or 0
        return True

    def unhold(self):
        """As Undoer.unhold, in the picture: a file still set aside whose place ends empty is there again."""
        back = []
        for path, (at, st, hx) in list(self.held.items()):
            if self.state(path)[0] == "gone":
                self.v[path] = {"k": "real", "at": at}
                back.append(path)
        self.held = {}
        return back

    def may(self, d, then, now=None):
        uid, gids = self.cred
        if uid == 0:
            return
        if then != uid or (now is not None and now != uid):
            raise NeedSudo()
        st = self._dstat(d)
        m = st.st_mode
        ok = (m & 0o300) == 0o300 if st.st_uid == uid else (m & 0o030) == 0o030 if st.st_gid in gids else (m & 0o003) == 0o003
        if not ok:
            raise NeedSudo()

    def may_attrs(self, d, meta, x):
        uid, gids = self.cred
        if uid == 0:
            return
        if meta:
            pst = self._dstat(d)
            inherit = bool(pst.st_mode & stat.S_ISGID) and pst.st_gid == meta[2]
            if meta[2] not in gids and not inherit:
                raise NeedSudo()
            if meta[0] & stat.S_ISGID and meta[2] not in gids and not stat.S_ISDIR(meta[0]):
                raise NeedSudo()
        for k in (x or {}):
            if not k.startswith(("user.", "system.posix_acl_")):
                raise NeedSudo()

    def _empty(self, p):
        """Would the folder at p be empty at this step?  Its names on the disk, less those gone, more those made."""
        names = set()
        s = self.state(p)
        if s[0] == "real":
            try:
                fd = X.open_dir_ro(".", dir_fd=self.dirfd(s[1]))     # its access time is left alone (noatime gate)
                try:
                    names = set(os.listdir(fd))
                finally:
                    os.close(fd)
            except OSError:
                names = set()
        pre = p.rstrip("/") + "/"
        for q, x in self.v.items():
            if q.startswith(pre) and "/" not in q[len(pre):]:
                if x is None:
                    names.discard(q[len(pre):])
                else:
                    names.add(q[len(pre):])
        return not names

    def finish(self):
        pass                                   # folder times: nothing is written

    def _sha_obj(self, fs, obj, e):
        if obj.startswith("P"):
            data = fs.pack_get(obj)
            return hashlib.sha256(data).hexdigest(), len(data)
        try:
            fd = os.open(obj_path(obj), os.O_RDONLY | os.O_CLOEXEC, dir_fd=fs.sfd)
        except FileNotFoundError:
            raise Refuse(self.gone_msg(e))
        try:
            n = os.fstat(fd).st_size
            if e.get("gr") and e.get("bs") is not None and e["bs"] < n:
                n = e["bs"]                    # a grown picture, as Undoer.change reads it
            return digest_fd(fd, n), n
        finally:
            os.close(fd)

    def _room(self, fs, obj, n, held=False):
        """Would the go-back have room to write this deleted file back?  On a disk that cannot clone (ext4 for one) a
        put-back of a deleted file is a new file written from the kept copy, so it needs room; on a full disk the
        go-back puts nothing back for it and names it, "the disk is full".  The room each such file takes is counted
        in the order the go-back writes them, against the room free on that disk now PLUS the room the same go-back
        gave back before it, by taking away a file made after the time (_gave_back).  The go-back runs newest first,
        so on a full disk that is the usual order: what a build made goes before what it deleted comes back (gate
        28 Nov: the preview named a 60 KB file "the disk is full" that the go-back then put back whole, ok).
        A file that would not fit is named with ROOM_WHY, as the go-back would name it; one that would not fit only
        where a change before it writes a file smaller, whose room is not counted, with ROOM_MAYBE_WHY.  A disk that
        clones (btrfs, XFS) takes no room for it; neither does a name given back to a file still there (a link), so
        those never come here."""
        if fs.cow:
            return
        need = n
        if not obj.startswith("P"):
            try:
                need = X.need_bytes(os.stat(obj_path(obj), dir_fd=fs.sfd))     # a kept copy with holes is copied with them
            except OSError:
                pass
        free = fs.free() + self.freed.get(fs.mnt, 0)
        had = self.need.get(fs.mnt, 0)
        if had + need > free:
            why = (ROOM_MAYBE_WHY if fs.mnt in self.shrunk else ROOM_UNSURE_WHY if fs.mnt in self.unsure
                   else HELD_ROOM_WHY if held else ROOM_WHY)
            raise Refuse(why % room_pair(need, free - had))
        self.need[fs.mnt] = had + need

    def _change_room(self, fs, st, hx, obj, n, path):
        """The room a change takes on a disk that cannot clone, counted for the put-backs after it (the preview left
        it out, so it could say a deleted file fits that the go-back then named "the disk is full").  The real one
        (Undoer.change) first keeps a copy of how a file over SMALL is now, unless that copy is kept already: when the
        room free less the copy is at least fs.floor, or fs.floor // 4 after relieve() lets go of in-between versions;
        with less it keeps none and names the file as one it cannot take back.  Then Undoer.fits counts the room
        writing the older version over the file takes (sysx.reserve: room_needed over the stretches of the kept copy
        that hold data, against the file as it is now, the disk's own records of new blocks included) against the
        room free then.  Both are counted here, in the go-back's order, the second with that very count
        (_write_room), against the room _room counts against (gate 29 Nov: counting only how much bigger the file
        comes back, the preview said a file fits that the go-back then left as it was, with growth or growth and one
        block free, on ext4, ext2 and vfat).  When it does not fit the go-back leaves the file as it is and names
        it; the preview names it the same way, with the same numbers (CHANGE_ROOM_WHY).  Where relieve() would
        run, how much it lets go of is not known here, so this file and a later one on that disk that would not fit
        are said as "may not fit" (CHANGE_ROOM_UNSURE_WHY, ROOM_UNSURE_WHY); so are they where a change before it
        writes a file smaller, whose room is not counted either (CHANGE_ROOM_MAYBE_WHY, ROOM_MAYBE_WHY)."""
        self.settle(fs)                        # the room free as the go-back reads it: the disk written out first
        free = fs.free() + self.freed.get(fs.mnt, 0) - self.need.get(fs.mnt, 0)
        real = not isinstance(st, _VSt)
        cur = X.need_bytes(st) if real else (st.st_size or 0)
        spend = 0
        if (st.st_size or 0) > SMALL:
            kept = False
            if real:
                try:
                    kept = S.shadow.get(fs.tag + bytes.fromhex(hx)) == sig_of(st)
                except (TypeError, ValueError):
                    kept = False
            if not kept:
                if free - cur < fs.floor:
                    self.unsure.add(fs.mnt)    # relieve() runs first: the room it lets go of is not counted
                if free - cur >= fs.floor // 4:
                    spend += max((self._copy_room(path, fs.type) if real else None) or 0, cur)   # the copy is kept: its room on the disk
                    spend += X.sync_slack(fs.sfd, fs.type)   # and what writing that copy out may take (sysx.sync_slack)
        need = self._write_room(fs, st, obj, n, path) if real else None
        if need is None:                       # only in this picture (or not to be opened): what a bigger version adds
            new = n
            if not obj.startswith("P"):
                try:
                    new = X.need_bytes(os.stat(obj_path(obj), dir_fd=fs.sfd))     # written with its holes
                except OSError:
                    pass
            need = max(0, new - cur)
        if need > free - spend:                # Undoer.fits refuses: the file is left as it is, named
            if spend:
                self.need[fs.mnt] = self.need.get(fs.mnt, 0) + spend   # the copy is still kept first
            why = (CHANGE_ROOM_MAYBE_WHY if fs.mnt in self.shrunk else
                   CHANGE_ROOM_UNSURE_WHY if fs.mnt in self.unsure else CHANGE_ROOM_WHY)
            raise Refuse(why % room_pair(need, max(0, free - spend)))
        spend += need
        if spend:
            self.need[fs.mnt] = self.need.get(fs.mnt, 0) + spend

    def _copy_room(self, path, kind):
        """The room the copy the go-back keeps of the file at path takes on its disk (sysx.copy_room: its data in
        whole blocks and the blocks of block numbers that copy keeps).  Only read.  None when it cannot be opened."""
        s = self.state(path)
        if s[0] != "real":
            return None
        rd, rn = os.path.split(s[1])
        try:
            fd = os.open(rn, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=self.dirfd(rd or "/"))
        except OSError:
            return None
        try:
            return X.copy_room(fd, kind)
        except OSError:
            return None
        finally:
            os.close(fd)

    def _write_room(self, fs, st, obj, n, path):
        """The room the go-back's own count (Undoer.fits, sysx.reserve) gives for writing the kept version over the
        file at path as it is now: sysx.room_needed over sysx.write_spans, the very numbers it refuses with.  Only
        read, never written.  None when the file there cannot be opened to count it, or is not the file looked at."""
        s = self.state(path)
        if s[0] != "real":
            return None
        rd, rn = os.path.split(s[1])
        try:
            fd = os.open(rn, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=self.dirfd(rd or "/"))
        except OSError:
            return None
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(now.st_mode):
                return None
            if obj.startswith("P"):
                return X.room_needed(fd, X.write_spans(n))
            src = os.open(obj_path(obj), os.O_RDONLY | os.O_CLOEXEC, dir_fd=fs.sfd)
            try:
                return X.room_needed(fd, X.write_spans(min(os.fstat(src).st_size, n), src))   # n: a grown picture's bs
            finally:
                os.close(src)
        except OSError:
            return None
        finally:
            os.close(fd)

    def _gave_back(self, st):
        """A file this go-back takes away gives its room back to its disk when that name is its only one: a file with
        a second name (a hard link, or the store's own name for it) keeps its room, and so does a thing that is only
        in this picture.  Counted, never more than the file holds on the disk, for the room check of the put-backs
        after it (_room).  Not known here: a program that still holds the file open keeps its room until it closes
        it; then the go-back names a file the preview said would fit, "the disk is full", and loses nothing."""
        if isinstance(st, _VSt) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return
        fs = S.by_dev.get(st.st_dev)
        if fs is None or fs.cow:
            return
        self.freed[fs.mnt] = self.freed.get(fs.mnt, 0) + X.need_bytes(st)

    def _put(self, e, k, meta, sha=None, size=0, h=None):
        self.v[e["path"]] = {"k": k, "mode": meta[0], "uid": meta[1], "gid": meta[2], "sha": sha, "size": size,
                             "h": h or e.get("h"), "target": e.get("target") if k == "link" else None}

    # -- each kind of line, as Undoer does it, without the write
    def create(self, e):
        try:
            d, name = self.parent(e["path"])
        except FileNotFoundError:
            return
        st, hx = self.look(d, name)
        if st is None:
            return
        self.may(d, e.get("uid"), st.st_uid)
        if stat.S_ISDIR(st.st_mode) or not self.same(e, hx):
            raise Refuse("a different thing is there now")
        s = self.state(e["path"])
        if s[0] == "real":
            if e.get("n") in self.hold and stat.S_ISREG(st.st_mode):
                self.held[e["path"]] = (s[1], st, hx)   # set aside, not unlinked: its room stays taken (_set_aside)
            else:
                self._gave_back(st)            # the go-back unlinks it: its room is free for the put-backs after it
        self._uncount(e["path"])
        self.took[e["path"]] = s[1] if s[0] == "real" else None
        self.v[e["path"]] = None
        self.rep["removed"] += 1
        self.cleared.add(e["path"])
        self.moved.pop(e["path"], None)     # a thing moved here and then taken away did not end elsewhere

    def mkdir(self, e):
        try:
            d, name = self.parent(e["path"])
        except FileNotFoundError:
            return
        st, hx = self.look(d, name)
        if st is None:
            return
        self.may(d, e.get("uid"), st.st_uid)
        if not stat.S_ISDIR(st.st_mode) or not self.same(e, hx):
            raise Refuse("a different thing is there now")
        if not self._empty(e["path"]):
            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY))
        s = self.state(e["path"])
        self.took[e["path"]] = s[1] if s[0] == "real" else None
        self.v[e["path"]] = None
        self.rep["removed"] += 1
        self.cleared.add(e["path"])
        self.moved.pop(e["path"], None)     # a thing moved here and then taken away did not end elsewhere

    def rmdir(self, e):
        d, name = self.parent(e["path"])
        meta = e.get("meta") or [0o40755, 0, 0]
        self.may(d, meta[1])
        self.may_attrs(d, meta, e.get("x"))
        st, hx = self.look(d, name)
        if st is not None:
            if stat.S_ISDIR(st.st_mode):
                return
            raise Refuse("something else is there now")
        self._put(e, "dir", meta)
        self.rep["folders"] += 1

    def delete(self, e):
        d, name = self.parent(e["path"])
        meta = e.get("meta")
        self.may(d, meta[1] if meta else None)
        self.may_attrs(d, meta, e.get("x"))
        meta = meta or [0o100644, 0, 0]
        st, hx = self.look(d, name)
        if st is not None:
            if self.same(e, hx):
                fix = self.kept_moved(e, st, hx)
                if fix is not None:
                    self.change(fix)
                return
            raise Refuse("something else is there now")
        if self._take_back_held(e, d, name):
            return
        fs = fs_by_mnt(e["fs"])
        k = e.get("k", "f")
        if k in ("l", "o"):
            self._put(e, "link" if k == "l" else "node", meta)
            self.rep["restored"] += 1
            return
        obj = e.get("obj")
        if not obj:
            raise Refuse(e.get("why") or "it was gone before a copy could be kept")
        root = (e["fs"], root_of(e["fs"], e["h"]))
        if e.get("linked") or (obj.startswith("c:") and kept_relink(e)):
            sha, later = None, None
            if e.get("linked"):
                fd = oread(fs, fs.tag + bytes.fromhex(e["h"]))
                if fd is not None:
                    try:
                        st_ = os.fstat(fd)
                        # A file with no name left (a program still holds it after its delete) cannot be given a
                        # name back: the go-back's linkat says ENOENT and it puts back the kept picture, naming it
                        # when that may be behind (STALE_WHY).  The preview does the same, not plan the held bytes
                        # and say nothing (sk-late-false row, true_behind preview, 4 Dec: main rc 0, go-back rc 1).
                        if st_.st_nlink > 0:
                            n = st_.st_size
                            later = kept_later(st_, e)
                            sha = digest_fd(fd, n)
                    finally:
                        os.close(fd)
            if sha is None and obj.startswith("c:") and kept_relink(e):
                sha, n = self._sha_obj(fs, obj, e)
            if sha is not None:
                self._put(e, "file", meta, sha, n)
                self.shas[root] = (sha, n)
                if e.get("drift"):
                    self.touched.add(e["path"])
                    raise Differs(DRIFT_WHY % (" (from " + time.strftime("%H:%M", time.localtime(e["drift"][1] / 1e9)) + ")"))
                if later:
                    self.touched.add(e["path"])
                    raise Differs(later)
                self.rep["restored"] += 1
                self.rep["bytes"] += e.get("size") or 0
                self.touched.add(e["path"])
                return
        if self.alive.get(root) is not None:
            self._put(e, "file", meta, *self.shas[root])
            self.rep["restored"] += 1
            self.touched.add(e["path"])
            if e.get("stale") and not e.get("pic_at"):   # pic_at: checked exact at the bookmark (pic_at_mark)
                raise Notice(STALE_WHY)
            return
        why = kept_vouch(fs, obj) or nv_why(e)
        if why:
            raise Refuse(why)
        later = None
        if obj.startswith("c:"):
            try:
                later = kept_later(os.stat(obj_path(obj), dir_fd=fs.sfd, follow_symlinks=False), e)
            except OSError:
                pass
        sha, n = self._sha_obj(fs, obj, e)
        self._room(fs, obj, n, e["path"] in self.held)     # a new file is written: is there room on this disk?
        self._put(e, "file", meta, sha, n)
        self.alive[root] = True
        self.shas[root] = (sha, n)
        self.touched.add(e["path"])
        if later:
            raise Differs(later)
        self.rep["restored"] += 1
        self.rep["bytes"] += e.get("size") or 0
        if e.get("stale") and not e.get("pic_at"):   # pic_at: checked exact at the bookmark (pic_at_mark)
            raise Notice(STALE_WHY)

    def change(self, e):
        d, name = self.parent(e["path"])
        st, hx = self.look(d, name)
        if st is None:
            raise Refuse("it is not there any more")
        self.may(d, e.get("uid"), st.st_uid)
        if not self.same(e, hx):
            raise Refuse("a different file is there now")
        obj = e.get("before")
        if not obj:
            raise Refuse(NO_BEFORE_OFF if e.get("off") else LOST_WHY)
        fs = fs_by_mnt(e["fs"])
        why = kept_vouch(fs, obj, e.get("bs")) or nv_why(e)     # named as the go-back names it
        if why:
            raise Refuse(why)
        if not stat.S_ISREG(st.st_mode):
            raise Refuse("a different thing is there now")
        sha, n = self._sha_obj(fs, obj, e)
        if not fs.cow:
            self._change_room(fs, st, hx, obj, n, e["path"])   # the copy it keeps first, and the room the write takes
        if (st.st_size or 0) > n and not fs.cow:
            self.shrunk.add(fs.mnt)            # it is written smaller: the room that frees is not counted (_room)
        # the file there already holds these very bytes: counted apart (`held`), as Undoer.change counts it when the
        # go-back runs (VM 115 gate, 2 Dec: back to M2 the preview said restored=5, every row already as it was, and
        # the go-back said restored=0)
        s = self.state(e["path"])
        if s[0] == "v":
            held = s[1].get("k") == "file" and s[1].get("sha") == sha and (s[1].get("size") or 0) == n
        else:
            held = s[0] == "real" and self._holds(s[1], {"sha": sha, "size": n})
        self._put(e, "file", [st.st_mode, st.st_uid, st.st_gid], sha, n, h=hx)
        if held:
            self.rep["held"] = self.rep.get("held", 0) + 1
        else:
            self.rep["restored"] += 1
            self.rep["bytes"] += n
        self.touched.add(e["path"])

    def rename(self, e):
        sd, sname = self.parent(e["to"])
        st, hx = self.look(sd, sname)
        if st is None:
            raise Refuse("it is not where it was moved to any more")
        self.may(sd, e.get("uid"), st.st_uid)
        if not self.same(e, hx):
            raise Refuse("a different thing is there now")
        dd, dname = self.parent(e["path"])
        self.may(dd, e.get("uid"), st.st_uid)
        st2, _ = self.look(dd, dname)
        if st2 is not None:
            raise Refuse("something else is at the old place now")
        s = self.state(e["to"])
        moved = {"k": "real", "at": s[1]} if s[0] == "real" else s[1]
        pre = e["to"].rstrip("/") + "/"
        for q in [q for q in self.v if q.startswith(pre)]:          # what this go-back made inside it moves with it
            self.v[e["path"].rstrip("/") + "/" + q[len(pre):]] = self.v.pop(q)
            if q in self.took:
                self.took[e["path"].rstrip("/") + "/" + q[len(pre):]] = self.took.pop(q)
        self.v[e["path"]] = moved
        self.v[e["to"]] = None
        self.rep["renamed"] += 1
        self.moved_to(e["to"], e["path"])

    def attr(self, e):
        d, name = self.parent(e["path"])
        st, hx = self.look(d, name)
        if st is None:
            raise Refuse("it is not there any more")
        uid = self.cred[0]
        if uid != 0:
            b, a = e.get("before"), e.get("after")
            if e["op"] == "xattr":
                if st.st_uid != uid or e.get("uid") != uid or any(
                        not k.startswith(("user.", "system.posix_acl_")) for k in list(b or {}) + list(a or {})):
                    raise NeedSudo()
            elif not (b and a and b[1] == a[1] == uid == st.st_uid and b[2] == a[2]):
                raise NeedSudo()
        if not self.same(e, hx):
            raise Refuse("a different thing is there now")
        self.rep["attrs"] += 1
        if stat.S_ISDIR(st.st_mode):
            self.rep["attrs_folders"] += 1
        b = e.get("before")
        if e["op"] == "attr" and isinstance(b, list) and len(b) >= 3:
            # what the real one does (set_meta), kept in the picture so the plan can say it (a checker on 52b1765,
            # a file moved away and back with a chmod between was "left as it is" while its permissions
            # were put back; a chmod alone was not in the plan at all).  Lines come newest first: the oldest wins.
            s = self.state(e["path"])
            if s[0] == "v":
                s[1].update(mode=(s[1]["mode"] & ~0o7777) | (b[0] & 0o7777), uid=b[1], gid=b[2])
            elif s[0] == "real":
                self.meta[s[1]] = [b[0], b[1], b[2]]

    xattr = attr

    def plan(self, cred, seen):
        """Per place this go-back would touch, what is there when it ends.  Places in a folder the caller cannot
        open are left out (the reply counts them, as the real go-back counts them)."""
        out = []

        def listable(d):
            s = self.state(d)
            if s[0] == "v" and s[1]["k"] == "dir":         # a folder this go-back makes again: as it was kept
                x = s[1]
                return (x["uid"] == cred[0] or (x["mode"] & 0o004) or (x["gid"] in (cred[1] or []) and x["mode"] & 0o040)) \
                    and listable(os.path.dirname(d))
            return can_list(cred, s[1] if s[0] == "real" else d, seen)    # gone at the end: as it is now
        # where each thing that is moved is on the disk now -> where it ends: a place a thing leaves is said by
        # that thing's own "moved back: ... (from PLACE)", not as a thing taken away (a checker on
        # 195fba9: the window counted the old place of a moved folder as "a thing made after that time taken away")
        leaves = {x["at"]: p for p, x in self.v.items() if x is not None and x["k"] == "real" and x["at"] != p}
        for p in sorted(self.v):
            if cred[0] != 0 and not listable(os.path.dirname(p)):
                continue
            x = self.v[p]
            if x is None:
                at = self.took.get(p)
                if at is not None and at != p and at not in self.v:
                    # a thing made after the time, taken away from where it is NOW: a folder this go-back moves was
                    # carrying it, and the picture holds it under the folder's old place, where nothing is now
                    p = at
                row = {"path": p, "after": "nothing"}
                if not os.path.lexists(p):
                    row["same"] = True      # nothing there now and nothing after: a place a thing passed through
                elif p in leaves:
                    row["moved"] = leaves[p]    # the thing here now is moved back to there
                out.append(row)
            elif x["k"] == "real":
                row = {"path": p, "after": "moved back", "from": x["at"]}
                if x["at"] == p:
                    row["same"] = True      # moved away and back in this stretch: it ends where it is now, untouched
                else:
                    a = os.path.dirname(p)
                    while a not in ("/", ""):
                        y = self.v.get(a)
                        if y is not None and y["k"] == "real":
                            if y["at"].rstrip("/") + p[len(a):] == x["at"]:
                                row["with"] = a     # it rides inside that folder with its own name: the folder's move
                            break
                        a = os.path.dirname(a)
                try:
                    st = os.lstat(x["at"])
                    if stat.S_ISDIR(st.st_mode):
                        row["folder"] = True        # the promise says a folder here, not a file
                    elif stat.S_ISREG(st.st_mode):
                        fd = X.open_ro(x["at"], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
                        try:
                            if self._theirs(fd):     # never the SHA-256 of another account's file
                                row["sha256"] = digest_fd(fd, st.st_size)
                        finally:
                            os.close(fd)
                except OSError:
                    pass
                out.append(row)
            elif x["k"] == "file":
                row = {"path": p, "after": "file", "sha256": x["sha"], "size": x["size"]}
                if x["sha"] is None and x.get("h"):
                    row["h"] = x["h"]           # kept by link: which file it is (a stopped go-back's list, gb_differs)
                if self._holds(p, x):
                    # the file there now already holds those bytes (Linux run on VM 119, 23 Nov: after `sk undo 25`
                    # had put log.txt back, the preview still said "put back: log.txt").  Words only: the go-back
                    # itself is unchanged.
                    row["holds"] = True
                out.append(row)
            elif x["k"] == "dir":
                out.append({"path": p, "after": "folder"})
            else:
                row = {"path": p, "after": x["k"]}
                if x.get("target") is not None:
                    row["target"] = x["target"]
                out.append(row)
        self._plan_settings(out, cred, listable)
        # in name order, the settings-only rows too (VM 119, 23 Nov: keep.sh's settings line came last, after the
        # folders); the promise is keyed by place, so the order changes nothing it holds
        out.sort(key=lambda r: r["path"])
        return out

    def _theirs(self, fd):
        """Is the file open on fd a plain file of the person asking (or is the asker root)?  The preview reads a file
        by its name after its place was checked (may), so another account's file renamed onto that name in between is
        opened here; what it holds is never compared or hashed for someone it is not theirs (two-account Linux row
        tests/linux/check-linux-shared-preview.py, 6 Dec, way S: a right guess of root's 0600 file said "already
        holds those bytes", a wrong one did not; the Linux shape of mac-shared A9)."""
        st = os.fstat(fd)
        return stat.S_ISREG(st.st_mode) and (self.cred[0] == 0 or st.st_uid == self.cred[0])

    def _holds(self, p, x):
        """Does the regular file at p now hold exactly the kept bytes x (same size, same SHA-256)?  Never for a file
        that is not the asker's (_theirs)."""
        try:
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode) or st.st_size != x.get("size"):
                return False
            fd = X.open_ro(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
            try:
                if not self._theirs(fd):
                    return False
                return digest_fd(fd, st.st_size) == x.get("sha")
            finally:
                os.close(fd)
        except OSError:
            return False

    def _plan_settings(self, out, cred, listable):
        """The owner/permissions lines this go-back puts back (self.meta), said on the row of the place the thing ends
        at: [[what, now, after], ...] under "settings"; a thing nothing else happens to gets its own row ("same":
        its bytes, or the folder, stay as they are)."""
        if not self.meta:
            return
        fin = {x["at"]: p for p, x in self.v.items() if x is not None and x["k"] == "real"}
        byp = {r["path"]: r for r in out}
        for q, want in sorted(self.meta.items()):
            p = fin.get(q)
            a = q
            while p is None and a not in ("/", ""):
                a = os.path.dirname(a)
                if a in fin:
                    p = fin[a].rstrip("/") + q[len(a):]      # it rides inside a folder this go-back moves
            if p is None:
                if q in self.v and not (byp.get(q) or {}).get("holds"):
                    continue                # the thing there now is taken away or written over: said by its own row
                # a file that already holds its bytes stays the file it is (written again in place), and the line
                # puts its owner or permissions back: said on its row (round 8: it was "already as it was"
                # while the go-back changed its permissions)
                p = q
            if cred[0] != 0 and not listable(os.path.dirname(p)):
                continue
            try:
                st = os.lstat(q)
            except OSError:
                continue
            ch = meta_change(st, want)
            if not ch:
                continue
            r = byp.get(p)
            if r is not None:
                r["settings"] = ch
                continue
            if stat.S_ISDIR(st.st_mode):
                row = {"path": p, "after": "folder", "same": True, "settings": ch}
            elif stat.S_ISREG(st.st_mode):
                row = {"path": p, "after": "file", "same": True, "settings": ch}
                try:
                    fd = X.open_ro(q, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
                    try:
                        if self._theirs(fd):         # never the SHA-256 of another account's file
                            row["sha256"] = digest_fd(fd, st.st_size)
                    finally:
                        os.close(fd)
                except OSError:
                    pass
            else:
                continue
            out.append(row)
            byp[p] = row


def _owner_words(uid, gid):
    import grp, pwd
    try:
        u = pwd.getpwuid(uid).pw_name
    except (KeyError, OverflowError, TypeError):
        u = str(uid)
    try:
        g = grp.getgrgid(gid).gr_name
    except (KeyError, OverflowError, TypeError):
        g = str(gid)
    return "%s:%s" % (u, g)


def meta_change(st, want):
    """What putting [mode, uid, gid] back (set_meta) changes on the thing st is: [[what, now, after], ...]."""
    out = []
    if (st.st_mode & 0o7777) != (want[0] & 0o7777):
        out.append(["permissions", "%04o" % (st.st_mode & 0o7777), "%04o" % (want[0] & 0o7777)])
    if (st.st_uid, st.st_gid) != (want[1], want[2]):
        out.append(["owner", _owner_words(st.st_uid, st.st_gid), _owner_words(want[1], want[2])])
    return out


def set_meta(fd, meta, x, p=None):
    p = p or "/proc/self/fd/%d" % fd
    os.chown(p, meta[1], meta[2])
    os.chmod(p, meta[0] & 0o7777)
    for k, v in (x or {}).items():
        try:
            os.setxattr(p, k, base64.b64decode(v))
        except OSError:
            pass


def net_out(ents):
    """Things made AND removed inside the stretch being undone did not exist before it: leave them be.
    A name given to a file that was already there (a hard link; our own put-backs are written that way) and
    taken away again at the same place is left be too, when nothing else happened to that file in the stretch.
    A folder is left be only when nothing that still has to be undone happened inside it while it was there:
    a thing that passed through it needs the folder back for a moment to come back itself."""
    drop = ("create", "delete", "mkdir", "rmdir", "change", "attr", "xattr", "rename")
    by = {}
    for e in sorted(ents, key=lambda e: e["n"]):
        if e.get("h"):
            by.setdefault((e.get("fs"), e["h"]), []).append(e)
    gone, pair = set(), set()
    for k, lst in by.items():
        cd = [e for e in lst if e["op"] in ("create", "delete", "mkdir", "rmdir")]
        if not cd or cd[0]["op"] not in ("create", "mkdir"):
            continue
        if 2 * sum(1 for e in cd if e["op"] in ("create", "mkdir")) != len(cd):
            continue
        if not cd[0].get("link"):
            gone.add(k)
        elif len(cd) == len(lst) and len({e.get("path") for e in cd}) == 1:
            pair.add(k)
    if not gone and not pair:
        return ents

    def left_be(e):
        k = (e.get("fs"), e.get("h"))
        return bool(e.get("h")) and e["op"] in drop and (k in gone or k in pair)
    spans = {}                                 # a folder that came and went: its place -> (first line, last line, which)
    for k in gone:
        lst = by[k]
        if lst[0]["op"] != "mkdir":
            continue
        for p in {x.get(f) for x in lst for f in ("path", "to")}:
            if p:
                spans.setdefault(p, []).append((lst[0]["n"], lst[-1]["n"], k))
    if spans:
        todo = [e for e in ents if e["op"] in drop and not left_be(e)]
        while todo:
            e = todo.pop()
            for p in (e.get("path"), e.get("to")):
                d = os.path.dirname(p) if p else ""
                while d and d != "/":
                    for a, b, k in spans.get(d, ()):
                        if k in gone and a < e["n"] < b:
                            gone.discard(k)    # it is needed on the way: made again and removed again like the rest
                            todo.extend(x for x in by[k] if x["op"] in drop)
                    d = os.path.dirname(d)
    return [e for e in ents if not left_be(e)]


def late_moves(ents):
    """L1 (the VM 115 gate, 28 Nov, big.bin): a change line can be written after its file's delete line, with its own
    time after the delete's too (1.9 s and 3.8 s on VM 115 under load: the save of a big file keeps its copy before it
    writes its line, and a delete handled meanwhile is written first).  The go-back undoes newest first, so that change
    met no file ("it is not there any more") and the delete then put back the file as it was after the change: the
    very bytes the go-back was asked to take away.  The times cannot tell such a line from a real later change, so the
    test is what cannot happen: once a file's last name is gone (a delete line not marked linked) nothing can change
    that file, and its handle stands for another file only after a line makes it again (create or mkdir: the number
    used anew).  So a change line whose newest earlier line among that handle's creates, mkdirs and last-name deletes
    is a delete was made before that delete, whatever its time.  A delete of one name of a file that lives on
    (linked) ends nothing: a change after it stays where it is.  A handle made again after the delete (a new file
    with the old number) is a new life: its changes stay where they are.
    -> {n of the delete: [the change lines that go right after it, newest first]}"""
    life = {}
    for e in ents:
        if e.get("h") and (e["op"] in ("create", "mkdir") or (e["op"] == "delete" and not e.get("linked"))):
            life.setdefault((e.get("fs"), e["h"]), []).append(e)
    if not life:
        return {}
    for v in life.values():
        v.sort(key=lambda x: x["n"])
    after = {}
    for e in ents:
        if e["op"] != "change" or not e.get("h"):
            continue
        prev = None
        for x in life.get((e.get("fs"), e["h"]), ()):
            if x["n"] >= e["n"]:
                break
            prev = x
        if prev is not None and prev["op"] == "delete":
            after.setdefault(prev["n"], []).append(e)
    return after


def late_changes(ents):
    """ents newest first -> the same lines, each change that late_moves finds made before its file's delete put right
    after that delete, so the go-back undoes it right after the delete is undone (the file is there again)."""
    after = late_moves(ents)
    if not after:
        return ents
    moved = {e["n"] for v in after.values() for e in v}
    out = []
    for e in ents:
        if e["n"] in moved:
            continue
        out.append(e)
        out.extend(after.get(e["n"], ()))
    return out


def can_list(cred, folder, cache=None):
    """Could this caller read the names in this folder by hand? (They can pass through every folder on the
    way and read the last one.) Root always can. Access lists are not counted: when unsure the answer is no.
    Walked one folder at a time and never through a link, so a swapped folder cannot make us say yes."""
    uid, gids = cred
    if uid == 0:
        return True
    if cache is not None and folder in cache:
        return cache[folder]
    parts = [x for x in (folder or "/").split("/") if x]
    ok, fd = True, -1
    try:
        fd = os.open("/", X.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        for i in range(len(parts) + 1):
            st = os.fstat(fd)
            m = st.st_mode
            bits = (m >> 6) & 7 if st.st_uid == uid else (m >> 3) & 7 if st.st_gid in gids else m & 7
            need = 5 if i == len(parts) else 1
            if bits & need != need:
                ok = False
                break
            if i < len(parts):
                if parts[i] in (".", ".."):
                    ok = False
                    break
                nfd = os.open(parts[i], X.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                os.close(fd)
                fd = nfd
    except OSError:
        ok = False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    if cache is not None:
        cache[folder] = ok
    return ok


# ---- a preview is a promise only if the press says where it was not kept (row 13; Windows run 20 finding 154:
# the preview named 10 places and 3 AppData files, the go-back put back 19, and nothing said so).  The preview hands
# back a `promise`: what it said each place will hold, the time it was for and the last diary line it read.  The press
# carries it (the window keeps it; `sk back T --dry-run` prints it for `--as-tried`), and after the go-back each place
# is read again and set against it: where they differ, or where a place changed after the preview, the reply's
# `differs` says so, and why when the diary shows it.  The same text is in skd/daemon.py, skd/win.py and skd/mac.py.
PROMISE_MAX = 60000          # longer than this is not carried (the window's request must stay small); said so
# Signed, and for one caller (red-team R3, 26 Nov: an unsigned promise was base64 of zlib JSON, so an ordinary user
# could write one naming /etc/shadow or a file in another user's 0700 folder, and the root service, measuring each
# place after the go-back, told them whether it was there and the first 12 hex digits of its SHA-256; R4: naming
# /proc/kmsg left the main loop stuck in that read for good).  The key lives only in this process: a preview made
# before ScriptKitty last started is not checked, and says so.
PROMISE_KEY = os.urandom(32)


def _promise_mac(body):
    import hmac
    return hmac.new(PROMISE_KEY, body.encode(), hashlib.sha256).hexdigest()[:32]


def promise_token(t, only, upto, plan, not_paths, left_paths, uid=None):
    """-> the preview's promise as one short string, or None when it is too long to carry.  uid: the caller it is for
    (promise_read takes it from that caller only)."""
    import base64, zlib
    p = {}
    for x in plan:
        a, sha = x.get('after'), x.get('sha256')
        p[str(x.get('path'))] = ('d' if a == 'moved back' and x.get('folder') else    # a folder moved back
                                 ('f:' + sha[:16]) if a in ('file', 'moved back') and sha else
                                 'f' if a in ('file', 'moved back') else 'n' if a == 'nothing' else
                                 'd' if a == 'folder' else 'o')
    for q in not_paths:
        p.setdefault(str(q), 'x')
    for q in left_paths:
        p.setdefault(str(q), 'l')
    raw = json.dumps({'v': 2, 't': float(t), 'only': only, 'u': upto, 'w': uid, 'p': p}, separators=(',', ':'),
                     sort_keys=True)
    body = 'p2.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')
    tok = body + '.' + _promise_mac(body)
    return tok if len(tok) <= PROMISE_MAX else None


def promise_read(tok, uid=None):
    """-> the promise ({'t', 'only', 'u', 'w', 'p'}) or None when it is not one this service made for this caller
    (signed with PROMISE_KEY, for `uid`): a promise made up by hand, or another user's, is never read (R3)."""
    import base64, hmac, zlib
    if not isinstance(tok, str) or not tok.startswith('p2.') or len(tok) > PROMISE_MAX or tok.count('.') != 2:
        return None
    body, mac = tok.rsplit('.', 1)
    if not hmac.compare_digest(mac.encode(), _promise_mac(body).encode()):
        return None
    try:
        b = body[3:]
        j = json.loads(zlib.decompress(base64.urlsafe_b64decode(b + '=' * (-len(b) % 4)), bufsize=1 << 20))
    except Exception:
        return None
    if not (isinstance(j, dict) and isinstance(j.get('t'), (int, float)) and isinstance(j.get('u'), int)
            and isinstance(j.get('p'), dict)) or j.get('w') != uid:
        return None
    return j


def promise_ties(pv, t, only):
    """Is this press the go-back that preview was for (the same time, the same folder)?"""
    return bool(pv) and t is not None and abs(float(pv['t']) - float(t)) < 1.0 and (pv.get('only') or None) == (only or None)


def _may_read(cred, st):
    """Could this caller read this file by hand (its own bits, its group's, everyone's)?  Root always can."""
    uid, gids = cred
    if uid == 0:
        return True
    m = st.st_mode
    return bool(m & 0o400 if st.st_uid == uid else m & 0o040 if st.st_gid in gids else m & 0o004)


def promise_measure(path, cred=(0, ())):
    """What a place holds now: 'n' nothing, 'd' a folder, 'f:<SHA-256, 16>' a file, 'o' anything else; None: not
    looked at, because this caller could not have looked by hand (the folder it is in is not theirs to list, or the
    file is not theirs to read; R3).  The file is opened without following a link and without waiting (a file whose
    read waits, like /proc/kmsg, is 'o'; R4), and it is judged by what was opened, not by its name."""
    import stat
    if cred[0] != 0 and not can_list(cred, os.path.dirname(path.rstrip('/')) or '/'):
        return None
    try:
        st = os.lstat(path)
    except OSError:
        return 'n'
    if stat.S_ISDIR(st.st_mode):
        return 'd'
    if not stat.S_ISREG(st.st_mode):
        return 'o'
    try:
        fd = X.open_ro(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    except OSError:
        return 'o'
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return 'o'
        if not _may_read(cred, fst):
            return None
        h = hashlib.sha256()
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            h.update(b)
    except OSError:
        return 'o'
    finally:
        os.close(fd)
    return 'f:' + h.hexdigest()[:16]


def _promise_said(c, future):
    if c.startswith('f:'):
        return ('it would hold the version with SHA-256 %s' % c[2:14]) if future else ('it holds a file with SHA-256 %s' % c[2:14])
    return {'f': ('it would be put back' if future else 'it holds a file'),
            'n': ('it would be taken away' if future else 'nothing is there'),
            'd': ('a folder would be made again' if future else 'it is a folder'),
            'x': 'it would not be put back', 'l': 'it would be left as it is'}.get(
        c, 'it would be put back' if future else 'it holds something else')


def promise_differs(pv, sel, nr, later, key=lambda p: p, measure=promise_measure):
    """After the press.  pv: the promise; sel: {key(place): place} the press took in; nr: {place: why} it did not put back;
    later: {place: time} of the first diary line after the preview (pv['u']) up to the press's start (the last line
    before it wrote any).
    -> [{'path', 'say'}], one per place where the press did not do what the preview said, or where the place changed
    after the preview; [] when they agree (then nothing more is said)."""
    def hm(t):
        return time.strftime('%H:%M:%S', time.localtime(t))
    out = []
    nrk = {key(p): w for p, w in nr.items()}
    lk = {key(p): t for p, t in later.items()}
    seen = set()
    for p, c in sorted(pv['p'].items()):
        k = key(p)
        seen.add(k)
        ch = lk.get(k)
        name = os.path.basename(p.replace('\\', '/').rstrip('/')) or p
        why_ch = (' It changed at %s, after the preview.' % hm(ch)) if ch is not None else ''
        if c == 'x':
            if k in sel and k not in nrk:
                out.append({'path': p, 'say': '%s: the preview said it would not be put back; the go-back put it back.%s'
                            % (name, why_ch)})
            elif ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was not put back, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        if c == 'l':
            if ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was left as it is, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        got = measure(p)
        if got is None:
            continue                    # not this caller's to look at (promise_measure): nothing is said of it
        same = got == c or (c == 'f' and got.startswith('f:'))
        if not same:
            why = why_ch or ((' It was not put back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else ' Why is not known.')
            out.append({'path': p, 'say': '%s: the preview said %s; now %s.%s' % (
                name, _promise_said(c, True), _promise_said(got, False), why)})
        elif ch is not None:
            out.append({'path': p, 'say': '%s changed at %s, after the preview; the go-back put it back as the preview '
                                          'said, so that later change was undone too.' % (name, hm(ch))})
    for k in sorted(set(sel) - seen):
        ch, q = lk.get(k), sel[k]
        if ch is None and k not in nrk:
            continue                # in the press's selection but not changed since the preview: nothing to say
        name = os.path.basename(str(q).replace('\\', '/').rstrip('/')) or str(q)
        tail = ('the go-back could not put it back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else 'the go-back took it in too.'
        if ch is not None:
            out.append({'path': q, 'say': '%s was not in the preview: it changed at %s, after the preview; %s' % (name, hm(ch), tail)})
        else:
            out.append({'path': q, 'say': '%s was not in the preview, and why is not known; %s' % (name, tail)})
    return out


def promise_ctl(req, cred, sel, rep, dry, n_press, left_why=None, scan=None):
    """Row 13: a dry run hands back its promise; a go-back that carries one says where it did not keep it.
    scan: the go-back's BackScan (the bookmark's time and the lines after the promise, without reading the diary)."""
    ents = None
    T = req.get("t")
    if req.get("mark") is not None:
        if scan is not None:
            T = scan.mt
        else:
            ents = read_journal()
            T = next((e["t"] for e in ents if e["n"] == int(req["mark"])), None)
    if T is None:
        return
    if dry:
        tok = promise_token(T, req.get("only"), S.seq, rep.get("plan") or [],
                            [x["path"] for x in rep.get("not_restored") or [] if isinstance(x, dict) and x.get("path")], [],
                            uid=cred[0])
        if tok:
            rep["promise"] = tok
        return
    pv = promise_read(req.get("promise"), cred[0])
    if pv is None:
        if req.get("promise") is not None:
            rep["promise_unchecked"] = ("that preview was not made for you by ScriptKitty since it last started (or could "
                                        "not be read), so the go-back was not checked against it. Run the preview again "
                                        "to have it checked")
        return
    if not promise_ties(pv, T, req.get("only")):
        rep["promise_unchecked"] = ("that preview was not of this go-back (another time or folder), so the go-back was "
                                    "not checked against it")
        return
    mine_only = cred[0] != 0

    def mine(e):
        m = e.get("meta") if isinstance(e.get("meta"), list) and len(e["meta"]) > 1 else [None, None]
        return not mine_only or cred[0] in (e.get("uid"), m[1], (WHO.ids.get(e.get("w")) or {}).get("uid"))
    places = {}
    for e in sel:
        if e.get("op") not in DATA_OPS:
            continue
        if not mine(e):
            continue                # a place of another person's: never named to this one
        for p in (e.get("path"), e.get("to")):
            if isinstance(p, str):
                places[p] = p
    later = {}
    if scan is not None and scan.pv_u == pv["u"]:
        src = scan.later
    else:
        src = ents if ents is not None else iter_journal()
    for e in src:
        if pv["u"] < e["n"] <= n_press and e.get("op") in DATA_OPS and mine(e):
            for p in (e.get("path"), e.get("to")):
                if isinstance(p, str):
                    later.setdefault(p, e["t"])
    nr = {x["path"]: x.get("why") for x in rep.get("not_restored") or []
          if isinstance(x, dict) and isinstance(x.get("path"), str)}
    for p, why in (left_why or {}).items():
        nr.setdefault(p, why)          # left alone on purpose (the package list): the reason, not "not known"
    d = promise_differs(pv, places, nr, later, measure=lambda p: promise_measure(p, cred))
    if d:
        rep["differs"] = d


GONE_OF = {"create": "delete", "mkdir": "rmdir"}


def never_gone(ents, jall):
    """The go-back's guard for things that were never really gone (VM gate, 2 Dec: a mount over a folder of 2,000
    files, a restart while it was covered, a bookmark, an umount; the go-back to that bookmark removed all 2,000,
    though they were on the disk the whole time).  A first look after a start that could not see under a mount wrote
    the names there down as deleted, and a later look wrote them down as made again.  carry_covered stops new such
    lines; this keeps a diary that already holds them from emptying the folder.
    A create (mkdir) line among ents is left alone when the newest line before it at that place, in the whole diary
    (jall, before the time asked for too), is a delete (rmdir) line that a gap pass wrote ("off": written while the
    service was not running) for the very same thing: same disk, same handle.  A thing really removed and made again
    is another file with another handle, and a delete seen as it happened is no gap pass's, so both are still
    taken away as before.  The create must be a gap pass's line too ("off"): the names a covered folder lost come
    back at a later start's first look, never live.  A live create with the same handle is a go-back's own put-back
    of a file really deleted while the service was stopped (VM gate, 2 Dec, realoff: go back to before the delete,
    then to after it; the guard kept the 3 put-back files, rc 0 with a tree that was not the bookmark's), so undoing
    that put-back still takes them away.  -> the numbers of the create and mkdir lines to leave alone."""
    want = {x["n"] for x in ents if x.get("op") in GONE_OF and x.get("off") and x.get("h")
            and isinstance(x.get("path"), str)}
    out = set()
    if not want:
        return out
    last = {}
    for x in sorted((x for x in jall if isinstance(x.get("n"), int)), key=lambda x: x["n"]):
        if x.get("op") not in DATA_OPS:
            continue
        p = x.get("path")
        if x["n"] in want:
            y = last.get(p)
            if (y is not None and y.get("op") == GONE_OF[x["op"]] and y.get("off") and y.get("h")
                    and y.get("fs") == x.get("fs")
                    and root_of(x.get("fs"), y["h"]) == root_of(x.get("fs"), x["h"])):
                out.add(x["n"])
        for q in (p, x.get("to")):
            if isinstance(q, str):
                last[q] = x
    return out


def run_undo(entries, cred, label, gids=None, db_t=None, swept=False, places=None, before=None, dry=False, scan=None):
    """dry: the same go-back with nothing written (DryUndoer): the reply carries `plan`, what each place holds when
    the go-back ends, and `unplanned`, what this preview did not walk (databases, services); no diary line.
    swept: an ordinary user went back over a stretch of time (no one thing pointed at).  Then somebody else's
    change inside that time is not a refused part: it is left alone, counted in a closing line, and does not
    move the exit code, which answers one question: did everything come back that this caller could have
    changed by hand?  places: the closing line about places nothing is ever kept in (a go-back says it every time)."""
    t0 = time.time()
    # Lines too close to the time asked for to tell which side they are on (pick, EDGE_WHY) are named.  A make there
    # is left out before the made-and-gone pairs are taken out, so a file made just before T and deleted after it is
    # put back, and named, instead of left gone and named nowhere.
    edge = [e for e in entries if e.get("edge") and e["op"] in DATA_OPS]
    en = {e["n"] for e in edge if e["op"] == "create"}
    if en:
        entries = [e for e in entries if e["n"] not in en]
    ents = net_out([e for e in entries if e["op"] not in ("start", "undo", "mark", "held")
                    and not docker_inner(e.get("path"))
                    and not (db_t is not None and e["op"] == "adapter" and e.get("kind") in (DB_LINE, DB_OWN))])
    ents.sort(key=lambda e: -e["n"])
    ents = late_changes(ents)                  # L1: a change written down after its file's delete goes before it
    if not ents and db_t is None and not edge:
        r0 = {"ok": True, "nothing": True, "mark": S.seq, "not_restored": [], "steps": []}
        if dry:
            r0.update(dry=True, plan=[], unplanned=[])
        if places:
            r0["left"] = [places]
        return r0
    U = DryUndoer(cred) if dry else Undoer(cred)
    rep = U.rep
    unplanned = []
    if not dry:
        S.undoing = True
        S.undo_id += 1
        S.cur_undo = S.undo_id
    post, sudo, hidden, seen = [], 0, 0, {}
    left_o, left_db, chg0 = [], [], None       # others' changes left alone; others' database changes; the list asked early
    db_side, first, nr_db = None, None, 0      # how root's database side ended; the reply's first line; its lines so far
    soft, okpath = [], {}                      # put-backs that failed on the first try; place -> diary line that set it right
    if scan is not None:                       # sk back: from the go-back's one pass (BackScan), the diary not held
        U.gone = dict(scan.released)
        if dry:                                # a preview's disks written out on the request's thread already
            U.settled |= getattr(scan, "settled", set())
        kept_there = scan.never_gone(ents)
    else:
        jall = read_journal()
        U.gone = {x.get("ref"): x for x in jall if x["op"] == "released"}
        # things a gap pass wrote down as gone and then as made again, though they never left the disk: not taken
        # away, and not "made after the time asked for" either (their own changes are put back as any file's)
        kept_there = never_gone(ents, jall)
        del jall
    made = {(x.get("fs"), x["h"]) for x in entries if x["op"] == "create" and x.get("h") and not x.get("link")
            and x["n"] not in kept_there}
    # a file made inside this stretch and taken away by its own create line: its changes are not put back first
    # (VM 119, 23 Nov: out.txt, made and written by the agent, was written back to empty and counted in "Put back 4
    # files" while the preview said only "taken away: out.txt")
    made_here = {(x.get("fs"), x["h"]) for x in ents if x["op"] == "create" and x.get("h") and not x.get("link")
                 and x["n"] not in kept_there}
    # A file a go-back made (its create line is ScriptKitty's own, a name given to a file it already holds) and changed
    # since is taken away by that create line when this go-back reaches it.  When an older delete line here puts the
    # same place back, writing the change back first is a second full copy of a file about to go, and it was counted
    # as a second file put back (VM 115, 1 Dec: rm, go-back, dd in place, go-back said "Put back 2 files (41.9 MB)"
    # for the one data.bin while its preview planned one path).  A file given another name since keeps its changes.
    own_made, names_of = {}, {}
    for x in ents:
        if x["op"] == "create" and x.get("h"):
            k_ = (x.get("fs"), x["h"])
            names_of.setdefault(k_, set()).add(x.get("path"))
            if x.get("link") and x.get("w") == SELF_ID:
                own_made.setdefault(k_, []).append(x)
    swap = {}                                  # such a create line's number -> its place
    # Set aside (Undoer._set_aside) is wider than swap: a go-back's own file is held whenever an older delete line here
    # puts its place back, even when the same file had another name in this stretch.  Case C relink (Pi check,
    # 1 Dec): keep.bin and big.bin one file, go-back 1 gave big.bin its name back from keep.bin and took
    # keep.bin away; go-back 2 to the same moment took big.bin away unheld (two names, so no swap), the file was gone,
    # and the put-back wrote a new copy and named big.bin "the disk is full".  Held, it is given its name back.
    aside = {}                                 # create line's number -> its place, for every file set aside
    # each place's oldest delete line here, read once: asked per own-made line over all of ents, a preview of the
    # stretch a big go-back had just put back cost own x ents steps (a real PC, 6 Dec: 99,267 places, the events
    # thread at 100 % and the service at 1.99 GB until the memory rail stopped it)
    first_del = {}
    if own_made:
        for y in ents:
            if y["op"] == "delete":
                p_ = y.get("path")
                if y["n"] < first_del.get(p_, y["n"] + 1):
                    first_del[p_] = y["n"]
    for k_, lst in own_made.items():
        for x in lst:
            if first_del.get(x.get("path"), x["n"]) < x["n"]:
                aside[x["n"]] = x.get("path")
                if len(names_of[k_]) == 1:
                    swap[x["n"]] = x.get("path")
    swapped = {(x.get("fs"), x["h"]) for x in ents if x["n"] in swap}
    U.hold = set(aside)                        # their files are set aside, never lost (Undoer._set_aside)
    # A file changed many times is put back ONCE, from the oldest before-picture that is still kept, not once
    # per change (thirty saves of a big log would otherwise be thirty full copies there and thirty back).
    skip, short, done, per = set(), {}, set(), {}
    for e in reversed(ents):
        if e["op"] == "change" and e.get("h"):
            per.setdefault((e.get("fs"), e["h"]), []).append(e)

    def usable(x):
        b = x.get("before")
        if not isinstance(b, str) or not b:
            return False
        if b.startswith("P"):
            return True
        try:
            os.stat(obj_path(b), dir_fd=fs_by_mnt(x.get("fs")).sfd, follow_symlinks=False)
            return True
        except (OSError, Refuse):
            return False
    spare, torn, letgo = set(), [], []
    cover, unkept, told = {}, [], {}           # file -> the line whose picture puts it back; unkept changes to judge; rows said
    for key, lst in per.items():
        if lst[0].get("torn"):
            # The oldest change asked to be undone began BEFORE the moment asked for: a program had the file open
            # and wrote to it on both sides of that moment.  The only older picture is from before that writing
            # began, and putting it back would take away work done before the moment.  Leave the file, and say so.
            skip.update(x["n"] for x in lst)
            torn.append(lst)
            continue
        if len(lst) > 1 and (cred[0] == 0 or all(x.get("uid") == cred[0] for x in lst)):
            k = next((i for i, x in enumerate(lst) if usable(x)), 0)
            if k > 0 and isinstance(lst[0].get("before"), str) and lst[0]["before"]:
                # The picture from the moment asked for was kept, then let go to make room; only a newer one is
                # left.  Putting that one back wrote bytes from after the moment and said nothing (next-2 gate r8s,
                # 4 Dec).  Leave the file and name it, as a torn one is.  A first change that never had a copy
                # (no before) goes to the unkept rows as before.
                skip.update(x["n"] for x in lst)
                letgo.append(lst)
                continue
            spare.add(lst[k]["n"])
            skip.update(x["n"] for x in lst[k + 1:])
            for x in lst[:k]:
                short[x["n"]] = lst[k]["n"]
            cover[key] = lst[k]
        else:
            spare.update(x["n"] for x in lst)       # one change, or not all the caller's: each is judged on its own
            cover[key] = lst[0]
    if not dry:
        S.spare = spare

    def unkept_row(e):
        """One row for a file that was changed while no copy could be kept.  A row the same file already has
        for a change that "could not be saved first" is that same loss: it gets the reason, and no second row."""
        reason = e.get("why") or ""
        key, changed = (e.get("path"), reason), "it was changed while no copy could be kept: " + reason
        if key in told:
            if told[key] is not None and not e.get("unsure"):
                told[key]["why"] = changed     # one of its opens certainly meant to change it: say so
                told[key] = None
            return
        told[key] = None
        for x in rep["not_restored"]:
            if x.get("path") != e.get("path") or not isinstance(x.get("why"), str):
                continue
            if x["why"] == LOST_WHY:
                x["why"] = changed
                return
            if x["why"].endswith(": " + LOST_SHORT):
                x["why"] = x["why"][:-len(LOST_SHORT)] + reason
                return
        if e.get("unsure"):
            # The open could not be told apart (X.opener_kind): it is not called a change (R50).
            row = {"path": e.get("path"), "why": "it was opened while no copy could be kept, and ScriptKitty could not "
                                                 "tell whether it was changed: " + reason}
            told[key] = row
        else:
            row = {"path": e.get("path"), "why": changed}
        rep["not_restored"].append(row)

    def named(e):
        """Is this path one the caller could have read for themselves? If not, it is counted, never shown."""
        path = e.get("path")
        return bool(path) and can_list(cred, os.path.dirname(path), seen)

    def never_kept(e):
        """Nothing of this thing was ever kept, so sudo could not bring it back either: the caller who can see
        its name is told the real reason, not sent to fetch a power that would not help."""
        if e.get("op") == "delete" and e.get("lost") and not e.get("obj") and e.get("k", "f") == "f" and named(e):
            return e.get("why") or "it was gone before a copy could be kept"
        return None
    def others(e):
        """Somebody else's, and only inside the time gone back over.  A line with no owner written down is
        judged as before, so nothing of the caller's own can end up here."""
        if not swept:
            return False
        if e.get("op") == "adapter":
            k = str(e.get("kind") or "")
            if k.startswith("systemd."):
                return True                    # a system service: no ordinary user could have changed it by hand
            if k.startswith("docker."):
                try:
                    import grp
                    return grp.getgrnam("docker").gr_gid not in (cred[1] or [])
                except (KeyError, OSError):
                    return True                # no docker group on this machine: only root talks to it
            return False
        if (WHO.ids.get(e.get("w")) or {}).get("uid") == cred[0]:
            return False                       # the caller's own doing, whoever the thing belonged to
        own = e.get("uid")
        if own is None:
            # a deleted thing's owner is in what was kept about it; a permission change's in how it was before
            m_ = (e.get("meta") if e.get("op") in ("delete", "rmdir")
                  else e.get("before") if e.get("op") == "attr" else None)
            if isinstance(m_, (list, tuple)) and len(m_) > 1:
                own = m_[1]
        return own is not None and own != cred[0]

    def shown(e):
        """May this left-alone thing be named to the caller?  Files: where they could list the folder.  Services:
        anyone may list those.  Containers and volumes of others: never (listing them takes the docker group)."""
        if e.get("op") == "adapter":
            return str(e.get("kind") or "").startswith("systemd.")
        return named(e)

    def near_listable(p):
        """The nearest folder of this place that is a folder on the disk now: could the caller list it by hand?"""
        d = os.path.dirname(p) or "/"
        while d not in ("/", ""):
            try:
                if stat.S_ISDIR(os.lstat(d).st_mode):
                    break
            except OSError:
                pass
            d = os.path.dirname(d)
        return can_list(cred, d or "/", seen)

    def fail_row(e, why):
        """A place this go-back could not put back.  Named only where the caller may be told the names on its diary
        line (line_seen, decision P2), or for a thing of the caller's own whose nearest folder still there they can
        list; otherwise counted, never named (red-team finding 4, 27 Nov: a go-back with "only", which sets nobody
        else's changes aside, named every file and folder of a deleted folder inside another user's 0700 folder,
        each with "the folder it was in is gone"; only the top folder was counted.  "only" set to "/" did the same.
        With no "only" those changes are somebody else's and were already left alone, unnamed)."""
        nonlocal hidden
        p = e.get("path")
        if cred[0] == 0 or not p or line_seen(cred, e, seen) or (owner_of(e) == cred[0] and near_listable(p)):
            rep["not_restored"].append({"path": p, "why": why})
        else:
            hidden += 1
    if db_t is not None and adapters and cred[0] != 0 and not dry:
        # Asked before any file is written back.  The list is read from our copy of the database change log, and
        # that copy answers late while gigabytes of put-back files are being flushed to the same disk (the
        # examiner's R36: "could not be read just now" after a 29 s and a 38 s put-back).
        chg0 = db_list(db_t, cred)
    try:
        if db_t is not None and adapters and cred[0] == 0 and not dry:
            # Root's go-back over a time: the database side goes FIRST when the server answers (decided
            # 12 Nov).  Its one clean refusal (a table held by another program past the lock wait) then comes
            # before any file has moved, and the whole command has changed nothing: a command that ends with the
            # files back and the databases not is two states glued together.  When the server does not answer
            # (it was stopped, or its own files are what was wrecked) the files and services go first as before,
            # because they are what brings it back, and the database side follows further down.
            try:
                if adapters.db_ready():
                    chg_e = adapters.db_changes(db_t, adds=True)
                    if (chg_e is None or chg_e) and adapters.db_up():
                        adapters.undo_begin(db_t)
                        adapters.db_back(db_t, rep)
                        db_side = ("refused" if rep.pop("db_refused", None) else
                                   "stopped" if rep.pop("db_stopped", None) else "ran")
            except Exception as ex:
                db_side = "stopped"
                rep["not_restored"].append({"path": "the database", "why": "the database helper failed: %s" % ex})
            nr_db = len(rep["not_restored"])
            if db_side == "refused":
                ents, torn, letgo = [], [], []  # nothing moves: the reply is the refusal alone
                for x in rep["not_restored"]:
                    x["why"] = str(x.get("why") or "").replace(
                        "The go-back did not start on the databases: nothing in them was changed",
                        "The go-back did not start: nothing was changed, in the databases or in the files")
        if torn:
            # Which line of `sk undo` holds each torn file's first line: found by going through the diary once,
            # one line at a time (group_ids), and only for the rows that say it.  It was groups(read_journal()):
            # the whole diary as a list, held to the end of the go-back, and one walk of it per torn file
            # (gbc gate, VM 119, 4 Dec: a 247 MB diary, RSS 672 -> 1,742 MB 30 s into the go-back, flat in its
            # preview, which writes no settle_open lines and so has no torn files).
            gid_of = group_ids({lst[0]["n"] for lst in torn if lst[0].get("before") and not lst[0].get("mk")})
            for lst in torn:
                e = lst[0]
                if others(e):
                    left_o.append(e)
                    continue
                # The same test as fail_row and the edge loop below (line_seen): a file of the caller's own whose
                # folder went away after the writing is judged by the nearest folder still there.  named() alone
                # counted such a file as "in folders you cannot open" and sent an ordinary user to sudo for their
                # own files (gate eog, 30 Nov: 9 of 9 margin runs on the VM as uid 1000).  The row names the last
                # line's path, so that path is judged too.
                if cred[0] != 0 and not (line_seen(cred, e, seen) and line_seen(cred, lst[-1], seen)):
                    hidden += 1
                    continue
                gid = gid_of.get(e["n"])
                at = time.strftime("%H:%M:%S", time.localtime(e.get("since") or e["t"]))
                if e.get("mk"):
                    why = ("it was still being made at that moment: a program had begun writing it at %s and had "
                           "not finished. No copy from exactly that moment exists, so it was left as it is now" % at)
                else:
                    why = ("a program had it open and was writing to it from %s on, before the moment you asked for "
                           "and after it. No copy from exactly that moment exists, so it was left as it is now" % at)
                    if e.get("before") and gid is not None:
                        why += ". How it was before that writing began is kept: sk undo %d puts that back" % gid
                rep["not_restored"].append({"path": lst[-1].get("path"), "why": why})
        for lst in letgo:
            # Same tests as the torn rows above: somebody else's is left to them, unseen paths are counted.
            e = lst[0]
            if others(e):
                left_o.append(e)
                continue
            if cred[0] != 0 and not (line_seen(cred, e, seen) and line_seen(cred, lst[-1], seen)):
                hidden += 1
                continue
            rep["not_restored"].append({"path": lst[-1].get("path"), "why": LETGO_WHY})
        edge_told = set()
        for e in ([] if db_side == "refused" else sorted(edge, key=lambda e: e["n"])):
            if others(e):
                left_o.append(e)
                continue
            # The same test as fail_row (line_seen): a file of the caller's own whose folder went away with it is
            # judged by the nearest folder still there.  named() alone counted such a file as "in folders you cannot
            # open" and sent an ordinary user to sudo for their own files (gate cn6r, 29 Nov: 14 of 14 VM runs).
            if cred[0] != 0 and not line_seen(cred, e, seen):
                hidden += 1
                continue
            if e.get("path") in edge_told:
                continue
            edge_told.add(e.get("path"))
            at = time.strftime("%H:%M:%S", time.localtime(e["t"])) + ".%03d" % (int(e["t"] * 1000) % 1000)
            ms = int(round(SLACK * 1000))
            if e["op"] == "create":
                why = EDGE_WHY["create"] % (at, ms)
            else:
                why = EDGE_WHY["undone"] % (EDGE_VERB.get(e["op"], "changed"), at, ms)
            rep["not_restored"].append({"path": e.get("path"), "why": "NOT CHECKED: " + why})
        closed = {x.get("open") for x in ents if x["op"] == "gap" and x.get("kind") == "fold"}
        missed_rows = {}                       # folder -> [from, to, count, its row]: one row per folder (see MISS_SPAN)
        later = None                           # the diary's closing lines, read only if one is not among these lines
        for e in ents:
            breathe()
            op = e["op"]
            if op == "gap" and e.get("kind") == "fold-open":
                if e["n"] in closed:
                    continue                   # its closing line (or the one a later start wrote) says it all
                # Its closing line is not among the lines gone back over (gate R-A, 27 Nov).  Either it was written
                # later than they reach (`sk undo <number>`: the group's range holds the open line only), and then
                # that line speaks for it; or no readable close exists at all (cut part way by a power cut or a
                # full disk, glued onto the line after it), and then the stretch is named as cut, as a start names
                # one it finds open: an open line never leaves the folder unnamed.
                if later is None:
                    later = {x.get("open"): x for x in iter_journal()
                             if x["op"] == "gap" and x.get("kind") == "fold" and x.get("open") is not None}
                c = later.get(e["n"])
                if c is None:
                    f = next((f for f in S.folds.values() if f.get("open") == e["n"]), None)
                    c = dict(e, kind="fold", cut=True, count=None,
                             to=round(f["to"] if f else time.time(), 3))
                e = dict(c, n=e["n"])
                op = "gap"
            if op == "gap" and e.get("kind") == "fold":
                # Moves in that folder were followed but not written down one by one (CHURN_N): where its names
                # were at the time asked for is not known, so they are left as they are now, and said.  A folder
                # the caller could not list is not theirs to hear about, and nothing of theirs was in it.
                if cred[0] == 0 or (e.get("path") and can_list(cred, e["path"])):
                    when = lambda t: time.strftime("%H:%M:%S", time.localtime(t or 0))
                    why = FOLD_WHY % (
                        "an unknown number of times" if e.get("cut") else
                        "{:,} {}".format(e.get("count") or 0, "time" if e.get("count") == 1 else "times"),
                        when(e.get("frm")), when(e.get("to")))
                    rep["not_restored"].append({"path": e.get("path"), "why": why + (". " + FOLD_CUT if e.get("cut") else "")})
                continue
            if op == "gap" and e.get("kind") == "missed":
                # Things found gone, with no copy, when the service got to them after falling behind (MISS_SPAN):
                # they may have been there at the time asked for.  Named by folder, never put back, never "ok".
                if cred[0] == 0 or not e.get("path") or can_list(cred, e["path"]):
                    mp = e.get("path") or "(anything on %s)" % (e.get("fs") or "a disk")
                    acc = missed_rows.get(mp)
                    if acc is None:
                        acc = missed_rows[mp] = [e.get("frm") or 0, e.get("to") or 0, 0, {"path": mp, "why": ""}]
                        rep["not_restored"].append(acc[3])
                    acc[0], acc[1] = min(acc[0], e.get("frm") or 0), max(acc[1], e.get("to") or 0)
                    acc[2] += e.get("mc", e.get("count")) or 0
                    when = lambda t: time.strftime("%H:%M:%S", time.localtime(t or 0))
                    acc[3]["why"] = MISSED_WHY % (when(acc[0]), when(acc[1]),
                                                  "{:,} {}".format(acc[2], "thing" if acc[2] == 1 else "things"))
                continue
            if op == "gap":
                if not e.get("exact"):
                    rep["not_restored"].append({"path": "(anything changed while ScriptKitty was not running)",
                                                "why": "it was not keeping old versions for %.0f seconds" % max(0, (e.get("to") or 0) - (e.get("frm") or 0))})
                continue
            if op == "watch":
                rep["not_restored"].append({"path": "(changes on %s while not kept)" % e.get("path"),
                                            "why": "ScriptKitty was not keeping that disk for part of the time gone back over"})
                continue
            if op == "unwatch":
                continue
            if op == "unprotected" and e.get("gap") and cred[0] != 0 and e.get("uid") != cred[0]:
                continue                       # somebody else's file changed while we were off: not this caller's to hear
            if op == "unprotected" and e.get("h") and (e.get("fs"), e["h"]) in made:
                continue                       # made after the time asked for: going back needs nothing of it
            if op == "unprotected":
                if others(e):
                    left_o.append(e)
                    continue
                if not named(e):
                    hidden += 1
                    continue
                if e.get("h") and (e.get("fs"), e["h"]) in cover:
                    unkept.append(e)           # judged once the older lines of that file have had their turn
                else:
                    unkept_row(e)
                continue
            if op == "released":
                continue
            if op == "adapter":
                post.append(e)
                continue
            if e["n"] in skip:
                continue                       # an older picture of the same file is put back further down
            if e["n"] in kept_there:
                rep["kept_there"] = rep.get("kept_there", 0) + 1
                continue                       # on the disk all along: a gap pass only took it for gone (never_gone)
            if op == "change" and e.get("h") and (e.get("fs"), e["h"]) in made_here:
                continue                       # made after the time asked for: its create line takes it away
            if op == "change" and e.get("h") and (e.get("fs"), e["h"]) in swapped:
                continue                       # a go-back's own file whose place an older line puts back (see swap)
            if e["n"] in short:
                if short[e["n"]] in done:
                    why = ("it came back as the oldest version still kept, which is newer than the one you asked "
                           "for: " + (U.gone_msg(e) if e.get("before") else LOST_SHORT))
                else:
                    why = U.gone_msg(e) if e.get("before") else (NO_BEFORE_OFF if e.get("off") else LOST_WHY)
                if cred[0] == 0 or named(e):
                    rep["not_restored"].append({"path": e.get("path"), "why": why})
                else:
                    hidden += 1
                continue
            fn = getattr(U, op, None)
            if fn is None:
                continue
            try:
                fn(e)
                done.add(e["n"])
                okpath[e["path"]] = e["n"]
                U.note(e["path"], e.get("pm"))
                if op == "rename":
                    U.note(e["to"], e.get("pm2") or e.get("pm"))
            except NeedSudo:
                if others(e):
                    left_o.append(e)
                    continue
                w = never_kept(e)
                if w:
                    rep["not_restored"].append({"path": e.get("path"), "why": w})
                else:
                    sudo += 1
                    if named(e):
                        rep["not_restored"].append({"path": e.get("path"), "why": "this one needs sudo"})
                    else:
                        hidden += 1
            except (Refuse, OSError) as ex:
                if others(e):
                    left_o.append(e)
                    continue
                why = str(ex) if isinstance(ex, Refuse) else plain_err(ex)
                if op in ("delete", "rmdir") and not isinstance(ex, Notice):
                    soft.append((e, why))      # judged once everything older has had its turn
                else:
                    fail_row(e, why)
        # A change that went through with no copy kept is no loss when an older kept picture of the same file was
        # put back just now: the file is as it was before that change.  "Older" has to be certain.  A line says
        # at which diary number its picture was finished ("pn"): the unkept change wrote its own line before its
        # program was let go on, so a picture finished at a lower number has none of its bytes.  A line from
        # before that was written down falls back on when its writer opened the file ("sn"), else on its own
        # number.  A change whose line was written late (the diary had no room at the time) is always named.
        for e in unkept:
            breathe()
            c = cover[(e.get("fs"), e["h"])]
            pn = c.get("pn")
            if pn is None:
                pn = c["sn"] if c.get("sn") is not None else c["n"]
            if c["n"] in done and pn < e["n"] and not e.get("late"):
                continue
            unkept_row(e)
        # The same place can be lost more than once after the moment asked for (wrecked, put back, wrecked again).
        # The newest loss is tried first and may fail only because its folder comes back later, from an older line.
        # What counts is how the place ends up: set right by an older line since, it is not "not put back".
        oldest = {}
        for x in ents:
            for p in (x.get("path"), x.get("to")):
                if p:
                    oldest[p] = min(oldest.get(p, x["n"]), x["n"])
        for e, why in soft:
            breathe()
            if okpath.get(e["path"], e["n"]) < e["n"]:
                continue                       # an older line has since left this place as it was at the moment asked for
            if oldest.get(e["path"], e["n"]) < e["n"]:
                fail_row(e, why)
                continue                       # an older line of this place did not go through: trying again could add something
            try:
                getattr(U, e["op"])(e)
                done.add(e["n"])
                okpath[e["path"]] = e["n"]
                U.note(e["path"], e.get("pm"))
            except NeedSudo:
                if others(e):
                    left_o.append(e)
                    continue
                w = never_kept(e)
                if w:
                    rep["not_restored"].append({"path": e.get("path"), "why": w})
                else:
                    sudo += 1
                    if named(e):
                        rep["not_restored"].append({"path": e.get("path"), "why": "this one needs sudo"})
                    else:
                        hidden += 1
            except (Refuse, OSError) as ex:
                fail_row(e, str(ex) if isinstance(ex, Notice) else why)
        # Taking a go-back's own file away to put its place back from an older line is one put-back, not a removal too.
        for n_, p_ in aside.items():
            if n_ in done and okpath.get(p_, n_) < n_ and rep.get("removed"):
                rep["removed"] -= 1
        back_ = U.unhold()
        nr_at = {}                             # place -> its rows, read once: per place given back over every row was
        if back_:                              # held x rows (row b1, real files: 15k places 42 s, 22 s of it here)
            for x in rep["not_restored"]:
                nr_at.setdefault(x.get("path"), []).append(x)
        for p_ in back_:                       # set aside and its place not put back: left as it is now
            if rep.get("removed"):
                rep["removed"] -= 1
            for x in nr_at.get(p_, ()):
                if (isinstance(x.get("why"), str) and not x["why"].endswith(HELD_LEFT)
                        and "as it is now" not in x["why"]):
                    x["why"] += HELD_LEFT
        U.finish()
        U.close()
        drain()
        nameback_flush()                       # a name given back: its create line after the go-back's own lines
        files_done = S.seq
        if dry:
            # The databases and the services are not walked by the preview: said, never passed over as nothing.
            if db_t is not None and adapters and adapters.db_ready():
                unplanned.append({"what": "databases", "why": "the databases are looked at only when the go-back runs"})
            if post:
                unplanned.append({"what": "services and containers", "count": len(post),
                                  "why": "%d service or container change%s are looked at only when the go-back runs"
                                         % (len(post), "" if len(post) == 1 else "s")})
        elif post or db_t is not None:
            if cred[0] != 0:
                for e in post:
                    if others(e):
                        left_o.append(e)
                        continue
                    sudo += 1
                    if e.get("kind") == DB_LINE:
                        rep["not_restored"].append({"path": "database %s" % e.get("db"), "why": "database changes are root's (the diary "
                                                    "does not say who made one): run it with sudo"})
                        continue
                    rep["not_restored"].append({"path": e.get("path"), "why": "this one needs sudo"})
                if db_t is not None and adapters:
                    # the same rule for databases: what a go-back in time leaves out is said, never passed over
                    chg = chg0 if chg0 is not None else db_list(db_t, cred)     # once more, if the early ask failed
                    if chg is None:
                        # the list could not be read: that is not "nothing changed", and it is said
                        chg = []
                        sudo += 1
                        rep["not_restored"].append({"path": "databases", "why": "the list of database changes since then could "
                                                    "not be read just now, so the databases were not looked at: try again "
                                                    "in a moment, or run the same command with sudo"})
                    # Somebody else's database changes (no account this person can work under could have made
                    # them) are left alone and counted, never named, and do not move the exit code.  Their own,
                    # and any that cannot be told apart, are said below as before: unknown is not a pass.
                    left_db = [c for c in chg if c.get("mine") is False]
                    chg = [c for c in chg if c.get("mine") is not False]
                    for c in chg:
                        if c.get("kind") == "gap":
                            # no sudo helps here either: what happened then was not recorded.  Said, never passed over.
                            rep["not_restored"].append({"path": "databases", "why": str(c.get("text") or "") +
                                                        ", so the databases were not looked at for that time"})
                    n = sum(1 for c in chg if c.get("destructive") and c.get("kind") != "shape")
                    shaped = sorted({c.get("db") for c in chg if c.get("kind") == "shape" and c.get("db")})
                    if shaped and not n:
                        sudo += 1
                        rep["not_restored"].append({"path": "databases", "why": "the shape of %s may have changed since then (a "
                                                    "table, column, index or view made, changed or dropped): looking, and "
                                                    "putting it back, needs sudo"
                                                    % ("database " + shaped[0] if len(shaped) == 1 else
                                                       "%d databases (%s)" % (len(shaped), ", ".join(shaped[:4])))})
                    if n:
                        sudo += 1
                        rep["not_restored"].append({"path": "databases", "why": "%d database change%s since then (rows deleted or "
                                                    "overwritten, tables emptied, dropped or changed in shape): this needs sudo"
                                                    % (n, "" if n == 1 else "s")})
                    for c in chg:
                        if c.get("kind") == "unlogged" and c.get("tables"):
                            # no sudo helps here: nobody can see into such a table.  It is said, never passed over.
                            tabs = c["tables"]
                            rep["not_restored"].append({
                                "path": adapters._unlogged_label(c.get("db"), tabs),
                                "why": "%s no change log (made UNLOGGED), so whether anything changed there since then "
                                       "cannot be seen; left as %s" % (("this table keeps", "it is") if len(tabs) == 1
                                                                       else ("these tables keep", "they are"))})
                    said = {c.get("db") for c in chg if c.get("destructive") or c.get("kind") in ("add", "shape")}
                    moved = sorted({x for c in chg if c.get("kind") == "counter" and c.get("db") not in said
                                    for x in (c.get("counters") or [])})
                    if moved:
                        # nothing else was said about that database, and a counter in it was moved: one that was set
                        # back hands out numbers that are in use, and only a look with sudo can tell
                        sudo += 1
                        rep["not_restored"].append({"path": "databases", "why": "%d database counter%s moved since then "
                                                    "(%s%s): looking, and setting right one that was set back, needs sudo"
                                                    % (len(moved), " was" if len(moved) == 1 else "s were",
                                                       ", ".join(moved[:4]),
                                                       "" if len(moved) <= 4 else " and %d more" % (len(moved) - 4))})
                    grown = sorted({t for c in chg if c.get("kind") == "add" for t in (c.get("tables") or [])})
                    if grown:
                        sudo += 1
                        rep["not_restored"].append({"path": "databases", "why": "rows were added to %d database table%s since then "
                                                    "(%s%s) and are still there: taking them out needs sudo"
                                                    % (len(grown), "" if len(grown) == 1 else "s", ", ".join(grown[:4]),
                                                       "" if len(grown) <= 4 else " and %d more" % (len(grown) - 4))})
            elif adapters:
                adapters.undo_begin(db_t)
                for e in post:
                    try:
                        adapters.undo(e, rep)
                    except Exception as ex:
                        rep["not_restored"].append({"path": e.get("path"), "why": "the helper for it failed: %s" % ex})
                adapters.undo_settle(rep)
                nr_files = len(rep["not_restored"]) - nr_db       # what the files and services left, before the databases
                if db_t is not None and db_side is None:
                    # the database side has not run yet: the server did not answer when the go-back began, or the
                    # list was empty then (and is asked once more, now that the files and services are back)
                    try:
                        # rows only ADDED since the moment count too: a go-back that left them in and said nothing
                        # would be a miss that reports success (the examiner's PG13)
                        if adapters.db_ready():
                            chg = adapters.db_changes(db_t, adds=True)
                            if chg is None or chg:
                                # None: the list could not be read.  That is not "nothing changed": the go-back
                                # reads the log itself, and says what it finds or why it could not.
                                adapters.db_back(db_t, rep)
                                db_side = ("late-refused" if rep.pop("db_refused", None) else
                                           "late-stopped" if rep.pop("db_stopped", None) else "late")
                    except Exception as ex:
                        db_side = "late-stopped"
                        rep["not_restored"].append({"path": "the database", "why": "the database helper failed: %s" % ex})
                # Which half is done, when one side stopped as a whole and the other changed something: said in the
                # reply's FIRST line (decided 12 Nov).  One thing that could not be put back is not
                # this: it is named in the list as always.
                half = ("The files are" if any(rep.get(k) for k in ("restored", "held", "removed", "renamed", "folders", "attrs"))
                        else "The services and containers are" if (rep.get("services") or rep.get("containers")) else None)
                if half:
                    but = "" if nr_files <= 0 else (", except the one named below" if nr_files == 1 else
                                                    ", except the %d named below" % nr_files)
                    if db_side == "late-refused":
                        first = ("%s back%s. The databases are not: nothing in them was changed, because another "
                                 "program was holding a table. Type the same command again when that program is "
                                 "done." % (half, but))
                    elif db_side in ("stopped", "late-stopped"):
                        first = ("%s back%s. The databases are not all back: the reason is named below."
                                 % (half, but))
            drain()
            if post and cred[0] == 0 and U.touched and rep.get("steps"):
                # A container or service that was started again runs its own start-up now, and that may write into
                # files this undo just put back.  Look once, a moment later, and say so: never "all back" on top of it.
                time.sleep(1.0)
                drain()
                again = {}
                for x in iter_journal():
                    if x["n"] > files_done and x["op"] in ("change", "delete") and x.get("path") in U.touched \
                            and x.get("w") != SELF_ID:
                        again[x["path"]] = WHO.ids.get(x.get("w"), {}).get("comm")
                for path, by in sorted(again.items())[:20]:
                    rep["not_restored"].append({"path": path, "why": "it was put back, and then a program this go-back "
                                                "started again%s changed it. The put-back version is kept too (sk list)"
                                                % ((" (%s)" % by) if by else "")})
                if len(again) > 20:
                    rep["not_restored"].append({"path": "(%d more file%s)" % (len(again) - 20, "" if len(again) == 21 else "s"),
                                                "why": "put back, then changed again by programs that were started again"})
        if U.touched and not dry:
            rep["still_open"] = still_open(U.touched)
    except Exception as ex:
        # The databases were already put back when the file side stopped on something unexpected.  The reply says
        # which half is done; it does not come back as a bare error over a go-back that is half done.
        if not (db_side == "ran" and (rep.get("tables") or rep.get("tables_unchecked") or rep.get("databases"))):
            raise
        log("go-back: the file side stopped after the databases were put back:", traceback.format_exc())
        rep["not_restored"].append({"path": "files", "why": "the file part of this go-back stopped on an unexpected error "
                                    "(%s); the details are in the service's log: journalctl -u scriptkitty"
                                    % type(ex).__name__})
        first = "The databases are back. The files are not all back: type the same command again."
    finally:
        U.close()
        if not dry:
            S.spare = set()
            S.undoing = False
            drain()
            nameback_flush()
            NB_PENDING.clear()
            S.cur_undo = None
    if hidden:
        rep["not_restored"].append({"path": "(%d more in folders you cannot open)" % hidden if hidden > 1
                                    else "(1 more in a folder you cannot open)", "why": "run it with sudo to see and undo them"})
    if sudo:
        rep["say"] = ("1 of these needs sudo. Run the same command with sudo to put it back too." if sudo == 1 else
                      "%d of these need sudo. Run the same command with sudo to put those back too." % sudo)
    left = []
    if left_o:
        things, names, lost_o = {}, [], 0
        for e in left_o:
            key = e.get("path") or ("#%d" % e["n"])
            if key in things:
                continue
            things[key] = e
            if e.get("path") and shown(e):
                names.append(e["path"])
            if e.get("op") == "unprotected" or (e.get("op") == "delete" and e.get("lost") and not e.get("obj")):
                lost_o += 1
        n = len(things)
        s = ("1 change by somebody else was left alone (sudo includes it)" if n == 1 else
             "%d changes by others were left alone (sudo includes them)" % n)
        if names:
            s += ": " + ", ".join(names[:5])
            if n > min(len(names), 5):
                s += ", and %d more" % (n - min(len(names), 5))
        s += "."
        if lost_o:
            s += (" No copy of %s could be kept, so sudo cannot bring %s back either."
                  % (("it", "it") if n == 1 else ("%d of them" % lost_o, "it" if lost_o == 1 else "those")))
        left.append({"kind": "others", "count": n, "names": names[:50], "say": s})
    if left_db:
        n = sum(1 for c in left_db if c.get("kind") not in ("gap", "unlogged"))
        gap = any(c.get("kind") == "gap" for c in left_db)
        s = ""
        if n:
            s = ("1 database change by somebody else was left alone (sudo includes it)." if n == 1 else
                 "%d database changes by others were left alone (sudo includes them)." % n)
        if gap:
            s += (" " if s else "") + ("For part of that time database changes were not recorded. You have no "
                                       "account in the database server, so none of them were yours (sudo looks).")
        if s:
            left.append({"kind": "databases", "count": n, "names": [], "say": s})
    if places:
        left.append(places)
    if left or rep.get("left"):
        # merged, not replaced: a helper may have added its own (the cloud engine's "Left as it is: what the agent
        # made in the cloud"); overwriting it hid that line (found by the first real-agent cloud run)
        rep["left"] = list(rep.get("left") or []) + left
    rep["not_restored"] = [x for x in rep["not_restored"] if not docker_inner(x.get("path"))]
    rep["ok"] = not rep["not_restored"]
    rep["seconds"] = round(time.time() - t0, 3)
    if dry:
        if rep.get("renamed"):
            rep["renamed"] = U.net_moved()
        rep.update(dry=True, plan=U.plan(cred, seen), unplanned=unplanned)
        rep["not_restored"] = rep["not_restored"][:500]
        return rep
    # A number counts as undone only when no part of it was left for want of sudo: the reply then says "run the
    # same command with sudo", and that command must be taken, not refused as "already undone" (found by the
    # window session reading the code).
    gids = [] if (sudo or db_side == "refused") else (gids or [])      # refused before anything moved: nothing is undone
    S.undone.update(gids)
    # an undo that this go-back went back over is taken back: its group can be undone again
    redo = [] if db_side == "refused" else \
        sorted({g_ for x in entries if x.get("op") == "undo" for g_ in (x.get("groups") or [])} - set(gids))
    S.undone.difference_update(redo)
    did = bool(rep.get("steps")) or any(rep.get(k) for k in ("restored", "held", "removed", "renamed", "folders", "attrs"))
    # "Cleared away N files that were not there yet" counts what is gone when the go-back ends.  A thing this run
    # removed and then put back at the same path (the same go-back typed a second time goes back over the first
    # one's own put-backs: it takes each file away and puts the kept one there again) is not cleared away: the
    # path holds what it held at the moment.  The examiner's PG43: "Cleared away 16 files that were not there yet"
    # over files that were as at the moment.
    if rep.get("removed"):
        rep["removed"] = sum(1 for p in U.cleared if not os.path.lexists(p))
    # "Moved N things back" counts things that end somewhere else than where they were (U.net_moved)
    if rep.get("renamed"):
        rep["renamed"] = U.net_moved()
    # dbt: the moment the database tables this go-back refilled were all locked.  `back` to the bookmark "before"
    # goes back to THAT moment in the databases: a row another program saved between the bookmark and the lock
    # was taken out by this go-back, and it has to be there again after the take-back (the examiner's PG26).
    dbt = rep.pop("db_locked_at", None)
    e = journal("undo", None, WHO.me, of=label, groups=gids, id=S.undo_id, count=len(ents), left=len(rep["not_restored"]),
                before=before if did else None, by=cred[0], redo=redo or None, dbt=dbt if did and before else None)
    rep["mark"] = e["n"]
    if first:
        rep["first"] = first                   # which half is done: printed before everything else
    if did and before:
        rep["before"] = before                 # `back` to this bookmark takes this go-back back
    rep["not_restored"] = rep["not_restored"][:500]
    return rep


GB_REC = "goback-running.json"               # in the first disk's store: the go-backs that began and have not ended
GB_LEFT_WAIT = 10.0                           # sk status waits this long for another sk's preview of a stopped go-back


def gb_key(req):
    """(command, where to, --only) of a go-back request: the same three are the same go-back typed again."""
    if req.get("cmd") == "back":
        if req.get("mark") is not None:
            to = "m%d" % int(req["mark"])
        elif req.get("t") is not None:
            to = "@%.3f" % float(req["t"])
        else:
            to = None
    else:
        to = "last" if req.get("last") else ("#%s" % req.get("id"))
    return [req.get("cmd"), to, req.get("only")]


def gb_cmd(rec):
    """The command that types the same go-back again."""
    c, to, only = rec.get("key") or [None, None, None]
    if c == "back":
        s = "sk back %s" % to + ((" --only " + shlex.quote(only)) if only else "")
    elif to == "last":
        s = "sk undo --last"
    else:
        s = "sk undo %s" % str(to or "").lstrip("#")
    return ("sudo " if rec.get("by") == 0 else "") + s


def gb_write(recs):
    """Written whole and synced before the go-back writes anything (a power cut keeps it); never stops a go-back."""
    try:
        sfd = S.fss[0].sfd
        if not recs:
            try:
                os.unlink(GB_REC, dir_fd=sfd)
            except FileNotFoundError:
                pass
        else:
            fd = os.open(GB_REC + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600, dir_fd=sfd)
            try:
                os.write(fd, json.dumps(recs).encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(GB_REC + ".new", GB_REC, src_dir_fd=sfd, dst_dir_fd=sfd)
        os.fsync(sfd)
    except (OSError, IndexError, ValueError) as ex:
        log("could not write down which go-backs are under way (%s): one stopped part way would not be named" % ex)


def gb_load():
    """At start: a go-back written down as begun and never as ended was stopped part way (a crash, a kill, a reboot,
    a power cut).  The real-PC run of 6 Dec: one was killed part-way, left 123 files wrong, and nothing named
    them.  Each one is said here, and sk status names the files it had not put back."""
    try:
        fd = os.open(GB_REC, os.O_RDONLY, dir_fd=S.fss[0].sfd)
    except (OSError, IndexError):
        return
    try:
        with os.fdopen(fd, "rb") as f:
            d = json.loads(f.read() or b"[]")
    except (OSError, ValueError):
        d = []
    recs = [x for x in d if isinstance(x, dict) and isinstance(x.get("key"), list)] if isinstance(d, list) else []
    keep = time.time() - CFG["keep_hours"] * 3600
    S.gb_stopped = [x for x in recs if (x.get("t") or 0) >= keep]
    if len(S.gb_stopped) != len(recs):
        gb_write(S.gb_stopped)
    for x in S.gb_stopped:
        log("a go-back did not finish: %s, started %s by uid %s; ScriptKitty stopped while it was putting things back. "
            "sk status names the files it had not put back; typed again it finishes: %s"
            % (" ".join(str(k) for k in x["key"] if k), time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(x["t"])),
               x.get("by"), gb_cmd(x)))


def gb_begin(req, cred, bm):
    rec = {"key": gb_key(req), "by": cred[0], "gids": list(cred[1] or []), "t": round(time.time(), 3), "bm": bm}
    S.gb_live = rec
    gb_write(S.gb_stopped + [rec])
    return rec


def gb_end(rec, rep):
    """The go-back came back with an answer: it is no longer under way, and an older stopped one typed the same way
    is finished by it."""
    S.gb_live = None
    old = [x for x in S.gb_stopped if x.get("key") == rec["key"]]
    S.gb_stopped = [x for x in S.gb_stopped if x.get("key") != rec["key"]]
    S.gb_names.clear()
    gb_write(S.gb_stopped)
    if old and isinstance(rep, dict):
        rep["finished_stopped"] = {"t": old[-1].get("t")}


def gb_said(req, cred, rep):
    """A preview of a stopped go-back typed the same way: what it lists is what that go-back had not put back."""
    k = gb_key(dict(req, cmd="back"))
    x = next((x for x in S.gb_stopped if x.get("key") == k and x.get("by") in (cred[0], None)), None)
    if x is not None and isinstance(rep, dict):
        rep["stopped"] = {"t": x.get("t")}


def gb_same_thing(p, h, size):
    """Is the file at p the very thing kept by link (handle h, size)?  A copy the store keeps as a second name of the
    file has no SHA-256 in the diary, so the preview cannot say it holds those bytes; the same handle is the same file
    (test-machine repro, 6 Dec: 481 loose git objects a stopped go-back had linked back were still listed as not put back)."""
    try:
        st = os.lstat(p)
        return stat.S_ISREG(st.st_mode) and st.st_size == size and X.handle_of(path=p).hex() == h
    except (OSError, ValueError, TypeError):
        return False


def gb_differs(row):
    """Does this place of a preview hold something else now than it will when the go-back ends?  Only those are
    named as not put back: a file that already holds the kept bytes, a folder already there, a place already empty
    are done (test-machine repro, 6 Dec: killed at 90 %, every file already right, and the plan's rows said 880 places)."""
    p, a = row["path"], row.get("after")
    if row.get("settings"):
        return True
    if row.get("same"):
        return False
    if a == "file":
        return not (row.get("holds") or (row.get("sha256") is None and row.get("h")
                                          and gb_same_thing(p, row["h"], row.get("size"))))
    if a == "folder":
        return not (os.path.isdir(p) and not os.path.islink(p))
    if a == "nothing":
        return os.path.lexists(p)
    if a == "link":
        try:
            return os.readlink(p) != row.get("target")
        except OSError:
            return True
    return True


def gb_left(x, gentle=False):
    """The places a stopped go-back had not put back, by trying it again with nothing written (the preview): every
    place whose end differs from what is there now; apart, the places its preview says it may not put back.
    -> (names, error, doubt)"""
    k = x["key"]
    if k[0] != "back" or not k[1]:
        return None, "an sk undo: its preview is not kept", []
    req = {"cmd": "back", "dry": True}
    if k[1].startswith("m"):
        req["mark"] = int(k[1][1:])
    else:
        req["t"] = float(k[1][1:])
    if k[2]:
        req["only"] = k[2]
    req["_gb_of"] = x.get("t")                 # skipped on the events thread if a go-back has finished it by then
    if gentle:
        req["_gentle"] = True                  # the start's own preview: its diary pass gives way to requests (Busy)
    r = request(req, x.get("by", 0), x.get("gids") or [])
    if isinstance(r, dict) and r.get("gone"):
        return None, r.get("say"), []
    if not isinstance(r, dict) or not r.get("dry"):
        return None, (r or {}).get("say") if isinstance(r, dict) else None, []
    names, cred, ok = [], (x.get("by", 0), x.get("gids") or []), {}
    for row in r.get("plan") or []:
        if not row.get("path") or not gb_differs(row):
            continue
        names.append(row["path"])
        src = row.get("from")
        if row.get("after") == "moved back" and src and os.path.isdir(src) and not os.path.islink(src):
            # a folder moved back carries what is in it: each of those is also at the wrong place until it moves,
            # and the preview names only the folder (test-machine repro, 6 Dec: 76 __pycache__ files under a git mv'd folder)
            for dp, dns, fns in os.walk(src):
                if cred[0] != 0 and not can_list(cred, dp, ok):
                    dns[:] = []
                    continue
                for n_ in dns + fns:
                    q = os.path.join(dp, n_)
                    names += [q, row["path"] + q[len(src):]]
                if len(names) > 200000:
                    break
    # what the preview says it may not put back is its own list: on the test-machine repro (6 Dec, killed at 90 %) 481 places
    # the stopped go-back had already linked back read "the kept file was changed in place" in the preview, and the
    # go-back typed again put every one right; so they are named as the preview's doubt, never as "not put back"
    seen = set(names)
    doubt = [y["path"] for y in (r.get("not_restored") or []) if y.get("path") and y["path"] not in seen
             and y["path"].startswith("/")]
    return names, None, doubt


def stopped_view(uid):
    """sk status: each go-back that was stopped part way, with the places it had not put back (to its own caller and
    to root; anybody else sees that one was stopped, not its places)."""
    out = []
    for x in list(S.gb_stopped):
        if x is S.gb_live:
            continue
        row = {"t": x.get("t"), "by": x.get("by"), "cmd": gb_cmd(x), "key": x["key"]}
        if uid == 0 or uid == x.get("by"):
            got = gb_left_once(x)
            row["names"], row["why"], row["doubt"] = got[1], got[2], got[3]
        out.append(row)
    return out


GB_LEFT_LOCK = threading.Lock()               # one preview of a stopped go-back at a time (gb_left_once)
GB_BUSY_SAY = "a go-back is running now; sk status names them when it is done"
GB_WAIT_SAY = "its preview is still being worked out; sk status in a moment names them"


class Busy:
    """Requests being answered now, not counting the start's own preview of a stopped go-back.  Its diary pass
    (BackScan, about 1.15 M lines) gives way while one is: a real PC, 7 Dec, the first sk after a restart lasted
    as long as that pass (7.1 and 9.1 s), its serving thread getting 6 to 30 % of a core."""
    lock = threading.Lock()
    n = 0

    def __enter__(self):
        with Busy.lock:
            Busy.n += 1
        return self

    def __exit__(self, *_a):
        with Busy.lock:
            Busy.n -= 1
        return False


def gb_left_once(x, warm=False):
    """What a stopped go-back had not put back, worked out ONCE and kept with it until a go-back ends (gb_end clears
    S.gb_names): not a full preview on every sk / sk status.  A real PC, 6 Dec: with 99,267 places left, each sk and sk
    status ran its own preview (3.4, 8.1, 3.3, 6.5 s; the cache was dropped at every new diary line), and the
    probe's one, queued behind the go-back typed again, ran after it finished, took the events thread for 45 s
    and the service to 1.99 GB.  Now: none while a go-back runs, one at a time, and a later sk reads the kept one.
    The list is as of its preview; typing the go-back again is what puts each place right.  -> (at, names, why, doubt)"""
    ck = (tuple(str(k) for k in x["key"]), x.get("t"))
    got = S.gb_names.get(ck)
    if got is not None:
        return got
    if S.gb_live is not None:
        return (None, None, GB_BUSY_SAY, [])
    if S.gb_warm and not warm:
        # the service's start works it out on its own thread (gb_warm_run): sk says so at once instead of running
        # its own preview or waiting up to GB_LEFT_WAIT on the lock.  A real PC, 7 Dec: the first sk after a
        # restart, with a stopped go-back of about 100,000 places, took about 10 s.
        return (None, None, GB_WAIT_SAY, [])
    if not GB_LEFT_LOCK.acquire(timeout=GB_LEFT_WAIT):
        return (None, None, GB_WAIT_SAY, [])
    try:
        got = S.gb_names.get(ck)               # worked out by the sk that held the lock before this one
        if got is not None:
            return got
        if S.gb_live is not None or not any(y is x for y in S.gb_stopped):
            return (None, None, GB_BUSY_SAY, [])
        names, err, doubt = gb_left(x, gentle=warm)
        got = (time.time(), names, err, doubt)
        if any(y is x for y in S.gb_stopped) and names is not None:
            S.gb_names[ck] = got               # (not kept when a go-back ended it meanwhile, nor a failed preview)
            log("the go-back %s that was stopped part way has %d places not put back yet%s"
                % (" ".join(str(k) for k in x["key"] if k), len(names), ":" if names else ""))
            for i in range(0, len(names), 200):
                log("  not back: " + " | ".join(names[i:i + 200]))
            for i in range(0, len(doubt), 200):
                log("  its preview doubts: " + " | ".join(doubt[i:i + 200]))
        return got
    finally:
        GB_LEFT_LOCK.release()


def gb_warm_run():
    """The service's start works out, on its own thread, what each stopped go-back had not put back, so the first
    sk after a restart reads the kept list (gb_left_once) instead of a full preview on its own call.  Stops when a
    go-back begins (it would end or change them); S.gb_warm is cleared however this ends."""
    try:
        for x in list(S.gb_stopped):
            if S.gb_live is not None:
                break
            try:
                got = gb_left_once(x, warm=True)
                if got[1] is None and got[2]:
                    log("the start could not work out what a stopped go-back had not put back: %s" % got[2])
            except Exception:
                log("the start's preview of a stopped go-back:", traceback.format_exc())
    finally:
        S.gb_warm = False


def still_open(paths):
    out, me = [], str(SELF)
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit() and p != me]
    except OSError:
        return out
    for p in pids:
        try:
            fds = os.listdir("/proc/%s/fd" % p)
        except OSError:
            continue
        for f in fds:
            try:
                t = os.readlink("/proc/%s/fd/%s" % (p, f))
            except OSError:
                continue
            if t.endswith(" (deleted)"):
                t = t[:-10]
            if t in paths:
                comm = ""
                try:
                    with open("/proc/%s/comm" % p) as fh:
                        comm = fh.read().strip()
                except OSError:
                    pass
                out.append({"path": t, "pid": int(p), "comm": comm})
                break
        if len(out) >= 50:
            break
    return out


# ------------------------------------------------------------------ the list
def groups(entries):
    out = []
    for g, new in _grouping(entries, True):
        if new:
            out.append(g)
    return out


class GroupRead:
    """Lines of the diary read where they are, from the places the diary index kept for each group (DIDX.goffs):
    request "list" and "show" read only the lines of the groups they answer with, not the whole diary.  Before 7 Dec
    each call read the whole diary twice: after a go-back of about 100,000 files, with a diary of 1.15 M lines
    (267 MB), a plain sk took 7.8 to 8.2 s at a full core on a real PC (7 Dec)."""
    def __init__(self, f, ents):
        self.f, self.ents = f, ents

    def __enter__(self):
        return self

    def __exit__(self, *a):
        if self.f is not None:
            self.f.close()

    def lines(self, offs):
        """The lines at the places in offs, parsed (a test's own diary: its own lines, not copies)."""
        if self.ents is not None:
            for i in offs:
                yield self.ents[i]
            return
        f = self.f
        if f is None:
            return
        i, n = 0, len(offs)
        while i < n:
            # a run of lines near each other (a group's lines mostly follow one another): one read, one parse
            j = i + 1
            while j < n and j - i < 4096 and offs[j] - offs[j - 1] < 65536:
                j += 1
            start = offs[i]
            f.seek(start)
            buf = f.read(offs[j - 1] - start) + f.readline()
            parts = []
            for k in range(i, j):
                pos = offs[k] - start
                end = buf.find(b"\n", pos)
                parts.append(buf[pos:] if end < 0 else buf[pos:end])
            del buf
            try:
                got = json.loads(b"[" + b",".join(parts) + b"]")
            except ValueError:
                got = []
                for x in parts:                # one line that does not read: the others still do
                    try:
                        got.append(json.loads(x))
                    except ValueError:
                        pass
            del parts
            yield from got
            del got
            i = j


def destroys(e):
    """Does this line take something away (summarize's "destructive", one line at a time)?  A file in the making
    going from the empty file it began as to content destroys nothing."""
    return bool((e["op"] in DESTRUCTIVE and not (e["op"] == "change" and e.get("mk") and not e.get("bs")))
                or (e["op"] == "adapter" and e.get("destructive")))


LIST_UNREAD = ("obj", "mt", "ct", "pm", "x", "lo", "stale", "nv", "w", "u", "t", "off", "ghost")
LIST_UNREAD_SET = frozenset(LIST_UNREAD)


def slim_line(e):
    """A diary line cut to what summarize() reads (and the helpers it calls: net_out, line_seen, owner_of,
    cloud_view, attr_dir): the fields in LIST_UNREAD go, and meta keeps its first two (owner_of reads meta[1]).  A
    delete line goes from about 1.8 KB to 1.2 KB once read.  A field summarize() starts to read must leave
    LIST_UNREAD."""
    for k in LIST_UNREAD_SET.intersection(e):
        del e[k]
    m_ = e.get("meta")
    if isinstance(m_, list) and len(m_) > 2:
        e["meta"] = m_[:2]
    return e


class GcPause:
    """The cyclic collector stays off while a request builds and drops one group's lines (a go-back's 100,000 are as
    many dicts, freed by their counts when the group is summarized, never by the collector).  Left on, the dicts
    alive in the middle of the call each time a collection runs make it look at them, and every few such passes one
    goes over every object the service holds (the diary index's groups too: the startup freeze does not cover them),
    holding the global lock: 1 to 2 full passes of about 0.1 s each in every `sk` after a go-back of 100,000 files
    (1,000,000-line diary, 7 Dec).  Counted, so two requests at once leave it off until both are done; it is turned
    back on only if it was on when the first came in."""
    lock = threading.Lock()
    n = 0
    was_on = False

    def __enter__(self):
        with GcPause.lock:
            if GcPause.n == 0:
                GcPause.was_on = gc.isenabled()
                gc.disable()
            GcPause.n += 1
        return self

    def __exit__(self, *_a):
        with GcPause.lock:
            GcPause.n -= 1
            if GcPause.n == 0 and GcPause.was_on:
                gc.enable()
        return False


def list_view(uid, gids, since, every, limit):
    """request "list": the groups, newest last, as groups() and summarize() make them, from the diary index's
    grouping (DIDX keeps it current as the diary is written) instead of the diary gone through again.  A group that
    cannot be in the answer is never read: one before since, one the caller may not see, and unless every is asked
    one of ScriptKitty's own go-backs or one with no line that takes something away (summarize would call it not
    destructive).  The rest are read and summarized newest first until limit are in the answer (the answer is the
    newest limit in time order, so an older one could not be in it).  -> (the rows, the database groups counted and
    not named)."""
    want, db_hidden = [], 0
    with DIDX.lock:
        rd = DIDX.group_read()
        undos = DIDX.gundos
        for g in DIDX.gorder:
            if g["t1"] < since:
                continue
            gid = g["id"]
            u = goback_after(g["key"], DIDX.glast[gid], undos)   # a go-back's own line belongs to whoever asked for it
            if g["key"] and g["key"][0] == "db" and uid != 0:
                db_hidden += 1                 # a database change is root's: counted, never named, for anybody else
                continue
            if not (uid == 0 or mine(g, uid) or (u is not None and u.get("by") == uid)):
                continue
            if not every and (gid not in DIDX.gmaybe or (g["key"] is not None and g["key"][0] == "sk")):
                continue
            offs = DIDX.goffs[gid]
            want.append((dict(g, ws=list(g["ws"])), u, offs, len(offs)))   # as they are now: lines read later add nothing
    want.sort(key=lambda w: (w[0]["t0"], w[0]["id"]))
    gs = []
    with rd, GcPause():
        for g, u, offs, k in reversed(want):
            if 0 < limit <= len(gs):
                break
            ents = [slim_line(dict(e) if rd.ents is not None else e) for e in rd.lines(offs[:k])]   # a test's own diary is not changed
            s_ = summarize(dict(g, e=ents), (uid, gids))
            del ents
            if u is not None and u.get("before"):
                s_["before_mark"] = u["before"]    # `back` to this bookmark takes that go-back back
            if every or (s_["destructive"] and not s_["by_sk"]):
                gs.append(s_)
    gs.reverse()                               # time order: a database line is written when it is read, so its number can come late
    return gs[-limit:], db_hidden


def one_group(gid):
    """request "show": (the group numbered gid with its lines, its go-back closing line), or (None, None)."""
    with DIDX.lock:
        rd = DIDX.group_read()
        try:
            g = DIDX.gby.get(gid)
        except TypeError:
            g = None                           # an id that cannot be a group's
        if g is None:
            rd.__exit__()
            return None, None
        gid = g["id"]
        offs = DIDX.goffs[gid]
        g, offs, u = dict(g, ws=list(g["ws"])), offs[:len(offs)], goback_after(g["key"], DIDX.glast[gid], DIDX.gundos)
    with rd, GcPause():
        return dict(g, e=list(rd.lines(offs))), u


def group_ids(want):
    """{diary number: the id of its `sk undo` line} for the numbers in want, by the same grouping as groups(), going
    through the diary once, one line at a time (iter_journal): no group keeps its lines, so the memory is the groups
    still open, not the diary.  The events thread breathes on the way (a go-back's part, see breathe)."""
    out = {}
    if not want:
        return out
    k = 0
    for g, e in _grouping(iter_journal(), False):
        if e["n"] in want:
            out[e["n"]] = g["id"]
        k += 1
        if not k & 4095:
            breathe()
    return out


class Grouper:
    """groups()'s grouping, one line at a time, kept between calls by whoever holds it (the diary index keeps one
    current, so request "list" does not group the whole diary again at every call).  keep: each group keeps its lines
    (g["e"])."""

    def __init__(self, keep):
        self.keep, self.open_, self.last = keep, {}, None

    def feed(self, e):
        """-> (the group this line is in, whether the line began it), or None for a line in no group."""
        if e["op"] in QUIET_OPS:
            return None
        w = e.get("w")
        rec = WHO.ids.get(w) or {}
        comm = rec.get("comm")
        g = None
        if e["op"] == "adapter" and e.get("kind") == DB_OWN:
            return None                    # a change our own go-back made in a database: never a line of its own
        if e["op"] == "adapter" and e.get("kind") == DB_LINE:
            # one transaction in one database = one line, numbered with the rest; it is not folded into the file
            # lines of the same seconds (and `last` is left as it was, so the next file line is not folded into it)
            key = ("db", e.get("xid"), e.get("db"))
            g = self.open_.get(key)
            new = g is None
            if new:
                g = {"id": e["n"], "t0": e["t"], "t1": e["t"], "key": key, "e": [], "ws": []}
                self.open_[key] = g
            if self.keep:
                g["e"].append(e)
            g["t0"], g["t1"] = min(g["t0"], e["t"]), max(g["t1"], e["t"])
            return g, new
        if w == SELF_ID:
            key = ("sk", e.get("u"))
        elif e.get("off"):
            key = ("off",)                 # happened while we were not running: its own group, nobody to name
        elif w is None or rec.get("sid") is None or comm in MEDIATORS:
            key = None
            if self.last is not None and abs(e["t"] - self.last["t1"]) <= 2.0:
                g = self.last
            else:
                key = ("m", comm)
        else:
            key = (rec["sid"], rec.get("pgid"))
        new = False
        if g is None:
            g = self.open_.get(key)
            if g is None or e["t"] - g["t1"] > GAP:
                g = {"id": e["n"], "t0": e["t"], "t1": e["t"], "key": key, "e": [], "ws": []}
                self.open_[key] = g
                new = True
        if self.keep:
            g["e"].append(e)
        g["t0"], g["t1"] = min(g["t0"], e["t"]), max(g["t1"], e["t"])
        if w and w not in g["ws"]:
            g["ws"].append(w)
        self.last = g
        return g, new


def _grouping(entries, keep):
    """groups()'s one pass.  keep: each group keeps its lines (g["e"]) and the pass yields (group, new) per line; else
    it yields (group, line) and keeps nothing."""
    gr = Grouper(keep)
    for e in entries:
        r = gr.feed(e)
        if r is not None:
            yield r if keep else (r[0], e)


def owner_of(e):
    """Whose the thing of a diary line was: written on the line, or in what was kept about a deleted thing,
    or in how a thing was before its permissions changed.  None when the line does not say."""
    own = e.get("uid")
    if own is None:
        m_ = (e.get("meta") if e.get("op") in ("delete", "rmdir")
              else e.get("before") if e.get("op") == "attr" else None)
        if isinstance(m_, (list, tuple)) and len(m_) > 1:
            own = m_[1]
    return own


def in_docker_group(cred):
    try:
        import grp
        return grp.getgrnam("docker").gr_gid in (cred[1] or [])
    except (KeyError, OSError):
        return False


def nearest_there(d, cache=None):
    """The nearest folder at or above d that is still there ("/" or "" when none is).  The answer is kept in the
    caller's cache under ("near", folder) for every folder the walk passed, so many lines under one removed folder
    cost one walk up, not one per line."""
    passed, near = [], d
    while near not in ("/", ""):
        k = ("near", near)
        if cache is not None and k in cache:
            near = cache[k]
            break
        if os.path.lexists(near):
            break
        passed.append(near)
        near = os.path.dirname(near)
    if cache is not None:
        for x in passed:
            cache[("near", x)] = near
        if near not in ("/", ""):
            cache[("near", near)] = near
    return near


def line_seen(cred, e, cache=None):
    """May this caller be told the names on this diary line?  Root: always.  Anyone else: a path only where
    they could list its folder by hand (decision P2, part a: no command names a path to a caller who could
    not list its folder).  When the folder went away along with the thing (the usual wreck), the nearest
    folder that still exists decides, and only for a thing that was the caller's own.  Services: anyone may
    list those.  Containers and volumes: only with the docker group."""
    if cred is None or cred[0] == 0:
        return True
    if e.get("op") == "adapter":
        if e.get("kind") == DB_LINE:
            return False                   # the diary does not say whose a database change was: root's
        return not str(e.get("kind") or "").startswith("docker.") or in_docker_group(cred)
    for p in (e.get("path"), e.get("to")):
        if not p:
            continue
        d = os.path.dirname(p) or "/"
        if can_list(cred, d, cache):
            continue
        near = nearest_there(d, cache)
        if near != d and owner_of(e) == cred[0] and can_list(cred, near or "/", cache):
            continue
        return False
    return True


def goback_of(g, undos):
    """The diary's closing line of the go-back that wrote this group (None when it is not a go-back's)."""
    if not (g["key"] and g["key"][0] == "sk"):
        return None
    return goback_after(g["key"], max(e["n"] for e in g["e"]), undos)


def goback_after(key, last, undos):
    """goback_of for a group known by its key and its last line's number."""
    if not (key and key[0] == "sk"):
        return None
    return next((x for x in undos if x["n"] > last and x.get("id") == key[1]), None)


def who_view(rec, cred=None):
    if not rec:
        return {}
    veil = cred is not None and cred[0] != 0   # a command line can hold a path: only their own programs' are shown
    out = {k: rec.get(k) for k in ("pid", "comm", "argv", "uid", "sid", "pgid", "tty", "cgroup")
           if rec.get(k) is not None and not (k == "argv" and veil and rec.get("uid") != cred[0])}
    if rec.get("agent_markers"):
        out["agent_markers"] = rec["agent_markers"]
    par, cur, n = [], rec, 0
    while cur and n < 12:
        nxt = WHO.ids.get(cur.get("par"))
        if not nxt:
            break
        par.append({"pid": nxt.get("pid"), "comm": nxt.get("comm"),
                    "argv": [] if (veil and nxt.get("uid") != cred[0]) else (nxt.get("argv") or [])[:8]})
        if nxt.get("agent_markers") and "agent_markers" not in out:
            out["agent_markers"] = nxt["agent_markers"]
        cur, n = nxt, n + 1
    out["parents"] = par
    return out


def cloud_view(e):
    """What the window may be told of one cloud line: {verb, host, path, kept}.  The line's `path` is 'METHOD
    scheme://host/path' (cloud.py); the query, any user:password@ and control characters are left out, and no
    key, header or body is ever on the line.  The same few lines are in win.py and mac.py (separate installs)."""
    if not str(e.get("kind") or "").startswith("cloud."):
        return None
    m = re.match(r"([A-Za-z]+) [A-Za-z][A-Za-z0-9+.-]*://([^/\s?#]*)([^\s?#]*)", str(e.get("path") or ""))
    method, host, path = (m.group(1).upper(), m.group(2).rsplit("@", 1)[-1], m.group(3)) if m else ("", "", "")
    verb = "made" if e.get("cls") == "create" else "deleted" if method == "DELETE" else "changed"
    clean = lambda x, n: "".join(ch for ch in x if ch.isprintable())[:n]
    return {"verb": verb, "host": clean(host, 100) or "an unknown host", "path": clean(path, 200),
            "kept": e.get("kept") if isinstance(e.get("kept"), bool) else None}


def attr_dir(e):
    """An attr line is about a folder: its stored mode ([mode, uid, gid] before or after, as on_attrib writes it via
    meta_of) says S_ISDIR.  A line without a mode is counted as a file, as before."""
    for k in ("after", "before"):
        v = e.get(k)
        if isinstance(v, (list, tuple)) and v and isinstance(v[0], int):
            return stat.S_ISDIR(v[0])
    return False


def summarize(g, cred=None):
    """cred: the caller it is for.  An ordinary user gets names only where they could list the folder; the
    rest is in the counts and in `hidden`.  Request "list" hands it lines cut by slim_line: a line field read here
    (or in what this calls) must not be in LIST_UNREAD."""
    ents = net_out(g["e"])
    c = collections.Counter()
    size, paths, lost, whats, clouds = 0, [], 0, [], []
    hid, seen_, adirs = 0, {}, 0
    # files written over in place that were there before this stretch (not made inside it, not a file still being
    # made from empty): the room counts these with the deletes (ui/moments.py BIG_REMOVED, the owner's rule 2026-11-15)
    made_ = {(e.get("fs"), e["h"]) if e.get("h") else e.get("path") for e in ents if e["op"] == "create"}
    over = 0
    for e in ents:
        if e["op"] == "change" and not (e.get("mk") and not e.get("bs")) and \
                ((e.get("fs"), e["h"]) if e.get("h") else e.get("path")) not in made_:
            over += 1
    for e in ents:
        op = e["op"]
        ok_ = line_seen(cred, e, seen_)
        if not ok_:
            hid += 1
        if op == "adapter":
            if e.get("what") and ok_:
                whats.append(e["what"])
            cv = cloud_view(e) if ok_ else None
            if cv:
                clouds.append(cv)
            continue
        c[op] += 1
        if op == "attr" and attr_dir(e):
            adirs += 1
        if op in ("delete", "change"):
            size += (e.get("size") if op == "delete" else e.get("bs")) or 0
            if e.get("lost") or (op == "change" and not e.get("before")):
                lost += 1
        if e.get("path") and ok_:
            paths.append(e["path"])
    where = ""
    if len(paths) == 1:
        where = paths[0]
    elif paths:
        try:
            where = os.path.commonpath(paths)
        except ValueError:
            where = ""
    # the one who started it: the process group's leader when we know it, else the first actor
    rec = None
    for w in g["ws"]:
        r = WHO.ids.get(w)
        if r and w != SELF_ID:
            lead = WHO.by_pid.get(r.get("pgid"))
            rec = lead if (lead and lead.get("sid") == r.get("sid") and lead.get("argv")) else r
            break
    if rec is None and g["ws"]:
        rec = WHO.ids.get(g["ws"][0])
    out = {"id": g["id"], "t0": g["t0"], "t1": g["t1"], "who": who_view(rec, cred), "hidden": hid,
           "by": [WHO.ids.get(w, {}).get("comm") or "?" for w in g["ws"]][:6],
           "counts": dict(c), "overwritten": over, "bytes": size, "where": where, "paths": paths[:50], "n": len(ents),
           # (a file in the making going from the empty file it began as to content destroys nothing)
           "destructive": any(destroys(e) for e in ents),
           "lost": lost, "undone": g["id"] in S.undone, "by_sk": g["key"] is not None and g["key"][0] == "sk"}
    if adirs:
        # how many of counts["attr"] are folders, so "changed settings on 5 files and 1 folder" (round 13);
        # kept out of `counts`, which clients add up as things
        out["attr_folders"] = adirs
    dbl = [e for e in g["e"] if e["op"] == "adapter" and e.get("kind") == DB_LINE]
    if dbl:
        # a change in a database: the diary holds no name of who made it (the database's log does not say)
        dbs = sorted({str(e.get("db")) for e in dbl if e.get("db")})
        out["where"] = ", ".join(dbs)
        out["who"] = {"comm": "database user, not recorded"}
        out["db"] = [{"xid": e.get("xid"), "database": e.get("db"), "change": e.get("dk"), "what": e.get("what"),
                      "tables": e.get("tables") or []} for e in dbl][:20]
    out["kinds"] = sorted({("cloud" if str(e.get("kind")).startswith("cloud.") else KIND_OF.get(str(e.get("kind")), "other"))
                           if e["op"] == "adapter" else "files"
                           for e in ents if e["op"] == "adapter" or e.get("path")})
    if clouds:
        out["cloud"] = clouds[:20]
    if g["key"] == ("off",):
        out["off"] = True
    if whats and not c:
        out["what"] = "; ".join(whats[:3])
    elif whats:
        out["also"] = whats[:5]
    return out


KEPTMEASURE = {}


def kept_measured(ents, gone):
    """Bytes the store really takes beyond the live files, per disk: each kept copy once, by its blocks.  The
    diary's sizes overcount (a copy named by several lines, copies in a store made again since), so status
    said "holding 637 MB" on a 241 MB disk (G11, 13 Nov).  Cached until the diary next changes."""
    key = (S.seq, JGEN[0])
    if KEPTMEASURE.get("key") == key:
        return KEPTMEASURE["per"]
    per, seen = {}, set()
    for fs in S.fss:
        n = 0
        inos = set()
        for e in ents:
            if e.get("fs") != fs.mnt or e["op"] not in ("delete", "change") or e["n"] in gone:
                continue
            o = e.get("obj") or e.get("before")
            if not isinstance(o, str) or not o or (fs.mnt, o) in seen:
                continue
            seen.add((fs.mnt, o))
            try:
                st = os.stat(obj_path(o), dir_fd=fs.sfd, follow_symlinks=False)
                if o.startswith("c:") and st.st_nlink > 1:
                    continue                           # the file is alive: the store holds nothing beyond it
                if o.startswith("s:") and (fs.tag + bytes.fromhex(o[2:])) in S.shadow:
                    continue
            except (OSError, ValueError, TypeError):
                continue                               # not in this store (let go, or a store made again)
            if st.st_ino in inos:
                continue                               # a grown picture's other names: its blocks once
            inos.add(st.st_ino)
            n += st.st_blocks * 512
        per[fs.mnt] = n
    KEPTMEASURE.clear()
    KEPTMEASURE.update(key=key, per=per)
    return per


def less_view(cred):
    """The stretches of time in which some moves were not written down one by one (fold gap lines, newest last),
    the ones still going on included.  A folder the caller could not list is counted, never named."""
    rows = list(S.lessgaps)[-10:] + [{"kind": "fold", "path": f["path"], "from": round(f["frm"], 3), "to": None,
                                       "count": f["n"]} for f in list(S.folds.values())]
    out, seen_ = [], {}
    for r in rows:
        r = dict(r)
        if cred[0] != 0 and r.get("path") and not can_list(cred, r["path"], seen_):
            r["path"] = None
        out.append(r)
    return out


def missed_view(cred):
    """The stretches in which the service fell behind and found things gone, with no copy (MISS_SPAN), newest last.
    A folder the caller could not list is counted, never named; a line about a whole disk is about everyone."""
    out, seen_ = [], {}
    for r in [r for r in S.missgaps if (r.get("to") or 0) - (r.get("from") or 0) >= MISS_SHOW][-10:]:
        r = dict(r)
        if cred[0] != 0 and r.get("path") and not can_list(cred, r["path"], seen_):
            r["path"], r["hidden"] = None, True
        out.append(r)
    return out


def kept_view(cred=None):
    """What the store holds beyond the live files, per disk, and how far back it reaches."""
    per = {fs.mnt: {"kept": 0, "things": 0} for fs in S.fss}
    oldest, big, more, seen_ = None, [], 0, {}
    # Gone through, never held whole: sk status asks this, and a whole-diary list cost 637 MB for a 118 MB diary
    # (finding 7).  Only the five biggest the caller may see are held.
    ents = JournalPass()
    gone = {e.get("ref") for e in ents if e["op"] == "released"}
    for e in ents:
        if e["op"] in ("delete", "change") and (e.get("obj") or e.get("before")) and e["n"] not in gone:
            b = (e.get("size") if e["op"] == "delete" else e.get("bs")) or 0
            p = per.get(e.get("fs"))
            if p is not None:
                p["things"] += 1
            if not line_seen(cred, e, seen_):
                more += 1                      # counted, never named
            elif len(big) < 5:
                heapq.heappush(big, (b, -e["n"], e))
            elif (b, -e["n"]) > big[0][:2]:
                heapq.heapreplace(big, (b, -e["n"], e))
        if e["op"] not in QUIET_OPS and (oldest is None or e["t"] < oldest):
            oldest = e["t"]
    for mnt, b in kept_measured(ents, gone).items():
        if mnt in per:
            per[mnt]["kept"] = b
    top = [{"path": e.get("path"), "bytes": b, "t": e["t"], "id": e["n"]}
           for b, _n, e in sorted(big, key=lambda x: (-x[0], -x[1]))]
    return per, oldest, top, more


def low_disks():
    """The disks low_view speaks of: nearly full, short of room for a copy, or with a write waiting for room."""
    short = {r["fs"] for r in list((S.noroom or {}).values()) if not r.get("capped")}   # no room for its copy
    return [fs for fs in S.fss if fs.free() < fs.floor or fs.mnt in short
            or any(h["_"][2] is fs for h in list(S.held.values()))]


def low_view(cred):
    """For each disk that is nearly full (or has a write waiting for room): how much ScriptKitty is holding
    there, the biggest things first, and the exact command that frees each.  Measured from the store itself,
    not from the diary's sizes.  Names in folders the caller could not list are counted, never shown.
    The walk over the diary index is kept between calls (LowSum): an ask counts again only what changed since."""
    low = low_disks()
    with DIDX.lock:
        keep = {fs.mnt for fs in low} if S.jfd >= 0 else set()
        for m in list(DIDX.low):
            if m not in keep:
                del DIDX.low[m]                # a disk no longer low: its walk is let go of (memory)
    if not low or S.jfd < 0:
        return []
    out, seen = [], {}
    for fs in low:
        pick = []
        with DIDX.lock:                        # sk status asks this too: the diary as DIDX keeps it, no whole pass
            DIDX.catch_up()
            thinned = DIDX.thinned.get(fs.mnt, 0)
            L = DIDX.low_sum(fs)
            held, dele = L.held, L.dele
            taken = set()
            for nb, isfile, _pos, path in L.order:     # biggest first, a folder before a file of the same size
                b = -nb
                if len(pick) >= 5 or b <= 0:
                    break
                if isfile:
                    if os.path.dirname(path) in taken:
                        continue
                    f = L.files[path]
                    pick.append((b, path, f[1], "deleted file" if f[2] else "older versions of a file", set(f[3]),
                                 L.mark_of(path)))
                else:
                    taken.add(path)
                    d = L.dirs[path]
                    pick.append((b, path, d[1], "folder", set(d[2]), L.mark_of(path)))
        big = []
        for b, path, n, kind, own, mark in pick:
            where = path if kind == "folder" else os.path.dirname(path)
            mine = False
            if cred[0] != 0 and own == {cred[0]}:
                # All of it is the caller's own.  Its folder may have been deleted along with it (the usual wreck):
                # then the nearest folder that still exists decides, since that is where they could have seen it.
                near = where
                while near not in ("/", "") and not os.path.isdir(near):
                    near = os.path.dirname(near)
                mine = near != where and can_list(cred, near or "/", seen)
            if cred[0] == 0 or mine or can_list(cred, where, seen):
                big.append({"path": path, "bytes": b, "count": n, "kind": kind, "bookmark": mark,
                            "free_cmd": "sudo sk free " + shlex.quote(path)})
            else:
                big.append({"path": None, "bytes": b, "count": n, "kind": kind, "free_cmd": None})
        # the sentence decided 13 Nov: how much of it is files that were deleted, and the one command for the disk
        out.append({"mnt": fs.mnt, "free_bytes": fs.free(), "size_bytes": fs.size, "held_bytes": held,
                    "deleted_bytes": dele, "older_bytes": held - dele,
                    "free_disk_cmd": "sudo sk free --disk " + shlex.quote(fs.mnt),
                    "waiting": sum(1 for h in list(S.held.values()) if h["_"][2] is fs),
                    "thinned": thinned, "biggest": big})
    return out


LOWHINT = {}


def low_hint(uid, gids):
    """What every other sk line says after its own output: one sentence per disk that is nearly full.  Cheap
    when no disk is short (no diary read); otherwise the low view, kept for 30 seconds per caller."""
    if not S.fss or S.jfd < 0 or not any(fs.free() < fs.floor for fs in S.fss):
        return []
    k = (uid, tuple(gids or ()), S.seq)       # anything new in the diary (a big rm) and it is read again
    c = LOWHINT.get(k)
    if c and time.monotonic() - c[0] < 30:
        return c[1]
    v = [{x: d.get(x) for x in ("mnt", "free_bytes", "size_bytes", "held_bytes", "deleted_bytes", "older_bytes",
                                "free_disk_cmd")} for d in low_view((uid, gids))]
    LOWHINT.clear()
    LOWHINT[k] = (time.monotonic(), v)
    return v


# ------------------------------------------------------------------ what sk status needs from the diary, kept current
OBJ_RECHECK = 600.0                            # every kept copy is looked at again this often (the index's own thread)
OBJ_SETTLE = 60.0                              # a copy changed more recently is looked at again at every ask: its
                                               # blocks are still being counted (delayed allocation; on ZFS st_blocks
                                               # moved seconds after the write in this row's first run, 4 Dec)
IDX_FOLLOW = 2.0                               # how often the index's own thread reads the lines written since
_MISS = (None, 0, 0, 0)                        # a kept copy that is not in the store (let go, or a store made again)


class DiaryIndex:
    """What sk status asks of the diary, kept current instead of gone through again at every call.  Measured on the
    lanes CT (4 Dec, tests/dblines/check-status-fast-linux.py): over a diary of 600,000 lines (153 MB) sk status took
    10 to 12 s on main 014add2, because kept_view, kept_measured, low_view and in_the_way each went through the whole
    diary again at every call (about seven passes of 1.2 s each, on the request's thread) and kept_measured looked at
    every kept copy again (140,000 stat calls, about 1.5 s) after any new line.  A person types sk status first, and
    ten seconds of nothing reads as broken.
    Here the diary is read once, from where the last look stopped: at the start on the index's own thread (never the
    events thread), then only the lines written since, by that thread every IDX_FOLLOW seconds and by whoever asks.
    A diary written again (expire moves JGEN) or replaced is read again from its first line.  A last line still
    being written (or cut short) is left for the next look unless it already reads whole: a reader going through
    the whole diary counts it then too, and the next line written after half a line starts with a newline (S.jtorn).
    A kept copy is looked at (stat) at every ask while it changed in the last OBJ_SETTLE seconds, then once more
    when a new line names it, when a delete line names its file,
    after a go-back (an undo line: it can make a kept copy a live file's second name again), when the diary is read
    again from its start, and every OBJ_RECHECK seconds from the index's own thread.  Before 4 Dec any new line made
    every copy be looked at again; a store change that no line names is now seen at the latest OBJ_RECHECK later.
    A test that puts its own diary in place (read_journal replaced) gets the index rebuilt from it at every look."""

    def __init__(self):
        self.lock = threading.RLock()
        self.thread = None                     # the index's own thread, once started
        self.swept = 0.0
        self.sweeping = None                   # (disk, thing) named while a sweep was out (its result is older)
        self.stgen = 0                         # moves when every look is dropped (a sweep out then is thrown away)
        self._reset()

    def _reset(self):
        self.gen = self.ino = None
        self.off = 0                           # bytes of the diary read so far (whole lines only)
        self.end_n = 0                         # the number of the newest line read
        self.built = False                     # the diary read to its end at least once since this reset
        self.live = {}                         # line number -> (disk, kept thing, path, bookmark, delete?) for every
                                               # change or delete line that holds a copy nobody let go of
        self.gone = set()                      # let go before their own line was read (never seen; kept exact)
        self.refs = {}                         # disk -> {kept thing: how many live lines name it}
        self.things = collections.Counter()    # disk -> live lines
        self.oldest = None                     # the oldest moment the diary reaches (kept_view's oldest)
        self.mark = 0                          # the newest bookmark's number (a mark or undo line)
        self.since = {}                        # disk -> files (h) changed since that bookmark (pinned_by_marks)
        self.pinc = {}                         # disk -> {line: bs}: before-pictures a bookmark holds (the path and
                                               # the bookmark are live[line]'s own: one record per line, not two)
        self.pheap = {}                        # disk -> heap of -(bs << PIN_SHIFT | line) over pinc, one int each;
                                               # let-go lines leave it lazily (biggest_pinned, _drop)
        self.thinned = collections.Counter()   # disk -> in-between versions let go to make room (low_view)
        self.offs = {"noroom": [], "thin": [], "swap": []}    # where the lines noroom_map, thin_rows, swap_gone read are
        self.canon = {}                        # one copy of each disk and path string, however many lines name it
        # request "list"'s grouping (groups() without the lines), kept current as the diary is read (see list_view)
        self.gr = Grouper(False)
        self.gorder = []                       # the groups in the order made, each with no lines
        self.gby = {}                          # group id -> its group
        self.goffs = {}                        # group id -> where each of its lines starts in the diary (bytes; a
                                               # test's own diary: the line's place in its list)
        self.glast = {}                        # group id -> the number of its newest line
        self.gmaybe = set()                    # ids of the groups with a line that takes something away
        self.gundos = []                       # the go-back closing lines
        self.tents = None                      # a test's own diary, as read at the last look
        self._unlook()

    def _unlook(self):
        self.stc = {}                          # disk -> {kept thing: (blocks, links, owner, inode)}: what stat said
        self.fresh = set()                     # (disk, thing) named by a line read since its last look
        self.cold = True                       # nothing looked at yet: the index's thread looks at all of them
        self.low = {}                          # disk -> LowSum (low_view's walk, kept between calls)
        self.stgen += 1

    # --- reading
    def _src(self):
        """(path of the diary, or None) and whether a test put its own diary in place."""
        if read_journal is not _READ_JOURNAL:
            return None, True
        try:
            return S.fss[0].root + "/journal.jsonl", False
        except (AttributeError, IndexError):
            return None, False

    def catch_up(self):
        """Read the lines written since the last look.  Call with self.lock held."""
        path, test = self._src()
        if test:
            self._reset()
            self.tents = read_journal()
            for i, e in enumerate(self.tents):
                self._take(e, -1)
                self._group(e, i)
            self.built = True
            return
        if path is None:
            self._reset()
            return
        try:
            f = open(path, "rb")
        except OSError:
            self._reset()
            return
        with f:
            st = os.fstat(f.fileno())
            if self.gen != JGEN[0] or self.ino != (st.st_dev, st.st_ino) or st.st_size < self.off:
                self._reset()
                self.gen, self.ino = JGEN[0], (st.st_dev, st.st_ino)
            if st.st_size == self.off:
                self.built = True
                return
            f.seek(self.off)
            off, rest = self.off, b""
            while True:
                chunk = f.read(4 << 20)
                if not chunk:
                    break
                buf = rest + chunk if rest else chunk
                cut = buf.rfind(b"\n") + 1
                pos = 0
                while pos < cut:
                    nl = buf.index(b"\n", pos) + 1
                    self._line(buf[pos:nl], off)
                    off += nl - pos
                    pos = nl
                rest = buf[cut:]
            if rest and self._line(rest, off):
                off += len(rest)               # it reads whole: a reader of the whole diary counts it too
            self.off = off
            self.built = True

    def _line(self, raw, off):
        try:
            e = json.loads(raw)
        except ValueError:
            return False
        try:
            self._take(e, off)
        except Exception:
            pass                               # one line that does not fit must not hide the lines after it
        self._group(e, off)
        return True

    def _group(self, e, off):
        """One line into request "list"'s grouping: the same groups groups() makes, kept as the diary grows."""
        try:
            if e["op"] == "undo":
                self.gundos.append(e)
            r = self.gr.feed(e)
            if r is None:
                return
            g, new = r
            gid = g["id"]
            if new:
                self.gorder.append(g)
                self.gby[gid] = g
                self.goffs[gid] = array.array("q")
            self.goffs[gid].append(off)
            n = e["n"]
            if n > self.glast.get(gid, n - 1):
                self.glast[gid] = n
            if gid not in self.gmaybe and destroys(e):
                self.gmaybe.add(gid)
        except Exception:
            pass                               # one line that does not fit must not hide the lines after it

    def group_read(self):
        """Catch up, and -> a GroupRead over the diary file this index read: the lines at the places in goffs, parsed.
        Call with self.lock held; the GroupRead may be used after it is let go (the file stays open, so a diary
        written again since, a new file, is not mixed in)."""
        path, test = self._src()
        if test or path is None:
            self.catch_up()
            return GroupRead(None, self.tents if test else [])
        f = None
        for _ in range(3):
            self.catch_up()
            if f is not None:
                f.close()
            try:
                f = open(path, "rb")
            except OSError:
                return GroupRead(None, [])
            st = os.fstat(f.fileno())
            if self.ino == (st.st_dev, st.st_ino) and st.st_size >= self.off:
                break                          # the file the index read (else it was written again since: once more)
        return GroupRead(f, None)

    def _take(self, e, off):
        op, n = e["op"], e["n"]
        if n > self.end_n:
            self.end_n = n
        if op not in QUIET_OPS and (self.oldest is None or e["t"] < self.oldest):
            self.oldest = e["t"]
        mnt = e.get("fs")
        if isinstance(mnt, str):
            mnt = self.canon.setdefault(mnt, mnt)
        if op in ("unprotected", "held"):
            self._off("noroom", e, off)
        elif op == "released":
            ref = e.get("ref")
            x = self.live.pop(ref, None)
            if x is not None:
                self._drop(ref, x)
            elif isinstance(ref, int) and ref > n:
                self.gone.add(ref)
            if e.get("thin"):
                self.thinned[mnt] += 1
                self._off("thin", e, off)
            if e.get("swap") and e.get("path"):
                self._off("swap", e, off)
        elif op in ("mark", "undo"):
            self.mark = n
            self.since = {}
            if op == "undo":
                self._unlook()                 # a go-back can make a kept copy a live file's second name again
        elif op in ("delete", "change"):
            h, mark = e.get("h"), 0
            if op == "change" and h and mnt is not None:
                s = self.since.setdefault(mnt, set())
                if self.mark and h not in s:
                    mark = self.mark           # the state at that bookmark is this line's before-picture (R30)
                s.add(h)
            if isinstance(h, str):
                for o in ("c:" + h, "s:" + h):     # its file's second name or picture may hold it alone now
                    self._dirty(mnt, o)
            o = e.get("obj") or e.get("before")
            if o and n not in self.gone:
                p = e.get("path")
                if isinstance(p, str):
                    p = self.canon.setdefault(p, p)
                self.live[n] = (mnt, o, p, mark, op == "delete")
                L = self.low.get(mnt)
                if L is not None:
                    L.new.append(n)
                self.things[mnt] += 1
                if isinstance(o, str):
                    r = self.refs.setdefault(mnt, {})
                    r[o] = r.get(o, 0) + 1
                    self._dirty(mnt, o)
                b = e.get("before")
                if mark and isinstance(b, str) and b and p:
                    bs = e.get("bs") or 0
                    if isinstance(bs, float):
                        bs = int(bs)
                    if isinstance(bs, int) and bs >= 0 and isinstance(n, int) and 0 < n < PIN_LINE:
                        self.pinc.setdefault(mnt, {})[n] = bs     # (a size below 0 was never named before either)
                        heapq.heappush(self.pheap.setdefault(mnt, []), -((bs << PIN_SHIFT) | n))

    def _off(self, kind, e, off):
        self.offs[kind].append(off if off >= 0 else e)

    def _dirty(self, mnt, o):
        """A line names this kept thing: what stat said of it before may be old."""
        c = self.stc.get(mnt)
        if c is not None:
            c.pop(o, None)
        L = self.low.get(mnt)
        if L is not None:
            L.named.add(o)
        if not self.cold and o in self.refs.get(mnt, ()):
            self.fresh.add((mnt, o))           # the index's thread looks at it again soon
        if self.sweeping is not None:
            self.sweeping.add((mnt, o))

    def _drop(self, n, x):
        mnt, o = x[0], x[1]
        self.things[mnt] -= 1
        L = self.low.get(mnt)
        if L is not None and isinstance(o, str):
            L.lost.add((o, n))
        if isinstance(o, str):
            r = self.refs.get(mnt)
            if r is not None and o in r:
                r[o] -= 1
                if r[o] <= 0:
                    del r[o]
                    c = self.stc.get(mnt)
                    if c is not None:
                        c.pop(o, None)
                    self.fresh.discard((mnt, o))
        p = self.pinc.get(mnt)
        if p and p.pop(n, None) is not None:
            h = self.pheap.get(mnt)
            if h is not None and len(h) > 2 * len(p) + 64:
                h[:] = [-((bs << PIN_SHIFT) | k) for k, bs in p.items()]    # mostly let-go lines: build it again
                heapq.heapify(h)

    def biggest_pinned(self, mnt):
        """(bytes, path, bookmark) of the biggest before-picture a bookmark holds on this disk, the newest line
        among equal ones (what the walk over every pinned line chose before 4 Dec), or None.  Call with self.lock
        held.  Lines let go since they were pushed leave the heap's top here, so an ask costs one heap pop per line
        let go, not a walk of every pinned line (150,000 at 50 bookmarks: tests/dblines/check-diaryindex-pinned-linux.py)."""
        p = self.pinc.get(mnt) or {}
        h = self.pheap.get(mnt)
        while h:
            v = -h[0]
            n, bs = v & (PIN_LINE - 1), v >> PIN_SHIFT
            x = self.live.get(n)
            if x is not None and p.get(n) == bs:
                return bs, x[2], x[3]
            heapq.heappop(h)
        return None

    def busy(self):
        """True while the index's own thread has not yet read the diary to its end after a start (or after the
        diary was written again) and the caller is the events thread or the permission thread: those never wait
        for it.  On main, noroom_map's first read went through the whole diary on the events thread (room_back)."""
        return (self.thread is not None and not self.built
                and threading.current_thread().name in ("MainThread", "perm"))

    def lines(self, kind):
        """The lines of one kind ("noroom": unprotected and held, "thin" and "swap": released), oldest first, read
        again from the diary where they are (they are few; the index does not hold them)."""
        with self.lock:
            self.catch_up()
            offs = list(self.offs[kind])
            path, test = self._src()
            if test or not offs:
                return [x for x in offs if isinstance(x, dict)]
            out = []
            try:
                with open(path, "rb") as f:
                    for o in offs:
                        f.seek(o)
                        try:
                            out.append(json.loads(f.readline()))
                        except ValueError:
                            pass
            except OSError:
                pass
            return out

    # --- the kept copies themselves
    @staticmethod
    def _look(fs, o):
        """(what stat says, whether it may be kept): a copy changed in the last OBJ_SETTLE seconds is not kept."""
        try:
            st = os.stat(obj_path(o), dir_fd=fs.sfd, follow_symlinks=False)
        except (OSError, ValueError, TypeError):
            return _MISS, True
        return (st.st_blocks, st.st_nlink, st.st_uid, st.st_ino), time.time() - st.st_ctime > OBJ_SETTLE

    def stat_of(self, fs, o):
        """(blocks, links, owner, inode) of a kept thing on this disk; blocks None when it is not in the store.
        Call with self.lock held."""
        c = self.stc.setdefault(fs.mnt, {})
        r = c.get(o)
        if r is None:
            r, keep = self._look(fs, o)
            if keep:
                c[o] = r
                self.fresh.discard((fs.mnt, o))
        return r

    def low_sum(self, fs):
        """low_view's walk over this index for one disk, brought up to date (LowSum).  Call with self.lock held."""
        L = self.low.get(fs.mnt)
        if L is None:
            L = self.low[fs.mnt] = LowSum(fs.mnt)
            L.build(self, fs)
        else:
            L.bring(self, fs)
        return L

    def low_keep(self):
        """Keep low_view's walk ready for the disks it speaks of, here on the index's own thread, so the first
        sk status after a start does not make it on the request's thread.  Call with self.lock held."""
        try:
            low = low_disks() if S.jfd >= 0 else []
            keep = {fs.mnt for fs in low}
            for m in list(self.low):
                if m not in keep:
                    del self.low[m]
            for fs in low:
                self.low_sum(fs)
        except Exception:
            log("diary index:", traceback.format_exc())

    def measured(self, fs):
        """kept_measured for one disk: each kept copy once, by its blocks (and a shared copy's blocks once).
        Call with self.lock held."""
        by_ino = {}
        for o in self.refs.get(fs.mnt, ()):
            b, links, _uid, ino = self.stat_of(fs, o)
            if b is None:
                continue
            if o.startswith("c:") and links > 1:
                continue                           # the file is alive: the store holds nothing beyond it
            if o.startswith("s:"):
                try:
                    if (fs.tag + bytes.fromhex(o[2:])) in S.shadow:
                        continue
                except ValueError:
                    continue
            if b > by_ino.get(ino, -1):
                by_ino[ino] = b                    # several names of one copy: its blocks once (the newest look)
        return sum(by_ino.values()) * 512

    def sweep(self, every):
        """Look at the kept copies again off the lock (every one, or only those named since their last look), and
        put in each result whose thing no line named meanwhile.  The index's own thread."""
        with self.lock:
            if every:
                todo = [(fs, list(self.refs.get(fs.mnt, ()))) for fs in list(S.fss)]
                self.fresh = set()
            else:
                by = {fs.mnt: fs for fs in S.fss}
                todo = collections.defaultdict(list)
                for mnt, o in self.fresh:
                    if mnt in by:
                        todo[by[mnt]].append(o)
                todo = list(todo.items())
                self.fresh = set()
            self.sweeping, gen = set(), self.stgen
        got = {}
        try:
            for fs, objs in todo:
                d = got[fs.mnt] = []
                for i, o in enumerate(objs):
                    if i % 1000 == 999:
                        self._give_way()       # 140,000 stat calls must not hold the GIL against a request
                    d.append((o,) + self._look(fs, o))
        finally:
            with self.lock:
                named, self.sweeping = self.sweeping, None
                if gen == self.stgen:
                    for mnt, d in got.items():
                        r = self.refs.get(mnt, {})
                        c = self.stc.setdefault(mnt, {})
                        L = self.low.get(mnt)
                        for o, v, keep in d:
                            if o in r and (mnt, o) not in named:
                                if keep:
                                    if L is not None and c.get(o) != v:
                                        L.named.add(o)         # its look changed: low_view counts it again
                                    c[o] = v
                                else:
                                    self.fresh.add((mnt, o))   # still settling: looked at again next round
                    if every:
                        self.low_keep()                        # before cold ends: the first ask finds it ready
                        self.swept, self.cold = time.monotonic(), False

    @staticmethod
    def _give_way():
        """While a request is being answered (Busy), wait for it, up to 2 s at a time.  A real PC, 7 Dec (faadf31):
        the first sk after a restart still took 2.3 to 2.6 s, its list thread often asleep while this thread, idle
        before the request, burned 0.4 s of CPU beside it.  A request that needs the index catches it up itself."""
        t0 = time.monotonic()
        while Busy.n > 0 and time.monotonic() - t0 < 2.0:
            time.sleep(0.01)
        return time.monotonic() - t0

    def loop(self):
        """The index's own thread: the first read at the start, then the lines written since every IDX_FOLLOW
        seconds, and every kept copy looked at again every OBJ_RECHECK seconds (or when a go-back dropped them)."""
        self.thread = threading.current_thread()
        said = False
        while True:
            try:
                if S.fss and S.jfd >= 0:
                    self._give_way()           # a request being answered goes first (Busy)
                    with self.lock:
                        if self.end_n != S.seq or self.gen != JGEN[0]:
                            self.catch_up()
                        if not said and self.built:
                            said = True
                            mem_phase("diary read by its index (%d line%s, %d holding a copy)"
                                      % (self.end_n, "" if self.end_n == 1 else "s", len(self.live)))
                    # the first reads sk status (and the events thread) would otherwise make, here, off both
                    # (outside self.lock: noroom_map takes NRLOCK first, then this lock)
                    if S.noroom is None or S.nr_stale:
                        noroom_map()
                    if S.thin is None:
                        thin_rows()
                    if S.swapgone is None and (S.swapf or S.nopic):
                        swap_gone()
                    if self.cold or time.monotonic() - self.swept > OBJ_RECHECK:
                        self.sweep(True)
                    elif self.fresh:
                        self.sweep(False)
            except Exception:
                log("diary index:", traceback.format_exc())
            time.sleep(IDX_FOLLOW)


PIN_SHIFT = 44                                 # a pinned line's heap key: its bytes above, its line number below
PIN_LINE = 1 << PIN_SHIFT
DIDX = DiaryIndex()


def sorted_in_steps(base, add, step=5000):
    """sorted(base + add), for a base already in order, without one sort over all of it: a single sort holds the
    global lock until it ends, and over the first walk's few hundred thousand keys that was the events thread's
    longest wait (status-fast gate, 6 Dec: main_gap 0.137 s on the Pi).  Sorted a step at a time and merged, the
    lock is let go of all along (a test machine, 300,000 keys: one sort 0.40 s with a 0.405 s wait; in steps of
    5,000 0.46 s with a 0.004 s wait)."""
    parts = [sorted(add[i:i + step]) for i in range(0, len(add), step)]
    if base:
        parts.append(base)
    return list(heapq.merge(*parts))


class LowSum:
    """low_view's walk over the diary index for one nearly-full disk, kept between calls and moved by what changed
    since.  Measured 6 Dec (tests/dblines/check-status-fast-linux.py, 600,000 lines): with the walk made again at
    every sk status, status took 1.0 to 1.7 s on the Pi (0.31 to 0.38 s on the lanes CT).
    As the walk: each kept thing counts once, from the oldest live line naming it (its path, bookmark and whether
    it was a delete), by its blocks as stat says, unless it is not in the store, a live file's second name or a
    standing picture.  The index tells it what moved: lines read since (DiaryIndex._take), things a line named
    (_dirty) or whose look changed (sweep), lines let go of (_drop).  A thing still settling (changed in the last
    OBJ_SETTLE seconds) is looked at again at every ask, as the walk did; a picture that started or stopped standing
    is counted again.  Files and folders are kept in the walk's order: biggest first, a folder before a file of the
    same size, then by the line that first counted it (the walk's order of first sight, as the diary is in line
    order), so the five biggest are read off the top.  Call everything with DIDX.lock held."""

    def __init__(self, mnt):
        self.mnt = mnt
        self.first = {}                        # thing -> the oldest live line naming it on this disk
        self.cnt = {}                          # counted thing -> (line, bytes, path, delete?, owner, bookmark)
        self.files = {}                        # path -> [bytes, things, deleted things, Counter of owners,
                                               #          {line: bookmark}, {line}, what order holds of it]
        self.dirs = {}                         # folder -> [bytes, files, Counter of owners (once per file),
                                               #            {each file's first line}, its key in order]
        self.held = self.dele = 0
        self.order = []                        # sorted (-bytes, 0 for a folder / 1 for a file, first line, path)
        self.shad = frozenset()                # the standing pictures on this disk, as "s:" things
        self.unsettled = set()                 # things looked at while still settling
        self.new = []                          # live lines read since
        self.named = set()                     # things a line named, or whose look changed, since
        self.lost = set()                      # (thing, line) let go of since

    def _shad(self, fs):
        k = len(fs.tag)
        return frozenset("s:" + h[k:].hex() for h in list(S.shadow) if h[:k] == fs.tag)

    @staticmethod
    def _ok(o):
        return isinstance(o, str) and o and o[0] != "P"

    def build(self, D, fs):
        self.shad = self._shad(fs)
        for n, x in D.live.items():            # oldest line first, as the diary
            o = x[1]
            if x[0] == self.mnt and self._ok(o) and o not in self.first:
                self.first[o] = n
        self._count(D, fs, list(self.first))
        self.new, self.named, self.lost = [], set(), set()

    def bring(self, D, fs):
        todo, self.unsettled = self.unsettled, set()
        shad = self._shad(fs)
        if shad != self.shad:
            todo |= shad ^ self.shad
            self.shad = shad
        todo |= self.named
        self.named = set()
        want = {o for o, n in self.lost if self.first.get(o) == n}     # its oldest line was let go of
        self.lost = set()
        if want:
            todo |= want
            for o in want:
                del self.first[o]
            for n, x in D.live.items():        # the next oldest line naming it, if any
                o = x[1]
                if x[0] == self.mnt and isinstance(o, str) and o in want:
                    self.first[o] = n
                    want.discard(o)
                    if not want:
                        break
        for n in self.new:
            x = D.live.get(n)
            if x is not None and x[0] == self.mnt and self._ok(x[1]) and x[1] not in self.first:
                self.first[x[1]] = n
                todo.add(x[1])
        self.new = []
        if todo:
            self._count(D, fs, todo)

    def mark_of(self, path):
        f = self.files.get(path)
        if not f or not f[4]:
            return None
        return f[4][max(f[4])]                 # the newest counted line's bookmark, as the walk kept it

    def _count(self, D, fs, objs):
        stc = D.stc.setdefault(self.mnt, {})
        touched = set()
        for o in objs:
            old = self.cnt.pop(o, None)
            if old is not None:
                self._add(old, -1, touched)
            n = self.first.get(o)
            x = D.live.get(n) if n is not None else None
            if x is None:
                continue
            blocks, links, uid, _ino = stc.get(o) or D.stat_of(fs, o)
            if o not in stc:
                self.unsettled.add(o)          # still settling: looked at again at the next ask
            if blocks is None:
                continue
            if o.startswith("c:") and links > 1:
                continue                       # the file is alive: the store holds nothing beyond it
            try:
                if o.startswith("s:") and (fs.tag + bytes.fromhex(o[2:])) in S.shadow:
                    continue
            except ValueError:
                continue
            rec = (n, blocks * 512, x[2] or "?", x[4], uid, x[3])
            self.cnt[o] = rec
            self._add(rec, 1, touched)
        self._apply(touched)

    def _add(self, rec, sign, touched):
        n, b, p, dl, uid, pin = rec
        f = self.files.get(p)
        if f is None:
            f = self.files[p] = [0, 0, 0, collections.Counter(), None, set(), None]
        f[0] += sign * b
        f[1] += sign
        self.held += sign * b
        if dl:
            f[2] += sign
            self.dele += sign * b
        if sign > 0:
            f[3][uid] += 1                     # whose it is: read from the kept copy itself
            f[5].add(n)
            if pin and f[4] is None:
                f[4] = {}                      # a file's bookmarks: made only once one of its lines has one
            if pin:
                f[4][n] = pin
        else:
            f[3][uid] -= 1
            if f[3][uid] <= 0:
                del f[3][uid]
            f[5].discard(n)
            if f[4]:
                f[4].pop(n, None)
        touched.add(p)

    def _apply(self, touched):
        """Files whose things changed: their folders, and both in order."""
        rm, add, tdirs = [], [], set()
        for p in touched:
            f = self.files.get(p)
            if f is None:
                continue
            old = f[6]
            # owners as a sorted tuple, not a frozenset: 48 bytes for one owner instead of 216, once per file
            new = (f[0], tuple(sorted(f[3])), min(f[5])) if f[1] > 0 else None
            if new is None and old is None:
                del self.files[p]
                continue
            if new == old:
                continue
            d = os.path.dirname(p) or "/"
            dd = self.dirs.get(d)
            if dd is None:
                dd = self.dirs[d] = [0, 0, collections.Counter(), set(), None]
            if old is not None:
                rm.append((-old[0], 1, old[2], p))
                dd[0] -= old[0]
                dd[1] -= 1
                dd[3].discard(old[2])
                for u in old[1]:
                    dd[2][u] -= 1
                    if dd[2][u] <= 0:
                        del dd[2][u]
            if new is not None:
                add.append((-new[0], 1, new[2], p))
                dd[0] += new[0]
                dd[1] += 1
                dd[3].add(new[2])
                for u in new[1]:
                    dd[2][u] += 1
                f[6] = new
            else:
                del self.files[p]
            tdirs.add(d)
        for d in tdirs:
            dd = self.dirs[d]
            key = (-dd[0], 0, min(dd[3]), d) if dd[1] >= 3 and d != "/" else None
            if key != dd[4]:
                if dd[4] is not None:
                    rm.append(dd[4])
                if key is not None:
                    add.append(key)
                dd[4] = key
            if dd[1] <= 0:
                del self.dirs[d]
        if len(rm) + len(add) > 2000:          # the first walk, or much moved: sort once
            drop = set(rm)
            self.order = sorted_in_steps([k for k in self.order if k not in drop], add)
        else:
            for k in rm:
                i = bisect.bisect_left(self.order, k)
                if i < len(self.order) and self.order[i] == k:
                    del self.order[i]
            for k in add:
                bisect.insort(self.order, k)


def kept_now():
    """sk status: per disk, the kept things and the bytes they take, and the oldest moment the diary reaches
    (kept_view without its five biggest, from DIDX: no pass through the diary)."""
    with DIDX.lock:
        DIDX.catch_up()
        per = {fs.mnt: {"kept": DIDX.measured(fs), "things": DIDX.things.get(fs.mnt, 0)} for fs in S.fss}
        return per, DIDX.oldest



def fs_view(per):
    out = []
    stand = collections.Counter()
    for hk, sg in list(S.shadow.items()):
        stand[hk[0]] += sg[0]
    for fs in S.fss:
        packs = 0
        try:
            for de in os.scandir(fs.root + "/packs"):
                packs += de.stat().st_size
        except OSError:
            pass
        out.append({"mnt": fs.mnt, "type": fs.type, "cow": fs.cow, "hidden": fs.hidden, "free_bytes": fs.free(),
                    "system": fs.idx == 0,
                    "unwatch_cmd": None if fs.idx == 0 else "sudo sk letgo " + shlex.quote(fs.mnt),
                    "size_bytes": fs.size, "kept_bytes": per.get(fs.mnt, {}).get("kept", 0),
                    "standing_bytes": 0 if fs.cow else stand.get(fs.idx, 0), "packs_bytes": packs})
    return out


# ------------------------------------------------------------------ letting old things go
def refs_of(ents):
    r = set()
    for e in ents:
        o = (e.get("obj") or e.get("before")) if e.get("op") in ("delete", "change") else None
        if isinstance(o, str) and o:
            r.add((e.get("fs"), o))
    return r


def drop_obj(fs, obj):
    if obj.startswith("P"):
        return
    name = obj_path(obj)
    try:
        if obj.startswith("c:"):
            if os.stat(name, dir_fd=fs.sfd, follow_symlinks=False).st_nlink > 1:
                return                      # the file is alive again: this is its live tracker
        elif obj.startswith("s:") and (fs.tag + bytes.fromhex(obj[2:])) in S.shadow:
            return
        os.unlink(name, dir_fd=fs.sfd)
    except OSError:
        pass


def untrack(fs):
    """btrfs and xfs: no file carries a second name any more.  Take away the ones an older build of ScriptKitty made
    here.  Each such file gets a clone first if it has none.  A name whose file has no other name left is the kept
    copy of a deleted file (the diary points at it): it stays until its keep time ends."""
    n = left = 0
    for i in range(256):
        d = "cur/%02x" % i
        try:
            dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fs.sfd)
        except OSError:
            continue
        try:
            for nm in os.listdir(dfd):
                try:
                    st = os.stat(nm, dir_fd=dfd, follow_symlinks=False)
                    if st.st_nlink <= 1 or not stat.S_ISREG(st.st_mode):
                        continue
                    hk = fs.tag + bytes.fromhex(nm)
                    with S.ilock(hk):
                        if hk not in S.shadow and hk not in S.small and st.st_size > SMALL:
                            fd = os.open(nm, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
                            try:
                                make_shadow(fs, hk, fd, st)
                            finally:
                                os.close(fd)
                        if hk in S.shadow or hk in S.small or st.st_size <= SMALL:
                            os.unlink(nm, dir_fd=dfd)
                            S.tsig.pop(hk, None)
                            n += 1
                        else:
                            left += 1
                except (OSError, ValueError):
                    left += 1
        finally:
            os.close(dfd)
    if n or left:
        log("%s: took away %d second names an older build made%s"
            % (fs.mnt, n, "" if not left else "; %d stay (no clone could be made of those files)" % left))


def sweep_store(fs, gone=None):
    """Runs before this disk is watched, so nothing else is touching its store yet.

    gone: a list to add each removed store name to (kind/xx/name), for the SK_DEBUG_NAMEBACK log line."""
    # gone through once, never held whole: at every start, before the walk (a diary of 900,000 lines held as a
    # list is over 1 GB; 118 MB took 637 MB on 26 Nov, see iter_journal)
    refs = {o for m, o in refs_of(JournalPass()) if m == fs.mnt}
    # copies of things we knew when we were last running stay until gap_pass has compared: a thing removed while
    # we were not running has no diary line yet, and its copy here is the only way back
    known = {h[1:].hex() for h in fs.old["files"]} if fs.old is not None else set()
    n = 0
    for kind, tag in (("shd", "s:"), ("obj", "o:"), ("cur", "c:")):
        for i in range(256):
            d = "%s/%02x" % (kind, i)
            try:
                names = os.listdir("%s/%s" % (fs.root, d))
            except OSError:
                continue
            for nm in names:
                if tag + nm in refs or (kind != "obj" and nm in known):
                    continue
                try:
                    if kind == "cur" and os.stat(d + "/" + nm, dir_fd=fs.sfd, follow_symlinks=False).st_nlink > 1:
                        continue               # the file it tracks is alive
                    os.unlink(d + "/" + nm, dir_fd=fs.sfd)
                    n += 1
                    if gone is not None:
                        gone.append(d + "/" + nm)
                except OSError:
                    pass
    return n


def tidy_store(fs, mnt):
    """At start, before this disk is watched: clears store files nothing refers to any more, and says so."""
    try:
        gone = [] if nameback_debug() else None
        swept = sweep_store(fs, gone)
        if swept:
            log("cleared %d leftover store files on %s" % (swept, mnt))
        if gone:
            # SK_DEBUG_NAMEBACK=1: which store files those were, so a VM run can say what the sweep took
            log("nameback: sweep on %s removed: %s" % (mnt, " ".join(gone)))
    except Exception:          # tidying is optional; starting is not
        log("could not tidy the store on %s:" % mnt, traceback.format_exc())
    return None


EXP_CAP = [None]                     # while expire writes the diary again: the newest line known to be on the disk in the new one
FSYNC_HOOK = [None]                  # tests only: hook(event, tag, gen, n) around each fsync of the diary and each JSYNC move
_EXP = {"run": None}                 # the expire on its way, if any
_EXP_LOCK = threading.Lock()


def _fsync(fd, tag, gen=None):
    hook = FSYNC_HOOK[0]
    gen = JGEN[0] if gen is None else gen
    if hook:
        hook("fsync", tag, gen, None)
    os.fsync(fd)
    if hook:
        hook("fsynced", tag, gen, None)


def jsync_done(want, tag, gen=None):
    """Move JSYNC's second number on to want: every line up to it is on the disk.  While expire writes the diary again
    (EXP_CAP) a line is on the disk only once it is in the new file and that file was fsynced: an fsync of the old file
    no longer counts past what the new one already holds, because the rename puts the new one in its place.  gen: the
    diary the fsync went through; -> False when expire has swapped it since (the caller goes round again)."""
    with JSYNC_LOCK:
        if gen is not None and gen != JGEN[0]:
            return False                       # written out through a diary expire has put aside: go round again
        cap = EXP_CAP[0]
        if cap is not None:
            want = min(want, cap)
        if want > JSYNC[1]:
            JSYNC[1] = want
            hook = FSYNC_HOOK[0]
            if hook:
                hook("done", tag, JGEN[0] if gen is None else gen, want)
    return True


def expire_cutoff(cutoff=None):
    return cutoff if cutoff is not None else time.time() - float(CFG["keep_hours"]) * 3600


def expire_rewrite(cutoff, live_open):
    """The diary written again without the lines older than cutoff, off the events thread.  The lines kept are copied
    byte for byte into journal.new while the diary goes on growing, and fsynced with no lock held; the lines written
    meanwhile are copied under the diary lock and fsynced after it is let go, until few are left; the last few are
    copied, journal.new is renamed into place and the diary's fd swapped under the lock, with no fsync under it; the
    new file and the store folder are fsynced after.  JSYNC never counts a line as on the disk that the rename could
    lose: from the start EXP_CAP holds it to what the new file is known to hold, and the last lines count only after
    the new file's own fsync (a power cut between the rename and that fsync must not leave a map change in state.log
    whose line is gone).  Touches no map: what the dropped lines pointed at is let go by expire_finish, on the
    events thread.  -> None when nothing is dropped, else what expire_finish needs."""
    fs0 = S.fss[0]
    n_all = n_keep = 0
    old_refs, still = set(), set()
    with S.jlock:
        s0 = S.seq
    with JSYNC_LOCK:
        EXP_CAP[0] = s0                        # every line up to here goes into journal.new before the rename
    swapped = False
    try:
        try:
            src = open(fs0.root + "/journal.jsonl", "rb")
        except OSError:
            return None
        with src:
            out = open(fs0.root + "/journal.new", "wb")
            with out:
                for raw in src:
                    if not raw.endswith(b"\n"):
                        src.seek(-len(raw), 1)     # a line still being written: it goes with the tail, under the lock
                        break
                    try:
                        e = json.loads(raw)
                    except ValueError:
                        continue
                    n_all += 1
                    if e["t"] >= cutoff or (e["op"] == "gap" and e.get("kind") == "fold-open" and e["n"] in live_open):
                        n_keep += 1
                        out.write(raw)
                        still |= refs_of((e,))
                    else:
                        old_refs |= refs_of((e,))
                if n_keep == n_all:
                    out.close()
                    try:
                        os.unlink("journal.new", dir_fd=fs0.sfd)
                    except OSError:
                        pass
                    return None
                out.flush()
                _fsync(out.fileno(), "expire-bulk")
                for _ in range(8):                  # the lines written meanwhile, until few are left
                    with S.jlock:
                        chunk = src.read()
                        seq = S.seq
                    out.write(chunk)
                    out.flush()
                    _fsync(out.fileno(), "expire-tail")
                    with JSYNC_LOCK:
                        EXP_CAP[0] = max(EXP_CAP[0], seq)
                    for raw in chunk.splitlines():
                        try:
                            still |= refs_of((json.loads(raw),))
                        except ValueError:
                            pass
                    if len(chunk) < (64 << 10):
                        break
                hook = FSYNC_HOOK[0]
                if hook:
                    hook("final", "expire", JGEN[0], None)
                with S.jlock:
                    chunk = src.read()
                    final_to = S.seq
                    out.write(chunk)
                    out.flush()
                    end = out.tell()
                    os.rename("journal.new", "journal.jsonl", src_dir_fd=fs0.sfd, dst_dir_fd=fs0.sfd)
                    swapped = True
                    nfd = os.open("journal.jsonl", os.O_WRONLY | os.O_APPEND, dir_fd=fs0.sfd)
                    os.close(S.jfd)
                    S.jfd = nfd
                    JGEN[0] += 1
                    gen = JGEN[0]
                final_from = EXP_CAP[0] + 1
                for raw in chunk.splitlines():
                    try:
                        still |= refs_of((json.loads(raw),))
                    except ValueError:
                        pass
                _fsync(out.fileno(), "expire-new", gen)     # the new file itself, after the rename
                _fsync(fs0.sfd, "expire-dir", gen)           # and its name
        with JSYNC_LOCK:
            EXP_CAP[0] = None
        jsync_done(final_to, "expire-new", gen)
        return {"n_all": n_all, "n_keep": n_keep, "old_refs": old_refs, "still": still, "end": end,
                "final_from": final_from, "final_to": final_to}
    finally:
        with JSYNC_LOCK:
            EXP_CAP[0] = None
        if not swapped:
            try:
                os.unlink("journal.new", dir_fd=fs0.sfd)
            except OSError:
                pass


def expire_finish(r, cutoff):
    """(events thread) What the dropped lines pointed at is let go, unless a line kept or written since still needs
    it, and the old hourly packs go."""
    fs0 = S.fss[0]
    old_refs, still = r["old_refs"], set(r["still"])
    try:
        with open(fs0.root + "/journal.jsonl", "rb") as f:   # the lines written since the rename
            f.seek(r["end"])
            for raw in f:
                try:
                    still |= refs_of((json.loads(raw),))
                except ValueError:
                    pass
    except OSError:
        return {"ok": True, "dropped": r["n_all"] - r["n_keep"], "kept_objs": True}
    for mnt, obj in old_refs - still:
        try:
            drop_obj(fs_by_mnt(mnt), obj)
        except Refuse:
            pass
    # hourly packs: move the copies of small files that are still alive forward, then drop the old hour
    hour = int(cutoff) // 3600 - 1
    for fs in S.fss:
        try:
            olds = [int(n[:-5]) for n in os.listdir(fs.root + "/packs") if n.endswith(".pack") and int(n[:-5]) < hour]
        except (OSError, ValueError):
            continue
        if not olds:
            continue
        need = {int(o[1:].split(".")[0]) for m, o in still if m == fs.mnt and o.startswith("P")}
        for hk, rr in list(S.small.items()):
            if hk[0] == fs.idx and int(rr[0][1:].split(".")[0]) in olds:
                pk, off, ln, h = pack_rec(rr[0])
                if hasattr(fs, "pack_cut_hit") and fs.pack_cut_hit(pk, int(off), int(ln)):
                    # lost in a power cut: carried forward it would read as a whole copy, so it stays where it is
                    need.add(int(pk))
                    continue
                try:
                    data = fs.pack_get(rr[0])
                    if pack_bytes_why(data, h) is not None:
                        # its bytes are not the ones kept (zeros where a power cut took them): carried forward they
                        # would get a new check of their own and be vouched for, so the record stays where it is
                        need.add(int(pk))
                        continue
                    S.small[hk] = (fs.pack_put(data),) + rr[1:]
                except OSError:
                    need.add(int(rr[0][1:].split(".")[0]))
        SLOG.flush()
        for n in olds:
            if n not in need:
                try:
                    os.unlink("packs/%d.pack" % n, dir_fd=fs.sfd)
                except OSError:
                    pass
                try:
                    os.unlink("packs/%d.cut" % n, dir_fd=fs.sfd)
                except OSError:
                    pass
                getattr(fs, "pack_cuts", {}).pop(str(n), None)
    return {"ok": True, "dropped": r["n_all"] - r["n_keep"], "final_from": r["final_from"], "final_to": r["final_to"]}


def expire(cutoff=None):
    """The whole of expire on the calling thread (tests, and a caller that already is the events thread's only
    user).  The service itself runs it through expire_start."""
    cutoff = expire_cutoff(cutoff)
    live_open = {f.get("open") for f in list(S.folds.values())}   # gate R1: a still-open fold's line outlives the cutoff
    r = expire_rewrite(cutoff, live_open)
    if r is None:
        return {"ok": True, "dropped": 0}
    return expire_finish(r, cutoff)


def expire_start(cutoff=None, done=None):
    """(events thread) Start expire on a thread of its own and come back at once: it ran here before, and the bulk
    copy and fsync of a big diary held every open of a covered file behind it.  Only the letting go of what the
    dropped lines pointed at comes back here (expire_finish).  One at a time; done(result) is called at the end."""
    cutoff = expire_cutoff(cutoff)
    with _EXP_LOCK:
        th = _EXP["run"]
        if th is not None and th.is_alive():
            return {"ok": True, "dropped": 0, "busy": True}
        live_open = {f.get("open") for f in list(S.folds.values())}   # gate R1, read here on the events thread
        th = threading.Thread(target=_expire_bg, args=(cutoff, live_open, done), name="expire", daemon=True)
        _EXP["run"] = th
        th.start()
    return {"ok": True, "started": True}


def _expire_bg(cutoff, live_open, done):
    try:
        r = expire_rewrite(cutoff, live_open)
        res = {"ok": True, "dropped": 0} if r is None else ctl("expire_finish", r, cutoff, timeout=3600)
    except Exception:
        log("expire error:", traceback.format_exc())
        res = {"ok": False, "say": "That did not work. The details are in the service log (journalctl -u scriptkitty)."}
    if done:
        try:
            done(res)
        except Exception:
            pass


def expire_wait(timeout=3600):
    """`sk expire`: start it and wait for its result."""
    ev, box = threading.Event(), {}

    def done(res):
        box["r"] = res
        ev.set()
    r = ctl("expire", None, done)
    if not r or not r.get("started"):
        return r
    if not ev.wait(timeout):
        return {"ok": False, "say": "ScriptKitty is busy and did not get to this in time. Try again in a moment."}
    return box.get("r")


# ------------------------------------------------------------------ a disk written out on a thread of its own
_SYNC_LOCK = threading.Lock()
_SYNC_WANT = {}                      # the disks waiting to be written out, by store folder fd
_SYNC_EV = threading.Event()         # set when one is asked for
_SYNC_IDLE = threading.Event()       # set when none is waiting or on its way
_SYNC_IDLE.set()
_SYNC_THREAD = [None]
_SYNC_J = [False]                    # the diary asked to be written out too (jsync_later)
_DROP_LOCK = threading.Lock()
_DROP_Q = collections.deque()        # (fs, name, bytes): copies relieve() let go of, unlinked on the "drop" thread
_DROP_ON = {}                        # (store fd, name) -> bytes: asked for and not yet unlinked (the one being unlinked too)
_LANDED = {}                         # (store fd, name) -> (bytes, syncfs no.): unlinked, and the disk's free did not
                                     # show it yet (btrfs gives it back at its next commit); room_soon counts it until
                                     # a syncfs of that disk begun after the unlink has ended
_DROP_EV = threading.Event()
_DROP_THREAD = [None]


def _sync_wake():
    """(_SYNC_LOCK held) The "syncfs" thread has something to do."""
    _SYNC_IDLE.clear()
    if _SYNC_THREAD[0] is None or not _SYNC_THREAD[0].is_alive():
        _SYNC_THREAD[0] = threading.Thread(target=_sync_loop, name="syncfs", daemon=True)
        _SYNC_THREAD[0].start()
    _SYNC_EV.set()


def jsync_later():
    """Have the diary written out (fsync) on the "syncfs" thread, and come back at once: fold_move's fold-open line
    (gate R1).  The map changes made meanwhile wait in StateLog until it has landed, then go out (see JSYNC)."""
    with _SYNC_LOCK:
        _SYNC_J[0] = True
        _sync_wake()


def jsync_now():
    """Write the diary out here and now, if a line is not yet known to be on the disk (JSYNC): for a write-down of
    the maps just before it is put in place, on the "syncfs" thread for a fold-open line, and every 2 s (flush_loop).
    The fd is a dup taken under the diary lock, so a diary written again meanwhile (expire) is never fsynced through a
    closed or reused number; if it was, the new one is written out too.  A dup or an fsync that fails counts as done,
    as a failed fsync did in fold_move: it is logged, and nothing is dropped for it (save_state would otherwise lose
    the change log over an fd it could not copy).  -> True when it had to."""
    if JSYNC[1] >= JSYNC[0]:
        return False
    want = JSYNC[0]
    # The pack records those lines point at reach the disk first: a line made durable must not point past its pack's
    # durable end (power-cut gate, 3 Dec: fsync'd change lines pointed past their pack's end, the go-back wrote what
    # it could read and ended 0).  Never on the events thread: jsync_now runs on the write-down's thread, the
    # "syncfs" thread and flush_loop.
    packs_sync()
    while True:
        fd, why = -1, None
        with S.jlock:
            if S.jfd < 0:
                return False
            gen = JGEN[0]
            try:
                fd = os.dup(S.jfd)
            except OSError as ex:
                why = ex
        if fd >= 0:
            try:
                _fsync(fd, "diary", gen)
            except OSError as ex:
                why = ex
            finally:
                os.close(fd)
        if JGEN[0] == gen:
            if why is not None:
                log("the diary could not be written out:", repr(why))
            if jsync_done(want, "diary", gen):
                break
    return True


def diary_flush():
    """flush_loop's write-out of the diary: the lines first, then the map changes that were held for them."""
    jsync_now()
    SLOG.flush(held_only=True)


def sync_later(fs):
    """Have this disk written out (syncfs) on the "syncfs" thread, and come back at once.  relieve() ran syncfs on
    the events thread, so on a slow disk with a big file being written every open of a covered file waited behind
    it (the same stall the state write-down had, 1 Dec).  Nothing relieve() or its callers do next needs the write
    to have landed: the room a let-go copy gives back is counted by the disk at the unlink (statfs on ext4 and xfs;
    relieve's own loop already read fs.free() between unlinks with no syncfs), and journal() writes the diary line
    itself.  syncfs only makes the unlinks safe against a power cut a little sooner.  Asks made while one is on its
    way are folded into one more pass."""
    with _SYNC_LOCK:
        _SYNC_WANT[fs.sfd] = fs
        _sync_wake()


def sync_wait(timeout=None):
    """Wait until every disk asked of sync_later() has been written out.  -> False if timeout came first."""
    return _SYNC_IDLE.wait(timeout)


def drop_later(fs, name, nbytes):
    """Have a let-go copy (its store name, still in obj/) unlinked on the "drop" thread, and come back at once.
    Not on the events thread: the inline unlink of a 256 MB copy sat in D state up to 13 s behind writeback (relieve
    gate 2 Dec), and the rename into tmp/ that came before it did too, once for 3.87 s (re-gate 3 Dec, behind dd
    writeback and two syncfs in jbd2).  Not on the "syncfs" thread either: there a drop waited out a whole syncfs,
    23 to 31 s (same re-gate), and a go-back's drop_wait with it.  Until the unlink lands its bytes count in
    room_soon().  A stop before it lands leaves the copy in obj/ with its "released" line: relieve() asks for it
    again the next time it runs (left_over).  -> False if it was already asked for."""
    with _DROP_LOCK:
        key = (fs.sfd, name)
        if key in _DROP_ON:
            return False
        _DROP_ON[key] = nbytes
        _DROP_Q.append((fs, name, nbytes))
        fs.dropping = getattr(fs, "dropping", 0) + nbytes
        fs.drop_n = getattr(fs, "drop_n", 0) + 1
        if _DROP_THREAD[0] is None or not _DROP_THREAD[0].is_alive():
            _DROP_THREAD[0] = threading.Thread(target=_drop_loop, name="drop", daemon=True)
            _DROP_THREAD[0].start()
        _DROP_EV.set()
    return True


def _on_way(fs):
    """The let-go copies on this disk whose room fs.free() does not show yet: (name, bytes) of each drop asked for
    whose copy is still in obj/, and of each whose unlink landed while the disk did not count it.  btrfs gives a
    copy's extents back at its next transaction commit, not at the unlink (btrfs gate 7 Dec: free rose 12.03 s
    after the landing, when the held syncfs ran; in between the copy was counted nowhere and relieve() let one more
    go).  This is also why sync_later's note on ext4 and xfs does not hold for btrfs: there the room shows only
    once a syncfs begun after the unlink has ended (_sync_one).
    -> (copies, settled).  settled is False while a drop's unlink has landed and the "drop" thread has not yet
    noted what the disk did not count: then its bytes may or may not be in fs.free(), and counting them either way
    is wrong by a whole copy (counted twice in the relieve rows, 7 Dec: relieve let go of one too few).  room_soon
    looks again."""
    with _DROP_LOCK:
        _landed_prune(fs)
        asked = [(n, nb) for (sfd, n), nb in _DROP_ON.items() if sfd == fs.sfd]
        out = {n: nb for (sfd, n), (nb, _) in _LANDED.items() if sfd == fs.sfd}
    settled = True
    for n, nb in asked:
        try:
            os.stat(n, dir_fd=fs.sfd, follow_symlinks=False)
        except FileNotFoundError:
            settled = False                    # landed, not yet noted; or noted after the lock above was let go
            continue
        except OSError:
            pass                               # cannot tell: count it, as when it is still there
        out[n] = nb
    return tuple(sorted(out.items())), settled


def _landed_prune(fs):
    """(_DROP_LOCK held) Forget the landed copies on this disk that a syncfs begun after their unlink has written
    out: by then the disk's free shows them."""
    done = getattr(fs, "sync_done", 0)
    for key in [k for k, (_, s0) in _LANDED.items() if k[0] == fs.sfd and done > s0]:
        del _LANDED[key]


def room_soon(fs):
    """The room on this disk once the unlinks drop_later() was asked for have landed.  A copy counts while it is still
    in obj/, read before and after fs.free(): when no unlink landed in between, free plus those copies is exact.
    fs.dropping fell only after the unlink had landed (and after sync_later), so in between the same bytes were
    counted twice and relieve() could stop one copy short.  Only the events thread asks for drops, and it is the
    thread that reads this, so no new drop appears between the two looks.  While an unlink has landed and is not
    yet noted (_on_way's settled), it looks again after 2 ms: the "drop" thread only reads fs.free() once more
    before it notes it."""
    end = time.monotonic() + 1.0
    while True:
        a, sa = _on_way(fs)
        f = fs.free()
        b, sb = _on_way(fs)
        if a == b and sa and sb:
            return f + sum(nb for _, nb in a)
        if time.monotonic() >= end:
            break
        if not (sa and sb):
            time.sleep(0.002)
    log("room_soon: unlinks kept landing while the room was read; counting the larger")
    return f + max(sum(nb for _, nb in a), sum(nb for _, nb in b))   # letting one too few go is the safe side


def drop_wait(fs, timeout=30.0):
    """Wait until the copies let go of on this disk are unlinked.  -> False if timeout came first."""
    end = time.monotonic() + timeout
    while getattr(fs, "drop_n", 0) > 0:
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)
    return True


def _free_or_none(fs):
    try:
        return fs.free()
    except Exception:
        return None


def _drop_loop():
    while True:
        with _DROP_LOCK:
            item = _DROP_Q.popleft() if _DROP_Q else None
            if item is None:
                _DROP_EV.clear()
        if item is None:
            _DROP_EV.wait()
            continue
        fs, name, nb = item
        f0 = _free_or_none(fs)
        gone = False
        try:
            os.unlink(name, dir_fd=fs.sfd)
            gone = True
        except OSError as ex:
            if ex.errno != errno.ENOENT:
                log("drop thread: could not let go of", getattr(fs, "mnt", "?"), name, repr(ex))
        with _DROP_LOCK:
            last = getattr(fs, "drop_n", 0) <= 1
            s0 = getattr(fs, "sync_seq", 0)      # read before this disk's next syncfs is asked: that one ends it
        # What the disk did not count at the unlink (all of it on btrfs, none on ext4 and xfs) stays counted in
        # room_soon until a syncfs begun after the unlink has ended.  A free() that cannot be read keeps all of it.
        keep = 0
        if gone:
            f1 = _free_or_none(fs)
            keep = nb if f0 is None or f1 is None else max(0, nb - max(0, f1 - f0))
        if last:                                 # one syncfs once this disk's queue is through, not one per copy: a
            sync_later(fs)                       # syncfs slows the next unlink in jbd2.  Asked before drop_n falls,
        with _DROP_LOCK:                         # so a drop_wait then a sync_wait always sees it
            if keep > 0:
                _LANDED[(fs.sfd, name)] = (keep, s0)
            _DROP_ON.pop((fs.sfd, name), None)
            fs.dropping = max(0, getattr(fs, "dropping", 0) - nb)
            fs.drop_n = max(0, getattr(fs, "drop_n", 0) - 1)
        if S.held:
            try:
                retry_held()                     # an open held back for this room need not wait for the timer
            except Exception as ex:
                log("drop thread: could not retry held opens", repr(ex))


def _sync_one(fs):
    """syncfs of one disk, numbered, so a copy in _LANDED is let out of room_soon only by a syncfs begun after its
    unlink.  One that fails ends nothing: the copy stays counted until the next one."""
    with _DROP_LOCK:
        fs.sync_seq = getattr(fs, "sync_seq", 0) + 1
        k = fs.sync_seq
    X.syncfs(fs.sfd)
    with _DROP_LOCK:
        fs.sync_done = max(getattr(fs, "sync_done", 0), k)
        _landed_prune(fs)


def _sync_loop():
    while True:
        with _SYNC_LOCK:
            todo = list(_SYNC_WANT.values())
            _SYNC_WANT.clear()
            j, _SYNC_J[0] = _SYNC_J[0], False
            if not todo and not j:
                _SYNC_EV.clear()
                _SYNC_IDLE.set()
        if not todo and not j:
            _SYNC_EV.wait()
            continue
        if j:                                    # the diary, then the map changes held for it
            try:
                # the stores first (pictures and packs the lines before a fold-open line point at), then the diary:
                # on this thread, never the events thread (fold-open, ext4 data=ordered)
                for fs in list(S.fss):
                    try:
                        w = getattr(fs, "pack_w", 0)
                        _sync_one(fs)
                        packs_written(fs, w)
                    except Exception as ex:
                        log("syncfs thread: could not write out", getattr(fs, "mnt", "?"), repr(ex))
                jsync_now()
                SLOG.flush(held_only=True)
            except Exception as ex:
                log("syncfs thread: could not write out the diary", repr(ex))
        for fs in todo:
            try:
                _sync_one(fs)
            except Exception as ex:
                log("syncfs thread: could not write out", getattr(fs, "mnt", "?"), repr(ex))


def relieve(fs, need=0, coming=None):
    """The disk is nearly full.  Nothing that is the last kept copy of a thing gives way on its own: not a deleted
    thing's copy, not a changed file's earliest or latest before-picture.  The only things that may go are the
    in-between before-pictures of one file, the ones made closest together first, each written down.  When that
    is not enough nothing more is let go: the write that needs room waits or gets the system's "no space".
    One more thing counts as in-between: the newest picture of a file whose next before-picture is waiting for
    exactly this room (coming, or an open held back on this disk), because the picture about to be made becomes
    its latest.  It goes only when letting it go makes the room for that file's own new picture, never for
    nothing, and a file's earliest picture never goes.  A picture that holds the state at a bookmark never goes
    either, in-between or not: then the open that needs the room waits.
    -> how many were let go."""
    target = fs.floor + need
    if fs.free() >= target:
        return 0
    began = time.monotonic()
    # gone through twice, never held whole (a diary of 900,000 lines held as a list is over 1 GB, see
    # iter_journal).  Both passes run inside this one call on the events thread, where every mark line is
    # written, so no mark can land between them; the second pass stops at the line count the first one saw.
    gone, thinned, marks, seen = set(), set(), [], 0
    for e in JournalPass():
        seen += 1
        op = e["op"]
        if op == "released":
            gone.add(e.get("ref"))
            if e.get("thin") and e.get("fs") == fs.mnt:
                thinned.add(e.get("ref"))
        elif op in ("mark", "undo"):
            marks.append(e["n"])
    per, left_over = {}, []
    # A picture a bookmark points at never gives way: the state at a bookmark (sk mark, or the one an undo hands
    # back) is the before-picture of the file's first change after it.  exam/REVIEW.md R30.
    marks.sort()
    last_n, pin = {}, set()
    j = 0
    for e in JournalPass():
        j += 1
        if j > seen:
            break
        if e["op"] == "change" and e.get("fs") == fs.mnt and e.get("h"):
            i = bisect.bisect_right(marks, last_n.get(e["h"], -1))
            if i < len(marks) and marks[i] < e["n"]:
                pin.add(e["n"])
            last_n[e["h"]] = e["n"]
            if isinstance(e.get("before"), str) and e["before"] and e["n"] not in gone:
                # only what let_go and thin_note read is kept of the line
                per.setdefault(e["h"], []).append({"n": e["n"], "t": e.get("t"), "before": e["before"],
                                                   "path": e.get("path")})
            elif e["n"] in thinned and isinstance(e.get("before"), str) and e["before"].startswith("o:"):
                left_over.append(obj_path(e["before"]))
    for name in left_over:                     # let go of before a stop, its unlink never landed: asked for again
        try:
            drop_later(fs, name, os.stat(name, dir_fd=fs.sfd, follow_symlinks=False).st_blocks * 512)
        except OSError:
            pass                               # gone already, as almost always

    def let_go(e, frm=None):
        name = obj_path(e["before"])
        try:
            st = os.stat(name, dir_fd=fs.sfd, follow_symlinks=False)
        except OSError:
            return False
        if st.st_nlink > 1:
            return False                       # a grown picture's name: letting it go frees nothing (grow_picture)
        if not drop_later(fs, name, st.st_blocks * 512):     # no rename, no unlink here: both on the "drop" thread
            return False
        journal("released", e.get("path"), None, ref=e["n"], bytes=st.st_size, fs=fs.mnt, thin=True,
                why="the disk was nearly full", frm=frm, upto=e.get("t"))
        S.stats["released_early"] += 1
        try:
            thin_note(fs, e, frm, st.st_size)  # said by sk status and sk held from now on, not first at a go-back
        except Exception as ex:
            log("relieve: could not note for status that a copy was let go of", e.get("path"), repr(ex))
        return True

    heap = []
    for h, lst in per.items():
        for k in range(1, len(lst) - 1):
            if lst[k]["before"].startswith("o:") and lst[k]["n"] not in S.spare and lst[k]["n"] not in pin:
                heapq.heappush(heap, (lst[k + 1]["t"] - lst[k - 1]["t"], lst[k]["n"], h))
    n = 0
    while heap and room_soon(fs) < target:
        gap, num, h = heapq.heappop(heap)
        lst = per[h]
        k = next((x for x, e in enumerate(lst) if e["n"] == num), None)
        if k is None or k == 0 or k == len(lst) - 1:
            continue
        now_gap = lst[k + 1]["t"] - lst[k - 1]["t"]
        if now_gap > gap + 1e-6:
            heapq.heappush(heap, (now_gap, num, h))        # a neighbour went since this was queued
            continue
        if let_go(lst[k], lst[k - 1]["t"]):
            n += 1
        lst.pop(k)
    # the files whose own next picture waits for room, the caller's first
    wants = [(coming, need)] if coming else []
    for h0 in list(S.held.values()):
        try:
            if h0["_"][2] is fs:
                wants.append((h0["_"][3][1:].hex(), 0 if fs.cow else X.need_bytes(h0["_"][4])))
        except (KeyError, IndexError, TypeError):
            pass
    for h, want in wants:
        lst = per.get(h)
        if not lst or len(lst) < 2 or room_soon(fs) >= fs.floor + want:
            continue
        e = lst[-1]
        if not e["before"].startswith("o:") or e["n"] in S.spare or e["n"] in pin:
            continue
        try:
            st = os.stat(obj_path(e["before"]), dir_fd=fs.sfd, follow_symlinks=False)
        except OSError:
            continue
        if room_soon(fs) + st.st_blocks * 512 < fs.floor + want:
            continue                           # even without it there would be no room: it stays
        if let_go(e, lst[-2]["t"]):
            n += 1
        lst.pop()
    if not n:
        fs.dry_until, fs.dry_from = time.monotonic() + 30.0, began
    return n


def free_kept(path, disk=False, limit=None, dry=False):
    """Root's own word: let go, for good, of what is kept of this file or of everything under this folder.
    disk: of everything kept on the disk mounted at path, the oldest first (the diary's order), stopping once
    `limit` bytes are given back (all of it with no limit).  dry: only count what that would be; let go of
    nothing.  Never on its own: only sk free calls this (decided 12 Nov)."""
    ents = read_journal()
    gone = {e.get("ref") for e in ents if e["op"] == "released"}
    pre = path.rstrip("/") + "/"
    n = freed = dels = 0
    first = last = None
    objs = set()
    touched = []
    for e in ents:
        if limit is not None and freed >= limit:
            break
        if e["op"] not in ("delete", "change") or e["n"] in gone:
            continue
        p = e.get("path") or ""
        if disk:
            if e.get("fs") != path:
                continue
        elif p != path and not p.startswith(pre):
            continue
        o = e.get("obj") or e.get("before")
        if not isinstance(o, str) or not o or o.startswith("P") or o in objs:
            continue
        try:
            fs = fs_by_mnt(e.get("fs"))
            name = obj_path(o)
            st = os.stat(name, dir_fd=fs.sfd, follow_symlinks=False)
            if o.startswith("c:") and st.st_nlink > 1:
                continue                               # the file is alive: nothing is held beyond it
            if o.startswith("s:") and (fs.tag + bytes.fromhex(o[2:])) in S.shadow:
                continue
            if not dry:
                os.unlink(name, dir_fd=fs.sfd)
        except (OSError, Refuse):
            continue
        objs.add(o)
        if not dry and fs not in touched:
            touched.append(fs)
        if not dry:
            journal("released", p, None, ref=e["n"], bytes=st.st_size, fs=fs.mnt, why="let go with sk free")
        n += 1
        freed += st.st_blocks * 512 if st.st_nlink <= 1 else 0     # a grown picture's other names keep its blocks
        dels += 1 if e["op"] == "delete" else 0
        first = e.get("t") if first is None else first
        last = e.get("t")
    if not n:
        return {"ok": False, "freed": 0, "bytes": 0,
                "say": "ScriptKitty is not holding anything that takes room %s %s." % ("on the disk at" if disk else "for", path)}
    if dry:
        return {"ok": True, "dry": True, "count": n, "deleted": dels, "bytes": freed, "first": first, "last": last,
                "path": path}
    # Written out on the "syncfs" thread (sync_later), and only the disks something was let go on: this runs on the
    # events thread, and a syncfs of every disk here held every open of a covered file behind it.  The room is
    # counted at the unlink (see sync_later), so retry_held and free_bytes below do not need the write to have landed.
    for fs in touched:
        sync_later(fs)
    for fs in S.fss:
        fs.dry_until = 0.0
    if S.held:
        retry_held()
    here = next((f for f in S.fss if f.mnt == path), None) if disk else None
    return {"ok": True, "freed": n, "deleted": dels, "bytes": freed, "first": first, "last": last, "path": path,
            "free_bytes": here.free() if here else None}


# ------------------------------------------------------------------ requests that run on the events thread
def qsample(enq, t=None):
    """Note that by time t, enq bytes had been queued on the events channel in all.  Caller holds S.qlock."""
    t = time.time() if t is None else t
    q = S.qsamp
    if q and q[-1][1] >= enq:
        if q[-1][1] == enq:
            q[-1] = (max(q[-1][0], t), enq)      # the same count seen later: a tighter bound
        return
    q.append((t, enq))
    if len(q) > 65536:                       # about 20 min of samples at QWATCH_S while the count keeps moving
        q.popleft()


def queued_after(off):
    """-> a moment the event starting at byte off of the stream was queued after (None: not known).
    Caller holds S.qlock."""
    q = S.qsamp
    while len(q) >= 2 and q[1][1] <= off:
        q.popleft()                              # a later moment with the count still not past off says more
    return q[0][0] if q and q[0][1] <= off else None


def qwatch_once():
    """One sample of the events channel: by now, what was read plus what is waiting had been queued in all."""
    with S.qlock:
        try:
            qsample(S.read_total + X.queued_bytes(NOTIFY_FD))
        except OSError:
            pass


def qwatch_loop():
    while True:
        time.sleep(QWATCH_S)
        qwatch_once()


def missed_note(fs, D, now=None, force=False, anytime=False):
    """A thing in folder D (None: anywhere on the disk) was found gone when its event was handled: it may have been
    there at a time between its event's moment and now, so it is noted for a "missed" gap line (see MISS_SPAN).
    force: an event that could not be handled at all (not a matter of how long it waited).
    anytime: what was lost has no moment of its own: the kernel dropped events, or one could not be handled.  It may
    be a change to a thing that was there long before this read, so it counts for every time before the line's end
    (the line's "any", see missed_before), not only for times after its own moment (gate F1, 28 Nov: a go-back to a
    time more than a second before a dropped-events record said ok, exit 0, and named nothing)."""
    if anytime:
        force = True
    lb = S.ev_lb if S.ev_lb is not None else (S.started if force else None)
    now = time.time() if now is None else now
    if lb is None or (not force and now - lb <= MISS_SPAN):
        return False
    k = (fs.mnt if fs else None, D)
    m = S.missed.get(k)
    if m is None:
        p = dir_path(D) if D is not None else None
        m = S.missed[k] = {"fs": fs, "path": p, "frm": lb, "to": now, "n": 0, "at": {}, "any": 0}
    m["frm"], m["to"], m["n"] = min(m["frm"], lb), max(m["to"], now), m["n"] + 1
    if anytime:
        m["any"] = m.get("any", 0) + 1          # no moment of its own: kept out of "at", counted by missed_before
        S.stats["missed"] += 1
        return True
    a = m["at"]
    if a is not None:
        r = round(lb, 3)
        if r not in a and len(a) >= MISS_AT_MAX:
            m["at"] = None                       # too many moments for one line: all of them count from "from"
        else:
            a[r] = a.get(r, 0) + 1
    S.stats["missed"] += 1
    return True


def missed_flush():
    """Write the "missed" gap line of each folder noted during the read just handled (one line per folder per read)."""
    for k, m in list(S.missed.items()):
        D = k[1]
        try:
            extra = {"at": sorted([t, n] for t, n in m["at"].items())} if m.get("at") else {}
            if m.get("any"):
                extra["any"] = m["any"]
            journal("gap", m["path"], None, t=m["to"], kind="missed", frm=round(m["frm"], 3), to=round(m["to"], 3),
                    count=m["n"], exact=False, fs=m["fs"].mnt if m["fs"] else None,
                    h=D[1:].hex() if D is not None else None, **extra)
        except OSError as ex:
            if not m.get("failed"):
                m["failed"] = True
                log("the line for things missed in %s could not be written (%s): tried again" % (m["path"], ex))
            continue
        S.missed.pop(k, None)
        S.missgaps.append({"path": m["path"], "fs": m["fs"].mnt if m["fs"] else None, "from": round(m["frm"], 3),
                           "to": round(m["to"], 3), "count": m["n"]})


def pump():
    """Read the events waiting (one read, up to 64 KB of them).  Never breathes inside itself (see breathe)."""
    _Breath.at = time.monotonic()
    _Breath.hold += 1
    try:
        return _pump()
    finally:
        _Breath.hold -= 1
        _Breath.at = time.monotonic()


def _pump():
    with S.qlock:
        before = S.read_total
        t0 = time.time()                      # read before the count: by t0, no more than this had been queued
        try:
            qsample(before + X.queued_bytes(NOTIFY_FD), t0)
        except OSError:
            pass
        try:
            buf = os.read(NOTIFY_FD, 65536)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EINTR):
                return 0
            raise
        S.read_total += len(buf)
        lb = queued_after(before)
        # the samples that bound this read's events, each event by its own place in the stream (see QWATCH_S)
        end = before + len(buf)
        smp = [] if lb is None else list(itertools.takewhile(lambda x: x[1] <= end, S.qsamp))
    cnt = [x[1] for x in smp]
    S.ev_lb = lb if lb is not None else S.started
    try:
        for off, mask, fd, pid, infos in X.parse_events_at(buf):
            if smp:
                i = bisect.bisect_right(cnt, before + off) - 1
                S.ev_lb = smp[i][0] if i >= 0 else lb
            # progress for the gate (release_gate, timer thread) after each event, not each read: under load one read
            # of 64 KB took over gate_wait_seconds (VM 115, 28 Nov, fix b: 10 and 6 timeouts in 2 runs)
            S.done_mono = time.monotonic()
            if mask & X.FAN_Q_OVERFLOW:
                log("the kernel dropped events; some changes were not seen")
                S.stats["overflow"] += 1
                # Nothing says what was dropped or where: the whole disk is not checked over the stretch, nor for any
                # time before it (a dropped change may be to a thing that was there long before: gate F1, 28 Nov).
                S.ev_lb = min(S.ev_lb, time.time() - 1.0)
                for f in S.fss:
                    missed_note(f, None, anytime=True)
                continue
            try:
                handle_event(mask, pid, infos)
            except Exception:
                S.stats["event_errors"] += 1
                if S.stats["event_errors"] < 50:
                    log("event error:", traceback.format_exc())
                # That change was not written down (Duet's read, 27 Nov): its disk is not checked over the stretch,
                # nor for any time before it.  A disk not known by its id: every disk (gate F1, 28 Nov: no line at all).
                try:
                    f = S.by_fsid.get(infos[0][1]) if infos else None
                except Exception:
                    f = None
                for f in ([f] if f is not None else list(S.fss)):
                    missed_note(f, None, anytime=True)
    finally:
        S.ev_lb = None
    S.done_total += len(buf)
    S.done_mono = time.monotonic()
    if S.missed:
        missed_flush()
    if S.folds or S.churny:
        fold_close()
    if SLOG.buf:
        SLOG.flush()
    release_gate()
    return len(buf)


def mod_settle(fs, path, hk, who):
    """-> True when the file's content is not what we hold. Brings our copy up to date and writes the change down."""
    if hk in S.wopen or hk in S.nohold or hk not in S.files or hk in S.dirs:
        return False
    fd = opath_look(fs, path, hk)
    if fd is None:
        return False
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and hk in S.wnew and not fs.cow and st.st_size > CFG["small_file_bytes"] \
                and not nolink(path):
            # It was empty when its writer opened it and the writer is still there: a download, a big copy, a
            # log just started.  A picture now would be a full copy of a half-written new file, and there is
            # nothing older to keep.  Hold it against deletion (one link, once) and wait for the save.
            if tracker_stat(fs, hk[1:].hex()) is None and path not in S.file_ex:
                ensure_tracker(fs, hk, fd)
            return False
    except OSError:
        return False
    finally:
        os.close(fd)
    if not stat.S_ISREG(st.st_mode):
        return False
    cur = sig_of(st)
    rec, sh, ts = S.small.get(hk), S.shadow.get(hk), S.tsig.get(hk)
    if (rec is not None and rec[1:] == cur) or sh == cur or (rec is None and sh is None and ts == cur[:2]):
        return False                           # the save that made this event has been dealt with already
    S.nofloor = True
    try:
        settle(fs, path, hk, who, closing=False)
    finally:
        S.nofloor = False
    S.stats["mod_settles"] += 1
    return True


def pump_mod():
    """Content changed. Nearly always a program we saw open the file is writing to it, and its close will be
    handled as usual: those are skipped here. What is left: a file emptied or cut short BY PATH (nothing is
    opened, so the open hook never fires and nothing is closed), and writes through a file that was opened
    before we started. This queue is read at most every MOD_EVERY seconds, so the kernel folds a thousand
    writes to one file into one event."""
    lb, now0, seq0 = S.mod_first or S.mod_clear, time.time(), S.seq
    S.mod_at = now0
    while X.queued_bytes(MOD_FD) > 0:
        buf = os.read(MOD_FD, 65536)
        for mask, _fd, pid, infos in X.parse_events(buf):
            if mask & X.FAN_Q_OVERFLOW:
                log("the kernel dropped content-changed events; some changes were not seen")
                S.stats["overflow"] += 1
                continue
            if pid == SELF or not (mask & X.FAN_MODIFY):
                continue
            fid = dfid = name = fs = None
            for t, fsid, h, n in infos:
                f = S.by_fsid.get(fsid)
                if f is None:
                    break
                fs = f
                if t == X.INFO_FID:
                    fid = f.tag + h
                elif t == X.INFO_DFID_NAME:
                    dfid, name = f.tag + h, n
            if fs is None or fid is None or dfid is None or name in (None, ".") or dfid in fs.skip:
                continue
            if fid in S.wopen or fid in S.nohold:
                if fid in S.wopen:             # its close will be handled as usual; here only: since when is it being written
                    wd = S.wdirty.get(fid)
                    if wd is None:
                        wt, since = S.wtime.get(fid), lb
                        if wt and lb[0] <= wt[0]:
                            # This event may be older than the picture we hold (the tail of the writing that came
                            # before it).  Then the file is still as pictured; if it is not, it was written after.
                            if as_pictured(fs, fid) is not False:
                                continue
                            since = wt
                        S.wdirty[fid] = [since[0], since[1], time.time(), fs, dfid, name]
                    else:
                        wd[2] = time.time()
                continue
            if not kept_dir(dfid):
                continue
            now = time.time()
            hot = S.modhot.get(fid)
            if hot is not None:
                hot[2] = now
                continue
            path = pjoin(dfid, name)
            if path is None or path in S.file_ex or path in S.nopic:
                continue
            who = WHO.get(pid)
            try:
                if fid not in S.files:
                    S.modhot[fid] = [path, fs, now, 0.0, who]      # its "made" event has not been handled yet: look again shortly
                elif mod_settle(fs, path, fid, who):
                    S.modhot[fid] = [path, fs, now, now, who]
            except Exception:
                S.stats["event_errors"] += 1
                if S.stats["event_errors"] < 50:
                    log("event error:", traceback.format_exc())
    S.mod_clear, S.mod_first = (now0, seq0), None      # everything read from here on was written after this read began


def as_pictured(fs, hk):
    """Do the file's stamps still match the picture we hold of it?  (None: could not look.)"""
    fd = opath(fs, hk)
    if fd is None:
        return None
    try:
        cur = sig_of(os.fstat(fd))
    except OSError:
        return None
    finally:
        os.close(fd)
    rec, sh, ts = S.small.get(hk), S.shadow.get(hk), S.tsig.get(hk)
    return bool((rec is not None and rec[1:] == cur) or sh == cur or (rec is None and sh is None and ts == cur[:2]))


def mod_drain():
    """Read content-changed events until none wait.  -> a time no later than the moment none was waiting."""
    while True:
        x = time.time()
        if MOD_FD < 0 or X.queued_bytes(MOD_FD) == 0:
            return x
        while X.queued_bytes(NOTIFY_FD) > 0:
            pump()
        pump_mod()


def mark_copy_start():
    """At a bookmark asked for by sk mark, on a disk where a picture is a full copy (ext4): the held files written
    since their picture that open_pic left without one because they are past OPEN_PIC_MAX.  Each is copied in a
    thread of its own (mark_copy_run); the events thread goes on answering opens meanwhile.  -> the number of copies
    begun (0: the bookmark is written at once, as before).  A file whose copy would plainly take longer than
    MARK_COPY_SECS at the speed the last such copy on its disk went is not begun, and is named at once."""
    jobs, named = [], []
    for hk, wd in list(S.wdirty.items()):
        if hk not in S.wopen:
            continue
        fs, D, name = wd[3], wd[4], wd[5]
        if fs is None or fs.cow or S.names.get((D, name)) != hk:
            continue
        path = pjoin(D, name)
        if path is None or path in S.file_ex or path in S.nopic:
            continue
        fd = oread(fs, hk)
        if fd is None:
            continue
        try:
            st = os.fstat(fd)
            need = X.need_bytes(st)
        except OSError:
            os.close(fd)
            continue
        if st.st_size <= SMALL or need <= OPEN_PIC_MAX:
            os.close(fd)
            continue                           # open_pic's own (a small file, or one it could not take for room)
        why = None
        rate = S.mark_rate.get(fs.tag)
        t = S.mark_spoilt.get(hk)
        if fs.free() - need < fs.floor:
            why = "no room"
        elif t is not None and _now() - t < PIC_GAP:
            why = "written while a bookmark copied it less than 10 minutes ago"   # a file written all the time:
                                                                                  # never a whole copy per bookmark
        elif rate and need / rate > 2 * MARK_COPY_SECS:
            why = "too big to copy in time"
        if why:
            os.close(fd)
            S.stats["mark_copy_not_begun"] += 1
            named.append((path, why))
            continue
        job = {"hk": hk, "fs": fs, "fd": fd, "tmp": fs.tmp(), "sig": sig_of(st), "size": st.st_size, "need": need,
               "path": path, "ev0": wd[2], "done": False, "ok": False, "why": None, "secs": 0.0, "bytes": 0,
               "abandon": False, "lock": threading.Lock()}
        jobs.append(job)
    S.markp = {"jobs": jobs, "named": named, "reply": None,
               "until": time.monotonic() + MARK_COPY_SECS + 30.0}
    if not jobs:
        return 0
    for job in jobs:
        threading.Thread(target=mark_copy_run, args=(job,), name="markcopy", daemon=True).start()
    return len(jobs)


def mark_copy_run(job):
    """In its own thread: copy one held file into the store.  Given up as soon as the file is written (its size or
    stamps move), or once the speed measured so far says the whole copy would run past MARK_COPY_SECS.  Every
    MARK_COPY_SYNC bytes the copy is pushed to the disk.  Touches nothing of S: the events thread reads the job."""
    fd, fs, tmp = job["fd"], job["fs"], job["tmp"]
    dst, t0, synced = -1, time.monotonic(), [0]
    try:
        def progress(off):
            el = time.monotonic() - t0
            if sig_of(os.fstat(fd)) != job["sig"]:
                raise OSError(errno.EAGAIN, "written while it was copied")
            if off - synced[0] >= MARK_COPY_SYNC:
                os.fdatasync(dst)
                synced[0] = off
            if el > MARK_COPY_SECS:
                raise OSError(errno.ETIMEDOUT, "too slow")
            if (off >= min(MARK_COPY_FIRST, job["size"] // 8) or el >= 1.0) and off > 0:
                if el + (job["size"] - off) * el / off > MARK_COPY_SECS:
                    raise OSError(errno.ETIMEDOUT, "too slow")
            job["bytes"] = off
            if job["abandon"]:
                raise OSError(errno.ECANCELED, "the bookmark did not wait for it")

        dst = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fs.sfd)
        X.copy_file(fd, dst, job["size"], progress)
        os.fsync(dst)                          # its bytes on the disk before any name points at them
        if sig_of(os.fstat(fd)) != job["sig"]:
            raise OSError(errno.EAGAIN, "written while it was copied")
        job["ok"] = True
    except OSError as e:
        job["why"] = {errno.EAGAIN: "written while it was copied", errno.ETIMEDOUT: "too big to copy in time",
                      errno.ECANCELED: "too big to copy in time"}.get(e.errno, "could not be copied (%s)" % e.strerror)
    except Exception as e:
        job["why"] = "could not be copied (%s)" % e
    finally:
        job["secs"] = time.monotonic() - t0
        if dst >= 0:
            os.close(dst)
        os.close(fd)
        with job["lock"]:
            job["done"] = True
            drop = job["abandon"] or not job["ok"]
        if drop:
            job["ok"] = False
            try:
                os.unlink(tmp, dir_fd=fs.sfd)
            except OSError:
                pass
        try:
            os.write(ctl_w, b"m")              # wake the events thread: mark_ready
        except (BlockingIOError, OSError):
            pass


def mark_ready():
    """Is the waiting bookmark's every copy in, or its time up?"""
    mp = S.markp
    if mp is None:
        return False
    return all(j["done"] for j in mp["jobs"]) or time.monotonic() > mp["until"]


def mark_finish():
    """On the events thread, when the waiting bookmark's copies are in (or its time is up).  A copy is taken as the
    file's picture only if the file is still exactly as it was copied and no content-changed event for it came while
    it was copied; open_pic then takes it (make_shadow renames it, no second copy).  Then the bookmark's line.  ->
    its reply, with the files it could not keep named."""
    mp, S.markp = S.markp, None
    drain(bounded=True)
    mod_drain()                                # every content-changed event so far is in S.wdirty before we judge
    named = list(mp["named"])
    for job in mp["jobs"]:
        hk, fs = job["hk"], job["fs"]
        with job["lock"]:
            if not job["done"]:
                job["abandon"] = True          # its thread lets its copy go when it ends
        S.stats["mark_copy_secs"] = round(S.stats.get("mark_copy_secs", 0) + job["secs"], 3)
        if job["ok"] and job["secs"] > 0.05 and job["bytes"] > MARK_COPY_FIRST:
            S.mark_rate[fs.tag] = job["need"] / job["secs"]
        ok = job["done"] and job["ok"] and not job["abandon"]
        wd = S.wdirty.get(hk)
        took = False
        if ok and wd is not None and hk in S.wopen and wd[2] == job["ev0"]:
            fd = opath(fs, hk)
            same = False
            if fd is not None:
                try:
                    same = sig_of(os.fstat(fd)) == job["sig"]
                finally:
                    os.close(fd)
            if same:
                S.precopy[hk] = (job["tmp"], job["sig"])
                try:
                    took = bool(open_pic(hk, wd, True, time.time()))
                except Exception:
                    S.stats["event_errors"] += 1
                if hk in S.wdirty:
                    took = False               # settle did not take it as the picture
            else:
                job["why"] = "written while it was copied"
        elif ok:
            job["why"] = "written while it was copied" if wd is not None else None
        pre = S.precopy.pop(hk, None)          # not taken: let it go
        if pre is not None:
            try:
                os.unlink(pre[0], dir_fd=fs.sfd)
            except OSError:
                pass
        elif ok and not took:
            try:
                os.unlink(job["tmp"], dir_fd=fs.sfd)
            except OSError:
                pass
        if took:
            S.stats["mark_copy_kept"] += 1
        elif hk in S.wdirty:
            S.stats["mark_copy_given_up"] += 1
            if (job["why"] or "").startswith("written"):
                if len(S.mark_spoilt) > 10000:
                    S.mark_spoilt.clear()
                S.mark_spoilt[hk] = _now()
            named.append((job["path"], job["why"] or "too big to copy in time"))
    r = mark_write()
    if named:
        r["not_kept"] = [{"path": p, "why": w} for p, w in named]
        for p, w in named:
            log("bookmark m%s: %s is held open by a program and was not kept as it is now (%s); a go-back to this "
                "bookmark names it" % (r["mark"], p, w))
    return r


def mark_finish_reply():
    """mark_finish, then the answer to the sk mark that waited, then the requests held behind it."""
    mp = S.markp
    reply = mp.get("reply") if mp else None
    c0 = time.monotonic()
    try:
        r = mark_finish()
    except Exception:
        S.markp = None
        log("request error:", traceback.format_exc())
        r = {"ok": False, "say": "That did not work. The details are in the service log (journalctl -u scriptkitty)."}
    finally:
        release_gate()
    if reply is not None:
        ev, box, t0 = reply
        box["r"] = r
        slow_ctl("mark", time.monotonic() - t0)
        if ev:
            ev.set()
    held, S.ctl_hold = S.ctl_hold, []
    for item in held:
        CTL.put(item)
    if held:
        try:
            os.write(ctl_w, b"c")
        except BlockingIOError:
            pass


def open_pic(hk, wd, force, now):
    """The next picture of a file some program keeps open and has written to.  -> True when it was taken."""
    fs, D, name = wd[3], wd[4], wd[5]
    if S.names.get((D, name)) != hk:
        return False                           # moved meanwhile: a go-back looks at it again itself
    path = pjoin(D, name)
    if path is None or path in S.file_ex or path in S.nopic:
        return False
    fd = opath(fs, hk)
    if fd is None:
        return False
    try:
        st = os.fstat(fd)
        size, need = st.st_size, X.need_bytes(st)
    except OSError:
        return False
    finally:
        os.close(fd)
    wt = S.wtime.get(hk)
    age = now - wt[0] if wt else 1e9
    if size > SMALL and not fs.cow:            # here a picture is a full copy (of what the file really holds)
        if hk in S.precopy:
            pass                               # already copied by its bookmark (mark_finish): no copy is made here
        elif need > OPEN_PIC_MAX or fs.free() - need < fs.floor:
            return False
        if not force and age < max(MOD_MAX, need / OPEN_PIC_RATE):
            return False
    elif not force and age < MOD_MAX:
        return False
    w = S.wopen.get(hk)
    was, S.nofloor = S.nofloor, True
    try:
        settle(fs, path, hk, w if isinstance(w, dict) else None, closing=False)
    finally:
        S.nofloor = was
    if hk in S.wopen and isinstance(w, dict):
        S.wopen[hk] = w
    S.stats["open_pictures"] += 1
    return True


def open_sweep(force=False):
    """Files a program keeps open and has written to: once one goes quiet, and at every bookmark, take the next
    picture of it, so a go-back has a moment between its open and now to land on."""
    now = time.time()
    S.wsweep_at = now
    n = 0
    for hk, wd in list(S.wdirty.items()):
        if hk not in S.wopen:
            S.wdirty.pop(hk, None)
            continue
        if force or now - wd[2] >= MOD_QUIET:
            try:
                n += bool(open_pic(hk, wd, force, now))
            except Exception:
                S.stats["event_errors"] += 1
    return n


MARK_PIC_FILES = 4096        # held files a bookmark checks against their picture (mark_pics); past it, named as before
MARK_CMP_ONE = 1 << 20       # up to this size such a file is also compared byte for byte with its picture...
MARK_CMP_BYTES = 64 << 20    # ...up to this much in all at one bookmark


def _read_all(fd, n):
    out, off = [], 0
    while off < n:
        b = os.pread(fd, min(1 << 20, n - off), off)
        if not b:
            break
        out.append(b)
        off += len(b)
    return b"".join(out)


def _as_its_picture(fs, hk, rec, sh, budget):
    """Is the file, now, its picture?  -> (its stamps, bytes read) or None.  The stamps (size, modified and changed
    time, as as_pictured checks them) must be the picture's; a file up to MARK_CMP_ONE (and inside the budget) must
    also hold the picture's bytes, and still have the same stamps after it was read."""
    fd = opath(fs, hk)
    if fd is None:
        return None
    try:
        cur = sig_of(os.fstat(fd))
    finally:
        os.close(fd)
    small = rec is not None and tuple(rec[1:4]) == cur
    if not small and not (sh is not None and tuple(sh[:3]) == cur):
        return None
    size = cur[0]
    if size > MARK_CMP_ONE or size > budget:
        return cur, 0
    fd = oread(fs, hk)
    if fd is None:
        return None
    try:
        now = _read_all(fd, size + 1)
        if small:
            same = now == fs.pack_get(rec[0])
        else:
            kfd = os.open(shd_name(hk[1:].hex()), os.O_RDONLY | os.O_CLOEXEC, dir_fd=fs.sfd)
            try:
                same = now == _read_all(kfd, size + 1)
            finally:
                os.close(kfd)
        again = sig_of(os.fstat(fd))
    finally:
        os.close(fd)
    return (cur, size) if same and again == cur else None


def mark_pics():
    """At a bookmark: the files whose picture a go-back would put back saying "a later change was not caught in time"
    (STALE_WHY: held open for writing, made empty and opened for writing, or being written when the service stopped;
    S.wopen, S.wnew, S.stale) and that are, right now, their picture -> {disk: {file: [size, modified, changed]}}.
    Checked here, never assumed: the stamps are the picture's (the as_pictured check), and a file up to MARK_CMP_ONE
    is also read and compared byte for byte.  pick() gives a go-back to this bookmark the delete lines whose kept
    picture carries these very stamps (pic_at_mark): those come back as the file was at the bookmark, and are not
    named (site/limits.html: "some go-backs list files that did come back exact ...", break test 26 Nov F5; gate
    held2 3 Dec, a4 on xfs, 2 of 2).  A file written since its picture (S.wdirty), one that cannot be looked at,
    one whose bytes differ, or one past MARK_PIC_FILES is left out, so its line is named as before."""
    out, n, budget = {}, 0, MARK_CMP_BYTES
    tags = {f.tag: f for f in S.fss}
    seen = set()
    for src in (S.wopen, S.stale, S.wnew):
        for hk in list(src):
            if hk in seen or hk in S.wdirty:
                continue
            seen.add(hk)
            rec, sh = S.small.get(hk), S.shadow.get(hk)
            fs = tags.get(hk[:1])
            if (rec is None and sh is None) or fs is None:
                continue
            if n >= MARK_PIC_FILES:
                S.stats["mark_pic_unchecked"] += 1
                continue
            n += 1
            try:
                r = _as_its_picture(fs, hk, rec, sh, budget)
            except (OSError, KeyError, TypeError, ValueError):
                r = None
            if r is None:
                continue
            budget -= r[1]
            out.setdefault(fs.mnt, {})[hk[1:].hex()] = list(r[0])
    return out


def pic_at_mark(sel, mk):
    """A go-back to the bookmark mk (its diary line): a delete line that says its kept picture may be behind
    ("stale", STALE_WHY), whose picture carries the very stamps the bookmark found the file with (mark_pics), puts the
    file back as it was at the bookmark.  Such a line gets pic_at, and the go-back does not name it.  A line or a
    bookmark with no stamps (written before this, or a file the bookmark could not check) is named as before."""
    pic = (mk or {}).get("pic")
    if not isinstance(pic, dict):
        return
    for e in sel:
        if e.get("op") != "delete" or not e.get("stale") or e.get("ct") is None:
            continue
        rec = (pic.get(e.get("fs")) or {}).get(e.get("h"))
        if isinstance(rec, list) and len(rec) == 3 and rec == [e.get("size"), e.get("mt"), e.get("ct")]:
            e["pic_at"] = mk["n"]


def open_check():
    """At a bookmark.  A still-open file whose stamps no longer match its picture although no content-changed event
    came (written through a memory mapping, or the event was dropped) counts as written since its picture."""
    changed = []
    for hk in list(S.wopen):
        if hk in S.wdirty:
            continue
        fs = next((f for f in S.fss if f.tag == hk[:1]), None)
        if fs is not None and as_pictured(fs, hk) is False:
            changed.append((hk, fs))
    if not changed:
        return
    want, where = {hk for hk, _ in changed}, {}
    for (D, name), h in S.names.items():
        if h in want and h not in where:
            where[h] = (D, name)
    for hk, fs in changed:
        if hk in where:
            wt = S.wtime.get(hk) or (0.0, 0)
            S.wdirty[hk] = [wt[0], wt[1], 0.0, fs, where[hk][0], where[hk][1]]


def mod_sweep(force=False):
    """Files that keep changing with no open we saw: settle them once they go quiet, and now and then meanwhile."""
    now = time.time()
    for hk, hot in list(S.modhot.items()):
        quiet = now - hot[2] >= MOD_QUIET
        if not (force or quiet or now - hot[3] >= MOD_MAX):
            continue
        if hot[2] > hot[3] or hot[3] == 0.0:
            try:
                mod_settle(hot[1], hot[0], hk, hot[4])
            except Exception:
                S.stats["event_errors"] += 1
            hot[3] = time.time()
        if quiet or hk not in S.files:
            S.modhot.pop(hk, None)


def drain(bounded=False):
    """Every event waiting read (_drain); nothing breathes inside it (see breathe)."""
    _Breath.hold += 1
    try:
        _drain(bounded)
    finally:
        _Breath.hold -= 1
        _Breath.at = time.monotonic()


def _drain(bounded=False):
    """Read every event waiting.  bounded: only the ones that were already waiting when this began, which is all a
    bookmark or a go-back needs (they happened before it was asked for).  Without that, a go-back asked for while
    some program keeps making events never began until that program stopped (finding 7, VM 115: asked 8 s into the
    flood, answered at 67 s)."""
    end = S.read_total + X.queued_bytes(NOTIFY_FD) if bounded else None
    while X.queued_bytes(NOTIFY_FD) > 0 and (end is None or S.read_total < end):
        pump()
    if MOD_FD >= 0:
        if X.queued_bytes(MOD_FD) > 0:
            pump_mod()
            end = S.read_total + X.queued_bytes(NOTIFY_FD) if bounded else None
            while X.queued_bytes(NOTIFY_FD) > 0 and (end is None or S.read_total < end):
                pump()
        if S.modhot:
            mod_sweep(force=True)
    if NB_PENDING:
        nameback_flush()                       # after the go-back's own lines, never before them
    release_gate()


EVT_TID = [None]                               # the events thread (notify_loop's): the only one that breathes
BREATH_EVERY = 0.2                             # a go-back or preview answers the events waiting this often...
BREATH_FOR = 0.3                               # ...for up to this long each time (then back to its own work)


class _Breath:
    at = 0.0                                   # when the events thread last answered events (its wait, a pump, a breath)
    on = False                                 # only inside a go-back's or a preview's own work (handle_ctl "undo")
    hold = 0                                   # inside pump or drain: an event's handling never breathes
    t0 = 0.0                                   # when this go-back or preview began (breath_reset)
    busy = False
    gap, where, n = 0.0, "", 0                 # the longest stretch without, since breath_reset(); where it ended


def breath_reset():
    _Breath.at, _Breath.gap, _Breath.where, _Breath.n = time.monotonic(), 0.0, "", 0
    _Breath.t0 = _Breath.at


def breathe(force=False):
    """A long request on the events thread (a go-back, its preview) stops here every BREATH_EVERY seconds and reads
    the events waiting, as notify_loop would, then goes on.  A real Linux PC 3 Dec, and VM 119 the same day
    (goback-hang gate): the go-back's own work held the events thread 50 to 300 s on a busy whole-disk cover (the
    put-back walk, a syncfs per copied file, the sha checks); folder opens waited the gate's 5 s, the kernel's
    queue grew, and the service's own watchdog killed it at every go-back on that PC.  Only the events thread
    breathes, never twice at once (an event's handling may come back here), and only names are read (the
    content side, pump_mod, waits for the end as before).  A name given back (nameback_flush) is never written
    here: its line goes after the go-back's own, at the last drain, as before.  Only between the go-back's own
    steps (_Breath.on): never inside the reading of an event (pump, drain), where a second read would cut into the
    first.  -> True when it read any."""
    if not breath_ok():
        return False
    now = time.monotonic()
    d = now - _Breath.at
    if d < BREATH_EVERY and not force:
        return False
    if d > _Breath.gap:
        f, w = sys._getframe(1), []
        while f is not None and len(w) < 5:
            w.append("%s:%d" % (f.f_code.co_name, f.f_lineno))
            f = f.f_back
        _Breath.gap, _Breath.where = d, " < ".join(w)
    _Breath.busy, did = True, False
    try:
        end, stop = S.read_total + X.queued_bytes(NOTIFY_FD), now + BREATH_FOR
        while X.queued_bytes(NOTIFY_FD) > 0 and S.read_total < end and time.monotonic() < stop:
            pump()
            did = True
        release_gate()
    except Exception:
        log("event loop error (a go-back's breath):", traceback.format_exc())
    finally:
        _Breath.busy = False
        _Breath.at = time.monotonic()
        _Breath.n += 1
    return did


def breath_ok():
    return _Breath.on and not _Breath.hold and not _Breath.busy and threading.get_ident() == EVT_TID[0]


def syncfs_breathing(sfd):
    """X.syncfs on a thread of its own while the events thread breathes (a syncfs on a busy disk takes seconds:
    VM 119 gate, 3 Dec, 1,000 put-back copies, one syncfs each, 33 s of the go-back in syncfs).  Off the events
    thread: a plain syncfs.  What the events read meanwhile write (diary lines, small pictures) is written out with it
    or after it, as every other program's writes during a syncfs always were: the room counts after it (Undoer.settle,
    the copy's write-out in Undoer.change) are read as before.  -> True when events were read while it ran."""
    if not breath_ok():
        X.syncfs(sfd)
        return False
    box = {}

    def run():
        try:
            X.syncfs(sfd)
        except BaseException as ex:            # handed back to the caller below
            box["ex"] = ex
    t = threading.Thread(target=run, name="syncfs-goback", daemon=True)
    t.start()
    did = False
    while True:
        t.join(0.05)
        if not t.is_alive():
            break
        did = breathe() or did
    if "ex" in box:
        raise box["ex"]
    return did


def young_sweep():
    """Files still being written that we hold nothing of yet: once big enough, give them a tracker now."""
    for hk, path in list(S.young.items()):
        fs = S.all_fs[hk[0]]
        fd = opath(fs, hk)
        if fd is None:
            S.young.pop(hk, None)
            continue
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or nolink(path):
                S.young.pop(hk, None)
            elif fs.cow:
                # no second name here: a clone costs no room, so the file as it is now is pictured instead
                if st.st_size > CFG["small_file_bytes"]:
                    if hk not in S.shadow:
                        make_shadow(fs, hk, None, st, path=path)
                    S.young.pop(hk, None)
            elif st.st_size > CFG["small_file_bytes"] and ensure_tracker(fs, hk, fd):
                S.young.pop(hk, None)         # stays "born" until its first save, so growing is not a "change"
        except OSError:
            pass
        finally:
            os.close(fd)


def pick(req, uid):
    """The diary lines a request is about -> (entries, label, group ids, db time).  A go-back to a clock time marks
    "edge" each line closer to the time than the clock can tell apart (L3, EDGE_WHY): run_undo keeps a file made there
    (and puts it back if deleted later: the XB8 break case of 26 Nov) and names it NOT CHECKED."""
    ents = read_journal()
    if req["cmd"] == "undo":
        gs = groups(ents)
        if req.get("last"):
            cand = [g for g in gs if g["id"] not in S.undone and (g["key"] or ("",))[0] not in ("sk", "db") and summarize(g)["destructive"]
                    and (uid == 0 or mine(g, uid))]
            if not cand:
                return None, "There is nothing to undo.", None, None
            g = cand[-1]
        else:
            g = next((g for g in gs if g["id"] == req.get("id")), None)
            if g is None:
                return None, "There is nothing numbered %s in the list." % req.get("id"), None, None
            if g["id"] in S.undone:
                return None, "Number %s was already undone." % g["id"], None, None
        lo, hi = min(e["n"] for e in g["e"]), max(e["n"] for e in g["e"])
        extra = [e for e in ents if lo <= e["n"] <= hi and e["op"] in ("unprotected", "gap")]
        return g["e"] + extra, "number %d" % g["id"], [g["id"]], None
    if req.get("mark") is not None:
        m = int(req["mark"])
        if m > S.seq:
            return None, "That bookmark does not exist.", None, None
        mt = next((e["t"] for e in ents if e["n"] == m), None)
        sel = [e for e in ents if e["n"] > m and back_line(e, m, mt, None)]
        pic_at_mark(sel, next((e for e in ents if e["n"] == m and e["op"] == "mark"), None))
        label = "bookmark m%d" % m
        dbt = mt
        for e in ents:
            # the bookmark a go-back took before it started: in the databases, "as it was before that go-back" is
            # the moment its tables were locked, which is some seconds after the bookmark (see run_undo)
            if e["op"] == "undo" and e.get("before") == m and isinstance(e.get("dbt"), (int, float)) and e["dbt"] >= (mt or 0):
                dbt = e["dbt"]
                break
    else:
        t = float(req["t"])
        sel = [e for e in ents if e["t"] > t and back_line(e, None, None, t)]
        label, dbt = "time %.3f" % t, t
    # A fold-open line with no readable close anywhere in the diary (its close cut part way and no start has written
    # one since, gate R-A): when that stretch ended is not known, so it may reach past the time asked for though the
    # open line itself is older.  It goes with the lines gone back over, and run_undo names the folder as cut.
    have = {e["n"] for e in sel}
    shut = {e.get("open") for e in ents if e["op"] == "gap" and e.get("kind") == "fold"}
    sel += [e for e in ents if e["op"] == "gap" and e.get("kind") == "fold-open" and e["n"] not in have
            and e["n"] not in shut]
    only = req.get("only")
    if only:
        sel = [e for e in sel if only_has(e, only)]
        dbt = None
    return sel, label, [], dbt


def back_line(e, m, mt, t):
    """A diary line after the bookmark m (its time mt) or after the time t: is it gone back over?  Marks it as pick
    always did: "torn" (its writer began before and went on after), "edge" (closer to t than the clock can tell
    apart), and drops "stale" from a delete line whose uncaught write ("ss", "sst") came after the bookmark or t.
    Shared by pick and BackScan."""
    if m is not None:
        if e.get("live") and mt is not None and e["t"] <= mt:
            return False
        if e["op"] == "change" and e.get("sn") is not None and e["sn"] < m:
            e["torn"] = True                   # its writer began before the bookmark and went on after it
        if missed_after(e, mt):
            return False
        if e.get("stale") and e.get("ss") is not None and e["ss"] >= m:
            e["stale"] = False                 # its picture is the file at the bookmark; the write not caught came after
        return True
    if missed_after(e, t):
        return False
    if e["op"] == "change" and e.get("since") is not None and e["since"] <= t:
        e["torn"] = True
    if e.get("stale") and e.get("sst") is not None and e["sst"] > t:
        e["stale"] = False                     # as for a bookmark: the write not caught came after the time asked for
    if e["op"] in DATA_OPS and not e.get("off") and e.get("lo", e["t"] - SLACK) <= t:
        e["edge"] = True                       # closer to t than the clock can tell apart (see EDGE_WHY)
    return True


def only_has(e, only):
    """sk back --only: is this line about that place?"""
    pre = only.rstrip("/") + "/"
    return ((e.get("path") or "") == only or (e.get("path") or "").startswith(pre)
            or (e["op"] != "gap" and (e.get("to") or "").startswith(pre))
            or (e["op"] == "watch" and pre.startswith((e.get("path") or "\0").rstrip("/") + "/"))
            # a gap line: its "to" is a time, not a place (finding 10: the place test crashed on it).  A stretch
            # the service was not running is about every place; moves not written one by one, about their folder
            or (e["op"] == "gap" and not e.get("path"))
            or (e["op"] == "gap" and e.get("kind") in ("fold", "fold-open", "missed")
                and pre.startswith((e.get("path") or "\0").rstrip("/") + "/")))


class BackScan:
    """What a go-back to a bookmark or a time (`sk back`, and its preview) needs from the diary, gathered by going
    through it one line at a time and keeping only those lines (a real Linux PC 3 Dec, a cover of the whole
    disk: each go-back read the whole diary into lists three and four times, on the events thread; the service grew to
    9.3 GB and the watchdog killed it at every go-back, dry or real).  Kept: the lines after the bookmark or the time
    (inside --only), and from the rest only what the go-back asks of it: the bookmark's time, an older go-back's
    database moment, fold-open lines with no close, the line that let each kept copy go (Undoer.gone), the oldest
    time, the lines after a preview's promise, and the off-delete lines never_gone looks back at.
    run() goes through what is on the disk now, on the request's own thread (scan_first) while the events thread
    goes on answering; tail() goes on from where it stopped, on the events thread, for what was written since, and
    starts again from the top when expire wrote the diary anew between the two.  Same result as pick() and the
    read_journal() passes of run_undo and promise_ctl; a diary out of number order (never written so) -> .unordered,
    and the go-back reads it the old way."""

    def __init__(self, req, pv_u=None, gentle=False):
        self.mark = int(req["mark"]) if req.get("mark") is not None else None
        self.t = float(req["t"]) if self.mark is None else None
        self.only = req.get("only")
        self.pv_u = pv_u
        self.gentle = gentle                   # the start's own preview: gives way to requests (Busy) on the way
        self.waited = 0.0
        self.reset()

    def reset(self):
        self.off, self.ino, self.lines, self.last_n, self.unordered = 0, None, 0, None, False
        self.mt, self.mk = None, None          # the bookmark's time and its own line (pic_at_mark reads its "pic")
        self.sel, self.pend, self.undo_dbt = [], [], []
        self.shut, self.fold_open = set(), {}
        self.released = {}
        self.oldest = None
        self.later = []
        self.lastg, self.ng = {}, {}           # never_gone: place -> its newest line when an off delete; create n -> it

    def _keep_only(self, e):
        return not self.only or only_has(e, self.only)

    def _take(self, e):
        if back_line(e, self.mark, self.mt, self.t) and self._keep_only(e):
            self.sel.append(e)

    def feed(self, e):
        n, op, t = e["n"], e["op"], e["t"]
        if self.last_n is not None and n <= self.last_n:
            self.unordered = True
        self.last_n = n
        if self.oldest is None or t < self.oldest:
            self.oldest = t
        if op == "released":
            self.released[e.get("ref")] = e
        elif op == "gap":
            k = e.get("kind")
            if k == "fold":
                self.shut.add(e.get("open"))
            elif k == "fold-open":
                self.fold_open[n] = e
        elif op == "undo" and self.mark is not None and e.get("before") == self.mark \
                and isinstance(e.get("dbt"), (int, float)):
            self.undo_dbt.append(e["dbt"])
        if op in DATA_OPS:
            p = e.get("path")
            if op in GONE_OF and e.get("off") and e.get("h") and isinstance(p, str):
                y = self.lastg.get(p)
                if y is not None and y.get("op") == GONE_OF[op] and y.get("fs") == e.get("fs"):
                    self.ng[n] = y
            gone = op in ("delete", "rmdir") and e.get("off") and e.get("h")
            for q in (p, e.get("to")):
                if isinstance(q, str):
                    if gone:
                        self.lastg[q] = e
                    else:
                        self.lastg.pop(q, None)
            if self.pv_u is not None and n > self.pv_u:
                self.later.append({k: e[k] for k in ("n", "t", "op", "path", "to", "uid", "meta", "w") if k in e})
        if self.mark is not None:
            if n == self.mark:
                if self.mt is None:
                    self.mt = t
                if self.mk is None and op == "mark":
                    self.mk = e
                pend, self.pend = self.pend, []
                for x in pend:
                    self._take(x)
            elif n > self.mark:
                if self.mt is None:
                    self.pend.append(e)
                else:
                    self._take(e)
        elif t > self.t:
            self._take(e)

    def _give_way(self):
        """While a request is being answered (Busy), wait for it, up to 2 s at a time and 20 s in all, so this
        pass does not hold the global lock against the thread answering it."""
        t0 = time.monotonic()
        while Busy.n > 0 and self.waited < 20.0 and time.monotonic() - t0 < 2.0:
            time.sleep(0.01)
        self.waited += time.monotonic() - t0

    def _go(self):
        if read_journal is not _READ_JOURNAL:  # a test put its own diary in place: gone through whole, each time
            self.reset()
            for e in read_journal():
                if isinstance(e, dict) and isinstance(e.get("n"), int):
                    self.feed(e)
            return self
        try:
            f = open(S.fss[0].root + "/journal.jsonl", "rb")
        except (OSError, IndexError):
            return self
        with f:
            ino = os.fstat(f.fileno()).st_ino
            if self.ino is not None and ino != self.ino:
                self.reset()                   # expire wrote the diary anew: through it again from the top
            self.ino = ino
            f.seek(self.off)
            off = self.off
            for line in f:
                if not line.endswith(b"\n"):
                    break                      # being written right now: the next pass reads it whole
                off += len(line)
                self.lines += 1
                if self.gentle and self.lines % 1000 == 0:
                    self._give_way()
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("n"), int):
                    self.feed(e)
            self.off = off
        return self

    run = tail = _go

    def result(self):
        """-> (entries, label, group ids, db time) as pick() gives them."""
        for x in self.pend:                    # lines after a bookmark whose own line was never read: as pick (mt None)
            self._take(x)
        self.pend = []
        if self.mark is not None:
            pic_at_mark(self.sel, self.mk)     # as pick(): a stale delete line the bookmark vouched for is not named
            label, dbt = "bookmark m%d" % self.mark, self.mt
            for d in self.undo_dbt:
                if d >= (self.mt or 0):
                    dbt = d
                    break
        else:
            label, dbt = "time %.3f" % self.t, self.t
        have = {e["n"] for e in self.sel}
        sel = self.sel + [e for n, e in sorted(self.fold_open.items()) if n not in have and n not in self.shut
                          and self._keep_only(e)]
        if self.only:
            dbt = None
        return sel, label, [], dbt

    def settle_here(self):
        """A preview's write-out (Undoer.settle), made here on the request's own thread after run(), so the events
        thread never waits on a disk for a preview.  Pi, 5 Dec (check-back-stream s1, fix e4df84f): with the diary
        pass gone from the events thread, what held it was settle's syncfs, 21 s on a busy disk; lanes box the same
        day, a writer on the disk: the events thread's 2.15 s of a preview, 104 of 158 samples in sysx.syncfs <
        settle < DryUndoer._change_room.  A preview writes nothing of its own, so the room it counts is the same
        written out here or there: what programs wrote before the preview was asked is written out before its count
        either way.  Each disk settle would write out (ext4, not cloning, a store open), whether or not the plan
        counts room there: which disks it counts on is known only inside run_undo.  One that fails here is left to
        settle on the events thread, as before.  -> the disks written out (run_undo hands them to DryUndoer.settled)."""
        done = set()
        for fs in list(S.fss):
            sfd = getattr(fs, "sfd", None)
            if fs.cow or sfd is None or getattr(fs, "type", None) != "ext4":
                continue
            try:
                X.syncfs(sfd)
                done.add(fs)
            except Exception as ex:
                log("preview: could not write out", getattr(fs, "mnt", "?"), "on the request's thread:", repr(ex))
        self.settled = done
        return done

    def never_gone(self, ents):
        """never_gone(ents, the whole diary), from the lines kept on the way through."""
        out = set()
        for x in ents:
            if x.get("op") in GONE_OF and x.get("off") and x.get("h") and isinstance(x.get("path"), str):
                y = self.ng.get(x["n"])
                if y is not None and root_of(x.get("fs"), y["h"]) == root_of(x.get("fs"), x["h"]):
                    out.add(x["n"])
        return out


def scan_first(req, uid, gentle=False):
    """sk back to a bookmark or a time: the first pass through the diary, made here on the request's own thread, so
    the events thread (which answers every open of a covered file) is not held for it.  -> a BackScan, or None (not
    such a request, or the pass failed: the events thread makes it then)."""
    if req.get("cmd") != "back" or (req.get("mark") is None and req.get("t") is None):
        return None
    try:
        pv = promise_read(req.get("promise"), uid) if req.get("promise") is not None and req.get("dry") is not True else None
        return BackScan(req, pv["u"] if isinstance(pv, dict) else None, gentle).run()
    except Exception:
        log("go-back first pass error:", traceback.format_exc())
        return None


def missed_before(e, t):
    """-> how many of the things in a "missed" line may have been there at t (a time, or a bookmark's moment): those
    whose own moment (the line's "at") is before t.  A line without "at" counts them all when it began before t.
    Those with no moment of their own (the line's "any": dropped events, or events that could not be handled) count
    for every t before the line's end, and for a bookmark whose moment is not known (gate F1, 28 Nov)."""
    anyn = e.get("any") or 0
    if t is None:
        return anyn
    if anyn and e.get("to") is not None and t >= e["to"]:
        anyn = 0
    at = e.get("at")
    if at:
        return sum(n for a, n in at if a < t) + anyn
    rest = max(0, (e.get("count") or 0) - (e.get("any") or 0))
    return (rest if (e.get("frm") or 0) < t else 0) + anyn


def missed_after(e, t):
    """A "missed" line none of whose things may have been there at t: what was found gone in it was made after t,
    so going back to t has nothing to say about it.  A line that stays gets "mc", the number that may have been."""
    if e["op"] != "gap" or e.get("kind") != "missed":
        return False
    c = missed_before(e, t)
    if c:
        e["mc"] = c
    return not c


def mine(g, uid):
    return any((WHO.ids.get(w) or {}).get("uid") == uid for w in g["ws"])


def mark_write():
    """The bookmark's own line, once its held files have their pictures (handle_ctl, mark_finish)."""
    x = mod_drain()
    if S.modhot:
        mod_sweep(force=True)
    if PIC_OWED:
        pic_owed_sweep(at_mark=True)       # files changed inside their copy gap: the bookmark gets their bytes
    e = journal("mark", None, None, pic=mark_pics() or None)
    S.mod_clear = (x, e["n"])
    S.mark_n, S.mark_t = e["n"], e["t"]
    S.mkdone.clear()                       # torn for the bookmark before this one; for this one nothing is yet
    for hk, mk in list(S.mk.items()):
        if e["n"] > mk[1] and still_empty(hk):
            S.mk[hk] = (x, e["n"], mk[2], True)  # nothing written into it yet: its making begins after this
                                                 # bookmark, and it is known to have been empty at it
    for hk in list(S.wopen):
        if hk not in S.wdirty:
            S.wtime[hk] = (x, e["n"])
    for hk, mp in list(S.mkpic.items()):
        # A part-way picture of a file in the making that this bookmark found still as pictured is the file at
        # this bookmark: its diary number moves on, so a go-back to this bookmark puts it back.  One found
        # changed keeps its older number: a go-back to this bookmark names the file (settle1).  A stat each.
        if hk in S.mk and hk not in S.wopen and mp[1] < e["n"]:
            fs = next((f for f in S.fss if f.tag == hk[:1]), None)
            if fs is not None and as_pictured(fs, hk) is True:
                S.mkpic[hk] = (mp[0], e["n"])
    return {"ok": True, "mark": e["n"], "t": e["t"]}


def handle_ctl(kind, args):
    if kind == "flush":
        drain()
        return True
    if kind == "mark":
        t_mark = time.monotonic()
        drain(bounded=True)
        fold_close(force=True)                 # moves not written one by one so far: the diary says so before this bookmark
        if S.mkq:
            making_recheck(force=True)
        # Files a program is holding open: the ones written since their picture get the next picture now, so the
        # bookmark has their bytes.  One that is too big to copy here, or is written again while this runs, stays
        # marked as written before the bookmark, and a go-back to it says so instead of guessing.
        open_check()
        if S.wdirty:
            open_sweep(force=True)
        # Asked for by sk mark (args True): a held file too big to copy here is copied in a thread of its own, and
        # the bookmark is written when that is in (mark_finish), so opens and sk status are never held by it.  A
        # go-back's own bookmark (args None) does not wait: as before.
        if args and args[0] is True and S.wdirty and mark_copy_start():
            r = MARK_DEFER                     # the events thread is free again here; mark_finish writes the line
        elif args and args[0] is True and S.wdirty:
            r = mark_finish()
        else:
            r = mark_write()
        dt = round(time.monotonic() - t_mark, 3)   # how long this bookmark held the events thread (a go-back's own
        S.stats["mark_secs_last"] = dt             # "now" bookmark comes this same way; a deferred one: up to the defer)
        S.stats["mark_secs_max"] = max(S.stats.get("mark_secs_max", 0), dt)
        return r
    if kind == "undo":
        req, cred = args
        dry = req["cmd"] == "back" and req.get("dry") is True
        of = req.pop("_gb_of", None)
        if dry and of is not None and not any(x.get("t") == of for x in S.gb_stopped):
            # sk status's preview of a stopped go-back (gb_left), queued here behind the go-back that has since
            # finished it: not run (a real PC, 6 Dec: the probe's sk status ran it right after the 99,267-place finish)
            req.pop("_scan", None)
            return {"ok": False, "gone": True, "say": "that go-back has finished since"}
        # How things are right now, bookmarked before anything is touched: a go-back to THIS bookmark takes
        # this go-back back, the files it clears away included (decided on review row R41).  A dry run (the
        # preview) writes nothing, the bookmark included.
        n_press = S.seq             # the diary's last line before this request wrote any (its bookmark included)
        breath_reset()
        bm = None if dry else handle_ctl("mark", None)["mark"]
        drain(bounded=True)
        if not dry and settle_open():
            drain(bounded=True)
        fold_close(force=True)
        gb = None if dry else gb_begin(req, cred, bm)
        _Breath.on = True
        try:
            rep = _undo_req(req, cred, dry, n_press, bm)
        except BaseException:
            if gb is not None:                 # it stopped on something unexpected, part way: named until typed again
                S.gb_live = None
                S.gb_stopped.append(gb)
            raise
        finally:
            _Breath.on = False
        if gb is not None:
            gb_end(gb, rep)
        elif dry:
            gb_said(req, cred, rep)
        return rep
    if kind == "expire":
        return expire_start(*args)
    return _handle_ctl2(kind, args)


def _undo_req(req, cred, dry, n_press, bm):
    """handle_ctl "undo", from the go-back's first pass on (the events thread breathes in it: breathe)."""
    scan = req.pop("_scan", None) if req["cmd"] == "back" else None
    if scan is None and req["cmd"] == "back" and (req.get("mark") is None or int(req["mark"]) <= S.seq):
        scan = scan_first(req, cred[0])    # (a request handed in without request(): the tests)
    if scan is not None:
        scan.tail()                        # what was written since the first pass (this go-back's bookmark too)
        if scan.unordered:
            log("go-back: the diary is not in number order; read whole as before")
            scan = None
    if scan is not None:
        sel, label, gids, dbt = scan.result()
    else:
        sel, label, gids, dbt = pick(req, cred[0])
    breathe()
    if sel is None:
        return {"ok": False, "say": label}
    # a package install still held dpkg's locks after the wait (pkg_back): everything goes back except
    # the package folders, and the reply says which were left alone and why
    # (set only by pkg_back, for root; request() drops one a client sent)
    lp = req.get("leave_pkg") if req["cmd"] == "back" and not dry and not req.get("only") else None
    sel_all, pkg_left = sel, []
    if isinstance(lp, dict):
        sel = [e for e in sel_all if not pkg_place(e)]
        pkg_left = [e for e in sel_all if pkg_place(e)]
    if scan is not None:
        oldest = scan.oldest if scan.oldest is not None else S.started
    else:
        oldest = min((e["t"] for e in iter_journal()), default=S.started)
    back = req["cmd"] == "back"
    rep = run_undo(sel, cred, label, gids, dbt,
                   swept=back and not req.get("only") and cred[0] != 0,
                   places=left_out_view(cred, req.get("only")) if back else None, before=bm, dry=dry, scan=scan)
    left_why = None
    if isinstance(lp, dict):
        row, left_why = pkg_left_row(pkg_left, lp)
        if row:
            rep.pop("nothing", None)       # "nothing has changed since then" would be wrong: these changed
            rep["left"] = list(rep.get("left") or []) + [row]
            rep["pkg_left"] = row["count"]
    if req["cmd"] == "back" and req.get("t") is not None and float(req["t"]) < min(oldest, S.started) - 1:
        rep.pop("nothing", None)
        if not S.ran_before and oldest >= S.started - 1:
            # the first run of the service, and its diary goes back to its start: nothing from before the start was
            # ever kept, and nothing kept was let go, so this is not a file that could not be put back.  Said as one
            # plain line, first among the closing lines (W59: a fresh install's first `sk back 2m` printed every file
            # back and then a red "Could not put back: (anything older)").  Any other time before the diary's start
            # (an earlier run's history let go, or a restart) stays the red row below.
            rep["left"] = [before_start_row(S.started)] + list(rep.get("left") or [])
        else:
            rep["ok"] = False
            rep.setdefault("not_restored", []).append({"path": "(anything older)", "why": "ScriptKitty does not remember that far back"})
    breathe()
    if back and req.get("cmd") == "back":
        promise_ctl(req, cred, sel_all, rep, dry, n_press, left_why, scan=scan)
    breathe(force=True)
    if time.monotonic() - _Breath.t0 >= 1.0:       # a long one only: a short go-back's log stays as it was
        log("%s: the events thread went at most %.2f s without reading events (%d breaths in %.1f s; the longest "
            "ended at %s)" % ("preview" if dry else "go-back", _Breath.gap, _Breath.n, time.monotonic() - _Breath.t0,
                              _Breath.where or "-"))
    if dry and (S.wopen or S.mk):
        # what is written into a file a program still holds open is written down only when the go-back runs
        # (settle_open, above): not walked here, and said
        rep.setdefault("unplanned", []).append({
            "what": "files open for writing", "why": "a program has files open for writing right now; what it "
            "wrote into them since they were opened is looked at only when the go-back runs"})
    return rep


def _handle_ctl2(kind, args):
    if kind == "expire_finish":
        return expire_finish(*args)
    if kind == "relieve":
        n = relieve(*args)
        if S.held:
            retry_held()
        return n
    if kind == "roomback":
        return room_back()
    if kind == "free":
        return free_kept(*args)
    if kind == "young":
        young_sweep()
        return True
    if kind == "swapfind":
        return swap_find(*args)
    if kind == "swapfree":
        return swap_free(*args)
    if kind == "nopic":
        # Files in use as a disk, read again: one switched on or mounted after the start had no row (2.14).
        new = set()
        for p in disks_in_files():
            try:
                if os.stat(p).st_dev in S.by_dev:
                    new.add(p)
            except OSError:
                pass
        if new != S.nopic:
            S.nopic = new
        S.swapnow = swaps_now()
        return True
    if kind == "snap":
        # Put off while a folder open is held for us or events are waiting (VM 115, 28 Nov: a save of 11.3 s on this
        # thread in the middle of a test's setup, no event handled, the gate let `rm -rf` through and 5,020 files
        # were lost).  The timer asks again in 5 s; a change log past 128 MB is written down anyway.
        # Put off at most SNAP_PUT_OFF_MAX seconds in a row (gate, 28 Nov: under steady load it could be put off
        # for ever, and a crash then loses everything since the last save); then it is written anyway, counted.
        try:
            behind = X.queued_bytes(NOTIFY_FD) > 0
        except OSError:
            behind = False
        now = time.monotonic()
        since = S.snap_put_off_since
        busy = bool(GATE or behind) and SLOG.size < (128 << 20)
        if busy and (since is None or now - since < SNAP_PUT_OFF_MAX):
            if since is None:
                S.snap_put_off_since = now
            S.stats["snaps_put_off"] += 1
            return False
        if busy:
            S.stats["snaps_forced"] += 1
            log("the save of what exists was put off for %.0f s: written now, with a folder open held or events "
                "waiting" % (now - since))
        S.snap_put_off_since = None
        S.saving = True
        try:
            return save_state()
        finally:
            S.saving = False
            # An open that came in during the save is still waiting for events behind it, and the save is not time
            # with nothing done: the no-progress clock starts again here (VM 115, 28 Nov: saves of 12 and 16 s under
            # load, then the first look after counted all of it and let every waiting open through at once).
            S.done_mono = time.monotonic()
    if kind == "mounts":
        S.gate_on = False
        SLOG.resnap = True
        try:
            return sync_mounts()
        finally:
            S.gate_on = True
    if kind == "unchoose":                      # a disk that was asked for and is not mounted now: forget the asking
        CFG["disks"].pop(args[0], None)
        save_settings()
        return {"ok": True, "mnt": args[0],
                "say": "%s is not mounted now. ScriptKitty will not keep it when it comes back." % args[0]}
    if kind == "watch":
        mnt = args[0]
        before = CFG["disks"].get(mnt)
        CFG["disks"][mnt] = "watch"
        S.gate_on = False
        SLOG.resnap = True
        try:
            sync_mounts()
        finally:
            S.gate_on = True
        if not any(f.mnt == mnt for f in S.fss):
            if before is None:
                CFG["disks"].pop(mnt, None)
            else:
                CFG["disks"][mnt] = before
            sync_mounts()
            return {"ok": False, "say": "ScriptKitty could not start keeping %s. Its log says why: "
                                        "journalctl -u scriptkitty -n 20" % mnt}
        if disk_default(mnt)[0]:
            CFG["disks"].pop(mnt, None)         # a disk that is watched anyway: no asking to remember
        save_settings()
        return {"ok": True, "mnt": mnt, "unwatch_cmd": "sudo sk letgo " + shlex.quote(mnt),
                "say": "Now keeping %s. While it is kept, umount answers \"target is busy\": ScriptKitty holds "
                       "the disk. Before you unmount it or take it out: sudo sk letgo %s" % (mnt, shlex.quote(mnt))}
    if kind == "unwatch":
        mnt, late = args[0], args[1]
        fs = next((f for f in S.fss if f.mnt == mnt), None)
        if fs is None or fs.idx == 0:
            return {"ok": False, "say": "ScriptKitty is not keeping a disk at %s." % mnt}
        S.gate_on = False
        SLOG.resnap = True
        try:
            drain()
            r = let_go_disk(fs, "sk letgo")
            # remembered, so that it is not picked up again a moment later or at the next start
            if disk_default(mnt)[0]:
                CFG["disks"][mnt] = "leave"
            else:
                CFG["disks"].pop(mnt, None)
            save_settings()
            sync_mounts()
        finally:
            S.gate_on = True
        cmd = "sudo sk keep " + shlex.quote(mnt)
        if r["held"] or r["covered"]:
            return {"ok": False, "mnt": mnt, "held": r["held"], "watch_cmd": cmd,
                    "say": "ScriptKitty stopped keeping %s but could not close everything it has open on it, so "
                           "umount may still answer \"target is busy\". Restarting ScriptKitty lets go of all of "
                           "it: sudo systemctl restart scriptkitty" % mnt}
        return {"ok": True, "mnt": mnt, "seconds": r["seconds"], "watch_cmd": cmd, "late": late,
                "say": "ScriptKitty has let go of %s and is not keeping it any more. It can be unmounted or taken "
                       "out the usual way. Nothing that changes on it from now on can be undone.%s To include it "
                       "again, also after it was taken out and put back: %s" % (mnt, " Changes were still coming in on it; the last of them were not written "
                                           "down." if late else "", cmd)}
    if kind == "protect":
        path = args[0]
        CFG["protect"].append(path)
        if path in CFG["exclude"]:
            CFG["exclude"].remove(path)
        build_policy()
        save_settings()
        S.gate_on = False
        SLOG.resnap = True
        try:
            rescan(path)
        finally:
            S.gate_on = True
        return {"ok": True, "say": "Now keeping %s." % path}
    if kind == "forget":
        path = args[0]
        CFG["exclude"].append(path)
        if path in CFG["protect"]:
            CFG["protect"].remove(path)
        build_policy()
        save_settings()
        for hk, d in list(S.dirs.items()):
            p = dir_path(hk)
            if p and (p == path or p.startswith(path.rstrip("/") + "/")):
                d[2] = False
        SLOG.resnap = True
        return {"ok": True, "say": "No longer keeping %s. What was already kept stays until it gets old." % path}
    if kind == "emit":
        e = dict(args[0])
        return journal(e.pop("op", "adapter"), e.pop("path", None), None, t=e.pop("t", None), **e)["n"]
    return None


def rescan(path):
    st = os.stat(path)
    fs = S.by_dev.get(st.st_dev)
    if fs is None or not stat.S_ISDIR(st.st_mode):
        return
    # make sure the chain of folders down to it is known, then walk it
    parts, cur, hk = [], fs.mnt, fs.tag + X.handle_of(path=fs.mnt)
    for comp in os.path.relpath(path, fs.mnt).split("/"):
        if comp in (".", ""):
            continue
        nxt = os.path.join(cur, comp)
        nh = fs.tag + X.handle_of(path=nxt)
        if nh not in S.dirs:
            S.dirs[nh] = [hk, comp, policy(nxt), os.stat(nxt).st_mtime_ns]
            S.names[(hk, comp)] = nh
            S.files[nh] = meta_of(os.stat(nxt))
        else:
            S.dirs[nh][2] = policy(nxt) or S.dirs[nh][2]
        cur, hk = nxt, nh
    S.dirs[hk][2] = True
    S.pcache.clear()
    scan_dir(fs, path, hk)
    reflag(hk)


def stop_clean():
    """Asked to stop: finish what is queued, write down how far we got, and go."""
    try:
        drain()
        fold_close(force=True)
        save_state(wait=True)        # what exists now: the next start compares against it
        os.fsync(S.jfd)                  # the diary first: the alive file never leads it
        os.pwrite(S.alive_fd, ("%.3f      " % time.time()).encode(), 0)
        os.fsync(S.alive_fd)
    except Exception:
        pass
    lcap_stop()                      # the system's own lease wait back (its leases are given up as we go)
    os._exit(0)


def notify_loop():
    n = 0
    EVT_TID[0] = threading.get_ident()
    while True:
        _Breath.at = time.monotonic()
        if S.stopping:
            stop_clean()
        now = time.time()
        with S.qlock:
            if X.queued_bytes(NOTIFY_FD) == 0:
                S.idle_at = now
                qsample(S.read_total, now)     # nothing waiting: whatever comes next was queued after now
        S.mod_tok, S.mod_tok_at = min(MOD_BURST, S.mod_tok + max(0.0, now - S.mod_tok_at) * MOD_RATE), now
        due = now - S.mod_at >= MOD_EVERY or S.mod_tok >= 1.0
        # Since when is a file being written?  The events carry no time, so: note when none was waiting, and when
        # the first one arrives while we sit waiting for it, note that moment.  Events that piled up while we were
        # busy are only known to be newer than the last time none was waiting.
        if S.mod_first is None:
            if X.queued_bytes(MOD_FD) > 0:
                S.mod_first = S.mod_clear
            else:
                S.mod_clear = (now, S.seq)
        watch = due or S.mod_first is None
        wait = 0.25 if due and not S.modhot else MOD_EVERY if due else \
            max(0.005, min(MOD_EVERY - (now - S.mod_at), (1.0 - S.mod_tok) / MOD_RATE))
        r = X.readable([NOTIFY_FD, ctl_r, MOD_FD] if watch else [NOTIFY_FD, ctl_r], wait)
        if watch and S.mod_first is None:
            if MOD_FD in r:
                S.mod_first = (time.time() - WAKE, S.seq)
            else:
                S.mod_clear = (time.time() - WAKE, S.seq)      # still none waiting when the wait ended
        if not due and MOD_FD in r:
            r.remove(MOD_FD)                   # noted; read with the rest when the next read is due
        if NOTIFY_FD in r:
            try:
                pump()
            except Exception:
                log("event loop error:", traceback.format_exc())
            n += 1
        else:
            release_gate()
            if S.folds or S.churny or S.fold_dirs:
                fold_close()
            if SLOG.buf:
                SLOG.flush()
        if MOD_FD in r or S.modhot:
            try:
                if MOD_FD in r:
                    while X.queued_bytes(NOTIFY_FD) > 0:      # names first: a new file's "made" comes before its content
                        pump()
                    S.mod_tok = max(0.0, S.mod_tok - 1.0)
                    pump_mod()
                if S.modhot:
                    mod_sweep()
            except Exception:
                log("event loop error:", traceback.format_exc())
        if S.wdirty and now - S.wsweep_at >= MOD_QUIET:
            try:
                open_sweep()
            except Exception:
                log("event loop error:", traceback.format_exc())
        if S.mkq and now >= S.mkq_at:
            try:
                making_recheck()
            except Exception:
                log("event loop error:", traceback.format_exc())
        if S.markp is not None and mark_ready():
            mark_finish_reply()
        if ctl_r in r and (NOTIFY_FD not in r or n >= 40):
            n = 0
            os.read(ctl_r, 4096)
            while True:
                try:
                    kind, args, ev, box = CTL.get_nowait()
                except queue.Empty:
                    break
                if S.markp is not None and kind in ("mark", "undo", "expire", "expire_finish", "free", "relieve",
                                                    "snap"):
                    S.ctl_hold.append((kind, args, ev, box))   # after the waiting bookmark (mark_finish_reply)
                    continue
                S.busy = True
                c0 = time.monotonic()
                try:
                    res = handle_ctl(kind, args)
                    if res is MARK_DEFER:
                        S.markp["reply"] = (ev, box, c0)   # answered by mark_finish_reply once its copies are in
                        ev = None
                    else:
                        box["r"] = res
                except Exception:
                    log("request error:", traceback.format_exc())
                    box["r"] = {"ok": False, "say": "That did not work. The details are in the service log (journalctl -u scriptkitty)."}
                finally:
                    S.busy = False
                    slow_ctl(kind, time.monotonic() - c0)
                    release_gate()
                if ev:
                    ev.set()
                if kind in ("undo", "expire_finish", "free", "relieve", "snap"):
                    trim_heap()


# ------------------------------------------------------------------ who did it
AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CODEX_HOME", "CURSOR_AGENT", "CURSOR_TRACE_ID",
                 "AIDER_MODEL", "OPENCODE", "GEMINI_CLI", "COPILOT_AGENT", "CLINE_ACTIVE", "WINDSURF", "AGENT")


class ProcTable:
    """Every recorded change carries who made it: the process, its parents, its session. Kernel process events
    (fork/exec/exit) keep this current, so a short-lived `rm` is still known after it has gone."""

    def __init__(self):
        self.by_pid, self.ids = {}, {}
        self.written = set()
        self.lock = threading.Lock()
        self.fd = None
        self.me = {"id": SELF_ID, "pid": SELF, "comm": "scriptkitty", "sid": 0, "pgid": 0, "uid": 0, "argv": ["sk", "undo"]}
        self.ids[SELF_ID] = self.me

    def load(self, fs):
        try:
            with open(fs.root + "/procs.jsonl") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        self.ids[r["id"]] = r
                        self.written.add(r["id"])
                    except (ValueError, KeyError):
                        pass
        except OSError:
            pass
        self.fd = os.open("procs.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600, dir_fd=fs.sfd)

    def snap(self, pid):
        try:
            with open("/proc/%d/stat" % pid, "rb") as f:
                s = f.read().decode("utf-8", "replace")
            rp = s.rindex(")")
            comm = s[s.index("(") + 1:rp]
            f_ = s[rp + 2:].split()
            ppid, pgid, sid, tty, start = int(f_[1]), int(f_[2]), int(f_[3]), int(f_[4]), int(f_[19])
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                argv = [a.decode("utf-8", "replace")[:200] for a in f.read(4096).split(b"\0") if a]
            rec = {"id": "%d:%d" % (pid, start), "pid": pid, "comm": comm, "argv": argv[:24], "ppid": ppid, "pgid": pgid,
                   "sid": sid, "tty": tty, "t": round(time.time(), 3)}
            try:
                rec["uid"] = os.stat("/proc/%d" % pid).st_uid
                with open("/proc/%d/cgroup" % pid) as f:
                    rec["cgroup"] = f.read().strip().split("::")[-1][:200]
                with open("/proc/%d/environ" % pid, "rb") as f:
                    names = {kv.split(b"=", 1)[0].decode("ascii", "replace") for kv in f.read(65536).split(b"\0") if b"=" in kv}
                marks = sorted(n for n in names if n in AGENT_MARKERS or n.startswith(("CLAUDE_", "CODEX_", "CURSOR_")))
                if marks:
                    rec["agent_markers"] = marks[:8]       # names only, never values
            except OSError:
                pass
            return rec
        except (OSError, ValueError, IndexError):
            return None

    def get(self, pid):
        if pid == SELF:
            return self.me
        with self.lock:
            rec = self.by_pid.get(pid)
        if rec is None or not rec.get("argv"):
            fresh = self.snap(pid)
            if fresh:
                if rec and rec.get("par") and not fresh.get("par"):
                    fresh["par"] = rec["par"]
                rec = fresh
                with self.lock:
                    self.by_pid[pid] = rec
        if rec is None:
            rec = {"id": "%d:?" % pid, "pid": pid, "comm": None, "sid": None}
        if rec["id"] not in self.written:
            self.write(rec)
        return rec

    def write(self, rec):
        chain, seen, cur = [], set(), rec
        while cur and cur["id"] not in seen and len(chain) < 16:
            seen.add(cur["id"])
            chain.append(cur)
            pp = cur.get("ppid")
            if not pp or pp <= 1:
                break
            with self.lock:
                nxt = self.by_pid.get(pp)
            if nxt is None:
                nxt = self.snap(pp)
                if nxt:
                    with self.lock:
                        self.by_pid[pp] = nxt
            if nxt:
                cur["par"] = nxt["id"]
            cur = nxt
        out = []
        for c in chain:
            self.ids[c["id"]] = c
            if c["id"] not in self.written:
                self.written.add(c["id"])
                out.append(json.dumps(c, separators=(",", ":")))
        if out and self.fd is not None:
            os.write(self.fd, ("\n".join(out) + "\n").encode())

    def loop(self):
        try:
            s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 11)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
            s.bind((os.getpid(), 1))
            s.send(struct.pack("=IHHII", 16 + 20 + 4, 3, 0, 0, os.getpid()) + struct.pack("=IIIIHH", 1, 1, 0, 0, 4, 0)
                   + struct.pack("=I", 1))
        except OSError as e:
            log("process events unavailable; who-did-it falls back to reading /proc late:", e)
            return
        while True:
            try:
                data = s.recv(65536)
            except OSError:
                continue
            off = 0
            while off + 16 <= len(data):
                ln = struct.unpack_from("=I", data, off)[0]
                if ln < 16:
                    break
                body = data[off + 16 + 20: off + ln]
                off += (ln + 3) & ~3
                if len(body) < 24:
                    continue
                what = struct.unpack_from("=I", body, 0)[0]
                try:
                    if what == 1:      # fork
                        ppid, ptgid, cpid, ctgid = struct.unpack_from("=IIII", body, 16)
                        if cpid == ctgid:
                            with self.lock:
                                par = self.by_pid.get(ptgid)
                                if par:
                                    self.by_pid[ctgid] = {**par, "id": "%d:f%d" % (ctgid, int(time.time() * 1000)), "pid": ctgid,
                                                          "ppid": ptgid, "argv": None, "par": par["id"]}
                    elif what == 2:    # exec
                        pid, tgid = struct.unpack_from("=II", body, 16)
                        rec = self.snap(tgid)
                        if rec:
                            with self.lock:
                                old = self.by_pid.get(tgid)
                                if old and old.get("par"):
                                    rec["par"] = old["par"]
                                self.by_pid[tgid] = rec
                    elif what == 0x80000000:   # exit
                        pid, tgid = struct.unpack_from("=II", body, 16)
                        if pid == tgid:
                            with self.lock:
                                r = self.by_pid.get(tgid)
                                if r:
                                    r["exit"] = time.time()
                                if len(self.by_pid) > 20000:
                                    now = time.time()
                                    for k in [k for k, v in self.by_pid.items() if v.get("exit") and now - v["exit"] > 600]:
                                        self.by_pid.pop(k, None)
                except Exception:
                    pass


# ------------------------------------------------------------------ the package manager during a go-back
# A dpkg that started partway through a whole-disk go-back read a half-put-back /var/lib/dpkg/status and wrote one of
# 790 bytes (VM 119, round 10 run 4; tests/agent/real/real-runs/linux-dpkg-20261123/FACTS.md).  Decided 23 Nov 2026
# (a build call): a root, whole-disk go-back takes dpkg's own two locks, lock-frontend then lock, for the
# whole go-back, so no dpkg or apt starts in the middle of it.  One already running is waited for up to
# pkg_wait_seconds (60), and said; past that, everything goes back except the package folders, and the reply says which
# were left alone and why.  A go-back of one folder, or as an ordinary user, is not touched.  This only orders the
# restore: nothing the agent does is refused here.
#
# The lock kind: an open-file-description lock (F_OFD_SETLK).  It conflicts with the fcntl record locks dpkg and apt
# take, exactly as theirs conflict with each other, and unlike a plain record lock it is NOT dropped when this process
# closes some other descriptor of the same file.  This service opens and closes files all day (the events it reads
# hand it descriptors of whatever was opened), so a plain fcntl lock here could be let go behind its back the first
# time dpkg merely tried the lock file.  Where the kernel or this Python has no OFD locks, lockf is used instead.
PKG_LOCKS = ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock")
PKG_DIRS = ("/var/lib/dpkg", "/var/lib/apt")
PKG_LEFT_WHY = ("a package install was still running, and putting the package list back while it writes can break "
                "it; run the same go-back again when it has finished to put these back too")


def pkg_here():
    """Is this a computer with dpkg's database (Debian, Ubuntu and the like)?"""
    return os.path.isdir(os.path.dirname(PKG_LOCKS[0]))


def pkg_place(e):
    """Does this diary line touch the package folders (its place, or where it was moved to)?"""
    for p in (e.get("path"), e.get("to")):
        if isinstance(p, str) and any(p == d or p.startswith(d + "/") for d in PKG_DIRS):
            return True
    return False


class PkgLocks:
    OFD = struct.calcsize("P") == 8 and hasattr(fcntl, "F_OFD_SETLK")

    def __init__(self):
        self.fds = []

    @staticmethod
    def _fl(kind):
        return struct.pack("hhqqi4x", kind, 0, 0, 0, 0)     # struct flock: whole file, from the start

    def _try(self, fd):
        try:
            if self.OFD:
                fcntl.fcntl(fd, fcntl.F_OFD_SETLK, self._fl(fcntl.F_WRLCK))
            else:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES):
                return False
            raise

    @staticmethod
    def holder(fd):
        """-> 'dpkg -i /x.deb, program number 1105', or None when the holder cannot be named."""
        try:
            r = fcntl.fcntl(fd, fcntl.F_OFD_GETLK if PkgLocks.OFD else fcntl.F_GETLK, PkgLocks._fl(fcntl.F_WRLCK))
            kind, _, _, _, pid = struct.unpack("hhqqi4x", r)
        except OSError:
            return None
        if kind == fcntl.F_UNLCK or pid <= 0:
            return None
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
        except OSError:
            argv = []
        if argv:
            argv[0] = os.path.basename(argv[0])
            if argv[0].startswith("python") and len(argv) > 1:
                argv = argv[1:]
                argv[0] = os.path.basename(argv[0])
        what = " ".join(argv)
        if len(what) > 80:
            what = what[:77] + "..."
        return ("%s, program number %d" % (what, pid)) if what else "program number %d" % pid

    @staticmethod
    def better_holder(who, w):
        """Keep the holder's name: a program that is exiting still holds its locks for a moment after its command
        line is gone, and is then seen only as 'program number N'.  That must not replace the name already seen for
        the same program.  -> the holder to keep."""
        if not w:
            return who
        if who and w.startswith("program number ") and who.endswith(", " + w):
            return who
        return w

    def take(self, bound, note=None):
        """Both locks, in dpkg's order, waiting up to `bound` seconds in all.  -> (taken, holder, seconds waited).
        Not taken: nothing is held on return."""
        t0 = time.monotonic()
        said, who = False, None
        for path in PKG_LOCKS:
            try:
                fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o640)
            except OSError as e:
                log("package lock: could not open", path, e)
                continue
            while True:
                try:
                    ok = self._try(fd)
                except OSError as e:
                    log("package lock: could not take", path, e)
                    os.close(fd)
                    break
                if ok:
                    self.fds.append(fd)
                    break
                who = self.better_holder(who, self.holder(fd))
                if not said:
                    said = True
                    if note:
                        note("A package install is running%s; going back as soon as it finishes."
                             % ((" (%s)" % who) if who else ""))
                if time.monotonic() - t0 >= bound:
                    os.close(fd)
                    self.drop()
                    return False, who, time.monotonic() - t0
                time.sleep(0.1)
        return True, (who if said else None), (time.monotonic() - t0) if said else 0.0

    def drop(self):
        for fd in self.fds:
            try:
                os.close(fd)                   # the lock goes with the last descriptor of its open file
            except OSError:
                pass
        self.fds = []


def pkg_left_row(left, lp):
    """The closing line for the package folders left out of a go-back -> (row or None, {place: why})."""
    things, names = {}, []
    for e in left:
        key = e.get("path") or ("#%d" % e["n"])
        if key not in things:
            things[key] = e
            names.append(key)
    n = len(things)
    if not n:
        return None, {}
    who = lp.get("who")
    secs = int(round(float(lp.get("bound") or CFG["pkg_wait_seconds"])))
    s = ("1 change to the package list was left alone" if n == 1 else
         "%d changes to the package list were left alone" % n)
    s += (" (/var/lib/dpkg, /var/lib/apt): a package install%s was still running after %d s, and putting the package "
          "list back while it writes can break it. Until it is put back, the package list may not match the files "
          "that were put back. Run the same go-back again when it has finished to put these back too: "
          % ((" (%s)" % who) if who else "", secs))
    s += ", ".join(names[:5])
    if n > 5:
        s += ", and %d more" % (n - 5)
    s += "."
    why = "left alone: " + PKG_LEFT_WHY
    return ({"kind": "packages", "count": n, "names": names[:50], "say": s, "holder": who},
            {p: why for p in names if not p.startswith("#")})


def pkg_back(req, uid, gids, note=None):
    """A root, whole-disk go-back with dpkg's locks held for its whole length (see above)."""
    lk = PkgLocks()
    bound = float(CFG.get("pkg_wait_seconds") or 0)
    taken, who, waited = lk.take(bound, note)
    try:
        if not taken:
            if note:
                note("The package install is still running after %d s; going back over everything except the "
                     "package list (/var/lib/dpkg, /var/lib/apt)." % int(round(bound)))
            req = dict(req, leave_pkg={"who": who, "bound": bound})
        rep = ctl("undo", req, (uid, gids), timeout=3600, **({"note": note} if note else {}))
    finally:
        lk.drop()
    if isinstance(rep, dict):
        rep["pkg_lock"] = "held" if taken else "busy"
        if taken and waited:
            rep["pkg_waited"] = round(waited, 1)
            rep["left"] = list(rep.get("left") or []) + [{
                "kind": "packages_waited", "count": 0, "names": [], "holder": who,
                "say": "A package install was running%s; this go-back waited %s for it to finish before it began."
                       % ((" (%s)" % who) if who else "", "%.0f s" % waited if waited >= 1 else "under a second")}]
    return rep


# ------------------------------------------------------------------ the socket the `sk` command talks to
ROOT_ONLY = {"keep_set", "release", "protect", "forget", "expire", "free", "watch", "unwatch", "ext"}
SUDO_SAY = ("Only the computer's administrator can do that (try it with sudo). This is on purpose: "
            "an AI helper running as you cannot empty or shrink what ScriptKitty keeps.")


def serve():
    try:
        os.unlink(SOCK_PATH)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK_PATH)
    os.chmod(SOCK_PATH, 0o666)
    srv.listen(32)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve_one, args=(c,), daemon=True).start()


def groups_of(pid, gid):
    g = {gid}
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith("Groups:"):
                    g.update(int(x) for x in line.split()[1:])
                    break
    except (OSError, ValueError):
        pass
    return g


# A request is one line, read with a cap, a time limit and a cap on how many one user may have open at once (red-team
# R2, 26 Nov: an ordinary user sent bytes with no line ending, the service read them without a cap, 338 MB later its
# main loop starved and its own watchdog killed it, and a wreck made in the seconds it was down was not kept).  The
# longest real request is a go-back carrying its preview's promise (PROMISE_MAX).
REQ_MAX = 4 << 20
REQ_SECS = 30.0
CONN_PER_UID = 8
CONN_MAX = 64
_CONNS = collections.Counter()
_CONNS_LOCK = threading.Lock()


class _TooLong(Exception):
    pass


def read_request(c, limit=None, secs=None):
    """-> the request's line (bytes, without its line ending; b"" when the caller closed at once).  _TooLong past
    `limit` bytes (REQ_MAX); socket.timeout when the whole line has not come in `secs` seconds (REQ_SECS)."""
    limit = REQ_MAX if limit is None else limit
    buf, end = bytearray(), time.monotonic() + (REQ_SECS if secs is None else secs)
    while True:
        i = buf.find(b"\n")
        if i >= 0:
            return bytes(buf[:i])
        if len(buf) > limit:
            raise _TooLong()
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout()
        c.settimeout(left)
        d = c.recv(65536)
        if not d:
            return bytes(buf)
        buf += d


def serve_one(c):
    uid = q = None
    try:
        pid, uid, gid = struct.unpack("3i", c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        with _CONNS_LOCK:
            busy = uid != 0 and (_CONNS[uid] >= CONN_PER_UID or sum(_CONNS.values()) >= CONN_MAX)
            if not busy:
                _CONNS[uid] += 1
        if busy:
            uid = None
            r = {"ok": False, "busy": True, "say": "ScriptKitty is already answering as many requests from you as it takes "
                                                   "at once (%d). Try again when they are done." % CONN_PER_UID}
            raise _Answered(r)
        try:
            line = read_request(c)
        except _TooLong:
            raise _Answered({"ok": False, "say": "That request is too long (more than %d MB), so ScriptKitty did not read "
                                                 "it." % (REQ_MAX >> 20)})
        except (socket.timeout, TimeoutError):
            raise _Answered({"ok": False, "say": "That request did not arrive whole within %d seconds, so ScriptKitty "
                                                 "did not read it." % REQ_SECS})
        c.settimeout(None)
        q = json.loads(line or b"{}")

        def note(text):
            # an interim line, before the reply, only to a client that asked for them (sk sends "notes": true; an
            # older sk, or the window, reads only the first line and never asks)
            try:
                c.sendall(json.dumps({"note": text}).encode() + b"\n")
            except OSError:
                pass
        if isinstance(q, dict) and q.get("notes") is True:
            r = request(q, uid, groups_of(pid, gid), note)
        else:
            r = request(q, uid, groups_of(pid, gid))
    except _Answered as a:
        r = a.r
    except Exception:
        log("socket error:", traceback.format_exc())
        r = {"ok": False, "say": "That did not work. The details are in the service log (journalctl -u scriptkitty)."}
    finally:
        if uid is not None:
            with _CONNS_LOCK:
                _CONNS[uid] -= 1
                if _CONNS[uid] <= 0:
                    del _CONNS[uid]
    try:
        c.settimeout(REQ_SECS)
        c.sendall(json.dumps(r).encode() + b"\n")
    except OSError:
        pass
    finally:
        c.close()
    if isinstance(q, dict) and q.get("cmd") in HEAVY_CMDS:
        trim_heap()


class _Answered(Exception):
    def __init__(self, r):
        self.r = r


def not_kept_view():
    """Every place whose contents are not kept, with the reason in words and a kind a program can test:
    "asked" (somebody asked to keep it and it cannot be kept), "volume" (a btrfs subvolume inside a watched
    disk), "rule" (left out by default or by a setting), "disk" (a disk that cannot be watched: FAT, a network
    disk), "unwatched" (a disk that could be watched and is not: it can be taken away, or somebody said so; its
    "cmd" is the command that starts watching it), "boot" (the computer's own start-up partition), "memory" (the system's own memory disks: /tmp,
    /dev/shm, /run), "device" (a file in use as a disk).  Returns (not kept, kept because asked)."""
    nk, prot = [], []
    for p in CFG["protect"]:                     # set by hand in the settings file: say so when it cannot be kept
        why = cannot_keep(p) if os.path.isdir(p) else None
        if why:
            nk.append({"path": p, "kind": "asked", "why": "you asked to keep this, but " + why})
        else:
            prot.append(p)
    nk += [{"path": p, "kind": "volume", "why": FOREIGN_NOW} for p in sorted(S.foreign) if os.path.isdir(p)]
    nk += [dict(x, kind=x.get("kind") or "disk") for x in S.other]
    nk += [{"path": p, "kind": "rule", "why": why}
           for p, (keep, why) in sorted(S.rules, key=lambda kv: (kv[0].count("/"), kv[0]))
           if not keep and os.path.lexists(p) and not p.endswith("/.scriptkitty")]
    def dev_why(p):
        fs = max((f for f in S.fss if p == f.mnt or p.startswith(f.mnt.rstrip("/") + "/")),
                 key=lambda f: len(f.mnt), default=None)
        if fs is not None and fs.cow:
            # no second name is made on such a disk (section 2.14), and a file in use as a disk cannot be kept by
            # a clone: one of a mounted image is never current, a swap file cannot be cloned at all
            return ("in use as a disk: not kept (not even against deletion: on this disk big files are kept by "
                    "sharing blocks, which cannot be done with a file in use as a disk); what is on it is kept where "
                    "it is mounted")
        if p in S.swapnow:
            return ("swap space: not kept, not even against deletion (the system will not let a second name of a "
                    "swap file in use be deleted, so ScriptKitty makes none)")
        return "in use as a disk: kept against deletion only; what is on it is kept where it is mounted"

    def held(p):                               # only where second names are still made (not btrfs, not xfs)
        fs = max((f for f in S.fss if p == f.mnt or p.startswith(f.mnt.rstrip("/") + "/")),
                 key=lambda f: len(f.mnt), default=None)
        return not (fs is not None and fs.cow) and p not in S.swapnow
    gone = swap_gone() if (S.swapf or S.nopic) else {}

    def before(p):
        g = gone.get(p)
        if not g or g[1] == "zeros":
            return ""
        when = time.strftime("%H:%M on %d %b", time.localtime(g[0]))
        if g[1] == "data":
            return ". This file became swap space at %s: what it held before is not kept" % when
        return (". The copy of what it held before it became swap space was let go at %s; it read as zeros as far "
                "as ScriptKitty looked" % when)
    nk += [{"path": p, "kind": "device", "held": held(p), "why": dev_why(p) + before(p)} for p in sorted(S.nopic)]
    for hk, p in sorted(S.swapf.items(), key=lambda kv: kv[1] or ""):
        if not p or not os.path.lexists(p):
            p = live_path(hk)
        if p and p not in S.nopic:
            nk.append({"path": p, "kind": "device", "held": False,
                       "why": "it carries a swap header (swap space): not kept, not even against deletion; a kept "
                              "copy would share its blocks, and the system refuses a swap file whose blocks are "
                              "shared" + before(p)})
    return nk, prot


def before_start_row(started, now=None):
    """The closing line of a go-back to a time before the service's first start: "ScriptKitty started 1 min ago, so
    nothing from before then was kept." (W59).  `kind` "before_start" is what a client tests; `say` is the line, so a
    client that does not know the kind prints it with the other closing lines."""
    age = max(0.0, (now or time.time()) - float(started))
    if age < 60:
        ago = "%d s ago" % int(age)
    elif age < 3600:
        ago = "%d min ago" % int(age // 60)
    elif age < 86400:
        ago = "%d h ago" % int(age // 3600)
    else:
        d = int(age // 86400)
        ago = "%d %s ago" % (d, "day" if d == 1 else "days")
    return {"kind": "before_start", "started": round(float(started), 3),
            "say": "ScriptKitty started %s, so nothing from before then was kept." % ago}


def left_out_view(cred, only=None):
    """What a go-back says, every time, about the places nothing is ever kept in: it cannot know what changed
    there, and "put nothing back" after a delete in one of them must not read as "nothing was wrecked" (the
    ruling on review row R23).  Names only where this caller could list the folder; the rest are counted."""
    seen, names, more = {}, [], 0
    pre = (only.rstrip("/") + "/") if only else None
    # a whole disk that is not watched is named first, so that the cut after 16 names never drops it
    for x in sorted(not_kept_view()[0], key=lambda x: x.get("kind") != "unwatched"):
        p = x["path"]
        if x.get("kind") == "device" and x.get("held", True):
            continue                           # held against deletion, and what is on it is kept where it is mounted
        if pre and not ((p + "/").startswith(pre) or pre.startswith(p.rstrip("/") + "/")):
            continue                           # a go-back of one folder: only places inside it, or that it lies in
        if x.get("kind") in PUBLIC_KINDS or can_list(cred, os.path.dirname(p), seen):
            names.append(p)
        else:
            more += 1
    if not names and not more:
        return None
    say = "Not looked at, because nothing in these places is ever kept"
    if names:
        say += ": " + ", ".join(names[:16])
        rest = len(names) - 16 + more
        if rest > 0:
            say += ", and %d more" % rest
    else:
        say += " (%d, in folders you cannot open)" % more
    say += ". If something there was deleted or changed, it is not back (sk status says why each is left out)."
    return {"kind": "places", "count": len(names) + more, "names": names, "say": say}


_DB_SYNC = {"t": 0.0}


def db_lines_sync(is_root):
    """Write the database changes the database trash can holds into the diary (one line each), so that they are
    listed and numbered with the file lines.  -> True: read; False: could not be read; None: no database kept
    (or nothing to do right now).  Not while an undo runs (it holds the diary's door), and for an ordinary user
    at most every 30 seconds: their list names none of them."""
    try:
        if not adapters or not adapters.db_ready() or S.undoing:
            return None
        if not is_root and time.time() - _DB_SYNC["t"] < 30:
            return None
        _DB_SYNC["t"] = time.time()
        return adapters.db_sync(adapters.db_keys(read_journal()), emit)
    except Exception:
        log("database lines:", traceback.format_exc())
        return False


def db_lines_loop():
    """Every half minute: database changes become lines of the diary soon after they happen (a table that is dropped
    and made again later is worded by what is there NOW, so the sooner it is written, the truer its words)."""
    time.sleep(20)
    while True:
        try:
            db_lines_sync(True)
        except Exception:
            pass
        time.sleep(30)


def db_list(db_t, cred):
    """The database changes since a moment, for an ordinary user's go-back, each marked "mine": True (this
    person could have made it by hand), False (they could not have), None (cannot tell).  None for the whole
    list: it could not be read, which is never "nothing changed"."""
    try:
        if not adapters.db_ready():
            return []
        import pwd
        try:
            name = pwd.getpwuid(cred[0]).pw_name
        except KeyError:
            name = None
        return adapters.db_changes(db_t, adds=True, user=name)
    except Exception:
        return None


KIND_OF = {"systemd.unit": "service", "docker.container": "container", "docker.volume": "volume", "db.change": "database"}


def request(req, uid, gids, note=None):
    if req.get("_gentle") is True:             # the start's own preview of a stopped go-back (gb_left): not counted
        return _request(req, uid, gids, note)
    with Busy():
        return _request(req, uid, gids, note)


def _request(req, uid, gids, note=None):
    cmd = req.get("cmd")
    if (cmd in ROOT_ONLY or (cmd == "keep" and req.get("hours") is not None)) and uid != 0:
        return {"ok": False, "denied": True, "say": SUDO_SAY}
    if cmd == "back" and req.get("finish") is True:
        # `sudo sk back --finish` (W50, 28 Nov): a database go-back that was stopped half-way is finished only on
        # this word (or by the next go-back); the housekeeping only says that one waits
        if uid != 0:
            return {"ok": False, "denied": True, "say": SUDO_SAY}
        if not adapters or not adapters.db_ready():
            return {"ok": True, "nothing": True, "say": "No database is kept here, so no go-back of one is waiting."}
        return adapters.db_finish()
    if cmd == "ext":
        # The cloud engine (cloud.py, its own service) writes its lines here, so that sk list, sk undo and sk back
        # see cloud calls beside files.  Root only, and only lines of its own kinds.
        e = req.get("entry")
        if not isinstance(e, dict) or not str(e.get("kind") or "").startswith("cloud."):
            return {"ok": False, "say": "That is not a line this door takes."}
        e = {k: v for k, v in e.items() if k not in ("op", "n", "w")}
        e["op"] = "adapter"
        return {"ok": True, "n": ctl("emit", e)}
    if cmd == "lowhint":
        return {"ok": True, "low": low_hint(uid, gids)}
    if cmd == "status":
        per, oldest = kept_now() if S.fss and S.jfd >= 0 else ({}, None)
        nk, prot = not_kept_view()
        nk_hidden = 0
        if uid != 0:
            # through sk an ordinary user sees only what they could see by hand: the rest is counted
            seen_ = {}
            # (a row that names a mount is shown to everybody: the mount table already shows it to everybody, and a
            # disk that is not watched must never go uncounted)
            shown_ = [x for x in nk if x.get("kind") in PUBLIC_KINDS
                      or can_list((uid, gids), os.path.dirname(x["path"]), seen_)]
            nk_hidden, nk = len(nk) - len(shown_), shown_
            prot = [p for p in prot if can_list((uid, gids), os.path.dirname(p), seen_)]
        return {"ok": True, "watching": S.watching, "scanning": S.scanning, "since": S.started, "version": VERSION,
                "dry_back": True,    # `back` with `dry` plans the go-back and writes nothing (row 13): sk and the window may ask it
                "stopped_gobacks": stopped_view(uid),
                "filesystems": fs_view(per), "protected": prot, "not_kept": nk, "not_kept_hidden": nk_hidden,
                "disks_not_watched": [x["path"] for x in nk if x.get("kind") in ("unwatched", "disk")],
                "files": max(0, len(S.files) - len(S.dirs)), "folders": len(S.dirs),
                "second_names": len(S.tsig),
                "kept": {"bytes": sum(p["kept"] for p in per.values()), "things": sum(p["things"] for p in per.values()),
                         "standing_bytes": sum(v[0] for k, v in list(S.shadow.items()) if not S.all_fs[k[0]].cow)},
                "keep_hours": CFG["keep_hours"], "oldest": oldest, "held": public_held((uid, gids))[0],
                "held_hidden": public_held((uid, gids))[1], "refused": [], "gaps": S.gaps[-10:],
                "less_detail": less_view((uid, gids)),
                "missed_detail": missed_view((uid, gids)),
                "noroom": noroom_view((uid, gids)), "making": making_view((uid, gids)),
                "kept_again": again_view((uid, gids)),
                "thinned_files": thin_view((uid, gids)),
                "databases": adapters.db_space() if adapters and adapters.db_ready() else None,
                "db_keep_hours": adapters.db_keep_hours() if adapters else None,
                "low": low_view((uid, gids)) if S.fss else [],
                "backlog": {"events_bytes": X.queued_bytes(NOTIFY_FD) if NOTIFY_FD >= 0 else 0, "settling": busy(),
                            "opens_waiting": len(GATE) + len(S.held)},
                "unprotected": [u for u in list(S.unprot)[-200:]
                                if uid == 0 or can_list((uid, gids), os.path.dirname(u.get("path") or "/"))][-20:],
                "lease_wait": LCAP.view() if LCAP is not None else None,
                "stats": dict(S.stats, leases=len(LEASE))}
    if not S.watching and cmd != "wait":
        return {"ok": False, "say": "ScriptKitty is still taking its first look at your disks. Try again in a moment (sk wait)."}
    if adapters and cmd in ("wait", "mark", "undo", "back", "list", "show"):
        adapters.flush()                # a service stopped a moment ago is in the diary before we list, mark or undo
    if cmd == "list":
        since = req.get("since") or 0
        db_ok = db_lines_sync(uid == 0)             # database changes become lines of the diary first (None: no database kept)
        gs, db_hidden = list_view(uid, gids, since, bool(req.get("all")), int(req.get("limit") or 30))
        out_ = {"ok": True, "groups": gs}
        if db_hidden:
            out_["db_hidden"] = db_hidden
        if db_ok is False and uid == 0:
            out_["db_note"] = "The database changes could not be read just now, so none are listed. Try again in a moment."
        return out_
    if cmd == "show":
        g, u = one_group(req.get("id"))
        if g is None or (uid != 0 and not mine(g, uid) and not (u is not None and u.get("by") == uid)):
            return {"ok": False, "say": "There is nothing numbered %s in the list." % req.get("id")}
        keys = ("n", "t", "op", "path", "to", "size", "bs", "how", "why", "lost", "stale", "what", "kind", "key", "k",
                "xid", "db", "dk", "tables")
        seen_ = {}
        vis = [e for e in g["e"] if line_seen((uid, gids), e, seen_)]
        sm = summarize(g, (uid, gids))
        if u is not None and u.get("before"):
            sm["before_mark"] = u["before"]
        return {"ok": True, "summary": sm, "hidden": len(g["e"]) - len(vis),
                "entries": [{k: e[k] for k in keys if k in e} for e in vis[:int(req.get("limit") or 200)]]}
    if cmd == "wait":
        end = time.time() + float(req.get("timeout") or 30)
        while not S.watching and time.time() < end:
            time.sleep(0.1)
        if not S.watching:
            return {"ok": True, "caught_up": False}
        while time.time() < end:
            r = ctl("flush", timeout=max(0.1, end - time.time()))
            if r is True and busy() <= len(S.held) and X.queued_bytes(NOTIFY_FD) == 0 and X.queued_bytes(MOD_FD) == 0 \
                    and (not adapters or adapters.db_tend_idle()):
                return {"ok": True, "caught_up": True}
            time.sleep(0.02)
        return {"ok": True, "caught_up": False}
    if cmd == "mark":
        return ctl("mark", True)
    if cmd in ("undo", "back"):
        gentle = req.pop("_gentle", None) is True   # gb_left's preview for the start (gb_warm_run)
        req.pop("leave_pkg", None)              # only pkg_back sets it, never a client
        req.pop("_scan", None)                  # only the line below sets it, never a client
        if cmd == "back" and req.get("t") is None and req.get("mark") is None:
            return {"ok": False, "say": "Go back to when? For example: sk back 10m"}
        if cmd == "back":
            try:
                ok = req.get("mark") is None or int(req["mark"]) <= S.seq
            except (TypeError, ValueError):
                ok = False
            # the first pass through the diary, here on this request's thread (BackScan): the events thread only
            # reads what was written since
            sc = scan_first(req, uid, gentle) if ok else None
            if sc is not None:
                if req.get("dry") is True:      # a preview: its write-out here too, never on the events thread
                    sc.settle_here()
                req["_scan"] = sc
        if cmd == "back" and uid == 0 and not req.get("only") and req.get("dry") is not True and pkg_here():
            return pkg_back(req, uid, gids, note)
        return ctl("undo", req, (uid, gids), timeout=3600, **({"note": note} if note else {}))
    if cmd == "keep":
        if req.get("hours") is not None:
            h = float(req["hours"])
            if h <= 0:
                return {"ok": False, "say": "That is not a length of time ScriptKitty can keep things for."}
            CFG["keep_hours"] = h
            save_settings()
            ctl("expire", wait=False)
            if adapters:
                # the database trash can follows the keep time: a base copy that is due under the new one is
                # taken now, and `sk wait` waits for it (not at some moment in the next minute: row E4)
                adapters.db_tend_now()
        return {"ok": True, "keep_hours": CFG["keep_hours"],
                "db_keep_hours": adapters.db_keep_hours() if adapters else None}
    if cmd == "expire":
        return expire_wait()
    if cmd == "held":
        hl_, more_ = public_held((uid, gids))
        return {"ok": True, "held": hl_, "held_hidden": more_, "refused": [],     # (nothing is refused for room any more)
                "noroom": noroom_view((uid, gids)), "making": making_view((uid, gids)),
                "kept_again": again_view((uid, gids)), "thinned_files": thin_view((uid, gids))}
    if cmd == "release":
        try:
            h = S.held.get(int(req.get("id")))
        except (TypeError, ValueError):
            h = None
        if not h:
            return {"ok": False, "say": "Nothing with that number is being held."}
        h["go"] = True
        return {"ok": True, "say": "Let through: %s. It can no longer be undone." % h["path"], "path": h["path"]}
    if cmd == "dump":                           # the raw diary, for the administrator and for test scripts
        if uid != 0:
            return {"ok": False, "denied": True, "say": SUDO_SAY}
        lo = int(req.get("after") or 0)
        ents = [e for e in read_journal() if e["n"] > lo]
        for e in ents:
            if e["op"] == "adapter":            # container settings can hold passwords: never handed out
                e.pop("before", None)
                e.pop("after", None)
        return {"ok": True, "entries": ents[-int(req.get("limit") or 5000):]}
    if cmd == "space":
        per, oldest, big, more_ = kept_view((uid, gids))
        return {"ok": True, "filesystems": fs_view(per), "biggest": big, "biggest_hidden": more_,
                "keep_hours": CFG["keep_hours"], "oldest": oldest,
                "databases": adapters.db_space() if adapters and adapters.db_ready() else None,
                "db_keep_hours": adapters.db_keep_hours() if adapters else None}
    if cmd == "free":
        p = os.path.normpath(req.get("path") or "")
        if req.get("disk"):
            # a whole disk, oldest first, on root's word: sk free --disk shows the cost (dry) before --yes does it
            if not any(f.mnt == p for f in S.fss):
                return {"ok": False, "say": "%s is not a disk ScriptKitty keeps (sk status lists them)." % p}
            lim = req.get("limit")
            lim = int(lim) if isinstance(lim, (int, float)) and not isinstance(lim, bool) and lim > 0 else None
            return ctl("free", p, True, lim, bool(req.get("dry")), timeout=600)
        if not p.startswith("/") or p == "/":
            return {"ok": False, "say": "Which file or folder? For example: sudo sk free /home/you/big-file"}
        return ctl("free", p, timeout=600)
    if cmd in ("watch", "unwatch"):
        p = os.path.normpath(req.get("path") or "")
        if not p.startswith("/"):
            return {"ok": False, "say": "Which disk? Give the folder it is mounted at, for example: sudo sk %s /mnt/disk" % ("keep" if cmd == "watch" else "letgo")}
        fs = next((f for f in S.fss if f.mnt == p), None)
        if cmd == "watch":
            if fs is not None:
                return {"ok": True, "mnt": p, "already": True, "say": "ScriptKitty is already keeping %s." % p}
            why = cannot_watch(p)
            if why:
                return {"ok": False, "say": "ScriptKitty cannot keep that: %s." % why}
            return ctl("watch", p, timeout=3600)
        if fs is None:
            if CFG["disks"].get(p) == "watch" and mount_row(p) is None:
                return ctl("unchoose", p)
            return {"ok": False, "say": "ScriptKitty is not keeping a disk at %s. sk status lists the disks it keeps." % p}
        if fs.idx == 0:
            return {"ok": False, "say": "%s is the disk the system runs from. It cannot be unmounted while the computer "
                                        "runs, and ScriptKitty does not let go of it. To stop ScriptKitty altogether: "
                                        "sudo systemctl stop scriptkitty" % p}
        late = not caught_up(30.0)
        return ctl("unwatch", p, late, timeout=300)
    if cmd in ("protect", "forget"):
        p = os.path.normpath(req.get("path") or "")
        if not p.startswith("/") or not os.path.isdir(p):
            return {"ok": False, "say": "%s is not a folder." % (req.get("path") or "That")}
        if cmd == "protect":
            why = cannot_keep(p)
            if why:
                return {"ok": False, "say": "ScriptKitty cannot keep %s: %s. Nothing in it is kept, and no setting "
                                            "was changed." % (p, why)}
        return ctl(cmd, p)
    return {"ok": False, "say": "ScriptKitty does not know that request."}


# ------------------------------------------------------------------ timers, watchdog, start
def flush_loop():
    """Every 2 s, if anything was written down: the diary and the stores reach the disk, so a power cut
    loses at most the last few seconds. One more small write after things go quiet records how far we got."""
    last, trailing = -1, False
    while True:
        time.sleep(2.0)
        try:
            if not S.watching:
                continue
            # How far we have certainly got, read BEFORE the line count: every event read before idle_at was handled,
            # and its lines counted in S.seq, before idle_at was set, so the write-out below covers them, and the
            # alive file is written only after it.  (It was written before the write-out, and every second by
            # timer_loop: after a power cut it could lead the diary, and the next start took lost changes for none.)
            t0 = S.idle_at
            if S.seq != last:
                last = S.seq
                # The stores first (packs, pictures), then the diary: a line made durable must not point at bytes
                # that are not (power-cut gate, 3 Dec: fsync'd change lines pointed past their pack's end).
                ws = [(fs, getattr(fs, "pack_w", 0)) for fs in list(S.fss)]   # read before the syncfs starts
                for fs, _w in ws:
                    X.syncfs(fs.sfd)
                for fs, w in ws:
                    packs_written(fs, w)        # so diary_flush's packs_sync has nothing left to fdatasync
                diary_flush()                   # through a dup and JGEN: expire may swap the diary meanwhile
                if S.alive_fd >= 0 and t0:
                    os.pwrite(S.alive_fd, ("%.3f      " % t0).encode(), 0)
                S.stats["flushes"] += 1
                trailing = True
            elif S.alive_fd >= 0 and t0:
                # nothing written down since the last write-out, which already covers t0
                os.pwrite(S.alive_fd, ("%.3f      " % t0).encode(), 0)
                if trailing:
                    os.fsync(S.alive_fd)
                trailing = False
        except Exception:
            log("flush error:", traceback.format_exc())


def timer_loop():
    n = 0
    while True:
        time.sleep(0.2)
        n += 1
        try:
            release_gate()
            if n % 3 == 0 and S.young and S.watching:
                ctl("young", wait=False)
            if n % 5 == 0 and S.held:
                retry_held()
            if n % 25 == 6 and S.watching and (S.noroom is None or S.noroom or S.owed or PIC_OWED):
                ctl("roomback", wait=False)     # where room came back, keeping begins again
            if n % 25 == 12 and S.watching:
                ctl("nopic", wait=False)
            if n % 300 == 150 and S.watching:
                for fs in S.fss:
                    fs.spare_fill()
            if n % 25 == 0 and S.watching:
                for fs in S.fss:
                    need = max([X.need_bytes(h["_"][4]) for h in list(S.held.values()) if h["_"][2] is fs and not fs.cow] or [0])
                    if fs.free() < fs.floor + need and time.monotonic() >= fs.dry_until:
                        ctl("relieve", fs, need, wait=False)
            if KEEP_STATE and S.watching and n % 25 == 0 and (
                    (SLOG.on and (SLOG.resnap or SLOG.size > (32 << 20) or time.time() - SLOG.at > 3600))
                    or (not SLOG.on and n % 3000 == 0)):
                ctl("snap", wait=False)         # hourly, when the change log has grown, or after it had to be dropped
            if S.watching and n % max(25, int(min(300.0, float(CFG["keep_hours"]) * 3600 / 8) * 5)) == 0:
                ctl("expire", wait=False)       # every 5 minutes, sooner when the keep time is short
        except Exception:
            log("timer error:", traceback.format_exc())


def mount_watch():
    try:
        f = open("/proc/self/mountinfo")
        p = select.poll()
        p.register(f, select.POLLERR | select.POLLPRI)
    except OSError:
        return
    while True:
        try:
            if p.poll(60000) and S.watching:
                time.sleep(0.3)
                ctl("mounts", wait=False)
        except Exception:
            time.sleep(5)


FRIENDS = set()


def start_watchdog():
    """Two tiny processes OUTSIDE the service. One opens a folder on every watched disk twice a second; the
    other kills the service if those opens stop coming back. When the service dies the kernel lets every
    waiting open through, and systemd starts it again. No thread inside can do this job (see DESIGN)."""
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    r, w = os.pipe()
    me = os.getpid()
    k = os.fork()
    if k == 0:
        try:
            X.die_with_parent()
            os.close(w)
            if os.getppid() != me:
                os._exit(0)
            while True:
                rl = X.readable([r], WD_SECONDS)
                if not rl:
                    sys.stderr.write("scriptkitty watchdog: the service stopped answering; restarting it\n")
                    os.kill(me, signal.SIGKILL)
                    os._exit(0)
                if not os.read(r, 4096):
                    os._exit(0)
        finally:
            os._exit(0)
    p = os.fork()
    if p == 0:
        try:
            X.die_with_parent()
            os.close(r)
            if os.getppid() != me:
                os._exit(0)
            while True:
                try:
                    with open(RUN_DIR + "/probe") as f:
                        paths = [x for x in f.read().split("\n") if x]
                except OSError:
                    paths = []
                for path in paths:
                    try:
                        os.close(os.open(path, os.O_RDONLY | os.O_DIRECTORY))   # waits here if the service is stuck
                    except OSError:
                        pass
                os.write(w, b".")
                time.sleep(0.5)
        finally:
            os._exit(0)
    os.close(r)
    os.close(w)
    FRIENDS.update((k, p))


def wipe():
    """Forget everything this computer's ScriptKitty kept, on every disk. Run only while the service is stopped
    (sk-reset does that).  Only a store that carries this computer's mark is removed (and the system disk's own,
    which nobody else can have made).  Any other .scriptkitty folder is somebody else's undo history, come in on a
    disk from another computer: left alone, and named."""
    try:
        X.LeaseCap(log=log).start()  # a lease wait a run that did not stop left raised: the system's own back
    except Exception:
        pass
    left, seen = [], set()
    for mnt, typ, root, rw in list_mounts():
        sp = os.path.join(mnt, ".scriptkitty")
        try:
            n = 0
            while our_cover(sp) and n < 8:
                X.umount(sp)
                n += 1
            m = store_mark(sp)
            if m is None:
                continue
            key = (os.stat(sp).st_dev, os.stat(sp).st_ino)
            if key in seen:
                continue                       # the same disk shown at a second folder
            seen.add(key)
            if mnt == "/" or m == my_mark():
                shutil.rmtree(sp, ignore_errors=True)
                if os.path.lexists(sp):
                    left.append((sp, "it could not be removed"))
            elif m:
                left.append((sp, "another computer's ScriptKitty made it, and the copies in it are that computer's"))
            else:
                left.append((sp, "it does not carry this computer's mark"))
        except OSError:
            pass
    shutil.rmtree("/var/lib/scriptkitty/adapters", ignore_errors=True)
    shutil.rmtree(RUN_DIR, ignore_errors=True)
    try:
        os.unlink(STOPPED_UNWATCH)
    except OSError:
        pass
    for sp, why in left:
        print("Left alone: %s (%s)" % (sp, why))
    if left:
        print("Everything else ScriptKitty kept on this computer is gone.")
    else:
        print("Everything ScriptKitty kept is gone.")


def emit(entry):
    """For the adapters: one more line in the diary."""
    return ctl("emit", entry)


def main():
    global S, WHO, PERM_FD, NOTIFY_FD, MOD_FD
    if os.geteuid() != 0:
        sys.exit("ScriptKitty's service has to be started by the administrator (root).")
    if "--wipe" in sys.argv:
        return wipe()
    os.environ["TZ"] = "UTC"
    time.tzset()
    time.gmtime()
    global LEASE_SFD
    signal.signal(signal.SIGIO, signal.SIG_IGN)       # a broken lease would otherwise kill us
    try:
        # Blocked in every thread (they all start after this) and read through a descriptor by the lease thread.
        signal.pthread_sigmask(signal.SIG_BLOCK, {LEASE_SIG})
        LEASE_SFD = X.signal_fd([LEASE_SIG])
        r, w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    except Exception as e:
        LEASE_SFD = -1
        sys.stderr.write("scriptkitty: standing leases are off (%r)\n" % (e,))
    signal.signal(signal.SIGTERM, lambda *a: (setattr(S, "stopping", True) if S is not None and S.watching
                                              else (lcap_stop(), os._exit(0))))
    signal.signal(signal.SIGINT, lambda *a: (lcap_stop(), os._exit(0)))
    sys.setswitchinterval(0.0005)
    mem_phase("begun")
    load_conf()
    global LCAP
    try:
        LCAP = X.LeaseCap(ceiling=CFG["lease_wait_max_seconds"], fixed=CFG["lease_wait_seconds"], log=log)
        LCAP.start()                 # logs the system's own value; puts back a raise a crash left behind
    except Exception as e:
        LCAP = None
        log("lease wait: left as the system has it (%r)" % (e,))
    S = State()
    WHO = ProcTable()
    start_watchdog()                                  # before any thread and before the kernel hook exists
    PERM_FD = X.fanotify_init(X.FAN_CLASS_CONTENT | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_UNLIMITED_MARKS)
    NOTIFY_FD = X.fanotify_init(X.FAN_CLASS_NOTIF | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_UNLIMITED_MARKS
                                | X.FAN_REPORT_DFID_NAME_TARGET)
    MOD_FD = X.fanotify_init(X.FAN_CLASS_NOTIF | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_UNLIMITED_MARKS
                             | X.FAN_REPORT_DFID_NAME_TARGET)
    build_policy()
    mem_phase("rules built")
    threading.Thread(target=perm_loop, daemon=True, name="perm").start()
    threading.Thread(target=qwatch_loop, daemon=True, name="qwatch").start()
    threading.Thread(target=WHO.loop, daemon=True, name="procs").start()
    threading.Thread(target=serve, daemon=True, name="socket").start()
    threading.Thread(target=timer_loop, daemon=True, name="timer").start()
    threading.Thread(target=flush_loop, daemon=True, name="flush").start()
    if LEASE_SFD >= 0:
        LEASE_WAKE[0], LEASE_WAKE[1] = r, w           # set only now: the watchdog's processes hold neither end
        threading.Thread(target=lease_loop, daemon=True, name="lease").start()
    if ADAPTER_ERR:
        log("helpers for Docker and services did not load:", ADAPTER_ERR)
    sync_mounts()
    mem_phase("disks taken up")
    S.gb_warm = bool(S.gb_stopped)              # gb_load ran in sync_mounts: sk says the list is coming, at once
    if not S.fss:
        log("no disk of a kind ScriptKitty can watch was found")
        lcap_stop()
        sys.exit(1)
    drain()
    S.scanning = False
    mem_phase("startup walk done")
    if S.gap_from is not None:
        # We were off for a while.  When we remember what existed (the state file), compare and write down what
        # happened in that time with the copies we already held as the way back.  Without it: name what changed
        # (the files' own stamps say so), so a later undo can name those paths instead of doubting everything.
        remembered, wrote = S.oldstate is not None, None
        if remembered:
            try:
                wrote = gap_pass()
            except Exception:
                log("could not work out what happened while not running:", traceback.format_exc())
                for fs in S.fss:
                    fs.old = None
                S.oldstate = S.old_done = None
                S.gapclamp, S.nofloor = None, False
        paths = S.gap_paths
        exact = (wrote is not None) if remembered else len(paths) <= 5000
        S.gaps.append([round(S.gap_from, 2), round(S.started, 2)])
        journal("gap", None, None, frm=round(S.gap_from, 2), to=round(S.started, 2), exact=exact,
                count=wrote if remembered else len(paths), known=remembered and wrote is not None)
        if exact:
            for path, uid in paths:
                journal("unprotected", path, None, why="it changed while ScriptKitty was not running", uid=uid, gap=True)
        log("was not running from %.1f to %.1f; %s" % (S.gap_from, S.started,
            "wrote down %d things that happened in that time" % wrote if wrote is not None
            else "%d things changed in that time" % len(paths)))
        S.gap_from, S.gap_paths = None, []
        mem_phase("time not running written down")
    for fs in S.fss:
        fs.old = None
    S.oldstate = None
    # The startup walk built the name maps (millions of objects on a big disk) and they live as long as we do.
    # Left to the cyclic collector, each full pass walks all of them while holding the global lock: measured as a
    # pause on the events thread during a go-back's big copy, long enough for the watchdog.  One collect now drops
    # what the walk and the remembered state left behind; freeze moves the rest out of the collector's sight.
    # Disks taken up later (mount_watch) are not frozen; their objects are collected as usual.
    t0 = time.time()
    gc.collect()
    gc.freeze()
    log("startup objects set aside from the collector: %d (%.1f s)" % (gc.get_freeze_count(), time.time() - t0))
    try:
        X.libc.malloc_trim(0)                   # restart-peak F4: what the walk and the old state freed goes back now
    except (AttributeError, OSError):
        pass
    mem_phase("old state let go")
    if adapters:
        try:
            adapters.KEEP_HOURS = lambda: CFG["keep_hours"]
            adapters.DB_HOLD_MAX_MB = lambda: CFG.get("db_hold_max_mb")
            adapters.start(emit, log, wait=10.0)   # their first look at Docker and systemd comes before "watching"
            threading.Thread(target=db_lines_loop, name="dblines", daemon=True).start()
        except Exception:
            log("helpers for Docker and services did not start:", traceback.format_exc())
    mem_phase("helpers started")
    S.gate_on = True
    S.watching = True
    journal("start", None, None, disks=[fs.mnt for fs in S.fss], version=VERSION)
    if save_state(wait=True):
        log("wrote down what exists (%d names, %.1f MB, %d ms)"
            % (len(S.names), S.stats["state_bytes"] / 1e6, S.stats["state_ms"]))
    TRIM_AT[0] = 0.0
    trim_heap()                                 # and what the first write-down's marshal buffer held
    mem_phase("what exists written down")
    log("caught up; watching", ", ".join(fs.mnt for fs in S.fss))
    if S.gb_warm:
        threading.Thread(target=gb_warm_run, daemon=True, name="gbleft").start()
    threading.Thread(target=grow_rebuild, daemon=True, name="growcount").start()
    threading.Thread(target=mount_watch, daemon=True, name="mounts").start()
    threading.Thread(target=DIDX.loop, daemon=True, name="diaryidx").start()   # never on the events thread
    notify_loop()


if __name__ == "__main__":
    main()
