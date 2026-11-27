#!/usr/bin/env python3
"""Mac: root's `sudo sk back mN` (and --dry-run, --as-tried) while the service is still taking its first look says so and
does nothing, as the window's socket does (real Mac run 22, tests/mac/real-runs/run-22/: the first look of a home
with 27 GB of tool caches had not ended after 300 s; `sudo sk back m1 --dry-run` said "a go-back would do this" with no
place under it and `sudo sk back m1 --as-tried ...` said "0 put back, 0 left, 0 could not be put back" (rc 0), with 5
places changed after m1; the window's go-back said "ScriptKitty is still taking its first look at your files").  The
service holds what it hears in a queue until the look is done; root's sk reads only the diary.

The window's preview in the same first look said "I recorded no change since 16:09, so there is nothing to put back."

REAL: skd/mac.py main() (the whole `sk back` path: load_config, Engine, run_back), Control and its socket (status);
ui/server.py App.preview, ui/engine.py, ui/words.py.
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform; main's Platform and STATE_DIR point at the World's).
The changes after the bookmark are made on disk and NOT told to the engine (they wait in the queue on a real Mac).
Checks: looking_dry_refused, looking_back_refused, looking_as_tried_refused (rc 2, the words, nothing on stdout, files and
diary unchanged); looking_window_preview_says_so (the window's preview as the person says the first look, not "nothing
to put back"); watching_goes_on (once watching, `back --dry-run` plans as before); no_service_goes_on (no socket
answers: the diary is read as before).
CONTROL: the parent d341b17 fails the four looking_* checks (tests/mac/back-first-look-control-20261122.txt)."""
import contextlib
import hashlib
import importlib.util
import io
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World = ui.mac, ui.World

ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


w = World(watching=False)
files = {n: os.path.join(w.alice, n) for n in ("del.txt", "over.txt", "same.txt")}
for n, p in files.items():
    w.write(p, ("%s " % n) * 200)
w.eng.walk_all()                        # the engine has the files; the service's state says: not watching yet
n_mark, _ = w.eng.mark()
w.p.clock += 60
os.unlink(files["del.txt"])             # changes after the bookmark, heard but still queued: not in the diary
w.write(files["over.txt"], "written over after the bookmark")
w.up()                                  # chdir to w.root; the socket is sk.sock there
w.p.uid = 0                             # the socket's peer is root's sk (sudo sk back)
os.environ["SK_SOCK"] = w.sock
mac.STATE_DIR = w.eng.state_dir
mac.Platform = lambda: w.p
mac.load_config = lambda state_dir: (w.eng.roots, w.eng.keep)


def disk():
    out = {}
    for n, p in files.items():
        try:
            with open(p, "rb") as f:
                out[n] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            out[n] = None
    return out


def diary_len():
    return len(w.eng.diary.read())


def run(*args):
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        try:
            rc = mac.main(["sk"] + list(args))
        except Exception as ex:          # a parent that fails some other way: written as such
            rc = "raised %r" % ex
    return rc, o.getvalue(), e.getvalue()




mk = "m%d" % n_mark
def r2d(rc, out):
    """the same for --dry-run (the preview): it also ends 1 with the NOT CHECKED line; its summary has no 'could not be put back' count"""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out


for name, args in (("looking_dry_refused", ("back", mk, "--dry-run")),
                   ("looking_back_refused", ("back", mk)),
                   ("looking_as_tried_refused", ("back", mk, "--as-tried", "p1.notreal"))):
    d0, j0 = disk(), diary_len()
    rc, out, err = run(*args)
    ok = (rc == 2 and "still taking its first look" in err and "it was not tried. Nothing was changed." in err
          and not out.strip() and disk() == d0 and diary_len() == j0)
    check(name, ok, "rc %s; stdout %r; stderr %r" % (rc, out.strip()[:160], err.strip()[:160]))

# the window's preview, as the person (alice), in the same first look: the old count said "nothing to put back"
sys.path.insert(0, os.path.join(ui.ROOT, "ui"))
import server  # noqa: E402
w.p.uid = ui.ALICE
T0 = next(r["t"] for r in w.eng.diary.read() if r["n"] == n_mark)
pv = server.App(os.path.join(ui.ROOT, "ui", "web")).preview(T0)
sent = str((pv.get("sentence") or {}).get("text") or "")
check("looking_window_preview_says_so", pv.get("ok") is False and "still taking its first look" in sent
      and "nothing to put back" not in str(pv), "%r" % pv)
w.p.uid = 0
w.state.note_started()
w.state.note_walked()
w.eng.reconcile_paths([files["del.txt"], files["over.txt"]])   # the queue is written down once the look is done
rc, out, err = run("back", mk, "--dry-run")
check("watching_goes_on", r2d(rc, out) and "a go-back would do this" in out and "del.txt" in out and "first look" not in err,
      "rc %s; %r" % (rc, out.strip()[:200]))
os.environ["SK_SOCK"] = os.path.join(w.root, "no-such.sock")
rc, out, err = run("back", mk, "--dry-run")
check("no_service_goes_on", r2d(rc, out) and "a go-back would do this" in out and "first look" not in err, "rc %s; %r" % (rc, out.strip()[-300:]))

print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
