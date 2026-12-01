#!/usr/bin/env python3
"""Linux engine, the room an ext4 file's extent tree takes (29 Nov).  An ext4 file keeps up to 4 extents in its
inode; past that they go to leaf blocks of (bs-12)/12 entries each, and past 4 leaves to index blocks.  copy_room
counted none of those for an ext4 copy, and room_needed only one block for every 256 written, so a fragmented file
(about 200 data stretches on 1 KB blocks) was said to fit by the preview and then named by the go-back.  Now both
count the tree from the number of runs (sysx.extent_blocks).

x1  extent_blocks by hand: 4 runs take 0 blocks; 5 runs 1; 200 runs on 1 KB blocks 3 leaves; 400 runs on 1 KB
    blocks 5 leaves and 1 index block (6); one run of 100000 blocks is 4 extents, 0 blocks
x2  a fragmented ext4 file (400 blocks, every second one punched: about 200 extents): copy_room(fd, "ext4") is
    never less than the room a copy of its data stretches really takes there (st_blocks after fsync, which counts
    the tree's blocks), and counts the tree's leaf blocks (more than the data alone)
x3  writing those stretches into an empty ext4 file: room_needed is never less than the room the write really took
x4  control: a dense ext4 file (one run) takes no tree blocks in copy_room, as before
x5  the go-back's hold over a sparse ext4 file (400 blocks written in order, data in every second one: 200 extents)
    before a dense write back: room_needed is never less than what the hold really takes (st_blocks after fsync)
    and at most 3 blocks more (30 Nov: one split more than followed, up the tree, for a full disk's pieces).  The
    hold fills each hole with an extent of its own that cannot join the data beside it, so the tree splits and
    keeps its new blocks after the extents join (gate 29 Nov: on 1 KB blocks the hold took 213 blocks where 200
    were counted)
x6  the same over the file of x2 (written dense, then every second block punched)

Needs an ext4 disk with extents: pass a folder on one as the first argument (or SK_EXT4_DIR); elsewhere x2-x6 are
NOT COVERED (check-ext4-extent-room-linux-extra.sh makes two small loop disks as root).  No root.  REAL: skd/sysx.py
(copy_room, room_needed, extent_blocks, extent_growth, _has_extents, _data_spans).
CONTROL: on main x1 fails (no extent_blocks), x2 fails (copy_room counts the data only, less than the copy takes);
on 3604c75 x5 and x6 fail on 1 KB and 4 KB blocks (room_needed counts the holes' data, not the tree's growth).
"""
import os, sys, tempfile, shutil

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


runs = lambda k: [(2 * i, 2 * i) for i in range(k)]
try:
    eb = X.extent_blocks
    got = (eb(runs(4), 1024), eb(runs(5), 4096), eb(runs(200), 1024), eb(runs(400), 1024), eb([(0, 99999)], 4096))
    check("x1_extent_blocks", got == (0, 1, 3, 6, 0), "got %r, want (0, 1, 3, 6, 0)" % (got,))
except AttributeError:
    check("x1_extent_blocks", False, "sysx has no extent_blocks")

