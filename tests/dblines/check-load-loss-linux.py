#!/usr/bin/env python3
"""Linux engine, load loss (VM 115, 27 Nov): with the host busy the service fell seconds behind a test's setup, a
folder open was let through after the gate's 5 s, `rm -rf` emptied 5,000 files the service had not looked at yet, and
when it got to their "made" events they were gone.  Each became a made-and-gone pair of lines stamped after the time
asked for, so a go-back to before the rm put back 1 of 5,021, named none of the rest, and nothing in the diary said
that anything had been missed.

l1  behind: files made, the time read, then the files gone, all while the events wait unread for over a second; then
    the service reads them.  The diary gets a "missed" gap line for the folder; a real go-back to that time says ok
    false, names the folder with NOT CHECKED, and sk's exit code is not 0; the plan (preview) names it too
l2  caught up: a scratch file made and gone between two quick reads (the queue was empty a moment before) is not
    shown by sk status as a time it fell behind, and a go-back to a time before it is ok, exit 0, nothing named
l3  behind, but the time asked for is before the last moment nothing was waiting: the things found gone were made
    after it, so the go-back is ok, exit 0 (no false alarm)
l4  a folder made and gone unseen, with files in it: the events for the files (in a folder the service never saw) are
    counted, and the go-back names the parent folder
l5  the kernel's own "events were dropped" record: a "missed" line for the whole disk, and a go-back over it names it
l6  --only on a file inside the folder: still named
l7  sk status lists the stretch under "Times it fell behind" (the reply's rows and the printed words), and after a
    restart it is read back as such, not as a time the service was not running
l8  (Duet's read, 27 Nov) the handle of a folder will not open (any error but "gone") while its name is still there:
    it is taken as alive by its name (a mkdir line, known as a folder), so the file made in it gets its own line
    instead of being dropped with everything else under a folder never known
l9  (Duet's read) an event that cannot be handled at all (an exception) gives a "missed" line for its disk, and a
    go-back over it names the disk, exit not 0
l10 (VM 115, 28 Nov) behind, and the things found gone were made AFTER the time asked for (XB8D's 500 scratch
    files): the queue was sampled after that time (the qwatch thread), so their own moment is after it; the line is
    written, but a go-back to that time is ok, exit 0, nothing named (fix a said NOT CHECKED for 500 things here)
l11 one read holding 10 things queued before the time asked for and 10 after it, all found gone: each event gets the
    moment of its own place in the stream, so the go-back names the folder with "10 things", not 20
l12 (VM 115, 28 Nov, Duet's repro under load) a short lag: files made before the time asked for, gone after it, and
    read 0.25 s later (under the old 0.5 s, over the new 0.1 s): named, NOT CHECKED, exit not 0 (on 47d9134 91 of
    5,000 were lost and the line counted 29)
l14 (VM 115, 28 Nov, Duet's repro on a52cb62: 1,697 of 5,000 back, no line) caught up within 0.05 s: a file made
    before the time asked for and deleted just after it, read 0.05 s later: named, exit not 0
l13 a folder made and gone unseen with 30 files in it, one of them a folder with 5 more: the row counts the folder and
    everything made in it (36 things), not 1 (VM 115: "502 things" for 5,020 missing files)
l15 (gate F1, 28 Nov) the kernel's "events were dropped" record, and a go-back to a time 1.3 s before it, before the
    last read too: a dropped change may be to a thing that was there long before, so the disk is still named, exit
    not 0 (it said ok, exit 0, named nothing); a go-back to a time after the line's end does not name it
l16 (gate F1) an event that could not be handled, and a go-back to a time 1.3 s before it, before the last read: the
    disk is named, exit not 0 (it said ok, exit 0)
l17 (gate F1) an event that could not be handled whose disk is not known by its id: a "missed" line for every disk,
    and a go-back over it names the disk, exit not 0 (no line was written at all)
g1  the gate: a folder open whose 5 s are up while the service is still reading events (progress within the last
    gate_wait_seconds) keeps waiting; no gate timeout, no 15 s pause
g2  the gate: with no progress for gate_wait_seconds it is let through as before (a timeout, the pause), and the log
    says for how long no event was handled and where the events thread was
g3  the gate: progress or not, never past GATE_MAX
g5  (VM 115, 28 Nov) writing down what exists (the "snap" request) is put off while a folder open is held for us,
    and done when none is; while it is being written the gate does not time out (VM 115: a save of 11.3 s, no event
    handled, `rm -rf` let through, 5,020 files lost), and an open that came in during a save is not let through
    right after it as if no event had been handled all that time (VM 115: saves of 12 and 16 s, then 6 opens at once)
g4  (VM 115, 28 Nov) the gate during one long read: 60 events of 0.05 s each (3 s) with gate_wait_seconds at 1 s and
    the gate checked every 0.1 s from another thread (as the timer thread does): each event handled is progress, so
    the open waits through the read and is answered when the read is done; no timeout (fix b counted only whole
    reads and let it go part way)
l18 (gate F2, 28 Nov) with 50,000 made-and-gone things already kept, a folder made and gone unseen with 30 files in
    it: the row still counts the folder and all made in it (31 things); at 50,001 they were all cleared at once
g6  (gate, 28 Nov) the save of what exists with a folder open held all along: put off, but after SNAP_PUT_OFF_MAX
    (120 s) written anyway; right after, the next one is put off again

Each case runs in its own process and folder (this file, given the case name).  Runs on the Pi, no VM, no root.
REAL: skd/daemon.py (pump, parse_events in sysx, handle_event, on_create, name_gone, journal, pick, handle_ctl "undo",
run_undo, release_gate), skd/cli.py (after_report, for the exit code).  The files are real files on a real disk.
STAND-IN: the kernel's events channel is a pipe this test writes fanotify records into (the same bytes, FIONREAD real);
open_by_handle_at is a path table (WHERE); a file the kernel would no longer open is one taken out of WHERE and deleted.
CONTROL: on main 1f13c1d (SK_RT_TREE=<a 1f13c1d tree>) 21 of 26 fail (l1 l4-l9 l11 g1 g3 g4, and l10's line); l2 l3 g2 and
l10's "no false alarm" pass on both (main names nothing at all).  l12, l13 and g5 (28 Nov, second VM read) fail on
a52cb62; l14 fails on 81cfcb9 (MISS_SPAN 0.1 s).  On 47d9134 (fix a before each thing kept its own moment)
l10, l11's count and g4 fail: 22 ok, 4 failed.  g2_says_where fails on 4ba2fa5 (no log line); g5_not_let_go_after_save
fails on 991bba5 (the open is let through right after the save).  l15_overflow_any_time, l16_error_any_time and
l17_error_unknown_disk (gate F1) fail on the branch before the F1 commit; l15_after_end_not_named passes on both.  37 rows.
l18_many_ghosts_counted and both g6 rows fail on the branch before the F2 commit (ghosts cleared at 50,001; the save
put off for as long as the open is held).  40 rows.
"""
import subprocess
CASES = ("l1", "l2", "l3", "l4", "l5", "l6", "l7", "l8", "l9", "l10", "l11", "l12", "l13", "l14", "l15", "l16", "l17", "l18", "g1", "g2", "g3", "g4", "g5", "g6")
if len(__import__("sys").argv) < 2:
    import os as _o, sys as _s
    bad = []
    nok = 0
    for c in CASES:
        p = subprocess.run([_s.executable, _o.path.abspath(__file__), c], capture_output=True, text=True, timeout=600)
        out = p.stdout.strip().splitlines()
        lines = [l for l in out if l.startswith(("ok   ", "FAIL "))]
        for l in lines:
            print(l, flush=True)
            if l.startswith("ok   "):
                nok += 1
            else:
                bad.append(l[5:].split(":")[0])
        if p.returncode not in (0, 1) or not lines:
            bad.append(c + "_ran")
            print("FAIL %s_ran: the case did not finish (rc %s): %s" % (c, p.returncode, (p.stderr or "")[-600:]
                  .replace("\n", " | ")), flush=True)
    print("%d ok, %d failed%s" % (nok, len(bad), (": " + ", ".join(bad)) if bad else ""))
    _s.exit(1 if bad else 0)
