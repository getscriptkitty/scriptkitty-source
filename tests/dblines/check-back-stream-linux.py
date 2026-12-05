#!/usr/bin/env python3
"""Linux engine: a go-back over a big diary is not read whole, and not on the events thread (goback-hang gate, 3 Dec:
a real Linux PC, a cover of the whole disk, 290,784 files; every `sk back`, preview or real, read the whole diary into lists
three and four times over on the events thread, the service grew to 9.3 GB and the watchdog killed it at each go-back;
VM 119 CONTROL, a 110 MB diary: the events thread held 13 s for the preview and 27 s for the go-back, covered opens
waited up to 5.4 s, RSS 960 MB; a 151 MB diary's go-back ran past sk's 600 s and sk said "taking too long").

REAL: skd/daemon.py request, ctl, handle_ctl ("undo"), BackScan / scan_first, pick, run_undo, promise_ctl, journal,
the real diary reader (read_journal is NOT replaced: the diary is a real file where the service keeps it).
STAND-IN: the disk (a temp folder, the harness of tests/dblines/check-back-promise-linux.py); the events thread (one
thread here that takes the CTL queue the way the service's notify loop does).
Checks:
  s1 events_thread_small: during the preview's handle_ctl (the events thread's part) the memory it takes stays under
     24 MB and it spends under 0.5 s, with 120,000 diary lines before the time asked for (main reads them all there).
  s2 request_small: the whole preview request (the first pass on the request's thread included) peaks under 48 MB.
  s3 same_plan: the preview's plan is the one pick() gives (BackScan switched off).
  s4 back_right: the real go-back puts each file back as it was at T and clears away the one made after it.
  s5 notes_while_long: a go-back that takes longer than NOTE_EVERY sends "Still working on it" lines to a client
     that asked for notes, then its answer.
  s6 client_scan_dropped: a "_scan" a client sends is dropped (no error, same answer).
  s7 preview_syncfs_off_events: the preview's write-out (Undoer.settle's syncfs; this row's disk says ext4) runs on
     the request's thread, none on the events thread (Pi, 5 Dec: e4df84f's s1 failed at 21.49 s, the events thread
     in that syncfs on a busy disk; a quiet disk hides it from s1, so s7 looks at where it runs).  Every syncfs is
     timed by thread (the real one is called), and s1's line says how long each thread spent in them.
CONTROL: main d51ad98 fails s1, s2 and s5 (tests/goback-stream-control-20261203.txt); e4df84f and main 9fb1d29
fail s7 (both write the preview out on the events thread)."""
import hashlib, json, os, shutil, sys, tempfile, threading, time, tracemalloc

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []
NOK = [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)
    else:
        NOK[0] += 1


W = tempfile.mkdtemp(prefix="sk-stream.")
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
JPATH = MNT + "/.sk/journal.jsonl"             # where the real read_journal / iter_journal look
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
assert daemon.read_journal is daemon._READ_JOURNAL, "this row needs the real diary reader"
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
daemon.lease_drop = lambda *a, **k: None
daemon.left_out_view = lambda *a, **k: None
daemon.open_check = lambda *a, **k: None
daemon.mod_drain = lambda *a, **k: None
daemon.pkg_here = lambda *a, **k: False
UID, GID = os.getuid(), os.getgid()
NEXT = [100]

# --- the events thread: takes the CTL queue as the service's notify loop does, and measures each request's part
EV = {"peak": 0, "secs": 0.0, "slow": 0.0}


def events_loop():
    while True:
        kind, args, ev, box = daemon.CTL.get()
        t0 = time.monotonic()
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        try:
            box["r"] = daemon.handle_ctl(kind, args)
        except Exception as ex:
            box["r"] = {"ok": False, "say": "raised %r" % ex}
        if EV["slow"]:
            time.sleep(EV["slow"])
        EV["peak"] = max(EV["peak"], tracemalloc.get_traced_memory()[1] - base)
        EV["secs"] += time.monotonic() - t0
        try:
            os.read(daemon.ctl_r, 4096)
        except OSError:
            pass
        if ev:
            ev.set()


threading.Thread(target=events_loop, daemon=True, name="events").start()

SYNC = []                                      # (thread name, seconds) of each syncfs; the real one runs
_real_syncfs = X.syncfs


def timed_syncfs(fd):
    t0 = time.monotonic()
    try:
        return _real_syncfs(fd)
    finally:
        SYNC.append((threading.current_thread().name, time.monotonic() - t0))


X.syncfs = timed_syncfs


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


CLOCK = [time.time() - 100000]


def line(op, path, **kw):
    CLOCK[0] += 0.01
    return daemon.journal(op, path, None, t=CLOCK[0], fs=MNT, **kw)


def filler(npairs, where):
    """create+delete pairs of files elsewhere on the disk, written as the watcher writes them (straight into the
    diary, numbered on from S.seq)."""
    out = []
    for i in range(npairs):
        for op in ("create", "delete"):
            S.seq += 1
            CLOCK[0] += 0.001
            out.append(json.dumps({"n": S.seq, "t": round(CLOCK[0], 4), "op": op, "path": "%s/f%07d.tmp" % (where, i),
                                   "fs": MNT, "h": "%016x" % (S.seq * 7919), "uid": UID, "size": 0},
                                  separators=(",", ":")))
    with open(JPATH, "a") as f:
        f.write("\n".join(out) + "\n")


def meta(p):
    st = os.lstat(p)
    return [st.st_mode, st.st_uid, st.st_gid]


