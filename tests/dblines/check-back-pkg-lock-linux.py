#!/usr/bin/env python3
"""Linux engine: a root, whole-disk go-back holds dpkg's own locks for its whole length, waits up to 60 s for a package
install that is running (and says so while it waits), and past that goes back over everything except /var/lib/dpkg and
/var/lib/apt, saying which were left alone and why [a build call, decided 23 Nov 2026].

Found on a real Linux (VM 119, round 10 run 4; tests/agent/real/real-runs/linux-dpkg-20261123/FACTS.md): a dpkg that
started partway through `sudo sk back mN` read a half-put-back /var/lib/dpkg/status and wrote one of 790 bytes.

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (PkgLocks, pkg_back, pkg_left_row, request's routing, handle_ctl
"undo" with its leave-out, run_undo, serve_one's interim lines, promise_ctl's reasons), skd/cli.py (call with notes,
cmd_back, print_report), real child processes that take the locks with lockf (fcntl F_SETLK record locks, the kind dpkg
and apt take) and that are named "dpkg".
STAND-IN: the disk (a temp folder, the harness of check-back-held-reply-linux.py) and the watcher (diary lines written the
way it writes them); dpkg's lock files and folders are temp paths (daemon.PKG_LOCKS / PKG_DIRS); the root check in
request() is passed uid 0 while the go-back itself runs as this user (daemon.ctl -> handle_ctl with this user's cred).
The real dpkg/apt runs are tests/agent/real/real-runs/linux-dpkg-20261123/DECISION.md (VM 119).
CONTROL: the parent d093cbf has no PkgLocks / pkg_back: this check fails at its first check there, "0 ok, 1 FAIL"
(tests/pkg-lock-control-20261123.txt).  Inside: plain_lock_control shows the trap the lock kind avoids."""
import argparse, contextlib, hashlib, io, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, R + "/skd")
sys.dont_write_bytecode = True
import daemon
import sysx as X
import cli

NOK, fails = [0], []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


if not hasattr(daemon, "PkgLocks"):
    check("has_pkg_locks: skd/daemon.py has PkgLocks", False)
    print("%d ok, %d FAIL" % (NOK[0], len(fails)))
    sys.exit(1)

