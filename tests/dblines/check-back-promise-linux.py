#!/usr/bin/env python3
"""Linux engine: `sk back T --as-tried <promise>` says where the go-back did not do what `sk back T --dry-run` said (row 13,
Windows run 20 finding 154: the preview named 10 places and 3 AppData files, the go-back put back 19, and nothing
told the person).  The dry run prints its promise (skd/daemon.py promise_token: per place what it said, the time, the
diary's last line); the go-back carries it, reads each place again after it (promise_differs) and names each place that is
not as said or that changed after the preview, with the diary's time; nothing more when they agree.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", pick, run_undo, Undoer, DryUndoer, promise_ctl),
skd/cli.py (cmd_back --dry-run / --as-tried, print_plan).  STAND-IN: the disk (a temp folder, the same harness as
tests/dblines/check-back-dry-run-linux.py; diary lines written as the watcher writes them).
Checks: cli_dry_run_gives_a_promise, agree_says_nothing_extra (preview, go-back, nothing changed between),
changed_names_the_file (a.txt written again after the preview), changed_names_a_place_not_in_the_preview (d.txt deleted after
it), changed_names_only_those, changed_exit_code_says_it.
CONTROL: the parent (no promise) fails the promise and changed_* checks (tests/preview-promise-control-20261122.txt)."""
import argparse, contextlib, hashlib, io, json, os, shutil, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X
import cli

fails = []
NOK = [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)
    else:
        NOK[0] += 1


W = tempfile.mkdtemp(prefix="promise.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40      # what the status reply reads (sk asks status first)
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
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
NEXT = [100]


def hx_of(path):
    return X.handle_of(path=path).hex()


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 600]


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def meta(p):
    st = os.lstat(p)
    return [st.st_mode, st.st_uid, st.st_gid]


S.started = CLOCK[0] - 1000      # the service has been running since before the world
R8 = lambda n: os.urandom(n)
files = {"a.txt": R8(100), "b.bin": R8(6000), "d.txt": R8(300)}
for n, b in files.items():
    wr(H + "/" + n, b)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
ab = FS.pack_put(files["a.txt"])
with open(H + "/a.txt", "r+b") as f:
    f.write(R8(100))                                   # in place: same file, other bytes
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=ab, uid=UID, size=100)
p = H + "/b.bin"
m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=6000)
wr(H + "/new.txt", b"made by the agent")
line("create", H + "/new.txt", h=hx_of(H + "/new.txt"), uid=UID)


STATUS = []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        # the service's own status reply, read once: after a go-back the fake disk has no row for its kept-bytes count
        # (S.all_fs), which the real status reads; what sk needs from it (dry_back) does not change
        if not STATUS:
            STATUS.append(daemon.request(dict(req), UID, [GID]))
        return STATUS[0]
    return daemon.handle_ctl("undo", (req, CRED))


cli.ask = via_engine
ctx = argparse.Namespace(json=False)


def sk_back(dry, tok=None):
    args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=dry, as_tried=tok)
    buf, ebuf = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(ebuf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue() + ebuf.getvalue()


def token(out):
    return next((ln.split("--as-tried ", 1)[1].strip() for ln in out.splitlines() if "--as-tried " in ln), None)


# A) preview, then the go-back with nothing changed between: nothing more is said
rc, out = sk_back(True)
tok = token(out)
check("cli_dry_run_gives_a_promise: `sk back @T --dry-run` prints the --as-tried line", bool(tok), "rc=%s %s" % (rc, out[-300:]))
rc, out = sk_back(False, tok)
check("agree_says_nothing_extra: `sk back @T --as-tried <it>` with nothing changed since says nothing about the preview",
      bool(tok) and "PREVIEW" not in out.upper().replace("THIS IS WHAT", "") and rc == 0 and "a.txt" not in out.split("Put back")[-1],
      "rc=%s, words: %s" % (rc, out.strip()[-400:]))
# B) preview again, then a.txt (in the preview) written again and d.txt (not in it) deleted, then the go-back
rc, out = sk_back(True)
tok = token(out)
before_w = open(H + "/a.txt", "rb").read()
a2 = FS.pack_put(before_w)
CLOCK[0] = max(CLOCK[0], time.time() - 30)
with open(H + "/a.txt", "r+b") as f:
    f.write(R8(100))
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=a2, uid=UID, size=100)
p = H + "/d.txt"
m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=300)
time.sleep(0.05)
rc, out = sk_back(False, tok)
nap = [ln for ln in out.splitlines() if "NOT AS PREVIEWED" in ln]
check("changed_names_the_file: a.txt written after the preview is named, changed after the preview",
      any("a.txt" in ln and "after the preview" in ln for ln in nap), "rc=%s, %s" % (rc, nap or out.strip()[-400:]))
check("changed_names_a_place_not_in_the_preview: d.txt deleted after the preview is named as not in it",
      any("d.txt" in ln and "was not in the preview" in ln for ln in nap), "%s" % nap)
check("changed_names_only_those: no other place is named", bool(nap) and all(("a.txt" in ln or "d.txt" in ln) for ln in nap),
      "%s" % nap)
check("changed_exit_code_says_it: the go-back exits 1 when it was not what the preview said", rc == 1, "rc=%s" % rc)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
