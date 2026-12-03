# The alive file (how far the last run certainly got) never leads the diary, and a file changed while ScriptKitty was
# not running, with nothing of its old content held, gets a change line with no before, on the Pi.
# Why: the pcbase control on main 659ca46 (3 Dec), wrong files of the B shape.  The next start counts changes from
#   max(alive, last diary line); alive was written before the diary's write-out, and every second by timer_loop, so
#   after a power cut it could lead the diary and files changed in between were taken for unchanged.  Reading adopt()
#   for that showed a file held by nothing was pictured as it is now, with no line, after a change while off.
# Real: daemon.flush_loop (three turns of its loop), daemon.adopt, daemon.gap_nobefore_lines; the source of
#   timer_loop, stop_clean and gap_pass (what they call, and in what order).
# Made up: the diary write-out and journal() (stand-ins that record), the sleep, the remembered state, the file's stat.
# NOT shown: a real power cut (the VM gate does that), a real start over a real diary, the "off" mark (journal's clamp).
import collections, inspect, os, sys, tempfile, types
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import daemon as D

# D.S is made at the daemon's start and is None on import: this row builds its own, as the other disk rows do, with
# only what flush_loop, adopt and gap_nobefore_lines read.
class St: pass
D.S = St()
D.S.fss, D.S.watching, D.S.alive_fd, D.S.idle_at, D.S.seq = [], False, -1, None, 0
D.S.stats = collections.Counter(); D.S.gap_nobefore = []; D.S.files = {}

ok = bad = 0
def check(name, cond, got=None):
    global ok, bad
    if cond:
        ok += 1; print("ok   ", name)
    else:
        bad += 1; print("FAIL ", name, got)

class Stop(BaseException):
    pass

def alive_now(p):
    with open(p) as f:
        return f.read().strip()

# ---- flush_loop: the alive file is written after the write-out, with the moment read before it
p = os.path.join(tempfile.mkdtemp(), "alive")
fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
seen, turns = [], [0]

def flush_stand_in():
    seen.append(alive_now(p))
    if len(seen) == 1:
        D.S.idle_at = 105.0                    # an event read while the first write-out ran: its line is not in it
        D.S.seq += 1

def sleep(_s):
    turns[0] += 1
    if turns[0] == 2:
        seen.append(("after the first", alive_now(p)))
    if turns[0] == 4:
        raise Stop()

saved = (D.time, D.diary_flush, D.S.fss, D.S.watching, D.S.alive_fd, D.S.idle_at, D.S.seq)
D.time = types.SimpleNamespace(sleep=sleep, time=saved[0].time, monotonic=saved[0].monotonic)
D.diary_flush = flush_stand_in
D.S.fss, D.S.watching, D.S.alive_fd, D.S.idle_at, D.S.seq = [], True, fd, 100.0, 1
try:
    D.flush_loop()
except Stop:
    pass
finally:
    D.time, D.diary_flush = saved[0], saved[1]
    D.S.fss, D.S.watching, D.S.alive_fd, D.S.idle_at, D.S.seq = saved[2:]
check("while the first write-out runs the alive file does not yet hold the moment it covers", seen[0] == "", seen)
check("after it, alive holds the moment read before it (100), not the one an event moved it to meanwhile (105)",
      seen[1] == ("after the first", "100.000"), seen)
check("while the second write-out runs alive still says 100: it never led the diary", seen[2] == "100.000", seen)
check("a quiet turn with nothing new written down moves it on to 105", alive_now(p) == "105.000", alive_now(p))
check("timer_loop no longer writes the alive file", "alive_fd" not in inspect.getsource(D.timer_loop))
sc = inspect.getsource(D.stop_clean)
check("stop_clean makes the diary durable before it writes the alive file",
      0 <= sc.find("os.fsync(S.jfd)") < sc.find("os.pwrite(S.alive_fd"), sc)

# ---- adopt: known last run, held by nothing, changed after the cut
hk = b"a" + bytes(range(1, 9))
def st(ct):
    return types.SimpleNamespace(st_size=5, st_mtime_ns=int(ct * 1e9), st_ctime_ns=int(ct * 1e9), st_ctime=ct,
                                 st_uid=1000)
old = {"small": {}, "shadow": {}, "tsig": {}, "packs": set(), "wopen": set(), "files": {hk: (0o100644, 0, 0)}}
fs = types.SimpleNamespace(mnt="/data", tag=b"a", cow=False)
D.S.gap_nobefore = []
r = D.adopt(fs, old, hk, st(1000.0), "/data/f", 990.0)
check("held by nothing: adopt carries nothing over (the first look pictures it)", r is False, r)
check("changed after the cut: it is noted for a line with no before", len(D.S.gap_nobefore) == 1, D.S.gap_nobefore)
D.adopt(fs, old, hk, st(980.0), "/data/f", 990.0)
check("changed before the cut: not noted", len(D.S.gap_nobefore) == 1, D.S.gap_nobefore)
D.adopt(fs, old, b"a" + bytes(8), st(1000.0), "/data/g", 990.0)
check("not known last run (new: the create line covers it): not noted", len(D.S.gap_nobefore) == 1)
D.adopt(fs, old, hk, st(1000.0), "/data/f", None)
check("no stop to count from (first start): not noted", len(D.S.gap_nobefore) == 1)

lines, saved_j = [], D.journal
D.journal = lambda op, path, who=None, t=None, **kw: lines.append((op, path, t, kw))
had = hk in D.S.files
D.S.files[hk] = (0o100644, 0, 0)
try:
    n = D.gap_nobefore_lines()
finally:
    D.journal = saved_j
    if not had:
        D.S.files.pop(hk, None)
check("gap_nobefore_lines writes one change line", n == 1 and len(lines) == 1, lines)
e = lines[0] if lines else ("", "", 0, {})
check("the line has no before, names the file and is stamped with its change time",
      e[0] == "change" and e[1] == "/data/f" and e[3].get("before") is None and e[3].get("h") == hk[1:].hex()
      and e[2] == 1000.0, e)
check("gap_pass writes those lines", "gap_nobefore_lines()" in inspect.getsource(D.gap_pass))
D.S.gap_nobefore = []

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
