#!/usr/bin/env python3
"""Linux engine, a go-back stopped part way.  The real-PC run of 6 Dec (0.2.1175): a go-back about 3 h
back was killed part way, left 123 files wrong, and nothing named them; typed again it left the same 123 wrong.  The
test-machine repro (loop ext4, the real service, SIGKILL at 10/50/90 % of its writes) found two causes:

S1  the start's "already written down" set (open_diary) keys a delete by its path.  A go-back renames each file it
    clears away to an aside name and deletes it there, so the start did not find the delete under the name the
    remembered maps hold, and wrote it a second time as "happened while not running".  The go-back typed again undid
    that second delete and put the file back (393 of 1,166 restart lines; the gc's pack files came back).
      s1  open_diary counts a thing renamed and then deleted after the full write-down as gone from its OLD name too
S2  nothing wrote down that a go-back had begun, so after a stop nothing could say it had not finished.
      s2  the go-back's record is on the disk before the go-back does anything (seen from inside _undo_req)
      s3  after the stop and a start (the real open_diary), the service holds it as stopped
      s4  sk status (the real request "status") names it, the command that finishes it, and the places it had not
          put back (a file made after the bookmark that is still there)
      s5  sk status (the real cli.cmd_status) prints the same
      s6  a preview of the same go-back says it is the stopped one
      s7  the same go-back typed again and ending normally: the record is gone, and the reply says it finished it
      s8  the next go-back gets a number of its own, not the stopped one's (its lines carry "u")

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (journal, open_diary, handle_ctl "mark" and "undo", request
"status" and "back" with dry, run_undo with DryUndoer, gb_*), skd/cli.py (cmd_status).  STAND-IN: open_by_handle_at
is a path table (WHERE); the stop is _undo_req raising part way (a kill cannot be taken by a test that lives in the
same process); the crash is a fresh State; load_state returns an empty write-down (s1 only needs its number).
CONTROL: on main 899440c s1, s2, s3, s4, s5, s6, s7 and s8 fail.
"""
import contextlib, io, json, os, sys, tempfile, time, types

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="stopgb.", dir=os.environ.get("SK_TMP") or None)
import atexit, shutil
atexit.register(shutil.rmtree, W, True)
os.chmod(W, 0o755)
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"
REC = MNT + "/.sk/goback-running.json"
H = MNT + "/home"
os.makedirs(H)
os.chmod(H, 0o755)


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
WHERE = {}


def opath_stand_in(fs, hk):
    p = WHERE.get(hk)
    if p is None:
        return None
    try:
        return os.open(p, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None


daemon.opath = opath_stand_in
daemon.drain = lambda *a, **k: None
LOG = []
daemon.log = lambda *a, **k: LOG.append(" ".join(str(x) for x in a))
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain", "promise_ctl"):
    setattr(daemon, f, lambda *a, **k: None)
daemon.fs_by_mnt = lambda mnt: FS
daemon.ctl = lambda kind, *a, wait=True, timeout=600, **k: daemon.handle_ctl(kind, a)   # no events thread here
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])


def fresh_state():
    s = daemon.State()
    s.fss, s.all_fs, s.by_dev, s.rules, s.watching = [FS], [FS], {FS.dev: FS}, [("/", (True, None))], True
    s.started = time.time() - 1000
    s.idle_at = time.time() - 100000
    s.scanning = False
    daemon.S = s
    daemon.WHO = daemon.ProcTable()
    return s


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def hk_of(p):
    return FS.tag + X.handle_of(path=p)


def known(s, p, dirp=False):
    """The service's maps hold p, as after its scan."""
    h = hk_of(p)
    WHERE[h] = p
    if dirp:
        parent = os.path.dirname(p)
        s.dirs[h] = [None if p == MNT else hk_of(parent), p if p == MNT else os.path.basename(p), True,
                     os.stat(p).st_mtime_ns]
    else:
        s.files[h] = daemon.meta_of(os.lstat(p))
        s.names[(hk_of(os.path.dirname(p)), os.path.basename(p))] = h
    return h


# ================================================================ S1: the start's "already written down" set
S = fresh_state()
S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
PK = H + "/.git/objects/pack"
os.makedirs(PK)
git = {"id": "4242:1", "pid": 4242, "comm": "git", "sid": 4242, "pgid": 4242, "uid": UID, "argv": ["git", "gc"]}
daemon.WHO.ids[git["id"]] = git
hx = "01000000aa00000011223344"
T0 = time.time() - 50
daemon.journal("create", PK + "/tmp_idx_X", git, t=T0, fs=MNT, h=hx, uid=UID)
daemon.journal("rename", PK + "/tmp_idx_X", git, t=T0 + 1, to=PK + "/pack-1.idx", fs=MNT, h=hx, uid=UID)
base = daemon.S.seq
daemon.journal("rename", PK + "/pack-1.idx", daemon.WHO.me, t=T0 + 2, to=PK + "/.tmp-1-pack-1.idx", fs=MNT, h=hx, uid=UID)
daemon.journal("delete", PK + "/.tmp-1-pack-1.idx", daemon.WHO.me, t=T0 + 2, fs=MNT, h=hx, uid=UID)
os.close(S.jfd)
with open(MNT + "/.sk/alive", "w") as f:
    f.write(str(T0 + 3))
