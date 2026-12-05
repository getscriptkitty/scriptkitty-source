#!/usr/bin/env python3
"""Mac: a go-back stopped part way leaves ScriptKitty's own temporary file in the person's folder (hosted Mac 4 Dec,
the mac-worst run: kill -9 of `sudo sk back m60650`, then the go-back again left
/Users/runner/sk-big/d006/f027786.txt.sk-tmp-22533 and named it "made after that time; left as it is").

What this measures, through skd/mac.py's own go-back (run_back, _back_core, _put_link, GuardedPlatform, _AdminPlatform):
  stopped   a go-back in a child process is killed (SIGKILL) right after its clone and before its rename, so the real
            _put_link leaves its real NAME.sk-tmp-PID; the watcher stand-in then writes it down as made after the mark
            (FSEvents would). A preview and then a second go-back run in a fresh Engine, as a new `sudo sk back` would.
  start     the same stop, then the service's start (sweep_at_start, the function serve() calls) instead of a go-back.
  shape2    a .NAME.sk-PID (the _open_target temporary name) with a dead PID, PLANTED beside a place (not made by a
            stopped write): removed by the go-back.
Look-alikes the person made, planted before the second go-back, which must stay as they are (bytes unchanged) and be
named as made after the time like any other new file:
  live      notes.txt.sk-tmp-<PID of a running `sleep`>
  pattern   notes.txt.sk-tmp-<dead PID>x, plan.sk-temp-<dead PID>, .notes.sk-<dead PID>.bak, report.sk-tmp-
  link      link.txt.sk-tmp-<dead PID>, a symbolic link to the person's own file (the link and its target both stay)
REAL: skd/mac.py. STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform; reconcile_paths for FSEvents;
the APFS clone is the platform's plain copy here). SUBSTITUTED: the stop is a SIGKILL placed by patching the rename in the
child, not a kill at a random moment; serve() itself is not started (its threads and socket), only sweep_at_start."""
import hashlib
import importlib.util
import io
import os
import signal
import subprocess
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


def sha(p):
    try:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def dead_pid():
    c = subprocess.Popen(["true"])
    c.wait()
    return c.pid


def stray_names(d):
    return sorted(n for n in os.listdir(d) if ".sk-tmp-" in n or (n.startswith(".") and ".sk-" in n))


def setup():
    w = World()
    proj = os.path.join(w.alice, "proj")
    os.makedirs(proj)
    files = {}
    for i in range(3):
        f = os.path.join(proj, "f%d.txt" % i)
        with open(f, "w") as fh:
            fh.write(("file %d as it was at the bookmark\n" % i) * 40)
        files[f] = sha(f)
    w.walk()
    w.p.clock += 60
    n_mark, _ = w.eng.mark()
    w.p.clock += 60
    for f in files:
        os.unlink(f)
    w.eng.reconcile_paths(list(files))
    return w, proj, files, n_mark


def stopped_goback(w, n_mark):
    """A go-back in a child, killed right after the clone of its first file and before the rename. -> child PID."""
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        def die(*a, **k):
            os.kill(os.getpid(), signal.SIGKILL)
        mac._AdminPlatform.replace = die
        try:
            mac.run_back(w.eng, "m%d" % n_mark, io.StringIO())
        finally:
            os._exit(3)            # not reached when the kill came
    _, st = os.waitpid(pid, 0)
    return pid, os.WIFSIGNALED(st) and os.WTERMSIG(st) == signal.SIGKILL


def fresh(w):
    return mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)


def lookalikes(proj, sleeper):
    dp = dead_pid()
    target = os.path.join(proj, "mine.txt")
    with open(target, "w") as fh:
        fh.write("the person's own file\n")
    made = {"live": os.path.join(proj, "notes.txt.sk-tmp-%d" % sleeper.pid),
            "pattern-x": os.path.join(proj, "notes.txt.sk-tmp-%dx" % dp),
            "pattern-temp": os.path.join(proj, "plan.sk-temp-%d" % dp),
            "pattern-bak": os.path.join(proj, ".notes.sk-%d.bak" % dp),
            "pattern-nopid": os.path.join(proj, "report.sk-tmp-")}
    for path in made.values():
        with open(path, "w") as fh:
            fh.write("a person's file named %s\n" % os.path.basename(path))
    made["link"] = os.path.join(proj, "link.txt.sk-tmp-%d" % dp)
    os.symlink(target, made["link"])
    made["target"] = target
    return made, {k: (os.readlink(v) if os.path.islink(v) else sha(v)) for k, v in made.items()}