CASE = __import__("sys").argv[1]

import contextlib, io, json, os, struct, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="loadloss.")
os.chmod(W, 0o755)
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"
H = MNT + "/home"
os.makedirs(H)
FSID = b"FSIDFSID"


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
    packs = {}
    skip = set()
    fsid = FSID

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
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
S = daemon.S
S.fss = [FS]
S.all_fs = [FS]
S.by_dev = {FS.dev: FS}
S.by_fsid = {FSID: FS}
S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
S.watching = True
S.idle_at = time.time() - 100000
S.started = time.time() - 1000
S.rules = [("/", (True, None))]
daemon.log = lambda *a, **k: None
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
daemon.MOD_FD = -1
PR, PW = os.pipe()                           # STAND-IN for the kernel's events channel
os.set_blocking(PR, False)
daemon.NOTIFY_FD = PR
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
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


def open_handle_stand_in(mfd, hbytes, flags=0):
    p = WHERE.get(FS.tag + hbytes)
    if p is None:
        raise OSError(116, "Stale file handle")      # what the kernel answers for a file that is gone (ESTALE)
    return os.open(p, flags)


X.open_handle = open_handle_stand_in


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def info(itype, h, name=None):
    """One fanotify info record: header, fsid, struct file_handle (bytes, type, f_handle), the name for DFID_NAME."""
    htype, fh = struct.unpack_from("<i", h, 0)[0], h[4:]
    body = FSID + struct.pack("<Ii", len(fh), htype) + fh
    if name is not None:
        body += os.fsencode(name) + b"\0"
    body += b"\0" * (-(4 + len(body)) % 4)
    return struct.pack("<BBH", itype, 0, 4 + len(body)) + body


