#!/usr/bin/env python3
"""Linux engine, rename flood fix (red-team finding 7), the two holes the 26 Nov gate found (the first rename-flood gate report
in the design notes):

R1  the fold record lived only in memory until the flood stopped.  A crash / kill -9 / power cut while a fold was open
    lost it, and a go-back into that stretch answered ok with nothing named.
    r1a  the diary says the stretch is open (a line naming the folder) before the flood ends
    r1b  the 5-minute job (expire) keeps that line while the fold is still open, even when it is older than the cutoff
    r1c  after the crash, the start (the real open_diary) closes it to that start, and a go-back into the stretch says
         ok false and names the folder (with an exact restart gap line, the case the gate measured as ok true)
    r1d  sk status lists that stretch, and the sk command prints it
    r1e  a second start does not write a second close
    r1f  the flood still writes a bounded number of lines (6001 exchanges)
R2  a folder at a path not kept, exchanged with a kept one 20+ times a second, kept its "not kept" flag while any fold
    was open, so deletes under it (at a kept path) were not kept.
    r2a  a delete in that folder, now at the kept path, while the fold is open, is written (through the real
         handle_event)
    r2b  ...and in a folder inside it (this one also passes on 32793a8 and on main: the plain, unfolded path already
         leaves subfolder flags "kept" after two folders are exchanged, a separate older defect, see the report)
    r2c  the other way round: a delete in the kept folder, now at the path not kept, is not written
    r2e  ...and in a folder inside the kept one, now under the path not kept, is not written
    r2d  after the folding stops, every flag is what the path says

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (on_rename, fold_move, fold_close, journal, expire, open_diary,
handle_event, name_gone, request "status", handle_ctl "undo"), skd/cli.py (cmd_status).  The exchanges are real
renameat2(RENAME_EXCHANGE) calls on real files, the deletes real unlinks.  STAND-IN: the kernel's events are the
on_rename / handle_event calls this test makes; open_by_handle_at is a path table (WHERE); the crash is dropping the
service's memory (a fresh State) with the name maps kept, as the state file + change log keep them; the restart gap
line is written as main() writes it when gap_pass found nothing to write (exact).
CONTROL: on branch rename-flood 32793a8 (SK_RT_TREE=<a 32793a8 tree>) r1a, r1b, r1c, r1d, r1e, r2a, r2c and r2e fail.
"""
import contextlib, ctypes, io, json, os, sys, tempfile, time, tracemalloc, types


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


S.idle_at = time.time() - 100000


def flood(n, A="a.txt", B="b.txt", Dd=None, base=None):
    Dd = Dd or D
    base = base or F
    for i in range(n):
        pa, pb = base + "/" + A, base + "/" + B
        ha, hb = daemon.S.names.get((Dd, A)), daemon.S.names.get((Dd, B))
        exchange(pa, pb)
        WHERE[ha], WHERE[hb] = pb, pa
        daemon.on_rename(FS, (Dd, A), (Dd, B), ha, None)
        daemon.on_rename(FS, (Dd, B), (Dd, A), hb, None)


# ================================================================ R1: a stop while a fold is open
n0 = len(read_j())
flood(3000)
t_mid = time.time()
time.sleep(0.01)
flood(3001)                                      # odd: at t_mid a.txt and b.txt held each other's contents
lines = read_j()[n0:]
openl = [e for e in lines if e["op"] == "gap" and e.get("path") == F and (e.get("frm") or 1e18) <= t_mid]
check("r1a_open_is_written: before the flood ends, the diary has a line saying the folder's stretch is open",
      bool(openl) and bool(S.folds), "%d lines, folds open %d, open lines %s" % (len(lines), len(S.folds), openl[:2]))
check("r1f_bounded: 6001 exchanges still wrote at most 200 lines", len(lines) <= 200, "%d lines" % len(lines))

drops = []
daemon.drop_obj = lambda fs, obj: drops.append(obj)
daemon.fs_by_mnt = lambda mnt: FS
daemon.expire(t_mid)                             # the 5-minute job, its cutoff inside the open stretch
still = [e for e in read_j() if e["op"] == "gap" and e.get("kind") != "fold" and e.get("path") == F]
check("r1b_expire_keeps_open: the 5-minute job keeps a still-open fold's line, older than its cutoff",
      bool(still) and all(e["t"] < t_mid for e in still), "%s" % still[:2])

# -- the crash: every bit of the service's memory is gone except the name maps (state file + change log keep them:
#    the folded moves are in them, so the start finds nothing to write for them)
alive = time.time() - 0.05                       # the alive mark had got past t_mid: the queue emptied during the flood
keep = {k: getattr(S, k) for k in ("dirs", "names", "files")}
os.close(S.jfd)
S2 = daemon.State()
S2.fss, S2.all_fs, S2.by_dev, S2.rules, S2.watching, S2.started = [FS], [FS], {FS.dev: FS}, S.rules, True, time.time()
S2.idle_at = alive
for k, v in keep.items():
    setattr(S2, k, v)
daemon.S = S = S2
try:
    daemon.open_diary(FS)                        # the real start's pass over the diary
    why_od = ""
except Exception as e:
    why_od = "open_diary: %r" % (e,)
