#!/usr/bin/env python3
"""Deleted folders on a Mac. Real Mac, 1 Dec (scriptkitty-design/from-pi/mac-m1-real-20261201.md, row XB12): a 150 MB
project was deleted, and the go-back put back 58 of its 61 entries. The three empty folders of its Git repository
(.git/objects/info, .git/objects/pack, .git/refs/tags) were not made again and not named, and the reply said
"0 could not be put back". Cause, read in skd/mac.py at 8d697d4: the engine kept only files (Engine.index); a folder
notice only looked at the files under it, so an empty folder's delete had no line and the go-back never knew of it.

Cases:
  E1  the XB12 shape: a project with a file and three empty folders deleted with one folder notice; the go-back makes
      the three folders again, names each, and the file comes back as before.
  E2  a folder made after that time and deleted again: the go-back does not make it.
  E3  the preview (sudo sk back --dry-run) says each folder it would make, and makes nothing.
  E4  a folder deleted and made again before the go-back: left as it is, not said as made again, nothing fails.
  E5  a file now where a deleted folder was: the file keeps its bytes.

REAL: skd/mac.py (Engine.walk_all, handle_events, reconcile_dirs, collect, plan_back, dry_back, say_dry, back_core,
run_back). STAND-IN: macOS (tests/mac/check-mac.py's FakePlatform; FSEvents notices are handed to handle_events by hand,
no snapshots). NOT covered: a real Mac, a real FSEvents stream, folders of another owner.

CONTROL: the same cases on 8d697d4's skd/mac.py (SK_EMPTYDIR_BASE to change it), copied beside this file in a scratch
tree: E1 and E3 must fail there, E2, E4 and E5 must pass.
Run: python3 tests/mac/check-mac-empty-folder.py"""
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location("check_mac", os.path.join(HERE, "check-mac.py"))
cm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cm)
mac = cm.mac
BASE = os.environ.get("SK_EMPTYDIR_BASE", "8d697d4")
GONE = mac.F_ISDIR | mac.F_REMOVED
MADE = mac.F_ISDIR | mac.F_CREATED
EMPTY = ("proj/.git/objects/info", "proj/.git/objects/pack", "proj/.git/refs/tags")


def need(ok, why):
    if not ok:
        raise AssertionError(why)


def project(w):
    w.write("proj/a.txt", "A")
    w.write("proj/.git/HEAD", "ref: refs/heads/main\n")
    for d in EMPTY:
        os.makedirs(w.path(d))
    w.eng.walk_all()
    w.adv(100)


def e1():
    w = cm.World()
    project(w)
    shutil.rmtree(w.path("proj"))
    w.eng.handle_events([(w.path("proj"), GONE)])
    w.adv(100)
    rc, out = w.back("150s")
    for d in EMPTY:
        need(os.path.isdir(w.path(d)), "%s was not made again: %s" % (d, out[-600:]))
        need("folder made again: %s" % w.path(d) in out, "%s is not named in the reply: %s" % (d, out[-600:]))
    need(cm.same(w, "proj/a.txt", "A") and cm.same(w, "proj/.git/HEAD", "ref: refs/heads/main\n"),
         "the files did not come back: %s" % out[-600:])
    need(cm.r2(rc, out), "rc %s, or not the no-snapshot ending with 0 not put back: %s" % (rc, out[-600:]))


def e2():
    w = cm.World()
    w.write("k.txt", "K")
    w.eng.walk_all()
    w.adv(100)
    os.mkdir(w.path("tmp"))
    w.eng.handle_events([(w.path("tmp"), MADE)])
    w.adv(1)
    os.rmdir(w.path("tmp"))
    w.eng.handle_events([(w.path("tmp"), GONE)])
    w.adv(100)
    rc, out = w.back("150s")
    need(not os.path.lexists(w.path("tmp")), "a folder made after that time was made again: %s" % out[-600:])
    need(cm.r2(rc, out), "rc %s: %s" % (rc, out[-600:]))


def e3():
    w = cm.World()
    project(w)
    shutil.rmtree(w.path("proj"))
    w.eng.handle_events([(w.path("proj"), GONE)])
    w.adv(100)
    out = io.StringIO()
    mac.run_back(w.eng, "150s", out, dry=True)
    said = out.getvalue()
    for d in EMPTY:
        need("folder made again: %s" % w.path(d) in said, "the preview does not say %s: %s" % (d, said[-600:]))
    need(not os.path.lexists(w.path("proj")), "the preview wrote something")