def event(mask, dir_h, name, fid_h):
    infos = info(X.INFO_DFID_NAME, dir_h, name) + info(X.INFO_FID, fid_h)
    return X.META.pack(X.META.size + len(infos), 3, 0, X.META.size, mask, -1, 4242) + infos


def made(dir_h, name, fid_h, isdir=False):
    """What the kernel queues when a thing is made: a create, and for a file its close after writing."""
    m = X.FAN_CREATE | (X.FAN_ONDIR if isdir else 0)
    b = event(m, dir_h, name, fid_h)
    if not isdir:
        b += event(0x08, dir_h, name, fid_h)          # FAN_CLOSE_WRITE
    return b


def gone(dir_h, name, fid_h, isdir=False):
    return event(X.FAN_DELETE | (X.FAN_ONDIR if isdir else 0), dir_h, name, fid_h)


def hh(p):
    return X.handle_of(path=p)


def known_dir(p, parent):
    h = hh(p)
    D = FS.tag + h
    S.dirs[D] = [None if parent is None else FS.tag + hh(parent), p if parent is None else os.path.basename(p), True,
                 os.stat(p).st_mtime_ns]
    WHERE[D] = p
    return h, D


H_h, H_D = known_dir(H, None)
F = H + "/small"
os.makedirs(F)
F_h, F_D = known_dir(F, H)
S.names[(H_D, "small")] = F_D


def make_files(n, base=F):
    """Real files, made and written; each one's handle.  Then (the burst) deleted: gone before the service looks."""
    hs = []
    for i in range(n):
        p = "%s/f%04d.txt" % (base, i)
        with open(p, "wb") as f:
            f.write(b"x" * 300)
        hs.append(hh(p))
    return hs


def rm_files(n, base=F):
    for i in range(n):
        os.unlink("%s/f%04d.txt" % (base, i))


def empty_read():
    """The service reads the channel with nothing waiting (what its loop does while it sits idle)."""
    daemon.pump()


def feed(b):
    os.write(PW, b)


def drain_all():
    while X.queued_bytes(PR) > 0:
        daemon.pump()


import cli


def goback(req, dry=False):
    rep = daemon.handle_ctl("undo", (dict(req, dry=True) if dry else req, CRED))
    nr = rep.get("not_restored") or []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = cli.after_report(cli.Ctx(False), rep)
        except Exception as e:
            code = "exc %r" % (e,)
    named = [x for x in nr if "NOT CHECKED" in (x.get("why") or "") and "fell behind" in (x.get("why") or "")]
    return {"ok": rep.get("ok"), "named": [x.get("path") for x in named], "exit": code,
            "nr": [((x.get("path") or "")[-40:], (x.get("why") or "")[:90]) for x in nr][:6],
            "why": named[0].get("why") if named else None}


def missed_lines():
    return [{k: e.get(k) for k in ("n", "path", "frm", "to", "count")} for e in read_j()
            if e["op"] == "gap" and e.get("kind") == "missed"]


def nonzero(g):
    return g["exit"] not in (0, None) and not str(g["exit"]).startswith("exc")


def behind_burst(n=40, wait=1.2):
    """The load case: an empty read (caught up), then files made and the time read, the files gone, the events left
    unread for `wait` seconds (the service busy elsewhere), then read."""
    empty_read()
    t_empty = time.time()
    hs = make_files(n)
    feed(b"".join(made(F_h, "f%04d.txt" % i, h) for i, h in enumerate(hs)))
    time.sleep(0.05)
    T = time.time()
    time.sleep(0.05)
    rm_files(n)
    feed(b"".join(gone(F_h, "f%04d.txt" % i, h) for i, h in enumerate(hs)))
    time.sleep(wait)
    drain_all()
    return t_empty, T


def qwatch():
    """One sample of the channel, as the qwatch thread takes every QWATCH_S (none on a build without it)."""
    f = getattr(daemon, "qwatch_once", None)
    if f:
        f()


def made_named(names):
    hs = []
    for n in names:
        p = "%s/%s" % (F, n)
        with open(p, "wb") as f:
            f.write(b"y" * 300)
        hs.append(hh(p))
    return hs


