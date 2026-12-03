#!/usr/bin/env python3
"""Linux engine: a name given back to a file a go-back already holds writes its create line, so a further go-back to the
same bookmark finds the place as the go-back left it (VM 115, 1 Dec 2026, scriptkitty-design
from-pi/fullagain-diag/run2-aae.txt: go-back 2 gave big.bin its name back, no create line came after it, and go-back 3
to the same bookmark refused "something else is at the old place now").

Case C, the disk low on room the whole time (a new copy of big.bin never fits), each route run in its own process:
  held:   rm big.bin, go-back 1 put it back as a new file (its create line ScriptKitty's own, as the event writes it);
          go-back 2 takes that file away by its create line and gives it the name back (the file set aside, _take_back_held);
          go-back 3 to the same bookmark.
  relink: ln big.bin keep.bin, rm big.bin (a delete line with linked true); go-back 1 gives big.bin back from the same
          file (Undoer.delete, the linked route) and takes keep.bin away; go-back 2 to the same bookmark.
Each go-back: rc 0, big.bin in the folder with the bookmark's bytes, nothing named, no new copy written.  After each
name given back: one create line for big.bin, ScriptKitty's own (w sk), link true, with that go-back's id (u).

  refused: as held, but big.bin written in place after go-back 1 (the VM's written-after run): go-back 2 with no
          room refuses "the disk is full ... left as it is now" and gives the file its name back (unhold); go-back 3
          with room puts the bookmark's bytes back.
  held3:  as held, then go-back 2's own lines as the watcher writes them on VM 115 (gate nameback2, 2 Dec): its delete
          line of the file it set aside (linked true) and its name-back create line; then go-back 3 to the same
          bookmark with no room.  Two older lines give the same file its name back in one go-back; the first must not
          make the file its own ancestor (S.lin), or the second finds "a different file" set aside and writes a new
          copy (VM: 26 to 50 s, \"restored 2, 8.6 GB\" for one 4.3 GB file).  rc 0, no copy, restored 1, its size.
          CONTROL: 4d75e02 fails back_again_3, count_3 and lineage_3 (the room check refuses before any copy).
  held4:  as refused, the way the VM writes it (gate nameback3, 2 Dec, written-after): big.bin written in place after
          go-back 1 (its change line), go-back 2's own lines as the watcher writes them (refused for room: the delete
          of the file it set aside, linked true, and the name-back's create line), then go-back 3 with room.  Go-back 3
          gives go-back 2's file its name back and takes it away again; the bookmark's line must not then link big.bin
          to that file, whose bytes were written after the bookmark (VM: "restored 1, 0 bytes" in 0.08 s, the appended
          bytes left at big.bin).  rc 0, the bookmark's bytes, one copy of its size, restored 1, its size.
          CONTROL (to be run): d339575 fails back_again_3, copy_3 and count_3.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, handle_ctl "undo", run_undo, Undoer, DryUndoer, the
name-back's create line, nameback_flush), skd/cli.py (cmd_back).  STAND-IN: the disk and the store, as in
tests/dblines/check-back-full-again-linux.py (a temp folder; "the disk is full" is sysx.copy_file raising ENOSPC and
FakeFS.free() returning 0); opath (open_by_handle_at needs root: a file id is opened by the path it has now, as in
tests/dblines/check-back-vm-held-linux.py); and the fanotify queue (fanotify needs CAP_SYS_ADMIN, which the Pi suites
do not have).  The queue stand-in: the go-back's own links, unlinks and renames in the folder are recorded as the
events the watcher would queue, and drain() is where they would be written (VM 115 gate on 65b7a40, 2 Dec: run_undo's
own lines reach the diary only when it drains).  order_N checks the name-back's create line is written after the drain
that brings in the go-back's own operations on big.bin.  No event line is written here, so back_again cannot see a
refusal that only the watcher's lines cause: the real-watcher check is the VM gate (nb.sh, case C rename shape).
CONTROL (to be run): 86c134c and aae9485 fail create_line in every route; 65b7a40 fails order_N and the refused
route's create_line_2 (its name-back line is written before the drain, and unhold writes none).
"""
import argparse, contextlib, errno, hashlib, io, json, os, shutil, subprocess, sys, tempfile, time, types

