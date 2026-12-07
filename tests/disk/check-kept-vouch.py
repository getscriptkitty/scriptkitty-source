# A go-back names a file whose kept copy did not survive a power cut whole, and ends 1 for it (kept_vouch), on the Pi.
# Why: the power-cut gate on VM 116 (3 Dec) found change lines in the diary that reached the disk while the pack bytes
# they point at did not (n 446240 'change before P498967.77396.4096', the pack 81236 bytes, the record ending at 81492):
# the go-back wrote what it could read and ended 0 over wrong bytes.  Also an empty record where the line says the
# file held bytes, and a picture cut short.
# Real: daemon.kept_vouch on real pack and picture files in a temporary store, daemon.packs_sync on a real open pack and
#   a pack closed at the turn of the hour, the source of Undoer.change / Undoer.delete / DryUndoer.change /
#   DryUndoer.delete / flush_loop / jsync_now / _sync_loop / fold_move (order of the calls in them).
# Made up: the disk object (sfd, pack_lock, pack_fd, pack_old), S.fss.  Its pack_end and pack_get are the real disk's
#   (daemon.FS), over this temporary store's packs/.
# NOT shown: a real power cut (the VM gate does that), a real go-back's reply rows and rc, a picture of the right length
#   holding wrong bytes (no line carries a sha to tell), the kernel writing the diary out on its own before the 2 s
#   flush.
import inspect, os, sys, tempfile, threading
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import daemon as D

ok = bad = 0
def check(name, cond, got=None):
    global ok, bad
    if cond:
        ok += 1; print("ok   ", name)
    else:
        bad += 1; print("FAIL ", name, got)

W = tempfile.mkdtemp()
store = os.path.join(W, "store"); os.makedirs(os.path.join(store, "packs"))
sfd = os.open(store, os.O_RDONLY)
class FS:                       # kept_vouch stats the pack, then reads the record: both through the real disk's readers
    pack_end = D.FS.pack_end
    pack_get = D.FS.pack_get
fs = FS(); fs.mnt = "/data"; fs.sfd = sfd; fs.tag = b"T"

def pack(n, nbytes):
    with open(os.path.join(store, "packs", "%d.pack" % n), "wb") as f:
        f.write(os.urandom(nbytes))

def pic(obj, nbytes):
    p = os.path.join(store, D.obj_path(obj))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(os.urandom(nbytes))

pack(498967, 81236)                                   # the gate's own numbers
v = D.kept_vouch
check("record inside its pack: vouched", v(fs, "P498967.77140.4096", 4096) is None, v(fs, "P498967.77140.4096", 4096))
w = v(fs, "P498967.77396.4096", 4096)
check("record past the pack's end (gate n 446240): named", w and "ends at byte 81492 of a file 81236 bytes long" in w, w)
check("record past the end, no size on the line: named", v(fs, "P498967.85588.4096") is not None)
check("record wholly past the end (read 0, c07): named", v(fs, "P498967.89684.4096", 4096) is not None)
check("record ending exactly at the end: vouched", v(fs, "P498967.0.81236", 81236) is None)
w = v(fs, "P498967.43455.0", 8090864)
check("empty record where the line says 8090864 bytes (fix-pw-14 c02 shape): named",
      w and "the diary says 8090864 bytes and the copy holds 0" in w, w)
check("empty record where the line says 0 (a file made empty): vouched", v(fs, "P498967.43455.0", 0) is None)
check("empty record, no size on the line: vouched", v(fs, "P498967.43455.0") is None)
check("record shorter than the line says: named", v(fs, "P498967.0.3000", 3001) is not None)
w = v(fs, "P123.0.10", 10)
check("pack file gone: named", w and "the file that held it is gone" in w, w)
check("record that cannot be read: named", v(fs, "Pjunk", None) is not None)

pic("o:" + "ab" * 16, 8388608)
check("picture as long as the line says: vouched", v(fs, "o:" + "ab" * 16, 8388608) is None)
check("picture longer than the line says: left to the checks after it", v(fs, "o:" + "ab" * 16, 100) is None)
pic("o:" + "cd" * 16, 0)
w = v(fs, "o:" + "cd" * 16, 8388608)
check("picture cut to 0 after the power cut: named", w and "the diary says 8388608 bytes and the copy is 0" in w, w)
pic("s:" + "ef" * 16, 4096)
check("standing picture cut short: named", v(fs, "s:" + "ef" * 16, 8192) is not None)
pic("c:" + "12" * 16, 10)
check("tracker (the live file itself): its size says nothing", v(fs, "c:" + "12" * 16, 8388608) is None)
check("picture not there at all: left to gone_msg", v(fs, "o:" + "99" * 16, 10) is None)
check("no size on a delete line: picture vouched", v(fs, "o:" + "cd" * 16) is None)

