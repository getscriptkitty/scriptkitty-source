#!/usr/bin/env python3
"""Linux engine + the sk client: the first go-back a new person runs reads as the success it is (W59).

Found in the README's real recording (main a294013, docs/sk-back.cast; a fresh install in the try box, the service started
under 2 minutes before): `sk back 2m` put back all 38 files, then printed in red "Could not put back: (anything older)
ScriptKitty does not remember that far back", and ended with a 4-line paragraph naming /run, /tmp, /var/lib/apt/lists ...
Now: a go-back to a time before the service's FIRST start, when its diary goes back to that start, says one plain line
("ScriptKitty started 1 min ago, so nothing from before then was kept.") under what was put back, not red and not under
"Could not put back", and exits 0; the places nothing is ever kept in are one line (how many, that a change there is not
back, sk status for the list), with every name under --all / -v and in --json.  Truth (W40): a file that really was not
put back is still red under "Could not put back"; a time before the diary's start after an EARLIER run (history let go,
or a restart) is still the red "(anything older)" row; a client that predates this prints the line too.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, the before-start decision,
before_start_row, left_out_view), skd/cli.py (cmd_back, print_report, print_plan, left_lines, places_line).  STAND-IN:
the disk (a temp folder, the harness of tests/dblines/check-back-held-reply-linux.py), the watcher (diary lines written
the way it writes them), the service's start (S.started, S.ran_before set as start-up sets them), and the list of places
never kept (not_kept_view returns the try box's rows: /run, /tmp, /dev/shm as memory disks, the rest as default rules).
Usage: check-back-first-words-linux.py [REPO] [OLD_CLIENT_REPO]   (REPO = the tree under test; OLD_CLIENT_REPO = a tree
whose skd/cli.py predates this, for the old-client row; skipped when not given).
CONTROL: main a294013 as REPO fails fresh_no_red, fresh_rc0, fresh_line, fresh_line_under_head, places_one_line,
verbose_flag, preview_line, json_row, lost_and_line and age_words (it prints the red "(anything older)" row and the
paragraph naming every place, exit 1), and passes the other 6: tests/first-words-control-20261205.txt."""
import argparse, atexit, contextlib, errno, importlib.util, io, json, os, re, shutil, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OLD = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else None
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


def scratch():
    """A scratch folder whose files the client does not count as churn (/tmp/, /var/tmp/, /var/cache/ at the top, or a
    hidden cache folder): under such a folder c.txt is folded into the caches count and the rows test the path, not the
    go-back.  The first that is writable and not churn of: SK_ROW_SCRATCH, the tree under test, the working folder, the
    temp folder."""
    for base in (os.environ.get("SK_ROW_SCRATCH"), R, os.getcwd(), tempfile.gettempdir()):
        if not base or cli.is_churn(os.path.abspath(base) + "/firstwords.x/disk/home/c.txt"):
            continue
        try:
            return tempfile.mkdtemp(prefix="firstwords.", dir=base)
        except OSError:
            continue
    return None


W = scratch()
if W is None:
    print("FAIL scratch: no writable folder outside the churn folders (set SK_ROW_SCRATCH)")
    sys.exit(1)
print("info scratch=%s" % W)


def drop_scratch():
    """Remove the scratch folder.  First close what this row still holds open inside it (the journal file, the stand-in
    disk's two folder handles); then rmtree up to 5 times, 0.2 s apart, and on each try that leaves the folder say what
    it still held and the first error; last, rmdir it and say why not when that fails."""
    fds = []
    st = getattr(daemon, "S", None)
    if st is not None:
        fds.append(getattr(st, "jfd", None))
    fs = globals().get("FS")
    if fs is not None:
        fds += [getattr(fs, "sfd", None), getattr(fs, "mfd", None)]
    for fd in fds:
        if isinstance(fd, int) and fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    errs = []

    def note(fn, path, exc):
        ex = exc[1] if isinstance(exc, tuple) else exc
        errs.append("%s %s %s" % (getattr(fn, "__name__", fn), path, errno.errorcode.get(getattr(ex, "errno", None), ex)))

    kw = {"onexc": note} if sys.version_info >= (3, 12) else {"onerror": note}
    for i in range(5):
        shutil.rmtree(W, **kw)
        if not os.path.lexists(W):
            return
        try:
            held = sorted(os.listdir(W))
        except OSError as ex:
            held = ["<listdir %s>" % errno.errorcode.get(ex.errno, ex.errno)]
        print("info scratch_retry=%d held=%s first_err=%s" % (i + 1, held[:8], errs[:1]), flush=True)
        del errs[:]
        time.sleep(0.2)
    try:
        os.rmdir(W)
    except OSError as ex:
        print("info scratch_left=%s %s" % (W, errno.errorcode.get(ex.errno, ex.errno)), flush=True)


