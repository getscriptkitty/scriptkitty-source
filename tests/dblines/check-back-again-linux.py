#!/usr/bin/env python3
"""Linux engine: a go-back over a place an earlier go-back put back, then changed in place (VM 115, 1 Dec 2026,
scriptkitty-design from-pi/d3-count-20261201.md, runs 1-3, the demo's steps).

Steps on the VM, all after the bookmark: data.bin (20 MB) removed; go-back 1 puts it back as a new file (the diary's
create line is ScriptKitty's own, w "sk", link true: a name given to a file the service already holds); dd writes 1 MB
into it in place (a change line); go-back 2 to the same bookmark.  Go-back 2 said "Put back 2 files (41.9 MB)" for the
one data.bin (json restored 2, removed 1) while its preview planned one path, and wrote two 20 MB copies: it wrote the
change back in place (Undoer.change, after keeping one more copy), then took that file away by go-back 1's create line,
then put data.bin back again from the delete line as a new file.

Now a change line of a file a go-back made is not written back when that file's create line is in the same go-back and
an older delete line there puts the same place back: the create line takes the file away and the delete line puts the
place back, once.  Taking go-back 1's file away to put the place back is not counted as a removal.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, handle_ctl "undo", pick, net_out, run_undo, Undoer and
DryUndoer), skd/cli.py (cmd_back --dry-run / --as-tried, the report).  STAND-IN: the disk and the store, as in
tests/dblines/check-back-vm-held-linux.py (a temp folder), and the diary lines are written the way the VM's diary has
them (delete with obj; create w sk link; change with a kept before).
CONTROL (to be run): main 4e8fd91 should fail restored_once, no_write_before_removal and preview_counts_one.
"""
import argparse, contextlib, hashlib, io, json, os, shutil, sys, tempfile, time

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


W = tempfile.mkdtemp(prefix="backagain.")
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
SK = {"id": daemon.SELF_ID}


def line(op, path, who=None, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, who, t=CLOCK[0], fs=MNT, **kw)


def sha(p):
    try:
        return hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


S.started = CLOCK[0] - 1000
ORIG = os.urandom(300000)
P = H + "/data.bin"
wr(P, ORIG)
os.chmod(P, 0o644)
os.chmod(H, 0o755)
AT_T = sha(P)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
daemon.S.idle_at = CLOCK[0]

# -- rm data.bin (the VM's n12: a delete line with the file as it was kept)
st = os.lstat(P)
h_a, ob = hx_of(P), keep(ORIG)
os.unlink(P)
line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
# -- go-back 1 puts it back as a new file (n14: ScriptKitty's own create, a name given to a file it holds)
wr(P, ORIG)
os.chmod(P, 0o644)
h_b = hx_of(P)
line("create", P, SK, h=h_b, link=True, uid=UID)
# -- dd 1 MB of zeros into it in place (n16: a change line whose kept before is the put-back content)
bb = keep(ORIG)
with open(P, "r+b") as f:
    f.seek(50000)
    f.write(b"\0" * 100000)
line("change", P, h=h_b, before=bb, bs=len(ORIG), size=len(ORIG), uid=UID)

STATUS, REPLIES, CHANGED = [], [], []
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


print("---- diary")
for e in read_j():
    print("  %s" % json.dumps({k: (v.replace(H + "/", "~/") if isinstance(v, str) else v) for k, v in e.items()
                               if k in ("n", "op", "path", "w", "link")}, sort_keys=True))
rc, outd, dry = sk_back(True)
tok = next((ln.split("--as-tried ", 1)[1].strip() for ln in outd.splitlines() if "--as-tried " in ln), None)
print("---- sk back @T --dry-run (rc %s)\n%s" % (rc, outd.rstrip().replace(H + "/", "~/")))
print("preview reply: restored %s, removed %s, bytes %s" % (dry.get("restored"), dry.get("removed"), dry.get("bytes")))
rc2, outb, real = sk_back(False, tok)
print("---- sk back @T --as-tried <promise> (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
print("reply: restored %s, removed %s, bytes %s" % (real.get("restored"), real.get("removed"), real.get("bytes")))
head = outb.splitlines()[0] if outb else ""
check("restored_once: the go-back puts data.bin back once: restored 1, removed 0, \"Put back 1 file\"",
      real.get("restored") == 1 and not real.get("removed") and head.startswith("Put back 1 file "),
      "restored %s, removed %s, head %r" % (real.get("restored"), real.get("removed"), head))
check("no_write_before_removal: the change line of go-back 1's file is not written back before that file is taken "
      "away (no change line reaches Undoer.change)",
      P not in CHANGED, "change lines written back: %s" % [os.path.relpath(x, H) for x in CHANGED])
check("preview_counts_one: the preview counts what the go-back counts (restored 1, removed 0)",
      dry.get("restored") == 1 and not dry.get("removed"),
      "preview restored %s, removed %s" % (dry.get("restored"), dry.get("removed")))
check("put_back_as_at_T: data.bin holds its bytes from the bookmark (SHA-256)", sha(P) == AT_T,
      "at T %s, now %s" % ((AT_T or "")[:16], (sha(P) or "missing")[:16]))
check("promise_kept: the --as-tried go-back runs and names nothing as not previewed",
      bool(tok) and rc2 == 0 and "NOT AS PREVIEWED" not in outb, "rc=%s" % rc2)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