if CASE == "l10":
    empty_read()
    time.sleep(0.03)
    T = time.time()
    time.sleep(0.03)
    qwatch()
    names = ["t%03d" % i for i in range(20)]
    hs = made_named(names)
    feed(b"".join(made(F_h, n, h) for n, h in zip(names, hs)))
    for n in names:
        os.unlink(F + "/" + n)
    feed(b"".join(gone(F_h, n, h) for n, h in zip(names, hs)))
    time.sleep(1.2)
    drain_all()
    ml = missed_lines()
    check("l10_line_written: the service was behind and found them gone: a \"missed\" line for the folder, from after "
          "the time asked for", len(ml) >= 1 and ml[0]["path"] == F and ml[0]["frm"] > T
          and sum(x["count"] for x in ml) == 20, "%s T %.3f" % (ml, T))
    g = goback({"cmd": "back", "t": T})
    check("l10_no_false_alarm: a go-back to the time before they were made is ok, exit 0, nothing named",
          g["ok"] is not False and g["named"] == [] and g["exit"] == 0, "%s" % g)
elif CASE == "l11":
    empty_read()
    na = ["a%03d" % i for i in range(10)]
    nb = ["b%03d" % i for i in range(10)]
    ha = made_named(na)
    feed(b"".join(made(F_h, n, h) for n, h in zip(na, ha)))
    time.sleep(0.03)
    qwatch()
    T = time.time()
    time.sleep(0.03)
    qwatch()
    hb = made_named(nb)
    feed(b"".join(made(F_h, n, h) for n, h in zip(nb, hb)))
    for n in na + nb:
        os.unlink(F + "/" + n)
    feed(b"".join(gone(F_h, n, h) for n, h in zip(na + nb, ha + hb)))
    time.sleep(1.2)
    reads = 0
    while X.queued_bytes(PR) > 0:
        daemon.pump()
        reads += 1
    ml = missed_lines()
    check("l11_one_read: all 20 found gone in one read, one line counting 20", reads == 1 and len(ml) == 1
          and ml[0]["count"] == 20, "reads %d %s" % (reads, ml))
    g = goback({"cmd": "back", "t": T})
    check("l11_counts_own_moment: the go-back names the folder with the 10 queued before the time asked for, not 20",
          g["named"] == [F] and nonzero(g) and bool(g["why"]) and "10 things" in g["why"], "%s" % g)
elif CASE == "l12":
    empty_read()
    names = ["s%03d" % i for i in range(20)]
    hs = made_named(names)
    feed(b"".join(made(F_h, n, h) for n, h in zip(names, hs)))
    qwatch()
    time.sleep(0.03)
    T = time.time()
    time.sleep(0.03)
    for n in names:
        os.unlink(F + "/" + n)
    feed(b"".join(gone(F_h, n, h) for n, h in zip(names, hs)))
    time.sleep(0.25)
    drain_all()
    g = goback({"cmd": "back", "t": T})
    check("l12_short_lag_named: 0.25 s behind, files made before the time asked for and gone after it: named with all "
          "20, exit not 0", g["named"] == [F] and nonzero(g) and bool(g["why"]) and "20 things" in g["why"], "%s" % g)
elif CASE == "l14":
    empty_read()
    p = F + "/last.txt"
    open(p, "wb").write(b"z" * 300)
    h = hh(p)
    feed(made(F_h, "last.txt", h))
    qwatch()
    time.sleep(0.015)
    T = time.time()
    os.unlink(p)
    feed(gone(F_h, "last.txt", h))
    time.sleep(0.05)
    drain_all()
    g = goback({"cmd": "back", "t": T})
    check("l14_quick_loss_named: made before the time asked for, gone just after it, the service 0.05 s behind: named, "
          "exit not 0", g["named"] == [F] and nonzero(g), "%s lines %s" % (g, missed_lines()))
elif CASE == "l13":
    empty_read()
    sub = F + "/gone"
    os.makedirs(sub + "/inner")
    sh, ih = hh(sub), hh(sub + "/inner")
    hs = make_files(29, sub)
    his = make_files(5, sub + "/inner")
    b = made(F_h, "gone", sh, isdir=True) + b"".join(made(sh, "f%04d.txt" % i, h) for i, h in enumerate(hs))
    b += made(sh, "inner", ih, isdir=True) + b"".join(made(ih, "f%04d.txt" % i, h) for i, h in enumerate(his))
    time.sleep(0.05)
    T = time.time()
    time.sleep(0.05)
    import shutil as _sh
    _sh.rmtree(sub)
    feed(b)
    time.sleep(1.2)
    drain_all()
    g = goback({"cmd": "back", "t": T})
    check("l13_counts_inside: the row for the parent counts the folder and all made in it, 36 things",
          g["named"] == [F] and bool(g["why"]) and "36 things" in g["why"], "%s" % (g["why"] or g))
