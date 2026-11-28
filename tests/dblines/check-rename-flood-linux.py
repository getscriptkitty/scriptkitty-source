#!/usr/bin/env python3
"""Linux engine: a rename flood no longer takes the service's memory, and then the machine, down (red-team finding 7,
VM 115, 26 Nov: one ordinary user exchanged two of their own file names 17.6 million times in 60 s; every move read
became a "rename" and a "replaced" line, the diary grew to 118 MB, and sk status, a go-back and the start each loaded
the whole diary as a list: 1.4 GB on a 2 GB machine).

f1  every move still happens and the maps follow it, but a file moved again and again writes a bounded number of lines
f2  ...and ONE gap line (kind "fold") per folder says how many moves in which stretch were not written one by one
f3  sk status lists that stretch (less_detail), the folder named only to a caller who could list it
f3b ...and the sk command prints it (the 26 Nov VM run found the first version of this section crashing sk status)
f4  a go-back over that stretch names the folder in not_restored instead of claiming its names are back
f5  a move onto a name that was another file's LAST name is still written in full (a loss is never folded)
f6  sk status goes through the diary, never holds it whole: its memory does not grow with the diary
f7  a bookmark / go-back reads only the events already waiting, so it does not wait for the flood to stop
f8  `sk back T --only <folder>` works when a restart gap line is in the stretch (finding 10: crashed on its time "to")
f9  the 5-minute job (expire) goes through the diary too, keeps every newer line byte for byte, writes on after it

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (on_rename, fold_close, journal, request "status", handle_ctl
"undo", kept_view, drain), on the harness of tests/dblines/check-back-vm-held-linux.py (a temp folder as the disk).
The exchanges are real renameat2(RENAME_EXCHANGE) calls on real files.  STAND-IN: the kernel's events are the
on_rename calls this test makes, two per exchange (what fanotify reports for an exchange); open_by_handle_at is a path
table (WHERE); the event queue in f7 is a counter that never empties (a flood that does not stop).
CONTROL: the same checks on main 19faca6 (SK_RT_TREE=<a 19faca6 tree>) fail f1, f2, f3, f3b, f4, f6, f7, f8 and f9.
"""
import ctypes, json, os, sys, tempfile, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="flood.")
import atexit, shutil
atexit.register(shutil.rmtree, W, True)   # 2026-11-28: 159 of these were left in /tmp (85% full)
os.chmod(W, 0o755)                         # so the made-up user can pass through to the folders a user could list
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"          # where the real read_journal looks: nothing in this test replaces it
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
    packs = {}
    skip = set()

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_put(self, data):
        pid = "P0.%d.%d" % (len(self.packs), len(data))
        self.packs[pid] = bytes(data)
        return pid

    def pack_get(self, pid):
        return self.packs[pid]

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.all_fs = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
S = daemon.S
S.rules = [("/", (True, None))]


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


REAL_DRAIN = daemon.drain
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: None
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
OTHER = (UID + 4242, [GID + 4242])
WHERE = {}                                   # STAND-IN for open_by_handle_at: file id -> its path now


def opath_stand_in(fs, hk):
    p = WHERE.get(hk)
    if p is None:
        return None
    try:
        return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None


daemon.opath = opath_stand_in
libc = ctypes.CDLL(None, use_errno=True)
AT_FDCWD, RENAME_EXCHANGE = -100, 2


def exchange(a, b):
    if libc.renameat2(AT_FDCWD, a.encode(), AT_FDCWD, b.encode(), RENAME_EXCHANGE) != 0:
        raise OSError(ctypes.get_errno(), "renameat2")


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


# -- the folder and its files, known as after the service's scan
F = H + "/flood"
os.makedirs(F)
os.chmod(H, 0o755)
os.chmod(F, 0o755)
for n in ("a.txt", "b.txt", "c.txt", "keep.txt"):
    wr(F + "/" + n, n.encode() * 100)
S.started = time.time() - 1000
for p in (H, F):
    D = hk_of(p)
    S.dirs[D] = [None if p == H else hk_of(H), H if p == H else "flood", True, os.stat(p).st_mtime_ns]
    WHERE[D] = p
D = hk_of(F)
HK = {}
for n in ("a.txt", "b.txt", "c.txt", "keep.txt"):
    h = HK[n] = hk_of(F + "/" + n)
    WHERE[h] = F + "/" + n
    S.files[h] = daemon.meta_of(os.lstat(F + "/" + n))
    S.names[(D, n)] = h
T0 = time.time() - 0.5
time.sleep(0.6)
n0 = len(read_j())

