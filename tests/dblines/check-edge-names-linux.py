#!/usr/bin/env python3
"""Linux engine, L3 (Duet's audit, 28 Nov): `sk back @T` and a change closer to T than the disk's clock can tell apart.

A diary line's time is the file's own stamp moved on by SLACK (two clock ticks, see SLACK in skd/daemon.py), because
the stamp is up to a tick early.  So a change made a few ms BEFORE T has a line a few ms AFTER T, and the go-back
undid it as if it came after: a file made 0.2 to 5.1 ms before T was taken away, and one of those deleted later stayed
gone (its make and delete were left out as a pair that never existed), named nowhere, exit 0.

e1  a file made SLACK*0.4 after T by its line (may be before T) and still there: not taken away, named NOT CHECKED
e2  the storm case: made SLACK*0.4 after T by its line, deleted 0.3 s later: put back from its kept copy, and named
e3  a delete whose line is in the same breath as T (row l1, 22 Nov): still put back as before, and now named
e4  no false alarm: a file made 3 SLACKs + 50 ms after T is taken away as before, nothing named
e5  the window shrunk: a line whose queue was empty after T ("lo", written by journal) is not in doubt: taken away,
    nothing named
e6  the exit code: the reply with an e1 row ends not 0 (cli.after_report)
e6b the exit code after a go-back that did put e2's file back and named it: 1, in words and under --json
e7  the dry run (`sk back T --dry-run`): the same storm case is named NOT CHECKED in the plan, and nothing is put
    back
t1  (gate eog, 30 Nov) a file of the caller's own that a program was writing to across T, whose folder is gone now:
    as an ordinary user it is named, and no "in folders you cannot open" row is made (needs a uid that is not 0)
t2  the guard: the same with the line owned by another uid: counted, never named
    CONTROL for t1/t2: on 590d06c t1's two rows fail (the torn loop used named()); t2 passes on both.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, pick, run_undo, net_out, Undoer.create / delete,
name_gone), skd/cli.py (after_report).  STAND-IN: the disk (a small FS object over a temp folder, as in
check-back-at-time-linux.py), the coarse clock (a stat whose changed-time is 5 ms early), no fanotify.
CONTROL: on main before this commit e1, e2, e3's name, e5's "lo" and e6 fail; e3's put-back and e4 pass on both.
"""
import contextlib, io, json, os, sys, tempfile, time, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X
import cli

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="edge.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
HOME = MNT + "/home"
os.makedirs(HOME)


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
S = daemon.S
S.fss = [FS]
S.by_dev = {FS.dev: FS}
S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
S.watching = True
FAR = time.time() - 100000
S.idle_at = FAR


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
UID = os.getuid()
CRED = (UID, [os.getgid()])
SL = daemon.SLACK
LAG = 0.005
NEXT = [100]
real_tracker_stat = daemon.tracker_stat


class Lagged:
    """A stat whose changed-time is the coarse clock: LAG behind the moment this is read (as check-back-at-time)."""
    def __init__(self, st):
        for k in ("st_nlink", "st_mode", "st_uid", "st_gid", "st_size", "st_mtime_ns", "st_ino", "st_dev"):
            setattr(self, k, getattr(st, k))
        self.st_mtime = st.st_mtime
        self.st_ctime = time.time() - LAG
        self.st_ctime_ns = int(self.st_ctime * 1e9)


daemon.tracker_stat = lambda fs, hx: (lambda s: Lagged(s) if s is not None else None)(real_tracker_stat(fs, hx))
daemon.folder_changed = lambda fs, D: time.time() - LAG
D_HOME = FS.tag + X.handle_of(path=HOME)
S.dirs[D_HOME] = [None, HOME, True, os.stat(HOME).st_mtime_ns]


def fresh():
    """Each case its own diary: the lines of one case are not gone back over in the next."""
    os.ftruncate(S.jfd, 0)
    S.idle_at = FAR


