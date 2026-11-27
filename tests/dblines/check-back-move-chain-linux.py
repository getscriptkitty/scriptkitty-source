#!/usr/bin/env python3
"""Linux engine: the preview's and the go-back's words for moves through a moved folder, and for places where nothing
is now (row 13; a checker's three points on 195fba9, 22 Nov).  195fba9 said a move whose net effect is nothing
as "left as it is" and counted "Moved N things back" as things that end elsewhere (Undoer.net_moved).  The checker:
 (a) a folder moved and then something inside it moved from its new path: net_moved keys each thing by the path it
     was moved to and does not follow a later move of the folder it is in, so it may count a move too many;
 (b) DryUndoer.plan marks every "nothing" row whose place does not exist now as "left as it is (nothing is there
     now)", broader than the rename case: a thing made after T inside a folder the go-back moves is re-keyed to the
     folder's old place, which does not exist now, and the window then counts it as "a place as it is now", not as
     a thing taken away;
 (c) the Mac and Windows words: tests/mac/check-mac-move-back.py and tests/win/check-win-move-back.py.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", pick, net_out, run_undo, Undoer, DryUndoer,
promise_token), skd/cli.py (cmd_back --dry-run / --as-tried, print_plan, after_report), ui/words.py (back_plan, report).
STAND-IN: the disk (a temp folder, the harness of tests/dblines/check-back-net-move-linux.py) and the watcher: the diary
lines are written the way the watcher writes them, not by a watcher.

Each case runs in its own process with its own disk: T, the agent's changes and their lines, `sk back @T --dry-run`,
a picture of the home (per place: identity, kind, SHA-256), `sk back @T --as-tried <promise>`, the picture again.  THE
JUDGE reads every printed preview line against the two pictures, not against the code's own idea of them:
  "left as it is: P"     P holds the same thing (identity and bytes) before and after, or nothing both times;
  "taken away: P"        something is at P before, nothing after, and that thing is nowhere in the home after;
  "moved back: P (from Q)", "moved back with its folder: P (from Q)"   P after is the thing that was at Q before;
  "moved away: P (back to Q)"    the thing at P before is at Q after, and nothing is at P;
and each thing the go-back takes away (an identity in the first picture and not in the second) has its own
"taken away" line at the place where it is before the go-back.
  "put back: P (SHA-256 s)"  P after is a file with that SHA-256;
(no line at all passes only when the go-back changes nothing in the home)
The count: "Moved N things back" (the go-back) and the dry run's count are the things that end in another folder or
under another name: identities whose (folder identity, name) differs between the pictures (a thing carried inside a
moved folder keeps its folder and its name, so it is not one more).  The window's preview: its "N thing(s) moved back"
and "N thing(s) made after that time taken away" are judged by the same pictures.  And the put-back itself: every
file's SHA-256 after the go-back is its SHA-256 at T, identities as the pictures say (what is put back must not change).
CONTROL: the parent d7b88bf (tests/move-chain-words-control-20261123.txt)."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CASES = ("chain_inside", "chain_back_to_its_name", "chain_out", "chain_round2", "made_in_moved_folder",
         "made_then_folder_moved", "made_then_deleted", "made_then_renamed", "plain_round2")


def run_case(case):
    sys.path.insert(0, R + "/skd")
    sys.path.insert(0, R + "/ui")
    import daemon
    import sysx as X
    import cli
    import words

    fails, NOK = [], [0]

    def check(name, ok, detail=""):
        print(("ok   " if ok else "FAIL ") + case + "." + name + ((": " + detail) if detail else ""))
        (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))

    W = tempfile.mkdtemp(prefix="mvchain.")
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

    def mv(a, b):                      # the agent (or a go-back seen by the watcher) moves a to b
        h = hx_of(H + "/" + a)
        os.rename(H + "/" + a, H + "/" + b)
        line("rename", H + "/" + a, to=H + "/" + b, h=h, uid=UID)

    def make(a, data=None):
        wr(H + "/" + a, data if data is not None else os.urandom(64))
        line("create", H + "/" + a, h=hx_of(H + "/" + a), uid=UID)

    S.started = CLOCK[0] - 1000
    os.makedirs(H + "/F")
    files = {"F/x.txt": os.urandom(200), "F/z.txt": os.urandom(90), "a.txt": os.urandom(100)}
    for n, b in files.items():
        wr(H + "/" + n, b)

    def picture():
        """place (relative) -> (identity, kind, SHA-256 or None, folder identity, name)."""
        out = {}
        for d, dirs, fl in os.walk(H):
            for n in dirs + fl:
                p = os.path.join(d, n)
                st = os.lstat(p)
                sha = hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else None
                out[os.path.relpath(p, H)] = (st.st_ino, "dir" if os.path.isdir(p) else "file", sha,
                                              os.lstat(d).st_ino, n)
        return out

    AT_T = picture()
    CLOCK[0] += 5
    T = CLOCK[0]
    CLOCK[0] += 1
    # the agent, per case
    if case == "chain_inside":                      # (a) the folder moved, then a file in it moved from its new path
        mv("F", "G")
        mv("G/x.txt", "G/y.txt")
    elif case == "chain_back_to_its_name":          # (a) a file renamed, its folder moved, the file renamed back to
        mv("F/x.txt", "F/y.txt")                    # its own name from the folder's new path: net, only the folder
        mv("F", "G")                                # moved (195fba9's net_moved kept y.txt under F/ and counted 3)
        mv("G/y.txt", "G/x.txt")
    elif case == "chain_out":                       # (a) the folder moved, then a file taken out of it
        mv("F", "G")
        mv("G/x.txt", "x-out.txt")
    elif case in ("chain_round2", "plain_round2"):  # (a) the first go-back's own moves are in the stretch too
        if case == "chain_round2":
            mv("F", "G")
            mv("G/x.txt", "G/y.txt")
        else:
            mv("a.txt", "a-renamed.txt")
    elif case == "made_in_moved_folder":            # (b) the folder moved, then a file made in it
        mv("F", "G")
        make("G/new.txt")
    elif case == "made_then_folder_moved":          # (b) a file made in the folder, then the folder moved
        make("F/new.txt")
        mv("F", "G")
    elif case == "made_then_deleted":               # (b) a file made after T and deleted after T
        make("n.txt", b"made and gone")
        p = H + "/n.txt"
        st = os.lstat(p)
        h, ob = hx_of(p), keep(open(p, "rb").read())
        os.unlink(p)
        line("delete", p, h=h, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=13)
    elif case == "made_then_renamed":               # (b) a file made after T at one place, then moved to another
        make("m1.txt")
        mv("m1.txt", "m2.txt")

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

    if case in ("chain_round2", "plain_round2"):
        # round 1: a go-back to T; then the watcher's lines for that go-back's own moves, in the order it made them
        before1 = picture()
        rc, out, r1 = sk_back(False)
        print("---- %s ROUND 1: sk back @T (rc %s)\n%s" % (case, rc, out.rstrip()))
        CLOCK[0] = max(CLOCK[0], time.time() - 60)
        if case == "chain_round2":
            h = hx_of(H + "/G/x.txt") if os.path.exists(H + "/G/x.txt") else hx_of(H + "/F/x.txt")
            line("rename", H + "/G/y.txt", to=H + "/G/x.txt", h=h, uid=UID)
            line("rename", H + "/G", to=H + "/F", h=hx_of(H + "/F"), uid=UID)
        else:
            line("rename", H + "/a-renamed.txt", to=H + "/a.txt", h=hx_of(H + "/a.txt"), uid=UID)
        make("new2.txt", b"made by the agent, round 2")
        time.sleep(0.05)

    def token(out):
        return next((ln.split("--as-tried ", 1)[1].strip() for ln in out.splitlines() if "--as-tried " in ln), None)

    rc, outd, dry = sk_back(True)
    tok = token(outd)
    print("---- %s: sk back @T --dry-run (rc %s)\n%s" % (case, rc, outd.rstrip()))
    wdry = " ".join(s["text"] for s in words.back_plan(dry, T)["sentences"])
    print("window preview: " + wdry)
    B = picture()
    rc, outb, real = sk_back(False, tok)
    print("---- %s: sk back @T --as-tried <promise> (rc %s)\n%s" % (case, rc, outb.rstrip()))
    w = words.report(real)
    wreal = " ".join(s["text"] for s in [w.get("head") or {"text": ""}] + list(w.get("lines") or []))
    print("window report: " + wreal)
    A = picture()
    rel = lambda p: os.path.relpath(p, H)
    print("picture before the go-back: %s" % json.dumps({k: [v[1], v[2] and v[2][:12]] for k, v in sorted(B.items())}))
    print("picture after the go-back:  %s" % json.dumps({k: [v[1], v[2] and v[2][:12]] for k, v in sorted(A.items())}))

    # THE JUDGE: every preview line against the two pictures
    wrong, said = [], 0
    for ln in outd.splitlines():
        s = ln.strip()
        m = re.match(r"(left as it is|taken away|moved back with its folder|moved back|moved away|put back|folder made again): "
                     r"(\S+)(?: \((.*)\))?$", s)
        if not m or not m.group(2).startswith(H):
            continue
        said += 1
        how, p, tail = m.group(1), rel(m.group(2)), m.group(3) or ""
        b, a = B.get(p), A.get(p)
        if how == "left as it is":
            ok = (b is None and a is None) or (b is not None and a is not None and b[:3] == a[:3])
        elif how == "taken away":           # and the thing there is gone from the home, not moved elsewhere in it
            ok = b is not None and a is None and b[0] not in {v[0] for v in A.values()}
        elif how.startswith("moved back"):
            q = rel(tail[5:]) if tail.startswith("from ") else None
            ok = q is not None and a is not None and B.get(q) is not None and B[q][0] == a[0]
        elif how == "moved away":
            q = rel(tail[8:]) if tail.startswith("back to ") else None
            ok = q is not None and b is not None and a is None and A.get(q) is not None and A[q][0] == b[0]
        elif how == "put back":
            ok = a is not None and a[2] is not None and tail.startswith("SHA-256 ") and a[2].startswith(tail[8:])
        else:
            ok = a is not None and a[1] == "dir"
        if not ok:
            wrong.append("%s (before %s, after %s)" % (s.replace(H + "/", ""), b and b[1:3], a and a[1:3]))
    check("preview_lines_true: each printed place says what is there before and after the go-back",
          (said > 0 or {k: v[:3] for k, v in B.items()} == {k: v[:3] for k, v in A.items()}) and not wrong,
          "%d lines, wrong: %s" % (said, wrong))
    ib, ia = {v[0]: (v[3], v[4]) for v in B.values()}, {v[0]: (v[3], v[4]) for v in A.values()}
    taken = [ln.strip().split(": ", 1)[1] for ln in outd.splitlines() if ln.strip().startswith("taken away: ")]
    unnamed = [p for p, v in B.items() if v[0] not in ia and H + "/" + p not in taken]
    check("removed_named: each thing the go-back takes away is named `taken away:` where it is now", not unnamed,
          "not named: %s" % unnamed)
    truth = sum(1 for i in ib if i in ia and ib[i] != ia[i])
    nreal = real.get("renamed", 0) or 0
    m = re.search(r"Moved (\d+) things? back", outb)
    check("go_back_moved_count: `Moved N things back` is the things that end in another folder or under another name",
          nreal == truth and (int(m.group(1)) if m else 0) == truth,
          "truth %d, reply renamed %s, printed %s" % (truth, real.get("renamed"), m.group(0) if m else "nothing"))
    check("dry_moved_count: the dry run counts the same", (dry.get("renamed", 0) or 0) == truth,
          "truth %d, dry renamed %s" % (truth, dry.get("renamed")))
    m = re.search(r"(\d+) things? moved back", wdry)
    check("window_preview_moved: the window's `N things moved back` is that count", (int(m.group(1)) if m else 0) == truth,
          "truth %d, window %s" % (truth, m.group(0) if m else "nothing"))
    gone = sum(1 for p, v in B.items() if p not in A and v[0] not in ia)          # things that are no more
    m = re.search(r"(\d+) things? made after that time taken away", wdry)
    check("window_preview_taken_away: the window's `N things made after that time taken away` is the things the go-back "
          "takes away (gone from the home, not moved)", (int(m.group(1)) if m else 0) == gone,
          "taken away %d, window %s" % (gone, m.group(0) if m else "nothing"))
    after_t = {k: v[2] for k, v in AT_T.items() if v[1] == "file"}
    now = {k: v[2] for k, v in A.items() if v[1] == "file"}
    check("put_back_as_at_T: every file's SHA-256 after the go-back is its SHA-256 at T, nothing else there",
          now == after_t, "at T %s, after %s" % ({k: v[:12] for k, v in sorted(after_t.items())},
                                                {k: v[:12] for k, v in sorted(now.items())}))
    check("promise_kept: the --as-tried go-back names nothing as not previewed", bool(tok) and "NOT AS PREVIEWED" not in outb
          and rc == 0, "rc=%s" % rc)
    print("%s: %d ok, %d FAIL" % (case, NOK[0], len(fails)))
    shutil.rmtree(W, ignore_errors=True)
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--case":
        sys.exit(run_case(sys.argv[2]))
    want = sys.argv[1:] or CASES
    tot_ok = tot_fail = 0
    for c in want:
        p = subprocess.run([sys.executable, os.path.abspath(__file__), "--case", c], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True)
        sys.stdout.write(p.stdout)
        tot_ok += len(re.findall(r"^ok   ", p.stdout, re.M))
        tot_fail += len(re.findall(r"^FAIL ", p.stdout, re.M))
        if not re.search(r"^%s: \d+ ok, \d+ FAIL$" % c, p.stdout, re.M):
            tot_fail += 1
            print("FAIL %s: the case did not finish (exit %s)" % (c, p.returncode))
    print("%d ok, %d FAIL" % (tot_ok, tot_fail))
    sys.exit(1 if tot_fail else 0)
