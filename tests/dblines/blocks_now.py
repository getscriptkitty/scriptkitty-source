"""A scratch folder where a file's st_blocks follow its bytes as they are written.
Rows that stand in a disk by counting st_blocks (check-relieve-markcopy-race-linux.py, check-relieve-off-thread-linux.py)
read it right after a write.  On ZFS (a TMPDIR on a ZFS dataset, 6 Dec) st_blocks moved seconds after the write, and a
file of one repeated byte is compressed to almost nothing, so the stand-in disk's room came out wrong and relieve() let
go of the wrong count.  ScriptKitty does not keep on ZFS (daemon.UNSUPPORTED), so such a folder tests the folder, not
the product: these rows use a folder that counts blocks at once, and say which.
ext4, xfs and btrfs count delayed-allocation blocks in st_blocks before writeback; tmpfs counts at the write."""
import os
import shutil
import tempfile

PROBE = 1 << 20
STAT = os.stat                                 # a stand-in can take its place (check-blocks-now.py)


def counts_now(d):
    """True when a 1 MiB file of random bytes and one of a single repeated byte both show all their bytes in
    st_blocks straight after the write (no lag, no compression)."""
    try:
        t = tempfile.mkdtemp(prefix="blockscheck.", dir=d)
    except OSError:
        return False
    try:
        for name, data in (("dense", os.urandom(PROBE)), ("same", b"k" * PROBE)):
            p = os.path.join(t, name)
            with open(p, "wb") as f:
                f.write(data)
            st = STAT(p)
            if st.st_blocks * 512 < st.st_size:
                return False
        return True
    except OSError:
        return False
    finally:
        shutil.rmtree(t, ignore_errors=True)


def base(say=print):
    """The first folder of SK_SCRATCH, TMPDIR, /dev/shm, /var/tmp, /tmp that counts blocks at once; None if none."""
    seen = []
    for d in (os.environ.get("SK_SCRATCH"), tempfile.gettempdir(), "/dev/shm", "/var/tmp", "/tmp"):
        if not d or d in seen or not os.path.isdir(d):
            continue
        seen.append(d)
        if counts_now(d):
            say("temp folder: %s (a file's blocks are counted as it is written)" % d)
            return d
        say("temp folder %s passed over: a file's blocks are not all counted straight after the write" % d)
    return None
