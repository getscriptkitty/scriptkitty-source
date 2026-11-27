#!/usr/bin/env python3
"""Linux engine: `sk back TIME --dry-run` lists what the go-back then does, file by file, and writes nothing (row 13, 22 Nov).

Before this the only go-back preview was the window's count of diary lines (ui/words.py back_preview: "a count of what was
recorded, not a promise ... the engine has no dry run").  Now the engine walks the same go-back with nothing written
(skd/daemon.py DryUndoer, run_undo(dry=True)) and the reply carries `plan`: per place, what it holds when the go-back ends
(a file and the SHA-256 of the copy it comes back from, a folder, nothing, a thing moved back).

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo" = what `sk back` asks, pick, net_out, run_undo,
Undoer and DryUndoer, the diary), skd/cli.py (cmd_back with --dry-run, print_plan).  STAND-IN: the disk (a temp folder: store,
ids from name_to_handle_at, no fanotify; the diary lines are written the way the watcher writes them, not by a watcher).
The world, 13 places changed after T and one before it: an in-place change (a small file, copy in the pack), a delete (kept
file), a new file, a folder deleted with a file in it, a rename, a delete whose kept copy was let go, a change whose file was
replaced by another one since, a new folder with a new file in it, a file changed twice, a new folder that holds a file no
line names (it cannot be removed), a change made before T.
Checks (each one a line):
  dry_run_writes_nothing      every file and folder under the place has the same SHA-256 after the preview as before
  dry_run_has_a_plan          the reply is a dry run and lists places
  cli_names_every_place       `sk back @T --dry-run` prints every planned place and every not-put-back place
  plan_equals_result_*        after the real `sk back @T`: every place that changed is in the plan, every planned place holds
                              what the plan says (path and SHA-256), the not-put-back rows are the same (path and why), and
                              the counts are the same
CONTROL: the tree before the fix (no dry run: the request runs the go-back itself) fails dry_run_writes_nothing and the
plan checks.
NOT covered: a real fanotify watcher writing the lines (the real VM run does that: tests/agent/real/real-runs/linux-dryrun-20261122/),
root's go-back with databases (the dry run says it does not walk them), a write that fails after it began."""
import argparse, contextlib, hashlib, io, json, os, shutil, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X
import cli

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="dry.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40      # what the status reply reads (sk asks status first)
    packs = {}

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
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = time.time() - 100000
S = daemon.S


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
NEXT = [100]


def hx_of(path):
    return X.handle_of(path=path).hex()


def wr(p, data):
    with open(p, "wb") as f:
        f.write(data)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 600]


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def meta(p):
    st = os.lstat(p)
    return [st.st_mode, st.st_uid, st.st_gid]


R8 = lambda n: os.urandom(n)
# -- the world before T
files = {"a.txt": R8(100), "b.bin": R8(6000), "d.txt": R8(300), "f.txt": R8(5000), "g.txt": R8(80), "h.txt": R8(90),
         "z.txt": R8(70)}
for n, b in files.items():
    wr(H + "/" + n, b)
os.makedirs(H + "/sub")
wr(H + "/sub/c.txt", R8(7000))
# a change BEFORE T: not part of the go-back
zb = FS.pack_put(files["z.txt"])
wr(H + "/z.txt", R8(70))
line("change", H + "/z.txt", h=hx_of(H + "/z.txt"), before=zb, uid=UID, size=70)
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
# -- after T: what an agent did
ab = FS.pack_put(files["a.txt"])
with open(H + "/a.txt", "r+b") as f:
    f.write(R8(100))                                   # in place: same file, other bytes
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=ab, uid=UID, size=100)
for name, sub in (("b.bin", ""), ("c.txt", "sub/")):
    p = H + "/" + sub + name
    m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
    os.unlink(p)
    line("delete", p, h=h, obj=ob, meta=m, size=len(files.get(name, b"")) or 7000)
