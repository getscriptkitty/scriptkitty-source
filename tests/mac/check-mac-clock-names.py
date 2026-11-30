#!/usr/bin/env python3
"""Mac: a go-back to a clock time reads every folder of the snapshot, as a go-back to a bookmark does (found
in testing 27 Nov; the limits page of 1f13c1d said "Two gaps are left. The first ... The same holds on a Mac").

On main 1f13c1d, loss_scope read every root whole (its `deep`) only when the go-back was to a bookmark (mark given).  A
go-back to a clock time read the snapshot only in the folders it put something back in, so a file in the snapshot lost
with no change written down, in a folder nothing else touched, went unnamed and the go-back could end exit 0.

  G1-cli      `sudo sk back <time>`, one delete heard after T in d0 (put back), d3's files lost with no line (a restart
              walk): exit 1, every one named.
  G1-nothing  the same with nothing heard after T: exit 1, named.
  G1-window   the window's clock-time go-back as alice: ok false, named.
  calm        the same clock times with nothing lost: exit 0 (window ok true), no NOT CHECKED, nothing named.
  calm-gone   a folder deleted with its lines before T: not named.

SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume taken at the instant
snapshot_create is called.  Not covered: tmutil, mount_apfs, FSEvents, a Mac.
CONTROL: main 1f13c1d's skd/mac.py (SK_CLOCKNAMES_MAIN) beside these tests: every G case fails, every calm case passes."""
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
spec = importlib.util.spec_from_file_location("cn_mac_nl", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
MAIN = os.environ.get("SK_CLOCKNAMES_MAIN") or "1f13c1d"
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


def scene(mac, heard, lose, gone_before=False):
    x = nl.world(mac)
    w = x["w"]
    if gone_before:
        d2 = x["dirs"][2]
        gone = [p for p in x["files"] if os.path.dirname(p) == d2]
        shutil.rmtree(d2)
        w.eng.reconcile_paths(gone + [d2])           # its lines, before T
        x["files"] = [p for p in x["files"] if p not in gone]
    w.p.clock += 5
    T = w.p.now()                                    # a clock time, not a bookmark's
    w.p.clock += 5
    if heard:
        f0 = x["files"][0]
        os.unlink(f0)
        w.eng.reconcile_paths([f0])                  # heard after T: the go-back puts it back
    lost = [p for p in x["files"] if os.path.dirname(p) == x["dirs"][3]] if lose else []
    for p in lost:
        os.unlink(p)                                 # lost: no line (the restart walk below writes none)
    nl.restart(x)
    return x, T, lost


def g(via, heard=True):
    def run(mac):
        x, T, lost = scene(mac, heard, True)
        res, out = go_time(x, T, via)
        named = [p for p in lost if p in out]
        miss = nl.missing(x)
        need(sorted(miss) == sorted(lost), "G1 %s case: missing %s" % (via, miss[:3]))
        bad = False if via == "window" else 1
        need(res == bad and len(named) == len(lost), "G1 %s%s: %s %s, named %d of %d: %r" % (
            via, "" if heard else " nothing heard", "ok" if via == "window" else "exit", res, len(named), len(lost),
            out.strip()[-300:]))
    return run


def calm(via, heard=True, gone_before=False):
    def run(mac):
        x, T, _ = scene(mac, heard, False, gone_before)
        res, out = go_time(x, T, via)
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        good = True if via == "window" else 0
        need(res == good and not nc and not nl.missing(x) and "could not put back" not in out,
             "calm %s%s: %s, NOT CHECKED %s, missing %s: %r" % (via, " gone-before" if gone_before else "", res, nc[:1],
                                                                nl.missing(x)[:2], out.strip()[-300:]))
        if gone_before:
            d2 = x["dirs"][2]
            need(not os.path.exists(d2) and (d2 + "/") not in out,
                 "calm-gone: the folder deleted with its lines before T was named or put back: %r" % out.strip()[-300:])
    return run


CTL = [("G1-cli", g("cli")), ("G1-nothing", g("cli", False)), ("G1-window", g("window", False)),
       ("calm-cli", calm("cli")), ("calm-nothing", calm("cli", False)), ("calm-window", calm("window", False)),
       ("calm-gone", calm("cli", True, True))]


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
    need("    if mark is not None:\n        if home is not None:" in t.stdout, "CONTROL: %s already has this fix" % rev)
    d = tempfile.mkdtemp(prefix="sk-cn-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_CLOCKNAMES_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (rev, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    return res


def control(mac):
    res = tree_results(MAIN)
    for n, v in res.items():
        print("      control main %s %s: %s" % (MAIN, n, v[:170]), flush=True)
    bad = ["main passed %s" % n for n, v in res.items() if n.startswith("G") and v == "PASSED"]
    bad += ["main not calm on %s" % n for n, v in res.items() if n.startswith("calm") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("G1 cli: clock time, one delete heard after T, an untouched folder's 6 files lost with no line: exit 1, all "
           "named", g("cli")),
          ("G1 nothing heard after T, the same loss: exit 1, all named", g("cli", False)),
          ("G1 window (alice): the window's clock-time go-back: ok false, all named", g("window", False)),
          ("calm cli: nothing lost: exit 0, nothing named, no NOT CHECKED", calm("cli")),
          ("calm nothing heard, nothing lost: exit 0", calm("cli", False)),
          ("calm window: ok true, no NOT CHECKED", calm("window", False)),
          ("calm-gone: a folder deleted with its lines before T is not named", calm("cli", True, True)),
          ("CONTROL: main %s fails every G case and is calm on every calm case [control fails]" % MAIN, control)]

if __name__ == "__main__":
    if os.environ.get("SK_CLOCKNAMES_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