ROUTE = os.environ.get("SK_NAMEBACK_ROUTE", "held")
R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.path.insert(0, R + "/ui")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + "C %s %s" % (ROUTE, name) + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="nameback.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)
FULL = [False]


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
        return 0 if FULL[0] else 1 << 40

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
OPS = []        # the go-back's own operations in the folder since the last drain: what fanotify would have queued
DRAINS = []     # (S.seq when a drain ran, the operations it brought in)


def drain_stand_in(*a, **k):
    # STAND-IN for drain(): the events of the operations recorded since the last drain would be written now
    if OPS:
        DRAINS.append((daemon.S.seq, list(OPS)))
        del OPS[:]


daemon.drain = drain_stand_in
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
hx_of = lambda p: X.handle_of(path=p).hex()


OPATH_HITS = []     # where each file id opened by the go-back had its name (held4: its twin, set aside in the store's tmp)


def opath_stand_in(fs, hk):
    # STAND-IN for open_by_handle_at, which opens a file by its id wherever it has a name on the disk: the id is looked
    # for among the names in the folder and in the store's tmp, where a go-back keeps a file it set aside (_set_aside).
    # Looking in the folder alone, a twin set aside again was never found and the twin route copied on every build
    # (Pi run 2 Dec: held4 6 ok on d339575 and d1b5168 alike).
    for d in (H, MNT + "/.sk/tmp"):
        for n in sorted(os.listdir(d)):
            p = d + "/" + n
            try:
                if X.handle_of(path=p) == hk[1:]:
                    OPATH_HITS.append(d)
                    return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
            except OSError:
                pass
    return None


daemon.opath = opath_stand_in
COPIES = []
REAL_COPY = X.copy_file


def copy_spy(src, dst, size, *a, **k):
    COPIES.append(size)
    if FULL[0]:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    return REAL_COPY(src, dst, size, *a, **k)


X.copy_file = copy_spy


def in_h(dir_fd, name):
    try:
        if os.path.isabs(name) or dir_fd is None:
            return os.path.dirname(os.path.abspath(name)) == H
        return os.fstat(dir_fd).st_ino == os.stat(H).st_ino
    except OSError:
        return False


def base(name):
    return os.path.basename(name)


class OsSpy(types.ModuleType):
    """daemon's os, with link/unlink/rename recorded when they touch the folder (the events fanotify would queue)."""
    def __getattr__(self, k):
        return getattr(os, k)


SPY = OsSpy("os")


def spy_link(src, dst, *, src_dir_fd=None, dst_dir_fd=None, follow_symlinks=True):
    os.link(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd, follow_symlinks=follow_symlinks)
    if in_h(dst_dir_fd, dst):
        OPS.append(("create", base(dst)))


def spy_unlink(path, *, dir_fd=None):
    here = in_h(dir_fd, path)
    os.unlink(path, dir_fd=dir_fd)
    if here:
        OPS.append(("delete", base(path)))


def spy_rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    a, b = in_h(src_dir_fd, src), in_h(dst_dir_fd, dst)
    os.rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
    if a or b:
        OPS.append(("rename", base(src)))
        OPS.append(("rename", base(dst)))


SPY.link, SPY.unlink, SPY.rename = spy_link, spy_unlink, spy_rename
SPY.replace = spy_rename
daemon.os = SPY
REAL_LINKAT = X.linkat_fd


def linkat_spy(fd, pfd, name, *a, **k):
    r = REAL_LINKAT(fd, pfd, name, *a, **k)
    if in_h(pfd, name):
        OPS.append(("create", base(name)))
    return r


X.linkat_fd = linkat_spy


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
SK = {"id": daemon.SELF_ID}


def line(op, path, who=None, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, who, t=CLOCK[0], fs=MNT, **kw)


