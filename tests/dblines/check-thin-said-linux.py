#!/usr/bin/env python3
"""Linux engine: an in-between version let go to make room on a nearly full disk is said by sk status and sk held
when it happens, with its file and the stretch of time its copy held (site/limits.html, "A disk with little or no
room left for a copy"; exam case E6 at a clock time: a 600 MB file changed three times on a disk with room for one
more copy).  Before: relieve let the copy go with one diary line; status gave only a count while the disk stayed
low, held said nothing, and the file was first named at a go-back.  Now status and held name the file, the time the
copy held and when it went, while the keep time reaches it, and again after a restart (read back from the diary).
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (relieve, thin_rows, thin_note, thin_view, request "held",
the diary) and skd/cli.py (print_noroom).  STAND-IN: the disk (a tiny FS object over a temp folder whose free room
is short until one kept copy is removed); the changes are diary lines written by hand.  Checks printed: thin_said_*,
each with its control.  NOT covered: a real open waiting for the room (park, let_through); a real 600 MB run; sk
status as a whole request (its wiring is checked in the source).
"""
import contextlib, inspect, io, os, sys, tempfile, time, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
W = tempfile.mkdtemp(prefix="thn.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
for d in ("obj", "cur", "shd", "packs", "tmp"):
    os.makedirs(MNT + "/.sk/" + d)
os.makedirs(MNT + "/home")
NEED = 600 << 20


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 1 << 20, 0, None
    mnt = MNT
    root = MNT + "/.sk"
    short = set()                      # kept copies (store-relative) whose being there leaves the room short

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.size = 1 << 34
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def free(self):
        if any(os.path.exists(MNT + "/.sk/" + p) for p in self.short):
            return self.floor + NEED - 1           # room for one more copy all but a byte
        return self.floor + NEED + (1 << 20)

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = 0
S = daemon.S


def read_j():
    out = []
    import json
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


daemon.read_journal = read_j
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
import cli
UID = os.getuid()
CRED = (UID, [os.getgid()])


def kept(oid):
    rel = "obj/%s/%s" % (oid[-2:], oid)
    os.makedirs(MNT + "/.sk/" + os.path.dirname(rel), exist_ok=True)
    with open(MNT + "/.sk/" + rel, "wb") as f:
        f.write(os.urandom(4096))
    return rel


def change(path, h, oid, t):
    kept(oid)
    return daemon.journal("change", path, None, t=t, fs=MNT, h=h, before="o:" + oid, bs=4096, size=4096)


def there(oid):
    return os.path.exists("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid))


def rows_for(path, view=None):
    v = view if view is not None else daemon.thin_view(CRED)
    return [r for r in v["files"] if r.get("path") == path]


def words(r):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        cli.print_noroom(r, cli.OUT)
    return buf.getvalue()


# ---- 1. E6's shape: two changes kept, the third change's copy waits for the room (relieve's second pass)
A = MNT + "/home/disk.img"
hA = "a1" * 8
a1 = change(A, hA, "0000a101", T - 300)
a2 = change(A, hA, "0000a102", T - 200)
FS.short = {"obj/02/0000a102"}
n = daemon.relieve(FS, NEED, coming=hA)
daemon.drop_wait(FS, 15)               # the unlink lands on the "drop" thread, a moment after relieve() returns
check("thin_said E6 shape: relieve lets the newest in-between copy go for the file's own next copy, the first stays",
      n == 1 and not there("0000a102") and there("0000a101"), "n=%s" % n)
rel = [e for e in read_j() if e["op"] == "released" and e.get("ref") == a2["n"]]
check("thin_said: the diary line says the stretch of time that copy held (frm, upto)",
      len(rel) == 1 and rel[0].get("thin") and rel[0].get("frm") == a1["t"] and rel[0].get("upto") == a2["t"],
      str(rel))
rw = rows_for(A)
check("thin_said: the status and held view names the file and the stretch of time, at once",
      len(rw) == 1 and rw[0]["from"] == a1["t"] and rw[0]["to"] == a2["t"],
      str(rw))
txt = words({"thinned_files": daemon.thin_view(CRED)})
check("thin_said: the words name the file, say it was let go to make room, and that a go-back there cannot put it back",
      A in txt and "let go of the version of" in txt and "cannot put this file back as it was then" in txt, txt[:300])
try:
    hr = daemon.request({"cmd": "held"}, UID, CRED[1])
    check("thin_said: sk held's reply carries the row", rows_for(A, hr.get("thinned_files") or {"files": []}) != [],
          str(hr.get("thinned_files")))
except Exception as ex:
    check("thin_said: sk held's reply carries the row", False, "request raised %r" % (ex,))
src = inspect.getsource(daemon.request)
if hasattr(daemon, "_request"):      # request() may be a thin wrapper; the branches live in _request()
    src += inspect.getsource(daemon._request)
check("thin_said: sk status's reply carries the same view (source)",
      src.count('"thinned_files": thin_view((uid, gids))') >= 2, "count=%d" % src.count('"thinned_files"'))

# ---- 2. after a restart the rows are read back from the diary
S.thin = None
rw = rows_for(A)
check("thin_said: after a restart the row is read back from the diary with the same stretch",
      len(rw) == 1 and rw[0]["from"] == a1["t"] and rw[0]["to"] == a2["t"], str(rw))

# ---- 3. three changes kept, nothing waiting: relieve's first pass lets the middle one go
B = MNT + "/home/big.bin"
hB = "b2" * 8
b1 = change(B, hB, "0000b201", T - 250)
b2 = change(B, hB, "0000b202", T - 150)
b3 = change(B, hB, "0000b203", T - 50)
FS.short = {"obj/02/0000b202"}
n = daemon.relieve(FS, NEED)
daemon.drop_wait(FS, 15)               # the unlink lands on the "drop" thread, a moment after relieve() returns
rw = rows_for(B)
check("thin_said: an in-between copy let go by the first pass is named too, from its change before to its own",
      n == 1 and not there("0000b202") and there("0000b201") and there("0000b203") and len(rw) == 1
      and rw[0]["from"] == b1["t"] and rw[0]["to"] == b2["t"], "n=%s rows=%s" % (n, rw))

# ---- controls
C = MNT + "/home/cut.bin"
hC = "c3" * 8
c1 = change(C, hC, "0000c301", T - 120)
c2 = change(C, hC, "0000c302", T - 60)
FS.short = {"obj/02/0000c302"}
keep_note = daemon.thin_note
daemon.thin_note = lambda *a, **k: None
try:
    n = daemon.relieve(FS, NEED, coming=hC)
finally:
    daemon.thin_note = keep_note
daemon.drop_wait(FS, 15)               # the unlink lands on the "drop" thread, a moment after relieve() returns
check("thin_said control: the note cut out, the copy still goes and status says nothing of it (the old silence)",
      n == 1 and not there("0000c302") and rows_for(C) == [], "n=%s rows=%s" % (n, rows_for(C)))
S.thin = None
check("thin_said control: ...and the diary line alone brings it back after a restart",
      len(rows_for(C)) == 1, str(rows_for(C)))
was = daemon.CFG["keep_hours"]
daemon.CFG["keep_hours"] = 1e-9
try:
    v = daemon.thin_view(CRED)
finally:
    daemon.CFG["keep_hours"] = was
check("thin_said control: rows the keep time no longer reaches are not shown", v["files"] == [], str(v))
txt = words({"thinned_files": {"files": [{"t": T, "path": "/x/old.bin", "bytes": 5}], "more": 0, "hidden": 2}})
check("thin_said control: an older diary line with no stretch still names the file, and hidden rows are counted",
      "an in-between version of /x/old.bin" in txt and "2 in-between versions were" in txt, txt[:300])
check("thin_said control: nothing let go, nothing said", words({"thinned_files": {"files": []}}) == "")

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
