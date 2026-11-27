#!/usr/bin/env python3
"""Linux engine: red-team finding 4 is shut (scriptkitty-design from-pi/redteam-20261127.md, "Names of deleted files
inside other people's private folders").

Finding 4: as mallory, after another user ran `rm -rf ~/private/medical-HIDDEN`, a go-back with "only" (the folder,
"/home/victim" or "/") and "dry": true listed the full path of every deleted file and subfolder, each with "the folder it
was in is gone"; only the top folder was counted as "(1 more in a folder you cannot open)".  The same request with no
"only" named none of them: there those changes are somebody else's and are left alone, unnamed.  "only" sets nobody's
changes aside, so each put-back is tried and its failure was named without asking whether the caller may see the name.
Now a place the go-back could not put back is named only where the caller may be told the names on its diary line
(line_seen, decision P2), or when it was the caller's own and its nearest folder still there is one they can list.

Checks ([control fails]: fails on the skd before the fix):
 f4_only_folder_dry       mallory, dry, "only" the victim's folder: none of the 5 planted names, and the count says
                          there are more in folders mallory cannot open.  [control fails]
 f4_only_root_dry         the same with "only": "/".  [control fails]
 f4_only_folder_real      the same go-back for real: none of the names, and nothing of the victim's is written back.
                          [control fails]
 f4_no_only               mallory with no "only": none of the names (held before the fix too).
 f4_owner_preview         the victim's own preview of the same go-back still names the files it puts back.
 f4_owner_failure_named   the victim's own files that cannot be put back (a file now stands where their folder was) are
                          still named, each with its reason (held before the fix too).

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", run_undo, Undoer and DryUndoer, can_list,
line_seen).  STAND-IN: the disk is a temp folder (the harness of tests/dblines/check-redteam-linux.py); the victim is
this process's own uid and mallory a made-up uid with no access (cred); the diary lines are written the way the
watcher writes them.
CONTROL: the same checks on the skd from before the commit that brought fail_row in (found with git log -S, or
SK_F4_BASE) fail f4_only_folder_dry, f4_only_root_dry and f4_only_folder_real.
"""
import json, os, shutil, subprocess, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_F4_TREE") or R
sys.path.insert(0, TREE + "/skd")
sys.dont_write_bytecode = True
import daemon
import sysx as X

fails, NOK = [], [0]
CONTROL = bool(os.environ.get("SK_F4_TREE"))


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="redteam-f4.")
os.chmod(W, 0o755)                         # so the made-up user can pass through to the folders a user could list
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.chmod(MNT, 0o755)
H = MNT + "/home"
os.makedirs(H)
os.chmod(H, 0o755)


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    root, hidden, idx, size = MNT + "/.sk", False, 0, 1 << 40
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
daemon.log = lambda *a, **k: None
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
VICTIM = (UID, [GID])                        # the owner of everything here
MALLORY = (UID + 4242, [GID + 4242])         # an ordinary user who owns nothing here and is in none of its groups
CLOCK = [time.time() - 600]
S.started = CLOCK[0] - 1000
NEXT = [100]


