#!/usr/bin/env python3
"""Linux engine: a put-back never says "back" when what it wrote is not the copy it chose (a rule since 16 Nov).
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (Undoer.change / delete / symlink / attr, name_gone, run_undo,
the diary).  STAND-IN: the disk (a tiny FS object over a temp folder: store, ids from name_to_handle_at, no fanotify,
no mounts) and, for the "wrote different bytes" case, X.copy_file (really copies, then flips one byte, which is
what a bad disk or a racing writer does after our write).
Checks printed: putback_verifies_linux (change, restored file, link, attr), overwrite_then_delete_gives_original_linux,
each with its control (the rule cut out: ok comes back true while the bytes are wrong).
NOT covered: a real btrfs clone going wrong, a real fanotify miss (the real runs are the VM exams)."""
import json, os, sys, tempfile, time, shutil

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
W = tempfile.mkdtemp(prefix="pbl.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.makedirs(MNT + "/home")


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)
    packs = {}


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000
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
UID = os.getuid()
CRED = (UID, [os.getgid()])
GOOD = os.urandom(6000)           # the version to put back (above 4 KB: a kept file, not a pack record)
JUNK = os.urandom(6000)           # what an agent wrote over it: same size, other bytes
REAL_COPY = X.copy_file
NEXT = [100]


