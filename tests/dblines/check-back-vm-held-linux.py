#!/usr/bin/env python3
"""Linux engine: two things a real Linux showed (VM 119, 23 Nov 2026, round 9, lane 823-1,
tests/agent/real/real-runs/linux-held-20261123/vm119-probe-run{1,3}.txt).

1. moved_back_chmod: an agent renamed mv.txt to mv2.txt, chmod 600 mv2.txt, renamed it back, in one python process.  The
   service wrote the two rename lines and NO attr line, so the preview said "left as it is: mv.txt" and the go-back left
   it 0600 (it was 0644 at the bookmark).  Cause, read in skd/daemon.py at 4142534 and seen in the VM's diary (lines
   470/471, no attr between): the kernel had done all three before the watcher read the first rename; on_rename's look
   (fstat of the file) already read 0600 and stored it in S.files, so when the queued ATTRIB event came, on_attrib
   found nothing changed.  Now on_rename writes the attr line itself when the meta it reads differs from the one held.
2. made_file_not_counted: out.txt, made by the agent and written (a create line and a change line whose kept "before"
   is the empty file), was written back to empty by the go-back (Undoer.change) and then taken away by its create line;
   the reply said "Put back 4 files ... Cleared away 1 file" while the preview had 3 "put back:" lines and "taken away:
   out.txt".  Now a change line of a file whose create line is in the same go-back is not put back first.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (on_rename, on_attrib, journal, run_undo, Undoer, DryUndoer),
skd/cli.py (cmd_back --dry-run / --as-tried, print_plan, the report).  STAND-IN: the disk (a temp folder; the store
of tests/dblines/check-back-held-reply-linux.py), opath (open_by_handle_at needs root: here a file id is opened by the
path it has when the handler runs), and the fanotify queue: the three events are handed to the real handlers in the
order the kernel queues them, after all three were done on the disk (as on the VM).  The lines of case 2 are written the
way the watcher wrote them on the VM (create, then a change with "mk" and "live" and an empty kept "before").
CONTROL: the parent 4142534 fails attr_line_written, preview_says_settings, mode_back, put_back_as_at_T (case 1), reply_counts_as_preview
and no_write_before_removal (case 2): tests/vm-held-linux-control-20261123.txt."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, stat, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="vmheld.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)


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
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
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
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
hx_of = lambda p: X.handle_of(path=p).hex()
WHERE = {}                                   # STAND-IN for open_by_handle_at: file id -> its path now
REAL_OPATH = daemon.opath


def opath_stand_in(fs, hk):
    p = WHERE.get(hk)
    if p is None:
        return None
    try:
        return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None


daemon.opath = opath_stand_in


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


KEPT = []


def keep(data):
    oid = "k%d" % (len(KEPT) + 100)
    KEPT.append(oid)
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 600]


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def picture():
    out = {}
    for d, dirs, fl in os.walk(H):
        for n in dirs + fl:
            p = os.path.join(d, n)
            st = os.lstat(p)
            sha = hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else None
            out[os.path.relpath(p, H)] = ("dir" if os.path.isdir(p) else "file", sha, "%04o" % (st.st_mode & 0o7777),
                                          st.st_uid, st.st_gid)
    return out


S.started = CLOCK[0] - 1000
NOTES = os.urandom(2000)
for n, b in (("notes.txt", NOTES), ("mv.txt", os.urandom(700)), ("chm.txt", os.urandom(300))):
    wr(H + "/" + n, b)
    os.chmod(H + "/" + n, 0o644)
os.chmod(H, 0o755)
AT_T = picture()
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
daemon.S.idle_at = CLOCK[0]

# -- the watcher knows the folder and mv.txt (as after its scan)
D = FS.tag + X.handle_of(path=H)
S.dirs[D] = [None, H, True, os.stat(H).st_mtime_ns]
WHERE[D] = H
hk = FS.tag + X.handle_of(path=H + "/mv.txt")
S.files[hk] = daemon.meta_of(os.lstat(H + "/mv.txt"))
S.names[(D, "mv.txt")] = hk

# -- case 1: the agent, in one go: rename away, chmod 600, rename back; then the watcher reads the three queued events
os.rename(H + "/mv.txt", H + "/mv2.txt")
os.chmod(H + "/mv2.txt", 0o600)
os.rename(H + "/mv2.txt", H + "/mv.txt")
WHERE[hk] = H + "/mv.txt"                    # where the file is when the handlers run (all three already done)
n0 = max([e["n"] for e in read_j()] or [0])
daemon.on_rename(FS, (D, "mv.txt"), (D, "mv2.txt"), hk, None)
daemon.on_attrib(FS, D, "mv2.txt", hk, None)
daemon.on_rename(FS, (D, "mv2.txt"), (D, "mv.txt"), hk, None)
got = [e for e in read_j() if e["n"] > n0]
print("---- case 1: the watcher's lines for rename, chmod 600, rename back")
for e in got:
    print("  %s" % json.dumps({k: (v.replace(H + "/", "~/") if isinstance(v, str) else v) for k, v in e.items()
                               if k in ("n", "op", "path", "to", "before", "after")}, sort_keys=True))
ops = [(e["op"], os.path.basename(e.get("path", ""))) for e in got]
at = [e for e in got if e["op"] == "attr"]
check("attr_line_written: one attr line for mv.txt's chmod (0644 to 0600), between the two renames, at mv2.txt",
      ops == [("rename", "mv.txt"), ("attr", "mv2.txt"), ("rename", "mv2.txt")]
      and len(at) == 1 and stat.S_IMODE(at[0]["before"][0]) == 0o644 and stat.S_IMODE(at[0]["after"][0]) == 0o600,
      "lines %s" % ops)
# a chmod whose event is read before any move: on_attrib writes it, and a move after it writes no second one
p_ = H + "/chm.txt"
hk2 = FS.tag + X.handle_of(path=p_)
S.files[hk2] = daemon.meta_of(os.lstat(p_))
S.names[(D, "chm.txt")] = hk2
WHERE[hk2] = p_
os.chmod(p_, 0o640)
n1 = max([e["n"] for e in read_j()] or [0])
daemon.on_attrib(FS, D, "chm.txt", hk2, None)
os.rename(p_, H + "/chm2.txt")
WHERE[hk2] = H + "/chm2.txt"
daemon.on_rename(FS, (D, "chm.txt"), (D, "chm2.txt"), hk2, None)
os.rename(H + "/chm2.txt", p_)
WHERE[hk2] = p_
daemon.on_rename(FS, (D, "chm2.txt"), (D, "chm.txt"), hk2, None)
os.chmod(p_, 0o644)
daemon.on_attrib(FS, D, "chm.txt", hk2, None)
got2 = [(e["op"], os.path.basename(e.get("path", ""))) for e in read_j() if e["n"] > n1]
check("no_second_line: a chmod read in its turn is one attr line (on_attrib), a plain move after it writes none",
      got2 == [("attr", "chm.txt"), ("rename", "chm.txt"), ("rename", "chm2.txt"), ("attr", "chm.txt")], "lines %s" % got2)

# -- case 2: notes.txt deleted (put back by the go-back); out.txt made and written by the agent (the VM's lines 475/476)
p_ = H + "/notes.txt"
st = os.lstat(p_)
h_n, ob = hx_of(p_), keep(NOTES)
os.unlink(p_)
line("delete", p_, h=h_n, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(NOTES), mt=st.st_mtime_ns)
po = H + "/out.txt"
wr(po, b"")
h_o = hx_of(po)
line("create", po, h=h_o, uid=UID)
eb = FS.pack_put(b"")
wr(po, b"made by the agent\n")
line("change", po, h=h_o, before=eb, bs=0, size=18, live=True, mk=1, since=CLOCK[0], uid=UID)
OUT_MT = os.lstat(po).st_mtime_ns

STATUS, REPLIES = [], []
CHANGED = []                                 # every change line the real go-back (Undoer.change, not the dry one) wrote back
REAL_CHANGE = daemon.Undoer.change


def spy_change(self, e):
    if not isinstance(self, daemon.DryUndoer):
        CHANGED.append(e.get("path"))
    return REAL_CHANGE(self, e)


daemon.Undoer.change = spy_change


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


def sk_back(dry, tok=None):
    args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=dry, as_tried=tok)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue(), (REPLIES[-1] if REPLIES else {})


rc, outd, dry = sk_back(True)
tok = next((ln.split("--as-tried ", 1)[1].strip() for ln in outd.splitlines() if "--as-tried " in ln), None)
print("---- sk back @T --dry-run (rc %s)\n%s" % (rc, outd.rstrip().replace(H + "/", "~/")))
pl = [ln.strip() for ln in outd.splitlines()]
mvl = [ln for ln in pl if ln.split(": ", 1)[-1].startswith(H + "/mv.txt ")]
check("preview_says_settings: mv.txt is \"settings put back: mv.txt (SHA-256 ...; its bytes do not change, its permissions go "
      "from 0600 to 0644)\"",
      len(mvl) == 1 and mvl[0].startswith("settings put back: ") and "its permissions go from 0600 to 0644" in mvl[0]
      and AT_T["mv.txt"][1][:16] in mvl[0], "%s" % [l.replace(H + "/", "~/") for l in mvl])
pv_put = [ln for ln in pl if ln.startswith("put back: ")]
pv_gone = [ln for ln in pl if ln.startswith("taken away: ") and "out.txt" in ln]
rc2, outb, real = sk_back(False, tok)
print("---- sk back @T --as-tried <promise> (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
print("reply: restored %s, removed %s, attrs %s, bytes %s" % (real.get("restored"), real.get("removed"), real.get("attrs"),
                                                              real.get("bytes")))
A = picture()
check("reply_counts_as_preview: \"Put back N files\" is as many as the preview's \"put back:\" lines (1: notes.txt), and "
      "out.txt is cleared away, not put back",
      bool(pv_gone) and len(pv_put) == 1 and real.get("restored") == 1 and real.get("removed") == 1
      and outb.splitlines()[0].startswith("Put back 1 file "),
      "preview put back %d, taken away out.txt %s; reply restored %s, removed %s, head %r"
      % (len(pv_put), bool(pv_gone), real.get("restored"), real.get("removed"), outb.splitlines()[0] if outb else ""))
check("no_write_before_removal: the go-back did not write out.txt back to empty before taking it away (no change line of "
      "it reaches Undoer.change); it is taken away by its create line",
      "out.txt" not in A and po not in CHANGED,
      "files the go-back wrote back from a change line: %s" % [os.path.relpath(x, H) for x in CHANGED])
check("mode_back: after the go-back mv.txt is 0644 with its bytes, as at the bookmark",
      A.get("mv.txt") == AT_T["mv.txt"], "mv.txt at T %s, now %s" % (AT_T["mv.txt"][2], (A.get("mv.txt") or ("",) * 3)[2]))
check("promise_kept: the --as-tried go-back runs and names nothing as not previewed",
      bool(tok) and rc2 == 0 and "NOT AS PREVIEWED" not in outb, "rc=%s" % rc2)
diff = {k: (AT_T.get(k), A.get(k)) for k in set(AT_T) | set(A) if AT_T.get(k) != A.get(k)}
check("put_back_as_at_T: after the go-back every place's kind, SHA-256, permissions and owner are as at T",
      not diff, "differs: %s" % {k: (str(a)[:50], str(b)[:50]) for k, (a, b) in diff.items()})
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
