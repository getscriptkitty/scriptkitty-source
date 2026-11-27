#!/usr/bin/env python3
"""Linux engine: a move whose net effect is nothing is not said as a move (row 13; Linux run on VM 119, 22 Nov,
tests/agent/real/real-runs/linux-promise-20261122/README.txt, vm119-promise.txt round 2).  After a first go-back to T, a
second preview to the same T said "moved back: /home/dev/pr/d.txt (from /home/dev/pr/d.txt)" and "taken away:
/home/dev/pr/d-renamed.txt" (nothing was there), and its go-back said "Moved 2 things back to where they were.": the
agent's rename and the first go-back's rename back are both in the stretch and both are undone, so d.txt ends where it
was.  The files were right by SHA-256; only the words were wrong.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", pick, net_out, run_undo, Undoer, DryUndoer,
promise_token), skd/cli.py (cmd_back --dry-run / --as-tried, print_plan, after_report), ui/words.py (back_plan, report).
STAND-IN: the disk (a temp folder, the harness of tests/dblines/check-back-promise-linux.py) and the watcher: the diary
lines for the agent's changes and for the first go-back's own rename back and write back are written the way the
watcher writes them, not by a watcher.
The sequence (as on the VM): a.txt written in place and d.txt renamed to d-renamed.txt after T; `sk back @T --dry-run`;
`sk back @T`; the watcher's lines for that go-back; a second wreck (a.txt written again, new2.txt made); `sk back @T
--dry-run`; `sk back @T --as-tried <its promise>`.
Checks: round1_* (a real move is still said as one: the words, the count 1, the window's sentences), round2_* (no "moved
back" for d.txt, no "taken away" for d-renamed.txt, no "Moved N things back", the window's sentences the same, the dry
run and the go-back count the same), round2_put_back_unchanged (every file's SHA-256 is the bytes at T; d-renamed.txt and
new2.txt absent), round2_promise_kept (the --as-tried go-back names nothing).
CONTROL: the parent (adb9e20) fails the round2 words checks and passes round1_* and round2_put_back_unchanged
(tests/net-move-words-control-20261122.txt)."""
import argparse, contextlib, hashlib, io, json, os, shutil, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
import daemon
import sysx as X
import cli
import words

fails = []
NOK = [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)
    else:
        NOK[0] += 1


W = tempfile.mkdtemp(prefix="netmove.")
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
SHA = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1


def write_in_place(p):
    was = FS.pack_put(open(p, "rb").read())
    with open(p, "r+b") as f:
        f.write(R8(100))
    line("change", p, h=hx_of(p), before=was, uid=UID, size=100)


# the agent: a.txt written in place, d.txt renamed
write_in_place(H + "/a.txt")
h = hx_of(H + "/d.txt")
os.rename(H + "/d.txt", H + "/d-renamed.txt")
line("rename", H + "/d.txt", to=H + "/d-renamed.txt", h=h, uid=UID)

