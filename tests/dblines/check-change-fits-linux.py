#!/usr/bin/env python3
"""Linux engine, a go-back that writes a changed file back BIGGER on a nearly full disk (gate case E, 28 Nov).
Undoer.change wrote the kept copy over the file in place (and, for a small kept record, emptied it first) and met
"the disk is full" part way, so the file was left neither as it was nor as the copy: a 10000-byte file, a
30000-byte kept copy and one page free on tmpfs left the file 16384 bytes long.  Now the room the copy takes is
counted, and held where the disk can, before a byte of the file changes; when it is not there, the file is left
exactly as it is now, the disk keeps the room it had, and the file is named.

The sizes follow the disk's block (at least 4096 bytes, so the file is never a small packed one): the file is 2.5
blocks, the copy 7.5 blocks, one block free.  So the shape fails on main on a 4 KB-page machine and on a 16 KB-page
one alike (the first form of this check was tuned to 4 KB pages: on the Pi's 16 KB pages main passed it).

On each disk:
r1  the file keeps its bytes, its length and its modified time; the go-back names it, "the disk is full", is not
    ok, counts nothing back, and the kept copy stays
r1  room: the disk's free room and the file's st_blocks are the same before and after the refused go-back
    (gate 29 Nov: on ext4 and vfat a failed hold kept the room it took past the file's end)
r2  the same go-back once there is room: the file comes back whole (passes before and after)
r3  a kept copy 7.5 blocks long that holds data only in its first block, one block free: no room is asked for the
    empty part, the file comes back whole (its empty part read as empty) and nothing is named (on ext2, with no
    hole punch, it shows the zeros are written right).  vfat keeps no holes, so there the copy holds all 7.5
    blocks and the row asks for r1's ending instead: left as it was and named
r4  room counted to the block, the disk's own records included (gate 29 Nov, ext2 with 1 KB blocks: a 10-block
    file, a 300-block kept copy and exactly the room room_needed counted free, 3 of 3 runs left the file 294,912
    bytes, neither old nor new; also at 270 and 269 blocks, where the file crosses block 12+256 into the
    double-indirect tree).  For a kept copy of 269, 270 and 300 blocks, with exactly the counted room free: the file
    ends as it was (refused and named, the words naming the very room counted) or as the copy, never part way.
    Loop disks only (a 300-block copy does not fit the small tmpfs)

Disks: a small tmpfs, always (no root needed: its own user and mount namespace).  Where no namespace can be made
(a sandbox that forbids new user namespaces), SK_SMALLFS (or the older SK_CHECK_TMPFS) may name an empty tmpfs of
at most 64 MiB that the runner mounted, and it is used instead; without it that is a setup FAIL.  As root only, and only
where mkfs is there: small loop disks of ext2 (no fallocate: the room is counted, not held), ext2 with 1 KB blocks
(the indirect tree is reached soonest there), ext4 and vfat (a hold that fails must give its room back; mounted with
nfs=stale_rw, which kernel 6.18 takes where it refuses nfs=nostale).  Not root, or no mkfs: those rows say "skip"
and do not count.  A loop disk that mkfs or mount refuses is a FAIL, never a skip.
REAL: skd/daemon.py (run_undo, Undoer.change, fits), sysx.reserve/room_needed/map_blocks/copy_file/_empty_range,
the kernel's disks.  STAND-IN: the FS object (as check-putback-linux.py); the diary lines are handed to run_undo
directly.
CONTROL: on main 932ad11 r1 fails on every disk (the file is left part way); on cabbe8f r1 fails on ext2 (no
fallocate: written in place) and r1 room fails on ext4 and vfat; on 200aca2 r4 fails on ext2-1k at 269, 270 and
300 blocks (left part way), and the vfat rows skip (nfs=nostale refused) where now that is a FAIL.
NOT covered: btrfs and xfs (a write over a cloned block needs new room even after the hold), ZFS, NFS.
"""
import ctypes, os, sys


REAL_ROOT = os.geteuid() == 0     # before own_disk: inside its user namespace a plain user reads euid 0 too


