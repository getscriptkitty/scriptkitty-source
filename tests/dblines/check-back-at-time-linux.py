#!/usr/bin/env python3
"""Linux engine: `sk back @T` puts back every change made after T, whatever the size, when T is read in the same breath as
the change (row l1, 22 Nov).  Cause measured on a real VM: the diary stamped a change with the file's own time, which the
kernel reads from its coarse clock (a tick, 4 ms, behind), so the line was older than a T taken just before the change.
The old header of the file this one was cut from follows.

Linux engine: a put-back never says "back" when what it wrote is not the copy it chose (a rule since 16 Nov).
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (Undoer.change / delete / symlink / attr, name_gone, run_undo,
the diary).  STAND-IN: the disk (a tiny FS object over a temp folder: store, ids from name_to_handle_at, no fanotify,
no mounts) and, for the "wrote different bytes" case, X.copy_file (really copies, then flips one byte, which is
what a bad disk or a racing writer does after our write).
Checks printed: putback_verifies_linux (change, restored file, link, attr), overwrite_then_delete_gives_original_linux,
each with its control (the rule cut out: ok comes back true while the bytes are wrong).
NOT covered: a real btrfs clone going wrong, a real fanotify miss (the real runs are the VM exams)."""
import json, os, sys, tempfile, time, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
W = tempfile.mkdtemp(prefix="pbl.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.makedirs(MNT + "/home")


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)
    packs = {}


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000
S = daemon.S


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
UID = os.getuid()
CRED = (UID, [os.getgid()])
GOOD = os.urandom(6000)           # the version to put back (above 4 KB: a kept file, not a pack record)
JUNK = os.urandom(6000)           # what an agent wrote over it: same size, other bytes
REAL_COPY = X.copy_file
NEXT = [100]


