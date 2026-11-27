#!/usr/bin/env python3
"""Linux engine: the go-back's reply counts the files and the folders whose settings it put back apart (round 12).

Real Linux run 7 on VM 119 (tests/agent/real/real-runs/linux-held-20261123/vm119-probe-run7.txt, line 118) said "Fixed
settings on 6 files." for 5 files and the folder F; run 6 said "5 files" counting F too.  Cause, read in skd/daemon.py at
2f4c20d: Undoer.attr (the real one) and DryUndoer.attr add 1 to rep["attrs"] for a file and a folder alike, and skd/cli.py
(the report) and ui/words.py (the window's reply) word that total as files.  Now the engine also sends `attrs_folders`
(how many of `attrs` are folders; `attrs` stays the total, as existing clients read it; ENGINE-API.md), and both say
"Fixed settings on 5 files and 1 folder."

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, handle_ctl undo, run_undo, Undoer.attr, DryUndoer.attr),
skd/cli.py (cmd_back --dry-run / --as-tried and its report), ui/words.py (report).  STAND-IN: the disk (a temp folder; the
store of tests/dblines/check-back-vm-held-linux.py) and the diary lines: an attr line per chmod, written by the real
daemon.journal the way on_attrib writes them (h, before, after = [mode, uid, gid]).
The wreck: as the caller, chmod 600 on 5 files and chmod 700 on the folder F (as run 7).
CONTROL: the parent 2f4c20d fails cli_words, reply_folders, dry_folders, window_words and agreement (it says "Fixed settings
on 6 files." and sends no attrs_folders):
tests/settings-count-control-20261123.txt.

Round 13: the change's own row (skd/cli.py what, said by sk list and sk show; ui/words.py what_words, said by
the window's line for a change) still said "changed settings on 6 files" from counts.attr.  The attr line already
stores the mode ([mode, uid, gid]), so daemon.summarize now sends `attr_folders` (how many of counts.attr are folders,
S_ISDIR of that mode; kept out of counts) and both say "changed settings on 5 files and 1 folder" with the reply's
helper (cli.settings_things, its twin words.settings_things).  What a go-back puts back is unchanged
(put_back_as_at_T).  CONTROL: the parent dcc060d fails row_folders, row_cli_words, row_window_words, row_agreement and
attr_dir: tests/settings-count-preview-control-20261123.txt."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, stat, sys, tempfile, time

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


W = tempfile.mkdtemp(prefix="setcount.")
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
NAMES = ("conf.txt", "data.csv", "grp.txt", "notes.txt", "own.txt")
os.makedirs(H + "/F")
for n in NAMES + ("F/inner.txt",):
    wr(H + "/" + n, os.urandom(500))
    os.chmod(H + "/" + n, 0o644)
os.chmod(H + "/F", 0o755)
os.chmod(H, 0o755)
AT_T = picture()
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
daemon.S.idle_at = CLOCK[0]

# -- the wreck: 5 files to 0600, the folder F to 0700; one attr line each, as on_attrib writes it
for n, m in [(n, 0o600) for n in NAMES] + [("F", 0o700)]:
    p_ = H + "/" + n
    s0 = os.lstat(p_)
    os.chmod(p_, m)
    s1 = os.lstat(p_)
    line("attr", p_, h=hx_of(p_), before=[s0.st_mode, s0.st_uid, s0.st_gid], after=[s1.st_mode, s1.st_uid, s1.st_gid])

# -- round 13: the change's own row (sk list / sk show, cli.what; the window's words for it, words.what_words)
# counted the 6 attr lines as "changed settings on 6 files".  REAL: daemon.groups and daemon.summarize, the code
# `list` runs for every group it shows (the `mine` filter is left out: these STAND-IN lines name no process).
GS = [daemon.summarize(g, CRED) for g in daemon.groups(read_j())]
GW = next((g for g in GS if (g.get("counts") or {}).get("attr") == 6), {})
print("group: counts %s, attr_folders %s" % (GW.get("counts"), GW.get("attr_folders")))
check("row_folders: the change's summary says 1 of its 6 attr lines is a folder (attr_folders, from the line's mode)",
      GW.get("attr_folders") == 1, "attr_folders %s" % GW.get("attr_folders"))
check("row_counts_kept: counts.attr stays 6 and attr_folders is kept out of counts (clients add counts up)",
      (GW.get("counts") or {}) == {"attr": 6}, "counts %s" % GW.get("counts"))
cw = cli.what(GW)
check("row_cli_words: sk list / sk show say \"changed settings on 5 files and 1 folder\" (it said \"6 files\")",
      cw == "changed settings on 5 files and 1 folder", "said %r" % cw)
ww = words.what_words(GW)["text"]
check("row_window_words: the window's words for the change (words.what_words) say the same",
      ww == "changed settings on 5 files and 1 folder", "said %r" % ww)
rows = [(dict(counts={"attr": 1}, attr_folders=1), "changed settings on 1 folder"),
        (dict(counts={"attr": 3}, attr_folders=2), "changed settings on 1 file and 2 folders"),
        (dict(counts={"attr": 2}), "changed settings on 2 files"),
        (dict(counts={"attr": 1}), "changed settings on 1 file"),
        (dict(counts={"attr": 2}, attr_folders=2), "changed settings on 2 folders")]
bad = [(g_, cli.what(g_), words.what_words(g_)["text"]) for g_, want in rows
       if not (cli.what(g_) == want and words.what_words(g_)["text"] == want)]
check("row_agreement: 1 folder, 1 file and 2 folders, 2 files (no attr_folders: an older engine), 1 file, 2 folders, "
      "in sk and the window", not bad, "%s" % bad)
pl = [{"before": [0o40755, UID, GID], "after": [0o40700, UID, GID]}, {"before": [0o100644, UID, GID]}, {}]
check("attr_dir: a line's stored mode tells a folder (S_ISDIR) from a file; a line without one is a file",
      [daemon.attr_dir(x) for x in pl] == [True, False, False] if hasattr(daemon, "attr_dir") else False,
      "%s" % ([daemon.attr_dir(x) for x in pl] if hasattr(daemon, "attr_dir") else "no daemon.attr_dir"))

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
rc2, outb, real = sk_back(False, tok)
print("---- sk back @T --as-tried <promise> (rc %s)\n%s" % (rc2, outb.rstrip().replace(H + "/", "~/")))
print("reply: attrs %s, attrs_folders %s" % (real.get("attrs"), real.get("attrs_folders")))
fixed = [ln.strip() for ln in outb.splitlines() if ln.strip().startswith("Fixed settings")]
check("cli_words: sk back says \"Fixed settings on 5 files and 1 folder.\" (run 7 said \"6 files\")",
      fixed == ["Fixed settings on 5 files and 1 folder."], "said %s" % fixed)
check("reply_total_kept: the reply's attrs is still the total, 6 (what existing clients read)", real.get("attrs") == 6,
      "attrs %s" % real.get("attrs"))
check("reply_folders: the reply's attrs_folders is 1 (the folder F)", real.get("attrs_folders") == 1,
      "attrs_folders %s" % real.get("attrs_folders"))
check("dry_folders: the preview's own count (DryUndoer.attr) tells the folder apart too",
      dry.get("attrs") == 6 and dry.get("attrs_folders") == 1,
      "dry attrs %s, attrs_folders %s" % (dry.get("attrs"), dry.get("attrs_folders")))
wl = [x["text"] for x in words.report(real, "back")["lines"] if x["text"].startswith("Fixed settings")]
check("window_words: the window's reply (ui/words.report) says \"Fixed settings on 5 files and 1 folder.\"",
      wl == ["Fixed settings on 5 files and 1 folder."], "said %s" % wl)
also = words.report(real, "back").get("also_said") or []
check("window_no_also_said: the new key is known to the window (no \"also said\" line, KNOWN_REPLY_KEYS)",
      not also, "also said %s" % also)
# singular and plural, and an older engine that sends no attrs_folders
cases = [({"attrs": 1, "attrs_folders": 1}, "Fixed settings on 1 folder."),
         ({"attrs": 3, "attrs_folders": 2}, "Fixed settings on 1 file and 2 folders."),
         ({"attrs": 2}, "Fixed settings on 2 files."),
         ({"attrs": 1, "attrs_folders": 0}, "Fixed settings on 1 file.")]
got = []
for extra, want in cases:
    r = dict({"ok": True, "restored": 0, "not_restored": [], "steps": []}, **extra)
    w = [x["text"] for x in words.report(r, "back")["lines"] if x["text"].startswith("Fixed settings")]
    c = "Fixed settings on %s." % cli.settings_things(extra["attrs"], extra.get("attrs_folders")) \
        if hasattr(cli, "settings_things") else None
    got.append((w == [want] and c == want, extra, w, c))
check("agreement: 1 folder, 1 file and 2 folders, 2 files (no attrs_folders: an older engine), 1 file, in both",
      all(g[0] for g in got), "%s" % [g[1:] for g in got if not g[0]])
A = picture()
check("put_back_as_at_T: after the go-back every place's kind, SHA-256 and permissions are as at T", A == AT_T,
      "differs: %s" % [k for k in set(A) | set(AT_T) if A.get(k) != AT_T.get(k)])
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
