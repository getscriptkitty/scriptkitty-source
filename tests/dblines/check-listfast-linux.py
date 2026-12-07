#!/usr/bin/env python3
"""Linux engine: how long sk takes, and what it leaves behind in the service, after a big go-back over a long diary.
Release 6 (0.2.1268) on a real PC, 7 Dec: right after a go-back of about 100,000 files, with a diary of about 1.15 M
lines (267 MB), a plain `sk` took 7.8 to 8.2 s at a full core, and the service kept 17 to 34 MB more after each call
(886 to 947 MB over 5 calls).  `sk status` took 0.12 to 0.16 s.  sk sends "status", "list" (limit 5) and "lowhint";
sk status sends "status" and "list" (limit 1).

M1  the go-back is real, over a diary that already has SK_LISTFAST_PAD lines (default 700,000, older sessions of
    making and removing files): N files made in F folders, a bookmark, every file and folder removed (name_gone, with
    a kept copy), then `sk back` (handle_ctl "undo", the real run_undo).
      f1  the go-back put back all N files
M2  the diary index catches up once and looks at every kept copy (the service's index thread does both soon after a
    go-back, before a person can type sk), the go-back's copies settle (OBJ_SETTLE), then SK_LISTFAST_ROUNDS (default 10) rounds of what sk sends (status, list limit 5, lowhint), each
    followed by trim_heap as the service does, then the same number of list limit 1.
      f2  every list limit 5 takes under SK_LISTFAST_S seconds (default 1.0)
      f3  every list limit 1 takes under SK_LISTFAST_S seconds
      f4  the RSS after the last round is within SK_LISTFAST_MB (default 20) of the RSS after the first
M3  the answers are the ones the diary read in full gives (groups(), goback_of(), mine() and summarize() over
    read_journal(), as request "list" and "show" were before 6 Dec): list limit 5, 1 and 30, all and not, since, and
    show of every group listed.
      f5  the same rows, word for word
SK_LISTFAST_N (default 100000) files, SK_LISTFAST_F (default 400) folders.  SK_TRACEMALLOC=1: tracemalloc runs
from the end of round 1 (SK_TRACE_DEPTH frames, default 6), and the 15 places that grew most between round 2 and the
last round are printed, with the Python memory traced after each round (f2 to f4 not judged).
Runs anywhere Linux, no VM, no root (heavy: run it on the lanes CT, not the Pi).  REAL: skd/daemon.py (journal,
open_diary, handle_ctl "mark" and "undo", name_gone, run_undo, request "status", "list", "lowhint" and "show", DIDX).
STAND-IN: open_by_handle_at is a path table (WHERE), the events thread is the calling thread (ctl), its lines for what
the go-back made are written just before the go-back's closing line (journal_with_events), the older sessions are
written straight through journal(), and the requests are called in this process, each on a thread of its own as the
socket's serve_one does (no socket): this process's RSS stands for the service's main process.
"""
import atexit, ctypes, gc, json, os, shutil, sys, tempfile, threading, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

N = int(os.environ.get("SK_LISTFAST_N") or 100000)
F = int(os.environ.get("SK_LISTFAST_F") or 400)
PAD = int(os.environ.get("SK_LISTFAST_PAD") or 700000)
ROUNDS = int(os.environ.get("SK_LISTFAST_ROUNDS") or 10)
BAR_S = float(os.environ.get("SK_LISTFAST_S") or 1.0)
BAR_MB = float(os.environ.get("SK_LISTFAST_MB") or 20)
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
W = tempfile.mkdtemp(prefix="listfast.", dir=os.environ.get("SK_TMP") or None)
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

# older sessions: PAD lines in groups of about 350, each group its own shell session; every fourth group removes
# files (a destructive group, so request "list" has many to choose from), the rest make and change them
t_pad = time.monotonic()
pad_t = time.time() - 90000
k, gno = 0, 0
while k < PAD:
    who = {"id": "%d:7" % (50000 + gno), "pid": 50000 + gno, "comm": "bash", "sid": 50000 + gno,
           "pgid": 50000 + gno, "uid": UID, "argv": ["bash"]}
    daemon.WHO.ids[who["id"]] = who
    for i in range(min(350, PAD - k)):
        p = "%s/old/s%05d/f%04d.txt" % (H, gno, i)
        if gno % 4 == 3:
            daemon.journal("delete", p, who, t=pad_t, fs=MNT, h="%016x" % (gno << 16 | i), uid=UID,
                           meta=[0o100644, UID, GID, 100 + i, 0])
        else:
            daemon.journal("create" if i % 3 else "change", p, who, t=pad_t, fs=MNT, h="%016x" % (gno << 16 | i),
                           uid=UID, size=100 + i)
        pad_t += 0.001
        k += 1
    pad_t += 30.0
    gno += 1
