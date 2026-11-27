#!/usr/bin/env python3
"""Mac: a go-back asked while the service's FSEvents queue still holds the deletes never says success with files missing
(finding M1, the Windows diary-gap shape on a Mac).  Real Mac break run, 26 Nov (the mac-break notes, kept private): 20,000
files rm -rf'd and `sudo sk back mN` at once put back 2,035 and said "0 could not be put back", rc 0, with 18,000 missing
and none named; the deletes were still in the service's in-memory queue, and root's sk reads only the diary.

REAL: skd/mac.py main() (the whole `sk back` / `sk mark` / `sk status` path: load_config, Engine, run_back), Control and its
socket (mark, back, the new `caught`), the service's worker loop (run_worker and Lag, when the tree has them), ui/server.py
App.preview.
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform).  FSEvents is stood in for by putting (path, flags)
batches on the service's queue by hand, as Platform.watch's callback does; the worker is held (not started) to stand in for
a service that is behind.  How far behind a real Mac runs, and how late FSEvents itself hands a change over under load, is
not covered here.
The PASS rule for every go-back below (the Windows gate's rule): rc 0 means every file is back with its bytes; otherwise the
go-back refused ("Nothing was put back", nothing changed) or names each file it did not put back.
CONTROL: main 08f5098 fails it (tests/mac/diary-gap-control-20261127.txt)."""
import contextlib
import hashlib
import importlib.util
import io
import os
import queue
import shutil
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World = ui.mac, ui.World
FIX = hasattr(mac, "Lag")           # main has no queue tracking: the same held queue, built as main's serve() builds it
N_DIRS, PER_DIR = 8, 50             # 400 files

ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


w = World(watching=True)
top = os.path.join(w.alice, "proj")
dirs = [os.path.join(top, "d%04d" % i) for i in range(N_DIRS)]
files = [os.path.join(d, "f%03d.txt" % j) for d in dirs for j in range(PER_DIR)]
for p in files:
    w.write(p, "%s\n" % p * 3)
want = {p: hashlib.sha256(open(p, "rb").read()).hexdigest() for p in files}
w.walk()

# the service's queue and worker, wired as serve() wires them
if FIX:
    lag = mac.Lag()
    heard, q = lag.heard, lag.q
else:
    lag, q = None, queue.Queue()
    heard = q.put
w.ctl.lag = lag
w.up()
w.p.uid = 0
os.environ["SK_SOCK"] = w.sock
mac.STATE_DIR = w.eng.state_dir
mac.Platform = lambda: w.p
mac.load_config = lambda state_dir: (w.eng.roots, w.eng.keep)
worker = {"t": None, "stop": None}


def start_worker():
    stop = threading.Event()
    if FIX:
        t = threading.Thread(target=mac.run_worker, args=(w.eng, lag, stop), daemon=True)
    else:
        def loop():                    # main's serve() worker, as it is
            while not stop.is_set():
                evs = q.get()
                if evs is None:
                    continue
                try:
                    w.eng.handle_events(evs)
                except Exception as e:
                    print("event batch failed:", repr(e))
        t = threading.Thread(target=loop, daemon=True)
    worker.update(t=t, stop=stop)
    t.start()


def stop_worker():
    if worker["t"] is not None:
        worker["stop"].set()
        q.put(None)
        worker["t"].join(10)
        worker["t"] = None


def drained(limit=60):
    end = time.time() + limit
    while time.time() < end:
        if q.empty() and (not FIX or lag.caught(time.time())[0] != "behind"):
            time.sleep(0.3)            # the batch in hand
            if q.empty():
                return True
        time.sleep(0.1)
    return False


def run(*args):
    o, e = io.StringIO(), io.StringIO()
    t0 = time.time()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        try:
            rc = mac.main(["sk"] + list(args))
        except Exception as ex:
            rc = "raised %r" % ex
    return rc, o.getvalue(), e.getvalue(), time.time() - t0


def disk():
    out = {}
    for p in files:
        try:
            with open(p, "rb") as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            out[p] = None
    return out


def missing():
    d = disk()
    return [p for p in files if d[p] != want[p]]