elif CASE == "l1":
    t_empty, T = behind_burst()
    ml = missed_lines()
    check("l1_missed_line: things found gone after over a second behind give a \"missed\" gap line for the folder, "
          "from no later than the last empty read", len(ml) >= 1 and ml[0]["path"] == F and ml[0]["frm"] <= t_empty + 0.01
          and sum(x["count"] for x in ml) == 40, "%s" % ml)
    g = goback({"cmd": "back", "t": T})
    check("l1_goback_named: a real go-back to the time read inside the stretch says ok false, names the folder with "
          "NOT CHECKED, exit not 0", g["ok"] is False and g["named"] == [F] and nonzero(g), "%s" % g)
    check("l1_words: the reason says when, how many, and that they were not put back",
          bool(g["why"]) and "40 things" in g["why"] and "not put back" in g["why"], "%s" % g["why"])
    p = goback({"cmd": "back", "t": T}, dry=True)
    check("l1_plan_named: the plan for that go-back names it too", p["named"] == [F] and nonzero(p), "%s" % p)
elif CASE == "l2":
    T = time.time()
    time.sleep(0.05)
    empty_read()
    p = F + "/scratch.tmp"
    open(p, "wb").write(b"s" * 10)
    h = hh(p)
    os.unlink(p)
    feed(made(F_h, "scratch.tmp", h) + gone(F_h, "scratch.tmp", h))
    time.sleep(0.02)
    drain_all()
    ml = missed_lines()
    g = goback({"cmd": "back", "t": T})
    rows = daemon.missed_view(CRED) if hasattr(daemon, "missed_view") else []
    check("l2_not_shown_when_caught_up: a scratch file made and gone between two quick reads is not shown as a time it "
          "fell behind (sk status)", rows == [], "%s lines %s" % (rows, ml))
    check("l2_goback_ok: a go-back to before it is ok, exit 0, nothing named", g["ok"] and g["exit"] == 0 and not g["nr"],
          "%s" % g)
elif CASE == "l3":
    T = time.time()
    time.sleep(0.05)
    t_empty, _ = behind_burst()
    ml = missed_lines()
    g = goback({"cmd": "back", "t": T})
    check("l3_before_stretch_ok: a go-back to a time before the last empty read is ok, exit 0, nothing named",
          g["ok"] and g["exit"] == 0 and not g["named"], "%s; lines %s" % (g, ml))
elif CASE == "l4":
    empty_read()
    sub = F + "/sub"
    os.makedirs(sub)
    sh = hh(sub)
    hs = make_files(10, sub)
    b = made(F_h, "sub", sh, isdir=True) + b"".join(made(sh, "f%04d.txt" % i, h) for i, h in enumerate(hs))
    time.sleep(0.05)
    T = time.time()
    time.sleep(0.05)
    rm_files(10, sub)
    os.rmdir(sub)
    b += b"".join(gone(sh, "f%04d.txt" % i, h) for i, h in enumerate(hs)) + gone(F_h, "sub", sh, isdir=True)
    feed(b)
    time.sleep(1.2)
    n_ev = dict(S.stats)
    drain_all()
    st = {k: v for k, v in S.stats.items() if "folder" in k}
    check("l4_counted: the events for files in a folder the service never saw are counted, not dropped without a trace",
          sum(st.values()) >= 20, "%s" % st)
    g = goback({"cmd": "back", "t": T})
    check("l4_goback_named: a go-back to the time read names the parent folder, exit not 0",
          g["ok"] is False and F in g["named"] and nonzero(g), "%s" % g)
elif CASE == "l5":
    empty_read()
    time.sleep(0.05)
    T = time.time()
    feed(X.META.pack(X.META.size, 3, 0, X.META.size, X.FAN_Q_OVERFLOW, -1, 0))
    time.sleep(0.05)
    drain_all()
    ml = missed_lines()
    g = goback({"cmd": "back", "t": T})
    check("l5_overflow_line: the kernel's \"events were dropped\" gives a \"missed\" line for the whole disk",
          len(ml) == 1 and ml[0]["path"] is None, "%s" % ml)
    check("l5_goback_named: a go-back over it is not ok and names the disk, exit not 0",
          g["ok"] is False and any(MNT in (x or "") for x in g["named"]) and nonzero(g), "%s" % g)
elif CASE == "l6":
    t_empty, T = behind_burst()
    g = goback({"cmd": "back", "t": T, "only": F + "/f0003.txt"})
    check("l6_only_named: --only on a file inside the folder still names the folder, exit not 0",
          g["ok"] is False and g["named"] == [F] and nonzero(g), "%s" % g)
