#!/usr/bin/env python3
"""Mac: the gate on branch name-every-loss-2 564786d (the name-every-loss-3-gate notes, kept private), F1's Mac shape and F2
(lane nl4-1127).

  F1  a clock-time go-back with no line after T at all, whose only loss is files the diary saw made after the newest
      snapshot (lost with no line, then a restart walk): name_losses returned before looking (no todo, no mark), so
      main feee01e ended exit 0 with nothing named.  Now: exit 1, all named.  Also the window's own clock-time go-back
      as alice: ok false, all named.
  F2  a file whose line falls DURING tmutil localsnapshot (after the snapshot's instant, before the call returns) was
      taken to be in the snapshot (its time was read after the call); lost with no line it went unnamed, exit 0.  Now
      the bound is the time before the call (the snapshot line's t0): named, exit 1.  Clock-time shape, with one other
      delete heard after T so the look runs on main too.
  F2 mark  a file made during the bookmark's own snapshot call (on disk before `sk mark` prints mN), lost with no line:
      named, exit 1 (gate name-every-loss-4, 11-27: Engine.mark now writes the bookmark line after tmutil, as
      Windows does; until then this case asserted exit 0, nothing named, which accepted an unnamed lost file).
  calm  the same go-backs with nothing lost: exit 0 (window ok true), no NOT CHECKED, nothing named.

SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume taken at the instant
snapshot_create is called; the time tmutil takes inside the call is the fake clock moved by hand.  Not covered: tmutil,
mount_apfs, FSEvents, a Mac.
CONTROL: main feee01e's skd/mac.py (SK_NAMELOSS4_MAIN) beside these tests: every F case fails, every calm case passes."""
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
spec = importlib.util.spec_from_file_location("nl_mac_4", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
MAIN = os.environ.get("SK_NAMELOSS4_MAIN") or "feee01e"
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


def go_time(x, T, via):
    w, mac = x["w"], x["mac"]
    if via == "window":
        w.state.note_started()
        w.state.note_walked()
        w.up()
        r = w.ask(ui.ALICE, {"cmd": "back", "t": T}, 60)
        rows = r.get("not_restored") or []
        out = "\n".join("%s: %s" % (q.get("path"), q.get("why")) for q in rows if isinstance(q, dict))
        out += "\n" + "\n".join(str(s) for s in r.get("steps") or [])
        return r.get("ok"), out
    o = io.StringIO()
    rc = mac.run_back(w.eng, "%ds" % int(w.p.now() - T + 1), o)
    return rc, o.getvalue()


def f1(via, fate="lost"):
    """5 files made after the bookmark's snapshot (lines heard); T; then lost with no line ('lost') or kept ('there');
    no line after T at all; a restart walk."""
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        nd = os.path.join(x["top"], "dnew")
        newf = [os.path.join(nd, "n%02d.txt" % i) for i in range(5)]
        for p in newf:
            w.write(p, "new\n")
        w.eng.reconcile_paths(newf)
        w.p.clock += 5
        T = w.p.now()
        w.p.clock += 5
        if fate == "lost":
            shutil.rmtree(nd)
        nl.restart(x)
        res, out = go_time(x, T, via)
        named = [p for p in newf if p in out]
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        good = False if via == "window" else 1
        if fate == "lost":
            need(res == good and len(named) == len(newf), "F1 %s: %s %s, named %d of %d: %r" % (
                via, "ok" if via == "window" else "exit", res, len(named), len(newf), out.strip()[-300:]))
        else:
            need(res == (True if via == "window" else 0) and not named and not nc,
                 "F1-calm %s: %s, named %d, NOT CHECKED %s" % (via, res, len(named), nc[:1]))
    return run


def slow_snap(w, nf):
    orig = w.p.snapshot_create

    def slow():
        d = orig()                         # the snapshot's instant
        w.p.clock += 1.0
        w.write(nf, "during\n")
        w.eng.reconcile_paths([nf])        # its line, inside the call
        w.p.clock += 1.0
        return d
    w.p.snapshot_create = slow
    return orig


def f2(kind, fate="lost"):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        nf = os.path.join(x["top"], "during.txt")
        orig = slow_snap(w, nf)
        mk, _s = w.eng.mark()
        w.p.snapshot_create = orig
        x["mk"] = mk
        w.p.clock += 5
        T = w.p.now()
        w.p.clock += 5
        f0 = x["files"][0]
        os.unlink(f0)
        w.eng.reconcile_paths([f0])        # one delete heard after T: the look runs on every tree
        if fate == "lost":
            os.unlink(nf)                  # lost, no line
        nl.restart(x)
        if kind == "mark":
            rc, out = nl.back(x)
        else:
            rc, out = go_time(x, T, "cli")
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        need(os.path.exists(f0), "F2 %s: f0 (with its line) not put back" % kind)
        if fate == "lost":
            need(rc == 1 and out.count(nf) >= 1, "F2 %s: exit %s, named %d: %r" % (kind, rc, out.count(nf),
                                                                                  out.strip()[-300:]))
        else:
            need(rc == 0 and not nc and (nf + ":") not in out, "F2-calm %s %s: exit %s, NOT CHECKED %s: %r" % (
                kind, fate, rc, nc[:1], out.strip()[-300:]))
    return run


def cap(mix):
    """Gate nits 3 and 4: 120 files made after the snapshot in dnew and 1 in dnew2, all lost with no line (plus, mix,
    d0's other 5 snapshot files lost with no line); one delete heard after T; a clock-time go-back. Past LOSS_NAME_MAX they
    are counted per folder (not 120 lines), and dnew2's lone file keeps its own reason (made after the snapshot), not
    "it is in the snapshot"."""
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        many = [os.path.join(x["top"], "dnew", "n%03d.txt" % i) for i in range(120)]
        lone = os.path.join(x["top"], "dnew2", "only.txt")
        for p in many + [lone]:
            w.write(p, "new\n")
        w.eng.reconcile_paths(many + [lone])
        w.p.clock += 5
        T = w.p.now()
        w.p.clock += 5
        f0 = x["files"][0]
        os.unlink(f0)
        w.eng.reconcile_paths([f0])
        shutil.rmtree(os.path.join(x["top"], "dnew"))
        shutil.rmtree(os.path.join(x["top"], "dnew2"))
        if mix:      # d0's other 5 files, in the snapshot, lost with no line (d0 is the folder this go-back handles)
            for p in x["files"][1:]:
                if os.path.dirname(p) == x["dirs"][0]:
                    os.unlink(p)
        nl.restart(x)
        rc, out = go_time(x, T, "cli")
        rows = [l for l in out.splitlines() if l.startswith("could not put back")]
        own, counted = nl.account(out, many + [lone])
        line = next((l for l in out.splitlines() if lone in l), "")
        need(rc == 1, "cap: exit %s" % rc)
        need(len(rows) <= mac.LOSS_NAME_MAX + 2, "cap: %d rows named one by one (no cap)" % len(rows))
        need(counted >= 120 + (5 if mix else 0), "cap: counted %d" % counted)
        need("saw it made" in line and "in the snapshot of" not in line,
             "cap: the lone made-after file's reason: %r" % line[:300])
    return run


CTL = [("F1-cli", f1("cli")), ("F1-window", f1("window")), ("F2-time", f2("time")),
       ("calm-F1-cli", f1("cli", "there")), ("calm-F1-window", f1("window", "there")),
       ("calm-F2-time", f2("time", "there")), ("F2-mark", f2("mark", "lost")),
       ("F-nit3-cap", cap(False)), ("F-nit4-mix", cap(True))]


def control_child():
    for name, fn in CTL:
        try:
            fn(ui.mac)
            print("RESULT %s PASSED" % name, flush=True)
        except Exception as e:
            print("RESULT %s %s" % (name, ("%s: %s" % (e.__class__.__name__, e)).replace("\n", " ")[:200]), flush=True)


def tree_results(rev):
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % rev], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, "CONTROL: could not read %s:skd/mac.py: %s" % (rev, t.stderr[:200]))
    need("def made_since(" in t.stdout and 't0=round(before' not in t.stdout, "CONTROL: %s is not before this fix" % rev)
    d = tempfile.mkdtemp(prefix="sk-nl4-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS4_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (rev, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    return res


def control(mac):
    res = tree_results(MAIN)
    for n, v in res.items():
        print("      control main %s %s: %s" % (MAIN, n, v[:170]), flush=True)
    bad = ["main passed %s" % n for n, v in res.items() if n.startswith("F") and v == "PASSED"]
    bad += ["main not calm on %s" % n for n, v in res.items() if n.startswith("calm") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("F1 cli: clock time, nothing after T, the only loss is files made after the snapshot: exit 1, all named",
           f1("cli")),
          ("F1 window (alice): the same, the window's clock-time go-back: ok false, all named", f1("window")),
          ("F2 time: a file whose line falls during tmutil, lost with no line: named, exit 1", f2("time")),
          ("F1-calm cli: the same clock time, nothing lost: exit 0, nothing named, no NOT CHECKED", f1("cli", "there")),
          ("F1-calm window: ok true, nothing named, no NOT CHECKED", f1("window", "there")),
          ("F2-calm time: the slow snapshot, the file kept: exit 0, no NOT CHECKED", f2("time", "there")),
          ("F2 mark: made during the bookmark's own snapshot call, lost with no line: named, exit 1", f2("mark", "lost")),
          ("nit 3: 121 files made after the snapshot, lost: counted per folder past the cap, not one line each",
           cap(False)),
          ("nit 4: the same with 5 snapshot files lost too: the lone made-after file keeps its own reason", cap(True)),
          ("CONTROL: main %s fails every F case and is calm on every calm case [control fails]" % MAIN, control)]

if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS4_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