def diary_len():
    return len(w.eng.diary.read())


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back" in out


def r2w(r):
    """the same for the window's reply: ok False, nothing unrestored, NOT CHECKED in its steps"""
    return (r.get("ok") is False and r.get("not_restored") == []
            and any("NOT CHECKED: no snapshot of ours" in x for x in r.get("steps") or []))


def judge(rc, text, before_missing):
    """The PASS rule. -> (ok, detail)."""
    miss = missing()
    unnamed = [p for p in miss if p not in text]
    refused = "Nothing was put back" in text and len(miss) == len(before_missing)
    if rc == 0:
        return not miss, "rc 0, %d of %d missing, %d named" % (len(miss), len(files), len(miss) - len(unnamed))
    return refused or not unnamed, "rc %s, %d missing, %d not named, refused %s" % (rc, len(miss), len(unnamed), refused)


def wreck():
    """rm -rf of the project; FSEvents' notices (one per file, then each folder) go on the queue."""
    w.p.clock += 60
    shutil.rmtree(top, ignore_errors=True)     # on a tree that put nothing back, already gone
    for d in dirs:
        evs = [(os.path.join(d, "f%03d.txt" % j), mac.F_REMOVED | mac.F_ISFILE) for j in range(PER_DIR)]
        heard(evs)
    heard([(d, mac.F_REMOVED | mac.F_ISDIR) for d in dirs] + [(top, mac.F_REMOVED | mac.F_ISDIR)])


def told_back():
    """FSEvents' notices of what a go-back made (on a Mac they arrive by themselves), written down at once."""
    w.eng.reconcile_paths(sorted(p for p in files if os.path.exists(p)))


start_worker()
rc, out, err, _ = run("mark")
mk = out.strip().split()[0] if out.strip() else "m0"
stop_worker()                           # the service is behind from here: what it hears waits in its queue
wreck()
mac.BACK_WAIT = mac.DRY_WAIT = 2.0      # the bounds, short for the held cases (a held queue never drains)
m0 = missing()
check("wreck_made", len(m0) == len(files) and q.qsize() == N_DIRS + 1, "%d missing, %d batches queued" % (len(m0), q.qsize()))

for name, args in (("held_back_refused", ("back", mk)),
                   ("held_dry_refused", ("back", mk, "--dry-run")),
                   ("held_as_tried_refused", ("back", mk, "--as-tried", "p1.notreal"))):
    j0 = diary_len()
    rc, out, err, secs = run(*args)
    ok, det = judge(rc, out + err, m0)
    ok = ok and rc == 3 and "Nothing was put back" in err and "behind" in err and diary_len() == j0
    check(name, ok, "%s; %.1fs; out %r; err %r" % (det, secs, out.strip()[:120], err.strip()[-220:]))

rc, out, err, _ = run("back", mk, "--dry-run", "--as-written")
# exit 1, not 3: this world has no snapshot of ours, so the go-back also says NOT CHECKED for the files lost with no line
# (gate R2, 11-27), and a problem outranks exit 3 (as on main, skd/mac.py run_back)
check("held_as_written_says_not_checked", rc == 1 and "NOT CHECKED" in out and "behind" in out
      and "NOT CHECKED: no snapshot of ours" in out and "exit 3 (1 when" in out,
      "rc %s; %r" % (rc, out.strip()[:200]))

rc, out, err, _ = run("status")
check("held_status_says_behind", "writing down changes:" in out and "behind" in out.split("writing down changes:")[1][:40],
      "rc %s; %r" % (rc, [l for l in out.splitlines() if "writing" in l]))

# the window, as the person, in the same moment
w.p.uid = ui.ALICE
T0 = next(r["t"] for r in w.eng.diary.read() if r["n"] == int(mk[1:]))
r = w.ask(ui.ALICE, {"cmd": "back", "mark": int(mk[1:])}, 60)
ok, det = judge(0 if isinstance(r, dict) and r.get("ok") is not False else 1, str(r), m0)
check("held_window_back_refused", ok and isinstance(r, dict) and r.get("ok") is False
      and "Nothing was put back" in str(r.get("say")), "%s; %r" % (det, str(r)[:240]))