print("  %d older lines in %d sessions written in %.1f s" % (PAD, gno, time.monotonic() - t_pad), flush=True)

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
back_end = time.time()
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
check("f1_goback_real: the go-back put back all %d files with their bytes" % N, right == N and own_lines[0] >= N,
      "%d right; reply keys %s; not restored %d" % (right, sorted(rep)[:12], len(rep.get("not_restored") or [])))



# ================================================================ M2: time and memory per call
def pss():
    try:
        with open("/proc/self/smaps_rollup") as f:
            for line in f:
                if line.startswith("Pss:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


class MallInfo2(ctypes.Structure):
    _fields_ = [(k, ctypes.c_size_t) for k in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks",
                                               "uordblks", "fordblks", "keepcost")]


try:
    _mi2 = ctypes.CDLL(None).mallinfo2
    _mi2.restype = MallInfo2
except (AttributeError, OSError):
    _mi2 = None


def heap():
    """What holds the memory: Python's blocks in use (sys.getallocatedblocks), and the C library's heap (all its
    arenas: bytes taken from the system, bytes of it free but kept), in MB.  None where mallinfo2 is missing."""
    m = _mi2() if _mi2 is not None else None
    return "blocks %d, C heap %s" % (sys.getallocatedblocks(), "%.0f MB (%.0f MB of it free)" % (
        m.arena / 1048576, m.fordblks / 1048576) if m is not None else "unknown")


def ask(rq):
    """One request on a thread of its own, as the service answers each connection (serve_one), so memory the C
    library keeps per thread is kept here too."""
    got = [{"ok": False}]

    def run():
        got[0] = daemon.request(dict(rq), UID, [GID])
    t0 = time.monotonic()
    th = threading.Thread(target=run)
    th.start()
    th.join()
    r = got[0]
    dt = time.monotonic() - t0
    daemon.TRIM_AT[0] = 0.0
    daemon.trim_heap()                              # as the service does after each request that reads the diary
    return r, dt


t0 = time.monotonic()
with daemon.DIDX.lock:
    daemon.DIDX.catch_up()                          # the index thread's look, before a person types sk
daemon.DIDX.sweep(True)                             # and its look at every kept copy (the go-back made them all new)
print("  the diary index caught up in %.2f s (%d lines); rss %.0f MB, %s" % (time.monotonic() - t0, S.seq, mem()["VmRSS"],
                                                                        heap()), flush=True)
wait = back_end + daemon.OBJ_SETTLE + 1 - time.time()
if wait > 0:
    time.sleep(wait)                                # a kept copy changed in the last OBJ_SETTLE s is looked at again at
                                                    # every status: rounds start once the go-back's copies have settled,
                                                    # so every round costs the same (a person types sk a minute later)
after, slow5, slow1, notok, snaps = [], [], [], [], []
for rnd in range(ROUNDS):
    r1, d1 = ask({"cmd": "status"})
    r2, d2 = ask({"cmd": "list", "all": False, "limit": 5})
    r3, d3 = ask({"cmd": "lowhint"})
    m = mem()
    after.append(m["VmRSS"])
    print("  sk #%d: status %.2f s, list limit 5 %.2f s, lowhint %.2f s; after: rss %.0f MB, pss %.0f MB, %s" % (
        rnd + 1, d1, d2, d3, m["VmRSS"], pss(), heap()), flush=True)
    if d2 >= BAR_S:
        slow5.append("#%d %.2f s" % (rnd + 1, d2))
    notok += [x for x in (r1, r2, r3) if x.get("ok") is False]
    if TRACE and rnd == 0:
        tracemalloc.start(int(os.environ.get("SK_TRACE_DEPTH") or 6))   # from the end of round 1: what later rounds keep
    elif TRACE:
        print("    traced now %.1f MB" % (tracemalloc.get_traced_memory()[0] / 1048576), flush=True)
        if rnd in (1, ROUNDS - 1):
            snaps.append(tracemalloc.take_snapshot())
for rnd in range(ROUNDS):
    r, d = ask({"cmd": "list", "all": False, "limit": 1})
    print("  sk status's list #%d: %.2f s, rss after %.0f MB" % (rnd + 1, d, mem()["VmRSS"]), flush=True)
    if d >= BAR_S:
        slow1.append("#%d %.2f s" % (rnd + 1, d))
    notok += [r] if r.get("ok") is False else []
if TRACE:
    tracemalloc.stop()
    print("  tracemalloc, what grew most from round 2 to round %d (the daemon.py lines that allocated it):" % ROUNDS)
    for x in snaps[1].compare_to(snaps[0], "traceback")[:15]:
        fr = [f for f in x.traceback if f.filename.endswith("daemon.py")] or list(x.traceback)
        print("    %+8.2f MB %+8d blocks  %s" % (x.size_diff / 1048576, x.count_diff,
              " < ".join("%s:%d" % (os.path.basename(f.filename), f.lineno) for f in fr[:4])), flush=True)
    print("  (SK_TRACEMALLOC=1: f2 to f4 not judged)")