S.gap_from = None
daemon.journal("gap", None, None, frm=round(alive, 2), to=round(time.time(), 2), exact=True, count=0, known=True)
rep = daemon.handle_ctl("undo", ({"cmd": "back", "t": t_mid, "dry": True}, CRED))
nr = rep.get("not_restored") or []
said = [x for x in nr if x.get("path") == F and "faster than" in (x.get("why") or "")]
check("r1c_goback_after_crash: a go-back into the stretch after the crash says ok false and names the folder",
      not why_od and rep.get("ok") is False and bool(said),
      "%s ok %s; named %s; not_restored %s" % (why_od, rep.get("ok"), said[:1], [x.get("path") for x in nr][:6]))

st = daemon.request({"cmd": "status"}, UID, [GID])
ld = [r for r in (st.get("less_detail") or []) if r.get("path") == F]
import cli
cli.ask = lambda ctx, req, timeout=600.0: dict(st)
cli.recent_change = lambda ctx: False
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        code = cli.cmd_status(cli.Ctx(False), types.SimpleNamespace())
    out = buf.getvalue()
except Exception as e:
    code, out = None, buf.getvalue() + "\n" + repr(e)
check("r1d_status_after_crash: sk status lists the stretch the stop cut short, and sk status prints it",
      bool(ld) and (ld[-1].get("from") or 1e18) <= t_mid and code == 0 and F in out and "stopped during it" in out,
      "rows %s; exit %s; %s" % (ld, code, out[-300:].replace("\n", " | ")))

nclose = len([e for e in read_j() if e["op"] == "gap" and e.get("kind") == "fold" and e.get("path") == F])
try:
    daemon.open_diary(FS)                        # another start
except Exception:
    pass
nclose2 = len([e for e in read_j() if e["op"] == "gap" and e.get("kind") == "fold" and e.get("path") == F])
check("r1e_one_close: a second start does not close the same stretch again", nclose2 == nclose and nclose >= 1,
      "fold lines for the folder %d then %d" % (nclose, nclose2))

# ================================================================ R2: a folder not kept swapped onto a kept path
S.rules = [(F + "/skipme", (False, None)), ("/", (True, None))]
S.pcache.clear()
hks = {}
for nm in ("skipme", "other"):
    p = F + "/" + nm
    os.makedirs(p + "/sub")
    for q in (p + "/x.txt", p + "/sub/y.txt"):
        wr(q, nm.encode() * 10)
    h = hks[nm] = hk_of(p)
    WHERE[h] = p
    S.dirs[h] = [D, nm, daemon.policy(p), os.stat(p).st_mtime_ns]
    S.names[(D, nm)] = h
    hs = hk_of(p + "/sub")
    WHERE[hs] = p + "/sub"
    S.dirs[hs] = [h, "sub", daemon.policy(p + "/sub"), os.stat(p + "/sub").st_mtime_ns]
    S.names[(h, "sub")] = hs
    for q, dd, n_ in ((p + "/x.txt", h, "x.txt"), (p + "/sub/y.txt", hs, "y.txt")):
        hq = hk_of(q)
        WHERE[hq] = q
        S.files[hq] = daemon.meta_of(os.lstat(q))
        S.names[(dd, n_)] = hq
S.pcache.clear()
time.sleep(1.1)
getattr(daemon, "fold_close", lambda: None)()                              # R1's folds are long quiet
flood(51, "skipme", "other")                     # odd: the folder not kept now sits at the kept name, and back
FSID = b"fsid0001"
S.by_fsid = {FSID: FS}
WHERE_NOW = {"skipme": F + "/other", "other": F + "/skipme"}   # where each folder is now


def delete_ev(folder, rel):
    """Unlink a file in `folder` (by its old name) at its path now, and hand the delete to the real handle_event."""
    base = WHERE_NOW[folder]
    q = base + "/" + rel
    dpath = os.path.dirname(q)
    dh = hk_of(dpath)
    fh = hk_of(q)
    os.unlink(q)
    WHERE.pop(fh, None)
    m = len(read_j())
    daemon.handle_event(X.FAN_DELETE, os.getpid(), [(X.INFO_DFID_NAME, FSID, dh[1:], os.path.basename(q)),
                                                   (X.INFO_FID, FSID, fh[1:], None)])
    return q, [e for e in read_j()[m:] if e["op"] == "delete" and e.get("path") == q]


open_now = len(S.folds)
q1, w1 = delete_ev("skipme", "x.txt")
check("r2a_kept_path_delete_kept: a delete in the folder not kept, now at the kept path, is written while the fold is open",
      bool(w1) and open_now >= 1, "folds open %d; %s: %s" % (open_now, q1, w1))
q2, w2 = delete_ev("skipme", "sub/y.txt")
check("r2b_inside_it_too: ...and in a folder inside it", bool(w2), "%s: %s" % (q2, w2))
qx, w4 = delete_ev("other", "sub/y.txt")
check("r2e_inside_excluded_not_kept: ...and in a folder inside the kept one, now under the path not kept, is not written",
      not w4, "%s: %s" % (qx, w4))
q3, w3 = delete_ev("other", "x.txt")
check("r2c_excluded_path_not_kept: a delete in the kept folder, now at the path not kept, is not written",
      not w3, "%s: %s" % (q3, w3))
time.sleep(1.1)
getattr(daemon, "fold_close", lambda: None)()
bad = []
for h, d in S.dirs.items():
    p = daemon.dir_path(h)
    if p and p.startswith(F) and bool(d[2]) != daemon.policy(p):
        bad.append((p, d[2]))
check("r2d_flags_after: after the folding stops, every folder's flag is what its path says",
      not bad and not S.folds, "wrong %s; folds open %d" % (bad, len(S.folds)))

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