def corrupting_copy(src, dst, size, punch=False):
    REAL_COPY(src, dst, size, punch=punch) if punch else REAL_COPY(src, dst, size)
    b = os.pread(dst, 1, size // 2)
    os.pwrite(dst, bytes([(b[0] + 1) % 256]), size // 2)


def hx_of(path):
    return X.handle_of(path=path).hex()


def keep(name, data, kind="o"):
    """Put a kept copy in the store; returns its object name."""
    oid = "%s%d" % (name.replace(".", ""), NEXT[0])
    NEXT[0] += 1
    obj = "%s:%s" % (kind, oid)
    d = {"o": "obj", "s": "shd", "c": "cur"}[kind]
    with open("%s/.sk/%s/%s/%s" % (MNT, d, oid[-2:], oid), "wb") as f:
        f.write(data)
    return obj


def run(entries, **kw):
    return daemon.run_undo(entries, CRED, "test", **kw)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def said(rep, name):
    return [x for x in rep["not_restored"] if os.path.basename(x["path"]) == name]



# =============================================================== the diary time of a change, against a clock read just before it
# STAND-IN: the kernel's coarse clock.  A real ext4 on the Pi may stamp finely; the real VM stamped 0.4 to 5.3 ms early in
# 24 of 24 deletes (HZ=250).  Here the stat the service reads says: changed LAG seconds before the real moment.
LAG = 0.005                                    # the real VM's worst stamp was 5.3 ms early (idle and under load alike)
ev_t = getattr(daemon, "ev_t", daemon.ev_change)    # (a tree from before the fix has only ev_change: the control runs on it)
daemon.SLOG.buf = None if not hasattr(daemon.SLOG, "buf") else daemon.SLOG.buf
real_tracker_stat = daemon.tracker_stat
real_folder_changed = daemon.folder_changed
real_dir_seen = daemon.dir_seen
daemon.dir_seen = lambda fs, D: None


class Lagged:
    """A stat whose changed-time is the coarse clock: LAG behind the moment this is read (the unlink was just done)."""
    def __init__(self, st):
        for k in ("st_nlink", "st_mode", "st_uid", "st_gid", "st_size", "st_mtime_ns", "st_ino", "st_dev"):
            setattr(self, k, getattr(st, k))
        self.st_mtime = st.st_mtime
        self.st_ctime = time.time() - LAG
        self.st_ctime_ns = int(self.st_ctime * 1e9)


daemon.tracker_stat = lambda fs, hx: (lambda s: Lagged(s) if s is not None else None)(real_tracker_stat(fs, hx))
daemon.folder_changed = lambda fs, D: time.time() - LAG


def delete_at(tag, big, gap):
    """A file made, left, then T read, gap seconds, the unlink, and the service handling the removal at once.
    -> (T, the diary line)."""
    p = "%s/home/%s.bin" % (MNT, tag)
    data = os.urandom(6000)
    with open(p, "wb") as f:
        f.write(data)
    os.utime(p, ns=(int((time.time() - 3600) * 1e9),) * 2)
    st0 = os.stat(p)
    hx = hx_of(p)
    hk = FS.tag + bytes.fromhex(hx)
    S.files[hk] = (0o100644, UID, os.getgid())
    if big:
        os.link(p, "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx))             # the second name a big file is held by
        S.tsig[hk] = (st0.st_size, st0.st_mtime_ns)
    else:
        S.small[hk] = (keep(tag + ".bin", data), st0.st_size, st0.st_mtime_ns)    # a small file's copy in the pack
    D = FS.tag + X.handle_of(path=MNT + "/home")
    S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]
    S.names[(D, tag + ".bin")] = hk
    T = time.time()
    if gap:
        time.sleep(gap)
    os.unlink(p)
    n0 = len(read_j())
    daemon.name_gone(FS, D, tag + ".bin", hk, None)
    line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
    return T, line, p


def selected(T, line):
    sel, label, gids, dbt = daemon.pick({"cmd": "back", "t": T}, UID)
    return any(e["n"] == line["n"] for e in sel)


for big in (False, True):
    kind = "a big file (held by a second name)" if big else "a small file (copy in the pack)"
    for gap, how in ((0.0, "T read in the same breath"), (0.004, "T read 4 ms before")):
        T, line, p = delete_at("del%d_%d" % (big, int(gap * 1000)), big, gap)
        check("back_at_time_linux: %s, %s: the delete line is later than T and `sk back @T` takes it" % (kind, how),
              line["t"] > T and selected(T, line), "line.t - T = %+.2f ms, taken=%s" % ((line["t"] - T) * 1000, selected(T, line)))
    # the other direction: a delete made well before T is not taken (nothing before it)
    T0, line0, p0 = delete_at("old%d" % big, big, 0.0)
    time.sleep(0.05)
    T1 = time.time()
    check("back_at_time_linux: %s, T read 50 ms AFTER the delete: not taken (nothing before it)" % kind,
          line0["t"] <= T1 and not selected(T1, line0), "T - line.t = %+.2f ms, taken=%s" % ((T1 - line0["t"]) * 1000, selected(T1, line0)))

# an overwrite in place: the line's time is the file's modified-time through ev_t (the same coarse clock)
st = os.stat(MNT + "/home")
class MT:                                                 # a file written LAG ago by the coarse clock
    def __init__(self):
        self.st_mtime = self.st_ctime = time.time() - LAG
T = time.time() - 0.0005
m = MT()
check("back_at_time_linux: an overwrite stamped by the coarse clock is later than a T read just before it",
      ev_t(m) > T, "ev_t - T = %+.2f ms" % ((ev_t(m) - T) * 1000))
m.st_mtime = m.st_ctime = time.time() - 0.2
check("back_at_time_linux: an overwrite made 200 ms before T is still older than T",
      ev_t(m) < time.time(), "T - ev_t = %+.1f ms" % ((time.time() - ev_t(m)) * 1000))

daemon.tracker_stat, daemon.folder_changed, daemon.dir_seen = real_tracker_stat, real_folder_changed, real_dir_seen
shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
