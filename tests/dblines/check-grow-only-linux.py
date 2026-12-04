#!/usr/bin/env python3
"""Linux engine: a file that only grows costs its new bytes in the store, not a whole copy at each save.
Why: the first run on a real machine (a real machine, 3 Dec, 0.2.1117 covering /) found a chat transcript appended every 2 s
copied whole at each append: 490 GB written in 33 minutes.  Now the standing picture is grown (grow_picture): the
change line gets a second name of it, marked gr, and only the new tail is copied.  A go-back puts back exactly the
line's first bs bytes.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, grow_picture, take_shadow, journal, run_undo,
Undoer.change, DryUndoer.change).  STAND-IN: the disk, as tests/dblines/check-kept-copy-linux.py (a tiny FS object
over a temp folder); the change lines are written the way heavy() writes them, with the file's fd in hand.
Checks printed: grow_*, with controls (a line without gr puts back the longer bytes; ten whole copies cost ten
times the file).  NOT covered: a real fanotify open (heavy, _settle), a file over GROW_FULL_CMP read by a real
program (the probe limit is shown by lowering GROW_FULL_CMP), a power cut between the tail copy and the state
save (the picture's change time then makes its next line nv, as for any picture)."""
import hashlib, json, os, sys, tempfile, time, shutil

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
W = tempfile.mkdtemp(prefix="grow.")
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
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CRED = (UID, [os.getgid()])


def read(path):
    with open(path, "rb") as f:
        return f.read()


def store_bytes():
    """The store's real cost: each file under obj/ and shd/ once by its inode, by its blocks."""
    seen, n = set(), 0
    for d in ("obj", "shd"):
        for root, _ds, fs_ in os.walk(MNT + "/.sk/" + d):
            for f in fs_:
                st = os.stat(os.path.join(root, f))
                if st.st_ino not in seen:
                    seen.add(st.st_ino)
                    n += st.st_blocks * 512
    return n


def start(tag, nbytes):
    p = "%s/home/%s.log" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(os.urandom(nbytes))
    os.utime(p, ns=(int((T - 7200) * 1e9),) * 2)
    fd = os.open(p, os.O_RDONLY)
    hk = FS.tag + X.handle_of(path=p)
    st = os.fstat(fd)
    S.files[hk] = (0o100644, UID, os.getgid())
    daemon.make_shadow(FS, hk, fd, st, path=p)
    return p, fd, hk


def append(p, data):
    with open(p, "ab") as f:
        f.write(data)


def change_line(p, fd, hk):
    """What heavy() does at the next open for writing: the line, from a grown picture when it can be."""
    st = os.fstat(fd)
    old = S.shadow.get(hk)
    gp = daemon.grow_picture(FS, hk, fd, st, old)
    if gp is None:
        return None, None
    n0 = len(read_j())
    daemon.journal("change", p, None, fs=MNT, h=hk[1:].hex(), before=gp[0], bs=old[0], bm=old[1], size=st.st_size,
                   uid=UID, **({"gr": 1} if gp[1] else {"gr": 1, "gs": 1}))
    return [x for x in read_j()[n0:] if x["op"] == "change"][-1], gp


def shd_of(hk):
    hx = hk[1:].hex()
    return "%s/.sk/shd/%s/%s" % (MNT, hx[-2:], hx)


# ---- 1. ten appends: the store grows by the new bytes only
BASE = 2 << 20
p, fd, hk = start("transcript", BASE)
before0 = store_bytes()
versions, lines = [read(p)], []
for i in range(10):
    append(p, os.urandom(300 << 10))
    os.utime(p, ns=(int((T - 3600 + i) * 1e9),) * 2)
    line, gp = change_line(p, fd, hk)
    lines.append(line)
    versions.append(read(p))
check("grow: every append is grown, never copied whole", all(x is not None for x in lines),
      "grown=%d of 10" % sum(1 for x in lines if x))
check("grow: every line is marked gr and says the old size as bs",
      all(x and x.get("gr") == 1 and x["bs"] == len(versions[k]) for k, x in enumerate(lines)))
check("grow: the standing picture is the file as it is now", read(shd_of(hk)) == read(p))
final = len(versions[-1])
cost = store_bytes()
check("grow: the store holds about one copy of the file, not eleven",
      cost <= final + (1 << 20), "store=%d file=%d (whole copies would be about %d)" % (cost, final, sum(map(len, versions))))
check("grow control: whole copies at each append would have cost over 5 times the file",
      sum(map(len, versions)) > 5 * final)
objs = [daemon.obj_path(x["before"]) for x in lines if x]
inos = {os.stat(MNT + "/.sk/" + o).st_ino for o in objs} | {os.stat(shd_of(hk)).st_ino}
check("grow: the line's copies and the picture are one file on the disk", len(inos) == 1, "inodes=%d" % len(inos))
check("grow: each line's copy holds its version as its first bs bytes",
      all(read(MNT + "/.sk/" + daemon.obj_path(x["before"]))[:x["bs"]] == versions[k] for k, x in enumerate(lines)))
