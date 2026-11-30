#!/usr/bin/env python3
"""Linux engine: a go-back to a clock time typed right after files were made keeps them (lane clock-names-1127, his
W37/W41; limits.html "A go-back to a clock time run right after a big burst of changes left 8 small files missing").

The XB8 break case (11-26, VM 115, no wait): an 800 MB file, 5,000 small files and last a docs folder of 8 small files
were made, the time was read, and seconds later the docs folder was deleted with everything else.  `sk back @time` put
back 5,001 files and 12 folders and left the 8 docs files missing, named nowhere.  Cause (measured on VM 115, main
1f13c1d, 6 runs, lane clock-names-1127): a create line's time is the file's own stamp moved on by SLACK (two coarse
ticks, 8 ms; see daemon.SLACK), and with the service behind (a burst) it is exactly that; the last docs line landed 3.2
to 12.3 ms before the time read, so a run a few ms faster stamped them after it.  The go-back then took each for a file
made after the time and gone again: nothing to put back, nothing to name.  Runs disagreed because that margin moves by
a few ms from run to run.

Now (L3, pick's "edge" and run_undo, EDGE_WHY in skd/daemon.py): every line less than SLACK after T, or after its "lo",
may come before T.  A file made there is not taken away, its later delete is put back, and the reply names it
NOT CHECKED (the go-back ends with an error code).  This lane first did it its own way (made_near, a "near" row in the
reply, exit 0); on the rebase onto main the two answered the same case, so main's wording is the one kept.

Checks: near-gone (made 0 ms before T, the service behind, deleted 1 s later: put back, exact bytes, named NOT
CHECKED), near-kept (made just before T and still there: not cleared away), far-after (made 30 ms after T, deleted: not
put back, not named; still a file made after the time), far-before (made 50 ms before T: put back as always, no note),
near-quickgone (XB8D's shape: made just before T, deleted within a ms of T, inside the window: put back),
far-before-quickgone (made 50 ms before T, deleted within a ms after it: put back, and the delete named NOT CHECKED, as
main's e3), other-user (an ordinary user going back over a stretch is not told of another person's file there; their
own is named).  near-reply asks the service's own request path (handle_ctl undo, a preview) and needs the NOT CHECKED
row in the reply.  SABOTAGE turns off pick's "edge" mark in a copy of skd/ and needs near-gone and near-reply to fail
while far-before passes.  CONTROL: main 1f13c1d's skd/ (SK_NEARTIME_MAIN, before L3) fails near-gone, near-kept and
near-quickgone and passes far-after and far-before; CONTROL 2: 1cb0f59, this lane's first try (every line up to
T + SLACK left out), fails near-quickgone.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py on_create, name_gone, journal, pick, run_undo.  STAND-IN: the disk
(a temp folder, as tests/dblines/check-back-at-time-linux.py; files opened by path, not by handle), the service being behind (the create is handled SLACK
after it was made), a small file's kept copy (put in the store by hand, as the service does on its close)."""
import json, os, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.abspath(os.path.join(HERE, "..", ".."))
SKD = os.environ.get("SK_NEARTIME_SKD") or os.path.join(R, "skd")
MAIN = os.environ.get("SK_NEARTIME_MAIN") or "1f13c1d"
sys.path.insert(0, SKD)
import daemon      # noqa: E402
import sysx as X   # noqa: E402

CHILD = os.environ.get("SK_NEARTIME_ROLE") == "control"
fails = []


def check(name, ok, detail=""):
    if CHILD:
        print("RESULT %s %s" % (name.split(":")[0], "PASSED" if ok else ("FAILED " + detail)[:220]), flush=True)
        return
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="sk-near.", dir=os.environ.get("SK_NEARTIME_TMP"))
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.makedirs(MNT + "/home")


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    packs = {}

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def write_all(self, fd, data):
        os.write(fd, data)


import threading                               # noqa: E402
REALFS = next(v for v in vars(daemon).values() if isinstance(v, type) and "pack_put" in vars(v))
FakeFS.pack_put, FakeFS.pack_get = REALFS.pack_put, REALFS.pack_get     # the real packs, in the temp store
FakeFS.pack_lock, FakeFS.pack_n, FakeFS.pack_fd, FakeFS.pack_off = threading.Lock(), None, None, 0
FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.all_fs = {FS.tag: FS} if hasattr(daemon.S, "all_fs") else None
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
S = daemon.S
S.idle_at = time.time() - 1000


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
daemon.log = lambda *a, **k: None
daemon.lease_want = lambda *a, **k: None
daemon.dir_seen = lambda fs, D: None
daemon.folder_changed = lambda fs, D: os.stat(MNT + "/home").st_ctime     # STAND-IN: the folder by path, not by handle
PATHS = {}                                     # STAND-IN: open_by_handle_at needs root; the files are opened by path
REAL_OPEN_HANDLE = X.open_handle