def sha(p):
    try:
        return hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


S.started = CLOCK[0] - 1000
ORIG = os.urandom(300000)
P = H + "/big.bin"
K = H + "/keep.bin"
wr(P, ORIG)
os.chmod(P, 0o644)
os.chmod(H, 0o755)
AT_T = sha(P)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
daemon.S.idle_at = CLOCK[0]
st = os.lstat(P)
h_a = hx_of(P)
if ROUTE == "held":
    # -- rm big.bin; go-back 1 put it back as a new file, as Undoer.delete writes it, its create line as the event wrote it
    ob = keep(ORIG)
    os.unlink(P)
    line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
    wr(P, ORIG)
    os.chmod(P, 0o644)
    os.utime(P, ns=(st.st_mtime_ns, st.st_mtime_ns))
    h_b = hx_of(P)
    S.lin[(MNT, h_b)] = h_a
    line("create", P, SK, h=h_b, link=True, uid=UID)
    RUNS = 2
elif ROUTE == "refused":
    # -- as held, then big.bin written in place after go-back 1: the file set aside no longer holds the line's state
    ob = keep(ORIG)
    os.unlink(P)
    line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
    wr(P, ORIG)
    os.chmod(P, 0o644)
    os.utime(P, ns=(st.st_mtime_ns, st.st_mtime_ns))
    h_b = hx_of(P)
    S.lin[(MNT, h_b)] = h_a
    line("create", P, SK, h=h_b, link=True, uid=UID)
    with open(P, "ab") as f:
        f.write(os.urandom(4096))
    AFTER = sha(P)
    RUNS = 2
elif ROUTE == "held3":
    # -- as held, then go-back 2's lines as the watcher writes them on the VM: the delete of the file it set aside
    # (linked true) and the name-back's create line; the same file is at big.bin the whole time
    ob = keep(ORIG)
    os.unlink(P)
    line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
    wr(P, ORIG)
    os.chmod(P, 0o644)
    os.utime(P, ns=(st.st_mtime_ns, st.st_mtime_ns))
    h_b = hx_of(P)
    S.lin[(MNT, h_b)] = h_a
    line("create", P, SK, h=h_b, re=h_a, link=True, uid=UID)
    line("delete", P, SK, h=h_b, linked=True, obj="c:" + h_b, meta=[st.st_mode, st.st_uid, st.st_gid],
         size=len(ORIG), mt=st.st_mtime_ns)
    line("create", P, SK, h=h_b, re=h_a, link=True, uid=UID)
    RUNS = 1
elif ROUTE == "held4":
    # -- as held3, with big.bin written in place between go-back 1 and go-back 2 (the VM's written-after run): its
    # change line, then go-back 2's lines as the watcher writes them (refused for room, the file given its name back);
    # go-back 3 has room
    ob = keep(ORIG)
    os.unlink(P)
    line("delete", P, h=h_a, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG), mt=st.st_mtime_ns)
    wr(P, ORIG)
    os.chmod(P, 0o644)
    os.utime(P, ns=(st.st_mtime_ns, st.st_mtime_ns))
    h_b = hx_of(P)
    S.lin[(MNT, h_b)] = h_a
    line("create", P, SK, h=h_b, re=h_a, link=True, uid=UID)
    with open(P, "ab") as f:
        f.write(os.urandom(4096))
    sa = os.lstat(P)
    line("change", P, h=h_b, before=keep(ORIG), bs=len(ORIG), bm=st.st_mtime_ns, size=sa.st_size, uid=UID)
    line("delete", P, SK, h=h_b, linked=True, obj="c:" + h_b, meta=[sa.st_mode, sa.st_uid, sa.st_gid],
         size=sa.st_size, mt=sa.st_mtime_ns)
    line("create", P, SK, h=h_b, re=h_a, link=True, uid=UID)
    RUNS = 1
