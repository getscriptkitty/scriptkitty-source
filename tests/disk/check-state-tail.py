# What a start remembers never goes past the diary's own durable end, and a remembered picture made after the last
# record of it is not vouched for: its line says nv and a go-back names the file, on the Pi.
# Why: the power-cut gate on VM 116 (3 Dec): state.log kept name records whose diary lines were lost (R1 broke in 7
#   runs), and in fix-pw-14 / fix-pw2-4 picture-size files changed with no usable diary line came back with the new
#   bytes while the go-back ended 0.
# Real: daemon.load_state on real state.snap / state.log files in a temporary store, StateLog.flush writing a real
#   file (straight out, and held until JSYNC moves, as main runs it), pic_vouched on real stats, nv_why, the source of
#   state_write / _settle / adopt / gap_pass / open_diary and the go-back and preview (order and presence of the calls).
# Made up: the disk object (root, write_all), S (seq, fss, state_t), JSYNC's numbers.
# NOT shown: a real power cut (the VM gate does that), gap_pass writing the nv line on a real restart, a go-back's
#   reply rows and rc, the kernel's own order of writing the store out.
import inspect, marshal, os, struct, sys, tempfile, time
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
class FS: pass
fs0 = FS(); fs0.root = W
def write_all(fd, b):
    os.write(fd, b)
fs0.write_all = write_all
class St: pass
D.S = St(); D.S.fss = [fs0]; D.S.seq = 0; D.S.state_t = None

def rec(obj):
    d = marshal.dumps(obj)
    return struct.pack("<I", len(d)) + d

def store(snap_seq, chunks, sid="a.1", t=50.0):
    maps = {tag: {} for tag in D.STATE_MAPS}
    maps["names"][(b"T1", "old")] = b"T9"
    with open(os.path.join(W, "state.snap"), "wb") as f:
        f.write(marshal.dumps({"v": D.STATE_V, "id": sid, "seq": snap_seq, "t": t, "mnts": {0: "/data"}, "maps": maps}))
    with open(os.path.join(W, "state.log"), "wb") as f:
        f.write(rec([("id", sid)]))
        for c in chunks:
            f.write(rec(c))

A = [("@n", 9, 100.0), ("names", (b"T1", "a"), b"TA")]
B = [("@n", 12, 200.0), ("names", (b"T1", "b"), b"TB"), ("names", (b"T1", "old"))]
store(8, [A, B])
O = D.load_state(fs0, 10)
names = O and O["maps"]["names"]
check("chunk past the diary's end (12 > 10) not applied (gate: R1 broke)",
      O is not None and (b"T1", "a") in names and (b"T1", "b") not in names and (b"T1", "old") in names, names)
check("cut said, last applied record's time kept", O and O["cut"] == 1 and O["at"] == 100.0 and O["applied"] == 1, O and (O["cut"], O["at"], O["applied"]))
O = D.load_state(fs0, 12)
check("diary has the line: both chunks applied", O and (b"T1", "b") in O["maps"]["names"] and (b"T1", "old") not in O["maps"]["names"]
      and O["at"] == 200.0 and O["cut"] == 0, O and O["maps"]["names"])
O = D.load_state(fs0)
check("no diary end given: everything applied as before", O and O["applied"] == 3, O and O["applied"])
O = D.load_state(fs0, 9)
check("chunk exactly at the diary's end applied", O and (b"T1", "a") in O["maps"]["names"] and O["cut"] == 1)
store(11, [A])
check("write-down past the diary's end (11 > 10): not trusted at all", D.load_state(fs0, 10) is None)
check("write-down at the diary's end: trusted", D.load_state(fs0, 11) is not None)
store(8, [[("names", (b"T1", "a"), b"TA")]])
O = D.load_state(fs0, 10)
check("a log from before the times (no @n): applied, nothing said of pictures (at None)",
      O and (b"T1", "a") in O["maps"]["names"] and O["at"] is None, O and O["at"])
store(8, [])
O = D.load_state(fs0, 10)
check("no change after the write-down: its own time stands", O and O["at"] == 50.0, O and O["at"])

def chunks_of(path):
    out = []
    with open(path, "rb") as f:
        b = f.read()
    i = 0
    while i + 4 <= len(b):
        n = struct.unpack("<I", b[i:i + 4])[0]
        out.append(marshal.loads(b[i + 4:i + 4 + n]))
        i += 4 + n
    return out