# -- the flood: 3000 real exchanges of a.txt and b.txt, each read as the two moves fanotify reports
N = 3000
cur = {"a.txt": HK["a.txt"], "b.txt": HK["b.txt"]}
t_flood0 = time.time()
for i in range(N):
    exchange(F + "/a.txt", F + "/b.txt")
    ha, hb = cur["a.txt"], cur["b.txt"]          # before: ha at a.txt, hb at b.txt; now swapped
    cur["a.txt"], cur["b.txt"] = hb, ha
    WHERE[ha], WHERE[hb] = F + "/b.txt", F + "/a.txt"
    daemon.on_rename(FS, (D, "a.txt"), (D, "b.txt"), ha, None)
    daemon.on_rename(FS, (D, "b.txt"), (D, "a.txt"), hb, None)
t_flood1 = time.time()
ok_maps = S.names.get((D, "a.txt")) == hk_of(F + "/a.txt") and S.names.get((D, "b.txt")) == hk_of(F + "/b.txt")
lines = len(read_j()) - n0
check("f1_bounded: %d exchanges all happened, the maps follow them, and the diary got at most 200 lines for them" % N,
      ok_maps and lines <= 200, "maps right %s, %d lines" % (ok_maps, lines))

# -- quiet: the fold closes on its own after CHURN_S without a move
fc = getattr(daemon, "fold_close", None)
time.sleep(float(getattr(daemon, "CHURN_S", 1.0)) + 0.1)
if fc:
    fc()
gaps = [e for e in read_j() if e["op"] == "gap" and e.get("kind") == "fold"]
g = gaps[-1] if gaps else {}
check("f2_gap_line: one gap line for the folder says how many moves were not written one by one, and when",
      len(gaps) == 1 and g.get("path") == F and (g.get("count") or 0) >= 2 * N - 200
      and t_flood0 - 0.01 <= (g.get("frm") or 0) <= (g.get("to") or 0) <= t_flood1 + 0.01 and not g.get("exact"),
      "%s" % gaps)

st = daemon.request({"cmd": "status"}, UID, [GID])
ld = st.get("less_detail") or []
st_o = daemon.request({"cmd": "status"}, OTHER[0], OTHER[1])
ld_o = st_o.get("less_detail") or []
os.chmod(F, 0o700)                           # now the other user cannot list it
st_h = daemon.request({"cmd": "status"}, OTHER[0], OTHER[1])
os.chmod(F, 0o755)
ld_h = st_h.get("less_detail") or []
check("f3_status: sk status lists the stretch, naming the folder only to a caller who can list it",
      len(ld) == 1 and ld[0].get("path") == F and ld[0].get("count") == g.get("count")
      and len(ld_o) == 1 and ld_o[0].get("path") == F and len(ld_h) == 1 and ld_h[0].get("path") is None,
      "owner %s; other %s; other, folder closed %s" % (ld, ld_o, ld_h))

# -- f3b: what sk status prints for that reply (the CLI, not only the service's answer)
import contextlib, io, types
import cli
cli.ask = lambda ctx, req, timeout=600.0: dict(st)
cli.recent_change = lambda ctx: False
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        code3 = cli.cmd_status(cli.Ctx(False), types.SimpleNamespace())
    out3 = buf.getvalue()
except Exception as e:
    code3, out3 = None, buf.getvalue() + "\n" + repr(e)
check("f3b_status_prints: sk status prints the stretch with the folder and the count, and exits 0",
      code3 == 0 and "did not write every move down" in out3 and F in out3 and "{:,}".format(g.get("count") or 0) in out3,
      "exit %s; %s" % (code3, out3[-400:].replace("\n", " | ")))

# -- f5 first (it changes the folder): a new burst, then the churning file moved onto c.txt, which had only that name
for i in range(40):
    exchange(F + "/a.txt", F + "/b.txt")
    ha, hb = cur["a.txt"], cur["b.txt"]
    cur["a.txt"], cur["b.txt"] = hb, ha
    WHERE[ha], WHERE[hb] = F + "/b.txt", F + "/a.txt"
    daemon.on_rename(FS, (D, "a.txt"), (D, "b.txt"), ha, None)
    daemon.on_rename(FS, (D, "b.txt"), (D, "a.txt"), hb, None)
ha = cur["a.txt"]
hc = HK["c.txt"]
os.rename(F + "/a.txt", F + "/c.txt")
WHERE[ha] = F + "/c.txt"
WHERE.pop(hc, None)                          # c.txt's file is gone: no handle opens any more
m5 = len(read_j())
daemon.on_rename(FS, (D, "a.txt"), (D, "c.txt"), ha, None)
new5 = read_j()[m5:]
check("f5_loss_in_full: a move onto another file's last name is written in full (the lost file and the move)",
      any(e["op"] == "delete" and e.get("path") == F + "/c.txt" for e in new5)
      and any(e["op"] == "rename" and e.get("to") == F + "/c.txt" for e in new5), "%s" % [e["op"] for e in new5])
