#!/usr/bin/env python3
"""Mac: the gate on branch name-every-loss-5 3e88e9c (the name-every-loss-5-gate notes, kept private, P-3), the late line
(lane nl6-1127).

  P-3  `sudo sk mark` (cmd_mark): a file made in tmutil's last moments reaches the service 0.2 s later (FSEvents
      latency), after tmutil has returned.  3e88e9c waited for the service only at the press, so the file's line came
      after the bookmark pair and a go-back counted it as made after the bookmark: lost, it was named nowhere, exit 0.
      Now cmd_mark waits again once tmutil returns, so the line comes before the bookmark's.
      - lost with no line (unheard delete): exit 1, named.  The window's go-back: ok false, named.
      - deleted with a line (heard delete): put back from its kept copy (exit 0, there again), or named with exit 1;
        never gone and unnamed.
      - kept: exit 0, no NOT CHECKED, left as it is.
      - ORDER: the late line is numbered before the snapshot line, the pair is still one after the other, for_mark linked.
      - tmutil fails: the wait still runs before the bookmark line; the late file, lost, is named.
  calm  nothing made: exit 0 (rc of cmd_mark 0), no late words, the go-back exit 0 with no NOT CHECKED, and the whole
      mark took at most SETTLE + 1 s of the fake clock (no hang).
  slow  the service is still behind when the second wait gives up: the bookmark is taken anyway (mN printed, rc 0) and
      the late words are said, as for the press-time wait; both waits are given MARK_WAIT.

SUBSTITUTED: the service is a fake.  A change made at fake time t is heard at t + 0.2; the fake wait(need) writes down
every change heard at or before need (the shape of Lag.caught "behind": arrival <= need), and anything left is written
down after the mark returns (the service catching up later).  A snapshot is a copy of the fake volume at the instant
snapshot_create is called (as check-mac-name-every-loss.py).  Not covered: tmutil, FSEvents, the real service's Lag, a Mac.
CONTROL: 3e88e9c's skd/mac.py (SK_NAMELOSS6_BASE).  It has no cmd_mark, so the control runs 3e88e9c's own mark lines
(wait at the press, then eng.mark()), after checking they are in that file word for word: every P-3 case fails there,
every calm case passes."""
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
spec = importlib.util.spec_from_file_location("nl_mac_6", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
spec5 = importlib.util.spec_from_file_location("nl_mac_6_5", os.path.join(HERE, "check-mac-name-every-loss-5.py"))
c5 = importlib.util.module_from_spec(spec5)
spec5.loader.exec_module(c5)
ui = nl.ui
BASE = os.environ.get("SK_NAMELOSS6_BASE") or "3e88e9c"
OLD_MARK = ('            t0, late = time.time(), None\n'
            '            if not os.path.exists(eng.diary.path) or os.access(eng.diary.path, os.R_OK):\n'
            '                late = wait_caught(t0, MARK_WAIT, "the bookmark", sys.stderr)\n'
            '            n, snap = eng.mark()\n')
LATENCY = 0.2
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


class Service:
    """The fake service: heard(path) at fake time t, written down by wait(need) once heard <= need."""

    def __init__(self, w, behind=None):
        self.w, self.pending, self.calls, self.behind = w, [], [], behind

    def heard(self, path):
        self.pending.append((self.w.p.now() + LATENCY, path))

    def wait(self, need_t, limit, what, err):
        self.calls.append((need_t, limit))
        if self.behind is not None and len(self.calls) == self.behind:
            return ("behind", need_t - 0.5, 3)
        due = [p for t, p in self.pending if t <= need_t]
        self.pending = [(t, p) for t, p in self.pending if t > need_t]
        if due:
            self.w.eng.reconcile_paths(due)
        return None

    def catch_up(self):
        if self.pending:
            self.w.eng.reconcile_paths([p for _, p in self.pending])
        self.pending = []


def sleeper(w):
    def sleep(s):
        w.p.clock += s
    return sleep


def the_mark(mac, w, svc, out, err):
    """`sudo sk mark` with the fake service: this tree's cmd_mark, or (no cmd_mark: the control) 3e88e9c's own lines."""
    if hasattr(mac, "cmd_mark"):
        return mac.cmd_mark(w.eng, out, err, wait=svc.wait, clock=w.p.now, sleep=sleeper(w))
    svc.wait(w.p.now(), mac.MARK_WAIT, "the bookmark", err)      # OLD_MARK, line 3
    n, snap = w.eng.mark()                                        # OLD_MARK, line 4
    print("m%d" % n, file=out)
    return 0


def mark_with(x, svc, made=None, fail=False):
    """A mark whose tmutil takes 3 s; made(), if given, makes a file 0.1 s before tmutil returns (heard 0.1 s after).
    fail: tmutil then fails.  -> (rc, mN, stdout, stderr, fake seconds the mark took, when tmutil returned)."""
    w = x["w"]
    orig = w.p.snapshot_create
    seen = {}

    def slow():
        w.p.clock += 1.0
        d = None if fail else orig()        # the snapshot's instant
        w.p.clock += 1.9
        if made:
            made()
        w.p.clock += 0.1
        seen["back"] = w.p.now()
        if fail:
            raise OSError("tmutil: failed")
        return d
    w.p.snapshot_create = slow
    o, e = io.StringIO(), io.StringIO()
    t = w.p.now()
    try:
        rc = the_mark(x["mac"], w, svc, o, e)
    finally:
        w.p.snapshot_create = orig
    svc.catch_up()
    m = re.match(r"m(\d+)", o.getvalue())
    need(m, "no mN printed: %r %r" % (o.getvalue(), e.getvalue()))
    return rc, int(m.group(1)), o.getvalue(), e.getvalue(), w.p.now() - t, seen["back"]


def late_file(x, svc):
    w = x["w"]
    nf = os.path.join(x["top"], "late.txt")

    def made():
        w.write(nf, "late\n")
        svc.heard(nf)
    return nf, made


def p3(fate, via, fail=False):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        svc = Service(w)
        nf, made = late_file(x, svc)
        rc, mk, o, e, took, back = mark_with(x, svc, made, fail)
        w.p.clock += 5
        if fate != "kept":
            os.unlink(nf)
            if fate == "heard":
                w.eng.reconcile_paths([nf])
        w.p.clock += 5
        res, out = c5.go(x, mk, via)
        line = [r["n"] for r in w.eng.diary.read() if r.get("path") == nf][:1]
        if fate == "kept":
            nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
            good = True if via == "window" else 0
            need(res == good and not nc and os.path.exists(nf), "P-3 kept %s: %s, NOT CHECKED %s, there %s: %r"
                 % (via, res, nc[:1], os.path.exists(nf), out.strip()[-300:]))
            return
        bad, good = (False, True) if via == "window" else (1, 0)
        named = res == bad and nf in out and not os.path.exists(nf)
        put_back = res == good and os.path.exists(nf) and open(nf).read() == "late\n"
        need(named or (fate == "heard" and put_back),
             "P-3 %s %s%s: the late line n %s, bookmark m%d: %s, named %s, there after %s: %r"
             % (fate, via, " (tmutil failed)" if fail else "", line, mk, res, nf in out, os.path.exists(nf),
                out.strip()[-300:]))
    return run


def order(mac):
    x = nl.world(mac)
    w = x["w"]
    svc = Service(w)
    nf, made = late_file(x, svc)
    rc, mk, o, e, took, back = mark_with(x, svc, made)
    recs = w.eng.diary.read()
    m = [r for r in recs if r.get("op") == "mark" and r["n"] == mk]
    s = [r for r in recs if r.get("op") == "snapshot" and r.get("for_mark") == mk]
    ln = [r for r in recs if r.get("path") == nf]
    need(len(m) == 1 and len(s) == 1 and ln, "ORDER: mark lines %d, snapshot lines %d, late lines %d" % (len(m), len(s), len(ln)))
    m, s, ln = m[0], s[0], ln[0]
    need(ln["n"] < s["n"], "ORDER: the late line (n %d) comes after the snapshot line (n %d) of m%d" % (ln["n"], s["n"], mk))
    need(s["n"] + 1 == m["n"], "ORDER: the pair is not one after the other: n %d, m%d" % (s["n"], m["n"]))
    need(s["t0"] < m["t"] and m["t"] >= back - 0.001 and ln["t"] <= m["t"],
         "ORDER: t0 %s, tmutil back %.3f, late t %s, bookmark t %s" % (s["t0"], back, ln["t"], m["t"]))


def calm(via):
    def run(mac):
        x = nl.world(mac)
        w = x["w"]
        svc = Service(w)
        rc, mk, o, e, took, back = mark_with(x, svc)
        need(rc == 0 and not e.strip(), "calm: rc %s, said %r" % (rc, e.strip()[:200]))
        need(took <= 3.0 + mac.SETTLE + 1.0, "calm: the mark took %.1f fake seconds" % took)
        w.p.clock += 5
        res, out = c5.go(x, mk, via)
        nc = [l for l in out.splitlines() if "NOT CHECKED" in l]
        good = True if via == "window" else 0
        need(res == good and not nc and not nl.missing(x), "calm %s: %s, NOT CHECKED %s, missing %s: %r"
             % (via, res, nc[:1], nl.missing(x)[:2], out.strip()[-300:]))
    return run


def slow(mac):
    x = nl.world(mac)
    w = x["w"]
    svc = Service(w, behind=2)
    rc, mk, o, e, took, back = mark_with(x, svc)
    need(rc == 0 and o.startswith("m%d" % mk), "slow: rc %s, out %r" % (rc, o))
    need(len(svc.calls) == 2 and all(l == mac.MARK_WAIT for _, l in svc.calls),
         "slow: waits asked %s (want two, each MARK_WAIT %s)" % (svc.calls, mac.MARK_WAIT))
    need("behind" in e and "counts as made after it" in e, "slow: the late words were not said: %r" % e[:300])
    need(svc.calls[1][0] >= back, "slow: the second wait asked for %.3f, before tmutil returned %.3f" % (svc.calls[1][0], back))


CTL = [("F-P3-unheard-cli", p3("unheard", "cli")), ("F-P3-heard-cli", p3("heard", "cli")),
       ("F-P3-unheard-window", p3("unheard", "window")), ("F-order", order),
       ("calm-kept-cli", p3("kept", "cli")), ("calm-cli", calm("cli")), ("calm-window", calm("window"))]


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
    need("def cmd_mark(" not in t.stdout, "CONTROL: %s is not before this fix" % BASE)
    need(t.stdout.count(OLD_MARK) == 1, "CONTROL: %s's mark lines are not the ones this control runs" % BASE)
    d = tempfile.mkdtemp(prefix="sk-nl6-macctl-", dir=os.environ.get("SK_CTL_DIR"))
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS6_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CTL), "CONTROL %s: %d of %d results: %s" % (BASE, len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    for n, v in res.items():
        print("      control %s %s: %s" % (BASE, n, v[:170]), flush=True)
    bad = ["%s passed %s" % (BASE, n) for n, v in res.items() if n.startswith("F") and v == "PASSED"]
    bad += ["%s not calm on %s" % (BASE, n) for n, v in res.items() if n.startswith("calm") and v != "PASSED"]
    need(not bad, "CONTROL: %s" % bad)


CHECKS = [("P-3 cli: made in tmutil's last moments, heard after it returned, lost with no line: exit 1, named",
           p3("unheard", "cli")),
          ("P-3 cli: the same, deleted with a line: put back, or named with exit 1", p3("heard", "cli")),
          ("P-3 window: the same, lost with no line: ok false, named", p3("unheard", "window")),
          ("P-3 tmutil fails: the wait still runs first; the late file, lost with no line, is named", p3("unheard", "cli", True)),
          ("ORDER: the late line comes before the pair; the pair one after the other, for_mark linked", order),
          ("calm cli: the late file kept: exit 0, no NOT CHECKED, left as it is", p3("kept", "cli")),
          ("calm window: the late file kept: ok true", p3("kept", "window")),
          ("calm cli: nothing made: rc 0, nothing said, no hang, go-back exit 0", calm("cli")),
          ("calm window: nothing made: ok true", calm("window")),
          ("slow: the service still behind after the second wait: mN taken anyway, the late words said, MARK_WAIT each", slow),
          ("CONTROL: %s fails every P-3 case and ORDER and is calm on every calm case [control fails]" % BASE, control)]

if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS6_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
