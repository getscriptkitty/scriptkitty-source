#!/usr/bin/env python3
"""Linux engine: a big log appended every 2 s, with a bookmark every 20 s, costs about one copy of it in the store, and
every bookmark is quick and can be gone back to.
Why: the real-PC burn of 3 Dec (a 477 MB transcript copied whole at each append) came back wherever the standing
picture could not be grown: after a restart (the grow counts were in memory only), once a grow line's copy was let go
(the count then said more names than the picture had), and where a capped change took the picture and left nothing
standing, so the next copy was a whole one.  Now: the counts are found again from the diary at start (grow_rebuild),
brought down to the names the picture still has (grow_links_ok), and a capped change leaves the picture standing
(stand_picture) for the bookmark to copy only the new tail onto (stand_catch_up, from pic_owed_sweep).
Runs on the Pi, no VM, no root.  Size: SK_ROW_MB (default 200) for the log.  Wants about 2.5 times that free in the
temp folder.  REAL: skd/daemon.py (make_shadow, grow_picture, grow_links_ok, stand_picture, stand_catch_up,
pic_owed_sweep, take_shadow, grow_rebuild, pic_capped, journal, run_undo).  STAND-IN: the disk, as
tests/dblines/check-grow-only-linux.py; the clock of the copy cap (daemon._now) runs 2 s per append, so 5 minutes of
appends take seconds; PIC_BIG is 8 MiB here as in the pair row; the change lines are written the way heavy() writes
them (grow, else stand, else take and copy whole).  Checks printed: sweep_*, each with a control that can fail.
NOT covered: a real fanotify open (heavy, _settle), a real restart of the service (the counts are cleared and
grow_rebuild is called as main() calls it), a real expire (copies of grow lines are unlinked as drop_obj does)."""
import errno, hashlib, inspect, json, os, shutil, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


MB = int(os.environ.get("SK_ROW_MB") or 200)
T = time.time()
W = tempfile.mkdtemp(prefix="growsweep.")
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
    root = MNT + "/.sk"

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
daemon.S.all_fs = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000
S = daemon.S
CLOCK = [1000.0]
daemon._now = lambda: CLOCK[0]
daemon.PIC_BIG = 8 << 20
daemon.PIC_LAST.clear()
daemon.PIC_OWED.clear()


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
daemon.live_path = lambda hk: PATHS.get(hk)
# opening by handle fails as a user (open_by_handle_at): open the path instead, as check-copy-coalesce-linux.py
daemon.oread = lambda fs, hk: (os.open(PATHS[hk], os.O_RDONLY) if hk in PATHS and os.path.exists(PATHS[hk]) else None)
X.open_handle = lambda mfd, h, fl: os.open(PATHS[FS.tag + h], fl)
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CRED = (UID, [os.getgid()])
PATHS = {}


