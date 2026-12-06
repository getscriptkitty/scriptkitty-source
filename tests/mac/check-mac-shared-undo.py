#!/usr/bin/env python3
"""Mac engine, a second person on the same Mac: one person's go-back must not lock out another's undo (A6, 6 Dec).

Found on a hosted Mac with a second real user (tests/mac/real/real-worst.sh twouser, runs 47667138224 and 47667985922):
the other account's go-back ran 15.6 s and 24.3 s (fifo swaps it chose), and for its whole length the owner's undo was
refused with "Another undo is still running", because Control held ONE undo lock for every account.
REAL: skd/mac.py Control.back and Control.undo up to and around the lock (the refusal words, the release in finally).
STAND-IN: _do_undo is a stub that blocks until the row lets it go, so the length of a go-back is the row's choice; the
diary, the view and the first look are stubs (no files are put back). Threads in one process, not two accounts' sockets.
CONTROL: on lane/mac-shared 609ee0d the first case FAILs (the owner is refused); the other cases pass there and here.
Run: python3 tests/mac/check-mac-shared-undo.py"""
import importlib.util
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OWNER, OTHER, ROOT = 501, 502, 0
BUSY = "Another undo is still running"


def load():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("mac", os.path.join(REPO, "skd", "mac.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mac = load()


def control():
    c = mac.Control.__new__(mac.Control)
    c.lag = None
    c.state = type("S", (), {"watching": True})()
    c.eng = type("E", (), {})()
    c.eng.diary = type("D", (), {"read": lambda self: []})()
    c._view = lambda sc: ([], set())
    c.undo_lock = threading.Lock()
    c.undo_uids = set()      # the fix's field; on 609ee0d nothing reads it
    c.gates = {}
    c.entered = {}

    def do_undo(uid, home, g):
        c.entered[uid].set()
        c.gates[uid].wait(10)
        return {"ok": True, "uid": uid}
    c._do_undo = do_undo
    return c


def sc(uid):
    return (lambda r: True, None if uid == 0 else "/Users/u%d" % uid)


def start(c, uid):
    """uid's go-back, held running until c.gates[uid] is set; -> (thread, reply box)."""
    c.gates[uid], c.entered[uid] = threading.Event(), threading.Event()
    box = {}
    th = threading.Thread(target=lambda: box.setdefault("r", c.back(uid, sc(uid), {"t": 1.0})), daemon=True)
    th.start()
    if not c.entered[uid].wait(5):
        th.join(1)
        return th, box
    return th, box


def now(c, uid, how="back"):
    """uid presses while something else is running; its own stub returns at once."""
    c.gates[uid], c.entered[uid] = threading.Event(), threading.Event()
    c.gates[uid].set()
    if how == "back":
        return c.back(uid, sc(uid), {"t": 1.0})
    return c.undo(uid, sc(uid), {"id": 1})


def busy(r):
    return isinstance(r, dict) and r.get("ok") is False and BUSY in str(r)


results = []


def row(name, good, said):
    results.append(good)
    print("  %s %s: %s" % ("ok  " if good else "FAIL", name, said))


def finish(c, *ths):
    for uid in list(c.gates):
        c.gates[uid].set()
    for th, _ in ths:
        th.join(5)


# 1. the owner's go-back runs while another person's go-back is running (FAILs on 609ee0d)
c = control()
t = start(c, OTHER)
r = now(c, OWNER)
row("owner's go-back while another's runs", isinstance(r, dict) and r.get("ok") is True and r.get("uid") == OWNER, r)
finish(c, t)
row("the other's go-back still answered", t[1].get("r", {}).get("ok") is True, t[1].get("r"))

# 2. one go-back at a time per person: their own second press is refused
c = control()
t = start(c, OTHER)
r = now(c, OTHER)
row("a person's second go-back while their first runs", busy(r), r)
finish(c, t)

# 3. root's go-back waits for everyone's: refused while a person's runs
c = control()
t = start(c, OTHER)
r = now(c, ROOT)
row("root's go-back while a person's runs", busy(r), r)
finish(c, t)

# 4. a person's go-back is refused while root's runs
c = control()
t = start(c, ROOT)
r = now(c, OTHER)
row("a person's go-back while root's runs", busy(r), r)
finish(c, t)

# 5. once everyone's has ended, root's runs; the lock is given back after each
c = control()
t1, t2 = start(c, OTHER), start(c, OWNER)
finish(c, t1, t2)
r = now(c, ROOT)
row("root's go-back after the others ended", isinstance(r, dict) and r.get("ok") is True and r.get("uid") == ROOT, r)
r = now(c, OWNER)
row("the owner's go-back after root's ended", isinstance(r, dict) and r.get("ok") is True, r)

bad = results.count(False)
print("%d ok, %d FAIL" % (len(results) - bad, bad))
sys.exit(1 if bad else 0)
