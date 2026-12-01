#!/usr/bin/env python3
"""Linux engine, the go-back's room on a nearly full ext4 disk, round 3 (gate 30 Nov on extent-room round 2: the
preview said "fits" and the go-back then named the file at 1 or 2 blocks of free room on 5 of 11 shapes).
Measured here (30 Nov, loop disks): what reserve's hold takes on a disk with room to spare is exactly what
extent_growth follows, for files written in order, punched, written in random order, grown and mixed; the miss is
the full disk.  There the free room is in pieces (the hold's own one-block fills cut it up), so a gap longer than a
block, the room past the file's end above all, is held as several extents: 4 KB, 1500 blocks with data in every
3rd grown to 1800, free room exactly the count: the hold made 1030 extents where 1000 were followed, took one block
more than counted and ran out.  And a hold that runs out gave back only what it held past the file's end: the
holes it had filled inside the file stayed held (st_blocks 4016 -> 12088, 1009 blocks of the disk gone) while the
go-back said it left the file as it was.  Now extent_growth follows each block of a longer gap as an extent of its
own and one split more, up the whole tree; reserve punches the holes it filled when the hold fails; room_needed
finds the stretches by bisect (a file of 30,000 stretches took 51 s here, 122 s on the Pi).

f1  the tree followed one extent per gap (sysx._tree_follow), the shapes the gate measured on real ext4 (ported
    from the round-2 second version): 1 KB every 2nd block, 200 filled: 13 blocks; 600: 42; every 3rd, 134: 8; 4 KB
    every 2nd, 200: 1; 750: 17; 1400: 32; an empty file written in 200 stretches: 3; a dense file: 0.  And
    extent_growth is never less than those
f2  real ext4: a file with data in every 2nd block (400 and 1200 blocks): room_needed for writing it dense is never
    less than what reserve's hold takes (st_blocks after fsync), and at most 3 blocks more (ported, was exact)
g1  real ext4, nearly full: the grown file above (every 3rd block, 1500 grown to 1800 blocks; 600 to 720 on 1 KB),
    its copy of how it is now made last as the go-back makes it, free room exactly room_needed: reserve holds it
    (CONTROL: on main 32d20bc the hold runs out, ENOSPC, at the very count the preview said fits)
h1  real ext4: a hold that runs out part way (stand-in: room_needed told 0, so the count lets it through on a disk
    with 64 blocks free) gives back all it took but its tree's new blocks (ext4 never gives those back; they are no
    more than extent_growth counts): the file's bytes are what they were, and the disk's free room went down by
    what its st_blocks went up, no more (CONTROL: on main the filled holes stay held, 1 KB: 128 blocks, 4 KB: 64)
s1  room_needed over a file of 10,000 data stretches takes under 2 s (any disk with holes; CONTROL: main takes
    about 5 s here, more on the Pi)
e1  real ext4, nearly full, through the real preview (sk back --dry-run: daemon.run_undo dry, so
    DryUndoer._change_room and, where the code has it, Undoer.settle): a file with data in every 3rd block just
    written, no sync (1500 blocks on 4 KB, 600 on 1 KB), its older version kept dense in the store; the disk filled
    with no sync of its own (only the filler is fsync'd) to two blocks under up to four over where the count first
    says it fits, three times each; nothing here writes the disk out before the preview, so only the code's own
    settle can.  Then the go-back's steps after its count, in its order: the copy of how the file is now
    (sysx.copy_file), the disk written out (syncfs, as Undoer.change does after make_shadow), the hold
    (sysx.reserve).  The preview says fits at least once, says only "fits", "the disk is full" or "may not fit",
    and where it says fits the hold never refuses.  CONTROL (gate 30 Nov, real code, just-written file, 4 KB): on
    main 66bb992 the preview said fits at 1519 blocks free and the go-back left the file as it was; this row's 4 KB
    run should fail there.  On 1 KB that gate saw no miss on main, so the 1 KB run may pass on main.  The earlier
    e1 ran its own syncfs before counting and passed on main (gate 30 Nov, er3sf)

Needs an ext4 disk with extents for f2, g1, h1, e1: a folder on one as the first argument (or SK_EXT4_DIR); g1, h1
and e1 fill that disk, so they run only in a folder at the top of a disk this check may fill: SK_EXT4_FILL=1 (the
extra.sh's own loop disks).  Elsewhere they are NOT COVERED.  REAL: skd/sysx.py (extent_growth, _tree_follow,
room_needed, reserve and its give-back, copy_room, sync_slack), the kernel's ext4; in e1 skd/daemon.py (run_undo
dry, DryUndoer._change_room, _write_room, Undoer.settle).  STAND-IN: in h1, room_needed.  In e1 the store is a
folder (.sk) on the loop disk with the disk's room free as statvfs reads it (as FS.free), the diary line is handed
to run_undo directly (as check-preview-change-room-linux.py does), and the go-back's steps after its count are run
here, not through Undoer.change (its own settle is not exercised by e1: the preview's settle has already written
the disk out by then).
NOT covered: free room in pieces before the go-back starts (a disk fragmented by other files): each piece of a
longer gap is counted, so it holds there too as far as the pieces go, but no row builds it; ext4 at other block
sizes, without extents, inline data; btrfs, xfs.
"""
import os, sys, tempfile, shutil, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import sysx as X