def way_stopped():
    print("---- stopped: kill -9 between the clone and the rename, then the go-back again")
    w, proj, files, n_mark = setup()
    cpid, killed = stopped_goback(w, n_mark)
    left = stray_names(proj)
    check("stopped the_stop_left_its_temp_name", killed and ("f0.txt.sk-tmp-%d" % cpid in left
                                                            or any(n.endswith(".sk-tmp-%d" % cpid) for n in left)),
          "killed %s; in proj/: %s" % (killed, left))
    w.p.clock += 30
    eng = fresh(w)
    eng.reconcile_paths([os.path.join(proj, n) for n in os.listdir(proj)])   # FSEvents saw the temp made
    sleeper = subprocess.Popen(["sleep", "120"])
    try:
        made, before = lookalikes(proj, sleeper)
        eng.reconcile_paths(list(made.values()))
        w.p.clock += 30
        pre = io.StringIO()
        mac.run_back(eng, "m%d" % n_mark, pre, dry=True)
        pre = pre.getvalue()
        check("stopped preview_does_not_name_it", ".sk-tmp-%d" % cpid not in pre,
              " | ".join(x for x in pre.splitlines() if ".sk-tmp-%d" % cpid in x) or "not named")
        out = io.StringIO()
        rc = mac.run_back(eng, "m%d" % n_mark, out)
        out = out.getvalue()
        check("stopped files_back", all(sha(f) == h for f, h in files.items()), "rc %s" % rc)
        check("stopped temp_removed", not any(n.endswith(".sk-tmp-%d" % cpid) for n in os.listdir(proj)),
              "in proj/: %s" % stray_names(proj))
        check("stopped temp_not_named_made_after", ".sk-tmp-%d" % cpid not in out,
              " | ".join(x for x in out.splitlines() if ".sk-tmp-%d" % cpid in x) or "not named")
        check("stopped says_how_many_removed", "removed 1 temporary file of ScriptKitty's own" in out,
              " | ".join(x for x in out.splitlines() if "temporary" in x) or "no such line")
        for k, path in made.items():
            now = os.readlink(path) if os.path.islink(path) else sha(path)
            check("stopped lookalike_%s_stays" % k, os.path.lexists(path) and now == before[k],
                  "%s %s" % (os.path.basename(path), "as it was" if now == before[k] else "CHANGED or GONE"))
            if k not in ("target", "link"):     # a symbolic link is not named on main either (b67b94b)
                check("stopped lookalike_%s_named_as_any_new_file" % k,
                      ("made after that time; left as it is: %s" % path) in out, os.path.basename(path))
        check("stopped record_gone_after_the_goback",
              not [n for n in os.listdir(eng.state_dir) if n.startswith("goback-places")],
              "state folder: %s" % [n for n in os.listdir(eng.state_dir) if n.startswith("goback-places")])
        eng.close_stores()
    finally:
        sleeper.kill()
        sleeper.wait()


def way_start():
    print("---- start: kill -9 between the clone and the rename, then the service starts")
    w, proj, files, n_mark = setup()
    cpid, killed = stopped_goback(w, n_mark)
    had = [n for n in os.listdir(proj) if n.endswith(".sk-tmp-%d" % cpid)]
    eng = fresh(w)
    fn = getattr(mac, "sweep_at_start", None)
    n = fn(eng) if fn else 0
    check("start temp_removed_at_start", killed and had and not any(x.endswith(".sk-tmp-%d" % cpid) for x in os.listdir(proj)),
          "before %s; after %s; removed %s" % (had, stray_names(proj), n))
    eng.close_stores()


def way_shape2():
    print("---- shape2: .NAME.sk-PID (the other temporary name) with a dead PID, planted beside a place")
    w, proj, files, n_mark = setup()
    path = os.path.join(proj, ".f1.txt.sk-%d" % dead_pid())
    with open(path, "w") as fh:
        fh.write("half written\n")
    w.eng.reconcile_paths([path])
    w.p.clock += 30
    out = io.StringIO()
    mac.run_back(w.eng, "m%d" % n_mark, out)
    out = out.getvalue()
    check("shape2 removed_and_not_named", not os.path.lexists(path) and os.path.basename(path) not in out,
          "%s; %s" % ("gone" if not os.path.lexists(path) else "STILL THERE",
                      " | ".join(x for x in out.splitlines() if os.path.basename(path) in x) or "not named"))


for fn in (way_stopped, way_start, way_shape2):
    try:
        fn()
    except Exception as e:
        check(fn.__name__ + " ran", False, repr(e))
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
