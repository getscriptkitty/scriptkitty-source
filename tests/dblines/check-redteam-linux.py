#!/usr/bin/env python3
"""Linux engine: the red-team holes R2, R3 (and R4), R7 and R8 (scriptkitty-design from-pi/redteam-20261127-DRAFT-1645.md,
VM 115, 26 Nov) are shut.

R3: a go-back request carrying a made-up "promise" made the root service measure ANY path after the go-back and tell an
  ordinary user whether it was there and the first 12 hex digits of its SHA-256 (/etc/shadow, a file in another user's
  0700 folder); R4: the same token naming /proc/kmsg left the main loop stuck in that read.  Now a promise is signed by
  the service for one caller, and a place is measured only where that caller could have looked by hand, by what was
  opened, without following a link and without waiting.
R7/R8: during a go-back the caller renamed another user's file onto the name the service was about to put back (a read
  lease made its open wait); the retry opened that file, wrote the caller's bytes into it and kept its own bytes as the
  caller's, which a second go-back handed to the caller.  Now the file opened must be the very file looked at.  The
  same holds for a permission or owner put back (attr).
R2: an ordinary user sent bytes with no line ending to the socket; the service read without a cap until its watchdog
  killed it.  Now a request is one line of at most REQ_MAX bytes, within REQ_SECS, and one user has at most CONN_PER_UID
  requests open at once.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (handle_ctl "undo", promise_token/read/measure/ctl, Undoer.change
and attr, serve_one, read_request), on the harness of tests/dblines/check-back-promise-linux.py (a temp folder as the
disk).  STAND-IN: the other user is a made-up uid with no access (cred), and their file is a file of ours made unreadable
to that uid; the lease wait is lease_drop renaming the other file onto the name (where the real attack's rename lands);
the socket is a socketpair.
CONTROL: the same checks on BASE's skd (default c7a3384, SK_RT_BASE) fail r3_*, r7_* and r2_* (it measures the secret,
writes into the swapped-in file, reads past the cap).
"""
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time, base64, zlib

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TREE = os.environ.get("SK_RT_TREE") or R
sys.path.insert(0, TREE + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]
CONTROL = bool(os.environ.get("SK_RT_TREE"))


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="redteam.")
os.chmod(W, 0o755)                         # so the made-up user can pass through to the folders a user could list
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/home"
os.makedirs(H)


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
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
OTHER = (UID + 4242, [GID + 4242])           # an ordinary user who is not the owner of anything here
CLOCK = [time.time() - 600]
S.started = CLOCK[0] - 1000


def wr(p, data, mode=0o644):
    with open(p, "wb") as f:
        f.write(data)
    os.chmod(p, mode)


def hx_of(path):
    return X.handle_of(path=path).hex()


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def sha12(p):
    import hashlib
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:12]


# the other user's secrets: a 0600 file in a 0700 folder, and a name in it
SEC = H + "/victim"
os.makedirs(SEC)
wr(SEC + "/creds-SECRETNAME.txt", b"hunter2-the-real-password\n", 0o600)
os.chmod(SEC, 0o700)
SECRET = SEC + "/creds-SECRETNAME.txt"
OPEN_SEC = H + "/open-but-0600.txt"           # in a folder the caller can list, but not theirs to read
wr(OPEN_SEC, b"not yours\n", 0o600)
T = CLOCK[0] + 0.5
CLOCK[0] += 1


def forged(paths, ver="p1", uid=None, only="/nonexistent-rt"):
    raw = json.dumps({"v": 1, "t": float(T), "only": only, "u": 0, "w": uid, "p": {p: "f:0000000000000000" for p in paths}},
                     separators=(",", ":"), sort_keys=True)
    return ver + "." + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip("=")


def back(cred, tok, only="/nonexistent-rt", t=None):
    req = {"cmd": "back", "t": T if t is None else t, "only": only, "promise": tok}
    return daemon.handle_ctl("undo", (req, cred))


