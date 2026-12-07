#!/usr/bin/env python3
"""Linux engine: what sk and sk status cost the service in memory after a big go-back.
Release 6 (0.2.1262) on a real PC, 6 Dec: after a go-back of 100,000 files (rm -rf of 400 folders, then sk back), one
plain `sk` took the service's main process from 0.84 to 1.57 GB in 2 s and the memory rail stopped it.  sk sends
"status", "list" (limit 5) and "lowhint"; sk status sends "status" and "list" (limit 1).  "list" read the whole diary
as one list and kept every line in its group: about 1.2 KB a line once read, so a diary of 300,000 lines (the files'
making, their removal, the go-back's own lines) took about 460 MB more at every call.

M1  the go-back is real: N files made in F folders and known to the service, a bookmark, every file and folder removed
    (each through the service's own name_gone, with a kept copy in the store), then `sk back` to the bookmark
    (handle_ctl "undo", the real run_undo): every file is back with its bytes.
      m1  the go-back put back all N files
M2  (run first, after the go-back)  each request sk and sk status send, three times over: its peak RSS over the RSS before it (VmHWM reset through
    /proc/self/clear_refs before each, else the largest of samples every 5 ms) stays within SK_BIGMEM_MB (default 150:
    the service sat at about 0.6 GB before the go-back on the real PC, the rail is 1.5 GB, and a go-back of its own
    takes it to about 1 GB; 150 MB is the growth that still leaves a second sk during a big go-back under the rail,
    and about a third of what the diary costs once read), and no process is started while it runs.
      m2  every call within the bar, no new process
M3  (after M2)  the answers are the ones the diary read in full gives (the steps of request "list" and "show" before 6 Dec,
    worked out here with groups(), goback_of(), mine() and summarize() over read_journal()): list with limit 5, 1
    and 30, all and not all, with since, and show of every group listed.
      m3  the same rows, word for word
SK_BIGMEM_N (default 100000) files, SK_BIGMEM_F (default 400) folders.  SK_TRACEMALLOC=1: the 15 lines holding the
most memory at the first summarize of the first "list" are printed (a pass under tracemalloc is several times
slower; m2 is not judged then).
Runs anywhere Linux, no VM, no root (heavy at 100,000: run it on the lanes CT, not the Pi).  REAL: skd/daemon.py
(journal, open_diary, handle_ctl "mark" and "undo", name_gone, run_undo, request "status", "list", "lowhint" and
"show", DIDX).  STAND-IN: open_by_handle_at is a path table (WHERE), the events thread is the calling thread (ctl),
its lines for what the go-back made are written just before the go-back's closing line (journal_with_events), and
the requests are called in this process (no socket): this process's RSS stands for the service's main process.
CONTROL (lanes CT, N=100000, a diary of 300,803 lines): on main 8f1922a m2 fails, "list" +258 to +315 MB at each call
(it read the whole diary as one list); with the fix +79 to +92 MB (the lines of the one group of 100,000 deletes,
which summarize needs at once).  m1 and m3 pass on both.
"""
import atexit, json, os, shutil, sys, tempfile, threading, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

N = int(os.environ.get("SK_BIGMEM_N") or 100000)
F = int(os.environ.get("SK_BIGMEM_F") or 400)
BAR = float(os.environ.get("SK_BIGMEM_MB") or 150)
TRACE = os.environ.get("SK_TRACEMALLOC") == "1"
fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def mem():
    d = {}
    with open("/proc/self/status") as f:
        for line in f:
            k, _, v = line.partition(":")
            if k in ("VmRSS", "VmHWM"):
                d[k] = int(v.split()[0]) / 1024
    return d


def children():
    me, n = str(os.getpid()), 0
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                with open("/proc/%s/stat" % p) as f:
                    if f.read().rsplit(") ", 1)[1].split()[1] == me:
                        n += 1
            except (OSError, IndexError):
                pass
    return n


def reset_hwm():
    try:
        with open("/proc/self/clear_refs", "w") as f:
            f.write("5")
        return True
    except OSError:
        return False