def corrupting_copy(src, dst, size, punch=False):
    REAL_COPY(src, dst, size, punch=punch) if punch else REAL_COPY(src, dst, size)
    b = os.pread(dst, 1, size // 2)
    os.pwrite(dst, bytes([(b[0] + 1) % 256]), size // 2)


def hx_of(path):
    return X.handle_of(path=path).hex()


def keep(name, data, kind="o"):
    """Put a kept copy in the store; returns its object name."""
    oid = "%s%d" % (name.replace(".", ""), NEXT[0])
    NEXT[0] += 1
    obj = "%s:%s" % (kind, oid)
    d = {"o": "obj", "s": "shd", "c": "cur"}[kind]
    with open("%s/.sk/%s/%s/%s" % (MNT, d, oid[-2:], oid), "wb") as f:
        f.write(data)
    return obj


def run(entries, **kw):
    return daemon.run_undo(entries, CRED, "test", **kw)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def said(rep, name):
    return [x for x in rep["not_restored"] if os.path.basename(x["path"]) == name]


# =============================================================== 1. a file changed in place, put back over the junk
def change_case(tag, corrupt, cut_rule=False):
    p = "%s/home/%s.bin" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(JUNK)
    st = os.stat(p)
    hx = hx_of(p)
    S.shadow[FS.tag + bytes.fromhex(hx)] = daemon.sig_of(st)     # how it is now is already kept: no second picture
    before = keep(tag + ".bin", GOOD)
    old_mt = int((T - 3600) * 1e9)
    e = {"n": NEXT[0], "op": "change", "path": p, "fs": MNT, "h": hx, "before": before, "bm": old_mt, "uid": UID, "t": T - 3600}
    NEXT[0] += 1
    X.copy_file = corrupting_copy if corrupt else REAL_COPY
    X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
    keep_rule = daemon.Undoer.check_written
    if cut_rule:
        daemon.Undoer.check_written = lambda *a, **k: None
    try:
        rep = run([e])
    finally:
        daemon.Undoer.check_written = keep_rule
        X.copy_file = REAL_COPY
    return p, rep


p, rep = change_case("clean", corrupt=False)
check("putback_verifies_linux control-clean: an honest put-back is ok and counted", rep["ok"] and rep["restored"] == 1 and read(p) == GOOD,
      "ok=%s restored=%s" % (rep["ok"], rep["restored"]))
p, rep = change_case("bad", corrupt=True)
row = said(rep, "bad.bin")
check("putback_verifies_linux: a file that came back different is ok:false, not counted, named",
      rep["ok"] is False and rep["restored"] == 0 and len(row) == 1 and "different from the copy" in row[0]["why"] and "bytes" in row[0]["why"],
      "ok=%s restored=%s rows=%s" % (rep["ok"], rep["restored"], row))
check("putback_verifies_linux: the row's words never claim it is back", row and "back" not in row[0]["why"].replace("came back different", ""))
p, rep = change_case("cut", corrupt=True, cut_rule=True)
check("putback_verifies_linux control: the rule cut out, the same wrong bytes come back as ok:true (the check can fail)",
      rep["ok"] is True and rep["restored"] == 1 and read(p) != GOOD, "ok=%s restored=%s" % (rep["ok"], rep["restored"]))

# ---- a file given back by the delete path (a new file made from the kept copy)
def delete_case(tag, corrupt, cut_rule=False):
    p = "%s/home/%s.bin" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(GOOD)
    hx = hx_of(p)
    os.unlink(p)
    obj = keep(tag + ".bin", GOOD)
    e = {"n": NEXT[0], "op": "delete", "path": p, "fs": MNT, "h": hx, "k": "f", "obj": obj, "size": len(GOOD),
         "mt": int((T - 3600) * 1e9), "meta": [0o100644, UID, os.getgid()], "uid": UID, "t": T - 3600}
    NEXT[0] += 1
    X.copy_file = corrupting_copy if corrupt else REAL_COPY
    X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
    keep_rule = daemon.Undoer.check_written
    if cut_rule:
        daemon.Undoer.check_written = lambda *a, **k: None
    try:
        rep = run([e])
    finally:
        daemon.Undoer.check_written = keep_rule
        X.copy_file = REAL_COPY
    return p, rep


p, rep = delete_case("dclean", corrupt=False)
check("putback_verifies_linux control-clean: a deleted file made again from its kept copy is ok", rep["ok"] and rep["restored"] == 1 and read(p) == GOOD)
p, rep = delete_case("dbad", corrupt=True)
row = said(rep, "dbad.bin")
check("putback_verifies_linux: a made-again file that came out different is ok:false, named, and not left standing under the old name",
      rep["ok"] is False and rep["restored"] == 0 and len(row) == 1 and not os.path.exists(p), "ok=%s rows=%s exists=%s" % (rep["ok"], row, os.path.exists(p)))
p, rep = delete_case("dcut", corrupt=True, cut_rule=True)
check("putback_verifies_linux control: the rule cut out, the wrong copy stands and ok:true comes back",
      rep["ok"] is True and rep["restored"] == 1 and read(p) != GOOD)

# ---- a link and a mode
lp = "%s/home/ln" % MNT
e = {"n": NEXT[0], "op": "delete", "path": lp, "fs": MNT, "h": "aa" * 8, "k": "l", "target": "elsewhere", "meta": [0o120777, UID, os.getgid()], "uid": UID, "t": T - 60}
NEXT[0] += 1
rep = run([e])
check("putback_verifies_linux control-clean: a link comes back pointing where it did", rep["ok"] and os.readlink(lp) == "elsewhere")
os.unlink(lp)
real_readlink = os.readlink
daemon.os.readlink = lambda *a, **k: "wrong"
try:
    rep = run([e])
finally:
    daemon.os.readlink = real_readlink
check("putback_verifies_linux: a link that does not point where it did is not 'back'", rep["ok"] is False and rep["not_restored"], str(rep["not_restored"]))

ap = "%s/home/modes.txt" % MNT
with open(ap, "w") as f:
    f.write("x")
os.chmod(ap, 0o600)
ah = hx_of(ap)
e = {"n": NEXT[0], "op": "attr", "path": ap, "fs": MNT, "h": ah, "before": [0o100644, UID, os.getgid()], "after": [0o100600, UID, os.getgid()], "uid": UID, "t": T - 60}
NEXT[0] += 1
rep = run([e])
check("putback_verifies_linux control-clean: a mode put back reads back as kept", rep["ok"] and (os.stat(ap).st_mode & 0o7777) == 0o644)
os.chmod(ap, 0o600)
real_set = daemon.set_meta
daemon.set_meta = lambda fd, meta, x, p=None: None        # the write did not take
try:
    rep = run([e])
finally:
    daemon.set_meta = real_set
check("putback_verifies_linux: a mode that did not take is not 'back'", rep["ok"] is False and said(rep, "modes.txt"), str(rep["not_restored"]))

# =============================================================== 2. the Windows shape: overwritten in place, then deleted
# Linux keeps a big file's delete by a second name (a hard link in cur/) and remembers its size and modified-time as
# last diaried in S.tsig.  The fanotify write event normally makes a line first; when it does not (a missed event, a
# write between two looks) the delete holds the NEW bytes.  name_gone now compares the held file with S.tsig.
def shape_case(tag, with_snapshot):
    p = "%s/home/%s.bin" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(GOOD)
    os.utime(p, ns=(int((T - 7200) * 1e9),) * 2)
    st0 = os.stat(p)
    hx = hx_of(p)
    hk = FS.tag + bytes.fromhex(hx)
    os.link(p, "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx))                 # the second name that holds it
    S.tsig[hk] = (st0.st_size, st0.st_mtime_ns)
    S.files[hk] = (0o100644, UID, os.getgid())
    if with_snapshot:
        with open("%s/.sk/shd/%s/%s" % (MNT, hx[-2:], hx), "wb") as f:   # a picture of the last diaried state
            f.write(GOOD)
        S.shadow[hk] = (st0.st_size, st0.st_mtime_ns, st0.st_ctime_ns)
    with open(p, "r+b") as f:                                            # the agent writes junk in place, no line follows
        f.write(JUNK[:3000])
    os.utime(p, ns=(int((T - 60) * 1e9),) * 2)
    os.unlink(p)
    D = FS.tag + X.handle_of(path=MNT + "/home")
    S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]
    S.names[(D, tag + ".bin")] = hk
    n0 = len(read_j())
    daemon.name_gone(FS, D, tag + ".bin", hk, None)
    line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
    rep = run([line])
    return p, line, rep


p, line, rep = shape_case("shape_nosnap", with_snapshot=False)
row = said(rep, "shape_nosnap.bin")
check("overwrite_then_delete_gives_original_linux: no older copy kept -> the line says drift, the undo is ok:false and says which file",
      "drift" in line and rep["ok"] is False and rep["restored"] == 0 and len(row) == 1 and "changed in place" in row[0]["why"],
      "line.drift=%s ok=%s rows=%s" % (line.get("drift"), rep["ok"], row))
p, line, rep = shape_case("shape_snap", with_snapshot=True)
check("overwrite_then_delete_gives_original_linux: an older picture of the last diaried state exists -> that copy is chosen, original bytes, ok",
      line.get("obj", "").startswith("s:") and "drift" not in line and rep["ok"] and read(p) == GOOD,
      "obj=%s ok=%s same_bytes=%s" % (line.get("obj"), rep["ok"], os.path.exists(p) and read(p) == GOOD))
# control: nothing moved in place -> the held file is chosen as before (the new rule does not turn every delete into a snapshot)
p0 = "%s/home/shape_plain.bin" % MNT
with open(p0, "wb") as f:
    f.write(GOOD)
st0 = os.stat(p0)
hx = hx_of(p0)
hk = FS.tag + bytes.fromhex(hx)
os.link(p0, "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx))
S.tsig[hk] = (st0.st_size, st0.st_mtime_ns)
S.files[hk] = (0o100644, UID, os.getgid())
os.unlink(p0)
D = FS.tag + X.handle_of(path=MNT + "/home")
S.names[(D, "shape_plain.bin")] = hk
n0 = len(read_j())
daemon.name_gone(FS, D, "shape_plain.bin", hk, None)
line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
rep = run([line])
check("overwrite_then_delete_gives_original_linux control: a delete with nothing changed in place has no drift and comes back ok",
      line.get("obj", "").startswith("c:") and "drift" not in line and rep["ok"] and read(p0) == GOOD, "obj=%s ok=%s" % (line.get("obj"), rep["ok"]))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
