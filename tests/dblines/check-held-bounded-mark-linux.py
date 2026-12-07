#!/usr/bin/env python3
"""Linux engine: a bookmark of a big file some program holds open and has written (the "already writing" fault,
site/limits.html; gate A of 3 Dec on VM 115, rows a1 and a2: 300 MB, 1 and 4 GiB on ext4).
On main a held file written since its picture and past OPEN_PIC_MAX (64 MB) gets no picture at sk mark, so a go-back
to that bookmark after its name went names it and puts back its first version (rc 1), although nothing wrote to it
after the bookmark.  ea4f433 copied it at the bookmark on the events thread under a 2 s bound: opens and sk status
waited for the whole copy (5.2 s), and every 1 and 4 GiB copy ran out of time.
Fix (lane/held-bounded3): sk mark's bookmark copies such a file in a thread of its own (mark_copy_run) and is written
when the copy is in (mark_finish); the events loop goes on meanwhile.  A copy is given up when the file is written
while it is copied, or when the speed measured so far says it would run past MARK_COPY_SECS; sk mark then names the
file, and a go-back to the bookmark names it as before.
Checks:
  r1  quiet across the bookmark, then the name goes (rm; the writer still holds it): the go-back puts back the
      bookmark's bytes, rc 0 (main b67b94b here: the first version; branch: right bytes); the loop held under 0.2 s; sk
      status was served while the copy ran, each under 1 s
  r3  the writer goes on after the bookmark (across the mark), then the name goes: the bookmark's bytes, or
      named (main here: rc 0 with other bytes)
  r6  as r3, the go-back to a clock time between the bookmark and the next write: the same
  r7  control: a clock time after that write: the file is named, never rc 0 with the bookmark's bytes
  r2  written while the bookmark copies: sk mark names it; the go-back right or named
  r4  a copy too slow for the budget is given up early, by its measured speed, and named by sk mark
  r5  a bookmark or go-back asked for while one waits is put back in the queue after it
  and never rc 0 with other bytes, and no copy left in the store's tmp
Runs with no root, no VM.  REAL: skd/daemon.py (on_create, settle, heavy, the tracker, handle_ctl "mark" and "undo",
mark_copy_start/run, mark_ready, mark_finish(_reply), open_pic, make_shadow, name_gone, picture_held, pick, run_undo,
the diary) and skd/cli.py (cmd_back).  STAND-IN: the disk (a tiny FS object over a temp folder), open by handle (the
file's path; after rm the store's tracker link), the disk's speed (copy_file 2 MB at a time with a pause, in the copy
thread only), pump_mod's lines for a held file (S.wdirty), writers_remain, OPEN_PIC_MAX (4 MB, file 24 MB), and the
events loop (the row calls handle_ctl, then serves status while mark_ready is false, then mark_finish_reply, as the
loop does).  NOT covered: real fanotify opens timed during the copy, real disk speed and page-cache pressure, rename
over the name (a1's rename shape), 1 and 4 GiB files, xfs/btrfs: the VM proof covers those."""
import argparse, contextlib, hashlib, io, json, os, random, sqlite3, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else
                    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CONTROL = "--control" in sys.argv
CONTROL2 = "--control-h3" in sys.argv
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


def fine_stamps(d):
    """Does a disk keep a write's time finer than the gap between two writes 20 ms apart?  The engine tells a
    written file from an unchanged one by its size and stamps (sig_of).  On the lanes box the default temp folder
    is the sshfs home (FUSE): its stamps are whole seconds and move when sshfs writes its cache back, so a file
    written just after its picture looked unchanged (main: the first version, rc 0) and a quiet one looked
    written (the branch: right bytes, rc 1; held-bounded4).  Neither is what an ext4 disk does (gate A, VM 115)."""
    try:
        t = tempfile.mkdtemp(prefix="stampcheck.", dir=d)
    except OSError:
        return False
    try:
        f = os.path.join(t, "f")
        with open(f, "wb") as h:
            h.write(b"a")
        a = os.stat(f).st_mtime_ns
        time.sleep(0.02)
        with open(f, "r+b") as h:
            h.write(b"b")
        return os.stat(f).st_mtime_ns != a and os.stat(f).st_mtime_ns % 1000000000 != 0
    finally:
        import shutil
        shutil.rmtree(t, ignore_errors=True)


BASE = next((d for d in (tempfile.gettempdir(), os.path.expanduser("~/.cache"), "/var/tmp", "/tmp", "/dev/shm")
             if os.path.isdir(d) and fine_stamps(d)), None)
if BASE is None:
    print("FAIL no folder here keeps file stamps finer than a second: this row cannot judge a write")
    sys.exit(1)