STATUS = []
REPLIES = []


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
    buf, ebuf = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(ebuf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue() + ebuf.getvalue(), (REPLIES[-1] if REPLIES else {})


def token(out):
    return next((ln.split("--as-tried ", 1)[1].strip() for ln in out.splitlines() if "--as-tried " in ln), None)


def window_says(r, dry):
    if dry:
        return " ".join(s["text"] for s in words.back_plan(r, T)["sentences"])
    w = words.report(r)
    return " ".join(s["text"] for s in [w.get("head") or {"text": ""}] + list(w.get("lines") or []))


def shas():
    return {n: hashlib.sha256(open(H + "/" + n, "rb").read()).hexdigest() for n in sorted(os.listdir(H))}


def moved_lines(out):
    return [ln.strip() for ln in out.splitlines() if "moved back" in ln.lower() or ln.strip().startswith("Moved ")]


# ROUND 1: a real move is said as one
rc, out1, dry1 = sk_back(True)
print("---- ROUND 1: sk back @T --dry-run (rc %s)\n%s" % (rc, out1.rstrip()))
check("round1_dry_says_the_move: `moved back: d.txt (from d-renamed.txt)`",
      "moved back: %s/d.txt (from %s/d-renamed.txt)" % (H, H) in out1, "%s" % moved_lines(out1))
w1 = window_says(dry1, True)
check("round1_window_says_the_move: the window's preview says 1 thing moved back", "1 thing moved back" in w1, w1[:300])
rc, out1b, real1 = sk_back(False)
print("---- ROUND 1: sk back @T (rc %s)\n%s" % (rc, out1b.rstrip()))
check("round1_go_back_says_moved_1: `Moved 1 thing back to where it was.`",
      "Moved 1 thing back to where it was." in out1b and real1.get("renamed") == 1,
      "renamed=%s, %s" % (real1.get("renamed"), moved_lines(out1b)))
w1b = window_says(real1, False)
check("round1_window_report_says_moved_1", "Moved 1 thing back to where it was." in w1b, w1b[:300])
check("round1_put_back: a.txt and d.txt are the bytes at T, d-renamed.txt is gone",
      shas() == {"a.txt": SHA["a.txt"], "b.bin": SHA["b.bin"], "d.txt": SHA["d.txt"]},
      "%s" % {k: v[:12] for k, v in shas().items()})

# the watcher's lines for the first go-back's own work: the rename back, and a.txt written back
CLOCK[0] = max(CLOCK[0], time.time() - 60)
line("rename", H + "/d-renamed.txt", to=H + "/d.txt", h=hx_of(H + "/d.txt"), uid=UID)
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=FS.pack_put(R8(100)), uid=UID, size=100)
# ROUND 2: a second wreck, then the preview and the go-back to the same T
write_in_place(H + "/a.txt")
wr(H + "/new2.txt", b"made by the agent, round 2")
line("create", H + "/new2.txt", h=hx_of(H + "/new2.txt"), uid=UID)
time.sleep(0.05)
rc, out2, dry2 = sk_back(True)
tok = token(out2)
print("---- ROUND 2: sk back @T --dry-run (rc %s)\n%s" % (rc, out2.rstrip()))
plan2 = dry2.get("plan") or []
bad = [ln.strip() for ln in out2.splitlines()
       if ("moved back" in ln and "/d.txt" in ln) or ("taken away" in ln and "d-renamed.txt" in ln)]
check("round2_dry_no_move_said: no `moved back` line for d.txt and no `taken away` line for d-renamed.txt",
      bool(plan2) and not bad, "%s" % bad)
check("round2_dry_says_left_as_it_is: d.txt and d-renamed.txt are each printed as left as they are",
      "left as it is: %s/d.txt" % H in out2 and "left as it is: %s/d-renamed.txt" % H in out2,
      "%s" % [ln.strip() for ln in out2.splitlines() if "d.txt" in ln or "d-renamed" in ln])
check("round2_dry_still_names_the_real_changes: a.txt put back, new2.txt taken away",
      "put back: %s/a.txt" % H in out2 and "taken away: %s/new2.txt" % H in out2, "")
w2 = window_says(dry2, True)
check("round2_window_preview_no_move: the window's preview says no thing moved back", "moved back" not in w2, w2[:400])
rc, out2b, real2 = sk_back(False, tok)
print("---- ROUND 2: sk back @T --as-tried <promise> (rc %s)\n%s" % (rc, out2b.rstrip()))
check("round2_go_back_no_moved_line: no `Moved N things back` (nothing ends somewhere else)",
      not moved_lines(out2b) and not real2.get("renamed"), "renamed=%s, %s" % (real2.get("renamed"), moved_lines(out2b)))
w2b = window_says(real2, False)
check("round2_window_report_no_moved_line", "Moved" not in w2b, w2b[:300])
check("round2_dry_and_go_back_count_the_same", dry2.get("renamed", 0) == real2.get("renamed", 0),
      "dry %s, go-back %s" % (dry2.get("renamed"), real2.get("renamed")))
now = shas()
print("ROUND 2 after, SHA-256 per file: %s" % json.dumps({k: v[:16] for k, v in now.items()}, sort_keys=True))
check("round2_put_back_unchanged: a.txt, b.bin and d.txt are the bytes at T; d-renamed.txt and new2.txt absent",
      now == {"a.txt": SHA["a.txt"], "b.bin": SHA["b.bin"], "d.txt": SHA["d.txt"]},
      "%s" % {k: v[:12] for k, v in now.items()})
check("round2_promise_kept: the --as-tried go-back names nothing as not previewed",
      bool(tok) and "NOT AS PREVIEWED" not in out2b and rc == 0, "rc=%s" % rc)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