def open_by_path(mfd, h, flags=os.O_RDONLY | os.O_CLOEXEC):
    p = PATHS.get(FS.tag + bytes(h))
    if p is None:
        return REAL_OPEN_HANDLE(mfd, h, flags)
    return os.open(p, flags)


X.open_handle = open_by_path
UID = os.getuid()
CRED = (UID, [os.getgid()])
NEXT = [100]
D = FS.tag + X.handle_of(path=MNT + "/home")
S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]


def keep(name, data):
    oid = "%s%d" % (name.replace(".", ""), NEXT[0])
    NEXT[0] += 1
    with open("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), "wb") as f:
        f.write(data)
    return "o:" + oid


def made(tag, behind):
    """A small file written now and handled `behind` s later (the service catching up after a burst). -> (path, data, hk)"""
    p = "%s/home/%s.txt" % (MNT, tag)
    data = ("file %s\nline two\n" % tag).encode()
    with open(p, "wb") as f:
        f.write(data)
    hk = FS.tag + X.handle_of(path=p)
    PATHS[hk] = p
    w0 = time.time()
    return p, data, hk, w0


def handle(tag, p, data, hk, behind, w0):
    while time.time() < w0 + behind:
        pass
    daemon.on_create(FS, D, tag + ".txt", hk, None)
    st = os.stat(p)
    S.small[hk] = (keep(tag, data), st.st_size, st.st_mtime_ns)      # the copy the service keeps on its close


def gone(tag, p, hk):
    os.unlink(p)
    daemon.name_gone(FS, D, tag + ".txt", hk, None)


def edge_row(rep):
    """The reply's NOT CHECKED rows for lines closer to T than the clock can tell apart (EDGE_WHY), as one note, or
    None: {"say": every such path and why, "names": the paths}"""
    rs = [x for x in (rep or {}).get("not_restored") or []
          if "NOT CHECKED" in (x.get("why") or "") and "clock can tell apart" in (x.get("why") or "")]
    if not rs:
        return None
    return {"say": "; ".join("%s: %s" % (x.get("path"), x.get("why")) for x in rs), "names": [x.get("path") for x in rs]}


def back(T, uid=UID):
    req = {"cmd": "back", "t": T}
    sel, label, gids, dbt = daemon.pick(req, uid)
    rep = daemon.run_undo(sel, (uid, CRED[1]), label)
    return rep, edge_row(rep)


def line_of(p, op):
    return [e for e in read_j() if e.get("path") == p and e["op"] == op][-1]


def rd(p):
    try:
        return open(p, "rb").read()
    except OSError:
        return None


def edge_T(p):
    """T for a file made "just before T": half a SLACK after the file's own stamp, read the way on_create reads it
    (its birth time, else its ctime).  Its create line (stamp + SLACK, the service behind) then lands SLACK/2 after T
    whatever the scheduler does between the write and this read.  T read from the wall clock after the write left
    the line before T whenever the run was held up longer than SLACK less the clock's lag between the write and that
    read (30 Nov final suite on 91728de: CONTROL saw main 1f13c1d pass near-kept; it passed twice alone).  The file
    is still made before T: its stamp is SLACK/2 before it."""
    fd = os.open(p, os.O_RDONLY | os.O_CLOEXEC)
    try:
        bt = getattr(X, "btime", lambda fd: None)(fd)
        st = os.fstat(fd)
    finally:
        os.close(fd)
    return (bt or st.st_ctime) + daemon.SLACK / 2


# near-gone: XB8's shape.  Made, T read at once (in the same breath), the service SLACK behind; deleted 1 s later.
# T is set from the file's own stamp (edge_T), not read from the clock, so the case cannot flake under load.
p, data, hk, w0 = made("neargone", 0)
T = edge_T(p)
handle("neargone", p, data, hk, daemon.SLACK * 1.5, w0)
time.sleep(1.0)
gone("neargone", p, hk)
c = line_of(p, "create")
rep, row = back(T)
check("near-gone: made just before T (its line %+.1f ms after T), deleted 1 s later: put back exact, named NOT CHECKED"
      % ((c["t"] - T) * 1000), rd(p) == data and bool(row) and p in row["say"],
      "line - T %+.1f ms, back %s, reply line %s, not_restored %s" % ((c["t"] - T) * 1000, rd(p) == data,
                                                                     (row or {}).get("say"), rep.get("not_restored")))

# near-reply: the same shape asked through the service's own request path (handle_ctl "undo", a preview), the way
# `sk back` asks: the reply itself names the file NOT CHECKED.
try:
    p7, data7, hk7, w7 = made("nearreply", 0)
    Tr = edge_T(p7)
    handle("nearreply", p7, data7, hk7, daemon.SLACK * 1.5, w7)
    time.sleep(1.0)
    gone("nearreply", p7, hk7)
    rep7 = daemon.handle_ctl("undo", ({"cmd": "back", "t": Tr, "dry": True}, CRED))
    near7 = edge_row(rep7)
    check("near-reply: the preview reply (handle_ctl undo) names the file NOT CHECKED",
          bool(near7) and p7 in near7["names"], "not_restored %s" % (rep7.get("not_restored"),))
except Exception as ex:
    check("near-reply: the preview reply (handle_ctl undo) names the file NOT CHECKED", False,
          "exception %s: %s" % (type(ex).__name__, ex))


# near-kept: made just before T and still there when the go-back runs: never cleared away
p2, data2, hk2, w2 = made("nearkept", 0)
T2 = edge_T(p2)
handle("nearkept", p2, data2, hk2, daemon.SLACK * 1.5, w2)
time.sleep(0.2)
rep2, row2 = back(T2)
check("near-kept: made just before T, still there: not cleared away", rd(p2) == data2,
      "there %s, removed %s" % (rd(p2) is not None, rep2.get("removed")))

# far-after: made 30 ms after T (read before it), deleted: a file made after the time, as before: nothing put back,
# nothing named
T3 = time.time()
time.sleep(0.03)
p3, data3, hk3, w3 = made("farafter", 0)
handle("farafter", p3, data3, hk3, 0, w3)
time.sleep(0.2)
gone("farafter", p3, hk3)
rep3, row3 = back(T3)
check("far-after: made 30 ms after T, deleted: not put back, no note", rd(p3) is None and not row3,
      "there %s, note %s" % (rd(p3) is not None, (row3 or {}).get("say")))

# far-before: made 50 ms before T, deleted after: put back, no note
p4, data4, hk4, w4 = made("farbefore", 0)
handle("farbefore", p4, data4, hk4, 0, w4)
time.sleep(0.05)
T4 = time.time()
time.sleep(0.2)
gone("farbefore", p4, hk4)
rep4, row4 = back(T4)
check("far-before: made 50 ms before T, deleted after: put back, no note", rd(p4) == data4 and not row4,
      "back %s, note %s" % (rd(p4) == data4, (row4 or {}).get("say")))

# near-quickgone: XB8D's shape: made just before T, its line just after T, and
# deleted within a ms or two of T, inside the SLACK window: put back (1cb0f59 left out every line of it up to T + SLACK,
# the delete too, so it was neither put back nor named)
for k in range(5):            # under load the delete can land past T + SLACK: then the window is not tried; make it again
    p5, data5, hk5, w5 = made("nearquick%d" % k, 0)
    T5 = time.time()
    handle("nearquick%d" % k, p5, data5, hk5, 0, w5)
    gone("nearquick%d" % k, p5, hk5)
    c5, g5 = line_of(p5, "create"), line_of(p5, "delete")
    if T5 < c5["t"] < g5["t"] <= T5 + daemon.SLACK / 2:
        break
rep5, row5 = back(T5)
check("near-quickgone: made just before T, deleted %.1f ms after T (inside the window): put back exact"
      % ((g5["t"] - T5) * 1000), rd(p5) == data5 and g5["t"] <= T5 + daemon.SLACK,
      "create - T %+.2f ms, delete - T %+.2f ms, back %s, not_restored %s"
      % ((c5["t"] - T5) * 1000, (g5["t"] - T5) * 1000, rd(p5) == data5, rep5.get("not_restored")))

# far-before-quickgone: made 50 ms before T, deleted within a ms of T: put back, and the delete named NOT CHECKED (it
# may have come before T: main's e3, row l1 of 22 Nov); its making line is far before T, so it is no "made" row
p6, data6, hk6, w6 = made("farquick", 0)
handle("farquick", p6, data6, hk6, 0, w6)
time.sleep(0.05)
T6 = time.time()
gone("farquick", p6, hk6)
g6 = line_of(p6, "delete")
doubt6 = g6.get("lo", g6["t"] - daemon.SLACK) <= T6     # under load the delete can land past the window: then no note
rep6, row6 = back(T6)
check("far-before-quickgone: made 50 ms before T, deleted %.1f ms after T: put back, the delete named NOT CHECKED"
      " when inside the window" % ((g6["t"] - T6) * 1000),
      rd(p6) == data6 and (bool(row6) and p6 in row6["names"] and "deleted at" in row6["say"]) == doubt6
      and not (row6 and "was made at" in row6["say"]),
      "in window %s, back %s, note %s" % (doubt6, rd(p6) == data6, (row6 or {}).get("say")))


def control_of(rev):
    """this check's cases on rev's skd/, in a child -> ({case: PASSED | FAILED ...}, rev has no L3 edge naming)"""
    t = subprocess.run(["git", "-C", R, "archive", "--format=tar", rev, "skd"], capture_output=True, timeout=60)
    if t.returncode:
        return {}, False
    d = tempfile.mkdtemp(prefix="sk-near-ctl.")
    try:
        subprocess.run(["tar", "-x", "-C", d], input=t.stdout, check=True)
        src = open(os.path.join(d, "skd", "daemon.py")).read()
        r = subprocess.run([sys.executable, os.path.abspath(__file__)], capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, SK_NEARTIME_ROLE="control", SK_NEARTIME_SKD=os.path.join(d, "skd")))
        import re
        return dict(re.findall(r"RESULT (\S+) (.*)", r.stdout)), "EDGE_WHY" not in src
    finally:
        shutil.rmtree(d, ignore_errors=True)