os.close(fd)

# ---- 2. go back to before the 4th append: exactly that version
pick = lines[3:]
stripped = [dict(x, gr=None) for x in pick]
for x in stripped:
    x.pop("gr")
pv = daemon.run_undo(pick, CRED, "test", dry=True)
rows = [x for x in pv.get("plan") or [] if x["path"] == p]
check("grow: the preview says the file ends with that version",
      len(rows) == 1 and rows[0].get("sha256") == hashlib.sha256(versions[3]).hexdigest(), "rows=%s" % rows)
rep = daemon.run_undo(stripped, CRED, "test")
check("grow control: the same lines without gr put back the longer bytes (the check can fail)",
      read(p) != versions[3] and len(read(p)) > len(versions[3]), "len=%d want=%d" % (len(read(p)), len(versions[3])))
rep = daemon.run_undo(pick, CRED, "test")
check("grow: back to before the 4th append: that version, byte for byte, ok",
      rep["ok"] and read(p) == versions[3], "ok=%s len=%d want=%d rows=%s" % (rep["ok"], len(read(p)), len(versions[3]),
                                                                           rep["not_restored"]))
check("grow: the copies of the later lines are still their versions after the go-back",
      all(read(MNT + "/.sk/" + daemon.obj_path(x["before"]))[:x["bs"]] == versions[k] for k, x in enumerate(lines)))

# ---- 3. what is not a growth is copied whole, as before
p2, fd2, hk2 = start("rewritten", BASE)
with open(p2, "r+b") as f:
    f.seek(100000)
    f.write(b"X" * 10)
append(p2, os.urandom(4096))
line, gp = change_line(p2, fd2, hk2)
check("grow: a write inside the old bytes, then an append: not grown", gp is None and S.stats["grow_not_start"] >= 1)
os.close(fd2)

p3, fd3, hk3 = start("cut", BASE)
os.truncate(p3, 1000)
append(p3, os.urandom(BASE + 5000))
line, gp = change_line(p3, fd3, hk3)
check("grow: cut short, then written past the old size: not grown", gp is None)
os.close(fd3)

p4, fd4, hk4 = start("shared", BASE)
os.link(shd_of(hk4), MNT + "/.sk/tmp/other-name")
append(p4, os.urandom(4096))
line, gp = change_line(p4, fd4, hk4)
check("grow: a picture with a name that is not one of its own grow lines: not grown",
      gp is None and S.stats["grow_refused"] >= 1)
os.close(fd4)

p5, fd5, hk5 = start("busy", BASE)
append(p5, os.urandom(4096))
real_tail = daemon._copy_tail


def tail_then_write(src, pfd, frm, to):
    real_tail(src, pfd, frm, to)
    append(p5, b"late")


daemon._copy_tail = tail_then_write
old5 = S.shadow.get(hk5)
line, gp = change_line(p5, fd5, hk5)
daemon._copy_tail = real_tail
check("grow: written while its tail was copied: not grown, the picture cut back, no second name left",
      gp is None and os.path.getsize(shd_of(hk5)) == BASE and S.shadow.get(hk5) == old5
      and os.stat(shd_of(hk5)).st_nlink == 1, "size=%d nlink=%d" % (os.path.getsize(shd_of(hk5)), os.stat(shd_of(hk5)).st_nlink))
os.close(fd5)

# ---- 4. a picture taken (a rewrite, a delete) is no longer grown
p6, fd6, hk6 = start("taken", BASE)
append(p6, os.urandom(4096))
line, gp = change_line(p6, fd6, hk6)
b = daemon.take_shadow(FS, hk6)
check("grow: taking the picture forgets its grow count", gp is not None and hk6 not in S.grow)
os.close(fd6)

# ---- 5. past GROW_FULL_CMP only probes are compared: the line says gs (the honest limit)
daemon.GROW_FULL_CMP = 1 << 20
p7, fd7, hk7 = start("probed", BASE)
with open(p7, "r+b") as f:
    f.seek(70000)                      # between the first probe and the second
    f.write(b"Y" * 10)
append(p7, os.urandom(4096))
line, gp = change_line(p7, fd7, hk7)
check("grow limit: a write between two probes is not seen, and the line says so (gs)",
      gp is not None and line.get("gs") == 1 and S.stats["grown_probed"] >= 1)
os.close(fd7)
daemon.GROW_FULL_CMP = 64 << 20

# ---- 6. what lets go of copies counts a shared one as freeing nothing
import inspect
check("grow: relieve never lets go of a name that frees nothing",
      "st.st_nlink > 1" in inspect.getsource(daemon.relieve))

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