def told(rep, *secrets):
    text = json.dumps(rep.get("differs") or [])
    return [s for s in secrets if s in text]


# ---- R3
rep = back(OTHER, forged([SECRET, OPEN_SEC, "/etc/shadow"]))
t = told(rep, sha12(SECRET), sha12(OPEN_SEC), "creds-SECRETNAME", "open-but-0600")
check("r3_forged_unsigned: a made-up promise (old shape) tells an ordinary user nothing of other places", not t,
      "told: %s; differs: %s" % (t, rep.get("differs")))
rep = back(OTHER, forged([SECRET, OPEN_SEC], ver="p2") + ".00000000000000000000000000000000")
t = told(rep, sha12(SECRET), sha12(OPEN_SEC), "creds-SECRETNAME")
check("r3_forged_signature: a promise with a made-up signature is not read, and the reply says it was not checked",
      not t and bool(rep.get("promise_unchecked")), "told %s; %s" % (t, rep.get("promise_unchecked")))
tok_other = None
if hasattr(daemon, "PROMISE_KEY"):
    tok_other = daemon.promise_token(T, "/nonexistent-rt", 0, [], [SECRET], [], uid=UID + 1)
    rep = back(OTHER, tok_other)
    check("r3_someone_elses: a real promise made for another user is not read for this one",
          not rep.get("differs") and bool(rep.get("promise_unchecked")), "%s" % rep.get("differs"))
    # a real one of this caller's own, naming places it cannot look at: nothing is said of them
    tok_own = daemon.promise_token(T, "/nonexistent-rt", 0, [{"path": SECRET, "after": "file", "sha256": "0" * 64},
                                                              {"path": OPEN_SEC, "after": "file", "sha256": "0" * 64}],
                                   [], [], uid=OTHER[0])
    rep = back(OTHER, tok_own)
    t = told(rep, sha12(SECRET), sha12(OPEN_SEC), "creds-SECRETNAME", "open-but-0600")
    check("r3_own_but_not_theirs: even a real promise of the caller's own measures only what they could read by hand",
          not t and not rep.get("promise_unchecked"), "told %s; %s" % (t, rep))
else:
    check("r3_someone_elses: a real promise made for another user is not read for this one", False, "no signing here")
    check("r3_own_but_not_theirs: even a real promise of the caller's own measures only what they could read by hand",
          False, "no signing here")
m = daemon.promise_measure
try:
    got = (m(SECRET, OTHER), m(OPEN_SEC, OTHER), m(H + "/missing-x", OTHER), m(SEC + "/nope", OTHER))
except TypeError:
    got = (m(SECRET), m(OPEN_SEC), m(H + "/missing-x"), m(SEC + "/nope"))
check("r3_measure_as_caller: a 0600 file in a 0700 folder, a 0600 file, a missing name, a guessed name in the 0700 folder",
      got == (None, None, "n", None), "%s" % (got,))
fifo = H + "/a-fifo"
os.mkfifo(fifo)
link = H + "/link-to-secret"
os.symlink(SECRET, link)
try:
    g2 = (m(fifo, (0, [0])), m(link, (0, [0])))
except TypeError:
    g2 = (m(fifo), m(link))
check("r4_measure_never_waits_or_follows: a FIFO is 'o', a link is 'o' (not the file it points at)", g2 == ("o", "o"), "%s" % (g2,))

# the legit flow still works: the caller's own file, their own promise (tests/dblines/check-back-promise-linux.py has it all)
mine = H + "/mine.txt"
wr(mine, b"v1 mine\n")
before = FS.pack_put(b"v0 mine\n")
CLOCK[0] = max(CLOCK[0], T + 1)
line("change", mine, h=hx_of(mine), before=before, uid=UID, size=8)
if hasattr(daemon, "PROMISE_KEY"):
    tok = daemon.promise_token(T, H, 0, [{"path": mine, "after": "file", "sha256": "f" * 64}], [], [], uid=UID)
    rep = back(CRED, tok, only=H)
    d = rep.get("differs") or []
    check("r3_own_still_checked: the caller's own promise is checked against their own file", any("mine.txt" in x["say"] for x in d)
          and not rep.get("promise_unchecked"), "%s" % rep)