if not CHILD:
    # other-user: an ordinary user going back over a stretch (swept) is not told of another person's file made at the
    # edge; the same line as their own is named (the control that the row is not empty for another reason)
    try:
        po = MNT + "/home/otheruser.txt"
        rs = [daemon.run_undo([{"op": "create", "path": po, "t": time.time(), "n": 10 ** 9 + k, "uid": u, "edge": True,
                                "fs": MNT}], CRED, "time 0", swept=True, dry=True) for k, u in enumerate((UID + 1, UID))]
        o, m = [edge_row(r) or {"names": []} for r in rs]
        check("other-user: an ordinary user is not told of another person's file at the edge; their own is named",
              po not in o["names"] and po in m["names"], "other %s, own %s" % (o.get("say"), m.get("say")))
    except Exception as ex:
        check("other-user: an ordinary user is not told of another person's file at the edge; their own is named",
              False, "exception %s: %s" % (type(ex).__name__, ex))

    # CONTROL: main's skd/ runs the same cases in a child
    res, ok = control_of(MAIN)
    for k, v in sorted(res.items()):
        print("      control main %s %s %s" % (MAIN, k, v[:200]), flush=True)
    want_fail = ("near-gone", "near-kept", "near-quickgone")
    want_pass = ("far-after", "far-before")
    check("CONTROL: main %s fails near-gone, near-kept and near-quickgone, passes far-after and far-before [control fails]"
          % MAIN,
          ok and all(res.get(k, "").startswith("FAILED") for k in want_fail)
          and all(res.get(k) == "PASSED" for k in want_pass), "results %s" % res)
    # CONTROL 2: 1cb0f59, this lane's first try, left out every line up to T + SLACK
    FIRST = os.environ.get("SK_NEARTIME_FIRST") or "1cb0f59"
    res2, _ = control_of(FIRST)
    for k, v in sorted(res2.items()):
        print("      control first try %s %s %s" % (FIRST, k, v[:200]), flush=True)
    check("CONTROL: %s (all lines up to T + SLACK left out) fails near-quickgone [control fails]" % FIRST,
          res2.get("near-quickgone", "").startswith("FAILED"), "results %s" % res2)

    # SABOTAGE: pick's "edge" mark turned off (its `e["edge"] = True` -> `pass`) in a copy of this tree's skd/.
    # near-gone and near-reply must fail (the file is left gone, named nowhere) while far-before still passes: so the
    # cases above hang on that mark and on nothing else.
    import re
    sab = tempfile.mkdtemp(prefix="sk-near-sab.")
    try:
        shutil.copytree(SKD, os.path.join(sab, "skd"))
        dp = os.path.join(sab, "skd", "daemon.py")
        src = open(dp).read()
        new_src, nsub = re.subn(r'\n(\s+)e\["edge"\] = True[^\n]*', r"\n\1pass", src)
        open(dp, "w").write(new_src)
        r = subprocess.run([sys.executable, os.path.abspath(__file__)], capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, SK_NEARTIME_ROLE="control", SK_NEARTIME_SKD=os.path.join(sab, "skd")))
        sres = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    finally:
        shutil.rmtree(sab, ignore_errors=True)
    for k, v in sorted(sres.items()):
        print("      sabotage %s %s" % (k, v[:200]), flush=True)
    check("SABOTAGE: pick's edge mark switched off fails near-gone and near-reply, far-before still passes [control fails]",
          nsub == 1 and sres.get("near-reply", "").startswith("FAILED") and sres.get("near-gone", "").startswith("FAILED")
          and sres.get("far-before") == "PASSED",
          "substitutions %d, results %s" % (nsub, sres))

shutil.rmtree(W, ignore_errors=True)
if not CHILD:
    print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
    sys.exit(1 if fails else 0)