W = tempfile.mkdtemp(prefix="pkglock.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
H = MNT + "/root"
os.makedirs(H)
os.makedirs(H + "/var/lib/dpkg/updates")
os.makedirs(H + "/var/lib/apt")
daemon.PKG_LOCKS = (H + "/var/lib/dpkg/lock-frontend", H + "/var/lib/dpkg/lock")
daemon.PKG_DIRS = (H + "/var/lib/dpkg", H + "/var/lib/apt")
LOCKS = daemon.PKG_LOCKS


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
daemon.adapters = None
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
for f in ("lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
    setattr(daemon, f, lambda *a, **k: None)
UID, GID = os.getuid(), os.getgid()
CRED = (UID, [GID])
NEXT = [100]
hx_of = lambda p: X.handle_of(path=p).hex()


def wr(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def keep(data):
    oid = "k%d" % NEXT[0]
    NEXT[0] += 1
    wr("%s/.sk/obj/%s/%s" % (MNT, oid[-2:], oid), data)
    return "o:" + oid


CLOCK = [time.time() - 3000]
S.started = CLOCK[0] - 1000


def line(op, path, **kw):
    CLOCK[0] += 1.0
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def sha(p):
    try:
        return hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


# ---- the lock looks, from another process, the way dpkg looks (lockf = fcntl F_SETLK record lock)
PROBE = ("import fcntl, os, sys\n"
         "out = []\n"
         "for p in sys.argv[1:]:\n"
         "    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o640)\n"
         "    try:\n"
         "        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
         "        out.append('free')\n"
         "    except OSError:\n"
         "        out.append('held')\n"
         "    os.close(fd)\n"
         "print(' '.join(out))\n")


def probe():
    return subprocess.run([sys.executable, "-c", PROBE] + list(LOCKS), capture_output=True, text=True, timeout=30).stdout.strip()


# a stand-in dpkg run: a program named "dpkg" that takes lock-frontend then lock, says "ready", holds them N s
DPKG = W + "/bin/dpkg"
wr(DPKG, ("import fcntl, os, sys, time\n"
          "fds = []\n"
          "for p in %r:\n"
          "    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o640)\n"
          "    fcntl.lockf(fd, fcntl.LOCK_EX)\n"
          "    fds.append(fd)\n"
          "print('ready', flush=True)\n"
          "time.sleep(float(os.environ['HOLD']))\n" % (list(LOCKS),)).encode())


def dpkg_running(hold):
    p = subprocess.Popen([sys.executable, DPKG, "-i", "/root/sk-race-test.deb"], stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, HOLD=str(hold)))
    assert p.stdout.readline().strip() == "ready"
    return p


# ================================================================== 1. the lock itself
lk = daemon.PkgLocks()
taken, who, waited = lk.take(1.0)
check("takes_both: with nothing running, both locks are taken at once, and a dpkg-style lock from another process is refused "
      "on both", taken and who is None and waited == 0.0 and probe() == "held held", "taken %s, probe %r" % (taken, probe()))
fd = os.open(LOCKS[0], os.O_RDONLY)
os.close(fd)                          # what the service does all day with descriptors the kernel hands it
check("survives_other_close: the service opening and closing the lock file again does not let the lock go (an open-file-"
      "description lock, OFD %s)" % daemon.PkgLocks.OFD, probe() == "held held", probe())
lk.drop()
check("drop_frees: after the go-back both locks are free again", probe() == "free free", probe())

bh = daemon.PkgLocks.better_holder
named = "dpkg -i /root/sk-race-test.deb, program number 41"
check("holder_keeps_name: a holder seen bare while it exits ('program number 41') keeps the name already seen for it; a "
      "different program, a first sighting or a named sighting still replaces it, and nothing seen keeps what was",
      bh(named, "program number 41") == named and bh(named, "program number 42") == "program number 42"
      and bh(None, "program number 41") == "program number 41" and bh("program number 41", named) == named
      and bh(named, None) == named and bh("dpkg, program number 141", "program number 41") == "program number 41",
      "%r" % [bh(named, "program number 41"), bh("dpkg, program number 141", "program number 41")])

if daemon.PkgLocks.OFD:
    daemon.PkgLocks.OFD = False
    lk = daemon.PkgLocks()
    lk.take(1.0)
    before = probe()
    fd = os.open(LOCKS[0], os.O_RDONLY)
    os.close(fd)
    after = probe()
    lk.drop()
    daemon.PkgLocks.OFD = True
    check("plain_lock_control: a plain fcntl record lock held by the service IS let go when it closes another descriptor of "
          "the same file (held before, free after on lock-frontend): the trap the OFD lock avoids",
          before == "held held" and after.startswith("free"), "before %r, after %r" % (before, after))

notes = []
p = dpkg_running(1.5)
lk = daemon.PkgLocks()
t0 = time.monotonic()
taken, who, waited = lk.take(10.0, notes.append)
el = time.monotonic() - t0
held_now = probe()
lk.drop()
p.wait()
check("waits_and_says: a dpkg holding the locks for 1.5 s is waited for (taken after %.1f s), and it is said once, plainly, "
      "naming it" % el,
      taken and 1.0 <= waited <= 5.0 and held_now == "held held"
      and notes == ["A package install is running (dpkg -i /root/sk-race-test.deb, program number %d); going back as soon as "
                    "it finishes." % p.pid],
      "notes %r, waited %.2f" % (notes, waited))

notes = []
p = dpkg_running(8)
lk = daemon.PkgLocks()
t0 = time.monotonic()
taken, who, waited = lk.take(1.0, notes.append)
el = time.monotonic() - t0
check("bound_passes: a dpkg still holding the locks after the bound is not waited for longer (%.1f s for a 1 s bound), "
      "nothing is held, and the holder is named" % el,
      not taken and el < 3.0 and lk.fds == [] and who == "dpkg -i /root/sk-race-test.deb, program number %d" % p.pid,
      "who %r" % who)
p.kill()
p.wait()

# ================================================================== 2. which go-backs take it (request's routing)
seen = []


def fake_ctl(kind, *args, wait=True, timeout=600, **k):
    req, cred = args
    seen.append((dict(req), probe()))
    return {"ok": True, "nothing": True, "not_restored": []}


real_ctl = daemon.ctl
daemon.ctl = fake_ctl
cases = [("root, whole disk", {"cmd": "back", "t": 1.0}, 0, "held held"),
         ("root, one folder (--only)", {"cmd": "back", "t": 1.0, "only": "/home/dev"}, 0, "free free"),
         ("an ordinary user, whole disk", {"cmd": "back", "t": 1.0}, 1000, "free free"),
         ("root, the preview (--dry-run)", {"cmd": "back", "t": 1.0, "dry": True}, 0, "free free"),
         ("root, sk undo N", {"cmd": "undo", "id": 3}, 0, "free free"),
         ("a client that sends leave_pkg itself", {"cmd": "back", "t": 1.0, "only": "/x", "leave_pkg": {"who": "x"}}, 1000, "free free")]
for name, req, uid, want in cases:
    seen.clear()
    daemon.request(dict(req), uid, [uid])
    got = seen[0][1] if seen else None
    check("route: %s -> locks %s during the go-back" % (name, "taken" if want == "held held" else "not taken"),
          got == want and "leave_pkg" not in seen[0][0], "probe %r, req %r" % (got, seen[0][0] if seen else None))
check("route_after: no lock is left held after any of them", probe() == "free free", probe())
daemon.ctl = real_ctl


# ================================================================== 3. the whole thing: sk back as root, real go-back
def world(tag):
    """At T: a package's file, dpkg's status, apt's extended_states, an updates journal file absent.  After T: all
    changed (as a dpkg run changes them), one updates file made.  -> (T, {place: SHA-256 at T}, {place: after})."""
    ps = {"usr": H + "/usr/share/%s/a.txt" % tag, "status": H + "/var/lib/dpkg/status",
          "apt": H + "/var/lib/apt/extended_states"}
    old = {k: os.urandom(3000 + i) for i, k in enumerate(ps)}
    for k, p_ in ps.items():
        wr(p_, old[k])
    CLOCK[0] += 5
    T = CLOCK[0]
    CLOCK[0] += 1
    for k, p_ in ps.items():
        ob = keep(old[k])
        wr(p_, os.urandom(2000))
        line("change", p_, h=hx_of(p_), before=ob, bs=len(old[k]), uid=UID, size=2000)
    up = H + "/var/lib/dpkg/updates/0000"
    wr(up, b"Package: x\n")
    line("create", up, h=hx_of(up), uid=UID, size=11)
    at_t = {p_: hashlib.sha256(old[k]).hexdigest() for k, p_ in ps.items()}
    at_t[up] = None
    now = {p_: sha(p_) for p_ in list(ps.values()) + [up]}
    return T, at_t, now


NOTES = []


def via_engine(ctx, req, timeout=600.0):
    # the socket, without the socket: root's request, as sk sends it; the go-back itself runs as this user; each interim
    # line goes to sk's own printer (cli.say_note), as cli.call hands it
    def note(t):
        NOTES.append((time.monotonic(), t))
        if not ctx.json:
            cli.say_note(t)
    return daemon.request(json.loads(json.dumps(req)), 0, [0], note if req.get("notes") is True else None)


CTL_AT = []


def ctl_as_user(kind, *args, wait=True, timeout=600, **k):
    req, cred = args
    CTL_AT.append((time.monotonic(), probe(), dict(req)))
    return daemon.handle_ctl(kind, (req, CRED))


daemon.ctl = ctl_as_user
cli.ask = via_engine
ctx = argparse.Namespace(json=False)
cli.SHOW_ALL[0] = True


def sk_back(T, dry=False, tok=None):
    args = argparse.Namespace(time="@%.4f" % T, only=None, all=True, dry_run=dry, as_tried=tok)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.cmd_back(ctx, args)
    except Exception as ex:
        import traceback
        rc = "raised %s: %s %s" % (type(ex).__name__, ex, traceback.format_exc())
    return rc, buf.getvalue()


ALL_OUT = []

# ---- 3a. a dpkg that runs 1.5 s: waited for, then everything goes back, with the locks held
T, at_t, now = world("a")
daemon.CFG["pkg_wait_seconds"] = 60.0
NOTES.clear(); CTL_AT.clear()
p = dpkg_running(1.5)
rc, out = sk_back(T)
p.wait()
ALL_OUT.append(out)
print("---- sk back @T, a dpkg holding the locks for 1.5 s (rc %s)\n%s" % (rc, out.rstrip().replace(H, "")))
after = {p_: sha(p_) for p_ in at_t}
check("wait_said_first: sk printed \"A package install is running (dpkg ...); going back as soon as it finishes.\" before the "
      "go-back began, and the go-back ran with the locks held",
      len(NOTES) == 1 and NOTES[0][1].startswith("A package install is running (dpkg -i /root/sk-race-test.deb")
      and NOTES[0][1].endswith("going back as soon as it finishes.") and CTL_AT and NOTES[0][0] < CTL_AT[0][0]
      and CTL_AT[0][1] == "held held" and out.index("A package install is running") < out.index("Put back"),
      "notes %r, ctl %r" % (NOTES, CTL_AT))
check("waited_all_back: after the wait every place is as at T, the package list included (rc 0)",
      rc == 0 and after == at_t, "rc %r, differ %s" % (rc, [k.replace(H, "") for k in at_t if after[k] != at_t[k]]))
check("waited_said_in_reply: the reply says it waited (the window has no interim line): \"A package install was running "
      "(...); this go-back waited N s for it to finish before it began.\"",
      re.search(r"A package install was running \(dpkg -i /root/sk-race-test\.deb, program number \d+\); this go-back waited "
                r"(\d+ s|under a second) for it to finish before it began\.", out) is not None,
      "%r" % [ln for ln in out.splitlines() if "package" in ln])
check("free_after_a: both locks are free once the go-back is done", probe() == "free free", probe())

# ---- 3b. no package manager running: nothing said about packages, everything back
T, at_t, now = world("b")
NOTES.clear(); CTL_AT.clear()
rc, out = sk_back(T)
ALL_OUT.append(out)
after = {p_: sha(p_) for p_ in at_t}
check("quiet_when_free: with no package install running, nothing about packages is said, the locks are held during the "
      "go-back, and every place is as at T",
      rc == 0 and not NOTES and "package" not in out.lower() and CTL_AT and CTL_AT[0][1] == "held held" and after == at_t,
      "rc %r notes %r out %r" % (rc, NOTES, out[-300:]))

# ---- 3c. a dpkg still running past the bound (1 s here): everything except the package folders, said
T, at_t, now = world("c")
daemon.CFG["pkg_wait_seconds"] = 1.0
NOTES.clear(); CTL_AT.clear()
rc0, outd = sk_back(T, dry=True)
tok = next((ln.split("--as-tried ", 1)[1].strip() for ln in outd.splitlines() if "--as-tried " in ln), None)
check("preview_untouched: the preview (--dry-run) takes no lock (free during it), waits for nothing and says nothing about "
      "packages", not NOTES and len(CTL_AT) == 1 and CTL_AT[0][1] == "free free" and CTL_AT[0][2].get("dry") is True
      and "package install" not in outd, "notes %r ctl %r" % (NOTES, CTL_AT))
CTL_AT.clear()
p = dpkg_running(20)
t0 = time.monotonic()
rc, out = sk_back(T, tok=tok)
el = time.monotonic() - t0
p.kill()
p.wait()
ALL_OUT.append(out)
print("---- sk back @T --as-tried, a dpkg still running after the 1 s bound (rc %s, %.1f s)\n%s" % (rc, el, out.rstrip().replace(H, "")))
after = {p_: sha(p_) for p_ in at_t}
usr = H + "/usr/share/c/a.txt"
pk = [k for k in at_t if k != usr]
check("leave_out_rest_back: the package's own file is put back as at T", after[usr] == at_t[usr])
check("leave_out_pkg_alone: /var/lib/dpkg/status, /var/lib/dpkg/updates/0000 and /var/lib/apt/extended_states are left as the "
      "running dpkg has them (not written by the go-back)", all(after[k] == now[k] for k in pk),
      "%s" % [(k.replace(H, ""), (after[k] or "-")[:8], (now[k] or "-")[:8]) for k in pk])
check("leave_out_said_while: while it waited, and when the bound passed, sk said so; the go-back began after the 1 s bound "
      "and was asked to leave the package folders out",
      [t for _, t in NOTES][:1] and NOTES[0][1].startswith("A package install is running (dpkg -i")
      and any("still running after 1 s; going back over everything except the package list (/var/lib/dpkg, /var/lib/apt)" in t
              for _, t in NOTES) and len(CTL_AT) == 1 and isinstance(CTL_AT[0][2].get("leave_pkg"), dict)
      and CTL_AT[0][0] - t0 >= 0.9,
      "notes %r ctl %r" % ([t for _, t in NOTES], CTL_AT))
m = re.search(r"3 changes to the package list were left alone \(/var/lib/dpkg, /var/lib/apt\): a package install \(dpkg -i "
              r"/root/sk-race-test\.deb, program number \d+\) was still running after 1 s, and putting the package list back "
              r"while it writes can break it\. Until it is put back, the package list may not match the files that were put "
              r"back\. Run the same go-back again when it has finished to put these back too: (.*)\.$", out, re.M)
named = sorted(x.strip() for x in m.group(1).split(",")) if m else []
check("leave_out_said_in_reply: the reply names the 3 places left alone and why, as \"changes by others were left alone\" is said",
      named == sorted(pk), "named %r" % named)
nap = [ln for ln in out.splitlines() if ln.startswith("  NOT AS PREVIEWED")]
check("leave_out_vs_preview: against its preview, each place left alone gives the reason (\"left alone: a package install was "
      "still running ...\"), never \"Why is not known\"",
      len(nap) == 3 and all("left alone: a package install was still running" in ln for ln in nap)
      and not any("Why is not known" in ln for ln in nap), "%r" % [ln.replace(H, "") for ln in nap])
check("free_after_c: both locks are free once the go-back is done (the dpkg was stopped)", probe() == "free free", probe())

# ---- 3d. the reply's JSON and the window's words carry the line too
rep = daemon.handle_ctl("undo", ({"cmd": "back", "t": T, "leave_pkg": {"who": "dpkg -i x.deb, program number 7", "bound": 60.0}}, CRED))
row = next((x for x in rep.get("left") or [] if x.get("kind") == "packages"), None)
check("reply_json: the reply carries a \"left\" row of kind \"packages\" (count, names, say) and pkg_left",
      isinstance(row, dict) and row.get("count") == rep.get("pkg_left") and row.get("names") and "after 60 s" in row.get("say", ""),
      "%r" % (row,))
try:
    sys.path.insert(0, R + "/ui")
    import words
    wtxt = json.dumps(words.report(json.loads(json.dumps(rep)), "back"))
    check("window_words: the window's answer carries the package line", "changes to the package list were left alone" in wtxt
          or "change to the package list was left alone" in wtxt, wtxt[:300])
except ImportError as ex:
    check("window_words: ui/words.py imports", False, str(ex))

# ================================================================== 4. the socket: interim lines only for who asks
daemon.ctl = real_ctl
real_request = daemon.request


def req_saying(req, uid, gids, note=None):
    if note:
        note("A package install is running; going back as soon as it finishes.")
    return {"ok": True, "nothing": True}


daemon.request = req_saying
for asks in (True, False):
    a, b = socket.socketpair()
    a.sendall((json.dumps({"cmd": "back", "t": 1.0, "notes": asks} if asks else {"cmd": "back", "t": 1.0}) + "\n").encode())
    a.shutdown(socket.SHUT_WR)
    th = threading.Thread(target=daemon.serve_one, args=(b,))
    th.start()
    th.join(10)
    got = b""
    while True:
        d = a.recv(65536)
        if not d:
            break
        got += d
    a.close()
    ls = got.decode().strip().split("\n")
    if asks:
        check("socket_notes: a client that asks for interim lines gets the note, then the reply",
              len(ls) == 2 and json.loads(ls[0]) == {"note": "A package install is running; going back as soon as it finishes."}
              and json.loads(ls[1]).get("ok") is True, "%r" % ls)
    else:
        check("socket_old_client: a client that does not ask (an older sk, the window) gets only the reply line",
              len(ls) == 1 and json.loads(ls[0]).get("ok") is True, "%r" % ls)
daemon.request = real_request

# sk's side: cli.call over a real unix socket, a note line then the reply
SP = W + "/sk.sock"
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(SP)
srv.listen(1)


def one():
    c, _ = srv.accept()
    buf = b""
    while not buf.endswith(b"\n"):
        buf += c.recv(65536)
    c.sendall(json.dumps({"note": "first"}).encode() + b"\n")
    time.sleep(0.2)
    c.sendall(json.dumps({"note": "second"}).encode() + b"\n" + json.dumps({"ok": True, "x": 1}).encode() + b"\n")
    c.close()


th = threading.Thread(target=one)
th.start()
os.environ["SK_SOCK"] = SP
heard = []
reply, raw = cli.call({"cmd": "back", "t": 1.0, "notes": True}, 10.0, heard.append)
th.join(5)
check("sk_reads_notes: sk hands each interim line to its printer and takes the first other line as the reply",
      heard == ["first", "second"] and reply == {"ok": True, "x": 1}, "heard %r reply %r" % (heard, reply))

# ================================================================== 5. words
txt = "\n".join(ALL_OUT) + "\n".join(t for _, t in NOTES)
check("no_watch_word: no word of the watch family in anything printed here",
      not re.search(r"\b(un)?watch(es|ed|ing|er|ers)?\b", txt, re.I))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