def sha_file(path, n=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        left = n
        while left is None or left > 0:
            b = f.read(8 << 20 if left is None else min(8 << 20, left))
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def store_bytes():
    seen, n = set(), 0
    for d in ("obj", "shd"):
        for root, _ds, fs_ in os.walk(MNT + "/.sk/" + d):
            for f in fs_:
                st = os.stat(os.path.join(root, f))
                if st.st_ino not in seen:
                    seen.add(st.st_ino)
                    n += st.st_blocks * 512
    return n


def start(tag, nbytes):
    p = "%s/home/%s.log" % (MNT, tag)
    with open(p, "wb") as f:
        left = nbytes
        while left:
            k = min(left, 8 << 20)
            f.write(os.urandom(k))
            left -= k
    os.utime(p, ns=(int((T - 7200) * 1e9),) * 2)
    fd = os.open(p, os.O_RDONLY)
    hk = FS.tag + X.handle_of(path=p)
    st = os.fstat(fd)
    S.files[hk] = (0o100644, UID, os.getgid())
    PATHS[hk] = p
    daemon.make_shadow(FS, hk, fd, st, path=p)
    return p, fd, hk


STAMP = [0]


def append(p, data):
    with open(p, "ab") as f:
        f.write(data)
    STAMP[0] += 1
    os.utime(p, ns=(int((T - 3600 + STAMP[0]) * 1e9),) * 2)


def write_in(p, off, data):
    with open(p, "r+b") as f:
        f.seek(off)
        f.write(data)
    STAMP[0] += 1
    os.utime(p, ns=(int((T - 3600 + STAMP[0]) * 1e9),) * 2)


def change(p, fd, hk):
    """What heavy() does at the next open for writing: grow, else leave standing (capped), else take and copy whole.
    -> (line or None, how)."""
    st = os.fstat(fd)
    old = S.shadow.get(hk)
    if old is None:
        made = daemon.make_shadow(FS, hk, fd, st, path=p)      # capped: False, and the file is owed
        return None, "copied" if made else "capped"
    pn = S.pseq.get(hk)
    gp = daemon.grow_picture(FS, hk, fd, st, old)
    how = "grown"
    if gp is None:
        gp = daemon.stand_picture(FS, hk, st, old, p)
        how = "stood"
    if gp is not None:
        b, gx = gp[0], ({"gr": 1} if gp[1] else {"gr": 1, "gs": 1})
    else:
        b, gx, how = daemon.take_shadow(FS, hk), {}, "taken"
    e = daemon.journal("change", p, None, fs=MNT, h=hk[1:].hex(), before=b, bs=old[0], bm=old[1], size=st.st_size,
                       uid=UID, lost=(b is None), **({"pn": pn} if pn is not None and b is not None else {}), **gx)
    if how == "taken":
        made = daemon.make_shadow(FS, hk, fd, st, path=p)
        how = "taken+copied" if made else "taken+capped"
    return e, how


def mark():
    t0 = time.monotonic()
    if daemon.PIC_OWED:
        daemon.pic_owed_sweep(at_mark=True)
    e = daemon.journal("mark", None, None)
    dt = time.monotonic() - t0
    if hasattr(daemon, "owed_wait"):
        daemon.owed_wait(120.0)                  # a whole copy a bookmark owes a big file is made on its own thread
    return e, dt


def goback_preview(p, mark_n):
    """The preview of a go-back to bookmark mark_n: the sha it says the file ends with."""
    lines = [x for x in read_j() if x.get("op") == "change" and x.get("path") == p and x["n"] > mark_n]
    pv = daemon.run_undo(lines, CRED, "test", dry=True)
    rows = [x for x in pv.get("plan") or [] if x["path"] == p]
    return (rows[0].get("sha256") if len(rows) == 1 else None), lines, rows


def store_bytes_settled(tries=40):
    """store_bytes() once it stops moving: st_blocks lags the writes on some file systems (ZFS until its txg syncs),
    so sync and read again until two reads in a row agree.  -> (bytes, settled)."""
    last = None
    for _ in range(tries):
        os.sync()
        n = store_bytes()
        if n == last:
            return n, True
        last = n
        time.sleep(0.5)
    return last, False


# ---- 1. the big log: 200 MB, +16 KiB every 2 s, a bookmark every 20 s, for 5 minutes; a restart half-way
BASE = MB << 20
p, fd, hk = start("transcript", BASE)
cost0 = store_bytes()                    # printed only: on ZFS it can read near 0 here (st_blocks not yet synced)
hows, marks, slow = [], [], []
restarted = rebuilt = None
for i in range(150):
    CLOCK[0] += 2.0
    append(p, os.urandom(16 << 10))
    e, how = change(p, fd, hk)
    hows.append(how)
    if i == 74:
        # a restart: the counts are memory only; the picture and the diary stay
        names = os.stat(MNT + "/.sk/" + daemon.shd_name(hk[1:].hex())).st_nlink
        S.grow.clear()
        restarted = not daemon.grow_links_ok(hk, os.stat(MNT + "/.sk/" + daemon.shd_name(hk[1:].hex())))
        rebuilt = daemon.grow_rebuild(JPATH)
        regrown = S.grow.get(hk)
    if i % 10 == 9:
        e, dt = mark()
        marks.append((e["n"], sha_file(p), os.path.getsize(p)))
        slow.append(dt)
final = os.path.getsize(p)
cost, settled = store_bytes_settled()    # the whole store: the first copy and every grow line's
print("info cost0 (read right after the first copy)=%.1f MB settled=%s" % (cost0 / 1e6, settled))
check("sweep control: the settled store holds about the first whole copy (a lagging read would be far under)",
      cost >= 0.95 * BASE, "store=%.1f MB" % (cost / 1e6))
check("sweep: every append of the log is grown, before and after the restart",
      hows.count("grown") == 150, "how=%s" % {h: hows.count(h) for h in set(hows)})
check("sweep control: right after the restart the picture's names are more than its count (it would not grow)",
      restarted is True)
check("sweep: at start the counts are found again from the diary",
      rebuilt == 1 and regrown == names - 1, "rebuilt=%s count=%s names=%s" % (rebuilt, regrown, names))
check("sweep: the store grew by under 1.2 times the file over 5 minutes",
      cost < 1.2 * final, "store=%.1f MB file=%.1f MB" % (cost / 1e6, final / 1e6))
check("sweep: every bookmark took under 1 s", max(slow) < 1.0, "slowest=%.3f s of %d" % (max(slow), len(slow)))
middle = marks[1:-1]
bad = []
for n, sha, size in middle:
    got, lines, rows = goback_preview(p, n)
    if got != sha:
        bad.append((n, size, got and got[:12], sha[:12], len(lines)))
check("sweep: a go-back to each middle bookmark ends with the file as it was there (sha, each copy read to bs)",
      not bad and len(middle) == 13, "bad=%s" % bad[:3])
n5, sha5, size5 = middle[5]
lines5 = [x for x in read_j() if x.get("op") == "change" and x.get("path") == p and x["n"] > n5]
nogr = [dict(x) for x in lines5]
for x in nogr:
    x.pop("gr", None)
pv = daemon.run_undo(nogr, CRED, "test", dry=True)
rows = [x for x in pv.get("plan") or [] if x["path"] == p]
check("sweep control: the same lines read whole (no gr) do not give that bookmark's file",
      not (len(rows) == 1 and rows[0].get("sha256") == sha5))
rep = daemon.run_undo(lines5, CRED, "test")
check("sweep: back to the 6th middle bookmark for real: that file, byte for byte",
      rep["ok"] and os.path.getsize(p) == size5 and sha_file(p) == sha5,
      "ok=%s size=%d want=%d" % (rep["ok"], os.path.getsize(p), size5))
os.close(fd)

# ---- 2. a grow line's copy let go (expire): the count comes down to the names, and it grows again
p2, fd2, hk2 = start("expired", 2 << 20)
lines2 = []
for i in range(3):
    append(p2, os.urandom(4096))
    lines2.append(change(p2, fd2, hk2)[0])
for x in lines2[:2]:
    os.unlink(MNT + "/.sk/" + daemon.obj_path(x["before"]))
append(p2, os.urandom(4096))
e, how = change(p2, fd2, hk2)
check("sweep: two grow copies let go, then an append: grown, the count brought down to the names",
      how == "grown" and S.grow.get(hk2) == 2 and S.stats.get("grow_resynced", 0) >= 1,
      "how=%s count=%s" % (how, S.grow.get(hk2)))
os.link(MNT + "/.sk/" + daemon.shd_name(hk2[1:].hex()), MNT + "/.sk/tmp/other")
append(p2, os.urandom(4096))
e, how = change(p2, fd2, hk2)
check("sweep control: a name that is not one of its own lines: not grown (the count never goes up by itself)",
      how != "grown", "how=%s" % how)
os.close(fd2)

# ---- 3. a capped change that cannot be grown: the picture stays standing, the bookmark copies the tail only
p3, fd3, hk3 = start("stood", 16 << 20)       # its whole copy was just made: capped for PIC_GAP
append(p3, os.urandom(4096))
real_tail = daemon._copy_tail


def tail_then_write(src, pfd, frm, to):
    real_tail(src, pfd, frm, to)
    append(p3, b"late")                        # written while its tail was copied: not grown


daemon._copy_tail = tail_then_write
v0 = sha_file(MNT + "/.sk/" + daemon.shd_name(hk3[1:].hex()))
ino0 = os.stat(MNT + "/.sk/" + daemon.shd_name(hk3[1:].hex())).st_ino
e3, how = change(p3, fd3, hk3)
daemon._copy_tail = real_tail
named = [x for x in read_j() if x.get("path") == p3 and x.get("op") != "change" and daemon.PIC_WHY in str(x)]
check("sweep: capped and not grown: the picture is left standing, the line has it as gr, the file is owed and named",
      how == "stood" and e3.get("gr") == 1 and hk3 not in S.shadow and hk3 in daemon.STAND and hk3 in daemon.PIC_OWED
      and len(named) >= 1, "how=%s named=%d" % (how, len(named)))
append(p3, os.urandom(8192))
e, how = change(p3, fd3, hk3)
check("sweep: the next change, still capped: no whole copy", how == "capped", "how=%s" % how)
cost3 = store_bytes()
e, dt = mark()
shd3 = MNT + "/.sk/" + daemon.shd_name(hk3[1:].hex())
check("sweep: at the bookmark only the new tail is copied onto the standing picture",
      hk3 in S.shadow and hk3 not in daemon.PIC_OWED and hk3 not in daemon.STAND and sha_file(shd3) == sha_file(p3)
      and os.stat(shd3).st_ino == ino0 and store_bytes() - cost3 < (1 << 20),
      "added=%d stats=%s" % (store_bytes() - cost3, daemon.S.stats.get("stand_caught_up")))
check("sweep: the stood line's copy still holds the version before it as its first bs bytes",
      sha_file(MNT + "/.sk/" + daemon.obj_path(e3["before"]), e3["bs"]) == v0)
m3 = e["n"]
append(p3, os.urandom(4096))
e, how = change(p3, fd3, hk3)
check("sweep: after it, the next append is grown again", how == "grown", "how=%s" % how)
os.close(fd3)

# ---- 4. a rewrite inside the old bytes while capped: never caught up, copied whole at the bookmark, still named
p4, fd4, hk4 = start("rewrite", 16 << 20)
append(p4, os.urandom(4096))
daemon._copy_tail = lambda src, pfd, frm, to: (real_tail(src, pfd, frm, to), append(p4, b"late"))
v4 = sha_file(MNT + "/.sk/" + daemon.shd_name(hk4[1:].hex()))
e4, how = change(p4, fd4, hk4)
daemon._copy_tail = real_tail
write_in(p4, 3 << 20, b"Z" * 100)
ino4 = os.stat(MNT + "/.sk/" + daemon.shd_name(hk4[1:].hex())).st_ino
e, dt = mark()
shd4 = MNT + "/.sk/" + daemon.shd_name(hk4[1:].hex())
named4 = [x for x in read_j() if x.get("path") == p4 and x.get("op") != "change" and daemon.PIC_WHY in str(x)]
check("sweep: a rewrite inside the old bytes is not caught up: a whole copy at the bookmark, a new picture",
      how == "stood" and S.stats.get("stand_not_start", 0) >= 1 and os.stat(shd4).st_ino != ino4
      and sha_file(shd4) == sha_file(p4) and len(named4) >= 1, "how=%s named=%d" % (how, len(named4)))
check("sweep: the stood line's copy is still its version (the rewrite never touched it)",
      sha_file(MNT + "/.sk/" + daemon.obj_path(e4["before"]), e4["bs"]) == v4 and
      os.path.getsize(MNT + "/.sk/" + daemon.obj_path(e4["before"])) == e4["bs"])
os.close(fd4)

# ---- 4b. an owed file that cannot be opened: kept unless it is gone (ENOENT, ESTALE), as room_back does
p6, fd6, hk6 = start("unopened", 1 << 20)
os.close(fd6)
keep_oread, keep_open = daemon.oread, X.open_handle


def refuse(no):
    def f(mfd, h, fl):
        raise OSError(no, os.strerror(no))
    return f


daemon.oread = lambda fs, hk: None
X.open_handle = refuse(errno.EMFILE)
daemon.PIC_OWED[hk6] = (FS, p6)
daemon.pic_owed_sweep(at_mark=True)
check("sweep: an owed file that cannot be opened for too many open files stays owed", hk6 in daemon.PIC_OWED)
X.open_handle = refuse(errno.ENOENT)
daemon.pic_owed_sweep(at_mark=True)
check("sweep: an owed file that is gone (ENOENT) is let go", hk6 not in daemon.PIC_OWED)
daemon.oread, X.open_handle = keep_oread, keep_open
daemon.PIC_OWED.pop(hk6, None)

# ---- 5. the wiring
check("sweep: main() counts the grow lines again off the events thread",
      "target=grow_rebuild" in inspect.getsource(daemon.main))
check("sweep: heavy() and _settle() leave a capped picture standing",
      "stand_picture(" in inspect.getsource(daemon.heavy) and "stand_picture(" in inspect.getsource(daemon._settle))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