def e4():
    w = cm.World()
    w.write("k.txt", "K")
    os.makedirs(w.path("box"))
    w.eng.walk_all()
    w.adv(100)
    os.rmdir(w.path("box"))
    w.eng.handle_events([(w.path("box"), GONE)])
    w.adv(1)
    os.mkdir(w.path("box"))
    w.eng.handle_events([(w.path("box"), MADE)])
    w.adv(100)
    rc, out = w.back("150s")
    need(os.path.isdir(w.path("box")), "the folder is gone: %s" % out[-600:])
    need("folder made again" not in out, "a folder that is there was said as made again: %s" % out[-600:])
    need(cm.r2(rc, out), "rc %s: %s" % (rc, out[-600:]))


def e5():
    w = cm.World()
    w.write("k.txt", "K")
    os.makedirs(w.path("x"))
    w.eng.walk_all()
    w.adv(100)
    os.rmdir(w.path("x"))
    w.eng.handle_events([(w.path("x"), GONE)])
    w.adv(1)
    w.write("x", "a file now")
    w.ev("x")
    w.adv(100)
    rc, out = w.back("150s")
    need(cm.same(w, "x", "a file now"), "the file in its place changed: %s" % out[-600:])


CASES = [("E1", e1), ("E2", e2), ("E3", e3), ("E4", e4), ("E5", e5)]
MUST_FAIL_ON_BASE = {"E1", "E3"}


def run_cases():
    res = {}
    for name, fn in CASES:
        try:
            fn()
            res[name] = (True, "")
        except Exception as e:
            tb = traceback.extract_tb(sys.exc_info()[2])[-1]
            res[name] = (False, "%s %s (line %d)" % (type(e).__name__, str(e)[:400], tb.lineno))
    return res


def control():
    """The cases on BASE's skd/mac.py, in a scratch tree with this file, check-mac.py and scratch_ok.py beside it."""
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % BASE], capture_output=True, text=True, timeout=30)
    if t.returncode != 0:
        return None, "could not read %s:skd/mac.py: %s" % (BASE, t.stderr[:200])
    d = tempfile.mkdtemp(prefix="emptydir-ctl-", dir=cm.SCRATCH)
    os.makedirs(os.path.join(d, "skd"))
    os.makedirs(os.path.join(d, "tests", "mac"))
    with open(os.path.join(d, "skd", "mac.py"), "w") as f:
        f.write(t.stdout)
    for n in ("check-mac.py", "scratch_ok.py", os.path.basename(__file__)):
        shutil.copy(os.path.join(HERE, n), os.path.join(d, "tests", "mac", n))
    env = dict(os.environ, SK_EMPTYDIR_INNER="1")
    r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                       capture_output=True, text=True, timeout=300, env=env)
    got = {}
    for line in r.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in ("ok", "FAIL") and parts[1].rstrip(":") in dict(CASES):
            got[parts[1].rstrip(":")] = parts[0] == "ok"
    return got, r.stdout[-1500:] + r.stderr[-800:]


def main():
    res = run_cases()
    for name, _ in CASES:
        ok, why = res[name]
        print(("ok    %s" % name) if ok else ("FAIL  %s: %s" % (name, why)))
    if os.environ.get("SK_EMPTYDIR_INNER"):
        return 0
    fails = sum(1 for ok, _ in res.values() if not ok)
    got, raw = control()
    if got is None or set(got) != set(dict(CASES)):
        print("FAIL  CONTROL on %s: did not run every case: %s" % (BASE, raw))
        fails += 1
    else:
        for name, _ in CASES:
            want = name not in MUST_FAIL_ON_BASE
            line = "CONTROL %s on %s's skd/mac.py: %s (must %s there)" % (
                name, BASE, "passes" if got[name] else "fails", "pass" if want else "fail")
            print(("ok    " if got[name] == want else "FAIL  ") + line)
            fails += got[name] != want
    print("%d ok, %d FAIL" % (len(CASES) + 5 - fails, fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