def wr(p, data, mode=0o644):
    with open(p, "wb") as f:
        f.write(data)
    os.chmod(p, mode)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    with open("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), "wb") as f:
        f.write(data)
    return "o:" + oid


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def meta(p):
    st = os.lstat(p)
    return [st.st_mode, st.st_uid, st.st_gid]


def wreck(top):
    """rm -rf top, written to the diary the way the watcher writes it: deepest first, each file with its kept copy."""
    for d, dirs, fl in sorted(os.walk(top), key=lambda x: -len(x[0])):
        for n in fl:
            p = os.path.join(d, n)
            data = open(p, "rb").read()
            m, h, ob = meta(p), X.handle_of(path=p).hex(), keep(data)
            os.unlink(p)
            line("delete", p, h=h, obj=ob, meta=m, size=len(data))
        m, h = meta(d), X.handle_of(path=d).hex()
        os.rmdir(d)
        line("rmdir", d, h=h, meta=m)


# the victim's home: 0700, and in it a private folder with a tree of planted names
VIC = H + "/victim"
TOP = VIC + "/private/medical-HIDDEN1"
os.makedirs(TOP + "/scans-HIDDEN2")
wr(TOP + "/diagnosis-HIDDEN3.txt", b"not mallory's to know\n", 0o600)
wr(TOP + "/scans-HIDDEN2/mri-HIDDEN4.dcm", b"\x00" * 300, 0o600)
wr(TOP + "/scans-HIDDEN2/letter-HIDDEN5.pdf", b"%PDF-1.4 x\n", 0o600)
os.chmod(VIC + "/private", 0o700)
os.chmod(VIC, 0o700)
PLANTED = ["medical-HIDDEN1", "scans-HIDDEN2", "diagnosis-HIDDEN3", "mri-HIDDEN4", "letter-HIDDEN5"]
# the victim's own second tree, for the owner's failure check
OWN = H + "/own"
os.makedirs(OWN + "/proj")
os.chmod(OWN, 0o755)
wr(OWN + "/proj/a-own.txt", b"own a\n")
wr(OWN + "/proj/b-own.txt", b"own b\n")
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
os.chmod(VIC, 0o755)                         # (this process is the victim: it reaches in to wreck, then closes it again)
os.chmod(VIC + "/private", 0o755)
wreck(TOP)
os.chmod(VIC + "/private", 0o700)
os.chmod(VIC, 0o700)
wreck(OWN + "/proj")
wr(OWN + "/proj", b"a file where the folder was\n")   # the victim's own folder cannot come back: a file holds its name


def back(cred, **kw):
    req = dict({"cmd": "back", "t": T}, **kw)
    return daemon.handle_ctl("undo", (req, cred))


def leaked(rep):
    text = json.dumps(rep)
    return [n for n in PLANTED if n in text]


def counted(rep):
    return any("folder" in str(x.get("path")) and "cannot open" in str(x.get("path")) for x in rep.get("not_restored") or [])


rep = back(MALLORY, only=VIC, dry=True)
lk = leaked(rep)
check("f4_only_folder_dry [control fails]: mallory's preview with \"only\" the victim's folder names none of the 5 "
      "planted names, and counts them", not lk and counted(rep),
      "named %s; not_restored %s" % (lk, json.dumps(rep.get("not_restored"))[:600]))

rep = back(MALLORY, only="/", dry=True)
lk = leaked(rep)
check("f4_only_root_dry [control fails]: the same with \"only\": \"/\"", not lk and counted(rep),
      "named %s; not_restored %s" % (lk, json.dumps(rep.get("not_restored"))[:600]))

rep = back(MALLORY, only=VIC)
lk = leaked(rep)
os.chmod(VIC, 0o755)
os.chmod(VIC + "/private", 0o755)
wrote = os.path.lexists(TOP)
os.chmod(VIC + "/private", 0o700)
os.chmod(VIC, 0o700)
check("f4_only_folder_real [control fails]: the same go-back for real names none of them and writes nothing of the "
      "victim's back", not lk and not wrote and counted(rep),
      "named %s; wrote %s; not_restored %s" % (lk, wrote, json.dumps(rep.get("not_restored"))[:600]))

rep = back(MALLORY, dry=True)
lk = leaked(rep)
check("f4_no_only: mallory's preview with no \"only\" names none of them (held before the fix too)", not lk,
      "named %s" % lk)

rep = back(VICTIM, only=VIC, dry=True)
plan = json.dumps(rep.get("plan") or [])
check("f4_owner_preview: the victim's own preview of that folder still names what it puts back",
      all(n in plan for n in PLANTED), "plan %s" % plan[:600])

rep = back(VICTIM, only=OWN, dry=True)
nr = {os.path.basename(str(x.get("path"))): x.get("why") for x in rep.get("not_restored") or []}
check("f4_owner_failure_named: the victim's own files that cannot come back (a file holds their folder's name) are "
      "still named, each with its reason (held before the fix too)",
      "a-own.txt" in nr and "b-own.txt" in nr and all(nr.get(n) for n in ("a-own.txt", "b-own.txt")),
      "not_restored %s" % json.dumps(rep.get("not_restored"))[:600])

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
for p in (VIC + "/private", VIC):
    try:
        os.chmod(p, 0o755)
    except OSError:
        pass
shutil.rmtree(W, ignore_errors=True)

if not CONTROL:
    base = os.environ.get("SK_F4_BASE")
    if not base:
        g = subprocess.run(["git", "-C", R, "log", "--format=%H", "--reverse", "-S", "def fail_row(e, why)", "--",
                            "skd/daemon.py"], capture_output=True, text=True)
        intro = g.stdout.split() if g.returncode == 0 else []
        base = (intro[0] + "~1") if intro else None
    if not base:
        print("skip CONTROL: no git history here to find the skd before the fix; run with SK_F4_BASE=<a commit before it>")
        sys.exit(1 if fails else 0)
    d = tempfile.mkdtemp(prefix="redteam-f4-base.")
    a = subprocess.run("git -C %s archive %s skd | tar -x -C %s" % (R, base, d), shell=True, capture_output=True, text=True)
    if a.returncode != 0 or not os.path.exists(d + "/skd/daemon.py"):
        print("skip CONTROL: could not take %s's skd here (%s)" % (base, a.stderr.strip()[:160]))
        shutil.rmtree(d, ignore_errors=True)
        sys.exit(1 if fails else 0)
    r = subprocess.run([sys.executable, os.path.abspath(__file__)], env=dict(os.environ, SK_F4_TREE=d), capture_output=True,
                       text=True, timeout=600)
    want = ["f4_only_folder_dry", "f4_only_root_dry", "f4_only_folder_real"]
    failed = [ln.split(":")[0][5:].split(" ")[0] for ln in r.stdout.splitlines() if ln.startswith("FAIL ")]
    miss = [w for w in want if w not in failed]
    print(("ok   " if not miss else "FAIL ") + "CONTROL: %s fails %s" % (base, ", ".join(want))
          + ("" if not miss else "; it passed %s:\n%s" % (miss, r.stdout[-1500:])))
    shutil.rmtree(d, ignore_errors=True)
    if miss:
        fails.append("CONTROL")
sys.exit(1 if fails else 0)