m, h = meta(H + "/sub"), hx_of(H + "/sub")
os.rmdir(H + "/sub")
line("rmdir", H + "/sub", h=h, meta=m)
wr(H + "/new.txt", b"made by the agent")
line("create", H + "/new.txt", h=hx_of(H + "/new.txt"), uid=UID)
h = hx_of(H + "/d.txt")
os.rename(H + "/d.txt", H + "/e.txt")
line("rename", H + "/d.txt", to=H + "/e.txt", h=h, uid=UID)
p = H + "/f.txt"
m, h, ob = meta(p), hx_of(p), keep(files["f.txt"])
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=5000)
os.unlink("%s/.sk/obj/%s/%s" % (MNT, ob[2:][-2:], ob[2:]))         # its kept copy let go since
gb = FS.pack_put(files["g.txt"])
with open(H + "/g.txt", "r+b") as f:
    f.write(R8(80))
line("change", H + "/g.txt", h=hx_of(H + "/g.txt"), before=gb, uid=UID, size=80)
wr(H + "/g.tmp", R8(80))
os.rename(H + "/g.tmp", H + "/g.txt")                # replaced by another file, with no line (a different file is there now)
os.mkdir(H + "/newdir")
line("mkdir", H + "/newdir", h=hx_of(H + "/newdir"), uid=UID)
wr(H + "/newdir/x.txt", b"x")
line("create", H + "/newdir/x.txt", h=hx_of(H + "/newdir/x.txt"), uid=UID)
h0 = FS.pack_put(files["h.txt"])
with open(H + "/h.txt", "r+b") as f:
    f.write(R8(90))
h1 = FS.pack_put(open(H + "/h.txt", "rb").read())
line("change", H + "/h.txt", h=hx_of(H + "/h.txt"), before=h0, uid=UID, size=90)
with open(H + "/h.txt", "r+b") as f:
    f.write(R8(90))
line("change", H + "/h.txt", h=hx_of(H + "/h.txt"), before=h1, uid=UID, size=90)
os.mkdir(H + "/n2")
line("mkdir", H + "/n2", h=hx_of(H + "/n2"), uid=UID)
wr(H + "/n2/stray.txt", b"no line names me")     # (made while nothing was kept): the folder cannot be removed


def snap():
    out = {}
    for root, dirs, fl in os.walk(H):
        for d in dirs:
            out[os.path.join(root, d)] = ("folder",)
        for n in fl:
            p = os.path.join(root, n)
            out[p] = ("file", hashlib.sha256(open(p, "rb").read()).hexdigest())
    return out


def expect(x):
    a = x.get("after")
    if a == "file":
        return ("file", x.get("sha256"))
    if a == "folder":
        return ("folder",)
    if a == "nothing":
        return None
    if a == "moved back":
        return ("file", x.get("sha256")) if x.get("sha256") else "exists"
    return "?" + str(a)


before = snap()
# -- the preview, the way a person asks for it: sk back @T --dry-run
replies = []
real_ask = cli.ask


def via_engine(ctx, req, timeout=600.0):
    # status through the service's own request() (sk asks it first: does it say dry_back?); the go-back on the main loop
    r = daemon.request(dict(req), UID, [GID]) if req.get("cmd") == "status" else daemon.handle_ctl("undo", (req, CRED))
    replies.append((dict(req), json.loads(json.dumps(r))))
    return r


cli.ask = via_engine
ctx = argparse.Namespace(json=False)
args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=True)
cli.SHOW_ALL[0] = True
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        rc = cli.cmd_back(ctx, args)
except Exception as ex:
    rc = "raised %s: %s" % (type(ex).__name__, ex)
printed = buf.getvalue()
dry = replies[-1][1] if replies else {}
mid = snap()
changed = sorted(p for p in set(before) | set(mid) if before.get(p) != mid.get(p))
check("dry_run_writes_nothing: every file and folder holds the same SHA-256 after the preview as before",
      not changed, "%d places differ%s" % (len(changed), (": " + ", ".join(os.path.relpath(p, H) for p in changed[:6])) if changed else ""))
