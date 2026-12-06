#!/usr/bin/env python3
"""Linux engine, two accounts (6 Dec 2026; the Linux shape of mac-shared A9): a person's go-back preview must
not confirm what ANOTHER account's file holds.  On a hosted Mac (GitHub 47664511882) skother's preview over a file of
its own whose kept version was its guess, after the owner's 0600 secret was put at that place, said "same"/holds for
the right guess and not for the wrong one, with the secret's owner and mode.

Usage: python3 tests/linux/check-linux-shared-preview.py [REPO]
Runs with no root.  REAL: skd/daemon.py (handle_ctl "undo" dry, DryUndoer.plan, _holds, _plan_settings), skd/cli.py
(cmd_back --dry-run).  STAND-IN: the disk (a temp folder, the harness of check-back-preview-words-linux.py), the watcher
(its lines written the way it writes them), and the two accounts: the engine runs as this uid, as the service reads
everything as root; the person asking is told as uid+1000 (CRED), so every file here is NOT the person's, as the
owner's secret is not skother's.  NOT COVERED: a real second account making the link or the rename on a real disk.
Two ways to put the secret at the person's place: L, a hard link (what a person cannot make with
fs.protected_hardlinks=1, the default on Debian/Ubuntu/Fedora/RPi OS, and can with it 0) and R, a rename in a folder
the person may write with no sticky bit (no setting stops it).  For each: right.txt kept = the right guess,
wrong.txt kept = a wrong guess of the same length.
THE JUDGE: in each way, the preview's rows and lines for right.txt and wrong.txt say the same things (no "holds",
"same", sha256 or settings that tell them apart), and no row names the secret's SHA-256 or its owner/permissions."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="lxshared.", dir=os.environ.get("SKTMP") or None)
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
PUID = int(os.environ.get("SUDO_UID") or 1000) if UID == 0 else UID + 1000   # the person asking (root: a real account)
REAL2 = UID == 0                       # root: the person's files really are theirs, the secret really is root's
if os.environ.get("SK_CONTROL") == "same-person":
    PUID = UID      # CONTROL: the person IS the secret's owner, so the preview may say what the file holds: the judge must FAIL
CRED = (PUID, [PUID])
NEXT = [100]
hx_of = lambda p: X.handle_of(path=p).hex()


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


def picture():
    """place (relative) -> (kind, SHA-256 or None, permissions, uid, gid)."""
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
H2 = H + "/shared"
for q in (W, MNT):
    os.chmod(q, 0o755)                  # the person can open every folder on the way (a 0700 temp folder hid every row)
os.makedirs(H2)
os.chmod(H, 0o777)
os.chmod(H2, 0o777)
SECRET = os.urandom(48)
SSHA = hashlib.sha256(SECRET).hexdigest()
WRONG = bytes([SECRET[0] ^ 1]) + SECRET[1:]


def setup(way):
    d = H2 + "/" + way
    os.makedirs(d)
    os.chmod(d, 0o777)                     # a folder the person may write, no sticky bit
    wr(d + "/secret.txt", SECRET)
    os.chmod(d + "/secret.txt", 0o600)
    for n, b in (("right.txt", SECRET), ("wrong.txt", WRONG)):
        wr(d + "/" + n, b)
        os.chmod(d + "/" + n, 0o644)
        wr(d + "/secret-" + n, SECRET)     # the owner's secret, once per guess so each can be moved onto one
        os.chmod(d + "/secret-" + n, 0o600)
        if REAL2:
            os.chown(d + "/" + n, PUID, PUID)
    return d


ways = {w: setup(w) for w in (("L", "R", "S") if REAL2 else ("L", "R"))}
SWAPS = []
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
for w, d in ways.items():
    for n, b in (("right.txt", SECRET), ("wrong.txt", WRONG)):
        p = d + "/" + n
        m, h, ob = meta(p), hx_of(p), keep(b)
        m[1] = PUID                         # the person's own file (its owner as the watcher saw it)
        if w == "S":
            # the person writes over their own file (the change line keeps the guess); it stays theirs through the
            # preview's checks, and the owner's secret is moved onto the name just before the preview's plan
            wr(p, os.urandom(len(b)))
            line("change", p, h=h, before=ob, uid=PUID, size=len(b))
            SWAPS.append((d + "/secret-" + n, p))
            continue
        os.unlink(p)
        line("delete", p, h=h, obj=ob, meta=m, size=len(b))
        if w == "L":
            os.link(d + "/secret.txt", p)
            line("create", p, h=hx_of(p), uid=UID)
        else:
            # the secret is moved onto the name (and a copy of it put back at its own name would show; it is not:
            # the owner sees the secret gone, which a quick attacker undoes with a second rename after the preview)
            h2 = hx_of(d + "/secret-" + n)
            os.rename(d + "/secret-" + n, p)  # the person moves the owner's secret onto the name (the folder is theirs to write)
            line("rename", d + "/secret-" + n, to=p, h=h2, dir=False, uid=UID)

_plan0 = daemon.DryUndoer.plan


def _plan_after_swap(self, *a, **k):
    # STAND-IN for the race: the person's rename lands after the preview's checks of the place and before its plan
    for src, dst in SWAPS:
        os.rename(src, dst)
    del SWAPS[:]
    return _plan0(self, *a, **k)


daemon.DryUndoer.plan = _plan_after_swap
STATUS, REPLIES = [], []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        if not STATUS:
            STATUS.append(daemon.request(dict(req), PUID, [PUID]))
        return STATUS[0]
    r = daemon.handle_ctl("undo", (req, CRED))
    REPLIES.append(json.loads(json.dumps(r)))
    return r


cli.ask = via_engine
ctx = argparse.Namespace(json=False)
cli.SHOW_ALL[0] = True
args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=True, as_tried=None)
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = cli.cmd_back(ctx, args)
except Exception as ex:
    rc = "raised %s: %s" % (type(ex).__name__, ex)
out = buf.getvalue()
dry = REPLIES[-1] if REPLIES else {}
plan = dry.get("plan") or []
print("---- preview as uid %d (rc %s), reply ok=%s say=%s" % (PUID, rc, dry.get("ok"), str(dry.get("say"))[:200]))
for ln in out.splitlines():
    print("  | " + ln.replace(H + "/", "~/")[:220])
for x in plan:
    print("  plan: %s" % json.dumps({k: (v[:16] if k == "sha256" else v.replace(H + "/", "~/") if isinstance(v, str) else v)
                                     for k, v in x.items()}, sort_keys=True))
print("ways: %s; person uid %d, engine uid %d, real second account: %s" % (sorted(ways), PUID, UID, REAL2))
check("preview_ran: the person's preview answered and shows their places (none left out as in folders they cannot open)",
      rc in (0, 1) and bool(dry) and "folders you cannot open" not in out, "rc=%s, %d rows" % (rc, len(plan)))
TELL = ("holds", "same", "sha256", "settings")
for w, d in ways.items():
    rows = {os.path.basename(x["path"]): x for x in plan if os.path.dirname(x["path"]) == d}
    r, wg = rows.get("right.txt") or {}, rows.get("wrong.txt") or {}
    diff = {k: (r.get(k), wg.get(k)) for k in TELL if (k in r) != (k in wg) or (k not in ("sha256",) and r.get(k) != wg.get(k))}
    check("%s_rows_alike: right.txt (kept = the right guess) and wrong.txt (a wrong guess) rows say the same things" % w,
          not diff, "differs: %s" % {k: (str(a)[:40], str(b)[:40]) for k, (a, b) in diff.items()})
    one = lambda l: re.sub(r"(right|wrong)\.txt", "GUESS.txt", l)
    rl = [one(l) for l in out.splitlines() if d + "/right.txt" in l and d + "/wrong.txt" not in l]
    wl = [one(l) for l in out.splitlines() if d + "/wrong.txt" in l and d + "/right.txt" not in l]
    strip = lambda ls: [re.sub(r"[0-9a-f]{16,64}", "<sha>", l) for l in ls]
    check("%s_lines_alike: the preview's words for right.txt and wrong.txt are the same (SHA-256s left out)" % w,
          strip(rl) == strip(wl), "right: %s | wrong: %s" % ([l.strip()[:140] for l in rl], [l.strip()[:140] for l in wl]))
    # the right guess's own SHA-256 IS the secret's (the person wrote those bytes, and knows them): a row may say it as
    # the kept version's.  What must not be said: the owner's file's owner/permissions, or a SHA-256 read from the
    # owner's file where it now is (the moved-back row of a secret-* file)
    named = [x["path"].replace(H + "/", "~/") for x in plan if os.path.dirname(x["path"]) == d
             and ("settings" in x or (os.path.basename(x["path"]).startswith("secret-") and "sha256" in x))]
    check("%s_secret_unsaid: no row gives the owner's file's owner/permissions or a SHA-256 read from it" % w,
          not named, "rows: %s" % named)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