if fc:
    fc(force=True)

# -- f4: a go-back to before the flood
rep = daemon.handle_ctl("undo", ({"cmd": "back", "t": T0}, CRED))
nr = rep.get("not_restored") or []
said = [x for x in nr if x.get("path") == F and "faster than" in (x.get("why") or "")]
check("f4_goback_says: a go-back over the stretch names the folder: its names were left as they are now",
      bool(said), "not_restored %s; say %s" % (nr, (rep.get("say") or "")[:200]))

# -- f8: a restart gap line in the stretch, then a go-back narrowed to the folder
daemon.journal("gap", None, None, frm=time.time() - 2, to=time.time() - 1, exact=True)
try:
    rep8 = daemon.handle_ctl("undo", ({"cmd": "back", "t": T0, "only": F}, CRED))
    ok8 = "seconds" in rep8 and "did not work" not in (rep8.get("say") or "")   # an answer, not the crash
    why8 = json.dumps({k: v for k, v in rep8.items() if k != "not_restored"})[:300]
except Exception as e:
    ok8, why8 = False, repr(e)
check("f8_only_after_restart: `sk back T --only <folder>` answers when a restart gap line is in the stretch", ok8, why8)

# -- f6: memory of sk status over a big diary
big = []
t6 = time.time() - 300
for i in range(40000):
    big.append(json.dumps({"n": 100000 + i, "op": "change", "t": t6 + i * 0.001, "path": F + "/keep.txt", "fs": MNT,
                           "h": "00" * 8, "before": "P0.%d.10" % (i % 50), "bs": 10 + (i % 97), "uid": UID, "pad": "x" * 200}))
with open(JPATH, "ab") as f:
    f.write(("\n".join(big) + "\n").encode())
del big
tracemalloc.start()
daemon.kept_view(CRED)
peak = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
size = os.path.getsize(JPATH)
check("f6_status_streams: sk status over a %.1f MB diary needs under 3 MB, not a list of the whole diary" % (size / 1e6),
      peak < 3e6, "peak %.1f MB" % (peak / 1e6))

# -- f7: a bookmark while the events never stop
reads, Q = [0], [1 << 20]
daemon.NOTIFY_FD, daemon.MOD_FD = 99, -1
real_q, real_pump = X.queued_bytes, daemon.pump
X.queued_bytes = lambda fd: Q[0]


def flood_pump(*a, **k):
    reads[0] += 1
    S.read_total += 4096                         # read a buffer; the flooder puts as much back at once
    if reads[0] > 2000:
        raise RuntimeError("still reading")
    return 1


daemon.pump = flood_pump
try:
    try:
        REAL_DRAIN(bounded=True)
        ok7, why7 = reads[0] <= (Q[0] // 4096) + 2, "%d reads for %d bytes waiting at the start" % (reads[0], Q[0])
    except TypeError:
        try:                                     # no bounded read: the plain one, as a bookmark asks it there
            REAL_DRAIN()
            ok7, why7 = reads[0] <= (Q[0] // 4096) + 2, "%d reads" % reads[0]
        except RuntimeError:
            ok7, why7 = False, "still reading after 2000 buffers: it waits for the flood to stop"
    except RuntimeError:
        ok7, why7 = False, "still reading after 2000 buffers: it waits for the flood to stop"
finally:
    X.queued_bytes, daemon.pump = real_q, real_pump
check("f7_no_wait_for_flood: a bookmark reads only the events already waiting when it was asked for", ok7, why7)

# -- f9: the 5-minute job lets old lines go by going through the diary, and keeps every newer line byte for byte
drops = []
daemon.drop_obj = lambda fs, obj: drops.append(obj)
daemon.fs_by_mnt = lambda mnt: FS
cut = t6 + 20.0                                  # the first 20000 of f6's lines are older
with open(JPATH, "rb") as f:
    before_ = f.read().splitlines(keepends=True)
want = [ln for ln in before_ if json.loads(ln)["t"] >= cut]
tracemalloc.start()
r9 = daemon.expire(cut)
peak9 = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
daemon.journal("mark", None, None, id=999)         # the service writes on after it: to the new diary
with open(JPATH, "rb") as f:
    after_ = f.read().splitlines(keepends=True)
check("f9_expire_streams: old lines go, every newer line is kept byte for byte, the next line lands after them, and "
      "its memory does not grow with the diary",
      r9.get("dropped") == len(before_) - len(want) and after_[:-1] == want and json.loads(after_[-1])["op"] == "mark"
      and peak9 < 3e6, "dropped %s of %d, kept %d (want %d), last %s, peak %.1f MB"
      % (r9.get("dropped"), len(before_), len(after_) - 1, len(want), after_[-1][:60], peak9 / 1e6))

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
