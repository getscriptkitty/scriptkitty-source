#!/usr/bin/env python3
"""Linux engine: three things the go-back preview said wrong on a real Linux (VM 119, 23 Nov 2026, round 7:
tests/agent/real/real-runs/linux-e2e-20261123/README.txt, "Found, not fixed"), now said right.  Words only: what the
go-back puts back is not changed.
  1. one rename was named twice: "moved away: README-old.md (back to readme.md)" and "moved back: readme.md (from
     README-old.md)".  Now only the "moved back" line names it (the window already counted it once).
  2. after `sk undo 25` had already put log.txt back, the preview still said "put back: log.txt".  Now the plan row
     carries "holds" (the file there now has the same size and SHA-256 as the copy) and the line says
     "already as it was: log.txt (SHA-256 ...; it already holds those bytes)".
  3. keep.sh's settings line came last, after the folders.  Now the plan is in name order, the settings rows too.

Usage: python3 tests/dblines/check-back-preview-words-linux.py [REPO]
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, DryUndoer.plan and _plan_settings,
the promise), skd/cli.py (cmd_back --dry-run / --as-tried, print_plan).  STAND-IN: the disk (a temp folder, the harness of
tests/dblines/check-back-settings-linux.py) and the watcher: the diary lines are written the way the watcher writes them.
`sk undo 25` is stood in for by its effect: log.txt's old bytes written back in place, with the change line the watcher
writes for that (the real undo is shown on VM 119: tests/agent/real/real-runs/linux-words2-20261123/).
The world, as on VM 119 (smaller): log.txt, readme.md, keep.sh 0755, notes.txt, src/a.py at T; then log.txt truncated,
readme.md renamed README-old.md, keep.sh chmod 600, notes.txt deleted, src/a.py and src/ removed, out.txt made; then
log.txt's bytes put back.
THE JUDGE reads the preview's lines: each place named once (the rename by its "moved back" line), log.txt's line says it
already holds those bytes and not "put back", the lines' places in name order.  Then the --as-tried go-back: rc 0, no
NOT AS PREVIEWED, and every place's SHA-256, permissions, owner as at T (what is put back is not changed).
CONTROL: the parent 94c90fe fails rename_named_once, log_already_holds and name_order, and passes the go-back checks:
tests/preview-words-linux-control-20261123.txt."""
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


W = tempfile.mkdtemp(prefix="pvwords.")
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
files = {"log.txt": os.urandom(11000), "readme.md": os.urandom(300), "keep.sh": b"#!/bin/sh\necho hi\n",
         "notes.txt": os.urandom(500)}
for n, b in files.items():
    wr(H + "/" + n, b)
    os.chmod(H + "/" + n, 0o644)
os.chmod(H + "/keep.sh", 0o755)
os.makedirs(H + "/src")
os.chmod(H + "/src", 0o755)
wr(H + "/src/a.py", os.urandom(400))
os.chmod(H + "/src/a.py", 0o644)
AT_T = picture()
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
# -- the wreck, as on VM 119: line A truncates log.txt; line B the rest
lb = FS.pack_put(files["log.txt"])
with open(H + "/log.txt", "r+b") as f:
    f.truncate(0)
line("change", H + "/log.txt", h=hx_of(H + "/log.txt"), before=lb, uid=UID, size=0)
CLOCK[0] += 5
p = H + "/notes.txt"
m, h, ob = meta(p), hx_of(p), keep(files["notes.txt"])
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=500)
h = hx_of(H + "/readme.md")
os.rename(H + "/readme.md", H + "/README-old.md")
line("rename", H + "/readme.md", to=H + "/README-old.md", h=h, uid=UID)
p = H + "/keep.sh"
st = os.lstat(p)
os.chmod(p, 0o600)
st2 = os.lstat(p)
line("attr", p, h=hx_of(p), uid=UID, before=[st.st_mode, st.st_uid, st.st_gid], after=[st2.st_mode, st2.st_uid, st2.st_gid])
p = H + "/src/a.py"
m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=400)
m, h = meta(H + "/src"), hx_of(H + "/src")
os.rmdir(H + "/src")
line("rmdir", H + "/src", h=h, meta=m)
wr(H + "/out.txt", b"made by the agent")
line("create", H + "/out.txt", h=hx_of(H + "/out.txt"), uid=UID)
# -- `sk undo 25` (its effect): log.txt's old bytes back in place, and the watcher's line for that write
CLOCK[0] += 5
eb = FS.pack_put(b"")
with open(H + "/log.txt", "r+b") as f:
    f.write(files["log.txt"])
line("change", H + "/log.txt", h=hx_of(H + "/log.txt"), before=eb, uid=UID, size=len(files["log.txt"]))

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


P0 = picture()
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
said = {}
for how, p, tail, ln in lines:
    said.setdefault(p, []).append(ln)
    for q in re.findall(re.escape(H) + r"/\S+?(?=\)|;|$)", tail):
        said.setdefault(os.path.relpath(q, H), []).append(ln)
ren = [ln for how, p, tail, ln in lines if "README-old.md" in ln]
check("rename_named_once: the rename readme.md -> README-old.md is said in one line, \"moved back: readme.md (from "
      "README-old.md)\", and no \"moved away\" line", len(ren) == 1 and ren[0].startswith("moved back: ")
      and not any(how == "moved away" for how, p, t, ln in lines), "lines naming it: %s" % [r.replace(H + "/", "~/") for r in ren])
logl = [ln for how, p, tail, ln in lines if p == "log.txt"]
check("log_already_holds: log.txt (its bytes already back) is said to already hold those bytes, not \"put back\"",
      len(logl) == 1 and "it already holds those bytes" in logl[0] and not logl[0].startswith("put back:")
      and AT_T["log.txt"][1][:16] in logl[0], "%s" % [l.replace(H + "/", "~/") for l in logl])
order = [p for how, p, tail, ln in lines]
check("name_order: the preview's lines are in name order (keep.sh's settings line among the others, not last)",
      order == sorted(order) and "keep.sh" in order, "order: %s" % order)
kl = [ln for how, p, tail, ln in lines if p == "keep.sh"]
check("keep_settings_said: keep.sh's line says its permissions go from 0600 to 0755", len(kl) == 1
      and "its permissions go from 0600 to 0755" in kl[0], "%s" % [l.replace(H + "/", "~/") for l in kl])
check("every_place_once: each place is the subject of one line", len(order) == len(set(order)), "%s" % order)

B = picture()
rc2, outb, real = sk_back(False, tok)
print("---- sk back @T --as-tried <promise> (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
A = picture()
check("dry_run_wrote_nothing: the preview left every place as it was (SHA-256, permissions, owner)", B == P0 and rc == 0,
      "rc=%s" % rc)
check("promise_kept: the --as-tried go-back runs and names nothing as not previewed", bool(tok) and rc2 == 0
      and "NOT AS PREVIEWED" not in outb, "rc=%s" % rc2)
diff = {k: (AT_T.get(k), A.get(k)) for k in set(AT_T) | set(A) if AT_T.get(k) != A.get(k)}
check("put_back_as_at_T: after the go-back every place's kind, SHA-256, permissions and owner are as at T (what is put back "
      "is not changed by this fix)", not diff, "differs: %s" % {k: (str(a)[:60], str(b)[:60]) for k, (a, b) in diff.items()})
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