else:
    check("f2_list5_fast: every list limit 5 after the go-back takes under %.1f s (diary %d lines)" % (BAR_S, S.seq),
          not slow5 and not notok, "; ".join(slow5[:5]) + (" not ok: %s" % notok[:2] if notok else ""))
    check("f3_list1_fast: every list limit 1 takes under %.1f s" % BAR_S, not slow1, "; ".join(slow1[:5]))
    check("f4_memory_kept: the RSS after round %d is within %.0f MB of the RSS after round 1" % (ROUNDS, BAR_MB),
          after[-1] - after[0] <= BAR_MB, "%.0f MB -> %.0f MB (%+.0f)" % (after[0], after[-1], after[-1] - after[0]))


# ================================================================ M3: the answers the diary read in full gives
ENTS = daemon.read_journal()
UNDOS = [x for x in ENTS if x["op"] == "undo"]
GROUPS = daemon.groups(ENTS)
T_MID = sorted(e["t"] for e in ENTS if "t" in e)[len(ENTS) // 2]
del ENTS


def old_list(req, uid, gids):
    """Request "list" as it was before 6 Dec (8f1922a), over the diary read in full."""
    since = req.get("since") or 0
    gs, db_hidden = [], 0
    for g in GROUPS:
        if g["t1"] < since:
            continue
        u = daemon.goback_of(g, UNDOS)
        if g["key"] and g["key"][0] == "db" and uid != 0:
            db_hidden += 1
            continue
        if not (uid == 0 or daemon.mine(g, uid) or (u is not None and u.get("by") == uid)):
            continue
        if not req.get("all") and not (g["key"] is None or g["key"][0] != "sk"):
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
    g = next((g for g in GROUPS if g["id"] == gid), None)
    u = daemon.goback_of(g, UNDOS) if g is not None else None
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


diffs, asked = [], 0
for rq in ({"cmd": "list", "all": False, "limit": 5}, {"cmd": "list", "all": False, "limit": 1},
           {"cmd": "list", "all": True, "limit": 30}, {"cmd": "list", "all": False},
           {"cmd": "list", "all": True, "since": T_MID}, {"cmd": "list", "all": False, "since": T_MID}):
    want = old_list(dict(rq), UID, [GID])
    got = daemon.request(dict(rq), UID, [GID])
    asked += 1
    if canon(got) != canon(want):
        diffs.append("%s: got %s want %s" % (rq, canon(got)[:300], canon(want)[:300]))
    for g in want["groups"][-6:]:
        o = old_show(g["id"], UID, [GID])
        sh = daemon.request({"cmd": "show", "id": g["id"]}, UID, [GID])
        asked += 1
        if canon(sh) != canon(o):
            diffs.append("show %s: got %s want %s" % (g["id"], canon(sh)[:200], canon(o)[:200]))
for gid in (-7, mark, GROUPS[0]["id"], GROUPS[len(GROUPS) // 2]["id"]):
    asked += 1
    if canon(daemon.request({"cmd": "show", "id": gid}, UID, [GID])) != canon(old_show(gid, UID, [GID])):
        diffs.append("show %s differs" % gid)
check("f5_same_answers: list (limit 5, 1, 30, all and not, since) and show of listed groups are the old answers",
      not diffs, "%d asked; %s" % (asked, "; ".join(diffs[:3])))

# f6: the collector pause around a request's lines leaves the collector as it found it, on or off, with two requests
# at once, and when a request fails part way (an id that is no group's)
seen = []
on_after = gc.isenabled()
gc.disable()
daemon.request({"cmd": "list", "all": False, "limit": 5}, UID, [GID])
seen.append(("off before, list", gc.isenabled()))
gc.enable()
both = [threading.Thread(target=daemon.request, args=({"cmd": "list", "all": True, "limit": 30}, UID, [GID]))
        for _ in range(2)]
for t_ in both:
    t_.start()
for t_ in both:
    t_.join()
seen.append(("on before, two lists at once", gc.isenabled()))
for gid in ("x", None, 10 ** 12):
    daemon.request({"cmd": "show", "id": gid}, UID, [GID])
seen.append(("on before, show of no group", gc.isenabled()))
check("f6_collector_left_as_found: the cyclic collector is on after every request that found it on, off after one "
      "that found it off", on_after and seen == [("off before, list", False), ("on before, two lists at once", True),
                                                ("on before, show of no group", True)], "%s; %s" % (on_after, seen))
print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
