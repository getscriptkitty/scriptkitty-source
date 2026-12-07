#!/usr/bin/env python3
"""Linux engine, a preview of the stretch a big go-back has just put back, and sk status while a go-back is stopped.
Release 6 (0.2.1253) on a real PC, 6 Dec: a go-back of 99,267 places killed part way and typed again finished right;
then the service went to 1.99 GB (main RSS about 1.0 GB) at 100 % CPU for about 45 s with the events thread in
run_undo < _undo_req < handle_ctl, serving a preview, and the memory rail stopped it.  Each sk / sk status while
the go-back was stopped had also run a full preview of it (3.4, 8.1, 3.3, 6.5 s).

B1  run_undo asked, for every line of the go-back's own making (link, w == SELF_ID), whether any delete line of
    the same place came before it, by walking all of ents: own x ents steps.
      b1  a preview over N user deletes and the N own-made creates of the go-back that put them back, at each N in
          SK_BIGPREV_N (default 5000,20000,50000), finishes in a child within SK_BIGPREV_LIMIT s (default 60);
          the largest N within SK_BIGPREV_BAR s (default 20) and its child's peak RSS within SK_BIGPREV_MB
          (default 800).  Seconds and peak RSS for each N are printed.
          SK_BIGPREV_REAL=1: the go-back's files are made on the disk, so the preview plans a row for each.
B2  sk status ran a full preview of a stopped go-back on every call (its kept answer was dropped at each new
    diary line), several at once, and one queued behind the go-back that finished it.
      b2  three sk status calls with a diary line written between each: at most one preview runs
      b3  sk status while a go-back runs (S.gb_live): no preview, and the row says why its places are not named
      b4  a preview of a stopped go-back that reaches the events thread after a go-back finished it is not run
      b5  the first sk status still names the place the stopped go-back had not put back (as s4 of
          check-stopped-goback-linux)
B3  the first sk after a restart, with a stopped go-back of about 100,000 places, took about 10 s (a real PC, 7 Dec).
      b6  while the start's own preview is still to come (S.gb_warm), sk status answers at once, runs no preview
          and says why the places are not named yet
      b7  the start's own preview (gb_warm_run) is kept: the next sk status names the place with no preview of its
          own, and the warm-up is over

Runs anywhere Linux, no VM, no root (b1 is CPU-heavy at 50k: run it on the lanes CT, not the Pi).  REAL:
skd/daemon.py (journal, open_diary, handle_ctl "mark" and "undo", request "status" and "back" with dry, run_undo
with DryUndoer, stopped_view, gb_*).  STAND-IN: open_by_handle_at is a path table (WHERE), the diary's handles are
made up (no file is opened for them: nothing is there), the events thread is the calling thread (ctl), a stopped
go-back is a record put in S.gb_stopped as gb_load leaves it.
CONTROL: on main 1232e8c b1 fails (N=20000 over its limit), b2, b3 and b4 fail; b5 passes on both.
"""
import atexit, json, os, resource, shutil, subprocess, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def setup():
    """A fresh service over a scratch disk: (daemon, H, CRED, mark)."""
    W = tempfile.mkdtemp(prefix="bigprev.", dir=os.environ.get("SK_TMP") or None)
    atexit.register(shutil.rmtree, W, True)
    os.chmod(W, 0o755)
    MNT = W + "/disk"
    os.makedirs(MNT + "/.sk/tmp")
    for d in ("obj", "cur", "shd", "packs"):
        for i in range(256):
            os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
    H = MNT + "/home"
    os.makedirs(H)
    os.chmod(H, 0o755)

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

        def pack_put(self, data):
            pid = "P0.%d.%d" % (len(self.packs), len(data))
            self.packs[pid] = bytes(data)
            return pid

        def pack_get(self, pid):
            return self.packs[pid]

        def write_all(self, fd, data):
            os.write(fd, data)

    FS = FakeFS()
    WHERE = {}

    def opath_stand_in(fs, hk):
        p = WHERE.get(hk)
        if p is None:
            return None
        try:
            return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return None

    daemon.opath = opath_stand_in
    daemon.drain = lambda *a, **k: None
    daemon.log = lambda *a, **k: None
    for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain", "promise_ctl"):
        setattr(daemon, f, lambda *a, **k: None)
    daemon.fs_by_mnt = lambda mnt: FS
    daemon.ctl = lambda kind, *a, wait=True, timeout=600, **k: daemon.handle_ctl(kind, a)
    UID, GID = os.getuid(), os.getgid()
    s = daemon.State()
    s.fss, s.all_fs, s.by_dev, s.rules, s.watching = [FS], [FS], {FS.dev: FS}, [("/", (True, None))], True
    s.started = time.time() - 1000
    s.idle_at = time.time() - 100000
    s.scanning = False
    daemon.S = s
    daemon.WHO = daemon.ProcTable()
    daemon.open_diary(FS)
    for p in (MNT, H):
        h = FS.tag + X.handle_of(path=p)
        WHERE[h] = p
        s.dirs[h] = [None if p == MNT else FS.tag + X.handle_of(path=os.path.dirname(p)),
                     p if p == MNT else os.path.basename(p), True, os.stat(p).st_mtime_ns]
    mark = daemon.handle_ctl("mark", None)["mark"]
    daemon.WHERE_ = WHERE
    return daemon, MNT, H, (UID, [GID]), mark


