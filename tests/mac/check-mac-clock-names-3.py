#!/usr/bin/env python3
"""Mac: a go-back asked while a service that has just started is still on its first walk never calls a file it owes
"already gone" (lane clock-names-3; gate on 2225854, 11-28, W1, the Mac side of tests/win/check-win-clock-names-3.py),
and its "cannot tell" line names the stops it means (W2).

2225854's wait_caught took the service's "caught" as caught even when it said watching false (its first walk not done,
so its start line, up_note, not written yet): the newest stop had no span and a file deleted while it was stopped,
after T, was said "already gone at that time; left as it is", exit 0.

  walking      a stop between the snapshot and T (its start line), T, stopped again, d3's files deleted, started
               again and still on its first walk (the service's socket says watching false): cmd_back puts nothing
               back, exit 3, "first look", no "already gone" line.
  walking-as   the same with --as-written: exit 1, each d3 file named, "cannot tell", none said already gone.
  both-sides   a stop before T and one after it, d3's files deleted in the second, both start lines: exit 1, named,
               the line names the stop before that time and the stop after it, never "which takes in that time".

SUBSTITUTED: the service's socket is a stand-in that answers every "caught" with watching false, state caught (as the
real service's caught does while its walk runs), down_from the stop time; SK_SOCK points to it.  BACK_WAIT and
MARK_WAIT are set short.  Not covered: tmutil, APFS, FSEvents, a Mac, serve.  `sudo sk back` on a real Mac also asks
first_look_refusal before cmd_back, so there the CLI refused already; cmd_back and wait_caught are what this checks.
CONTROL: 2225854's skd/mac.py (SK_CN3_BASE) fails all three.
"""
import importlib.util, io, json, os, re, shutil, socket, subprocess, sys, tempfile, threading
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
spec = importlib.util.spec_from_file_location("cn3_mac_cn2", os.path.join(HERE, "check-mac-clock-names-2.py"))
cn2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn2)
nl, ui, need = cn2.nl, cn2.ui, cn2.need
BASE = os.environ.get("SK_CN3_BASE") or "2225854"
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn(ui.mac)
        print("ok    " + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print("FAIL  %s: %s: %s" % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


class FakeService:
    """A socket that answers {"cmd": "caught"} the way a service on its first walk does."""

    def __init__(self, down_from):
        self.dir = tempfile.mkdtemp(prefix="skcn3")
        self.path = os.path.join(self.dir, "s")
        self.down_from = down_from
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(self.path)
        self.s.listen(8)
        self.stop = False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.stop:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            try:
                buf = b""
                while b"\n" not in buf:
                    x = c.recv(65536)
                    if not x:
                        break
                    buf += x
                a = {"ok": True, "watching": False, "lag": True, "now": 0, "state": "caught", "behind_from": None,
                     "waiting": 0, "down_from": self.down_from}
                c.sendall(json.dumps(a).encode() + b"\n")
            except OSError:
                pass
            finally:
                c.close()

    def close(self):
        self.stop = True
        self.s.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def base_scene(mac):
    x = nl.world(mac)
    w = x["w"]
    c = w.p.clock
    w.p.clock -= 8
    cn2.up(mac, w.eng, None)
    w.p.clock = c
    cn2.stop_lose(x, [])                # a stop between the snapshot and T: its start line is written
    w.p.clock += 5
    T = w.p.now()
    w.p.clock += 5
    lost = [p for p in x["files"] if os.path.dirname(p) == x["dirs"][3]]
    return x, T, lost


def cli_back(mac, x, T, extra):
    w = x["w"]
    out, err = io.StringIO(), io.StringIO()
    old = {n: getattr(mac, n) for n in ("BACK_WAIT", "MARK_WAIT") if hasattr(mac, n)}
    for n in old:
        setattr(mac, n, 0.3)
    try:
        rc = mac.cmd_back(["sk", "back", "%ds" % int(w.p.now() - T + 1)] + extra, w.eng, out, err)
    finally:
        for n, v in old.items():
            setattr(mac, n, v)
    return rc, out.getvalue() + err.getvalue()


def walking(mac, extra):
    x, T, lost = base_scene(mac)
    w = x["w"]
    was = w.p.now()
    w.p.clock += 2
    for p in lost:
        os.unlink(p)
    nl.restart(x)                       # started again, its first walk not done: no start line yet
    w.p.clock += 5
    svc = FakeService(was)
    old = os.environ.get("SK_SOCK")
    os.environ["SK_SOCK"] = svc.path
    try:
        return cli_back(mac, x, T, extra) + (lost,)
    finally:
        if old is None:
            os.environ.pop("SK_SOCK", None)
        else:
            os.environ["SK_SOCK"] = old
        svc.close()


def c_walking(mac):
    rc, out, lost = walking(mac, [])
    need(not cn2.gone_lines(out), "walking: said already gone: %s" % cn2.gone_lines(out)[:1])
    need(rc == 3 and "Nothing was put back" in out and "first look" in out, "walking: exit %s: %r" % (rc, out[-400:]))


def owed_lines(out, lost):
    # gate on 4605bfa, 11-28, FAIL 2: every "cannot tell" line holds "(then it was already gone, and nothing is owed)",
    # so a test for "already gone" anywhere in the line dropped every owed line; only an already-gone line starts so
    return [l for l in out.splitlines() if any(p in l for p in lost)
            and not l.lstrip().startswith("already gone at that time;")]


def c_walking_as(mac):
    rc, out, lost = walking(mac, ["--as-written"])
    need(not any(p in l for p in lost for l in cn2.gone_lines(out)), "walking-as: an owed file said already gone: %s"
         % cn2.gone_lines(out)[:1])
    ls = owed_lines(out, lost)
    named = [p for p in lost if any(p in l for l in ls)]
    need(rc == 1 and len(named) == len(lost), "walking-as: exit %s, %d of %d named: %r" % (rc, len(named), len(lost),
                                                                                        out[-400:]))
    need(all("cannot tell whether the file went before that time" in l for l in ls), "walking-as: %s" % ls[:1])


def c_both_sides(mac):
    x, T, lost = base_scene(mac)
    cn2.stop_lose(x, lost)
    rc, out, _ = cn2.go(x, T, "cli")
    ls = owed_lines(out, lost)
    named = [p for p in lost if any(p in l for l in ls)]
    need(rc == 1 and len(named) == len(lost), "both-sides: exit %s, %d of %d named: %r" % (rc, len(named), len(lost),
                                                                                        out[-400:]))
    need(not any("which takes in that time" in l for l in ls), "both-sides: says a stop took in that time: %s" % ls[:1])
    need(all(", before that time, and from " in l and ", after it, so it cannot tell" in l for l in ls),
         "both-sides: the line does not name the stop before and the stop after: %s" % ls[:1])


CASES = [("walking", c_walking), ("walking-as", c_walking_as), ("both-sides", c_both_sides)]


def control_child():
    for name, fn in CASES:
        try:
            fn(ui.mac)
            print("RESULT %s PASSED" % name, flush=True)
        except Exception as e:
            print("RESULT %s %s" % (name, ("%s: %s" % (e.__class__.__name__, e)).replace("\n", " ")[:200]), flush=True)


def control(mac):
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % BASE], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, "CONTROL: could not read %s:skd/mac.py: %s" % (BASE, t.stderr[:200]))
    need("def unheard_spans(" in t.stdout and "def span_words(" not in t.stdout,
         "CONTROL: %s is not the tree before this fix" % BASE)
    d = tempfile.mkdtemp(prefix="sk-cn3-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_CN3_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CASES), "CONTROL %s: %d of %d results: %s" % (BASE, len(res), len(CASES), (r.stdout + r.stderr)[-400:]))
    for n, v in res.items():
        print("      control %s %s: %s" % (BASE, n, v[:170]), flush=True)
    bad = [n for n, v in res.items() if v == "PASSED"]
    need(not bad, "CONTROL: %s passed a case, so the check does not show the bug: %s" % (BASE, bad))


CHECKS = [("walking: go-back during the first walk after a restart: nothing put back, exit 3, no \"already gone\"", c_walking),
          ("walking-as: the same with --as-written: exit 1, each named, \"cannot tell\"", c_walking_as),
          ("both-sides: stops before and after T: the line names both, never \"which takes in that time\"", c_both_sides),
          ("CONTROL: %s fails all three [control fails]" % BASE, control)]

if __name__ == "__main__":
    if os.environ.get("SK_CN3_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