def own_disk(path, size):
    """A mount namespace of our own (and a user namespace when not root), and a small tmpfs over path."""
    libc = ctypes.CDLL(None, use_errno=True)
    if os.geteuid() != 0:
        uid, gid = os.getuid(), os.getgid()
        if libc.unshare(0x10000000 | 0x00020000) != 0:             # CLONE_NEWUSER | CLONE_NEWNS
            return "unshare: " + os.strerror(ctypes.get_errno())
        for f, v in (("setgroups", "deny"), ("uid_map", "0 %d 1" % uid), ("gid_map", "0 %d 1" % gid)):
            with open("/proc/self/" + f, "w") as fh:
                fh.write(v)
    elif libc.unshare(0x00020000) != 0:
        return "unshare: " + os.strerror(ctypes.get_errno())
    libc.mount(None, b"/", None, ctypes.c_ulong(0x4000 | 0x40000), None)   # MS_REC | MS_PRIVATE: nothing leaks out
    if libc.mount(b"skcheck", os.fsencode(path), b"tmpfs", ctypes.c_ulong(0), b"size=%dk" % (size // 1024)) != 0:
        return "mount tmpfs: " + os.strerror(ctypes.get_errno())
    return None


def given_disk(path):
    """A tmpfs the runner mounted for us at path: it must be a tmpfs mount point, empty, and at most 64 MiB, so
    filling it can never fill a disk anything else uses.  -> None, or why it cannot be used."""
    path = os.path.realpath(path)
    kind = None
    with open("/proc/self/mountinfo") as fh:
        for ln in fh:
            left, _, right = ln.partition(" - ")
            if left.split()[4] == path:
                kind = right.split()[0]          # the last mount over a path is the one seen
    if kind != "tmpfs":
        return "%s is not a tmpfs mount point (%s)" % (path, kind)
    if os.listdir(path):
        return path + " is not empty"
    v = os.statvfs(path)
    if v.f_blocks * v.f_frsize > 64 << 20:
        return "%s is %d bytes, more than 64 MiB" % (path, v.f_blocks * v.f_frsize)
    return None


import tempfile, time, shutil, json, subprocess  # noqa: E402  (after nothing that starts a thread)

PAGE = os.sysconf("SC_PAGE_SIZE")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sk_scratch  # noqa: E402  (loop images never go to the boot flash: tests/dblines/sk_scratch.py)
W = tempfile.mkdtemp(prefix="cfits.", dir=sk_scratch.scratch_base())
TMNT = W + "/tmpfs"
os.makedirs(TMNT)
why = own_disk(TMNT, 40 * max(PAGE, 4096))
GIVEN_VAR = next((v for v in ("SK_SMALLFS", "SK_CHECK_TMPFS") if os.environ.get(v)), None)
if why and GIVEN_VAR:
    why2 = given_disk(os.environ[GIVEN_VAR])
    if why2:
        why += "; %s: %s" % (GIVEN_VAR, why2)
    else:
        print("note: no namespace of its own here (%s); using the runner's tmpfs from %s" % (why, GIVEN_VAR),
              flush=True)
        TMNT, why = os.path.realpath(os.environ[GIVEN_VAR]), None
if why:
    print("FAIL change_fits setup: no small tmpfs of its own here (%s)" % why)
    sys.exit(1)

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon  # noqa: E402
import sysx as X  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CRED = (UID, [os.getgid()])
NEXT = [100]


class DiskRefused(Exception):
    """mkfs or mount refused a loop disk this check needs: a FAIL, never a skip (gate 29 Nov: kernel 6.18 refused
    vfat's nfs=nostale, and the vfat rows skipped unseen)."""


def loop_disk(kind):
    """A 16 MiB loop disk of this kind, mounted at W/kind.  -> (mount point, None), or (None, why not) where this
    machine cannot make one (not root, no mkfs); raises DiskRefused when mkfs or mount refuses it."""
    mk = {"ext2": ["mkfs.ext2", "-q", "-F", "-m", "0", "-N", "4096"],
          "ext2-1k": ["mkfs.ext2", "-q", "-F", "-m", "0", "-N", "4096", "-b", "1024"],
          "ext4": ["mkfs.ext4", "-q", "-F", "-m", "0", "-N", "4096"], "vfat": ["mkfs.vfat"]}[kind]
    if not REAL_ROOT:                  # not os.geteuid(): own_disk's user namespace maps a plain user to 0
        return None, "not root"
    if not shutil.which(mk[0]):
        return None, mk[0] + " is not here"
    img, mnt = W + "/" + kind + ".img", W + "/" + kind
    with open(img, "wb") as f:
        f.truncate(16 << 20)
    os.makedirs(mnt)
    r = subprocess.run(mk + [img], capture_output=True, text=True)
    if r.returncode:
        raise DiskRefused("%s: %s" % (mk[0], (r.stderr or r.stdout).strip()[:200]))
    opts = "loop,nfs=stale_rw" if kind == "vfat" else "loop"     # vfat gives file handles only with nfs=
    r = subprocess.run(["mount", "-o", opts, img, mnt], capture_output=True, text=True)
    if r.returncode:
        raise DiskRefused("mount -o %s: %s" % (opts, (r.stderr or r.stdout).strip()[:200]))
    return mnt, None


def on_disk(kind, MNT):
    T = time.time()
    U = max(os.statvfs(MNT).f_bsize, 4096)
    JPATH = W + "/journal-%s.jsonl" % kind
    os.makedirs(MNT + "/.sk/tmp")
    for d in ("obj", "cur", "shd", "packs"):
        os.makedirs(MNT + "/.sk/" + d)
        for i in range(256):
            os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
    os.makedirs(MNT + "/home")

    class FakeFS:
        tag, cow, type, floor, tmpn, old = b"\x00", False, kind.split("-")[0], 0, 0, None
        mnt = MNT

        def __init__(self):
            self.dev = os.stat(MNT).st_dev
            self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
            self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

        def tmp(self):
            self.tmpn += 1
            return "tmp/t%d" % self.tmpn

        def free(self):
            v = os.statvfs(MNT)
            return v.f_bavail * v.f_frsize

        def pack_get(self, obj):
            return self.packs[obj]

        def write_all(self, fd, data):
            os.write(fd, data)
        packs = {}

    FS = FakeFS()
    daemon.S = daemon.State()
    daemon.WHO = daemon.ProcTable()
    S = daemon.S
    S.fss = [FS]
    S.by_dev = {FS.dev: FS}
    S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    S.watching = True
    S.idle_at = T - 1000

    def read_j():
        out = []
        for ln in open(JPATH, "rb"):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out
    daemon.read_journal = read_j

    def keep(name, data, length=None):
        oid = "%s%d" % (name.replace(".", ""), NEXT[0])
        NEXT[0] += 1
        p = "%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid)
        with open(p, "wb") as f:
            f.write(data)
            if length:
                f.truncate(length)             # the rest is a hole: it holds nothing (vfat: zeros it holds)
        return "o:" + oid, p

    fp = MNT + "/filler"

    def free():
        v = os.statvfs(MNT)
        return v.f_bavail * v.f_frsize

    def fill(leave):
        """Fill the disk, then give back until at least `leave` bytes are free (a disk's own records make an exact
        count from the free room alone miss).  -> the room free."""
        step = os.statvfs(MNT).f_frsize
        with open(fp, "ab") as f:
            try:
                while free() > leave:
                    f.write(b"\x01" * max(step, min(1 << 20, free() - leave)))
                    f.flush()
                    os.fsync(f.fileno())
            except OSError:
                pass
        while free() < leave and os.path.getsize(fp) > 0:
            os.truncate(fp, max(0, os.path.getsize(fp) - step))
            os.sync()
        return free()

    def said(rep, p):
        return [x.get("why") or "" for x in rep.get("not_restored") or [] if x.get("path") == p]

    def read(p):
        with open(p, "rb") as f:
            return f.read()

    def case(name, now, copy, copy_len=None):
        p = "%s/home/%s" % (MNT, name)
        with open(p, "wb") as f:
            f.write(now)
        old_mt = int((T - 3600) * 1e9)
        os.utime(p, ns=(old_mt + 5, old_mt + 7))
        hx = X.handle_of(path=p).hex()
        S.shadow[FS.tag + bytes.fromhex(hx)] = daemon.sig_of(os.stat(p))   # how it is now is kept already
        obj, op = keep(name, copy, copy_len)
        e = {"n": NEXT[0], "op": "change", "path": p, "fs": MNT, "h": hx, "before": obj, "bm": old_mt,
             "size": len(now), "uid": UID, "t": T - 3600}
        NEXT[0] += 1
        return p, op, e

    k = kind + ": "
    # r1: the gate's shape, in blocks of this disk
    A = os.urandom(U * 5 // 2)
    B = os.urandom(U * 15 // 2)
    p, op, e = case("c.bin", A, B)
    free0 = fill(U)
    st0 = os.stat(p)
    rep = daemon.run_undo([e], CRED, "test")
    st1 = os.stat(p)
    free1 = free()
    w = said(rep, p)
    check(k + "r1_left_as_it_was: %d-byte file, %d-byte kept copy, %d bytes free: the file keeps its bytes, length "
          "and modified time" % (len(A), len(B), free0),
          read(p) == A and st1.st_size == len(A) and st1.st_mtime_ns == st0.st_mtime_ns,
          "size %d (was %d), same bytes %s, mtime kept %s" % (st1.st_size, len(A), read(p) == A,
                                                              st1.st_mtime_ns == st0.st_mtime_ns))
    check(k + "r1_named: the go-back names it, 'the disk is full', is not ok, counts nothing back, the kept copy stays",
          len(w) == 1 and "the disk is full" in w[0] and rep.get("ok") is False and rep.get("restored") == 0
          and os.path.exists(op) and read(op) == B,
          "rows %s ok %s restored %s" % (w, rep.get("ok"), rep.get("restored")))
    check(k + "r1_room: the refused go-back leaves the disk's free room and the file's blocks as they were",
          free1 == free0 and st1.st_blocks == st0.st_blocks,
          "free %d -> %d, st_blocks %d -> %d" % (free0, free1, st0.st_blocks, st1.st_blocks))

    # r2: once there is room, the same go-back puts it back
    os.unlink(fp)
    S.shadow[FS.tag + bytes.fromhex(e["h"])] = daemon.sig_of(os.stat(p))
    rep = daemon.run_undo([e], CRED, "test")
    check(k + "r2_room_comes_back: with room, the same go-back puts the %d bytes back whole" % len(B),
          read(p) == B and not said(rep, p) and rep.get("ok") is True,
          "rows %s ok %s size %d" % (said(rep, p), rep.get("ok"), os.stat(p).st_size))
    os.unlink(p)
    os.unlink(op)

    # r3: a mostly empty kept copy asks only for what it holds
    A3 = os.urandom(U * 5 // 2)
    D3 = os.urandom(U)
    p, op, e = case("sparse.bin", A3, D3, copy_len=U * 15 // 2)
    holes = os.stat(op).st_blocks * 512 < U * 15 // 2      # vfat keeps no holes: there the copy holds it all
    fill(U)
    st0 = os.stat(p)
    rep = daemon.run_undo([e], CRED, "test")
    if holes:
        check(k + "r3_sparse_fits: a %d-byte copy holding %d bytes, one block free: back whole, nothing named"
              % (U * 15 // 2, U),
              read(p) == D3 + bytes(U * 15 // 2 - U) and not said(rep, p) and rep.get("ok") is True,
              "rows %s ok %s size %d" % (said(rep, p), rep.get("ok"), os.stat(p).st_size))
    else:
        st1 = os.stat(p)
        check(k + "r3_no_holes: this disk keeps no holes, so the %d-byte copy holds all of it; one block free: the "
              "file is left as it was and named" % (U * 15 // 2),
              read(p) == A3 and st1.st_size == len(A3) and st1.st_mtime_ns == st0.st_mtime_ns
              and len(said(rep, p)) == 1 and "the disk is full" in said(rep, p)[0],
              "rows %s size %d" % (said(rep, p), st1.st_size))
    os.unlink(fp)
    os.unlink(p)
    os.unlink(op)

    # r4: exactly the counted room free; the file crosses into the indirect tree on 1 KB blocks (12 + 256)
    if kind != "tmpfs":
        bs = os.statvfs(MNT).f_bsize
        for nb in (269, 270, 300):
            A4 = os.urandom(bs * 10)
            B4 = os.urandom(bs * nb)
            p, op, e = case("r4-%d.bin" % nb, A4, B4)
            fd, sfd = os.open(p, os.O_RDONLY), os.open(op, os.O_RDONLY)
            try:
                counted = X.room_needed(fd, X._data_spans(sfd, len(B4)))
            finally:
                os.close(fd)
                os.close(sfd)
            got = fill(counted)
            st0 = os.stat(p)
            rep = daemon.run_undo([e], CRED, "test")
            now, st1, w = read(p), os.stat(p), said(rep, p)
            as_was = (now == A4 and st1.st_size == len(A4) and st1.st_mtime_ns == st0.st_mtime_ns and len(w) == 1
                      and "the disk is full" in w[0] and rep.get("ok") is False)
            as_copy = now == B4 and not w and rep.get("ok") is True
            check(k + "r4_exact_room_%d: a 10-block file, a %d-block kept copy (%d-byte blocks), the counted %d bytes "
                  "free (%d seen): it ends as it was, named, or as the copy, never part way" % (nb, nb, bs, counted, got),
                  as_was or as_copy,
                  "size %d, as it was %s, as the copy %s, rows %s" % (st1.st_size, now == A4, now == B4, w))
            if as_was:
                check(k + "r4_words_%d: the refusal names the room the count used (%s more)"
                      % (nb, daemon.room_words(counted)),
                      ("needs %s more" % daemon.room_words(counted) in w[0]
                       or "needs %d B more" % counted in w[0]), w[0])
            os.unlink(fp)
            os.unlink(p)
            os.unlink(op)
    os.close(FS.sfd)
    os.close(FS.mfd)
    os.close(S.jfd)


on_disk("tmpfs", TMNT)
for kind in ("ext2", "ext2-1k", "ext4", "vfat"):
    try:
        mnt, why = loop_disk(kind)
    except DiskRefused as ex:
        check(kind + ": loop disk", False, str(ex))
        continue
    if mnt is None:
        print("skip %s loop disk: %s" % (kind, why), flush=True)
        continue
    try:
        on_disk(kind, mnt)
    except Exception as ex:                    # a disk this check could not use as it needs: said, and a fail
        check(kind + ": setup", False, "%s: %s" % (type(ex).__name__, ex))
    finally:
        subprocess.run(["umount", mnt], capture_output=True)

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
