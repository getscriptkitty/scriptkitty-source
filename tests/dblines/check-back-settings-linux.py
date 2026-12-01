#!/usr/bin/env python3
"""Linux engine: the preview and a go-back that puts a file's owner or permissions back (row 13; a checker on
52b1765, round 6: the Mac and Windows "already as it was" compared bytes only; the Linux daemon has the same kind of test).

The Linux go-back reverses an owner/permissions line ("attr", written by the watcher on a chmod/chown) with set_meta.  Its
preview (DryUndoer) walked that line through the same checks but kept nothing of it in its picture, so the plan said
nothing about it.  Measured on the Pi first, on the parent 7c929b9 (tests/same-settings-control-20261123.txt, LINUX PARENT
section): moved_back_with_chmod (a.txt renamed away, chmod 0600, renamed back) printed "left as it is: a.txt (SHA-256 ...)"
and the go-back made it 0644; chmod_only printed a plan with nothing for a.txt (or "would change nothing"), and the go-back
made it 0644 and said "Fixed settings on 1 file".  Now the plan says "settings put back: a.txt (SHA-256 ...; its bytes do not
change, its permissions go from 0600 to 0644)", a folder's own line "settings put back: F (its permissions go from 0700 to
0755)", and a thing that also moves back says it on its "moved back" line; the window counts "1 file whose bytes stay and
whose settings are put back" / "1 folder whose settings are put back".

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, Undoer.attr, DryUndoer.attr and plan,
meta_change), skd/cli.py (cmd_back --dry-run / --as-tried, print_plan), ui/words.py (back_plan).  STAND-IN: the disk (a
temp folder, the harness of tests/dblines/check-back-move-chain-linux.py) and the watcher: the diary lines are written the
way the watcher writes them (on_attrib: before/after [mode, uid, gid]), not by a watcher.  Owner: this test user cannot
give a file to another uid, so the owner case changes the GROUP (a group this user is in).  NOT covered: an extended
attribute line (xattr: labels, access lists) is still not said in the plan.
THE JUDGE reads every place's permissions, owner and group (os.lstat) just before and just after the go-back: a place
whose settings the go-back changed (the same thing: its identity) must have one preview line naming each change with
both values; no other line may say "go from".  And what is put back is not changed: every file's SHA-256 and every
place's settings after the go-back are as at T.
CONTROL: the parent 7c929b9 fails preview_settings_true (and the window words) in every case but plain_move
(tests/same-settings-control-20261123.txt)."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CASES = ("moved_back_with_chmod", "chmod_only", "chgrp_only", "folder_chmod", "moved_with_chmod", "plain_move")


def _other_gid():
    """A second group of this user that chown really takes, or None.  In a user namespace (the sandboxed Pi suite)
    getgroups() also lists groups that are not mapped there, and a chown to one of them fails with EINVAL."""
    import tempfile
    d = tempfile.mkdtemp(prefix="gidprobe.")
    p = os.path.join(d, "f")
    open(p, "w").close()
    try:
        for g in os.getgroups():
            if g == os.getgid():
                continue
            try:
                os.chown(p, -1, g)
                return g
            except OSError:
                pass
        return None
    finally:
        os.remove(p)
        os.rmdir(d)


OTHER_GID = _other_gid()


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
    if case == "chgrp_only":
        # a group change is put back only by sudo (Undoer.attr: a person may put back a plain permission change on
        # their own file); the go-back is asked as root here, and set_meta's chown to this user and a group it is in
        # works without root
        CRED = (0, [0])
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

    os.chmod(H + "/F", 0o755)
    for n in files:
        os.chmod(H + "/" + n, 0o644)
    AT_T = picture()
    S_T = {}
    for d, dirs, fl in os.walk(H):
        for n in dirs + fl:
            st = os.lstat(os.path.join(d, n))
            S_T[os.path.relpath(os.path.join(d, n), H)] = ("%04o" % (st.st_mode & 0o7777), st.st_uid, st.st_gid)
    CLOCK[0] += 5
    T = CLOCK[0]
    CLOCK[0] += 1
    # the agent, per case
    A = H + "/a.txt"

    def chmod(rel, mode):                  # the agent changes a file's permissions; the watcher's attr line
        p = H + "/" + rel
        st = os.lstat(p)
        os.chmod(p, mode)
        st2 = os.lstat(p)
        line("attr", p, h=hx_of(p), uid=UID, before=[st.st_mode, st.st_uid, st.st_gid],
             after=[st2.st_mode, st2.st_uid, st2.st_gid])

    def chgrp(rel, gid):
        p = H + "/" + rel
        st = os.lstat(p)
        os.chown(p, -1, gid)
        st2 = os.lstat(p)
        line("attr", p, h=hx_of(p), uid=UID, before=[st.st_mode, st.st_uid, st.st_gid],
             after=[st2.st_mode, st2.st_uid, st2.st_gid])

    if case == "moved_back_with_chmod":            # renamed away, chmod 0600, renamed back: same file, same place
        mv("a.txt", "a2.txt")
        chmod("a2.txt", 0o600)
        mv("a2.txt", "a.txt")
    elif case == "chmod_only":                     # only a chmod: no other line for the file
        chmod("a.txt", 0o600)
    elif case == "chgrp_only":
        chgrp("a.txt", OTHER_GID)
    elif case == "folder_chmod":                   # a folder's own permissions
        chmod("F", 0o700)
    elif case == "moved_with_chmod":               # renamed and chmod: it moves back, and its permissions go back too
        mv("a.txt", "a2.txt")
        chmod("a2.txt", 0o600)
    elif case == "plain_move":                     # nothing about settings: words as before
        mv("a.txt", "a2.txt")
        mv("a2.txt", "a.txt")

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

    def token(out):
        return next((ln.split("--as-tried ", 1)[1].strip() for ln in out.splitlines() if "--as-tried " in ln), None)

    def settings():
        out = {}
        for d, dirs, fl in os.walk(H):
            for n in dirs + fl:
                p = os.path.join(d, n)
                st = os.lstat(p)
                out[os.path.relpath(p, H)] = ("%04o" % (st.st_mode & 0o7777), st.st_uid, st.st_gid)
        return out

    rc, outd, dry = sk_back(True)
    tok = token(outd)
    print("---- %s: sk back @T --dry-run (rc %s)\n%s" % (case, rc, outd.rstrip()))
    wdry = " ".join(s["text"] for s in words.back_plan(dry, T)["sentences"])
    print("window preview: " + wdry)
    B, SB = picture(), settings()
    rc, outb, real = sk_back(False, tok)
    print("---- %s: sk back @T --as-tried <promise> (rc %s)\n%s" % (case, rc, outb.rstrip()))
    A, SA = picture(), settings()
    print("settings before the go-back: %s" % json.dumps({k: v for k, v in sorted(SB.items())}))
    print("settings after the go-back:  %s" % json.dumps({k: v for k, v in sorted(SA.items())}))

    def who(u, g):
        import grp, pwd
        try:
            un = pwd.getpwuid(u).pw_name
        except KeyError:
            un = str(u)
        try:
            gn = grp.getgrgid(g).gr_name
        except KeyError:
            gn = str(g)
        return "%s:%s" % (un, gn)

    # THE JUDGE: per place whose permissions, owner or group the go-back changed (the same thing before and after:
    # its identity), the preview has one line for it naming each change with both values; a place the go-back left
    # with the same settings and the same thing is said "left as it is" or not at all, never with "go from".
    lines = {}
    for ln in outd.splitlines():
        m = re.match(r"\s*([a-z ]+): (\S+)(?: \((.*)\))?$", ln)
        if m and m.group(2).startswith(H):
            lines.setdefault(os.path.relpath(m.group(2), H), []).append(ln.strip())
    wrong, named = [], 0
    for p in sorted(set(SB) | set(SA)):
        b, a = SB.get(p), SA.get(p)
        if b is None or a is None or B[p][0] != A[p][0]:
            # a thing that ends at p coming from another place (moved back): its line at p names its settings change
            q = next((k for k, v in B.items() if a is not None and v[0] == A[p][0] and k != p), None)
            if q is not None and SB[q] != a:
                named += 1
                want = "its permissions go from %s to %s" % (SB[q][0], a[0])
                said = lines.get(p, [])
                if SB[q][0] != a[0] and not (len(said) == 1 and want in said[0]):
                    wrong.append("%s (from %s): the go-back changed %s -> %s; the preview said %s" % (p, q, SB[q], a, said))
            continue
        said = lines.get(p, [])
        if b != a:
            named += 1
            want = []
            if b[0] != a[0]:
                want.append("its permissions go from %s to %s" % (b[0], a[0]))
            if b[1:] != a[1:]:
                want.append("its owner and group go from %s to %s" % (who(*b[1:]), who(*a[1:])))
            if not (len(said) == 1 and all(w in said[0] for w in want)):
                wrong.append("%s: the go-back changed %s -> %s; the preview said %s" % (p, b, a, said))
        elif any(" go from " in s for s in said):
            wrong.append("%s: nothing of its settings changed; the preview said %s" % (p, said))
    check("preview_settings_true: each place whose permissions/owner the go-back changed is named with both values, "
          "and no other place says \"go from\"", not wrong, "%d changed, wrong: %s" % (named, wrong))
    after_t = {k: v[2] for k, v in AT_T.items() if v[1] == "file"}
    now = {k: v[2] for k, v in A.items() if v[1] == "file"}
    check("put_back_as_at_T: every file's SHA-256 after the go-back is its SHA-256 at T", now == after_t,
          "at T %s, after %s" % ({k: v[:12] for k, v in sorted(after_t.items())}, {k: v[:12] for k, v in sorted(now.items())}))
    check("settings_as_at_T: every place's permissions, owner and group after the go-back are as at T (what is put back "
          "is not changed by this fix)", SA == S_T, "at T %s" % {k: v for k, v in sorted(S_T.items()) if SA.get(k) != v})
    if named:
        n_files = sum(1 for p in SB if p in SA and SB[p] != SA[p] and B[p][1] == "file")
        n_dirs = sum(1 for p in SB if p in SA and SB[p] != SA[p] and B[p][1] == "dir")
        want_w = [w for w in (("%d file%s whose bytes stay and whose settings are put back" % (n_files, "" if n_files == 1 else "s"))
                              if n_files and case != "moved_with_chmod" else None,
                              ("%d folder%s whose settings are put back" % (n_dirs, "" if n_dirs == 1 else "s")) if n_dirs else None) if w]
        check("window_says_settings: %s" % want_w, all(w in wdry for w in want_w), wdry)
    check("promise_kept: the --as-tried go-back names nothing as not previewed", bool(tok) and "NOT AS PREVIEWED" not in outb
          and rc == 0, "rc=%s" % rc)
    print("%s: %d ok, %d FAIL" % (case, NOK[0], len(fails)))
    shutil.rmtree(W, ignore_errors=True)
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--case":
        sys.exit(run_case(sys.argv[2]))
    want = sys.argv[1:] or [c for c in CASES if OTHER_GID is not None or c != "chgrp_only"]
    if OTHER_GID is None:
        print("NOT COVERED: chgrp_only: this user has no second group that chown takes here (none, or not mapped in this sandbox)")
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