atexit.register(drop_scratch)
open(W + "/.disposable", "w").close()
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
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
NEXT = [100]
hx_of = lambda p: X.handle_of(path=p).hex()
# the try box's places never kept (the recording's list): memory disks and default rules
NOT_KEPT = ([{"path": p, "kind": "memory", "why": "the system's own memory disk"} for p in ("/run", "/tmp", "/dev/shm")]
            + [{"path": p, "kind": "rule", "why": "left out by default"} for p in
               ("/var/cache", "/var/log", "/var/lib/systemd", "/var/lib/apt/lists", "/var/tmp", "/proc", "/sys")])


def read_j():
    out = []
    try:
        f = open(JPATH, "rb")
    except OSError:
        return out
    for ln in f:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def fresh_state(started, ran_before):
    """A service as start-up leaves it: S.started now-ish; ran_before as an "alive" file there or not sets it."""
    if os.path.exists(JPATH):
        os.unlink(JPATH)
    daemon.S = daemon.State()
    daemon.WHO = daemon.ProcTable()
    S = daemon.S
    S.fss = [FS]
    S.by_dev = {FS.dev: FS}
    S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    S.watching = True
    S.idle_at = time.time() - 100000
    S.started = started
    if hasattr(S, "ran_before"):
        S.ran_before = ran_before
    return S


daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
for f in ("lease_want", "lease_drop", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
daemon.not_kept_view = lambda: ([dict(x) for x in NOT_KEPT], [])
daemon.can_list = lambda *a, **k: True


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


def delete(p, t, kept=True):
    st = os.lstat(p)
    m, h = [st.st_mode, st.st_uid, st.st_gid], hx_of(p)
    ob = keep(open(p, "rb").read()) if kept else "o:k-never-written-%d" % NEXT[0]
    NEXT[0] += 1
    os.unlink(p)
    return daemon.journal("delete", p, None, t=t, fs=MNT, h=h, obj=ob, meta=m, size=st.st_size)


REPLIES = []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        return daemon.request(dict(req), UID, [GID])
    r = daemon.handle_ctl("undo", (req, CRED))
    REPLIES.append(json.loads(json.dumps(r)))
    return r


def sk_back(mod, T, dry=False, all_=False, as_json=False):
    mod.ask = via_engine
    mod.SHOW_ALL[0] = all_
    ctx = argparse.Namespace(json=as_json)
    args = argparse.Namespace(time="@%.4f" % T, only=None, all=all_, dry_run=dry, as_tried=None, finish=False)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = mod.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue(), (REPLIES[-1] if REPLIES else {})


def world(started_ago, ran_before, lost=False):
    """The service started `started_ago` s ago; after its start 3 files are deleted (one with no kept copy if `lost`).
    -> T, a moment 2 min ago (before the start)."""
    now = time.time()
    S = fresh_state(now - started_ago, ran_before)
    for n in ("a.txt", "b.txt", "c.txt"):
        wr(H + "/" + n, os.urandom(300))
    t = S.started + 1
    for i, n in enumerate(("a.txt", "b.txt", "c.txt")):
        delete(H + "/" + n, t + i, kept=not (lost and n == "c.txt"))
    return now - 120


def red_in(out):
    return "Could not put back" in out or "does not remember that far back" in out or "(anything older)" in out


SHORT = re.compile(r"^ *Not looked at: (\d+) places where nothing is ever kept; anything deleted or changed there is not "
                   r"back \(sk status lists them\)\.$", re.M)

# ---- A. the try box: a fresh install, started 75 s ago, `sk back 2m`
T = world(75, False)
rc, out, rep = sk_back(cli, T)
print("---- A. fresh install, sk back 2m (rc %s)\n%s" % (rc, out.rstrip().replace(H + "/", "~/")))
check("fresh_all_back: the 3 files deleted after the start are back", all(os.path.exists(H + "/" + n) for n in ("a.txt", "b.txt", "c.txt")))
check("fresh_no_red: no \"Could not put back\", no \"(anything older)\", no \"does not remember that far back\"", not red_in(out))
check("fresh_rc0: the exit code is 0 (everything kept came back)", rc == 0, "rc %r" % (rc,))
line = "ScriptKitty started 1 min ago, so nothing from before then was kept."
check("fresh_line: one plain line \"%s\"" % line, out.count(line) == 1)
lines = out.splitlines()
head_i = next((i for i, l in enumerate(lines) if "Put back 3 files" in l), None)
li = next((i for i, l in enumerate(lines) if l == line), None)
check("fresh_line_under_head: it follows \"Put back 3 files ...\" before the bookmark lines",
      head_i is not None and li is not None and li > head_i
      and all(not l.startswith(("To take this back", "Bookmark saved")) for l in lines[head_i:li]))
m = SHORT.search(out)
check("places_one_line: the places never kept are ONE line naming how many (%d) and sk status" % len(NOT_KEPT),
      m is not None and int(m.group(1)) == len(NOT_KEPT) and "/var/lib/apt/lists" not in out and "Not looked at, because" not in out)

# ---- A2. same, --all (and -v parses to it): every name, the engine's own words
T = world(75, False)
rc2, out2, _ = sk_back(cli, T, all_=True)
check("places_all_names: with --all every place is named (the engine's words)",
      "Not looked at, because nothing in these places is ever kept" in out2 and "/var/lib/apt/lists" in out2 and not SHORT.search(out2))
src = open(R + "/skd/cli.py").read()
check("verbose_flag: `sk back` takes -v / --verbose as --all", '"--all", "-v", "--verbose", dest="all"' in src)

# ---- A3. the preview: same words
T = world(75, False)
rcp, outp, _ = sk_back(cli, T, dry=True)
print("---- A3. preview (rc %s)\n%s" % (rcp, outp.rstrip()))
check("preview_line: the preview says the plain line and no \"would NOT be put back: (anything older)\"",
      line in outp and "(anything older)" not in outp and SHORT.search(outp) is not None, outp[-400:].replace("\n", " | "))

# ---- A4. --json: the row a program reads
T = world(75, False)
rcj, outj, repj = sk_back(cli, T, as_json=True)
bs = [x for x in (repj.get("left") or []) if x.get("kind") == "before_start"]
pl = [x for x in (repj.get("left") or []) if x.get("kind") == "places"]
check("json_row: the reply is ok, has no not_restored, and carries a left row kind before_start with its say and started",
      repj.get("ok") is True and not repj.get("not_restored") and len(bs) == 1 and bs[0].get("say") == line
      and abs(bs[0].get("started", 0) - daemon.S.started) < 1, json.dumps(bs))
check("json_places_named: --json keeps every name of the places row", len(pl) == 1 and "/var/lib/apt/lists" in (pl[0].get("names") or []))

# ---- B. truth: a file that really was not put back is still red, beside the plain line
T = world(75, False, lost=True)
rcb, outb, repb = sk_back(cli, T)
print("---- B. fresh install, c.txt's kept copy missing (rc %s)\n%s" % (rcb, outb.rstrip().replace(H + "/", "~/")))
check("lost_still_red: c.txt, not put back, is under \"Could not put back\" and the exit code is 1",
      "Could not put back" in outb and "c.txt" in outb.split("Could not put back", 1)[1] and rcb == 1, "rc %r" % (rcb,))
check("lost_and_line: the plain before-start line is still said, and \"(anything older)\" is not", line in outb and "(anything older)" not in outb)

# ---- C. truth: an earlier run (a restart): a time before the diary's start stays the red "(anything older)" row
T = world(75, True)
rcc, outc, repc = sk_back(cli, T)
print("---- C. not the first run, sk back 2m (rc %s)\n%s" % (rcc, outc.rstrip().replace(H + "/", "~/")))
check("restart_still_red: after an earlier run the red \"(anything older) ScriptKitty does not remember that far back\" "
      "stays, exit 1, and no before-start line", "(anything older)" in outc and "does not remember that far back" in outc
      and rcc == 1 and "nothing from before then was kept" not in outc, "rc %r" % (rcc,))

# ---- D. a time after the start: neither line
T = world(300, False)
rcd, outd, _ = sk_back(cli, daemon.S.started + 0.5)
check("after_start_quiet: a go-back to after the start says neither line, exit 0",
      "nothing from before then was kept" not in outd and not red_in(outd) and rcd == 0, "rc %r" % (rcd,))

# ---- E. words for the age
if hasattr(daemon, "before_start_row"):
    now = 1_000_000.0
    got = [daemon.before_start_row(now - a, now)["say"] for a in (5, 75, 7300, 90000, 200000)]
    want = ["ScriptKitty started 5 s ago, so nothing from before then was kept.",
            "ScriptKitty started 1 min ago, so nothing from before then was kept.",
            "ScriptKitty started 2 h ago, so nothing from before then was kept.",
            "ScriptKitty started 1 day ago, so nothing from before then was kept.",
            "ScriptKitty started 2 days ago, so nothing from before then was kept."]
    check("age_words: s / min / h / day / days", got == want, "%s" % got)
else:
    check("age_words: s / min / h / day / days", False, "no before_start_row")

# ---- F. a client from before this change prints the line too (nothing said by the engine goes unsaid)
if OLD:
    spec = importlib.util.spec_from_file_location("cli_old", OLD + "/skd/cli.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    T = world(75, False)
    rco, outo, _ = sk_back(old, T)
    check("old_client_says_it: a client that predates this prints the before-start line and no red",
          line in outo and not red_in(outo), "rc %r" % (rco,))

print("\n%d ok, %d FAIL%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
