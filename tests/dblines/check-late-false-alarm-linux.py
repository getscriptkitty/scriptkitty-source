#!/usr/bin/env python3
"""Linux engine: a go-back must not name a file that came back exact under "a later change was not caught in time"
(STALE_WHY), and must still name one that did not.  site/limits.html, "Found by the break test on 26 Nov": "some
go-backs list files that did come back exact under 'a later change was not caught in time', and end with an error
code."  Seen: break test 26 Nov F5 (XB5 and XB8: 23, 7 and 1 byte-exact files named, exit 1); gate held2 3 Dec, a4
(xfs, 1 GiB held open, rename-over): the bookmark's bytes came back in 2 of 2 and the go-back said rc 1 with that line
in 2 of 2, on both builds.

The shape: a program holds a file open for writing (S.wopen).  Its picture is the file at the bookmark.  The file is
deleted or renamed over while still held, so its delete line says "stale" (the picture may be behind), and the
go-back put back the picture and named it, though the picture was the bookmark's bytes.

The rule (W50, sk-late-false): before a file is named "not caught in time", check it against what the bookmark holds.
The bookmark (mark_pics) now writes down, for each such held file whose picture it found to BE the file (stamps:
size, modified and changed time; and bytes for a file up to 1 MiB), those stamps; the delete line carries its
picture's stamps (ct added); a go-back to that bookmark (pick, pic_at_mark) does not name a line whose picture
carries the very stamps the bookmark found.  Anything that cannot be checked is named as before.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, the small pack record, handle_ctl "mark" with
open_check / open_sweep / mark_pics, name_gone, handle_ctl "undo" with pick / run_undo / Undoer / DryUndoer, the
diary), skd/cli.py (cmd_back: the words and the exit code).  STAND-IN: the disk and store (a temp folder, as
tests/dblines/check-open-rename-linux.py; no copy-on-write), the program that holds the file (this test, one fd),
the events (none: drain is a no-op, so a write the test makes is a write the service did not see), the rename line's
own undo for the rename-over case (the new file is taken away by hand, as check-open-rename-linux.py does), and
OPEN_PIC_MAX set to 1 byte in the "behind" case (a file too big to picture at the bookmark, as a1 on ext4 was).
CONTROL: main 014add2 fails exact_big, exact_small, exact_replaced and exact_written_after_mark (named there,
exit 1), and the true_behind preview (main's preview reads the held file that has no name left, plans its later
bytes and names nothing, while its go-back names it); the other true cases pass on both.
NOT covered: copy-on-write disks (the a4 xfs case itself: VM proof), a real fanotify event order, a picture taken in
the same clock tick as a later write of the same size (the stamps cannot tell; the byte compare covers files up to
1 MiB), a go-back to a clock time that equals a bookmark's (named as before).
"""
import argparse, contextlib, hashlib, io, json, os, shutil, sys, tempfile, time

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