fails, NOK, NC = [], [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def nc(name, why):
    print("NOT COVERED " + name + ": " + why, flush=True)
    NC.append(name)


def every(step, n):
    return [(i, i) for i in range(0, n, step)]


SHAPES = (((every(2, 400), [(0, 399)], 1024), 13), ((every(2, 1200), [(0, 1199)], 1024), 42),
          ((every(3, 400), [(0, 399)], 1024), 8), ((every(2, 400), [(0, 399)], 4096), 1),
          ((every(2, 1500), [(0, 1499)], 4096), 17), ((every(2, 2800), [(0, 2799)], 4096), 32),
          (([], every(2, 400), 1024), 3), (([(0, 399)], [(0, 399)], 4096), 0))
try:
    fol = tuple((X._tree_follow(o, X._hold_gaps(o, n), b, False) or (None,))[0] for (o, n, b), _ in SHAPES)
    gro = tuple(X.extent_growth(o, n, b) for (o, n, b), _ in SHAPES)
    want = tuple(w for _, w in SHAPES)
    check("f1_tree_followed", fol == want and all(g >= w for g, w in zip(gro, want)),
          "followed %r, want %r; extent_growth %r" % (fol, want, gro))
except AttributeError as ex:
    check("f1_tree_followed", False, "sysx has no %s" % ex)


def free(fd):
    v = os.fstatvfs(fd)
    return v.f_bavail


def fill_to(W, leave, bs):
    """Fill W's disk until exactly `leave` blocks are free (W is at the top of a disk this check may fill)."""
    fp = W + "/filler"
    f = os.open(fp, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        while free(f) > leave:
            try:
                os.write(f, b"\x01" * bs * max(1, min(256, free(f) - leave)))
            except OSError:
                break
            os.fsync(f)
        while free(f) < leave and os.fstat(f).st_size:
            os.ftruncate(f, max(0, os.fstat(f).st_size - bs))
            os.fsync(f)
            os.sync()
        return free(f)
    finally:
        os.close(f)


def sparse(path, bs, n, step):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    for i in range(0, n, step):
        os.pwrite(fd, os.urandom(bs), i * bs)
    os.ftruncate(fd, n * bs)
    os.fsync(fd)
    return fd


def grown_row(W, bs):
    nA, nB = (1500, 1800) if bs >= 4096 else (600, 720)
    src = os.open(W + "/kept", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    os.pwrite(src, os.urandom(nB * bs), 0)
    os.fsync(src)
    fd = sparse(W + "/now", bs, nA, 3)
    os.sync()
    need = X.room_needed(fd, X.write_spans(nB * bs, src))
    nb = need // bs
    copy = X.copy_room(fd, "ext4") // bs
    fill_to(W, nb + copy, bs)
    shd = os.open(W + "/shadow", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    X.copy_file(fd, shd, nA * bs)               # the go-back's copy of how it is now, made after the disk filled
    os.fsync(shd)
    os.close(shd)
    os.sync()
    at = fill_to(W, nb, bs)
    try:
        ok, why = X.reserve(fd, nB * bs, src), ""
    except OSError as ex:
        ok, why = False, "%s (counted %d blocks, %d free)" % (ex.strerror, getattr(ex, "need", 0) // bs,
                                                               getattr(ex, "free", 0) // bs)
    check("g1_grown_full_disk_holds", ok and at == nb,
          "bs %d, %d blocks every 3rd grown to %d: room_needed %d blocks, %d free: %s" % (
              bs, nA, nB, nb, at, "held" if ok else why))
    os.close(fd)
    os.close(src)
    for n in ("now", "kept", "shadow", "filler"):
        os.unlink(W + "/" + n)
    os.sync()


def give_back_row(W, bs):
    n = 1500 if bs >= 4096 else 600
    src = os.open(W + "/kept", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    os.pwrite(src, os.urandom(n * bs), 0)
    os.fsync(src)
    fd = sparse(W + "/now", bs, n, 3)
    data = os.pread(fd, n * bs, 0)
    old = X._merge_runs(X._block_runs(X._data_spans(fd, n * bs), bs))
    os.sync()
    fill_to(W, 64, bs)
    f0, b0 = free(fd), os.fstat(fd).st_blocks
    real = X.room_needed
    X.room_needed = lambda fd, spans: 0         # stand-in: the count lets it through, so the hold runs out part way
    try:
        X.reserve(fd, n * bs, src)
        raised = None
    except OSError as ex:
        raised = ex.errno
    finally:
        X.room_needed = real
    os.fsync(fd)
    os.sync()
    f1, b1 = free(fd), os.fstat(fd).st_blocks
    tree = X.extent_growth(old, X._merge_runs([tuple(r) for r in old] + [(0, n - 1)]), bs)
    kept = (b1 - b0) * 512 // bs               # blocks the file still holds more than before: its tree's alone
    check("h1_failed_hold_gives_back", raised is not None and f0 - f1 == kept and 0 <= kept <= tree
          and os.pread(fd, n * bs, 0) == data,
          "bs %d: hold raised %s; free %d -> %d blocks, st_blocks %d -> %d (%d blocks kept, the tree's growth is "
          "counted %d)" % (bs, raised, f0, f1, b0, b1, kept, tree))
    os.close(fd)
    os.close(src)
    for x in ("now", "kept", "filler"):
        os.unlink(W + "/" + x)
    os.sync()


def just_written(path, bs, n, step):
    """A file with data in every step-th block, as a program just wrote it (no fsync: the disk has not written it)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    for i in range(0, n, step):
        os.pwrite(fd, os.urandom(bs), i * bs)
    os.ftruncate(fd, n * bs)
    return fd


def fill_keep(W, leave, bs):
    """fill_to without its os.sync: only the filler is written out (fsync), so a file a program just wrote stays
    unwritten until the code under test writes the disk out."""
    f = os.open(W + "/filler", os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        while free(f) > leave:
            try:
                os.write(f, b"\x01" * bs * max(1, min(256, free(f) - leave)))
            except OSError:
                break
            os.fsync(f)
        while free(f) < leave and os.fstat(f).st_size:
            os.ftruncate(f, max(0, os.fstat(f).st_size - bs))
            os.fsync(f)
        return free(f)
    finally:
        os.close(f)


def sweep_from(fd, src, n, bs):
    """Blocks free where the count first says fits, on the file written out: only where the sweep starts.  What
    the preview says in the sweep is the real preview's own."""
    os.fsync(fd)
    slack = getattr(X, "sync_slack", lambda fd, kind=None: 0)
    return -(-(max(X.copy_room(fd, "ext4"), X.need_bytes(os.fstat(fd))) + slack(fd, "ext4")
               + X.room_needed(fd, X.write_spans(n * bs, src))) // bs)


class EdgeFS:
    """The loop disk as the preview reads a disk: its store (.sk) a folder on it, the room free as statvfs gives it
    (sysx.free_room, as FS.free does)."""
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    packs = {}

    def __init__(self, W):
        self.mnt = W
        self.dev = os.stat(W).st_dev
        self.sfd = os.open(W + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(W, os.O_RDONLY | os.O_DIRECTORY)

    def free(self):
        return X.free_room(self.mfd)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def pack_get(self, obj):
        return self.packs[obj]


def real_preview(W):
    """daemon set up as check-preview-change-room-linux.py sets it up, over the loop disk, for run_undo(dry=True)."""
    import daemon
    os.makedirs(W + "/.sk/tmp")
    for d in ("obj", "cur", "shd", "packs"):
        for i in range(256):
            os.makedirs("%s/.sk/%s/%02x" % (W, d, i))
    fs = EdgeFS(W)
    jd = tempfile.mkdtemp(prefix="extedge-j.")          # the diary off the disk this row fills
    daemon.S = daemon.State()
    daemon.WHO = daemon.ProcTable()
    S = daemon.S
    S.fss = [fs]
    S.by_dev = {fs.dev: fs}
    S.jfd = os.open(jd + "/journal.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    S.watching = True
    S.idle_at = time.time() - 100000
    daemon.read_journal = lambda: []
    daemon.drain = lambda *a, **k: None
    daemon.log = lambda *a, **k: None
    daemon.lease_want = lambda *a, **k: None
    return daemon, fs, jd


def edge_row(W, bs):
    n = 1500 if bs >= 4096 else 600
    D, fs, jd = real_preview(W)
    print("note e1: this code %s" % ("settles first (Undoer.settle)" if hasattr(D.Undoer, "settle")
                                     else "has no Undoer.settle"), flush=True)
    oid = "edgekept%d00" % bs
    kp = "%s/.sk/obj/%s/%s" % (W, oid[-2:], oid)
    src = os.open(kp, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)     # the older version, kept dense
    os.pwrite(src, os.urandom(n * bs), 0)
    os.fsync(src)
    dfd = os.open(W, os.O_RDONLY | os.O_DIRECTORY)
    cred = (os.getuid(), [os.getgid()])
    p = W + "/now"
    seen, misses, odd = [], [], []
    try:
        fd = just_written(p, bs, n, 3)
        edge = sweep_from(fd, src, n, bs)
        os.close(fd)
        os.unlink(p)
        os.sync()
        for k, leave in enumerate(tuple(range(edge - 2, edge + 5)) * 3):
            fd = just_written(p, bs, n, 3)                 # no sync: the disk has not written it out
            at = fill_keep(W, leave, bs)                   # nor does the fill
            st = os.fstat(fd)
            e = {"op": "change", "path": p, "fs": W, "h": X.handle_of(fd=fd).hex(), "before": "o:" + oid,
                 "bs": n * bs, "bm": st.st_mtime_ns - 10 ** 9, "size": st.st_size, "uid": st.st_uid,
                 "t": time.time() - 100, "n": 100 + k}
            rep = D.run_undo([e], cred, "test", dry=True)    # the preview itself
            why = [x.get("why") or "" for x in rep.get("not_restored") or [] if x.get("path") == p]
            says = not why and rep.get("ok") is True
            if not says and not (len(why) == 1 and ("the disk is full" in why[0] or "may not fit" in why[0])):
                odd.append("%d: %s" % (at, why or rep))
            after = free(fd)
            shd = os.open(W + "/shadow", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
            X.copy_file(fd, shd, n * bs)       # the go-back's copy of how it is now (make_shadow: no fsync)
            os.close(shd)
            X.syncfs(dfd)                      # the go-back writes the disk out after the copy (Undoer.change)
            try:
                X.reserve(fd, n * bs, src)
                went = True
            except OSError:
                went = False
            seen.append("%d/%d:%s%s" % (at, after, "F" if says else "r", "N" if went else "O"))
            if says and not went:
                misses.append(at)
            os.close(fd)
            for x in ("now", "shadow", "filler"):
                os.unlink(W + "/" + x)
            os.sync()
    finally:
        for x in (src, dfd, fs.sfd, fs.mfd, D.S.jfd):
            os.close(x)
        os.unlink(kp)
        shutil.rmtree(jd, ignore_errors=True)
        os.sync()
    check("e1_preview_edge_after_write_out", any(":F" in x for x in seen) and not misses and not odd,
          "bs %d, %d blocks every 3rd just written, the count's edge %d blocks free; free before/after the preview "
          "(F fits, r refuses) go-back (N new, O old): %s%s%s" % (
              bs, n, edge, " ".join(seen), "; the preview said fits and the hold refused at %s" % misses if misses
              else "", "; the preview's reply was neither fits nor no room: %s" % odd if odd else ""))


import sk_scratch  # noqa: E402  (never the boot flash, even when a folder is handed in: tests/dblines/sk_scratch.py)
base = sk_scratch.vet(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SK_EXT4_DIR"))
W = tempfile.mkdtemp(prefix="extedge.", dir=base)
try:
    bs = os.statvfs(W).f_bsize or 4096
    try:
        fd = sparse(W + "/many", bs, 20000, 2) if bs <= 1024 else None
        if fd is None:
            raise OSError("20,000 blocks of %d bytes do not fit the disk this row makes (it runs on 1 KB)" % bs)
        t = time.monotonic()
        X.room_needed(fd, [(0, 20000 * bs)])
        took = time.monotonic() - t
        st = len(X._data_spans(fd, 20000 * bs))
        os.close(fd)
        os.unlink(W + "/many")
        if st < 10000:
            nc("s1_room_needed_fast", "this disk keeps no holes (%d stretches)" % st)
        else:
            check("s1_room_needed_fast", took < 2.0, "%d stretches: %.2f s" % (st, took))
    except OSError as ex:
        nc("s1_room_needed_fast", "no room for the file here: %s" % ex)
    probe = os.open(W + "/probe", os.O_RDWR | os.O_CREAT, 0o600)
    os.write(probe, b"x")
    ext = X._has_extents(probe)
    os.close(probe)
    os.unlink(W + "/probe")
    if not ext:
        for r in ("f2_fill_counted_as_held", "g1_grown_full_disk_holds", "h1_failed_hold_gives_back",
                  "e1_preview_edge_after_write_out"):
            nc(r, "%s is not on an ext4 disk with extents (bs %d)" % (W, bs))
    else:
        for N in (400, 1200):
            fd = sparse("%s/sparse%d" % (W, N), bs, N, 2)
            counted = X.room_needed(fd, [(0, N * bs)])
            b0 = os.fstat(fd).st_blocks * 512
            r = X.libc.fallocate(fd, X.FALLOC_FL_KEEP_SIZE, 0, N * bs)          # the hold reserve makes
            os.fsync(fd)
            took = os.fstat(fd).st_blocks * 512 - b0
            check("f2_fill_counted_as_held", r == 0 and took <= counted <= took + 3 * bs,
                  "bs %d, %d blocks, data in every 2nd: room_needed %d, the hold took %d" % (bs, N, counted, took))
            os.close(fd)
            os.unlink("%s/sparse%d" % (W, N))
        os.sync()
        if os.environ.get("SK_EXT4_FILL") != "1":
            for r in ("g1_grown_full_disk_holds", "h1_failed_hold_gives_back", "e1_preview_edge_after_write_out"):
                nc(r, "they fill the disk: only on the extra.sh's own loop disks (SK_EXT4_FILL=1)")
        else:
            for row, fn in (("g1_grown_full_disk_holds", grown_row), ("h1_failed_hold_gives_back", give_back_row),
                            ("e1_preview_edge_after_write_out", edge_row)):
                try:
                    fn(W, bs)
                except Exception as ex:        # a crash is a FAIL row, not a missing one
                    check(row, False, "bs %d: %r" % (bs, ex))
finally:
    shutil.rmtree(W, ignore_errors=True)

print("%d ok, %d FAIL, %d NOT COVERED%s" % (NOK[0], len(fails), len(NC), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