elif CASE == "l7":
    t_empty, T = behind_burst()
    rows = daemon.missed_view(CRED) if hasattr(daemon, "missed_view") else []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            cli.ask = lambda ctx, req: {"ok": True, "watching": True, "missed_detail": rows}
            cli.cmd_status(cli.Ctx(False), None)
        except Exception as e:
            print("exc %r" % (e,))
    said = buf.getvalue()
    check("l7_status_rows: the status reply holds the stretch (folder, from, to, count)",
          len(rows) == 1 and rows[0]["path"] == F and rows[0]["count"] == 40, "%s" % rows)
    check("l7_status_words: sk status prints it under \"Times it fell behind\", with the folder and NOT CHECKED",
          "Times it fell behind" in said and F in said and "40 things" in said and "NOT CHECKED" in said and "exc" not in said,
          said[-600:].replace("\n", " | "))
    os.close(S.jfd)
    S2 = daemon.State()
    S2.fss, S2.all_fs, S2.by_dev, S2.by_fsid, S2.rules, S2.watching = [FS], [FS], {FS.dev: FS}, {FSID: FS}, S.rules, True
    daemon.S = S2
    err = ""
    try:
        daemon.open_diary(FS)
    except Exception as e:
        err = repr(e)
    check("l7_restart: after a restart the stretch is read back as fallen behind, not as a time it was not running",
          not err and not S2.gaps and len(getattr(S2, "missgaps", [])) == 1, "%s gaps %s missgaps %s"
          % (err, S2.gaps, list(getattr(S2, "missgaps", []))))
elif CASE == "l8":
    empty_read()
    sub = F + "/live"
    os.makedirs(sub)
    sh = hh(sub)
    WHERE.pop(FS.tag + sh, None)                   # its handle will not open (EMFILE, ENOMEM...): not gone, there
    p = sub + "/a.txt"
    open(p, "wb").write(b"a" * 100)
    ah = hh(p)
    WHERE[FS.tag + ah] = p
    feed(made(F_h, "live", sh, isdir=True) + made(sh, "a.txt", ah))
    drain_all()
    lines = [(e["op"], (e.get("path") or "")[len(H):]) for e in read_j() if (e.get("path") or "").startswith(sub)]
    check("l8_alive_by_name: the folder whose handle would not open is known by its name (a mkdir line), and the "
          "file made in it has its own create line", ("mkdir", "/small/live") in lines and ("create", "/small/live/a.txt")
          in lines and (FS.tag + sh) in S.dirs, "%s" % lines)
elif CASE == "l9":
    empty_read()
    time.sleep(0.05)
    T = time.time()
    real = daemon.on_create
    def boom(*a, **k):
        daemon.on_create = real
        raise RuntimeError("a bug")
    daemon.on_create = boom
    p = F + "/b.txt"
    open(p, "wb").write(b"b" * 100)
    bh = hh(p)
    WHERE[FS.tag + bh] = p
    feed(made(F_h, "b.txt", bh))
    time.sleep(0.05)
    drain_all()
    ml = missed_lines()
    g = goback({"cmd": "back", "t": T})
    check("l9_error_line: an event that could not be handled gives a \"missed\" line for its disk",
          len(ml) == 1 and ml[0]["path"] is None and S.stats["event_errors"] == 1, "%s errors %s" % (ml, S.stats["event_errors"]))
    check("l9_goback_named: a go-back over it is not ok and names the disk, exit not 0",
          g["ok"] is False and any(MNT in (x or "") for x in g["named"]) and nonzero(g), "%s" % g)
elif CASE == "l15":
    T = time.time()
    time.sleep(0.05)
    empty_read()
    time.sleep(1.3)                                # past the 1 s the moment of a dropped-events record is set back
    empty_read()
    feed(X.META.pack(X.META.size, 3, 0, X.META.size, X.FAN_Q_OVERFLOW, -1, 0))
    time.sleep(0.05)
    drain_all()
    ml = [e for e in read_j() if e["op"] == "gap" and e.get("kind") == "missed"]
    g = goback({"cmd": "back", "t": T})
    check("l15_overflow_any_time: a go-back to a time 1.3 s before the kernel's \"events were dropped\" record still "
          "names the disk, exit not 0", g["ok"] is False and any(MNT in (x or "") for x in g["named"]) and nonzero(g),
          "%s lines %s" % (g, [{k: e.get(k) for k in ("frm", "to", "count", "at", "any")} for e in ml]))
    time.sleep(0.05)
    T2 = time.time()                               # after the line's end: then a file is made, so there is a go-back
    time.sleep(0.05)
    empty_read()
    p = F + "/after.txt"
    open(p, "wb").write(b"e" * 100)
    eh = hh(p)
    WHERE[FS.tag + eh] = p
    feed(made(F_h, "after.txt", eh))
    drain_all()
    g2 = goback({"cmd": "back", "t": T2})
    check("l15_after_end_not_named: a go-back to a time after the line's end does not name the disk (no false alarm)",
          g2["named"] == [] and not str(g2["exit"]).startswith("exc"), "%s" % g2)
