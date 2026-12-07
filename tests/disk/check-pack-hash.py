# A pack record carries a check of its bytes, and a go-back or a preview names a file whose kept copy lies inside its
# pack but holds other bytes (kept_vouch, pack_bytes_why), on the Pi.  And packs_sync gives no fdatasync to a disk
# whose records are already known written out (packs_written).
# Why: the vouch gate on VM 116 (3 Dec, fix-pw2-1 chg.txt): line 446117's record P498972.75599.3000 lay inside its pack
#   (164550 bytes) and all 3000 bytes read as zeros: the pack's length reached the disk and that stretch did not, no
#   .cut, so the length tests had nothing to see.  And 1 MiB opens were slower while dd wrote (p95 +30 to +46 %).
# Real: daemon.FS.pack_put / pack_get / pack_end on real pack files in a temporary store, daemon.pack_rec, pack_hash,
#   pack_bytes_why, kept_vouch, pack_v_note, packs_sync, packs_written, the source of expire / flush_loop / _sync_loop.
# Made up: the disk object around those methods (no mount, no cover), S (fss, stats).
# NOT shown: a real power cut (the VM gate does that), a real go-back's reply rows and rc, the open latency itself (the
#   gate's latloop measures it; this only shows the fdatasync is not made).
import collections, inspect, os, sys, tempfile, threading, time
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
    pack_cut_hit = D.FS.pack_cut_hit
    def squeeze(self):
        return False

s = os.path.join(tempfile.mkdtemp(), "store"); os.makedirs(os.path.join(s, "packs"))
fs = PFS(); fs.mnt = "/data"; fs.root = s; fs.sfd = os.open(s, os.O_RDONLY)
fs.pack_n, fs.pack_fd, fs.pack_off, fs.pack_old = None, None, 0, None
fs.pack_lock = threading.Lock(); fs.pack_cuts = {}; fs.pack_w = fs.pack_done = 0

body = os.urandom(3000)
r = fs.pack_put(body)
pk, off, ln, h = D.pack_rec(r)
check("a record written now carries a 16-letter check", h is not None and len(h) == 16 and ln == 3000, r)
check("the check is blake2b of the bytes written", h == D.pack_hash(body), (h, D.pack_hash(body)))
check("the record reads back as written", fs.pack_get(r) == body)
check("a whole record with its check: vouched", D.kept_vouch(fs, r, 3000) is None, D.kept_vouch(fs, r, 3000))
e = fs.pack_put(b"")
check("an empty record carries no check and is vouched", D.pack_rec(e)[3] is None and D.kept_vouch(fs, e, 0) is None, e)
check("pack_put counts the records it appended (not the empty one)", fs.pack_w == 1, fs.pack_w)

# fix-pw2-1's shape: the record lies inside the pack, its stretch reads as zeros
p = os.path.join(s, "packs", "%s.pack" % pk)
fd = os.open(p, os.O_WRONLY); os.pwrite(fd, b"\0" * ln, off); os.close(fd)
w = D.kept_vouch(fs, r, 3000)
check("record inside its pack whose bytes read as zeros: named, said as zeros", w and "they read as zeros" in w, w)
check("the length tests alone saw nothing there (inside the pack, no cut)", off + ln <= fs.pack_end(pk))
fd = os.open(p, os.O_WRONLY); os.pwrite(fd, b"x" + body[1:], off); os.close(fd)
w = D.kept_vouch(fs, r, 3000)
check("record inside its pack with one byte changed: named", w and "not the ones that were kept" in w, w)
legacy = "P%s.%d.%d" % (pk, off, ln)
check("CONTROL: the same wrong bytes under a record without a check: vouched (the check can fail)",
      D.kept_vouch(fs, legacy, 3000) is None)
fd = os.open(p, os.O_WRONLY); os.pwrite(fd, b"\0" * ln, off); os.close(fd)
w = D.kept_vouch(fs, legacy, 3000)
check("a record from before checks whose bytes read as zeros: named", w and "read as zeros" in w, w)

# what counts as a record
check("pack_rec: 3 parts", D.pack_rec("P7.10.5") == ("7", 10, 5, None))
check("pack_rec: 4 parts", D.pack_rec("P7.10.5.ab") == ("7", 10, 5, "ab"))
for junk in ("Pjunk", "P1.2", "P1.2.3.4.5", "P1.x.3"):
    try:
        D.pack_rec(junk); raised = False
    except ValueError:
        raised = True
    check("pack_rec refuses %r" % junk, raised)
check("kept_vouch: a record that cannot be read is named", D.kept_vouch(fs, "P1.2.3.4.5", 3) is not None)
D.PACK_V.clear()
D.pack_v_note("/m", "P7.0.9.0123456789abcdef"); D.pack_v_note("/m", "P7.5.1")
check("pack_v_note: a record with a check counts its end", D.PACK_V == {("/m", 7): 9}, D.PACK_V)
D.PACK_V.clear()

# packs_sync: nothing appended since the last write-out, no fdatasync
class St: pass
D.S = St(); D.S.fss = [fs]; D.S.stats = collections.Counter()
fs.pack_put(b"y" * 100)
D.packs_sync()
check("packs_sync: a disk with a new record gets its fdatasync", D.S.stats["pack_syncs"] == 1 and fs.pack_done == fs.pack_w,
      dict(D.S.stats))
D.packs_sync()
check("packs_sync: run again with nothing new, no fdatasync", D.S.stats["pack_syncs"] == 1 and D.S.stats["pack_sync_skipped"] == 1,
      dict(D.S.stats))
fs.pack_put(b"z" * 100)
w0 = fs.pack_w
os.fsync(fs.pack_fd)                       # stands in for the syncfs
D.packs_written(fs, w0)
D.packs_sync()
check("packs_sync: records written out by a syncfs begun after them: no fdatasync", D.S.stats["pack_syncs"] == 1, dict(D.S.stats))
D.packs_written(fs, w0 - 1)
check("packs_written never moves back", fs.pack_done == w0, fs.pack_done)
fs.pack_put(b"q" * 100)
D.packs_sync()
check("packs_sync: a record appended after that: written out again", D.S.stats["pack_syncs"] == 2, dict(D.S.stats))

n = 20000
t = time.perf_counter()
for _ in range(n):
    D.pack_hash(body)
print("info  pack_hash of a 3000-byte record: %.1f us" % ((time.perf_counter() - t) / n * 1e6))
t = time.perf_counter()
for _ in range(2000):
    D.kept_vouch(fs, r, 3000)
print("info  kept_vouch of a 3000-byte record (stat, read, check): %.1f us" % ((time.perf_counter() - t) / 2000 * 1e6))

# order (source)
mod = inspect.getsource(D)
check("expire: a record whose bytes fail their check is not carried forward", "if pack_bytes_why(data, h) is not None:" in mod)
fl = inspect.getsource(D.flush_loop)
check("flush_loop: the records counted before the syncfs, marked written after it, before diary_flush",
      fl.index("getattr(fs, \"pack_w\", 0)") < fl.index("X.syncfs(fs.sfd)") < fl.index("packs_written(fs, w)") < fl.index("diary_flush()"))
sl = inspect.getsource(D._sync_loop)
check("syncfs thread: the same, before the fold-open line's jsync_now (the syncfs is _sync_one's)",
      "X.syncfs(fs.sfd)" in inspect.getsource(D._sync_one)
      and sl.index("w = getattr(fs, \"pack_w\", 0)") < sl.index("_sync_one(fs)") < sl.index("packs_written(fs, w)") < sl.index("jsync_now()"))

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