plan = dry.get("plan") if isinstance(dry.get("plan"), list) else None
check("dry_run_has_a_plan: the reply is a dry run and lists the places", bool(dry.get("dry")) and bool(plan),
      "dry=%s, %s planned places" % (dry.get("dry"), len(plan) if plan is not None else "no"))
plan = plan or []
nr_dry = sorted((x.get("path"), x.get("why")) for x in dry.get("not_restored") or [])
miss = [x["path"] for x in plan if x["path"] not in printed] + [p for p, _ in nr_dry if p not in printed]
check("cli_names_every_place: `sk back @T --dry-run` prints every planned place and every place it would not put back",
      bool(plan) and not miss, "rc=%s, %d planned, %d not put back, %d missing from the words%s"
      % (rc, len(plan), len(nr_dry), len(miss), (": " + ", ".join(miss[:4])) if miss else ""))
print(printed.rstrip())

# -- the real go-back
real = daemon.handle_ctl("undo", ({"cmd": "back", "t": T}, CRED))
after = snap()
changed = sorted(p for p in set(mid) | set(after) if mid.get(p) != after.get(p))
byp = {x["path"]: x for x in plan}
unplanned = [p for p in changed if p not in byp]
check("plan_equals_result_every_change_planned: every place the go-back changed is in the preview's list",
      bool(plan) and not unplanned, "%d places changed, %d not in the list%s" % (
          len(changed), len(unplanned), (": " + ", ".join(os.path.relpath(p, H) for p in unplanned[:6])) if unplanned else ""))
wrong = []
for p, x in sorted(byp.items()):
    e, a = expect(x), after.get(p)
    if e == "exists":
        ok = a is not None
    else:
        ok = e == a
    if not ok:
        wrong.append("%s: preview %s, after %s" % (os.path.relpath(p, H), e, a))
check("plan_equals_result_every_planned_place_holds: every place in the list holds what it says after the go-back (path and SHA-256)",
      bool(plan) and not wrong, "%d planned, %d differ%s" % (len(plan), len(wrong), (": " + "; ".join(wrong[:4])) if wrong else ""))
nr_real = sorted((x.get("path"), x.get("why")) for x in real.get("not_restored") or [])
check("plan_equals_result_not_put_back: the rows of what is not put back are the same (path and why)",
      bool(plan) and nr_dry == nr_real, "preview %d %s / go-back %d %s" % (len(nr_dry), [os.path.basename(p or "") for p, _ in nr_dry],
                                                                         len(nr_real), [os.path.basename(p or "") for p, _ in nr_real]))
keys = ("restored", "removed", "renamed", "folders", "attrs")
cd, cr = [dry.get(k, 0) for k in keys], [real.get(k, 0) for k in keys]
check("plan_equals_result_counts: put back / taken away / moved / folders / attributes are the same numbers",
      bool(plan) and cd == cr, "preview %s, go-back %s" % (cd, cr))
# what the world looks like: the shape of each case, said once, so a reader can see the cases were really there
need = {"a.txt": "file", "b.bin": "file", "sub": "folder", "sub/c.txt": "file", "new.txt": "nothing", "d.txt": "moved back",
        "e.txt": "nothing", "newdir": "nothing", "newdir/x.txt": "nothing", "h.txt": "file"}
got = {os.path.relpath(x["path"], H): x.get("after") for x in plan}
check("plan_covers_the_cases: each case is in the list with the right kind", all(got.get(k) == v for k, v in need.items()),
      ", ".join("%s=%s" % (k, got.get(k)) for k in sorted(need)))
nrb = {os.path.basename(p or "") for p, _ in nr_dry}
check("plan_names_what_cannot_come_back: the let-go copy, the replaced file, the folder with a stray file",
      {"f.txt", "g.txt", "n2"} <= nrb, "not put back: %s" % sorted(nrb))
h_after = after.get(H + "/h.txt")
check("plan_h_twice_changed_comes_back_as_before_both", h_after == ("file", hashlib.sha256(files["h.txt"]).hexdigest()),
      "h.txt after = %s" % (h_after,))
cli.ask = real_ask
shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
