#!/usr/bin/env python3
"""Mac: a clock-time go-back does not call a file it never owed NOT PUT BACK (found in testing 28 Nov;
the Mac side of tests/win/check-win-clock-names-2.py).

  before       stopped, d3's 6 files deleted, started again (up_note), then T: exit 0, each "already gone at that time;
               left as it is", no NOT PUT BACK; the file heard after T is put back.
  before-dry   the same as a preview: exit 0, each "would be left as it is".
  window       the window's clock-time go-back as alice: ok true, nothing lost in not_restored, the steps say already gone.
  after        T, then stopped, d3's files deleted, started again: exit 1, each named (owed, as on 8bf9b8b).
  span         stopped, d3's files deleted, T while it was stopped, started again: exit 1, named, "cannot tell".
  old-diary    the before scene with no start line (an older build's diary): exit 1, named, as 8bf9b8b.
  start-line   up_note: down_from is status.json's time, the line's time is not before the call; unheard_spans.

SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume.  STAND-IN: the service
stopped and started is nl.restart plus up_note with the time before the deletes (serve and its ServiceState hook are not
run here).  Not covered: tmutil, APFS, FSEvents, a Mac.
CONTROL: 8bf9b8b's skd/mac.py (SK_CN2_BASE) beside these tests fails before, before-dry and window and passes after, span
and old-diary, the start line written by hand where it has no up_note."""
import importlib.util, io, os, re, shutil, subprocess, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
spec = importlib.util.spec_from_file_location("cn2_mac_nl", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
BASE = os.environ.get("SK_CN2_BASE") or "8bf9b8b"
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


def up(mac, eng, was):
    """The service is watching again.  On the CONTROL tree (no up_note) the same line, written by hand."""
    if hasattr(mac, "up_note"):
        return mac.up_note(eng, was)
    f = {"op": "note", "up": True, "note": "the service started"}
    if was is not None:
        f["down_from"] = was
    return eng.diary.append((int(eng.p.now() * 1000) + 1) / 1000.0, **f)


def stop_lose(x, files):
    w, mac = x["w"], x["mac"]
    was = w.p.now()
    w.p.clock += 2
    for p in files:
        os.unlink(p)
    nl.restart(x)
    if x.get("starts", True):                   # old-diary: an older build wrote no start line at all
        up(mac, w.eng, was)
    w.p.clock += 5


def scene(mac, shape, starts=True):
    x = nl.world(mac)
    x["starts"] = starts
    w = x["w"]
    if starts:
        c = w.p.clock
        w.p.clock -= 8                      # the service started before the bookmark's snapshot
        up(mac, w.eng, None)
        w.p.clock = c
    lost = [p for p in x["files"] if os.path.dirname(p) == x["dirs"][3]]
    if shape == "before":
        stop_lose(x, lost)
        T = w.p.now()
        w.p.clock += 5
    elif shape == "after":
        w.p.clock += 5
        T = w.p.now()
        w.p.clock += 5
        stop_lose(x, lost)
    else:                                   # span
        was = w.p.now()
        w.p.clock += 2
        for p in lost:
            os.unlink(p)
        w.p.clock += 5
        T = w.p.now()                       # while the service was stopped
        nl.restart(x)
        up(mac, w.eng, was)
        w.p.clock += 5
    f0 = x["files"][0]
    os.unlink(f0)
    w.eng.reconcile_paths([f0])             # heard after T: put back
    w.p.clock += 5
    return x, T, lost


def go(x, T, via, dry=False):
    w, mac = x["w"], x["mac"]
    if via == "window":
        w.state.note_started()
        w.state.note_walked()
        w.up()
        r = w.ask(ui.ALICE, {"cmd": "back", "t": T, "dry": dry} if dry else {"cmd": "back", "t": T}, 60)
        rows = "\n".join("%s: %s" % (q.get("path"), q.get("why")) for q in r.get("not_restored") or [] if isinstance(q, dict))
        return r.get("ok"), rows, "\n".join(str(s) for s in r.get("steps") or [])
    o = io.StringIO()
    rc = mac.run_back(w.eng, "%ds" % int(w.p.now() - T + 1), o, dry=dry)
    return rc, o.getvalue(), o.getvalue()


def gone_lines(out):
    return [l for l in out.splitlines() if "already gone at that time;" in l]


def c_before(dry=False):
    def run(mac):
        x, T, lost = scene(mac, "before")
        rc, out, _ = go(x, T, "cli", dry)
        g = gone_lines(out)
        named = [p for p in lost if any(p in l for l in g)]
        need(rc == 0, "before%s: exit %s: %r" % (" dry" if dry else "", rc, out.strip()[-400:]))
        need(not any(p in l for p in lost for l in out.splitlines() if "already gone" not in l),
             "before: a lost file named outside an already-gone line: %r" % out.strip()[-300:])
        need(len(named) == len(lost), "before: %d of %d said already gone: %r" % (len(named), len(lost), out.strip()[-300:]))
        tail = "would be left as it is" if dry else "left as it is"
        need(all(tail in l for l in g), "before: wording: %s" % g[:1])
        if not dry:
            f0 = x["files"][0]
            need(os.path.exists(f0) and open(f0).read() == x["want"][f0], "before: the file heard after T was not put back")
            need(all(not os.path.exists(p) for p in lost), "before: a file gone before T was put back")
    return run


def c_window(mac):
    x, T, lost = scene(mac, "before")
    ok, rows, steps = go(x, T, "window")
    need(not any(p in rows for p in lost), "window: not_restored names a file gone before T: %r" % rows[:300])
    need(ok is True, "window: ok %s: %r" % (ok, (rows + "\n" + steps)[-300:]))
    need("already gone at that time" in steps, "window: the steps do not say already gone: %r" % steps[-300:])


def c_owed(shape, starts=True, words=None):
    def run(mac):
        x, T, lost = scene(mac, shape, starts)
        rc, out, _ = go(x, T, "cli")
        named = [p for p in lost if p in out and not any(p in l for l in gone_lines(out))]
        need(rc == 1 and len(named) == len(lost), "%s: exit %s, %d of %d named owed: %r"
             % (shape, rc, len(named), len(lost), out.strip()[-400:]))
        if words:
            need(words in out, "%s: no %r: %r" % (shape, words, out.strip()[-400:]))
    return run


def c_start_line(mac):
    x = nl.world(mac)
    w = x["w"]
    t0 = w.p.now()
    w.p.clock += 3
    r = mac.up_note(w.eng, t0)
    need(r.get("up") is True and r.get("down_from") <= t0 and r["t"] >= w.p.now(), "line: %s" % r)
    r2 = mac.up_note(w.eng, None)
    need("down_from" not in r2, "first start: %s" % r2)
    sp = mac.unheard_spans(w.eng.diary.read())
    need(sp[0][0] == -mac.UNHEARD_INF and sp[1] == (r["t"], r2["t"]), "spans: %s" % sp)


CASES = [("before", c_before()), ("before-dry", c_before(True)), ("window", c_window), ("after", c_owed("after")),
         ("span", c_owed("span")), ("old-diary", c_owed("before", starts=False))]
FIXED = ("before", "before-dry", "window")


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
    need("def unheard_spans(" not in t.stdout, "CONTROL: %s already has this fix" % BASE)
    d = tempfile.mkdtemp(prefix="sk-cn2-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_CN2_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    need(len(res) == len(CASES), "CONTROL %s: %d of %d results: %s" % (BASE, len(res), len(CASES), (r.stdout + r.stderr)[-400:]))
    for n, v in res.items():
        print("      control %s %s: %s" % (BASE, n, v[:170]), flush=True)
    bad = [n for n in FIXED if res[n] == "PASSED"] + [n for n, v in res.items() if n not in FIXED and v != "PASSED"]
    need(not bad, "CONTROL: %s did not fail the fixed cases or did not pass the others: %s" % (BASE, bad))


CHECKS = [("before: deleted while stopped, before T: exit 0, each \"already gone at that time; left as it is\"", c_before()),
          ("before-dry: the preview: exit 0, each \"would be left as it is\"", c_before(True)),
          ("window: ok true, nothing gone before T in not_restored, the steps say already gone", c_window),
          ("after: deleted while stopped, after T: exit 1, each named", c_owed("after")),
          ("span: T while the service was stopped: exit 1, named, \"cannot tell\"",
           c_owed("span", words="cannot tell whether the file went before that time")),
          ("old-diary: no start line: exit 1, named (as before)", c_owed("before", starts=False)),
          ("start-line: up_note writes down_from and a time not before the call", c_start_line),
          ("CONTROL: %s fails before, before-dry and window, passes the others [control fails]" % BASE, control)]

if __name__ == "__main__":
    if os.environ.get("SK_CN2_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