def big_diary(daemon, MNT, H, CRED, n):
    """n places deleted by a user after the bookmark, then the go-back that put each back by giving it its name
    again: n create lines of ScriptKitty's own (link, its go-back number)."""
    rm = {"id": "4244:1", "pid": 4244, "comm": "rm", "sid": 4244, "pgid": 4244, "uid": CRED[0], "argv": ["rm", "-rf"]}
    daemon.WHO.ids[rm["id"]] = rm
    t = time.time()
    for i in range(n):
        daemon.journal("delete", "%s/k%03d/f%06d.txt" % (H, i // 1000, i), rm, t=t, fs=MNT,
                       h="01000000%08x00000001" % i, uid=CRED[0])
    daemon.S.cur_undo = 1
    real = os.environ.get("SK_BIGPREV_REAL") == "1"
    for i in range(n):
        p = "%s/k%03d/f%06d.txt" % (H, i // 1000, i)
        h = "01000000%08x00000002" % i
        if real:                                # SK_BIGPREV_REAL=1: the go-back's files are on the disk
            if i % 1000 == 0:
                os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"put back by the go-back %d\n" % i)
            hb = X.handle_of(path=p)
            h = hb.hex()
            daemon.WHERE_[b"\x00" + hb] = p
            daemon.S.files[b"\x00" + hb] = daemon.meta_of(os.lstat(p))
        daemon.journal("create", p, daemon.WHO.me, t=t + 1, fs=MNT, h=h, link=True, uid=CRED[0])
    daemon.S.cur_undo = 0


def child(n):
    daemon, MNT, H, CRED, mark = setup()
    big_diary(daemon, MNT, H, CRED, n)
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    t0 = time.monotonic()
    r = daemon.request({"cmd": "back", "mark": mark, "only": H, "dry": True}, CRED[0], CRED[1])
    dt = time.monotonic() - t0
    print(json.dumps({"n": n, "secs": round(dt, 2), "peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                                                                     / 1024, 1),
                      "before_mb": round(rss0 / 1024, 1), "dry": r.get("dry"), "plan": len(r.get("plan") or [])}))


if len(sys.argv) > 2 and sys.argv[1] == "--child":
    child(int(sys.argv[2]))
    sys.exit(0)

# ================================================================ B1: the preview's cost at N
NS = [int(x) for x in (os.environ.get("SK_BIGPREV_N") or "5000,20000,50000").split(",") if x.strip()]
LIMIT = float(os.environ.get("SK_BIGPREV_LIMIT") or 60)
BAR = float(os.environ.get("SK_BIGPREV_BAR") or 20)
MB = float(os.environ.get("SK_BIGPREV_MB") or 800)
res, bad = [], []
for n in NS:
    t0 = time.monotonic()
    try:
        p = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", str(n)], capture_output=True,
                           text=True, timeout=LIMIT, env=dict(os.environ, SK_RT_TREE=TREE))
        line = (p.stdout.strip().splitlines() or ["{}"])[-1]
        try:
            d = json.loads(line)
        except ValueError:
            d = {"n": n, "err": (p.stdout + p.stderr)[-400:]}
        if p.returncode != 0 or d.get("dry") is not True:
            d.setdefault("err", "rc %s %s" % (p.returncode, p.stderr[-400:]))
    except subprocess.TimeoutExpired:
        d = {"n": n, "secs": None, "err": "over %.0f s, stopped" % LIMIT}
    d["wall"] = round(time.monotonic() - t0, 2)
    print("  N=%d: preview %s s, peak RSS %s MB (%s)" % (n, d.get("secs"), d.get("peak_mb"),
                                                         d.get("err") or "%d plan rows" % d.get("plan", 0)),
          flush=True)
    res.append(d)
    if d.get("err"):
        bad.append(d)
        break                                   # a bigger N only takes longer
top = res[-1] if res else {}
check("b1_preview_linear: a preview after a go-back of N places finishes within %.0f s at each N, the largest "
      "(N=%d) within %.0f s and %.0f MB" % (LIMIT, NS[-1], BAR, MB),
      not bad and top.get("n") == NS[-1] and (top.get("secs") or 1e9) <= BAR and (top.get("peak_mb") or 1e9) <= MB,
      json.dumps(res))

# ================================================================ B2: sk status while a go-back is stopped
daemon, MNT, H, CRED, mark = setup()
big_diary(daemon, MNT, H, CRED, 200)
NEW = H + "/made-after.txt"
with open(NEW, "wb") as f:
    f.write(b"made after the bookmark\n")
