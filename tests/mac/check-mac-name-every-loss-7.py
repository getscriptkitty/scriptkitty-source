#!/usr/bin/env python3
"""Mac: the gate on branch name-every-loss-6 2cb164a (the name-every-loss-6-gate notes, kept private, risk 0), the late line
after a bookmark (lane nl7-1127).

  W  The window's bookmark (Control.mark, taken before every window go-back).  2cb164a waited only for what was heard
     before the press, so a file saved 0.1 s before the press, which FSEvents hands over 0.2 s after it was saved, got its
     line after the bookmark's: a go-back to that bookmark counted it as made after, and lost, it was named nowhere.  Now
     the bookmark waits for what was heard up to SETTLE after the press.
     - saved 0.1 s before the press / at the press / with a slow worker, lost with no line: cli exit 1 named, window ok
       false named; the file's line is numbered before the bookmark's.
     - kept: exit 0, no NOT CHECKED.  Nothing saved: no "late", the press took SETTLE to SETTLE + 0.6 s.
     - the service stuck: the bookmark is taken anyway (ok, mN) and its answer says so ("late"); the window's server
       puts those words into the go-back's bookmark sentence.  Whole wait under the window's 60 s.
     - RESIDUAL, pinned: heard 1.6 s after the save (more than SETTLE late): not named, exit 0.  site/limits.html says so.
  G  The go-back's own bookmark, the one it tells about ("To take this back: sudo sk back mN"; _back_core).  2cb164a took
     it with no wait after tmutil, so a file made in tmutil's last moments got its line after the bookmark's.
     - `sudo sk back mN` (cmd_back, the real wait_caught over a socket): the file, lost with no line, is named by a go-back
       to the told bookmark (cli exit 1, window ok false).
     - the window's go-back (Control.back): the same for the bookmark it returns as "before".
     - the service stuck after tmutil: the go-back says the take-back bookmark was taken while ScriptKitty was behind, and
       its exit is the calm one.  Nothing made: no such words, exit 0.
     - `sudo sk undo N` (main) gives its engine the same wait, and its own bookmark then names the same file.
  M  RESIDUAL, pinned: `sudo sk mark` with the change heard 1.6 s after tmutil returned (past SETTLE): nothing said, the
     line after the bookmark's, lost it is not named.
  T  A go-back to a clock time does not wait: a Mac's line carries the time the change was written down, so a file saved
     just before the time and written down just after it counts as made after it (RESIDUAL, pinned: lost, not named);
     with the time after its line, the same file lost is named (exit 1).  site/limits.html says both.

Every case runs the real Lag on the real clock: a worker thread writes down each batch the Lag hands it, after `work` s;
a Timer calls Lag.heard `lat` s after the file is made (FSEvents' latency).  SUBSTITUTED: FSEvents (the Timer), tmutil (a
copy of the fake volume, made slow with sleeps), the service process (the Control in this process; for root's sk a socket
answering `caught` from the Lag, as Control.caught does).  Not covered: a real Mac, real FSEvents timing, how long tmutil
takes.
CONTROL: 2cb164a's skd/mac.py and ui/server.py (SK_NAMELOSS7_BASE): every W/G case marked F fails there, every calm one
passes."""
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
spec = importlib.util.spec_from_file_location("nl_mac_7", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
spec5 = importlib.util.spec_from_file_location("nl_mac_7_5", os.path.join(HERE, "check-mac-name-every-loss-5.py"))
c5 = importlib.util.module_from_spec(spec5)
spec5.loader.exec_module(c5)
ui = nl.ui
BASE = os.environ.get("SK_NAMELOSS7_BASE") or "2cb164a"
SOCKDIR = tempfile.mkdtemp(prefix="sk-nl7-sock-")
SOCK = os.path.join(SOCKDIR, "s")
ok_n, fail_n = [0], [0]


class Fail(AssertionError):
    pass


def need(c, why):
    if not c:
        raise Fail(why)


def check(name, fn):
    try:
        fn(ui.mac)
        print("ok    " + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print("FAIL  %s: %s: %s" % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


class Svc:
    """The service's queue: the real Lag, a worker writing each batch down after `work` s, and (sock) a socket that
    answers root's sk `caught` from the Lag."""

    def __init__(self, w, work=0.05, sock=False):
        self.w, self.work, self.lag = w, work, ui.mac.Lag()
        self.timers, self.srv = [], None
        self.th = threading.Thread(target=self.worker, daemon=True)
        self.th.start()
        if sock:
            if os.path.exists(SOCK):
                os.unlink(SOCK)
            self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.srv.bind(SOCK)
            self.srv.listen(8)
            threading.Thread(target=self.serve, daemon=True).start()
            os.environ["SK_SOCK"] = SOCK

    def worker(self):
        while True:
            evs = self.lag.take()
            if evs is None:
                return
            time.sleep(self.work)
            self.w.eng.reconcile_paths(evs)
            self.lag.done()

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            try:
                buf = b""
                while b"\n" not in buf:
                    d = c.recv(4096)
                    if not d:
                        break
                    buf += d
                st, b, n = self.lag.caught(float(json.loads(buf.split(b"\n")[0])["need"]))
                c.sendall(json.dumps({"ok": True, "lag": True, "state": st, "behind_from": b, "waiting": n}).encode()
                          + b"\n")
            finally:
                c.close()

    def make(self, path, lat):
        """The file made now; FSEvents hands it to the service lat s later."""
        self.w.write(path, "late\n")
        t = threading.Timer(lat, lambda: self.lag.heard([path]))
        t.daemon = True
        t.start()
        self.timers.append(t)

    def close(self, until=10.0):
        """Wait until every timer has fired and the worker has written everything down (up to `until`), then stop."""
        end = time.time() + until
        for t in self.timers:
            t.join(max(0.0, end - time.time()))
        self.lag.wait(time.time(), max(0.0, end - time.time()))
        self.lag.q.put(None)
        self.th.join(2)
        if self.srv:
            self.srv.close()
            os.environ.pop("SK_SOCK", None)
            if os.path.exists(SOCK):
                os.unlink(SOCK)


def real_world(mac):
    x = nl.world(mac)
    x["w"].p.now = time.time        # the real clock from here on (the world's own lines are 5000 s in the past)
    return x


def lines_of(w, path):
    return [r["n"] for r in w.eng.diary.read() if r.get("path") == path]


def verdict(res, out, path, owed, via, what):
    named = path in out
    if owed:
        need((res is False if via == "window" else res == 1) and named,
             "%s: %s %s, named %s: %r" % (what, via, res, named, out.strip()[-300:]))
    else:
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        need((res is True if via == "window" else res == 0) and not nc and os.path.exists(path),
             "%s: %s %s, NOT CHECKED %s, there %s: %r" % (what, via, res, nc[:1], os.path.exists(path), out.strip()[-300:]))


# ------------------------------------------------------------------------------------------------ W: the window bookmark
def window_mark(x, svc, before, lat, made=True):
    """Save a file, wait `before` s, press the window's bookmark. -> (mN, the file, the answer, seconds the press took)."""
    w, mac = x["w"], x["mac"]
    w.ctl = mac.Control(w.eng, w.state, home_of=lambda uid: w.homes[uid], lag=svc.lag)
    w.state.note_started()
    w.state.note_walked()
    w.up()
    nf = os.path.join(x["top"], "saved-then-bookmarked.txt")
    if made:
        svc.make(nf, lat)
    time.sleep(before)
    t = time.time()
    r = w.ask(ui.ALICE, {"cmd": "mark"}, 60)
    took = time.time() - t
    need(r.get("ok") and isinstance(r.get("mark"), int), "the bookmark was not taken: %r" % r)
    svc.close()
    return r["mark"], nf, r, took


def W(before, via, lat=0.2, work=0.05, fate="lost"):
    def run(mac):
        x = real_world(mac)
        w = x["w"]
        svc = Svc(w, work)
        mk, nf, r, took = window_mark(x, svc, before, lat)
        ln = lines_of(w, nf)
        what = "window bookmark m%d, saved %.1f s before the press (heard %.1f s after), line n %s" % (mk, before, lat, ln)
        if fate != "kept":
            os.unlink(nf)               # lost with no line
        res, out = c5.go(x, mk, via)
        if fate == "residual":
            need(ln and ln[0] > mk and res == 0 and nf not in out,
                 "RESIDUAL moved: %s: rc %s, named %s (the page says such a file is not named; change the page)"
                 % (what, res, nf in out))
            return
        verdict(res, out, nf, fate == "lost", via, what)
        if fate == "lost":
            need(ln and ln[0] < mk, "%s: named, but the file's line is not before the bookmark's" % what)
    return run


def window_calm(mac):
    x = real_world(mac)
    svc = Svc(x["w"])
    mk, nf, r, took = window_mark(x, svc, 0.0, 0.2, made=False)
    need("late" not in r, "calm: the answer says late: %r" % r)
    need(mac.SETTLE - 0.05 <= took <= mac.SETTLE + 0.6, "calm: the press took %.2f s (SETTLE %.1f)" % (took, mac.SETTLE))


def window_stuck(mac):
    x = real_world(mac)
    svc = Svc(x["w"], work=6.0)
    old = mac.MARK_WAIT
    mac.MARK_WAIT = 1.5
    try:
        mk, nf, r, took = window_mark(x, svc, 0.1, 0.2)
    finally:
        mac.MARK_WAIT = old
    need(isinstance(r.get("late"), str) and "behind" in r["late"] and "counts as made after it" in r["late"],
         "stuck: the answer does not say it was taken while behind: %r" % r)
    need(took < 1 + 1.5 + 1.0, "stuck: the press took %.2f s" % took)
    need(1 + mac.MARK_WAIT < 60, "1 + MARK_WAIT %.0f is not under the window's 60 s ask" % mac.MARK_WAIT)
    server_says(r["late"])


def server_says(late):
    """ui/server.py App.back: the late words of the bookmark go into the go-back's bookmark sentence."""
    sp = importlib.util.spec_from_file_location("nl7_server", os.path.join(os.path.dirname(os.path.abspath(
        ui.mac.__file__)), "..", "ui", "server.py"))
    server = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(server)
    app = object.__new__(server.App)
    app.busy = threading.Lock()
    asks = []

    def ask(req, timeout=None):
        asks.append(req)
        if req["cmd"] == "mark":
            return {"ok": True, "mark": 9, "late": late}
        return {"ok": True, "restored": 1, "not_restored": [], "steps": []}
    old_ask, old_trace = server.engine.ask, server.engine.trace
    server.engine.ask, server.engine.trace = ask, lambda *a, **k: None
    try:
        out = server.App.back(app, mark=4)
    finally:
        server.engine.ask, server.engine.trace = old_ask, old_trace
    sen = (out.get("before") or {}).get("sentence") or {}
    need(late in (sen.get("text") or "") and "m9" in sen.get("text", ""),
         "the window does not say the bookmark was late: %r" % sen)


# ---------------------------------------------------------------------------------------- G: the go-back's own bookmark
def slow_tmutil(x, svc, path, lat, made=True):
    w = x["w"]
    orig = w.p.snapshot_create

    def slow():
        time.sleep(0.3)
        d = orig()              # the snapshot's instant
        time.sleep(0.4)
        if made:
            svc.make(path, lat)
        time.sleep(0.1)
        return d
    w.p.snapshot_create = slow
    return orig


def G_cli(via, lat=0.2, work=0.05, made=True, stuck=False):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        victim = x["files"][0]
        os.unlink(victim)
        w.eng.reconcile_paths([victim])
        w.p.clock += 5
        w.p.now = time.time
        svc = Svc(w, 6.0 if stuck else work, sock=True)
        nf = os.path.join(x["top"], "made-in-its-snapshot.txt")
        orig = slow_tmutil(x, svc, nf, lat, made)
        o, e = io.StringIO(), io.StringIO()
        old = mac.MARK_WAIT
        if stuck:
            mac.MARK_WAIT = 1.5
        t = time.time()
        try:
            rc0 = mac.cmd_back(["sk", "back", "m%d" % x["mk"]], w.eng, o, e)
        finally:
            w.p.snapshot_create = orig
            mac.MARK_WAIT = old
        took = time.time() - t
        svc.close()
        told = re.findall(r"To take this back: sudo sk back m(\d+)", o.getvalue())
        need(len(told) == 1, "the go-back did not tell its bookmark: rc %s %r %r" % (rc0, o.getvalue()[-300:], e.getvalue()))
        um = int(told[0])
        said = "to take this back, was taken while ScriptKitty was still behind" in o.getvalue()
        if not made:
            need(rc0 == 0 and not said, "calm: rc %s, late words %s: %r" % (rc0, said, o.getvalue()[-300:]))
            need(took < 0.8 + mac.SETTLE + 2.0, "calm: the go-back took %.2f s" % took)
            return
        if stuck:
            need(said and rc0 == 0, "stuck: rc %s, the take-back bookmark's late words said %s: %r"
                 % (rc0, said, o.getvalue()[-400:]))
            return
        ln = lines_of(w, nf)
        what = "go-back's own bookmark m%d (back rc %s), the file made in its tmutil's last 0.1 s, line n %s" % (um, rc0, ln)
        os.unlink(nf)
        res, out = c5.go(x, um, via)
        verdict(res, out, nf, True, via, what)
        need(ln and ln[0] < um, "%s: named, but the file's line is not before the bookmark's" % what)
    return run


def G_undo(mac):
    """`sudo sk undo N` (run_undo with the engine main gives it: the wait over the socket): its own bookmark, a file made
    in its tmutil's last 0.1 s, lost with no line: a go-back to that bookmark names it."""
    x = nl.world(mac)
    w = x["w"]
    victim = x["files"][0]
    os.unlink(victim)
    w.eng.reconcile_paths([victim])
    vn = [r["n"] for r in w.eng.diary.read() if r.get("path") == victim][-1]
    w.p.clock += 5
    w.p.now = time.time
    svc = Svc(w, sock=True)
    nf = os.path.join(x["top"], "made-in-its-snapshot.txt")
    orig = slow_tmutil(x, svc, nf, 0.2)
    o, e = io.StringIO(), io.StringIO()
    mw = getattr(mac, "mark_wait_cli", None)
    w.eng.mark_wait = mw(e) if mw else None
    try:
        rc0 = mac.run_undo(w.eng, vn, o)
    finally:
        w.p.snapshot_create = orig
    svc.close()
    told = re.findall(r"To take this back: sudo sk back m(\d+)", o.getvalue())
    need(len(told) == 1, "the undo did not tell its bookmark: rc %s %r" % (rc0, o.getvalue()[-300:]))
    um = int(told[0])
    ln = lines_of(w, nf)
    what = "undo's own bookmark m%d (undo rc %s), line n %s" % (um, rc0, ln)
    os.unlink(nf)
    res, out = c5.go(x, um, "cli")
    verdict(res, out, nf, True, "cli", what)
    need(ln and ln[0] < um, "%s: named, but the file's line is not before the bookmark's" % what)


def G_window(mac):
    x = nl.world(mac)
    w = x["w"]
    victim = x["files"][0]
    os.unlink(victim)
    w.eng.reconcile_paths([victim])
    w.p.clock += 5
    w.p.now = time.time
    svc = Svc(w)
    w.ctl = mac.Control(w.eng, w.state, home_of=lambda uid: w.homes[uid], lag=svc.lag)
    w.state.note_started()
    w.state.note_walked()
    w.up()
    nf = os.path.join(x["top"], "made-in-its-snapshot.txt")
    orig = slow_tmutil(x, svc, nf, 0.2)
    try:
        r = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"]}, 120)
    finally:
        w.p.snapshot_create = orig
    svc.close()
    um = r.get("before")
    need(isinstance(um, int), "the window go-back gave no bookmark of its own: %r" % r)
    ln = lines_of(w, nf)
    what = "window go-back's own bookmark m%d (ok %s), line n %s" % (um, r.get("ok"), ln)
    os.unlink(nf)
    res, out = c5.go(x, um, "cli")
    verdict(res, out, nf, True, "cli", what)
    need(ln and ln[0] < um, "%s: named, but the file's line is not before the bookmark's" % what)


def clock_time(offset, owed):
    """A go-back to a clock time on a Mac: the diary line carries the time the service wrote the change down, not the time
    it was made.  A file saved at a, written down at about a + 0.25, then lost with no line: a go-back to a + offset."""
    def run(mac):
        x = real_world(mac)
        w = x["w"]
        svc = Svc(w)
        nf = os.path.join(x["top"], "saved-before-the-time.txt")
        a = time.time()
        svc.make(nf, 0.2)
        svc.close()
        lt = [r["t"] for r in w.eng.diary.read() if r.get("path") == nf]
        need(lt, "the save was never written down")
        os.unlink(nf)
        nl.restart(x)
        time.sleep(max(0.0, a + 3 + offset - time.time()))
        o = io.StringIO()
        T = time.time() - 3
        rc = mac.run_back(x["w"].eng, "3s", o)
        what = "saved at a, its line at a + %.2f, go-back to about a + %.2f" % (lt[0] - a, T - a)
        if owed:
            need(T > lt[0], "%s: the time is not after the line (a slow run): retry" % what)
            need(rc == 1 and nf in o.getvalue(), "%s: rc %s, named %s: %r" % (what, rc, nf in o.getvalue(), o.getvalue()[-300:]))
        else:
            need(a < T < lt[0], "%s: the time is not between the save and its line (a slow run): retry" % what)
            need(rc == 0 and nf not in o.getvalue(),
                 "RESIDUAL moved: %s: rc %s, named %s (the page says such a file is not named; change the page)"
                 % (what, rc, nf in o.getvalue()))
    return run


def mark_residual(mac):
    """`sudo sk mark` (cmd_mark, the real wait_caught over a socket), a file made in tmutil's last 0.1 s and heard 1.6 s
    later, past SETTLE: its line comes after the bookmark's, nothing is said, and lost it is not named (RESIDUAL)."""
    x = real_world(mac)
    w = x["w"]
    svc = Svc(w, sock=True)
    nf = os.path.join(x["top"], "made-in-the-snapshot-heard-late.txt")
    orig = slow_tmutil(x, svc, nf, 1.6)
    o, e = io.StringIO(), io.StringIO()
    try:
        rc0 = mac.cmd_mark(w.eng, o, e)
    finally:
        w.p.snapshot_create = orig
    svc.close()
    mk = int(re.match(r"m(\d+)", o.getvalue()).group(1))
    ln = lines_of(w, nf)
    os.unlink(nf)
    res, out = c5.go(x, mk, "cli")
    need(rc0 == 0 and not e.getvalue().strip() and ln and ln[0] > mk and res == 0 and nf not in out,
         "RESIDUAL moved: sudo sk mark m%d, line n %s, said %r, back rc %s, named %s (change the page)"
         % (mk, ln, e.getvalue()[:120], res, nf in out))


def undo_wired(mac):
    """`sudo sk undo N` gives its engine the service's wait (main), as `sudo sk back` does (cmd_back)."""
    got = {}

    class E:
        def __init__(self, *a):
            self.diary = type("D", (), {"path": os.path.join(SOCKDIR, "no-diary")})()
            self.mark_wait = None
    saved = mac.Engine, mac.Platform, mac.load_config, mac.run_undo
    mac.Engine, mac.Platform, mac.load_config = E, lambda: None, lambda d: ([], 1)
    mac.run_undo = lambda eng, n, out: got.setdefault("w", eng.mark_wait) and 0
    try:
        mac.main(["sk", "undo", "7"])
    finally:
        mac.Engine, mac.Platform, mac.load_config, mac.run_undo = saved
    need(callable(got.get("w")), "sudo sk undo: its engine has no wait for its own bookmark")


CTL = [("F-W-0.1-cli", W(0.1, "cli")), ("F-W-0.1-window", W(0.1, "window")), ("F-W-0.0-cli", W(0.0, "cli")),
       ("F-G-cli", G_cli("cli")), ("F-G-window", G_window), ("F-G-undo", G_undo),
       ("calm-W-kept", W(0.1, "cli", fate="kept")), ("calm-G-nothing", G_cli("cli", made=False))]


def control_child():
    for name, fn in CTL:
        try:
            fn(ui.mac)
            print("RESULT %s PASSED" % name, flush=True)
        except Exception as e:
            print("RESULT %s %s" % (name, ("%s: %s" % (e.__class__.__name__, e)).replace("\n", " ")[:200]), flush=True)


def control(mac):
    got = {}
    for f in ("skd/mac.py", "ui/server.py"):
        t = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (BASE, f)], capture_output=True, text=True, timeout=30)
        need(t.returncode == 0, "CONTROL: could not read %s:%s: %s" % (BASE, f, t.stderr[:200]))
        got[f] = t.stdout
    need("def settle_after(" not in got["skd/mac.py"] and "def cmd_mark(" in got["skd/mac.py"],
         "CONTROL: %s is not the tree before this fix" % BASE)
    d = tempfile.mkdtemp(prefix="sk-nl7-macctl-", dir=os.environ.get("SK_CTL_DIR"))
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(got["skd/mac.py"])
        shutil.copytree(os.path.join(ROOT, "ui"), os.path.join(d, "ui"), ignore=shutil.ignore_patterns("__pycache__"))
        open(os.path.join(d, "ui", "server.py"), "w").write(got["ui/server.py"])
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS7_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (BASE, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    for n, v in res.items():
        print("      control %s %s: %s" % (BASE, n, v[:170]), flush=True)
    bad = ["%s passed %s" % (BASE, n) for n, v in res.items() if n.startswith("F") and v == "PASSED"]
    bad += ["%s not calm on %s" % (BASE, n) for n, v in res.items() if n.startswith("calm") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("W cli: saved 0.1 s before the window's bookmark, lost with no line: exit 1, named", W(0.1, "cli")),
          ("W window: the same: ok false, named", W(0.1, "window")),
          ("W cli: saved at the press: exit 1, named", W(0.0, "cli")),
          ("W cli: a slow worker (0.3 s a batch): exit 1, named", W(0.1, "cli", work=0.3)),
          ("W calm: the saved file kept: exit 0, no NOT CHECKED", W(0.1, "cli", fate="kept")),
          ("W calm: nothing saved: no late words, the press took about SETTLE", window_calm),
          ("W stuck: the bookmark taken anyway, the answer and the window say it was behind", window_stuck),
          ("W RESIDUAL pinned: heard 1.6 s after the save: not named, exit 0 (as site/limits.html says)",
           W(0.1, "cli", lat=1.6, fate="residual")),
          ("G cli: sudo sk back's own bookmark, a file made in its tmutil's last 0.1 s, lost: exit 1, named", G_cli("cli")),
          ("G window: the same file, a go-back to it from the window: ok false, named", G_cli("window")),
          ("G window go-back: its own bookmark (before), the same file lost: exit 1, named", G_window),
          ("G stuck: the take-back bookmark taken while behind is said; exit unchanged", G_cli("cli", stuck=True)),
          ("G calm: nothing made: no late words, exit 0", G_cli("cli", made=False)),
          ("G sudo sk undo: its engine gets the same wait", undo_wired),
          ("G undo: sudo sk undo's own bookmark, the same file lost: exit 1, named", G_undo),
          ("M RESIDUAL pinned: sudo sk mark, heard 1.6 s after tmutil returns: silent, not named, exit 0", mark_residual),
          ("T RESIDUAL pinned: a clock time between a save and its line: the file, lost, is not named, exit 0",
           clock_time(0.12, False)),
          ("T: a clock time after the save's line: the file, lost with no line, is named, exit 1", clock_time(1.5, True)),
          ("CONTROL: %s fails every F case and is calm on every calm case [control fails]" % BASE, control)]

if __name__ == "__main__":
    try:
        if os.environ.get("SK_NAMELOSS7_ROLE") == "control":
            control_child()
            sys.exit(0)
        for name, fn in CHECKS:
            check(name, fn)
        print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
        sys.exit(1 if fail_n[0] else 0)
    finally:
        shutil.rmtree(SOCKDIR, ignore_errors=True)