print("temp folder: %s (stamps finer than 20 ms)" % BASE)
W = tempfile.mkdtemp(prefix="heldbounded3.", dir=BASE)
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
APP = H + "/app"
os.makedirs(APP)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
    packs = {}
    skip = set()

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def squeeze(self):
        return False

    def pack_put(self, data):
        pid = "P0.%d.%d" % (len(self.packs), len(data))
        self.packs[pid] = bytes(data)
        return pid

    def pack_get(self, pid):
        return self.packs[pid]

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.all_fs = {FS.tag[0]: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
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
daemon.mod_drain = lambda: time.time()
for f in ("lease_want", "lease_drop", "left_out_view"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
WHERE = {}                                        # STAND-IN for open_by_handle_at: file id -> its path now


def open_by_path(mfd, h, fl=os.O_RDONLY | os.O_CLOEXEC):
    p = WHERE.get(FS.tag + h)
    if p is None:
        raise OSError(2, "no such file id here")
    return os.open(p, fl)


X.open_handle = open_by_path
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


S.started = time.time() - 1000
for p, parent, name in ((H, None, H), (APP, H, "app")):
    D = hk_of(p)
    S.dirs[D] = [None if parent is None else hk_of(parent), name, True, os.stat(p).st_mtime_ns]
    WHERE[D] = p
DAPP = hk_of(APP)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def mod_event(path, hk):
    """STAND-IN for the kernel's content-changed reader (pump_mod), its branch for a file no open was seen for."""
    if hk in S.wopen or hk in S.nohold:
        return
    hot = S.modhot.get(hk)
    if hot is not None:
        hot[2] = time.time()
        return
    if hk not in S.files:
        S.modhot[hk] = [path, FS, time.time(), 0.0, None]
    elif daemon.mod_settle(FS, path, hk, None):
        S.modhot[hk] = [path, FS, time.time(), time.time(), None]


def loop_tick():
    """What the main loop does between events (its sweeps)."""
    daemon.mod_sweep()
    daemon.young_sweep()


# -- the go-back, through sk back
STATUS, REPLIES = [], []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        if not STATUS:
            STATUS.append(daemon.request(dict(req), UID, [GID]))
        return STATUS[0]
    r = daemon.handle_ctl("undo", (req, CRED))
    REPLIES.append(json.loads(json.dumps(r)))
    return r


cli.ask = via_engine
ctx = argparse.Namespace(json=False)
cli.SHOW_ALL[0] = True


def sk_back(when, only=None):
    args = argparse.Namespace(time=when, only=only, all=True, dry_run=False, as_tried=None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue()



# ---------------------------------------------------------------- held big file at a bookmark (this row)
HELD = set()
daemon.writers_remain = lambda fs, hk: hk in HELD     # STAND-IN: the writer holds the file open until it closes it
daemon.OPEN_PIC_MAX = 4 << 20                         # the row's file is 24 MB: past the in-between picture size, as
                                                      # the 300 MB to 4 GiB files of the gate are past 64 MB
SIZE = 24 << 20
daemon.HELD_PIC_SECS = 0.0                            # STAND-IN: the copy at the rm runs out of time, as a 1 or 4 GiB
                                                      # file's does on the VM (limits.html: given up past 2 s at 896 MB)
daemon.held_for_writing = lambda fd: bool(HELD)        # STAND-IN for the lease test: the writer holds it (on the VM
                                                      # leases answer; here, as a plain user, they cannot be told)
GAP = 0.3                                             # between steps, as on a real machine (the diary's SLACK is ms)
DEFER = getattr(daemon, "MARK_DEFER", None)
REAL_COPY = X.copy_file
SLOW = [0.04]                                         # STAND-IN for the disk's speed: seconds per 2 MB slice
DURING = []                                           # called once, mid-copy (a write by the holder, in r2)


def slow_copy(src_fd, dst_fd, size, progress=None, punch=False):
    """STAND-IN for X.copy_file at a disk's speed: the bytes are really copied (os.copy_file_range), 2 MB at a
    time, with a pause after each, and progress is called as the real one calls it."""
    if threading.current_thread().name != "markcopy":
        return REAL_COPY(src_fd, dst_fd, size, progress, punch)
    off = 0
    while off < size:
        n = os.copy_file_range(src_fd, dst_fd, min(size - off, 2 << 20), off, off)
        if n == 0:
            break
        off += n
        time.sleep(SLOW[0])
        if DURING and off >= size // 2:
            DURING.pop()()
        if progress:
            progress(off)
    return off


import threading
X.copy_file = slow_copy


def mod_written(path, hk):
    """STAND-IN for pump_mod's branch for a file a program holds open (S.wopen): since when it is being written."""
    if hk in S.wopen:
        wd = S.wdirty.get(hk)
        if wd is None:
            D, name = DAPP, os.path.basename(path)
            S.wdirty[hk] = [time.time(), S.seq, time.time(), FS, D, name]
        else:
            wd[2] = time.time()
    else:
        mod_event(path, hk)


def user_mark():
    """sk mark, through the events loop's request handling (REAL: handle_ctl "mark" with sk mark's argument; when it
    answers MARK_DEFER the loop goes on, here: a status request and an event are served meanwhile, timed; then
    mark_ready / mark_finish_reply as the loop calls them).  -> (reply, seconds handle_ctl held the loop, the
    slowest status served while the bookmark waited, seconds until the reply)."""
    daemon.request({"cmd": "status"}, UID, [GID])       # its first answer reads the store: not timed
    t0 = time.monotonic()
    res = daemon.handle_ctl("mark", (True,))
    held = time.monotonic() - t0
    worst, box = 0.0, {}
    if DEFER is not None and res is DEFER:
        ev = threading.Event()
        S.markp["reply"] = (ev, box, t0)
        while not daemon.mark_ready():
            s0 = time.monotonic()
            st = daemon.request({"cmd": "status"}, UID, [GID])
            worst = max(worst, time.monotonic() - s0)
            if not st or not st.get("ok", True):
                worst = max(worst, 99.0)
            loop_tick()
            time.sleep(0.02)
        daemon.mark_finish_reply()
        ev.wait(5)
        res = box.get("r")
    return res, held, worst, time.monotonic() - t0


def make_held(name, seed):
    """A file made before the writer came (seen and pictured), then opened for writing by one program that keeps it
    open (the open hook's heavy(), REAL, as in check-held-writer-goback-linux.py), and written by it."""
    p = APP + "/" + name
    rnd = random.Random(seed)
    with open(p, "wb") as f:
        f.write(rnd.randbytes(SIZE))
    hk = hk_of(p)
    WHERE[hk] = p
    daemon.on_create(FS, DAPP, name, hk, None)
    daemon.settle(FS, p, hk, None)
    loop_tick()
    wfd = os.open(p, os.O_RDWR | os.O_CLOEXEC)            # the writer's own open, kept
    HELD.add(hk)
    hfd = os.open(p, os.O_RDWR | os.O_CLOEXEC)            # the open the hook sees (heavy answers and closes it)
    daemon.heavy(hfd, os.getpid(), FS, hk, os.fstat(hfd), retry={"sure": True, "go": True})
    first = sha(p)
    os.pwrite(wfd, rnd.randbytes(1 << 20), 3 << 20)       # written before the bookmark
    os.pwrite(wfd, rnd.randbytes(1 << 20), 17 << 20)
    mod_written(p, hk)
    time.sleep(GAP)
    return p, hk, wfd, rnd, first


def gone(p, hk, name):
    """The file's name goes (rm): the inode lives on, held by the writer."""
    os.unlink(p)
    WHERE[hk] = MNT + "/.sk/" + daemon.cur_name(hk[1:].hex())   # STAND-IN: open by handle still reaches it
    daemon.name_gone(FS, DAPP, name, hk, None)
    loop_tick()


def run(tag, name, seed, during=None, after=None, slow=0.04, budget=None, by_time=False):
    SLOW[0] = slow
    if budget is not None:
        daemon.MARK_COPY_SECS = budget
    p, hk, wfd, rnd, first = make_held(name, seed)
    aft = None
    if during:
        DURING.append(lambda: (os.pwrite(wfd, rnd.randbytes(4096), 1 << 20), mod_written(p, hk)))
    r, held, worst, total = user_mark()
    DURING.clear()
    at = sha(p)                                           # the bookmark is written once its copy is in: a write
    m = r["mark"]                                         # while sk mark waits comes before it
    time.sleep(GAP)
    if after:
        os.pwrite(wfd, rnd.randbytes(1 << 20), 9 << 20)   # the writer goes on after the bookmark
        mod_written(p, hk)
        tw, aft = time.time(), sha(p)
        time.sleep(GAP)
    gone(p, hk, name)
    time.sleep(GAP)
    mt = next((e["t"] for e in read_j() if e["n"] == m), None)
    # by_time: sk back to a clock time just after the bookmark and before the writer's next write (GAP later)
    rc, out = sk_back("@%.4f" % (tw + GAP / 3 if by_time == "late" else mt + GAP / 3) if by_time else "m%d" % m,
                      only=p)
    got = sha(p) if os.path.exists(p) else None
    named = name in out
    nk = [x.get("path") for x in (r.get("not_kept") or [])]
    print("%s: mark m%d held the loop %.3f s, slowest status %.3f s, reply after %.2f s; not_kept %s; rc %s; "
          "bytes %s; named %s; stats %s" % (
              tag, m, held, worst, total, nk, rc,
              "BOOKMARK" if got == at else "FIRST" if got == first else "NONE" if got is None else "OTHER", named,
              {k: v for k, v in S.stats.items() if str(k).startswith("mark_copy")}))
    if rc != 0:
        for ln in out.splitlines():
            if name in ln or "why" in ln.lower():
                print("   %s go-back says: %s" % (tag, ln.strip()[:300]))
    os.close(wfd)
    HELD.discard(hk)
    return dict(rc=rc, right=(got == at), aft=(got == aft) if after else None, named=named, held=held, worst=worst, total=total, nk=nk, p=p, first=first,
                got=got, out=out)


def safe(x):
    return (x["rc"] == 0 and x["right"]) or (x["rc"] not in (0, None) and x["named"])


# r1: the a1/a2 shape, quiet across the bookmark: the bookmark keeps its bytes, and the loop is never held by the copy
a = run("r1", "big1.bin", 1)
check("r1 rc 0 and the bookmark's bytes put back", a["rc"] == 0 and a["right"], "rc %s" % a["rc"])
check("r1 the bookmark did not hold the events loop for its copy (under 0.2 s)", a["held"] < 0.2,
      "%.3f s" % a["held"])
check("r1 sk status served while the bookmark copied, each under 1 s", a["worst"] < 1.0 and a["total"] > 0.2,
      "slowest %.3f s, bookmark answered after %.2f s" % (a["worst"], a["total"]))
check("r1 never rc 0 with other bytes", safe(a))

# r3: the writer goes on after the bookmark (across the mark), then the name goes: bookmark bytes or named
b = run("r3", "big3.bin", 3, after=True)
check("r3 rc 0 and the bookmark's bytes put back (the write not caught came after the bookmark)",
      b["rc"] == 0 and b["right"], "rc %s right %s named %s" % (b["rc"], b["right"], b["named"]))
check("r3 never rc 0 with other bytes", safe(b))

# r6: as r3, but the go-back asks for a clock time between the bookmark and the writer's next write
b6 = run("r6", "big6.bin", 6, after=True, by_time=True)
check("r6 (a clock time) rc 0 and the bookmark's bytes put back", b6["rc"] == 0 and b6["right"],
      "rc %s right %s named %s" % (b6["rc"], b6["right"], b6["named"]))
check("r6 never rc 0 with other bytes", safe(b6))

# r7 (control for r3/r6): a clock time AFTER the write the engine did not catch: the picture is from before that
# write, so the file is named (or, if ever, the bytes as they were then), never rc 0 with the bookmark's bytes
b7 = run("r7", "big7.bin", 7, after=True, by_time="late")
check("r7 (a time after the write not caught) named, never rc 0 with other bytes",
      (b7["rc"] not in (0, None) and b7["named"]) or (b7["rc"] == 0 and b7["aft"]),
      "rc %s named %s bookmark-bytes %s" % (b7["rc"], b7["named"], b7["right"]))

# r2: written while the bookmark copies: the copy is given up, sk mark names it, the go-back names it
c = run("r2", "big2.bin", 2, during=True)
check("r2 sk mark names the file written while it was copied", c["p"] in c["nk"], str(c["nk"]))
check("r2 the go-back gives the bookmark's bytes or names it, never rc 0 with other bytes", safe(c),
      "rc %s named %s right %s" % (c["rc"], c["named"], c["right"]))

# r4: too slow for the budget: given up early by its measured speed (not at the budget), named
d = run("r4", "big4.bin", 4, slow=0.12, budget=0.6)
check("r4 sk mark names the file too big to copy in time", d["p"] in d["nk"], str(d["nk"]))
check("r4 given up by measured speed, before the budget ran out", d["total"] < 0.6, "%.2f s" % d["total"])
check("r4 the go-back gives the bookmark's bytes or names it, never rc 0 with other bytes", safe(d),
      "rc %s named %s right %s" % (d["rc"], d["named"], d["right"]))

# r5: a bookmark or go-back asked for while one waits is served after it, in order
if DEFER is not None:
    S.markp = {"jobs": [], "named": [], "reply": None, "until": 0}
    S.ctl_hold = [("mark", (True,), None, {"probe": 1})]
    while not daemon.CTL.empty():
        daemon.CTL.get_nowait()
    daemon.mark_finish_reply()
    item = daemon.CTL.get_nowait() if not daemon.CTL.empty() else None
    check("r5 a request held behind the waiting bookmark is put back after it", item is not None and
          item[3].get("probe") == 1 and S.markp is None and not S.ctl_hold)
else:
    check("r5 a request held behind the waiting bookmark is put back after it", False, "no MARK_DEFER on this build")

leftover = [f for d_ in os.listdir(MNT + "/.sk/tmp") for f in [d_]]
check("no copy left behind in the store's tmp", not leftover, str(leftover[:5]))
import shutil
shutil.rmtree(W, ignore_errors=True)
print("RESULT", "PASS" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