elif CASE == "l16":
    T = time.time()
    time.sleep(0.05)
    empty_read()
    time.sleep(1.3)
    empty_read()
    real = daemon.on_create
    def boom(*a, **k):
        daemon.on_create = real
        raise RuntimeError("a bug")
    daemon.on_create = boom
    p = F + "/c.txt"
    open(p, "wb").write(b"c" * 100)
    ch = hh(p)
    WHERE[FS.tag + ch] = p
    feed(made(F_h, "c.txt", ch))
    time.sleep(0.05)
    drain_all()
    ml = [e for e in read_j() if e["op"] == "gap" and e.get("kind") == "missed"]
    g = goback({"cmd": "back", "t": T})
    check("l16_error_any_time: an event that could not be handled, and a go-back to a time 1.3 s before it: the disk "
          "is named, exit not 0", g["ok"] is False and any(MNT in (x or "") for x in g["named"]) and nonzero(g)
          and S.stats["event_errors"] == 1, "%s errors %s lines %s" % (g, S.stats["event_errors"],
          [{k: e.get(k) for k in ("frm", "to", "count", "at", "any")} for e in ml]))
elif CASE == "l17":
    empty_read()
    time.sleep(0.05)
    T = time.time()
    real = daemon.handle_event
    def boom(*a, **k):
        daemon.handle_event = real
        raise RuntimeError("a bug")
    daemon.handle_event = boom
    p = F + "/d.txt"
    open(p, "wb").write(b"d" * 100)
    dh = hh(p)
    feed(made(F_h, "d.txt", dh).replace(FSID, b"ZZZZZZZZ"))   # a disk the service does not know by this id
    time.sleep(0.05)
    drain_all()
    ml = missed_lines()
    g = goback({"cmd": "back", "t": T})
    check("l17_error_unknown_disk: an event that could not be handled, its disk not known by its id: a \"missed\" line "
          "for the disk, and a go-back over it names it, exit not 0", len(ml) >= 1 and g["ok"] is False
          and any(MNT in (x or "") for x in g["named"]) and nonzero(g),
          "%s errors %s lines %s" % (g, S.stats["event_errors"], ml))
elif CASE == "l18":
    empty_read()
    now0 = time.time()
    for i in range(50000):                         # already kept, all young (inside the go-back window)
        S.ghosts[b"\x00junk%07d" % i] = ("/nowhere/%d" % i, F_D, now0)
    sub = F + "/gone"
    os.makedirs(sub)
    sh = hh(sub)
    hs = make_files(30, sub)
    b = made(F_h, "gone", sh, isdir=True) + b"".join(made(sh, "f%04d.txt" % i, h) for i, h in enumerate(hs))
    time.sleep(0.05)
    T = time.time()
    time.sleep(0.05)
    import shutil as _sh
    _sh.rmtree(sub)
    feed(b)
    time.sleep(1.2)
    drain_all()
    g = goback({"cmd": "back", "t": T})
    check("l18_many_ghosts_counted: with 50,000 made-and-gone things already kept, a folder made and gone unseen with 30 "
          "files in it is still counted whole: 31 things, not 1", g["named"] == [F] and bool(g["why"])
          and "31 things" in g["why"], "%s; %d kept" % (g["why"] or g, len(S.ghosts)))
elif CASE == "g6":
    calls = []
    daemon.save_state = lambda: calls.append(time.monotonic()) or True
    daemon.answer = lambda fd, *a: None
    now = time.monotonic()
    daemon.GATE[:] = [(S.read_total + 10 ** 9, 77, now + 600.0, now)]   # a folder open held all along
    r1 = daemon.handle_ctl("snap", ())
    S.snap_put_off_since = time.monotonic() - 121.0                     # as if first put off 121 s ago
    r2 = daemon.handle_ctl("snap", ())
    n2 = len(calls)
    r3 = daemon.handle_ctl("snap", ())
    check("g6_written_after_max: with a folder open held all along the save is put off, but once it has been put off "
          "for 120 s it is written anyway", r1 is False and r2 is True and n2 == 1
          and getattr(daemon, "SNAP_PUT_OFF_MAX", None) == 120.0,
          "r1 %s r2 %s saves %d max %s" % (r1, r2, n2, getattr(daemon, "SNAP_PUT_OFF_MAX", None)))
    check("g6_put_off_again_after: right after that save the next one is put off again (the 120 s start over)",
          r3 is False and len(calls) == 1 and n2 == 1, "r3 %s saves %d" % (r3, len(calls)))
elif CASE == "g4":
    import threading
    answered = []
    daemon.answer = lambda fd, *a: answered.append(fd)
    daemon.CFG["gate_wait_seconds"] = 1
    real = daemon.handle_event
    daemon.handle_event = lambda *a, **k: time.sleep(0.05)
    empty_read()
    names = ["g%03d" % i for i in range(60)]
    b = b"".join(gone(F_h, n, hh(F)) for n in names)
    feed(b)
    now = time.monotonic()
    target = S.read_total + len(b)
    daemon.GATE[:] = [(target, 77, now + 1.0, now)]
    S.done_mono = now
    stop = [False]
    seen = []

    def checker():
        while not stop[0]:
            daemon.release_gate()
            seen.append((time.monotonic() - now, list(answered)))
            time.sleep(0.1)
    th = threading.Thread(target=checker, daemon=True)
    th.start()
    t1 = time.monotonic()
    daemon.pump()
    took = time.monotonic() - t1
    stop[0] = True
    th.join()
    daemon.handle_event = real
    to = S.stats["gate_timeouts"]
    early = [s_ for s_, a in seen if a and s_ < took - 0.05]
    check("g4_waits_through_long_read: one read of %d events took %.1f s with gate_wait_seconds 1: the open is answered "
          "only once the read is done, no timeout" % (len(names), took),
          took > 2.0 and to == 0 and answered == [77] and not early,
          "timeouts %s answered %s answered early at %s" % (to, answered, early[:1]))
