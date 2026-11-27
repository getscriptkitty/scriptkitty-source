#!/usr/bin/env python3
"""Mac: the second gate on branch name-every-loss-2 (the name-every-loss-2-gate notes, kept private), D2 (lane nl3-1127).

  D2  files the diary saw made after the newest snapshot of ours and before T, lost with no line (the service's queue
      lost, then a restart walk), are the only loss: named, exit 1.  The tip 9957d1e and main: exit 0, unnamed, because
      the look read only what the snapshot holds.  Shapes (the gate's brk-mac.py `older`): sudo sk mark with tmutil
      failing, the window's own bookmark (a diary line, no snapshot), a clock-time go-back, and the window's go-back as
      alice.
  heard   the same files deleted WITH their lines before T are not named, and the go-back is calm (false-line guard).
  there   the same files still there: calm, nothing named.

SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume.  Not covered: tmutil,
mount_apfs, FSEvents, a Mac.
CONTROL: the tip 9957d1e's and main 543c186's skd/mac.py (SK_NAMELOSS3_TIP / SK_NAMELOSS3_MAIN) beside these tests:
every D2 case must fail on both (D2 is pre-existing on main); heard and there must pass on both (they are calm there)."""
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
spec = importlib.util.spec_from_file_location("nl_mac_3", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
TIP = os.environ.get("SK_NAMELOSS3_TIP") or "9957d1e"
MAIN = os.environ.get("SK_NAMELOSS3_MAIN") or "543c186"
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


def made_after(mac, kind, fate="lost"):
    """5 files made (lines written) after the bookmark snapshot; then the go-back's time T (kind); then f0 deleted
    with its line and the 5 files: lost with no line (fate 'lost'), deleted with their lines BEFORE T ('heard'), or left
    there ('there'); the service restarts (a walk).  -> (x, newf, rc, out, okflag)"""
    x = nl.world(mac)
    w = x["w"]
    nd = os.path.join(x["top"], "dnew")
    newf = [os.path.join(nd, "n%02d.txt" % i) for i in range(5)]
    for p in newf:
        w.write(p, "new\n")
    w.eng.reconcile_paths(newf)
    w.p.clock += 5
    if fate == "heard":
        shutil.rmtree(nd)
        w.eng.reconcile_paths(newf)
        w.p.clock += 5
    if kind == "failed-mark":
        def bad():
            raise OSError("tmutil failed")
        w.p.snapshot_create = bad
        mk, _snap = w.eng.mark()
        x["mk"] = mk
    elif kind in ("window-mark", "window-ask"):
        x["mk"] = w.eng.diary.append(w.p.now(), op="mark")["n"]       # Control.mark: one diary line, no snapshot
    T = w.p.now()
    w.p.clock += 5
    f0 = x["files"][0]
    os.unlink(f0)
    if fate == "lost":
        shutil.rmtree(nd)
    w.eng.reconcile_paths([f0])        # one delete heard; dnew lost with the queue
    nl.restart(x)
    okflag = None
    if kind == "window-ask":
        w.state.note_started()
        w.state.note_walked()
        w.up()
        r = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"]}, 60)
        okflag = r.get("ok")
        rows = r.get("not_restored") or []
        out = "\n".join("%s: %s" % (q.get("path"), q.get("why")) for q in rows if isinstance(q, dict))
        out += "\n" + "\n".join(str(s) for s in r.get("steps") or [])
        rc = None
    elif kind == "time":
        o = io.StringIO()
        rc = mac.run_back(w.eng, "%ds" % int(w.p.now() - T + 1), o)
        out = o.getvalue()
    else:
        rc, out = nl.back(x)
    return x, newf, rc, out, okflag


def d2(kind):
    def run(mac):
        x, newf, rc, out, okflag = made_after(mac, kind)
        lost = [p for p in newf if not os.path.exists(p)]
        need(len(lost) == len(newf), "the case: %d of %d lost" % (len(lost), len(newf)))
        own, _counted = nl.account(out, lost)
        need(os.path.exists(x["files"][0]), "D2 %s: f0 (with its line) not put back" % kind)
        if kind == "window-ask":
            need(okflag is False and len(own) == len(lost), "D2 %s: ok %s, named %d of %d: %r" % (
                kind, okflag, len(own), len(lost), out[-300:]))
        else:
            need(rc == 1 and len(own) == len(lost), "D2 %s: exit %s, named %d of %d: %r" % (
                kind, rc, len(own), len(lost), out.strip()[-300:]))
    return run


def calm(kind, fate):
    def run(mac):
        x, newf, rc, out, okflag = made_after(mac, kind, fate)
        named = [p for p in newf if p in out]
        need(not named, "%s %s: named %d files that were %s: %r" % (fate, kind, len(named), fate, out.strip()[-300:]))
        if fate == "there":
            need(all(os.path.exists(p) for p in newf), "%s %s: the new files were touched" % (fate, kind))
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        if kind == "window-mark" or kind == "time":
            need(rc == 0 and not nc, "%s %s: exit %s, NOT CHECKED %s" % (fate, kind, rc, nc[:2]))
    return run


D2_KINDS = ("failed-mark", "window-mark", "time", "window-ask")
CALM = (("heard", "window-mark"), ("heard", "time"), ("there", "window-mark"), ("there", "time"))
CTL = [("D2-" + k, d2(k)) for k in D2_KINDS] + [("%s-%s" % fk, calm(fk[1], fk[0])) for fk in CALM]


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
    need("def name_losses(" in t.stdout and "def made_since(" not in t.stdout, "CONTROL: %s is not before this fix" % rev)
    d = tempfile.mkdtemp(prefix="sk-nl3-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS3_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (rev, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    return res


def control(mac):
    bad = []
    for rev, tag in ((TIP, "tip"), (MAIN, "main")):
        res = tree_results(rev)
        for n, v in res.items():
            print("      control %s %s %s: %s" % (tag, rev, n, v[:170]), flush=True)
        bad += ["%s passed %s" % (tag, n) for n, v in res.items() if n.startswith("D2") and v == "PASSED"]
        bad += ["%s not calm on %s" % (tag, n) for n, v in res.items() if not n.startswith("D2") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("D2 %s: files made after the newest snapshot, before T, lost with no line: named, exit 1" % k, d2(k))
          for k in D2_KINDS]
CHECKS += [("%s %s: the same files %s: not named, calm" % (f, k, "deleted with their lines before T" if f == "heard"
                                                             else "still there"), calm(k, f)) for f, k in CALM]
CHECKS += [("CONTROL: tip %s and main %s fail every D2 case and are calm on heard/there [control fails]" % (TIP, MAIN),
            control)]

if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS3_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
