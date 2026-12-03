#!/usr/bin/env python3
"""Linux engine: a second go-back to the same bookmark on a full disk must never leave the folder without a file it
already had (VM 115, 1 Dec 2026, scriptkitty-design from-pi/f43c-gate-20261201.md finding 3; plain2.sh and twice.sh).

On the VM: 4 GiB big.bin, bookmark, rm (or rename-over), go-back 1 put it back with the bookmark's bytes, little room
left; go-back 2 to the same bookmark took big.bin away by go-back 1's create line, then could not write a new copy of
the very same bytes from the delete line ("the disk is full"), and big.bin was gone.  8 of 8 runs, on main and with the late-copy
fix alike.  The preview said rightly that a new copy does not fit; the go-back did not use that.

Case A (as on the VM): nothing written after go-back 1.  The file go-back 1 made already holds the delete line's state:
go-back 2 gives it its name back with nothing copied, and puts back 1 file.
Case B: the file was written in place after go-back 1, and the disk is full.  The new copy cannot be written: the
file is left as it is now, in the folder, and named once: the room it needs, the room free, that the file is left as
it is now and the kept copy stays, and sudo sk free.  The preview names it with the very same words.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, handle_ctl "undo", pick, net_out, run_undo, Undoer and
DryUndoer), skd/cli.py (cmd_back).  STAND-IN: the disk and the store, as in tests/dblines/check-back-again-linux.py (a
temp folder); "the disk is full" is sysx.copy_file raising ENOSPC and FakeFS.free() returning 0; go-back 1's put-back
is written as Undoer.delete writes it (a new file, the delete line's modified time, S.lin mapping it to the deleted
file).
CONTROL (to be run): main should fail kept_in_folder and no_copy_written in case A, left_as_is in case B; the build
before the room words (06ed9ed) should fail named and preview_same in case B.
"""
import argparse, contextlib, errno, hashlib, io, json, os, shutil, subprocess, sys, tempfile, time

CASE = os.environ.get("SK_FULLAGAIN_CASE", "A")
R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + "%s %s" % (CASE, name) + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="fullagain.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)
FULL = [False]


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
        return 0 if FULL[0] else 1 << 40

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

COPIES = []
REAL_COPY = X.copy_file


def copy_spy(src, dst, size, *a, **k):
    COPIES.append(size)
    if FULL[0]:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    return REAL_COPY(src, dst, size, *a, **k)


X.copy_file = copy_spy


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
P = H + "/big.bin"
wr(P, ORIG)
os.chmod(P, 0o644)
os.chmod(H, 0o755)
AT_T = sha(P)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
daemon.S.idle_at = CLOCK[0]

# -- rm big.bin (a delete line with the file as it was kept)
st = os.lstat(P)
h_a, ob = hx_of(P), keep(ORIG)
os.unlink(P)
line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
# -- go-back 1 puts it back as a new file, as Undoer.delete writes it: the line's modified time, and S.lin says the new
#    file is the deleted one come back; its create line is ScriptKitty's own (w sk, link true)
wr(P, ORIG)
os.chmod(P, 0o644)
os.utime(P, ns=(st.st_mtime_ns, st.st_mtime_ns))
h_b = hx_of(P)
S.lin[(MNT, h_b)] = h_a
line("create", P, SK, h=h_b, link=True, uid=UID)
NOW_SHA = AT_T
if CASE == "B":
    # -- written in place after go-back 1 (a change line whose kept before is the put-back content)
    bb = keep(ORIG)
    with open(P, "r+b") as f:
        f.seek(50000)
        f.write(b"\1" * 100000)
    line("change", P, h=h_b, before=bb, bs=len(ORIG), size=len(ORIG), uid=UID)
    NOW_SHA = sha(P)
FULL[0] = True                                 # little room left: a new copy of big.bin does not fit

REPLIES = []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        return daemon.request(dict(req), UID, [GID])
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


print("---- case %s diary" % CASE)
for e in read_j():
    print("  %s" % json.dumps({k: (v.replace(H + "/", "~/") if isinstance(v, str) else v) for k, v in e.items()
                               if k in ("n", "op", "path", "w", "link")}, sort_keys=True))
rc, outd, dry = sk_back(True)
print("---- sk back @T --dry-run (rc %s)\n%s" % (rc, outd.rstrip().replace(H + "/", "~/")))
print("preview reply: restored %s, removed %s" % (dry.get("restored"), dry.get("removed")))
n_copy = len(COPIES)
rc2, outb, real = sk_back(False)
print("---- sk back @T (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
print("reply: restored %s, removed %s, not_restored %s" % (real.get("restored"), real.get("removed"),
                                                          json.dumps(real.get("not_restored"))[:400]))
left = [n for n in os.listdir(MNT + "/.sk/tmp")]
if CASE == "A":
    check("kept_in_folder: big.bin is in the folder after go-back 2, with its bytes from the bookmark",
          sha(P) == AT_T, "now %s" % ((sha(P) or "missing")[:16]))
    check("no_copy_written: no new copy of big.bin was written (it already held the bookmark's bytes)",
          len(COPIES) == n_copy, "copies %d" % (len(COPIES) - n_copy))
    check("put_back_one: rc 0, restored 1, removed 0, nothing named", rc2 == 0 and real.get("restored") == 1
          and not real.get("removed") and not real.get("not_restored"),
          "rc %s restored %s removed %s" % (rc2, real.get("restored"), real.get("removed")))
    check("preview_same: the preview counts what the go-back counts (restored 1, removed 0, nothing named)",
          dry.get("restored") == 1 and not dry.get("removed") and not dry.get("not_restored"),
          "preview restored %s removed %s not_restored %s" % (dry.get("restored"), dry.get("removed"),
                                                              dry.get("not_restored")))
else:
    row = [x for x in (real.get("not_restored") or []) if x.get("path") == P]
    check("left_as_is: big.bin is in the folder after go-back 2, as it was before it (the write after go-back 1)",
          sha(P) == NOW_SHA, "now %s want %s" % ((sha(P) or "missing")[:16], (NOW_SHA or "")[:16]))
    why = (row[0].get("why") or "") if row else ""
    check("named: rc not 0, big.bin named once: the disk is full, the room it needs and the room free, the file is "
          "left as it is now and the kept copy stays, sudo sk free", rc2 != 0 and len(row) == 1
          and why.startswith("the disk is full: putting it back needs ") and " is free there" in why
          and "The file is left as it is now and the kept copy stays" in why and "sudo sk free" in why
          and why.count("as it is now") == 1, "rc %s row %s" % (rc2, row))
    drow = [x for x in (dry.get("not_restored") or []) if x.get("path") == P]
    check("preview_same: the preview names big.bin with the very words the go-back says",
          bool(drow) and [x.get("why") for x in drow] == [x.get("why") for x in row],
          "preview %s" % drow)
    check("not_removed: removed 0", not real.get("removed"), "removed %s" % real.get("removed"))
check("no_leftover: nothing set aside is left in the store's tmp", not left, "tmp holds %s" % left)
print("%s: %d ok, %d FAIL" % (CASE, NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
rc_all = 1 if fails else 0
if CASE == "A":
    env = dict(os.environ, SK_FULLAGAIN_CASE="B")
    sys.stdout.flush()
    rb = subprocess.call([sys.executable, "-I", os.path.abspath(__file__), R], env=env)
    rc_all = rc_all or (1 if rb else 0)
sys.exit(rc_all)