elif CASE == "g5":
    calls = []
    daemon.save_state = lambda: calls.append(time.monotonic()) or True
    answered = []
    daemon.answer = lambda fd, *a: answered.append(fd)
    now = time.monotonic()
    daemon.GATE[:] = [(S.read_total + 10 ** 9, 77, now + 5.0, now)]
    r1 = daemon.handle_ctl("snap", ())
    held = list(calls)
    daemon.GATE[:] = []
    r2 = daemon.handle_ctl("snap", ())
    check("g5_snap_put_off: with a folder open held, the save is put off (not written); with none, it is written",
          held == [] and len(calls) == 1 and r2 is True, "while held %s, after %s, r1 %s r2 %s" % (held, calls, r1, r2))
    daemon.CFG["gate_wait_seconds"] = 1
    daemon.GATE[:] = [(S.read_total + 10 ** 9, 78, now - 1.0, now - 3.0)]
    S.done_mono = now - 3.0
    S.saving = True
    daemon.release_gate()
    a1 = list(answered)
    S.saving = False
    daemon.release_gate()
    check("g5_no_timeout_while_saving: while it is being written the open keeps waiting; after, the no-progress rule "
          "applies again", a1 == [] and answered == [78], "while saving %s, after %s" % (a1, answered))
    # An open that came in during a save as long as gate_wait_seconds or longer (VM 115, 28 Nov: saves of 12 and 16 s
    # under load, with folder opens arriving meanwhile): the save is not time with no progress.  Right after it the
    # open still waits for the events behind it.
    answered[:] = []
    daemon.GATE[:] = []

    def long_save():
        t = time.monotonic()
        daemon.GATE.append((S.read_total + 10 ** 9, 79, t - 2.0, t - 3.0))   # came in 3 s ago, while saving
        S.done_mono = t - 3.0                                                # no event handled since
        return True
    daemon.save_state = long_save
    r3 = daemon.handle_ctl("snap", ())
    daemon.release_gate()
    a2 = list(answered)
    check("g5_not_let_go_after_save: an open that came in during a 3 s save (gate_wait_seconds 1) is still held right "
          "after the save ends, not let through as if nothing had been done", r3 is True and a2 == [],
          "answered right after the save %s" % a2)
elif CASE in ("g1", "g2", "g3"):
    logged = []
    daemon.log = lambda *a, **k: logged.append(" ".join(str(x) for x in a))
    answered = []
    daemon.answer = lambda fd, *a: answered.append(fd)
    wait = float(daemon.CFG["gate_wait_seconds"])
    now = time.monotonic()
    S.done_total = 100
    t0 = now - wait - 1.0 if CASE != "g3" else now - 61.0
    daemon.GATE[:] = [(200, 77, t0 + wait, t0)]
    S.done_mono = now - 0.2 if CASE in ("g1", "g3") else now - wait - 0.5
    daemon.release_gate()
    to = S.stats["gate_timeouts"]
    if CASE == "g1":
        check("g1_waits_while_catching_up: past gate_wait_seconds but with a read finished 0.2 s ago, the open keeps "
              "waiting (no timeout, no pause)", answered == [] and to == 0 and S.gate_pause == 0.0 and len(daemon.GATE) == 1,
              "answered %s timeouts %s pause %s" % (answered, to, S.gate_pause))
    elif CASE == "g2":
        check("g2_no_progress_lets_go: with no read finished for gate_wait_seconds it is let through (a timeout and the "
              "pause), as before", answered == [77] and to == 1 and S.gate_pause > 0, "answered %s timeouts %s" % (answered, to))
        check("g2_says_where: the log says how long no event was handled and where the events thread was",
              any("no event handled for" in l and "the events thread was at" in l for l in logged), "%s" % logged[-2:])
    else:
        check("g3_never_past_max: progress or not, an open is never held past GATE_MAX (60 s)",
              answered == [77] and to == 1 and getattr(daemon, "GATE_MAX", None) == 60.0,
              "answered %s timeouts %s GATE_MAX %s" % (answered, to, getattr(daemon, "GATE_MAX", None)))
import shutil
shutil.rmtree(W, True)
sys.exit(1 if fails else 0)