else:
    # -- ln big.bin keep.bin; rm big.bin: the very same file is still alive under keep.bin
    os.link(P, K)
    line("create", K, h=h_a, link=True, uid=UID)
    ob = keep(ORIG)
    os.unlink(P)
    line("delete", P, h=h_a, linked=True, obj=ob, meta=[st.st_mode, st.st_uid, st.st_gid], size=len(ORIG),
         mt=st.st_mtime_ns)
    RUNS = 2
FULL[0] = ROUTE != "held4"                     # little room the whole time: a new copy of big.bin never fits
                                               # (held4: room at go-back 3, which writes the bookmark's bytes)

REPLIES = []


def via_engine(ctx, req, timeout=600.0):
    if req.get("cmd") == "status":
        return daemon.request(dict(req), UID, [GID])
    r = daemon.handle_ctl("undo", (req, CRED))
    REPLIES.append(json.loads(json.dumps(r)))
    return r


cli.ask = via_engine
ctx = argparse.Namespace(json=False)
cli.SHOW_ALL[0] = True


def sk_back(dry):
    args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=dry, as_tried=None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        rc = "raised %s: %s" % (type(ex).__name__, ex)
    return rc, buf.getvalue(), (REPLIES[-1] if REPLIES else {})


def show_diary(title):
    print("---- %s diary" % title)
    for e in read_j():
        print("  %s" % json.dumps({k: (v.replace(H + "/", "~/") if isinstance(v, str) else v) for k, v in e.items()
                                   if k in ("n", "op", "path", "w", "link", "linked", "u", "h")}, sort_keys=True))


def order_check(gb, n0, new):
    # the name-back's create line comes after the drain that brings in this go-back's own operations on big.bin
    seqs = [s for s, ops in DRAINS if s >= n0 and any(nm == "big.bin" for _, nm in ops)]
    check("order_%d: the create line for big.bin is written after the go-back's own lines on big.bin (its drain)" % gb,
          bool(new) and bool(seqs) and new[-1]["n"] > max(seqs),
          "create line n %s, drains with big.bin at seq %s" % ([x["n"] for x in new], seqs))


show_diary("before")
if ROUTE == "refused":
    # go-back 2, no room: refused for room, the file left as it is now and given its name back (unhold)
    n0 = max([e["n"] for e in read_j()] or [0])
    rc, outb, real = sk_back(False)
    print("---- go-back 2 @T, no room (rc %s)\n%s" % (rc, outb.rstrip().replace(H + "/", "~/")))
    check("refused_2: rc not 0, \"the disk is full\", big.bin left as it is now", rc != 0 and "the disk is full" in
          json.dumps(real) and sha(P) == AFTER, "rc %s now %s why %s" % (rc, (sha(P) or "missing")[:16],
                                                                        json.dumps(real.get("not_restored"))[:300]))
    new = [e for e in read_j() if e["n"] > n0 and e["op"] == "create" and e.get("path") == P]
    cur = hx_of(P) if os.path.exists(P) else None
    check("create_line_2: one create line for big.bin, w sk, link true, u this go-back, h the file there now",
          len(new) == 1 and new[0].get("w") == daemon.SELF_ID and new[0].get("link") is True
          and new[0].get("u") == S.undo_id and new[0].get("h") == cur, "lines %s (go-back id %s, h now %s)"
          % (new, S.undo_id, cur))
    order_check(2, n0, new)
    show_diary("after go-back 2")
    FULL[0] = False                            # sudo sk free: room again
    rc, outb, real = sk_back(False)
    print("---- go-back 3 @T, room (rc %s)\n%s" % (rc, outb.rstrip().replace(H + "/", "~/")))
    check("back_again_3: rc 0, big.bin with the bookmark's bytes, nothing named", rc == 0 and sha(P) == AT_T
          and not real.get("not_restored"), "rc %s now %s not_restored %s" % (rc, (sha(P) or "missing")[:16],
                                                                              real.get("not_restored")))
    check("not_refused_3: no \"something else is at the old place now\"",
          "something else" not in outb and "something else" not in json.dumps(real), "")
    show_diary("after go-back 3")
    RUNS = 0
