#!/usr/bin/env python3
"""Linux engine: the go-back's reply agrees with its preview about a file that already holds its bytes, and such a file
whose settings change is said as a settings line (round 8).

Found on a real Linux (VM 119, 23 Nov 2026, tests/agent/real/real-runs/linux-words2-20261123/vm119-probe.txt): the
preview said "already as it was: log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)", and the go-back,
which writes log.txt again from its kept copy, said "Put back 8 files (3.1 MB) and 2 folders", counting it.  And a row
that holds its bytes while an owner or permissions line is put back on it was said "already as it was: P (SHA-256 ...; it
already holds those bytes; its permissions go from 0600 to 0644)": as it was, and changed, in one line.
Now: the reply counts such a file apart ("Put back 2 files ...; 2 files already held those bytes", reply key `held`, the
window's head too), and the preview says "settings put back: P (SHA-256 ...; it already holds those bytes, its
permissions go from 0600 to 0644)".

DECIDED, with the evidence below: the go-back still writes such a file again (behaviour unchanged).  On Linux that write
is what puts the file's modified time back (Undoer.change sets the line's `bm`): log.txt here holds its bytes with a
LATER modified time (the undo's write), and after the go-back its modified time is the one from before the wreck
(evidence_time).  Its permissions are put back by their own line (Undoer.attr), not by that write (evidence_settings).
So skipping the write would leave the modified time as it is now and gain nothing a person sees; it is not done.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, Undoer.change and attr, DryUndoer.plan
and _plan_settings), skd/cli.py (cmd_back --dry-run / --as-tried, print_plan, print_report), ui/words.py (back_plan,
report).  STAND-IN: the disk (a temp folder, the harness of tests/dblines/check-back-preview-words-linux.py) and the
watcher: the diary lines are written the way the watcher writes them.  `sk undo 25` is stood in for by its effect (the
old bytes written back in place, with the change line the watcher writes for that), as in that check.
The world: log.txt (11000 bytes, kept in a pack: Undoer.change's pack branch), conf.txt (6000 bytes, kept as a file: its
file branch), notes.txt, src/a.py at T; then log.txt and conf.txt truncated, conf.txt chmod 600, notes.txt deleted,
src/a.py and src/ removed; then log.txt's and conf.txt's bytes written back (the undo), log.txt's modified time later than
at T.
CONTROL: the parent ff5c05f fails conf_settings_line, words_from_a_row (it printed "already as it was: /x/P (SHA-256 ...; it
already holds those bytes; its permissions go from 0600 to 0644)"), reply_counts_apart, reply_agrees_with_preview and
window_head, and
passes the rest: tests/held-reply-control-20261123.txt."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, sys, tempfile, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli
import words

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="heldreply.")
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
CRED = (UID, [GID])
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
files = {"log.txt": os.urandom(11000), "conf.txt": os.urandom(6000), "notes.txt": os.urandom(500)}
OLD_MT = int((time.time() - 86400) * 1e9) // 1000 * 1000
for n, b in files.items():
    wr(H + "/" + n, b)
    os.chmod(H + "/" + n, 0o644)
    os.utime(H + "/" + n, ns=(OLD_MT, OLD_MT))
os.makedirs(H + "/src")
os.chmod(H + "/src", 0o755)
wr(H + "/src/a.py", os.urandom(400))
os.chmod(H + "/src/a.py", 0o644)
AT_T = picture()
MT_T = {n: os.lstat(H + "/" + n).st_mtime_ns for n in files}
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
# -- the wreck: log.txt and conf.txt truncated (log.txt kept in a pack, conf.txt as a kept file), conf.txt chmod 600,
# notes.txt deleted, src/a.py and src/ removed
lb = FS.pack_put(files["log.txt"])
with open(H + "/log.txt", "r+b") as f:
    f.truncate(0)
line("change", H + "/log.txt", h=hx_of(H + "/log.txt"), before=lb, bs=len(files["log.txt"]), bm=MT_T["log.txt"], uid=UID, size=0)
cb = keep(files["conf.txt"])
with open(H + "/conf.txt", "r+b") as f:
    f.truncate(0)
line("change", H + "/conf.txt", h=hx_of(H + "/conf.txt"), before=cb, bs=len(files["conf.txt"]), bm=MT_T["conf.txt"], uid=UID, size=0)
p = H + "/conf.txt"
st = os.lstat(p)
os.chmod(p, 0o600)
st2 = os.lstat(p)
line("attr", p, h=hx_of(p), uid=UID, before=[st.st_mode, st.st_uid, st.st_gid], after=[st2.st_mode, st2.st_uid, st2.st_gid])
p = H + "/notes.txt"
m, h, ob = meta(p), hx_of(p), keep(files["notes.txt"])
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=500, mt=MT_T["notes.txt"])
p = H + "/src/a.py"
m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=400)
m, h = meta(H + "/src"), hx_of(H + "/src")
os.rmdir(H + "/src")
line("rmdir", H + "/src", h=h, meta=m)
# -- `sk undo` of the two truncations (its effect): the old bytes back in place, the watcher's lines for those writes;
# log.txt's modified time is now (later than at T), conf.txt's set back to what it was
CLOCK[0] += 5
for n in ("log.txt", "conf.txt"):
    eb = FS.pack_put(b"")
    with open(H + "/" + n, "r+b") as f:
        f.write(files[n])
    if n == "conf.txt":
        os.utime(H + "/" + n, ns=(MT_T[n], MT_T[n]))
    line("change", H + "/" + n, h=hx_of(H + "/" + n), before=eb, bs=0, uid=UID, size=len(files[n]))
MT_BEFORE_BACK = os.lstat(H + "/log.txt").st_mtime_ns

STATUS, REPLIES = [], []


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
for x in dry.get("plan") or []:
    print("  plan: %s" % json.dumps({k: (v[:16] if k == "sha256" else v.replace(H + "/", "~/") if isinstance(v, str) else v)
                                     for k, v in x.items()}, sort_keys=True))
lines = []
for ln in outd.splitlines():
    m = re.match(r"\s+([a-zA-Z ]+): (\S+)(?: \((.*)\))?$", ln)
    if m and m.group(2).startswith(H + "/"):
        lines.append((m.group(1), os.path.relpath(m.group(2), H), m.group(3) or "", ln.strip()))
logl = [ln for how, p, t, ln in lines if p == "log.txt"]
check("log_already: log.txt (its bytes already back) is \"already as it was ... it already holds those bytes\"",
      len(logl) == 1 and logl[0].startswith("already as it was: ") and "it already holds those bytes" in logl[0],
      "%s" % [l.replace(H + "/", "~/") for l in logl])
cl = [ln for how, p, t, ln in lines if p == "conf.txt"]
check("conf_settings_line: conf.txt (its bytes already back, chmod 600 by the wreck) is a settings line: \"settings put back: "
      "conf.txt (SHA-256 ...; it already holds those bytes, its permissions go from 0600 to 0644)\", never \"already as it was\"",
      len(cl) == 1 and cl[0].startswith("settings put back: ") and "it already holds those bytes" in cl[0]
      and "its permissions go from 0600 to 0644" in cl[0] and AT_T["conf.txt"][1][:16] in cl[0],
      "%s" % [l.replace(H + "/", "~/") for l in cl])
pv_put = sorted(p for how, p, t, ln in lines if how == "put back")
pv_held = sorted(p for how, p, t, ln in lines if "it already holds those bytes" in ln)
check("no_contradiction: no preview line says \"already as it was\" and \"go from\" together",
      not any(ln.startswith("already as it was") and " go from " in ln for how, p, t, ln in lines))
# the words alone, from a plan row as the engine sends it (holds and settings on one row): the parent said "already as it
# was: P (SHA-256 ...; it already holds those bytes; its permissions go from 0600 to 0644)"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    cli.print_plan(ctx, {"ok": True, "dry": True, "plan": [{"path": "/x/P", "after": "file", "sha256": "ab" * 32, "size": 3,
                                                          "holds": True, "settings": [["permissions", "0600", "0644"]]}]}, "T")
row_ln = [ln.strip() for ln in buf.getvalue().splitlines() if "/x/P" in ln]
check("words_from_a_row: a plan row that holds its bytes and carries a permissions change is printed as \"settings put back: P "
      "(SHA-256 ...; it already holds those bytes, its permissions go from 0600 to 0644)\"",
      row_ln == ["settings put back: /x/P (SHA-256 %s; it already holds those bytes, its permissions go from 0600 to 0644)" % ("ab" * 8)],
      "%s" % row_ln)
bp = words.back_plan(dry, T)
btext = " ".join(x["text"] for x in bp["sentences"])
print("window preview: %s" % btext)

rc2, outb, real = sk_back(False, tok)
print("---- sk back @T --as-tried <promise> (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
print("reply: restored %s, held %s, attrs %s, bytes %s" % (real.get("restored"), real.get("held"), real.get("attrs"), real.get("bytes")))
A = picture()
head = next((ln for ln in outb.splitlines() if ln.startswith("Put ")), "")
check("reply_counts_apart: the reply counts the two files that already held their bytes apart: \"Put back 2 files ...; 2 files "
      "already held those bytes\" (`restored` 2, `held` 2)",
      real.get("restored") == 2 and real.get("held") == 2 and head.startswith("Put back 2 files")
      and head.endswith("; 2 files already held those bytes."), "head %r" % head)
check("reply_agrees_with_preview: the files the preview said \"put back\" are as many as the reply's put back, and those it said "
      "already hold their bytes as many as its \"already held\"",
      len(pv_put) == real.get("restored") and len(pv_held) == (real.get("held") or 0),
      "preview put back %s, already holds %s; reply restored %s, held %s" % (pv_put, pv_held, real.get("restored"), real.get("held")))
# the counts too (VM 115 gate, 2 Dec: back to M2 the preview's `restored` was 5 and the go-back's 0): the preview's reply
# counts a file that already holds its bytes apart, as the go-back's does.  CONTROL: main 3e1f72a fails it
check("preview_counts_agree: the preview's reply has the go-back's `restored` and `held` (2 and 2)",
      dry.get("restored") == real.get("restored") == 2 and (dry.get("held") or 0) == (real.get("held") or 0) == 2,
      "preview restored %s, held %s; go-back restored %s, held %s" % (dry.get("restored"), dry.get("held"),
                                                                   real.get("restored"), real.get("held")))
wr_ = words.report(real, "back")
wh = (wr_.get("head") or {}).get("text", "")
check("window_head: the window's answer says it too, and its preview does not count them as put back",
      wh.startswith("Put back 2 files") and "2 files already held those bytes" in wh and "2 files put back" in btext
      and "1 file whose bytes stay and whose settings are put back" in btext,
      "head %r; preview %r" % (wh, btext[:200]))
check("promise_kept: the --as-tried go-back runs and names nothing as not previewed", bool(tok) and rc2 == 0
      and "NOT AS PREVIEWED" not in outb, "rc=%s" % rc2)
mt_after = os.lstat(H + "/log.txt").st_mtime_ns
check("evidence_time: log.txt held its bytes with a later modified time (%d s later); after the go-back's write its modified "
      "time is the one from before the wreck: that write is what puts the time back" % ((MT_BEFORE_BACK - MT_T["log.txt"]) // 10 ** 9),
      MT_BEFORE_BACK != MT_T["log.txt"] and mt_after == MT_T["log.txt"],
      "at T %d, before the go-back %d, after %d" % (MT_T["log.txt"], MT_BEFORE_BACK, mt_after))
check("evidence_settings: conf.txt's permissions are 0644 after the go-back (its attr line, not the write)",
      A.get("conf.txt", (None,) * 3)[2] == "0644" and (real.get("attrs") or 0) >= 1, "conf.txt %s, attrs %s" % (A.get("conf.txt"), real.get("attrs")))
diff = {k: (AT_T.get(k), A.get(k)) for k in set(AT_T) | set(A) if AT_T.get(k) != A.get(k)}
check("put_back_as_at_T: after the go-back every place's kind, SHA-256, permissions and owner are as at T",
      not diff, "differs: %s" % {k: (str(a)[:60], str(b)[:60]) for k, (a, b) in diff.items()})
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