S.started = CLOCK[0] - 1000
files = {"a.txt": os.urandom(100), "b.bin": os.urandom(6000), "c.txt": os.urandom(300)}
for n, b in files.items():
    wr(H + "/" + n, b)
want = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
filler(60000, MNT + "/build")                  # 120,000 lines before the time asked for
CLOCK[0] += 5
T = CLOCK[0]
CLOCK[0] += 1
ab = FS.pack_put(files["a.txt"])
with open(H + "/a.txt", "r+b") as f:
    f.write(os.urandom(100))
line("change", H + "/a.txt", h=hx_of(H + "/a.txt"), before=ab, uid=UID, size=100)
p = H + "/b.bin"
m, h, ob = meta(p), hx_of(p), keep(open(p, "rb").read())
os.unlink(p)
line("delete", p, h=h, obj=ob, meta=m, size=6000)
filler(300, MNT + "/later")                    # after T, elsewhere: made and gone again, nothing to do
wr(H + "/new.txt", b"made after T")
line("create", H + "/new.txt", h=hx_of(H + "/new.txt"), uid=UID)
print("diary: %d lines, %.1f MB" % (S.seq, os.path.getsize(JPATH) / 1e6), flush=True)


def ask(req, note=None):
    return daemon.request(dict(req), UID, [GID], note) if note else daemon.request(dict(req), UID, [GID])


def plan_of(r):
    return sorted(json.dumps(x, sort_keys=True) for x in (r.get("plan") or []) if isinstance(x, dict))


tracemalloc.start()
# s1, s2: the preview
EV.update(peak=0, secs=0.0)
del SYNC[:]
tracemalloc.reset_peak()
b0 = tracemalloc.get_traced_memory()[0]
t0 = time.monotonic()
r = ask({"cmd": "back", "t": T, "dry": True})
req_peak, req_s = tracemalloc.get_traced_memory()[1] - b0, time.monotonic() - t0
ok_reply = isinstance(r, dict) and r.get("ok") is not False and r.get("dry") is True
sync1 = list(SYNC)
ev_sync = [d for n, d in sync1 if n == "events"]
ot_sync = [d for n, d in sync1 if n != "events"]
check("s1 events_thread_small: the preview's part on the events thread takes under 24 MB and 0.5 s",
      ok_reply and EV["peak"] < (24 << 20) and EV["secs"] < 0.5,
      "events thread %.1f MB, %.2f s (request %.2f s); syncfs: events thread %d, %.2f s, other threads %d, %.2f s;"
      " reply ok=%s" % (EV["peak"] / 1e6, EV["secs"], req_s, len(ev_sync), sum(ev_sync), len(ot_sync), sum(ot_sync),
                        r.get("ok") if isinstance(r, dict) else r))
check("s7 preview_syncfs_off_events: the preview's write-out runs on the request's thread, none on the events thread",
      ok_reply and not ev_sync and len(ot_sync) >= 1,
      "events thread %d syncfs (%.2f s), other threads %d (%.2f s)" % (len(ev_sync), sum(ev_sync), len(ot_sync),
                                                                      sum(ot_sync)))
check("s2 request_small: the whole preview request peaks under 48 MB", ok_reply and req_peak < (48 << 20),
      "%.1f MB" % (req_peak / 1e6))
tracemalloc.stop()

# s3: the same plan as pick() (BackScan off)
plan_new = plan_of(r)
if hasattr(daemon, "scan_first"):
    real_sf = daemon.scan_first
    daemon.scan_first = lambda *a, **k: None
    r_old = ask({"cmd": "back", "t": T, "dry": True})
    daemon.scan_first = real_sf
    plan_old = plan_of(r_old)
else:
    plan_old = plan_new
check("s3 same_plan: the preview's plan is the one pick() gives", bool(plan_new) and plan_new == plan_old,
      "%d places: %s" % (len(plan_new), plan_new[:6]) if plan_new == plan_old else "new %s old %s" % (plan_new, plan_old))

# s6: a "_scan" sent by a client is dropped
r6 = ask({"cmd": "back", "t": T, "dry": True, "_scan": {"sel": [], "mt": 1}})
check("s6 client_scan_dropped: a \"_scan\" a client sends changes nothing", plan_of(r6) == plan_new,
      "ok=%s, %d places" % (r6.get("ok"), len(plan_of(r6))))

# s5 + s4: the real go-back, made slow on the events thread, to a client that asked for notes
notes = []
old_every = getattr(daemon, "NOTE_EVERY", None)
daemon.NOTE_EVERY = 0.2
EV["slow"] = 0.9
r4 = ask({"cmd": "back", "t": T, "notes": True}, note=notes.append)
EV["slow"] = 0.0
check("s5 notes_while_long: a go-back longer than NOTE_EVERY sends interim lines, then its answer",
      len([n for n in notes if "Still working" in n]) >= 2 and isinstance(r4, dict) and "ok" in r4,
      "notes %s; reply ok=%s" % (notes[:4], r4.get("ok") if isinstance(r4, dict) else r4))
got = {}
for n in files:
    try:
        got[n] = hashlib.sha256(open(H + "/" + n, "rb").read()).hexdigest()
    except OSError:
        got[n] = None
check("s4 back_right: every file as at T, the one made after T cleared away",
      r4.get("ok") is True and got == want and not os.path.exists(H + "/new.txt"),
      "ok=%s, wrong %s, new.txt there %s" % (r4.get("ok"), [n for n in files if got[n] != want[n]],
                                              os.path.exists(H + "/new.txt")))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
shutil.rmtree(W, ignore_errors=True)
sys.exit(1 if fails else 0)