# StateLog.flush, every diary line already on the disk: the marker first, with the newest line and the time
lf = os.path.join(W, "flushed.log")
L = D.StateLog(); L.fd = os.open(lf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
D.S.seq = 4242
D.JSYNC[0], D.JSYNC[1] = 4242, 4242
L.buf.append(("names", (b"T1", "x"), b"TX"))
t0 = time.time()
L.flush()
c = chunks_of(lf)[0]
check("flush: chunk opens with @n, the diary number and the time", c[0][0] == "@n" and c[0][1] == 4242 and abs(c[0][2] - t0) < 5
      and c[1] == ("names", (b"T1", "x"), b"TX"), c)
maps = {"names": {}}
for r in c:
    m = maps.get(r[0])
    if m is not None:
        m[r[1]] = r[2]
check("an older reader passes the marker over (no map named @n)", maps["names"] == {(b"T1", "x"): b"TX"}, maps)

# Held for a line not yet on the disk (JSYNC, main's diary-before-maps): the marker names the line each record is
# covered by, not S.seq at the flush that wrote it, and the time it was taken from buf.
os.ftruncate(L.fd, 0); os.lseek(L.fd, 0, 0)
D.S.seq = 5000; D.JSYNC[0], D.JSYNC[1] = 5000, 4999
L.buf.append(("names", (b"T1", "y"), b"TY"))
th = time.time()
L.flush()
check("held: nothing written while its line is not on the disk", chunks_of(lf) == [] and (("names", (b"T1", "y")) in L.held), chunks_of(lf))
time.sleep(0.3)
D.S.seq = 5007; D.JSYNC[0] = 5007                     # more lines written since, not yet on the disk
D.JSYNC[1] = 5003                                     # line 5000 is now
L.flush(held_only=True)
cs = chunks_of(lf)
c = cs[0] if cs else None
check("held, come due: marker names its own line (5000), not S.seq (5007)", c and c[0][0] == "@n" and c[0][1] == 5000
      and c[1] == ("names", (b"T1", "y"), b"TY"), c)
check("held, come due: marker time is when it was held, not the write's", c and abs(c[0][2] - th) < 0.2, c and (c[0][2], th))
os.close(L.fd)
D.JSYNC[0], D.JSYNC[1] = 0, 0

# pic_vouched
p = os.path.join(W, "pic"); open(p, "wb").write(b"x" * 10)
st = os.stat(p)
D.S.state_t = None
check("no times in the log: every picture vouched (as before)", D.pic_vouched(st))
D.S.state_t = st.st_ctime - 60
check("picture made after the last record (fix-pw-14 shape): not vouched", not D.pic_vouched(st))
D.S.state_t = st.st_ctime + 1
check("picture made before the last record: vouched", D.pic_vouched(st))
check("nv line: named with its words", D.nv_why({"nv": 1}) == D.NOVOUCH_WHY and "cannot vouch" in D.NOVOUCH_WHY)
check("line without nv: nothing said", D.nv_why({}) is None)

def before(fn, a, b):
    s = inspect.getsource(fn)
    return a in s and b in s and s.index(a) < s.index(b)
check("state_write: the diary written out (jsync_now) and the held changes flushed before the write-down is put in place",
      before(D.state_write, "jsync_now()", "SLOG.flush(held_only=True)")
      and before(D.state_write, "SLOG.flush(held_only=True)", "os.rename(\"state.tmp\", \"state.snap\""))
check("open_diary: the state is loaded up to the diary's end", "load_state(fs, S.dlast)" in inspect.getsource(D.open_diary)
      and before(D.open_diary, "S.dlast, S.dlast_t = S.seq", "load_state(fs, S.dlast)"))
check("open_diary: the last applied record's time kept for pic_vouched", "S.state_t = O.get(\"at\")" in inspect.getsource(D.open_diary))
check("adopt: the picture checked, not trusted as unchanged", "pic_vouched(" in inspect.getsource(D.adopt)
      and "hk in S.novouch" in inspect.getsource(D.adopt))
check("gap_pass: a gone file's picture checked, marks cleared after", "pic_vouched(" in inspect.getsource(D.gap_pass)
      and "S.novouch.clear()" in inspect.getsource(D.gap_pass))
check("_settle: a picture not vouched for is never 'not changed'", before(D._settle, "hk not in S.novouch", "files_equal("))
check("_settle: its change line says nv", "kw[\"nv\"] = 1" in inspect.getsource(D._settle))
check("name_gone: a delete line from such a picture says nv", "nv=1 if hk in S.novouch else None" in inspect.getsource(D.name_gone))
for f in (D.Undoer.change, D.Undoer.delete, D.DryUndoer.change, D.DryUndoer.delete):
    check("%s: an nv line is named, before anything is written or read" % f.__qualname__, "or nv_why(e)" in inspect.getsource(f))

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
