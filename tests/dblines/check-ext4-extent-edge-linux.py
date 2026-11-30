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

Needs an ext4 disk with extents for f2, g1, h1: a folder on one as the first argument (or SK_EXT4_DIR); g1 and h1
fill that disk, so they run only in a folder at the top of a disk this check may fill: SK_EXT4_FILL=1 (the
extra.sh's own loop disks).  Elsewhere they are NOT COVERED.  REAL: skd/sysx.py (extent_growth, _tree_follow,
room_needed, reserve and its give-back, copy_room), the kernel's ext4.  STAND-IN: in h1, room_needed.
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


base = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SK_EXT4_DIR")) or tempfile.gettempdir()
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
        for r in ("f2_fill_counted_as_held", "g1_grown_full_disk_holds", "h1_failed_hold_gives_back"):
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
            for r in ("g1_grown_full_disk_holds", "h1_failed_hold_gives_back"):
                nc(r, "they fill the disk: only on the extra.sh's own loop disks (SK_EXT4_FILL=1)")
        else:
            for row, fn in (("g1_grown_full_disk_holds", grown_row), ("h1_failed_hold_gives_back", give_back_row)):
                try:
                    fn(W, bs)
                except Exception as ex:        # a crash is a FAIL row, not a missing one
                    check(row, False, "bs %d: %r" % (bs, ex))
finally:
    shutil.rmtree(W, ignore_errors=True)

print("%d ok, %d FAIL, %d NOT COVERED%s" % (NOK[0], len(fails), len(NC), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