# ================================================================ the service over a scratch disk
W = tempfile.mkdtemp(prefix="bigmem.", dir=os.environ.get("SK_TMP") or None)
atexit.register(shutil.rmtree, W, True)
os.chmod(W, 0o755)
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
K = H + "/killdata"
os.makedirs(K)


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
for f_ in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain", "promise_ctl"):
    setattr(daemon, f_, lambda *a, **k: None)
daemon.fs_by_mnt = lambda mnt: FS
daemon.dir_seen = lambda fs, D: None
daemon.ctl = lambda kind, *a, wait=True, timeout=600, **k: daemon.handle_ctl(kind, a)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
S = daemon.State()
S.fss, S.all_fs, S.by_dev, S.rules, S.watching = [FS], [FS], {FS.dev: FS}, [("/", (True, None))], True
S.started = time.time() - 1000
S.idle_at = time.time() - 100000
S.scanning = False
daemon.S = S
daemon.WHO = daemon.ProcTable()
daemon.open_diary(FS)


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


def known_dir(p):
    h = hk_of(p)
    WHERE[h] = p
    S.dirs[h] = [None if p == MNT else hk_of(os.path.dirname(p)), p if p == MNT else os.path.basename(p), True,
                 os.stat(p).st_mtime_ns]
    S.files[h] = daemon.meta_of(os.lstat(p))       # what the service knows of a folder (its owner for the rmdir line)
    return h


for p in (MNT, H, K):
    known_dir(p)
user = {"id": "4244:1", "pid": 4244, "comm": "bash", "sid": 4244, "pgid": 4244, "uid": UID, "argv": ["bash"]}
rm = {"id": "4245:1", "pid": 4245, "comm": "rm", "sid": 4245, "pgid": 4245, "uid": UID, "argv": ["rm", "-rf", K]}
daemon.WHO.ids[user["id"]] = user
daemon.WHO.ids[rm["id"]] = rm