real_load = daemon.load_state
daemon.load_state = lambda fs, upto=None: {"seq": base, "maps": {"names": {}}, "applied": 0, "at": T0 + 1.5}
S = fresh_state()
try:
    daemon.open_diary(FS)
    why = ""
except Exception as e:
    why = "open_diary: %r" % (e,)
done = (daemon.S.old_done or {}).get("gone") or set()
check("s1_gone_from_old_name: a thing renamed aside and deleted after the write-down is gone from its old name",
      not why and (MNT, hx, PK + "/pack-1.idx") in done,
      "%s gone set %s" % (why, sorted(done)))
daemon.load_state = lambda fs, upto=None: None
os.close(daemon.S.jfd)
os.close(daemon.S.alive_fd)

# ================================================================ S2..S8: a go-back stopped part way
S = fresh_state()
daemon.open_diary(FS)
for p in (MNT, H):
    known(S, p, dirp=True)
mark = daemon.handle_ctl("mark", None)["mark"]
time.sleep(0.05)
NEW = H + "/made-after.txt"
with open(NEW, "wb") as f:
    f.write(b"made after the bookmark\n")
hn = known(S, NEW)
me = {"id": "4243:1", "pid": 4243, "comm": "agent", "sid": 4243, "pgid": 4243, "uid": UID, "argv": ["agent"]}
daemon.WHO.ids[me["id"]] = me
daemon.journal("create", NEW, me, t=time.time(), fs=MNT, h=hn[1:].hex(), uid=UID)
time.sleep(0.05)
REQ = {"cmd": "back", "mark": mark, "only": H}
seen_rec = []
real_undo_req = daemon._undo_req


def stopped_part_way(req, cred, dry, n_press, bm):
    seen_rec.append(os.path.exists(REC))
    daemon.S.cur_undo = 7                        # the go-back's own lines carry its number ...
    daemon.journal("rename", H + "/x", daemon.WHO.me, fs=MNT, h="01000000bb", to=H + "/.x-aside")
    raise RuntimeError("stopped part way")      # ... and it stops before its own "undo" line


daemon._undo_req = stopped_part_way
try:
    daemon.handle_ctl("undo", (dict(REQ), CRED))
except RuntimeError:
    pass
daemon._undo_req = real_undo_req
check("s2_record_first: the go-back's record is on the disk before it does anything", seen_rec == [True],
      "seen %s" % seen_rec)

# the crash: a fresh State, the real start over the same disk
os.close(daemon.S.jfd)
os.close(daemon.S.alive_fd)
keep = {k: getattr(daemon.S, k) for k in ("dirs", "names", "files")}
S = fresh_state()
for k, v in keep.items():
    setattr(S, k, v)
LOG.clear()
daemon.open_diary(FS)
st0 = list(daemon.S.gb_stopped) if hasattr(daemon.S, "gb_stopped") else []
check("s3_known_at_start: after the stop and a start, the service holds the go-back as stopped",
      len(st0) == 1 and (st0[0].get("key") or [None, None, None])[2] == H,
      "%s; log %s" % (st0, [x for x in LOG if "go-back" in x][:2]))

st = daemon.request({"cmd": "status"}, UID, [GID])
rows = st.get("stopped_gobacks") or []
r0 = rows[0] if rows else {}
check("s4_status_names_it: sk status names the stopped go-back, the command that finishes it, and the place it had "
      "not put back", len(rows) == 1 and "sk back m%d --only %s" % (mark, H) in str(r0.get("cmd"))
      and NEW in (r0.get("names") or []),
      "rows %s" % json.dumps(rows)[:600])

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
check("s5_status_prints_it: sk status prints that a go-back did not finish, its place and its command",
      "did not finish" in out and NEW in out and ("sk back m%d" % mark) in out,
      out[:700].replace("\n", " | "))

pv = daemon.request(dict(REQ, dry=True), UID, [GID])
check("s6_preview_says_it: a preview of the same go-back says it is the stopped one and lists the place",
      pv.get("dry") is True and isinstance(pv.get("stopped"), dict)
      and NEW in [x.get("path") for x in pv.get("plan") or []],
      "stopped %s plan %s" % (pv.get("stopped"), [x.get("path") for x in pv.get("plan") or []][:5]))

daemon._undo_req = lambda req, cred, dry, n_press, bm: {"ok": True, "not_restored": []}
rep = daemon.handle_ctl("undo", (dict(REQ), CRED))
daemon._undo_req = real_undo_req
st2 = daemon.request({"cmd": "status"}, UID, [GID])
check("s7_typed_again_finishes: the same go-back ending normally takes the record away and says it finished it",
      isinstance(rep.get("finished_stopped"), dict) and not os.path.exists(REC) and not st2.get("stopped_gobacks"),
      "reply %s; record there %s; status %s" % (rep.get("finished_stopped"), os.path.exists(REC),
                                               st2.get("stopped_gobacks")))
check("s8_new_number: after the start, the next go-back's number is past the stopped one's (7)",
      daemon.S.undo_id >= 7, "undo_id %s" % daemon.S.undo_id)

print("%d ok, %d failed%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