me = {"id": "4243:1", "pid": 4243, "comm": "agent", "sid": 4243, "pgid": 4243, "uid": CRED[0], "argv": ["agent"]}
daemon.WHO.ids[me["id"]] = me
daemon.journal("create", NEW, me, t=time.time(), fs=MNT, h=X.handle_of(path=NEW).hex(), uid=CRED[0])
REC = {"key": ["back", "m%d" % mark, H], "by": CRED[0], "gids": list(CRED[1]), "t": round(time.time() - 30, 3),
       "bm": None}
daemon.S.gb_stopped.append(REC)
calls = []
real_run_undo = daemon.run_undo


def counted(*a, **k):
    calls.append(k.get("dry"))
    return real_run_undo(*a, **k)


daemon.run_undo = counted
st = daemon.request({"cmd": "status"}, CRED[0], CRED[1])
rows = st.get("stopped_gobacks") or []
check("b5_status_names_it: the first sk status names the place the stopped go-back had not put back",
      len(rows) == 1 and NEW in (rows[0].get("names") or []), json.dumps(rows)[:400])
other = {"id": "4245:1", "pid": 4245, "comm": "touch", "sid": 4245, "pgid": 4245, "uid": CRED[0], "argv": ["touch"]}
daemon.WHO.ids[other["id"]] = other
tms = []
for i in range(2):
    daemon.journal("create", H + "/later-%d.txt" % i, other, t=time.time(), fs=MNT, h="0100000077%06x" % i,
                   uid=CRED[0])
    t0 = time.monotonic()
    st = daemon.request({"cmd": "status"}, CRED[0], CRED[1])
    tms.append(round(time.monotonic() - t0, 3))
rows = st.get("stopped_gobacks") or []
check("b2_one_preview: three sk status calls with diary lines between them run at most one preview, and still name "
      "the place", len(calls) <= 1 and len(rows) == 1 and NEW in (rows[0].get("names") or []),
      "previews %d; later status took %s s; names %s" % (len(calls), tms, (rows[0].get("names") or [])[:3] if rows
                                                         else None))

daemon.S.gb_names.clear()
del calls[:]
daemon.S.gb_live = {"key": ["back", "m%d" % mark, None], "by": 0, "t": time.time()}
st = daemon.request({"cmd": "status"}, CRED[0], CRED[1])
rows = st.get("stopped_gobacks") or []
check("b3_none_while_running: sk status while a go-back runs runs no preview and says why the places are not named",
      not calls and len(rows) == 1 and rows[0].get("names") is None and rows[0].get("why"),
      "previews %d; row %s" % (len(calls), json.dumps(rows)[:300]))
daemon.S.gb_live = None

del calls[:]
daemon.S.gb_stopped = []                       # a go-back typed again has finished it (gb_end)
req = {"cmd": "back", "mark": mark, "only": H, "dry": True, "_gb_of": REC["t"]}
rep = daemon.handle_ctl("undo", (req, CRED))
check("b4_finished_not_previewed: a stopped go-back's preview reaching the events thread after it was finished "
      "is not run", not calls and isinstance(rep, dict) and not rep.get("dry"),
      "previews %d; reply %s" % (len(calls), json.dumps(rep)[:200] if isinstance(rep, dict) else rep))

# ================================================================ B3: the first sk after a restart
daemon.S.gb_stopped = [REC]                    # stopped again, as the start (gb_load) leaves it
daemon.S.gb_names.clear()
del calls[:]
daemon.S.gb_warm = True                        # main() sets it when the start loaded a stopped go-back
t0 = time.monotonic()
st = daemon.request({"cmd": "status"}, CRED[0], CRED[1])
dt = round(time.monotonic() - t0, 3)
rows = st.get("stopped_gobacks") or []
check("b6_warm_not_waited: while the start's own preview is still to come, sk status answers at once, runs no "
      "preview and says why", not calls and dt < 2.0 and len(rows) == 1 and rows[0].get("names") is None
      and rows[0].get("why") == getattr(daemon, "GB_WAIT_SAY", None),
      "previews %d; %s s; row %s" % (len(calls), dt, json.dumps(rows)[:300]))
warm = getattr(daemon, "gb_warm_run", None)
if warm is not None:
    warm()
st = daemon.request({"cmd": "status"}, CRED[0], CRED[1])
rows = st.get("stopped_gobacks") or []
check("b7_warm_kept: the start's own preview is kept: the next sk status names the place with no preview of its "
      "own, and the warm-up is over", warm is not None and len(calls) == 1 and not daemon.S.gb_warm
      and len(rows) == 1 and NEW in (rows[0].get("names") or []),
      "warm %s; previews %d; row %s" % (warm is not None, len(calls), json.dumps(rows)[:300]))
daemon.run_undo = real_run_undo

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