import sk_scratch  # noqa: E402  (never the boot flash, even when a folder is handed in: tests/dblines/sk_scratch.py)
base = sk_scratch.vet(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SK_EXT4_DIR"))
W = tempfile.mkdtemp(prefix="extroom.", dir=base)
try:
    bs = os.statvfs(W).f_bsize or 4096
    probe = os.open(W + "/probe", os.O_RDWR | os.O_CREAT, 0o600)
    os.write(probe, b"x")
    ext = X._has_extents(probe) if hasattr(X, "_has_extents") else None
    os.close(probe)
    if ext is None:
        import fcntl, struct, ctypes
        b = bytearray(8)
        try:
            fd = os.open(W + "/probe", os.O_RDONLY)
            fcntl.ioctl(fd, 0x80000000 | (ctypes.sizeof(ctypes.c_long) << 16) | (ord("f") << 8) | 1, b, True)
            os.close(fd)
            ext = bool(struct.unpack_from("=I", b)[0] & 0x80000)
        except OSError:
            ext = False
    if not ext:
        for r in ("x2_copy_room_counts_tree", "x3_room_needed_counts_tree", "x4_dense_no_tree",
                  "x5_hold_over_sparse_counts_tree_growth", "x6_hold_over_punched_counts_tree_growth"):
            nc(r, "%s is not on an ext4 disk with extents (bs %d)" % (W, bs))
    else:
        N = 400
        src = os.open(W + "/frag", os.O_RDWR | os.O_CREAT, 0o600)
        os.pwrite(src, os.urandom(N * bs), 0)
        os.fsync(src)
        for i in range(1, N, 2):
            if X.libc.fallocate(src, X.FALLOC_FL_PUNCH_HOLE | X.FALLOC_FL_KEEP_SIZE, i * bs, bs) != 0:
                raise OSError("punch failed")
        os.fsync(src)
        spans = X._data_spans(src, os.fstat(src).st_size)
        data = sum(h - d for d, h in spans)

        def copy_of(name):                     # the stretches that hold data, written in order, as copy_file does
            dst = os.open(W + "/" + name, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
            for d, h in spans:
                os.pwrite(dst, os.pread(src, h - d, d), d)
            os.ftruncate(dst, os.fstat(src).st_size)
            os.fsync(dst)
            took = os.fstat(dst).st_blocks * 512
            os.close(dst)
            return took

        took = copy_of("copy")
        counted = X.copy_room(src, "ext4")
        check("x2_copy_room_counts_tree", counted >= took and counted > data,
              "%d stretches, bs %d: copy_room %d, the copy took %d, data alone %d" % (len(spans), bs, counted, took, data))

        dst = os.open(W + "/empty", os.O_RDWR | os.O_CREAT, 0o600)
        need = X.room_needed(dst, spans)
        for d, h in spans:
            os.pwrite(dst, os.pread(src, h - d, d), d)
        os.fsync(dst)
        took = os.fstat(dst).st_blocks * 512
        os.close(dst)
        check("x3_room_needed_counts_tree", need >= took, "room_needed %d, the write took %d" % (need, took))

        dense = os.open(W + "/dense", os.O_RDWR | os.O_CREAT, 0o600)
        os.pwrite(dense, os.urandom(N * bs), 0)
        os.fsync(dense)
        c = X.copy_room(dense, "ext4")
        check("x4_dense_no_tree", c == N * bs, "copy_room %d, want %d" % (c, N * bs))
        os.close(dense)

        def hold_over(fd, name):               # reserve's hold over the whole file, as a dense write back takes it
            need = X.room_needed(fd, [(0, N * bs)])
            runs = len(X._data_spans(fd, N * bs))
            os.fsync(fd)
            st0 = os.fstat(fd).st_blocks * 512
            if X.libc.fallocate(fd, X.FALLOC_FL_KEEP_SIZE, 0, N * bs) != 0:
                raise OSError("fallocate failed")
            os.fsync(fd)
            took = os.fstat(fd).st_blocks * 512 - st0
            check(name, took <= need <= took + 3 * bs, "%d data stretches in %d blocks, bs %d: room_needed %d, "
                  "the hold took %d" % (runs, N, bs, need, took))

        sparse = os.open(W + "/sparse", os.O_RDWR | os.O_CREAT, 0o600)
        for i in range(0, N, 2):               # written in order with a hole after each block: 200 extents
            os.pwrite(sparse, os.urandom(bs), i * bs)
        os.ftruncate(sparse, N * bs)
        os.fsync(sparse)
        hold_over(sparse, "x5_hold_over_sparse_counts_tree_growth")
        os.close(sparse)
        hold_over(src, "x6_hold_over_punched_counts_tree_growth")
        os.close(src)
finally:
    shutil.rmtree(W, ignore_errors=True)

print("%d ok, %d FAIL, %d NOT COVERED%s" % (NOK[0], len(fails), len(NC), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