# ---- R7 / R8: the name swapped between the look and the open
VIC = H + "/team"
os.makedirs(VIC)
target = VIC + "/f.txt"
wr(target, b"mallory before\n")
mb = FS.pack_put(b"mallory original\n")
line("change", target, h=hx_of(target), before=mb, uid=UID, size=15)
victim_name = VIC + "/victim-600.txt"
VICTIM_BYTES = b"victim private bytes 0123456789\n"
wr(victim_name, VICTIM_BYTES, 0o600)
victim_ino = os.stat(victim_name).st_ino
swapped = []


def swap(*a, **k):
    if not swapped and os.path.exists(victim_name):
        os.rename(victim_name, target)         # what the caller does while the lease makes the service's open wait
        swapped.append(1)


daemon.lease_drop = swap
T2 = CLOCK[0] - 0.5
rep = daemon.handle_ctl("undo", ({"cmd": "back", "t": T2, "only": VIC}, CRED))
daemon.lease_drop = lambda *a, **k: None
now = open(target, "rb").read() if os.path.exists(target) else None
ino = os.stat(target).st_ino if os.path.exists(target) else None
check("r7_swap_refused: the other user's file swapped onto the name keeps its bytes, and the go-back names the file",
      bool(swapped) and ino == victim_ino and now == VICTIM_BYTES
      and any(x.get("path") == target for x in rep.get("not_restored") or []),
      "swapped=%s, bytes now %r, not_restored %s" % (bool(swapped), now, rep.get("not_restored")))
kept_victim = [e for e in read_j() if e.get("path") == target and e.get("op") == "change" and e.get("n", 0) > 0
               and e.get("before") and (FS.packs.get(e["before"]) == VICTIM_BYTES)]
check("r8_nothing_kept_as_theirs: no diary line keeps the other user's bytes under the caller's name", not kept_victim,
      "%s" % kept_victim)

# attr: a permission put back on a swapped-in file
af = VIC + "/mode.txt"
wr(af, b"x", 0o644)
line("attr", af, h=hx_of(af), before=[0o100666, UID, GID], after=[0o100644, UID, GID], uid=UID)
other2 = VIC + "/victim-mode.txt"
wr(other2, b"y", 0o600)
o2ino = os.stat(other2).st_ino
real_same = daemon.Undoer.same
did = []


def same_then_swap(self, e, hx):
    r = real_same(self, e, hx)
    if e.get("path") == af and not did:
        os.rename(other2, af)
        did.append(1)
    return r


daemon.Undoer.same = same_then_swap
rep = daemon.handle_ctl("undo", ({"cmd": "back", "t": CLOCK[0] - 0.5, "only": VIC}, CRED))
daemon.Undoer.same = real_same
st = os.stat(af)
check("r7_attr_swap_refused: a permission put back never lands on a file swapped onto the name",
      bool(did) and st.st_ino == o2ino and st.st_mode & 0o777 == 0o600, "mode now %o, ino ok %s" % (st.st_mode & 0o777, st.st_ino == o2ino))

# ---- R2: the socket
class AsUser:
    """The service's end of a socketpair, but saying the peer is a given user (a socketpair's peer is this process)."""
    def __init__(self, s, uid):
        self._s, self._uid = s, uid

    def getsockopt(self, level, opt, *a):
        if level == socket.SOL_SOCKET and opt == socket.SO_PEERCRED:
            import struct
            return struct.pack("3i", os.getpid(), self._uid, self._uid)
        return self._s.getsockopt(level, opt, *a)

    def __getattr__(self, k):
        return getattr(self._s, k)