# the files are made, and the service writes their making down (one create line each)
t0 = time.monotonic()
per = max(1, N // F)
folders, files = [], []
for i in range(N):
    d = "%s/k%03d" % (K, i // per)
    if i % per == 0:
        os.mkdir(d)
        folders.append((d, known_dir(d)))
    p = "%s/f%06d.txt" % (d, i)
    data = b"file %d of the go-back\n" % i
    with open(p, "wb") as f:
        f.write(data)
    st = os.lstat(p)
    hk = hk_of(p)
    WHERE[hk] = p
    S.files[hk] = daemon.meta_of(st)
    S.names[(folders[-1][1], os.path.basename(p))] = hk
    oid = "k%06d" % i
    with open("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), "wb") as f:
        f.write(data)                               # the kept copy a small file has (as check-back-at-time-linux)
    S.small[hk] = ("o:" + oid, st.st_size, st.st_mtime_ns)
    files.append((p, hk, folders[-1][1], data))
    daemon.journal("create", p, user, t=time.time(), fs=MNT, h=hk[1:].hex(), uid=UID)
mark = daemon.handle_ctl("mark", None)["mark"]
time.sleep(0.05)
# rm -rf: every file, then every folder, each removal handled by the service as it comes
for p, hk, D, data in files:
    os.unlink(p)
    daemon.name_gone(FS, D, os.path.basename(p), hk, rm)
for d, h in folders:
    os.rmdir(d)
    daemon.name_gone(FS, hk_of(K), os.path.basename(d), h, rm)
made_s = time.monotonic() - t0
time.sleep(0.05)
real_journal = daemon.journal
own_lines = [0]


def journal_with_events(op, path, who=None, t=None, **kw):
    """The events thread's lines for what the go-back made (a folder made again, a file given its name again: link,
    as ScriptKitty's own), written before the go-back's closing line, as the real service writes them."""
    if op == "undo" and not own_lines[0]:
        was, S.cur_undo = S.cur_undo, kw.get("id") or S.undo_id
        try:
            for d, h in folders:
                if os.path.isdir(d):
                    real_journal("mkdir", d, daemon.WHO.me, fs=MNT, h=X.handle_of(path=d).hex(), uid=UID)
                    own_lines[0] += 1
            for p, hk, D, data in files:
                if os.path.exists(p):
                    real_journal("create", p, daemon.WHO.me, fs=MNT, h=X.handle_of(path=p).hex(), link=True, uid=UID)
                    own_lines[0] += 1
        finally:
            S.cur_undo = was
    return real_journal(op, path, who, t, **kw)


daemon.journal = journal_with_events
t0 = time.monotonic()
rep = daemon.handle_ctl("undo", ({"cmd": "back", "mark": mark, "only": K}, CRED))
daemon.journal = real_journal
back_s = time.monotonic() - t0
daemon.TRIM_AT[0] = 0.0
daemon.trim_heap()                                  # as the service does after a go-back
right = 0
for p, hk, D, data in files:
    try:
        with open(p, "rb") as f:
            right += f.read() == data
    except OSError:
        pass
jsize = os.path.getsize(MNT + "/.sk/journal.jsonl")
print("  N=%d in %d folders: made and removed in %.1f s, go-back %.1f s (%s, %d lines of its own), diary %d lines "
      "%.1f MB" % (N, len(folders), made_s, back_s, {k: rep.get(k) for k in ("ok", "restored", "say") if k in rep}, own_lines[0], S.seq,
    jsize / 1048576), flush=True)
check("m1_goback_real: the go-back put back all %d files with their bytes" % N, right == N and own_lines[0] >= N,
      "%d right; reply keys %s; not restored %d" % (right, sorted(rep)[:12], len(rep.get("not_restored") or [])))


# ================================================================ M2: memory and processes per call
CALLS = [("status", {"cmd": "status"}), ("list5", {"cmd": "list", "all": False, "limit": 5}),
         ("lowhint", {"cmd": "lowhint"}), ("status", {"cmd": "status"}), ("list1", {"cmd": "list", "all": False,
                                                                                    "limit": 1})]
if TRACE:
    tracemalloc.start(2)
    real_sm = daemon.summarize
    took = [0]

    def summarize_snap(g, cred=None):
        if not took[0]:
            took[0] = 1
            st = tracemalloc.take_snapshot().statistics("lineno")
            print("  tracemalloc, the 15 lines holding the most at the first summarize of a list:")
            for x in st[:15]:
                print("    %8.1f MB %9d blocks  %s:%d" % (x.size / 1048576, x.count,
                                                         os.path.basename(x.traceback[0].filename),
                                                         x.traceback[0].lineno), flush=True)
        return real_sm(g, cred)
    daemon.summarize = summarize_snap
rows, bad = [], []
for rnd in range(3):
    for name, rq in CALLS:
        before = mem()["VmRSS"]
        k0 = children()
        hw = reset_hwm()
        top = [before, k0]
        stop = [False]

        def sample():
            while not stop[0]:
                top[0] = max(top[0], mem()["VmRSS"])
                top[1] = max(top[1], children())
                time.sleep(0.005)
        th = threading.Thread(target=sample)
        th.start()
        t0 = time.monotonic()
        r = daemon.request(dict(rq), UID, [GID])
        dt = time.monotonic() - t0
        stop[0] = True
        th.join()
        m = mem()
        peak = max(top[0], m["VmHWM"]) if hw else top[0]
        grow = peak - before
        row = "%s#%d %.2fs rss %.0f peak %.0f (+%.0f) after %.0f MB, processes %d->%d (max %d)" % (
            name, rnd + 1, dt, before, peak, grow, m["VmRSS"], k0, children(), top[1])
        rows.append(row)
        print("  " + row, flush=True)
        daemon.TRIM_AT[0] = 0.0
        daemon.trim_heap()                          # as the service does after each request that reads the diary
        if r.get("ok") is not True or grow > BAR or top[1] > k0 or children() > k0:
            bad.append(row)
if TRACE:
    print("  (SK_TRACEMALLOC=1: m2 not judged, tracemalloc slows and grows every call)")
else:
    check("m2_memory_per_call: each call sk and sk status send grows the process by at most %.0f MB and starts no "
          "process (N=%d)" % (BAR, N), not bad, "; ".join(bad[:4]))

# ================================================================ M3: the answers the diary read in full gives
def old_list(req, uid, gids):
    """Request "list" as it was before 6 Dec (8f1922a), over the diary read in full."""
    since = req.get("since") or 0
    ents_ = daemon.read_journal()
    undos = [x for x in ents_ if x["op"] == "undo"]
    gs, db_hidden = [], 0
    for g in daemon.groups(ents_):
        if g["t1"] < since:
            continue
        u = daemon.goback_of(g, undos)
        if g["key"] and g["key"][0] == "db" and uid != 0:
            db_hidden += 1
            continue
        if not (uid == 0 or daemon.mine(g, uid) or (u is not None and u.get("by") == uid)):
            continue
        s_ = daemon.summarize(g, (uid, gids))
        if u is not None and u.get("before"):
            s_["before_mark"] = u["before"]
        gs.append(s_)
    if not req.get("all"):
        gs = [g for g in gs if g["destructive"] and not g["by_sk"]]
    gs.sort(key=lambda g: (g["t0"], g["id"]))
    out_ = {"ok": True, "groups": gs[-int(req.get("limit") or 30):]}
    if db_hidden:
        out_["db_hidden"] = db_hidden
    return out_


def old_show(gid, uid, gids):
    """Request "show" as it was before 6 Dec (8f1922a)."""
    ents_ = daemon.read_journal()
    g = next((g for g in daemon.groups(ents_) if g["id"] == gid), None)
    u = daemon.goback_of(g, [x for x in ents_ if x["op"] == "undo"]) if g is not None else None
    if g is None or (uid != 0 and not daemon.mine(g, uid) and not (u is not None and u.get("by") == uid)):
        return {"ok": False, "say": "There is nothing numbered %s in the list." % gid}
    keys = ("n", "t", "op", "path", "to", "size", "bs", "how", "why", "lost", "stale", "what", "kind", "key", "k",
            "xid", "db", "dk", "tables")
    seen_ = {}
    vis = [e for e in g["e"] if daemon.line_seen((uid, gids), e, seen_)]
    sm = daemon.summarize(g, (uid, gids))
    if u is not None and u.get("before"):
        sm["before_mark"] = u["before"]
    return {"ok": True, "summary": sm, "hidden": len(g["e"]) - len(vis),
            "entries": [{k: e[k] for k in keys if k in e} for e in vis[:200]]}


def canon(x):
    return json.dumps(x, sort_keys=True, default=str)


ts = sorted(e["t"] for e in daemon.read_journal() if "t" in e)
t_mid = ts[len(ts) // 2] if ts else 0
del ts
diffs, asked = [], 0
for rq in ({"cmd": "list", "all": False, "limit": 5}, {"cmd": "list", "all": False, "limit": 1},
           {"cmd": "list", "all": True, "limit": 30}, {"cmd": "list", "all": True}, {"cmd": "list", "all": False},
           {"cmd": "list", "all": True, "since": t_mid}, {"cmd": "list", "all": False, "since": t_mid}):
    want = old_list(dict(rq), UID, [GID])
    got = daemon.request(dict(rq), UID, [GID])
    asked += 1
    if canon(got) != canon(want):
        diffs.append("%s: got %s want %s" % (rq, canon(got)[:300], canon(want)[:300]))
    for g in want["groups"]:
        o = old_show(g["id"], UID, [GID])
        sh = daemon.request({"cmd": "show", "id": g["id"]}, UID, [GID])
        asked += 1
        if canon(sh) != canon(o):
            diffs.append("show %s: got %s want %s" % (g["id"], canon(sh)[:200], canon(o)[:200]))
for gid in (-7, mark):
    asked += 1
    if canon(daemon.request({"cmd": "show", "id": gid}, UID, [GID])) != canon(old_show(gid, UID, [GID])):
        diffs.append("show %s differs" % gid)
check("m3_same_answers: list (limit 5, 1, 30, all and not, since) and show of each listed group are the old answers",
      not diffs, "%d asked; %s" % (asked, "; ".join(diffs[:3])))

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