W = tempfile.mkdtemp(prefix="latefalse.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)
os.chmod(H, 0o755)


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
daemon.S.all_fs = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
daemon.S.started = time.time() - 100000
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
for f in ("lease_want", "lease_drop", "left_out_view"):
    setattr(daemon, f, lambda *a, **k: None)
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
D = FS.tag + X.handle_of(path=H)
S.dirs[D] = [None, H, True, os.stat(H).st_mtime_ns]
PATHS, HOLD = {}, {}
REAL_OPEN_HANDLE = X.open_handle


def open_by_path(mfd, h, flags=os.O_RDONLY | os.O_CLOEXEC):
    """STAND-IN for open_by_handle_at (it needs CAP_DAC_READ_SEARCH): the file by its place, or, while the program
    holds it, through the program's own fd, which reaches the same file after a delete as the handle does."""
    k = FS.tag + bytes(h)
    if k in HOLD:
        return os.open("/proc/self/fd/%d" % HOLD[k], flags & ~os.O_NOFOLLOW)
    if k in PATHS:
        return os.open(PATHS[k], flags)
    return REAL_OPEN_HANDLE(mfd, h, flags)


X.open_handle = open_by_path
SHIPPED_OPEN_PIC_MAX = daemon.OPEN_PIC_MAX
STALE = daemon.STALE_WHY


def sha(b):
    return hashlib.sha256(b).hexdigest()[:16]


def read(p):
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def bump(p, step):
    """A distinct modified time for each write (a real program's writes are seconds apart)."""
    t = int((time.time() - 3600 + step) * 1e9)
    os.utime(p, ns=(t, t))


def held(tag, size, pictured_at_mark=True):
    """A file a program holds open for writing.  A is written, then B; the picture is of B (the bookmark's bytes) when
    pictured_at_mark, else of A (B written after it and not pictured).  -> (place, its file key, the program's fd,
    A, B)."""
    p = "%s/%s.bin" % (H, tag)
    A, B = os.urandom(size), os.urandom(size)
    with open(p, "wb") as f:
        f.write(A)
    os.chmod(p, 0o644)
    bump(p, 1)
    hk = FS.tag + X.handle_of(path=p)
    S.files[hk] = (0o100644, UID, GID)
    S.names[(D, os.path.basename(p))] = hk
    PATHS[hk] = p
    w = os.open(p, os.O_WRONLY)                   # the program that keeps it open for writing
    HOLD[hk] = w
    S.wopen[hk] = 1

    def picture():
        st = os.stat(p)
        S.tsig[hk] = (st.st_size, st.st_mtime_ns)
        if size <= daemon.SMALL:
            S.small[hk] = (FS.pack_put(read(p)),) + daemon.sig_of(st)
        else:
            assert daemon.make_shadow(FS, hk, None, st, path=p) is True

    if not pictured_at_mark:
        picture()                                 # the picture is A ...
    os.pwrite(w, B, 0)                            # ... B is written in place, the same size
    bump(p, 2)
    if pictured_at_mark:
        picture()                                 # the picture is B, the file as it is at the bookmark
    return p, hk, w, A, B


def mark():
    return daemon.handle_ctl("mark", None)["mark"]


def gone(p, hk, how="delete"):
    n0 = len(read_j())
    if how == "replaced":
        q = p + ".new"
        with open(q, "wb") as f:
            f.write(b"the new file renamed over it\n")
        os.rename(q, p)
        daemon.name_gone(FS, D, os.path.basename(p), hk, None, how="replaced")
        os.unlink(p)                              # STAND-IN: the rename line's own undo takes the new file away
    else:
        os.unlink(p)
        daemon.name_gone(FS, D, os.path.basename(p), hk, None)
    return [x for x in read_j()[n0:] if x["op"] == "delete"][-1]


def back(target, dry=False):
    """sk back <target> through cli.cmd_back and the engine.  -> (exit code, words, reply)."""
    replies = []

    def via_engine(ctx, req, timeout=600.0):
        if req.get("cmd") == "status":
            return daemon.request(dict(req), UID, [GID])
        r = daemon.handle_ctl("undo", (req, CRED))
        replies.append(json.loads(json.dumps(r)))
        return r

    cli.ask = via_engine
    args = argparse.Namespace(time=target, only=H, all=True, dry_run=dry, as_tried=None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(argparse.Namespace(json=False), args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue(), (replies[-1] if replies else {})


def named(rep, p):
    return [x for x in rep.get("not_restored") or [] if x.get("path") == p and STALE in str(x.get("why"))]


def close(w):
    for k in [k for k, v in HOLD.items() if v == w]:
        HOLD.pop(k)
    try:
        os.close(w)
    except OSError:
        pass


cli.SHOW_ALL[0] = True

# ---- 1. exact_big: a 100 KB file held open, pictured at the bookmark, deleted, written after (the a4 / XB5 shape)
p, hk, w, A, B = held("big", 100000)
M = mark()
line = gone(p, hk)
os.pwrite(w, os.urandom(5000), 0)                 # the program writes on into the file it still holds
rc, out, rep = back("m%d" % M)
print("---- exact_big: line stale=%s ct=%s; sk back m%d rc %s\n%s" % (line.get("stale"), line.get("ct"), M, rc,
                                                                    out.rstrip().replace(H + "/", "~/")))
check("exact_big: the bookmark's bytes came back", read(p) == B, "after %s, bookmark %s, A %s" % (
    sha(read(p) or b""), sha(B), sha(A)))
check("exact_big: not named 'a later change was not caught in time', exit 0",
      not named(rep, p) and rc == 0 and STALE not in out, "rc=%s rows=%s" % (rc, rep.get("not_restored")))
close(w)

# ---- 2. exact_small: the same with a 2,000 byte file (a pack picture, compared byte for byte at the bookmark)
p, hk, w, A, B = held("small", 2000)
M = mark()
line = gone(p, hk)
os.pwrite(w, os.urandom(300), 0)
rc, out, rep = back("m%d" % M)
check("exact_small: the bookmark's bytes came back, not named, exit 0",
      read(p) == B and not named(rep, p) and rc == 0, "rc=%s same=%s rows=%s" % (rc, read(p) == B,
                                                                               rep.get("not_restored")))
close(w)

# ---- 3. exact_replaced: renamed over while held (the a4 shape on ext4 here)
p, hk, w, A, B = held("over", 100000)
M = mark()
line = gone(p, hk, how="replaced")
os.pwrite(w, os.urandom(5000), 0)
rc, out, rep = back("m%d" % M)
check("exact_replaced: renamed over while held: the bookmark's bytes, not named, exit 0",
      read(p) == B and not named(rep, p) and rc == 0, "rc=%s same=%s rows=%s" % (rc, read(p) == B,
                                                                               rep.get("not_restored")))
close(w)

# ---- 4. exact_written_after_mark: written AFTER the bookmark (not seen), then deleted: the bookmark's bytes are B
p, hk, w, A, B = held("after", 100000)
M = mark()
os.pwrite(w, os.urandom(100000), 0)
bump(p, 3)
line = gone(p, hk)
rc, out, rep = back("m%d" % M)
check("exact_written_after_mark: a write after the bookmark does not make the bookmark's picture wrong: B, not named, "
      "exit 0", read(p) == B and not named(rep, p) and rc == 0,
      "rc=%s same=%s rows=%s" % (rc, read(p) == B, rep.get("not_restored")))
close(w)

# ---- 5. the preview says what the go-back says (shape 1)
p, hk, w, A, B = held("dry", 100000)
M = mark()
line = gone(p, hk)
rc, out, rep = back("m%d" % M, dry=True)
check("preview_exact: the preview plans it back and does not name it either, and writes nothing",
      rc == 0 and rep.get("dry") is True and not named(rep, p) and STALE not in out and read(p) is None,
      "rc=%s dry=%s rows=%s exists=%s" % (rc, rep.get("dry"), rep.get("not_restored"), read(p) is not None))
close(w)

# ---- 6. TRUE behind: the picture is A, B was written before the bookmark and could not be pictured there
daemon.OPEN_PIC_MAX = 1                           # too big to picture at the bookmark (a1 on ext4, a2)
p, hk, w, A, B = held("behind", 100000, pictured_at_mark=False)
M = mark()
mk = next(x for x in read_j() if x["n"] == M)
line = gone(p, hk)
rcd, outd, repd = back("m%d" % M, dry=True)
rc, out, rep = back("m%d" % M)
daemon.OPEN_PIC_MAX = SHIPPED_OPEN_PIC_MAX
check("true_behind: the bookmark did not vouch for it (its picture is not the file there)",
      hk[1:].hex() not in ((mk.get("pic") or {}).get(MNT) or {}), "pic=%s" % mk.get("pic"))
check("true_behind: it came back as A (not the bookmark's B), and it IS named, with an error exit",
      read(p) == A and named(rep, p) and rc not in (0, None) and STALE in out,
      "rc=%s A=%s B=%s rows=%s" % (rc, read(p) == A, read(p) == B, rep.get("not_restored")))
check("true_behind: the preview names it too, with the same words (a preview exits 0 by design: print_plan)",
      repd.get("dry") is True and named(repd, p) and rcd == 0 and ("would NOT be put back: %s: %s" % (p, STALE)) in outd,
      "rc=%s rows=%s" % (rcd, repd.get("not_restored")))
close(w)

# ---- 7. TRUE clock: pictured at the bookmark, written after it (not seen), go-back to a time after that write
p, hk, w, A, B = held("clock", 100000)
M = mark()
C = os.urandom(100000)
os.pwrite(w, C, 0)
bump(p, 4)
time.sleep(0.05)
T = time.time()
time.sleep(0.05)
daemon.S.idle_at = time.time()
line = gone(p, hk)
rc, out, rep = back("@%.4f" % T)
check("true_clock: back to a time after an unseen write: B is not the file at that time, it IS named, error exit",
      read(p) == B and C != B and named(rep, p) and rc not in (0, None),
      "rc=%s rows=%s" % (rc, rep.get("not_restored")))
close(w)

# ---- 8. cannot be checked: a delete line with no picture stamps (written before this) is named as before
p, hk, w, A, B = held("old", 100000)
M = mark()
line = gone(p, hk)
lines = read_j()
with open(JPATH, "w") as f:
    for x in lines:
        if x["n"] == line["n"]:
            x.pop("ct", None)
        f.write(json.dumps(x, separators=(",", ":")) + "\n")
rc, out, rep = back("m%d" % M)
check("unchecked_line: a stale line with no stamps to check is named as before, error exit",
      read(p) == B and named(rep, p) and rc not in (0, None), "rc=%s rows=%s" % (rc, rep.get("not_restored")))
close(w)

# ---- 9. checked, and it differs: the stamps match but the kept picture's bytes do not (a damaged picture)
p, hk, w, A, B = held("differs", 100000)
kp = "%s/.sk/%s" % (MNT, daemon.shd_name(hk[1:].hex()))
with open(kp, "r+b") as f:
    f.write(b"\0" * 64)                           # the picture's bytes are no longer the file's
M = mark()
mk = next(x for x in read_j() if x["n"] == M)
line = gone(p, hk)
rc, out, rep = back("m%d" % M)
check("differs: the bookmark reads the bytes and does not vouch for a picture that differs; the file is named",
      hk[1:].hex() not in ((mk.get("pic") or {}).get(MNT) or {}) and named(rep, p) and rc not in (0, None),
      "rc=%s pic=%s rows=%s" % (rc, sorted(((mk.get("pic") or {}).get(MNT) or {})), rep.get("not_restored")))
close(w)

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