def ask_raw(data, close_write=True, wait=10.0, uid=None):
    a, b = socket.socketpair()
    th = threading.Thread(target=daemon.serve_one, args=(b if uid is None else AsUser(b, uid),), daemon=True)
    th.start()
    sent = [0]

    def feed():
        try:
            for i in range(0, len(data), 1 << 16):
                a.sendall(data[i:i + (1 << 16)])
                sent[0] = i + (1 << 16)
            if close_write:
                a.shutdown(socket.SHUT_WR)
        except OSError:
            pass
    ft = threading.Thread(target=feed, daemon=True)
    ft.start()
    a.settimeout(wait)
    buf = b""
    t0 = time.time()
    try:
        while not buf.endswith(b"\n"):
            d = a.recv(65536)
            if not d:
                break
            buf += d
    except OSError:
        pass
    a.close()
    return buf, time.time() - t0, sent[0]


# serve_one asks SO_PEERCRED of a socketpair: that is this process, this user
cap = getattr(daemon, "REQ_MAX", 4 << 20)
big = b"x" * (cap + (8 << 20))
out, secs, sent = ask_raw(big)
check("r2_no_line_ending_capped: a request with no line ending, past the cap, is answered 'too long' and not read whole",
      b"too long" in out and sent < len(big), "answer %r after %.1f s, %d of %d bytes taken" % (out[:120], secs, sent, len(big)))
old_secs = getattr(daemon, "REQ_SECS", None)
daemon.REQ_SECS = 1.0
a, b = socket.socketpair()
th = threading.Thread(target=daemon.serve_one, args=(b,), daemon=True)
th.start()
a.sendall(b'{"cmd": "status"')                    # and then nothing more, never a line ending
a.settimeout(8.0)
try:
    out = a.recv(65536)
except OSError:
    out = b""
a.close()
if old_secs is not None:
    daemon.REQ_SECS = old_secs
check("r2_slow_request_timed_out: a request that never ends is answered within its time limit", b"did not arrive" in out, "%r" % out[:160])
if hasattr(daemon, "_CONNS"):
    daemon._CONNS[OTHER[0]] = daemon.CONN_PER_UID
    out, secs, sent = ask_raw(b'{"cmd": "status"}\n', uid=OTHER[0])
    daemon._CONNS.clear()
else:
    out = b""
check("r2_per_user_cap: past CONN_PER_UID open requests from one user, the next is told so", b"already answering" in out, "%r" % out[:160])
out, secs, sent = ask_raw(b'{"cmd": "status"}\n')
check("r2_ordinary_request_works: an ordinary one-line request is answered as before", out.startswith(b"{") and b'"ok"' in out,
      "%r" % out[:160])

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)

if not CONTROL:
    base = os.environ.get("SK_RT_BASE", "c7a3384")
    d = tempfile.mkdtemp(prefix="redteam-base.")
    a = subprocess.run("git -C %s archive %s skd | tar -x -C %s" % (R, base, d), shell=True, capture_output=True, text=True)
    if a.returncode != 0 or not os.path.exists(d + "/skd/daemon.py"):
        print("skip CONTROL: could not take %s's skd here (%s); run with SK_RT_BASE=<a commit before the fix>"
              % (base, a.stderr.strip()[:160]))
        shutil.rmtree(d, ignore_errors=True)
        sys.exit(1 if fails else 0)
    r = subprocess.run([sys.executable, os.path.abspath(__file__)], env=dict(os.environ, SK_RT_TREE=d), capture_output=True,
                       text=True, timeout=600)
    want = ["r3_forged_unsigned", "r3_measure_as_caller", "r7_swap_refused", "r7_attr_swap_refused", "r2_no_line_ending_capped"]
    failed = [ln.split(":")[0][5:] for ln in r.stdout.splitlines() if ln.startswith("FAIL ")]
    miss = [w for w in want if w not in failed]
    print(("ok   " if not miss else "FAIL ") + "CONTROL: %s fails %s" % (base, ", ".join(want))
          + ("" if not miss else "; it passed %s:\n%s" % (miss, r.stdout[-1500:])))
    shutil.rmtree(d, ignore_errors=True)
    if miss:
        fails.append("CONTROL")
sys.exit(1 if fails else 0)
