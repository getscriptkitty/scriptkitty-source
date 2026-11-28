#!/usr/bin/env python3
"""Linux engine: a deleted file put back is a file of its own, never the kept copy itself (break test XB3, 26 Nov).
Before: the go-back gave the name back to the store's own kept file (its cur/ name), so the user's file and the
kept copy were one file.  A write in place then changed the kept copy too, and a second go-back to the same
bookmark found "the same file is there" and said it worked, 4 of 4, with the new bytes (limits.html, "Found by the
break test").  Now: a new file is made from the kept copy, and a delete line whose place holds that very file with
another size or modified time puts the kept bytes back as a change line would.
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (name_gone, run_undo, Undoer and DryUndoer, take_shadow, the
diary).  STAND-IN: the disk, as tests/dblines/check-putback-linux.py (a tiny FS object over a temp folder).
Checks printed: kept_copy_*, each with its control (the old rule put back: the same steps say it worked with the
wrong bytes).  NOT covered: a real fanotify write (the daemon's own change line is made here the way it makes it),
btrfs or xfs clones (the clone path is the same code as the copy), a write that puts both the size and the modified
time back exactly (that write is not seen here; it is seen by fanotify on a real disk)."""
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
W = tempfile.mkdtemp(prefix="kcl.")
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
GOOD = os.urandom(100000)          # the bookmark's bytes: over 64 KB, a file the daemon keeps by a second name
JUNK = os.urandom(70000)           # what an agent writes over the put-back file: another size
JUNK_SAME = os.urandom(100000)     # the same size, other bytes (only the modified time tells)
SHA_GOOD = hashlib.sha256(GOOD).hexdigest()
OLD_RELINK = lambda e: True        # the rule before 28 Nov: every "c:" put-back gave the kept file its name back
NEW_RELINK = daemon.kept_relink
NEW_MOVED = daemon.Undoer.kept_moved


def read(path):
    with open(path, "rb") as f:
        return f.read()


def said(rep, name):
    return [x for x in rep["not_restored"] if os.path.basename(x["path"]) == name]


def cur_of(hx):
    return "%s/.sk/cur/%s/%s" % (MNT, hx[-2:], hx)


def run(entries, **kw):
    return daemon.run_undo(entries, CRED, "test", **kw)


def deleted(tag):
    """A big file the daemon keeps by a second name, then deleted: returns (place, its delete line, its id)."""
    p = "%s/home/%s.bin" % (MNT, tag)
    with open(p, "wb") as f:
        f.write(GOOD)
    os.utime(p, ns=(int((T - 7200) * 1e9),) * 2)
    st0 = os.stat(p)
    hx = X.handle_of(path=p).hex()
    hk = FS.tag + bytes.fromhex(hx)
    os.link(p, cur_of(hx))
    S.tsig[hk] = (st0.st_size, st0.st_mtime_ns)
    S.files[hk] = (0o100644, UID, os.getgid())
    os.unlink(p)
    D = FS.tag + X.handle_of(path=MNT + "/home")
    S.dirs[D] = [None, MNT + "/home", True, os.stat(MNT + "/home").st_mtime_ns]
    S.names[(D, tag + ".bin")] = hk
    n0 = len(read_j())
    daemon.name_gone(FS, D, tag + ".bin", hk, None)
    line = [x for x in read_j()[n0:] if x["op"] == "delete"][-1]
    return p, line, hx


def put_back(tag, relink=None):
    p, line, hx = deleted(tag)
    daemon.kept_relink = relink or NEW_RELINK
    try:
        rep = run([line])
    finally:
        daemon.kept_relink = NEW_RELINK
    return p, line, hx, rep


def write_in_place(p, data):
    with open(p, "r+b") as f:
        f.write(data)
        f.truncate(len(data))


def second(line, cut_net=False, **kw):
    if cut_net:
        daemon.Undoer.kept_moved = lambda self, e, st, hx: None
    try:
        return run([line], **kw)
    finally:
        daemon.Undoer.kept_moved = NEW_MOVED


# ---- 1. the put-back itself
p, line, hx, rep = put_back("one")
check("kept_copy control-clean: the line is a kept-file delete and the put-back is ok with the bookmark's bytes",
      line.get("obj", "").startswith("c:") and not line.get("drift") and rep["ok"] and rep["restored"] == 1 and read(p) == GOOD,
      "obj=%s ok=%s restored=%s" % (line.get("obj"), rep["ok"], rep["restored"]))
a, b = os.stat(p), os.stat(cur_of(hx))
check("kept_copy: the put-back file is a file of its own, not the kept file under a second name",
      (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino) and a.st_nlink == 1, "same_inode=%s nlink=%s" % (a.st_ino == b.st_ino, a.st_nlink))
write_in_place(p, JUNK)
check("kept_copy: a write in place to the put-back file leaves the kept copy as it was", read(cur_of(hx)) == GOOD)