# a disk whose packs are not files under packs/ (the checks' made-up disks keep them in memory, Pi run 3 Dec): its own
# pack_get decides, never a stat of a packs/ folder it does not have
class MemFS:
    packs = {"P0.0.5": b"hello", "P0.1.0": b""}
    def pack_get(self, pid):
        return self.packs[pid]
mfs = MemFS()
check("in-memory pack, record there: vouched", v(mfs, "P0.0.5", 5) is None, v(mfs, "P0.0.5", 5))
w = v(mfs, "P0.7.5", 5)
check("in-memory pack, record missing: named gone", w and "the file that held it is gone" in w, w)
check("in-memory pack, record shorter than it says: named", v(mfs, "P0.2.9", 9) is not None)

# packs_sync: an open pack is written out, the pack closed at the hour's turn is written out and closed, a disk with
# no pack yet is passed over, an fd that fails does not raise
class St: pass
D.S = St()
fs.pack_lock = threading.Lock(); fs.pack_fd = os.open(os.path.join(store, "packs", "498967.pack"), os.O_WRONLY | os.O_APPEND)
pack(498966, 100)
fs.pack_old = os.open(os.path.join(store, "packs", "498966.pack"), os.O_WRONLY | os.O_APPEND)
old_fd = fs.pack_old
fs2 = FS(); fs2.pack_lock = threading.Lock(); fs2.pack_fd = None
fs3 = FS(); fs3.pack_lock = threading.Lock(); fs3.pack_fd = 987654
fs4 = FS()
D.S.fss = [fs, fs2, fs3, fs4]
try:
    D.packs_sync(); err = None
except Exception as ex:
    err = ex
check("packs_sync: open pack written out, none and a bad fd passed over", err is None, err)
try:
    os.fstat(old_fd); closed = False
except OSError:
    closed = True
check("packs_sync: the pack closed at the hour's turn written out, then let go", fs.pack_old is None and closed,
      (fs.pack_old, closed))

# order of the calls (source): the check comes before anything is kept or written, in the go-back and the preview
def before(fn, a, b):
    s = inspect.getsource(fn)
    return a in s and b in s and s.index(a) < s.index(b)
check("Undoer.change: vouch before keeping how it is now",
      before(D.Undoer.change, "kept_vouch(fs, obj, e.get(\"bs\"))", "pack_put(os.pread"))
check("Undoer.change: vouch before the write", before(D.Undoer.change, "kept_vouch(", "os.pwrite(fd, data, 0)"))
check("Undoer.delete: vouch before the new file is made", before(D.Undoer.delete, "kept_vouch(fs, obj)", "tmp = fs.tmp()"))
check("DryUndoer.change: vouch before the copy is read",
      before(D.DryUndoer.change, "kept_vouch(fs, obj, e.get(\"bs\"))", "self._sha_obj("))
check("DryUndoer.delete: vouch before the copy is read", before(D.DryUndoer.delete, "kept_vouch(fs, obj)", "self._sha_obj(fs, obj, e)\n        self._room"))
# stores before the diary, wherever the diary is written out; never inline on the events thread
check("flush_loop: stores written out before the diary (diary_flush)", before(D.flush_loop, "X.syncfs(fs.sfd)", "diary_flush()"))
check("jsync_now: packs written out before the diary's fsync", before(D.jsync_now, "packs_sync()", "_fsync(fd"))
# the "syncfs" thread writes a store out through _sync_one (numbered, for room_soon's landed copies)
check("syncfs thread: _sync_one writes the store out", "X.syncfs(fs.sfd)" in inspect.getsource(D._sync_one))
check("syncfs thread: stores written out before the diary (fold-open line)", before(D._sync_loop, "_sync_one(fs)", "jsync_now()"))
fm = inspect.getsource(D.fold_move)
check("fold_move: the fold-open line's write-out stays off the events thread",
      "jsync_later()" in fm and "os.fsync(" not in fm and "packs_sync()" not in fm)
check("state_write: no bare fsync of the diary fd (expire may swap it)", "os.fsync(S.jfd)" not in inspect.getsource(D.state_write))

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
