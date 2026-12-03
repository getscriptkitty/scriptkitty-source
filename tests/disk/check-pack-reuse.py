# After a power cut took a pack's tail, a new record is never written over bytes an old diary line still names, and a
# go-back names the lost record instead of vouching for the new bytes (FS._pack_reopen, packs/<hour>.cut), on the Pi.
# Why: the pcbase control on main 659ca46 (3 Dec) found wrong files of the A-reused shape: the pack ended short after
# the cut, the restart in the same hour appended new records at its end, so the surviving line's record lay inside the
# file again and kept_vouch, which only compares ends, vouched for another file's bytes.
# Real: daemon.FS.pack_put / _pack_reopen / _cut_write / _load_cuts / pack_cut_hit / pack_get / pack_end on real pack
#   files in a temporary store, daemon.kept_vouch, daemon.pack_v_note, daemon.pack_v_state, the source of open_diary
#   and expire's pack step (order of the calls in them).
# Made up: the disk object around those methods (no mount, no cover), the remembered state dict, the diary's values.
# NOT shown: a real power cut (the VM gate does that), a real start over a real diary, a pack cut in an hour other than
#   the one the restart writes to (no new record ever lands there).
import inspect, os, sys, tempfile, threading, time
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

class PFS:
    write_all = D.FS.write_all
    pack_put = D.FS.pack_put
    pack_get = D.FS.pack_get
    pack_end = D.FS.pack_end
    _load_cuts = D.FS._load_cuts
    _pack_reopen = D.FS._pack_reopen
    _cut_write = D.FS._cut_write
    pack_cut_hit = D.FS.pack_cut_hit
    def squeeze(self):
        return False

def store():
    s = os.path.join(tempfile.mkdtemp(), "store"); os.makedirs(os.path.join(s, "packs"))
    return s

def disk(s):
    fs = PFS(); fs.mnt = "/data"; fs.root = s; fs.sfd = os.open(s, os.O_RDONLY)
    fs.pack_n, fs.pack_fd, fs.pack_off, fs.pack_old = None, None, 0, None
    fs.pack_lock = threading.Lock(); fs.pack_cuts = fs._load_cuts()
    return fs

def run(fix):
    """The last run kept A at 0..100 and B at 100..200 in this hour's pack; the power cut left only A on the disk.  The
    restart's first new record, C, is 100 bytes.  -> (store, A, B, C)"""
    n = int(time.time()) // 3600
    s = store()
    with open(os.path.join(s, "packs", "%d.pack" % n), "wb") as f:
        f.write(b"A" * 100)
    a, b = "P%d.0.100" % n, "P%d.100.100" % n
    D.PACK_V.clear()
    if fix:
        D.pack_v_note("/data", [a, "x", 3, ["y", b]])     # a change line's values (before= ..., lists, numbers)
    fs = disk(s)
    c = fs.pack_put(b"C" * 100)
    return s, fs, n, a, b, c

for tries in range(2):                                   # an hour turning mid-run moves the pack: run it again
    s, fs, n, A, B, C = run(True)
    if C.startswith("P%d." % n):
        break
off = int(C.split(".")[1])
check("new record after the cut starts past every record the diary names (200, not 100)", off == 200, C)
check("the pack was grown over the lost stretch, not written over it", fs.pack_end(n) == 300, fs.pack_end(n))
check("the new record reads back as written", fs.pack_get(C) == b"C" * 100)
w = D.kept_vouch(fs, B, 100)
check("the lost record B is named, with the stretch", w and "lost the stretch from byte 100 to byte 200" in w, w)
check("record A, wholly before the cut, still vouched", D.kept_vouch(fs, A, 100) is None, D.kept_vouch(fs, A, 100))
check("the new record C vouched", D.kept_vouch(fs, C, 100) is None, D.kept_vouch(fs, C, 100))
check("a record half inside the stretch is named", D.kept_vouch(fs, "P%d.150.100" % n, 100) is not None)
check("a record ending exactly where the stretch begins is vouched", D.kept_vouch(fs, "P%d.50.50" % n, 50) is None)
with open(os.path.join(s, "packs", "%d.cut" % n), "rb") as f:
    cut = f.read()
check("the stretch is written down in packs/<hour>.cut", cut == b"100 200\n", cut)
fs2 = disk(s)
w = D.kept_vouch(fs2, B, 100)
check("after another restart the stretch is read back and B is still named", w is not None, fs2.pack_cuts)
check("the start's note is used once: the next open of the pack does not grow it again", ("/data", n) not in D.PACK_V)

# control: with nothing noted from the diary (the code as it was), C lands on B's bytes and kept_vouch vouches for them
s0, fs0, n0, A0, B0, C0 = run(False)
check("CONTROL: without the diary's note the new record lands at 100, on B's place", C0.split(".")[1] == "100", C0)
check("CONTROL: and kept_vouch vouches for B though it now holds C's bytes (the check can fail)",
      D.kept_vouch(fs0, B0, 100) is None and fs0.pack_get(B0) == b"C" * 100)

# a diary that names nothing past the end: nothing grown, nothing written down
D.PACK_V.clear()
s3 = store(); n3 = int(time.time()) // 3600
with open(os.path.join(s3, "packs", "%d.pack" % n3), "wb") as f:
    f.write(b"A" * 100)
D.pack_v_note("/data", "P%d.0.100" % n3)
fs3 = disk(s3); C3 = fs3.pack_put(b"x" * 10)
check("a pack that kept every named record: appended at its end, no .cut file",
      C3.split(".")[1] == "100" and not os.path.exists(os.path.join(s3, "packs", "%d.cut" % n3)), C3)

# what counts as a pack record
D.PACK_V.clear()
D.pack_v_note("/m", ["Pictures/a.b.c", "P1.x.2", "P9.10", "Plan.2.3", None, {"before": "P7.0.9"}])
check("names that only look like records are passed over", D.PACK_V == {}, D.PACK_V)
D.pack_v_note("/m", "P7.0.9"); D.pack_v_note("/m", "P7.5.1"); D.pack_v_note("/n", "P7.0.50")
check("the furthest end per disk and hour is kept", D.PACK_V == {("/m", 7): 9, ("/n", 7): 50}, D.PACK_V)
D.PACK_V.clear()
D.pack_v_state({"mnts": {0: "/data", 1: "/b"}, "maps": {"small": {b"\x00ab": ("P7.0.300", 300, 0, 0),
                                                                    b"\x01cd": ("P7.10.5", 5, 0, 0)}}})
check("the remembered maps' small-file records count, under their own disk", D.PACK_V == {("/data", 7): 300, ("/b", 7): 15},
      D.PACK_V)
D.pack_v_state({"maps": None})
check("remembered maps of another shape: passed over, nothing raised", True)

# order (source): the diary is gone through and the state loaded before any pack is opened
src = inspect.getsource(D.open_diary)
check("open_diary: every diary line's records noted", "pack_v_note(e[\"fs\"]" in src)
check("open_diary: the remembered maps' records noted", "pack_v_state(O)" in src)
mod = inspect.getsource(D)
check("expire: a pack's .cut file goes with it", "os.unlink(\"packs/%d.cut\" % n, dir_fd=fs.sfd)" in mod)
check("expire: a lost record is not carried forward as whole", "fs.pack_cut_hit(pk, int(off), int(ln))" in mod)
check("FS: a pack opened in this run is checked before its first record", "self._pack_reopen(n)" in inspect.getsource(D.FS.pack_put))

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