# ---- 2. the full flow: the daemon's own change line for that write, then the same bookmark again
p, line, hx, rep = put_back("flow")
hk2 = FS.tag + X.handle_of(path=p)
old = S.shadow.get(hk2)
check("kept_copy: the put-back file has its own picture to change from", old is not None and os.path.exists(
    "%s/.sk/shd/%s/%s" % (MNT, hk2[1:].hex()[-2:], hk2[1:].hex())))
b = daemon.take_shadow(FS, hk2)        # what the daemon does when the write comes in (Undoer.change does the same)
n0 = len(read_j())
daemon.journal("change", p, daemon.WHO.me, fs=MNT, h=hk2[1:].hex(), before=b, bs=old[0], bm=old[1], size=len(JUNK), uid=UID)
chg = [x for x in read_j()[n0:] if x["op"] == "change"][-1]
write_in_place(p, JUNK)
rep = run([line, chg])
check("kept_copy: put back, written in place (with its line), back to the same bookmark: the bookmark's bytes, ok",
      rep["ok"] and read(p) == GOOD, "ok=%s same=%s rows=%s" % (rep["ok"], read(p) == GOOD, rep["not_restored"]))

# ---- 3. the write had no line (a missed event): the delete line itself puts the kept bytes back
p, line, hx, rep = put_back("missed")
write_in_place(p, JUNK)
rep = second(line)
check("kept_copy: written in place with no line, back to the same bookmark: the bookmark's bytes, ok, counted",
      rep["ok"] and rep["restored"] == 1 and read(p) == GOOD,
      "ok=%s restored=%s same=%s rows=%s" % (rep["ok"], rep["restored"], read(p) == GOOD, rep["not_restored"]))
p, line, hx, rep = put_back("samesize")
write_in_place(p, JUNK_SAME)
os.utime(p, ns=(int(T * 1e9),) * 2)
rep = second(line)
check("kept_copy: the same size written with no line (only the modified time moved): the bookmark's bytes, ok",
      rep["ok"] and read(p) == GOOD, "ok=%s same=%s" % (rep["ok"], read(p) == GOOD))
p, line, hx, rep = put_back("missedcut")
write_in_place(p, JUNK)
rep = second(line, cut_net=True)
check("kept_copy control: the net cut out, the same missed write comes back ok:true with the agent's bytes (the check can fail)",
      rep["ok"] is True and read(p) == JUNK, "ok=%s" % rep["ok"])

# ---- 4. a put-back made by the old rule (before this fix) and written to since
p, line, hx, rep = put_back("oldrule", relink=OLD_RELINK)
a, b = os.stat(p), os.stat(cur_of(hx))
check("kept_copy control: the old rule gave the kept file itself its name back (the XB3 shape)",
      rep["ok"] and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino), "ok=%s same_inode=%s" % (rep["ok"], a.st_ino == b.st_ino))
write_in_place(p, JUNK)
rep = second(line, cut_net=True)
check("kept_copy control: the old rule, the net cut out: a second go-back says it worked with the new bytes (XB3, 4 of 4)",
      rep["ok"] is True and read(p) == JUNK and read(cur_of(hx)) == JUNK, "ok=%s" % rep["ok"])
p, line, hx, rep = put_back("oldnamed", relink=OLD_RELINK)
write_in_place(p, JUNK)
rep = second(line)
row = said(rep, "oldnamed.bin")
check("kept_copy: a put-back from the old rule, written since: the second go-back is ok:false and names the file",
      rep["ok"] is False and len(row) == 1 and "kept file itself" in row[0]["why"], "ok=%s rows=%s" % (rep["ok"], row))
check("kept_copy: that row never says it is back", row and " back " not in (" " + row[0]["why"].replace("put back by", "") + " "))

# ---- 5. nothing written: nothing to do, and no false row
p, line, hx, rep = put_back("clean")
rep = second(line)
check("kept_copy control-clean: put back, nothing written, the same bookmark again: ok, the bytes as they are",
      rep["ok"] and not rep["not_restored"] and read(p) == GOOD, "ok=%s rows=%s" % (rep["ok"], rep["not_restored"]))

# ---- 6. the preview says what the go-back will do
p, line, hx, rep = put_back("dry")
write_in_place(p, JUNK)
rep = second(line, dry=True)
rows = [x for x in rep.get("plan") or [] if x["path"] == p]
check("kept_copy: the preview of that go-back says this file ends with the bookmark's bytes, and writes nothing",
      len(rows) == 1 and rows[0].get("sha256") == SHA_GOOD and read(p) == JUNK, "rows=%s" % rows)
rep = second(line, dry=True, cut_net=True)
rows = [x for x in rep.get("plan") or [] if x["path"] == p and x.get("sha256") == SHA_GOOD]
check("kept_copy control: the net cut out, the preview does not say so", not rows, "rows=%s" % rows)

shutil.rmtree(W, ignore_errors=True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
sys.exit(1 if fails else 0)