for i in range(RUNS):
    gb = i + 2 if ROUTE == "held" else i + 3 if ROUTE in ("held3", "held4") else i + 1
    n0 = max([e["n"] for e in read_j()] or [0])
    n_copy = len(COPIES)
    n_hit = len(OPATH_HITS)
    rc, outb, real = sk_back(False)
    print("---- go-back %d @T (rc %s)\n%s" % (gb, rc, outb.rstrip().replace(H + "/", "~/")))
    print("reply: restored %s, removed %s, not_restored %s" % (real.get("restored"), real.get("removed"),
                                                              json.dumps(real.get("not_restored"))[:400]))
    tag = "back_again" if i == RUNS - 1 else "back"
    check("%s_%d: rc 0, big.bin in the folder with the bookmark's bytes, nothing named" % (tag, gb),
          rc == 0 and sha(P) == AT_T and not real.get("not_restored"),
          "rc %s now %s not_restored %s" % (rc, (sha(P) or "missing")[:16], real.get("not_restored")))
    if ROUTE == "held4":
        # the file at big.bin holds bytes written after the bookmark: the kept bytes are written, once
        check("copy_%d: one copy of the bookmark's bytes was written, its size" % gb,
              COPIES[n_copy:] == [len(ORIG)], "copies %s" % COPIES[n_copy:])
        # the file go-back 2 gave its name back, set aside again by this go-back, was found by its id (the twin route)
        check("twin_seen_%d: the file set aside again was opened by its id" % gb,
              MNT + "/.sk/tmp" in OPATH_HITS[n_hit:], "opened from %s" % OPATH_HITS[n_hit:])
    else:
        check("no_copy_%d: no new copy of big.bin was written" % gb, len(COPIES) == n_copy,
              "copies %d" % (len(COPIES) - n_copy))
    check("not_refused_%d: no \"something else is at the old place now\"" % gb,
          "something else" not in outb and "something else" not in json.dumps(real), "")
    if ROUTE in ("held3", "held4"):
        check("count_%d: one file put back once (restored 1, its own size)" % gb,
              real.get("restored") == 1 and real.get("bytes") == len(ORIG),
              "restored %s bytes %s" % (real.get("restored"), real.get("bytes")))
        root = daemon.root_of(MNT, hx_of(P)) if os.path.exists(P) else None
        check("lineage_%d: the file at big.bin still comes from the bookmark's file (S.lin)" % gb, root == h_a,
              "root %s, want %s" % (root, h_a))
    new = [e for e in read_j() if e["n"] > n0 and e["op"] == "create" and e.get("path") == P]
    if i < RUNS - 1:
        # the go-back gave big.bin its name back: its create line, ScriptKitty's own, link true, this go-back's id
        cur = hx_of(P) if os.path.exists(P) else None
        check("create_line_%d: one create line for big.bin, w sk, link true, u this go-back, h the file there now" % gb,
              len(new) == 1 and new[0].get("w") == daemon.SELF_ID and new[0].get("link") is True
              and new[0].get("u") == S.undo_id and new[0].get("h") == cur,
              "lines %s (go-back id %s, h now %s)" % (new, S.undo_id, cur))
        order_check(gb, n0, new)
    show_diary("after go-back %d" % gb)
check("no_leftover: nothing set aside is left in the store's tmp", not os.listdir(MNT + "/.sk/tmp"),
      "tmp holds %s" % os.listdir(MNT + "/.sk/tmp"))
print("C %s: %d ok, %d FAIL" % (ROUTE, NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
rc_all = 1 if fails else 0
NEXT = {"held": "relink", "relink": "refused", "refused": "held3", "held3": "held4"}
if ROUTE in NEXT:
    env = dict(os.environ, SK_NAMEBACK_ROUTE=NEXT[ROUTE])
    sys.stdout.flush()
    rb = subprocess.call([sys.executable, "-I", os.path.abspath(__file__), R], env=env)
    rc_all = rc_all or (1 if rb else 0)
sys.exit(rc_all)
