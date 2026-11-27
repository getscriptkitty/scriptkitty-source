#!/usr/bin/env python3
"""Mac: the gate on branch name-every-loss-4 38c11c3 (the name-every-loss-4-gate notes, kept private), the bookmark order
(lane nl5-1127).

  ORDER  Engine.mark writes the bookmark line AFTER tmutil returns, as Windows writes its bookmark after its copy: the
      diary holds the snapshot line, then the bookmark line, numbered one after the other, the snapshot's for_mark naming
      the bookmark, the bookmark's time at or after the snapshot call returned.  38c11c3 wrote the bookmark first.
  R1  a file there when `sk mark` was pressed, deleted with no line while tmutil ran (before the snapshot's instant):
      checked against when the test really deleted it.  If it was on disk at the bookmark's time and is gone after the
      go-back, it must be named and the go-back end exit 1; if it was gone by then, it is not owed and the go-back ends
      exit 0.  38c11c3: on disk at the bookmark's time (the line came first), gone, exit 0, named nowhere.
  R1b the same delete after the snapshot's instant (the file is in the snapshot): the same rule.
  F2 window  a file made during the bookmark's snapshot call, lost with no line: the window's go-back to the bookmark
      (alice) is ok false and names it.
  calm  a bookmark with the slow snapshot, the made-during file kept: exit 0, no NOT CHECKED, nothing named as not put
      back, the file left as it is; and a plain bookmark with nothing lost: exit 0, no NOT CHECKED; the window ok true.

SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume at the instant
snapshot_create is called; time inside the call is the fake clock moved by hand.  Not covered: tmutil, FSEvents, a Mac.
CONTROL: 38c11c3's skd/mac.py (SK_NAMELOSS5_BASE) beside these tests: ORDER, R1 and F2 window fail, every calm case
passes."""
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
spec = importlib.util.spec_from_file_location("nl_mac_5", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
BASE = os.environ.get("SK_NAMELOSS5_BASE") or "38c11c3"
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


def slow_mark(w, during):
    """Engine.mark with a snapshot call that takes 2 s: during(when) runs at 'before' (before the snapshot's instant)
    or 'after' (after it, before the call returns). -> (mark n, the clock when the call returned)."""
    orig = w.p.snapshot_create
    seen = {}

    def slow():
        w.p.clock += 1.0
        during("before")
        w.p.clock += 0.5
        d = orig()                          # the snapshot's instant
        w.p.clock += 0.5
        during("after")
        w.p.clock += 1.0
        seen["back"] = w.p.now()
        return d
    w.p.snapshot_create = slow
    try:
        mk, _s = w.eng.mark()
    finally:
        w.p.snapshot_create = orig
    return mk, seen["back"]


def go(x, mk, via):
    w, mac = x["w"], x["mac"]
    nl.restart(x)
    if via == "window":
        w.state.note_started()
        w.state.note_walked()
        w.up()
        r = w.ask(ui.ALICE, {"cmd": "back", "mark": mk}, 60)
        rows = r.get("not_restored") or []
        out = "\n".join("%s: %s" % (q.get("path"), q.get("why")) for q in rows if isinstance(q, dict))
        out += "\n" + "\n".join(str(s) for s in r.get("steps") or [])
        return r.get("ok"), out
    o = io.StringIO()
    rc = mac.run_back(w.eng, "m%d" % mk, o)
    return rc, o.getvalue()


def order(mac):
    x = nl.world(mac)
    w = x["w"]
    mk, back = slow_mark(w, lambda when: None)
    recs = w.eng.diary.read()
    m = [r for r in recs if r.get("op") == "mark" and r["n"] == mk]
    s = [r for r in recs if r.get("op") == "snapshot" and r.get("for_mark") == mk]
    need(len(m) == 1 and len(s) == 1, "ORDER: mark lines %d, snapshot lines for it %d" % (len(m), len(s)))
    m, s = m[0], s[0]
    need(s["n"] < m["n"], "ORDER: the bookmark line (n %d) comes before its snapshot line (n %d)" % (m["n"], s["n"]))
    need(not [r for r in recs if s["n"] < r["n"] < m["n"]], "ORDER: a line between the snapshot and the bookmark")
    need(m["t"] >= back - 0.001, "ORDER: the bookmark's time %.3f is before the snapshot call returned %.3f" % (m["t"], back))
    need(s.get("t0") is not None and s["t0"] < m["t"], "ORDER: snapshot t0 %s, bookmark t %s" % (s.get("t0"), m["t"]))


def r1(when):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        f = x["files"][2]
        gone = {}

        def during(at):
            if at == when:
                os.unlink(f)                # there at the press; gone, no line, while tmutil runs
                gone["t"] = w.p.now()
        mk, _b = slow_mark(w, during)
        T = next(r["t"] for r in w.eng.diary.read() if r["n"] == mk)
        w.p.clock += 5
        rc, out = go(x, mk, "cli")
        there_at_T = gone["t"] > T
        named = f in out
        if there_at_T and not os.path.exists(f):
            need(rc == 1 and named, "R1 %s: on disk at the bookmark (deleted %.1f, bookmark %.1f), gone, exit %s, named %s: %r"
                 % (when, gone["t"], T, rc, named, out.strip()[-300:]))
        elif not there_at_T:
            # gate name-every-loss-5 (11-27): the not-owed branch pins what the code gives, so a change either way shows.
            # R1 (deleted before the snapshot's instant: not in the snapshot): nothing owed, nothing named, exit 0.
            # R1b (deleted after it: in the snapshot, gone before the bookmark): named as not put back, exit 1, the
            # residual limits.html states (it errs toward naming).  If R1b stops being named, the page must change too.
            need("NOT CHECKED" not in out, "R1 %s: not owed, yet NOT CHECKED: %r" % (when, out.strip()[-300:]))
            if when == "before":
                need(rc == 0 and not named, "R1 before: not owed (deleted %.1f before the bookmark %.1f), exit %s, "
                     "named %s: %r" % (gone["t"], T, rc, named, out.strip()[-300:]))
            else:
                need(rc == 1 and named and "is not there" in out, "R1b after: deleted %.1f before the bookmark %.1f, in "
                     "the snapshot: want the stated residual (exit 1, named as in the snapshot and not there), got exit "
                     "%s, named %s: %r" % (gone["t"], T, rc, named, out.strip()[-300:]))
    return run


def f2_window(mac):
    x = nl.world(mac)
    w = x["w"]
    nf = os.path.join(x["top"], "during.txt")

    def during(at):
        if at == "after":
            w.write(nf, "during\n")
            w.eng.reconcile_paths([nf])
    mk, _b = slow_mark(w, during)
    w.p.clock += 5
    os.unlink(nf)                           # lost, no line
    ok, out = go(x, mk, "window")
    need(ok is False and nf in out, "F2 window: ok %s, named %s: %r" % (ok, nf in out, out.strip()[-300:]))


def calm(via, during_file):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        nf = os.path.join(x["top"], "during.txt")

        def during(at):
            if during_file and at == "after":
                w.write(nf, "during\n")
                w.eng.reconcile_paths([nf])
        mk, _b = slow_mark(w, during)
        w.p.clock += 5
        res, out = go(x, mk, via)
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        good = True if via == "window" else 0
        need(res == good and not nc and (nf + ":") not in out.replace("left as it is: " + nf, ""),
             "calm %s %s: %s, NOT CHECKED %s: %r" % (via, during_file, res, nc[:1], out.strip()[-300:]))
        need(not nl.missing(x), "calm %s: files not back: %s" % (via, nl.missing(x)[:3]))
        if during_file:
            need(os.path.exists(nf), "calm %s: the made-during file was not left as it is" % via)
    return run


CTL = [("F-order", order), ("F-R1", r1("before")), ("F-F2-window", f2_window),
       ("calm-cli-during", calm("cli", True)), ("calm-cli", calm("cli", False)), ("calm-window", calm("window", True))]


def control_child():
    for name, fn in CTL:
        try:
            fn(ui.mac)
            print("RESULT %s PASSED" % name, flush=True)
        except Exception as e:
            print("RESULT %s %s" % (name, ("%s: %s" % (e.__class__.__name__, e)).replace("\n", " ")[:200]), flush=True)


def control(mac):
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % BASE], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, "CONTROL: could not read %s:skd/mac.py: %s" % (BASE, t.stderr[:200]))
    need("def append_linked(" not in t.stdout, "CONTROL: %s is not before this fix" % BASE)
    d = tempfile.mkdtemp(prefix="sk-nl5-macctl-", dir=os.environ.get("SK_CTL_DIR"))
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS5_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (BASE, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    for n, v in res.items():
        print("      control %s %s: %s" % (BASE, n, v[:170]), flush=True)
    bad = ["%s passed %s" % (BASE, n) for n, v in res.items() if n.startswith("F") and v == "PASSED"]
    bad += ["%s not calm on %s" % (BASE, n) for n, v in res.items() if n.startswith("calm") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("ORDER: the bookmark line comes after its snapshot line, at or after tmutil returned", order),
          ("R1: there at the press, deleted with no line during tmutil before the snapshot: named if owed, else exit 0",
           r1("before")),
          ("R1b: the same delete after the snapshot's instant: the same rule", r1("after")),
          ("F2 window: made during the bookmark's snapshot call, lost: ok false, named", f2_window),
          ("calm cli: made during the call, kept: exit 0, no NOT CHECKED, left as it is", calm("cli", True)),
          ("calm cli: a slow bookmark, nothing made or lost: exit 0, no NOT CHECKED", calm("cli", False)),
          ("calm window: made during the call, kept: ok true, no NOT CHECKED", calm("window", True)),
          ("CONTROL: %s fails ORDER, R1 and F2 window and is calm on every calm case [control fails]" % BASE, control)]

if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS5_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