sys.path.insert(0, os.path.join(ui.ROOT, "ui"))
import server  # noqa: E402
pv = server.App(os.path.join(ui.ROOT, "ui", "web")).preview(T0)
sent = str((pv.get("sentence") or {}).get("text") or "")
check("held_window_preview_says_so", pv.get("ok") is False and "behind" in sent and "nothing to put back" not in str(pv),
      "%r" % str(pv)[:240])

# an old service (one that does not know `caught`): refused, not a go-back over a diary nobody vouched for
w.p.uid = 0
if FIX:
    real_caught = w.ctl.caught
    w.ctl.caught = lambda uid, req: mac._refuse("ScriptKitty does not know that request here.")
rc, out, err, _ = run("back", mk, "--dry-run")
check("old_service_refused", rc == 3 and "has not said how far it has got" in err, "rc %s; %r" % (rc, (out + err).strip()[:200]))
if FIX:
    w.ctl.caught = real_caught

# THE CASE: the go-back asked at once, and the service catches up within the bound: every file comes back
mac.BACK_WAIT = mac.DRY_WAIT = 60.0
threading.Timer(1.5, start_worker).start()
rc, out, err, secs = run("back", mk)
ok, det = judge(rc, out + err, m0)
check("at_once_waits_then_all_back", ok and r2(rc, out) and not missing() and secs >= 1.4,
      "%s; %.1fs; out %r; err %r" % (det, secs, out.strip()[-160:], err.strip()[:200]))
drained()
told_back()

# the same through the window: its bookmark first, then the go-back, while the queue is held
stop_worker()
m2 = w.ask(0, {"cmd": "mark"}, 60)
wreck()
m1 = missing()
threading.Timer(1.5, start_worker).start()
r = w.ask(ui.ALICE, {"cmd": "back", "mark": m2.get("mark") if isinstance(m2, dict) else 0}, 120)
r2ok = isinstance(r, dict) and r2w(r)
ok, det = judge(0 if r2ok else 1, str(r), m1)
check("window_at_once_waits_then_all_back", ok and r2ok and not missing(),
      "%s; %r" % (det, str(r)[:200]))
drained()
told_back()

# a bookmark taken while files made just before it wait in the queue (the no-settle case): they count as before it
stop_worker()
new = [os.path.join(w.alice, "new", "n%02d.txt" % i) for i in range(30)]
for p in new:
    w.write(p, "new " + p)
heard([(p, mac.F_CREATED | mac.F_ISFILE) for p in new])
mac.MARK_WAIT = 30.0
threading.Timer(1.5, start_worker).start()
w.p.clock += 1
rc, out, err, secs = run("mark")
drained()
recs = w.eng.diary.read()
mn = int(out.strip().split()[0][1:]) if rc == 0 and out.strip() else -1
made = [r["n"] for r in recs if r.get("op") == "create" and r.get("path") in set(new)]
check("mark_after_queued_creates", rc == 0 and len(made) == len(new) and max(made) < mn,
      "rc %s; m%d; create lines %s..%s" % (rc, mn, min(made) if made else None, max(made) if made else None))

# the ordinary case is not slowed: nothing queued, nothing heard for a while
time.sleep(1.3)
rc, out, err, secs = run("back", "m%d" % mn, "--dry-run")
check("quiet_no_wait", rc == 1 and "NOT CHECKED: no snapshot of ours" in out and secs < 1.0 and "a go-back would do this" in out, "rc %s; %.2fs" % (rc, secs))

# the service stops while the go-back waits for it: refused, it does not read the diary as if it were whole
stop_worker()
wreck()
m3 = missing()
mac.BACK_WAIT = 30.0


def kill_service():
    with contextlib.suppress(OSError):
        w.srv.close()
    with contextlib.suppress(OSError):
        os.unlink(os.path.join(w.root, w.sock))


threading.Timer(1.0, kill_service).start()
rc, out, err, secs = run("back", "m%d" % mn)
ok, det = judge(rc, out + err, m3)
check("service_gone_mid_wait_refused", ok and rc == 3 and "stopped" in err, "%s; %.1fs; err %r" % (det, secs, err.strip()[-200:]))

print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