def keep(name, data):
    oid = "%s%d" % (name.replace(".", ""), NEXT[0])
    NEXT[0] += 1
    with open("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), "wb") as f:
        f.write(data)
    return "o:" + oid


def made_file(name, t):
    """A real file, and its create line written with diary time t (what the service writes for it)."""
    p = HOME + "/" + name
    data = os.urandom(6000)
    with open(p, "wb") as f:
        f.write(data)
    hx = X.handle_of(path=p).hex()
    hk = FS.tag + bytes.fromhex(hx)
    S.files[hk] = (0o100644, UID, os.getgid())
    st = os.stat(p)
    S.small[hk] = (keep(name, data), st.st_size, st.st_mtime_ns)
    S.names[(D_HOME, name)] = hk
    e = daemon.journal("create", p, None, t=t, fs=MNT, h=hx, uid=UID)
    return p, data, hk, e


def delete_now(name, hk):
    """The unlink and the service handling it at once (name_gone writes the delete line, from the lagged stat)."""
    os.unlink(HOME + "/" + name)
    n0 = len(read_j())
    daemon.name_gone(FS, D_HOME, name, hk, None)
    return [x for x in read_j()[n0:] if x["op"] == "delete"][-1]


def back(T, dry=False):
    sel, label, gids, dbt = daemon.pick({"cmd": "back", "t": T}, UID)
    rep = daemon.run_undo(sel, CRED, label, dry=dry)
    return rep


def rows(rep, p):
    return [x.get("why") or "" for x in rep.get("not_restored") or [] if x.get("path") == p]


def nc(rep, p):
    return any("NOT CHECKED" in w and "clock can tell apart" in w for w in rows(rep, p))


def wait_past(t):
    while time.time() <= t + 0.002:
        time.sleep(0.002)


# e1: made, by its line, SLACK*0.4 after T, and still there
fresh()
T = time.time()
wait_past(T + SL)
p1, d1, hk1, l1 = made_file("e1.txt", T + SL * 0.4)
r1 = back(T)
check("e1_made_in_doubt_kept: a file whose create line is %.1f ms after T (SLACK %.1f ms) is not taken away"
      % (SL * 400, SL * 1000), os.path.exists(p1) and open(p1, "rb").read() == d1, "rep %s" % {k: r1.get(k) for k in ("ok", "removed", "not_restored")})
check("e1_named: it is named NOT CHECKED", nc(r1, p1), "%s" % rows(r1, p1))
buf = io.StringIO()
with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
    try:
        code = cli.after_report(cli.Ctx(False), r1)
    except Exception as ex:
        code = "exc %r" % (ex,)
check("e6_exit_not_0: the go-back with that row ends not 0", code not in (0, None) and not str(code).startswith("exc"),
      "exit %s: %s" % (code, buf.getvalue()[-300:].replace("\n", " | ")))

# e2: the storm case: made SLACK*0.4 after T by its line, deleted 0.3 s later
fresh()
T = time.time()
wait_past(T + SL)
p2, d2, hk2, l2 = made_file("e2.txt", T + SL * 0.4)
time.sleep(0.3)
dl2 = delete_now("e2.txt", hk2)
r2 = back(T)
check("e2_storm_put_back: made just before T by its line, deleted after it: put back from its kept copy",
      os.path.exists(p2) and open(p2, "rb").read() == d2, "delete line %s rep %s" % (
          {k: dl2.get(k) for k in ("t", "obj", "lost")}, {k: r2.get(k) for k in ("ok", "not_restored")}))
check("e2_storm_named: and named NOT CHECKED", nc(r2, p2), "%s" % rows(r2, p2))
codes = []
for as_json in (False, True):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            codes.append(cli.after_report(cli.Ctx(as_json), r2))
        except Exception as ex:
            codes.append("exc %r" % (ex,))
check("e6b_exit_1_after_put_back: a go-back that put the file back and named it ends 1 (words, --json)",
      codes == [1, 1] and (r2.get("restored") or 0) >= 1, "exits %s restored %s" % (codes, r2.get("restored")))

# e3: a delete in the same breath as T (row l1, 22 Nov): put back as before, and named
fresh()
p3 = HOME + "/e3.txt"
d3 = os.urandom(6000)
with open(p3, "wb") as f:
    f.write(d3)
os.utime(p3, ns=(int((time.time() - 3600) * 1e9),) * 2)
hx3 = X.handle_of(path=p3).hex()
hk3 = FS.tag + bytes.fromhex(hx3)
S.files[hk3] = (0o100644, UID, os.getgid())
st3 = os.stat(p3)
S.small[hk3] = (keep("e3.txt", d3), st3.st_size, st3.st_mtime_ns)
S.names[(D_HOME, "e3.txt")] = hk3
T = time.time()
dl3 = delete_now("e3.txt", hk3)
wait_past(dl3["t"])
r3 = back(T)
check("e3_same_breath_put_back: a delete in the same breath as T is put back, as since 22 Nov",
      os.path.exists(p3) and open(p3, "rb").read() == d3, "line.t - T %+.2f ms rep %s" % (
          (dl3["t"] - T) * 1000, {k: r3.get(k) for k in ("ok", "not_restored")}))
check("e3_same_breath_named: and named NOT CHECKED (it may have been deleted before T)", nc(r3, p3), "%s" % rows(r3, p3))

# e4: no false alarm: made well after T
fresh()
T = time.time()
wait_past(T + SL * 3 + 0.05)
p4, d4, hk4, l4 = made_file("e4.txt", T + SL * 3 + 0.05)
r4 = back(T)
check("e4_after_taken_away: a file made 3 SLACKs + 50 ms after T is taken away, nothing named",
      not os.path.exists(p4) and not rows(r4, p4), "exists %s rows %s" % (os.path.exists(p4), rows(r4, p4)))

# e5: the window shrunk: the queue was last empty after T, so the change came after T
fresh()
T = time.time()
wait_past(T + SL)
S.idle_at = T + SL * 0.1
p5, d5, hk5, l5 = made_file("e5.txt", T + SL * 0.4)
S.idle_at = FAR
check("e5_lo_written: the create line carries \"lo\", the last moment the queue was empty",
      abs(l5.get("lo", 0) - (T + SL * 0.1)) < 0.001, "line %s" % l5)
r5 = back(T)
check("e5_not_in_doubt: so it is taken away, nothing named", not os.path.exists(p5) and not rows(r5, p5),
      "exists %s rows %s" % (os.path.exists(p5), rows(r5, p5)))

# e7: the dry run of the storm case: named in the plan, nothing put back
fresh()
T = time.time()
wait_past(T + SL)
p7, d7, hk7, l7 = made_file("e7.txt", T + SL * 0.4)
time.sleep(0.3)
delete_now("e7.txt", hk7)
r7 = back(T, dry=True)
check("e7_dry_changes_nothing: the dry run puts nothing back", r7.get("dry") is True and not os.path.exists(p7),
      "dry %r exists %s" % (r7.get("dry"), os.path.exists(p7)))
check("e7_dry_named: and names the file NOT CHECKED, as the go-back itself would", nc(r7, p7), "%s" % rows(r7, p7))


def torn_gone(folder, uid):
    """A file in its own folder, a change line for it that began before T (since) and was written down after it
    (a torn change), then the folder removed, and a go-back to T as this caller."""
    fresh()
    d = HOME + "/" + folder
    os.makedirs(d)
    p = d + "/log.txt"
    with open(p, "wb") as f:
        f.write(os.urandom(3000))
    hx = X.handle_of(path=p).hex()
    T = time.time()
    t = T + SL * 3 + 0.05
    wait_past(t)
    daemon.journal("change", p, None, t=t, fs=MNT, h=hx, uid=uid, since=round(T - 1, 4))
    shutil.rmtree(d)
    return p, back(T)


def hid(rep):
    return [x.get("path") for x in rep.get("not_restored") or [] if "cannot open" in str(x.get("path"))]


def torn_named(rep, p):
    return any("had it open" in w or "still being made" in w for w in rows(rep, p))


if UID == 0:
    print("skip t1_torn_own_gone_named, t1_no_cannot_open_row, t2_other_torn_counted: run as root; these are "
          "the ordinary-user case (run as uid 1000)", flush=True)
else:
    pt1, rt1 = torn_gone("tproj", UID)
    check("t1_torn_own_gone_named: uid %d, own file written across T, its folder gone: named" % UID,
          torn_named(rt1, pt1), "rows %s" % (rt1.get("not_restored"),))
    check("t1_no_cannot_open_row: and no \"in folders you cannot open\" row", not hid(rt1), "%s" % hid(rt1))
    pt2, rt2 = torn_gone("oproj", UID + 1)
    check("t2_other_torn_counted: the same line owned by uid %d: not named, counted" % (UID + 1),
          not rows(rt2, pt2) and len(hid(rt2)) == 1, "rows %s" % (rt2.get("not_restored"),))

daemon.tracker_stat = real_tracker_stat
shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
