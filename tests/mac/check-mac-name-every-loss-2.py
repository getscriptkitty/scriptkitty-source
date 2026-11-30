#!/usr/bin/env python3
"""Mac: a go-back never ends exit 0, or "N could not be put back" with nothing else said, while files it should have
put back are missing (lane nl2-1127; the gate on branch name-every-loss, the name-every-loss-gate notes, kept private).

Cases (the gate's A2, C, D on the Mac, and A, B, E, F, R5, R6 made for it):
  A   the bookmark's snapshot is gone (deleted by macOS for room): its top cannot be read: NOT CHECKED, exit not 0 (R1).
  A2  the bookmark's tmutil failed, no snapshot of ours at or before the time: NOT CHECKED, exit not 0; on main the
      note was for a folder gone whole only, and the Mac computes its scope after the put-back, so it was never said (R2).
  B   a folder inside the snapshot that cannot be read: NOT CHECKED naming it, exit not 0; the rest named (R3).
  C   a folder still there whose files were all lost with no line (R4): named.
  D   every line lost (rm -rf, service killed, restart) (R4): named; from the window as alice too.
  E/F a folder deleted or renamed on purpose (heard) before the time is never named; also with a bookmark whose own
      snapshot failed, so the whole-tree look reads the older one.
  R5  a root on a second disk: read from that disk's snapshot; with none there: NOT CHECKED naming it, exit not 0.
  R6  past 500 window rows the rest is one row with its count, so the counts add up.
  budget: the whole-tree look past its name budget (set small): NOT CHECKED, exit not 0.
SUBSTITUTED (as tests/mac/check-mac-name-every-loss.py): a snapshot is a copy of the fake volume; a second disk is the
fake's volume_root answering another name for one root, and opening a snapshot there failing as mount_apfs would when
the disk has no snapshot of that name.  Not covered: tmutil, mount_apfs, a Mac.
CONTROL: main e8023f2's skd/mac.py (SK_NAMELOSS2_BASE overrides) beside these tests: A, A2, B, C, D, D-window, R5, R6
(and time_whole) must fail there.  E/F pass on main too; their control is this tree with the "gone" set switched off."""
import contextlib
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
spec = importlib.util.spec_from_file_location("nl_mac_1", os.path.join(HERE, "check-mac-name-every-loss.py"))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
ui = nl.ui
BASE = os.environ.get("SK_NAMELOSS2_BASE") or "e8023f2"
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


def summary(out):
    m = re.search(r"\d+ left, (\d+) could not be put back\.( Not every place was checked[^.]*\.)?", out)
    return (int(m.group(1)), m.group(2) or "") if m else (None, "")


def rule(rc, out, miss, what):
    """Every missing file named or counted, exit not 0, "could not be put back" >= missing."""
    own, counted = nl.account(out, miss)
    n, _ = summary(out)
    need(miss, "%s: the case: nothing missing" % what)
    need(len(own) + counted >= len(miss) and rc != 0 and n is not None and n >= len(miss),
         "%s: rc %s, %d missing, %d named, %d counted, summary %s: %s" % (
             what, rc, len(miss), len(own), counted, n, [l[:120] for l in out.splitlines() if "NOT CHECKED" in l][:2]))


def not_checked(rc, out, what, words, place):
    notes = [l for l in out.splitlines() if l.startswith("NOT CHECKED") and words in l and place in l]
    need(rc not in (0, None), "%s: exit %s" % (what, rc))
    need(notes, "%s: no NOT CHECKED line with %r naming %s: %s" % (
        what, words, place, [l[:160] for l in out.splitlines() if "NOT CHECKED" in l][:3]))
    need("Not every place was checked" in summary(out)[1], "%s: the summary does not say not every place was checked: %r"
         % (what, (out.strip().splitlines() or [""])[-1][:160]))


def snap_dir(x):
    return os.path.join(x["w"].root, "snaps", x["snap"])


# ---- the cases
def a_snapshot_gone(mac):
    x = nl.killed(mac)
    need(x["snap"] and os.path.isdir(snap_dir(x)), "the case: the bookmark has a snapshot")
    shutil.rmtree(snap_dir(x))                  # macOS deleted it to make room; the diary still names it
    rc, out = nl.back(x)
    need(nl.missing(x), "the case: nothing missing")
    not_checked(rc, out, "A", "could not be read", x["w"].vol)


def world_nosnap(mac):
    """nl.world with the bookmark's tmutil failing (no snapshot ever made)."""
    ui.mac = mac
    w = ui.World(watching=False)
    nl.fake_snaps(w, mac)

    def bad():
        raise OSError("tmutil failed")
    w.p.snapshot_create = bad
    top = os.path.join(w.alice, "proj")
    files = [os.path.join(top, "d%d" % i, "f%03d.txt" % j) for i in range(4) for j in range(6)]
    for p in files:
        w.write(p, "%s\n" % p * 3)
    want = {p: open(p).read() for p in files}
    w.walk()
    w.p.clock += 5
    mk, snap = w.eng.mark()
    w.p.clock += 5
    return {"w": w, "mac": mac, "top": top, "dirs": [os.path.join(top, "d%d" % i) for i in range(4)], "files": files,
            "want": want, "mk": mk, "snap": snap}


def a2_no_snapshot(mac):
    x = world_nosnap(mac)
    need(x["snap"] is None, "the case: a snapshot was made")
    x["w"].p.clock += 5
    shutil.rmtree(x["top"])
    x["w"].eng.reconcile_paths([p for p in x["files"] if p.endswith("f000.txt")])
    nl.restart(x)
    rc, out = nl.back(x)
    need(nl.missing(x), "the case: nothing missing")
    # 11-28 (the gate on 8bf9b8b): the line names each place once, as its tops (mac.py _tops), so it may name a
    # folder that holds the lost one rather than the lost one's own path: it must name that folder or one above it
    top = x["top"].rstrip("/")
    lines = [l for l in out.splitlines() if l.startswith("NOT CHECKED") and "no snapshot of ours" in l]
    named = [q for l in lines for m in [re.search(r" holds (.*?), so files", l)] if m
             for q in re.split(r", | and \d+ more", m.group(1)) if q]
    need(any(top == q.rstrip("/") or top.startswith(q.rstrip("/") + "/") for q in named),
         "A2: the NOT CHECKED line names no place that holds %s: %s" % (top, [l[:200] for l in lines][:2]))
    not_checked(rc, out, "A2", "no snapshot of ours", "")


def b_unreadable(mac):
    if os.geteuid() == 0:
        need(False, "B: run as root, a folder with no permissions is still readable (not run)")
    x = nl.killed(mac)
    bad = x["dirs"][-1]
    sd = os.path.join(snap_dir(x), os.path.relpath(bad, x["w"].vol))
    os.chmod(sd, 0)
    try:
        rc, out = nl.back(x)
    finally:
        os.chmod(sd, 0o755)
    not_checked(rc, out, "B", "could not be read", bad)
    rest = [p for p in nl.missing(x) if not p.startswith(bad + "/")]
    own, counted = nl.account(out, rest)
    need(rest and len(own) + counted >= len(rest), "B: %d of %d missing outside it named" % (len(own) + counted, len(rest)))


def c_sibling(mac):
    x = nl.world(mac)
    d0, d1 = x["dirs"][0], x["dirs"][1]
    x["files"] = [p for p in x["files"] if p.startswith(d0 + "/") or p.startswith(d1 + "/")]
    f0 = [p for p in x["files"] if p.startswith(d0 + "/")][0]
    os.unlink(f0)
    for p in [p for p in x["files"] if p.startswith(d1 + "/")]:
        os.unlink(p)
    x["w"].eng.reconcile_paths([f0])
    nl.restart(x)
    rc, out = nl.back(x)
    miss = nl.missing(x)
    need(os.path.isdir(d1) and len(miss) == 6, "the case: d1 there, 6 missing: %d" % len(miss))
    rule(rc, out, miss, "C")


def d_no_line(mac):
    x = nl.world(mac)
    shutil.rmtree(x["top"])
    nl.restart(x)
    rc, out = nl.back(x)
    miss = nl.missing(x)
    need(len(miss) == len(x["files"]), "the case: every file missing")
    rule(rc, out, miss, "D")


def d_window(mac):
    ui.mac = mac
    x = nl.world(mac)
    shutil.rmtree(x["top"])
    nl.restart(x)
    w = x["w"]
    w.state.note_started()
    w.state.note_walked()
    w.up()
    pv = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"], "dry": True}, 60)
    lost = nl.missing(x)
    nr = list(pv.get("not_restored") or []) if isinstance(pv, dict) else []
    got = sum(1 for p in lost if any(r.get("path") == p for r in nr)) + sum(int(r.get("count") or 0) for r in nr)
    need(got == len(lost) and not pv.get("nothing"), "D window preview: %d of %d; %r" % (got, len(lost), str(pv)[:200]))
    r = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"]}, 60)
    miss = nl.missing(x)
    nr = list(r.get("not_restored") or []) if isinstance(r, dict) else []
    got = sum(1 for p in miss if any(y.get("path") == p for y in nr)) + sum(int(y.get("count") or 0) for y in nr)
    need(miss and r.get("ok") is False and got == len(miss),
         "D window: %d missing, %d named or counted, ok %s; %r" % (len(miss), got, r.get("ok"), str(r)[:200]))


def ef_on_purpose(mac, rename=False, bookmark=False):
    """d3 deleted (or renamed to d3x) on purpose, every change heard, after the snapshot and before the time; then the
    rest wrecked with most deletes lost.  bookmark: the time is a bookmark whose own snapshot failed (the look reads
    every root whole from the older one); else a clock time."""
    x = nl.world(mac)
    w = x["w"]
    d3 = x["dirs"][-1]
    mine = [p for p in x["files"] if p.startswith(d3 + "/")]
    w.p.clock += 10
    if rename:
        os.rename(d3, d3 + "x")
        w.eng.reconcile_paths(mine + [os.path.join(d3 + "x", os.path.basename(p)) for p in mine])
    else:
        shutil.rmtree(d3)
        w.eng.reconcile_paths(mine)
    w.p.clock += 10
    if bookmark:
        def bad():
            raise OSError("tmutil failed")
        good = w.p.snapshot_create
        w.p.snapshot_create = bad
        mk, snap = w.eng.mark()
        w.p.snapshot_create = good
        need(snap is None, "the case: the second bookmark made a snapshot")
        spec = "m%d" % mk
    w.p.clock += 170
    rest = [p for p in x["files"] if p not in mine]
    t_late = w.p.now()
    if rename:
        for d in x["dirs"][:-1]:
            shutil.rmtree(d)                    # the rest gone with rm -rf, folder by folder (proj and d3x stay)
    else:
        shutil.rmtree(x["top"])                 # proj gone whole: its scope is read whole, d3 in it
    w.eng.reconcile_paths([p for p in rest if p.endswith("f000.txt")])     # one heard in each folder, the rest lost
    nl.restart(x)
    if not bookmark:
        w.p.clock = t_late + 60                  # "2m": T 60 s before the wreck, well after the on-purpose change
        spec = "2m"
    o = io.StringIO()
    rc = mac.run_back(w.eng, spec, o)
    out = o.getvalue()
    false = [p for p in mine if p in out] + [l for l in out.splitlines() if (d3 + " ") in l and "files under" in l]
    what = ("F" if rename else "E") + ("-bookmark" if bookmark else "")
    need(not false, "%s: named a folder %s on purpose before that time: %s" % (
        what, "renamed" if rename else "deleted", false[:2]))
    x["files"] = rest
    rule(rc, out, nl.missing(x), what)


def time_whole(mac):
    """A clock-time go-back after rm -rf proj with one delete heard (in d0): the scope is read before the put-back
    makes proj and d0 again, so proj is read whole and d1-d3's lost files are named (gate R2's note: the Mac read its
    scope after the put-back, so proj was only "flat" d0)."""
    x = nl.world(mac)
    w = x["w"]
    w.p.clock += 170
    t_late = w.p.now()
    shutil.rmtree(x["top"])
    w.eng.reconcile_paths([x["files"][0]])
    nl.restart(x)
    w.p.clock = t_late + 60
    o = io.StringIO()
    rc = mac.run_back(w.eng, "2m", o)
    out = o.getvalue()
    miss = nl.missing(x)
    need(os.path.isdir(x["dirs"][0]) and len(miss) == len(x["files"]) - 1, "the case: d0 back, %d missing" % len(miss))
    rule(rc, out, miss, "time_whole")


def second_volume(mac):
    """A root on a second disk (vol/outside here) with no snapshot of ours there: read from its own disk's snapshot,
    which cannot be opened: NOT CHECKED naming it; what the first disk lost is still named."""
    x = nl.world(mac, nd=2)
    w = x["w"]
    out_files = [os.path.join(w.other, "stuff", "g%d.txt" % i) for i in range(4)]
    for p in out_files:
        w.write(p, "%s\n" % p * 3)
    w.walk()
    w.p.clock += 5
    mk, snap = w.eng.mark()
    w.p.clock += 5
    x["mk"] = mk
    shutil.rmtree(os.path.join(w.other, "stuff"))
    shutil.rmtree(x["dirs"][0])
    nl.restart(x)
    vol2 = os.path.join(w.root, "vol2")
    old_vr, old_open = w.p.volume_root, w.p.open_snapshot
    w.p.volume_root = lambda path: vol2 if (path == w.other or path.startswith(w.other + "/")) else old_vr(path)

    @contextlib.contextmanager
    def opener(s, vol):
        if vol == vol2:
            raise OSError("could not open the snapshot: no snapshot of that name on this disk")
        with old_open(s, vol) as r:
            yield r
    w.p.open_snapshot = opener
    try:
        rc, out = nl.back(x)
    finally:
        w.p.volume_root, w.p.open_snapshot = old_vr, old_open
    not_checked(rc, out, "R5", "could not be opened", w.other)
    lost1 = [p for p in nl.missing(x) if p.startswith(x["dirs"][0] + "/")]
    own, counted = nl.account(out, lost1)
    need(lost1 and len(own) + counted >= len(lost1), "R5: the first disk's %d lost named %d" % (len(lost1), len(own) + counted))


def rows(mac):
    failed = [("/v/Users/alice/f%04d" % i, "gone") for i in range(600)] + [("/v/Users/alice/many", "70 files under ...")]
    r = mac._nr_rows(failed, {"/v/Users/alice/many": 70})
    total = sum(int(y.get("count") or 1) for y in r)
    need(len(r) <= 500 and total == 670, "R6: %d rows, they count %d of 670" % (len(r), total))


def budget(mac):
    x = nl.world(mac)
    shutil.rmtree(x["top"])
    nl.restart(x)
    old = mac.LOSS_WALK_MAX
    mac.LOSS_WALK_MAX = 5
    try:
        rc, out = nl.back(x)
    finally:
        mac.LOSS_WALK_MAX = old
    not_checked(rc, out, "budget", "past 5 names", x["w"].vol)


CTL = (("A", a_snapshot_gone), ("A2", a2_no_snapshot), ("B", b_unreadable), ("C", c_sibling), ("D", d_no_line),
       ("D-window", d_window), ("time_whole", time_whole), ("R5", second_volume), ("R6", rows))


def control_child():
    """Inside main's tree: print each case's outcome."""
    for name, fn in CTL:
        try:
            fn(ui.mac)
            print("RESULT %s PASSED" % name, flush=True)
        except Exception as e:
            print("RESULT %s %s" % (name, ("%s: %s" % (e.__class__.__name__, e)).replace("\n", " ")[:200]), flush=True)


def control(mac):
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % BASE], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, "CONTROL: could not read %s:skd/mac.py: %s" % (BASE, t.stderr[:200]))
    need("def name_losses(" in t.stdout and "deep_roots" not in t.stdout,
         "CONTROL: %s is not main before this branch" % BASE)
    d = tempfile.mkdtemp(prefix="sk-nl2-macctl-")
    try:
        os.makedirs(os.path.join(d, "skd"))
        open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
        os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
        shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
        r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                           env=dict(os.environ, SK_NAMELOSS2_ROLE="control"), capture_output=True, text=True, timeout=900)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    res = dict(re.findall(r"RESULT (\S+) (.*)", r.stdout))
    for n, v in res.items():
        print("      control main %s %s: %s" % (BASE, n, v[:170]), flush=True)
    need(len(res) == len(CTL), "CONTROL: %d of %d results: %s" % (len(res), len(CTL), (r.stdout + r.stderr)[-400:]))
    passed = [n for n, v in res.items() if v == "PASSED"]
    need(not passed, "CONTROL: main %s passed %s, so these checks do not show the bug there" % (BASE, passed))
    # E/F's own control: with the "gone" set off (every heard delete forgotten) the on-purpose folder must be named
    import inspect
    import textwrap
    errs = []
    orig = mac.name_losses
    fsrc = textwrap.dedent(inspect.getsource(orig))
    cut = '        if last and last[1] == "gone":\n            gone.add(path)\n'
    need(cut in fsrc, "CONTROL: the gone set moved")
    exec(compile(fsrc.replace(cut, "        pass\n"), mac.__file__, "exec"), mac.__dict__)   # name_losses, gone set off
    try:
        for rename, bm in ((False, False), (False, True), (True, True)):
            try:
                ef_on_purpose(mac, rename, bookmark=bm)
                errs.append(None)
            except Fail as e:
                errs.append(str(e))
    finally:
        mac.name_losses = orig
    print("      control E, E-bookmark, F-bookmark with the gone set off: %s" % [(e or "PASSED")[:110] for e in errs], flush=True)
    need(all(e and "named a folder" in e for e in errs), "CONTROL: E/F did not catch the false lines: %s" % errs)


CHECKS = [("A: the bookmark's snapshot gone: NOT CHECKED, exit 1", a_snapshot_gone),
          ("A2: no snapshot of ours (tmutil failed): NOT CHECKED, exit 1", a2_no_snapshot),
          ("B: a folder in the snapshot that cannot be read: NOT CHECKED names it, exit 1; the rest named", b_unreadable),
          ("C: a folder still there, its files lost with no line: named", c_sibling),
          ("D: every line lost: every file named", d_no_line),
          ("D-window: the same from the window as alice, and its preview", d_window),
          ("E: a folder deleted on purpose before that time is not named", lambda m: ef_on_purpose(m)),
          ("F: a folder renamed on purpose before that time is not named", lambda m: ef_on_purpose(m, True)),
          ("E-bookmark: the same, the bookmark's own snapshot failed (whole-tree look, older snapshot)",
           lambda m: ef_on_purpose(m, False, True)),
          ("F-bookmark: the same for a rename", lambda m: ef_on_purpose(m, True, True)),
          ("time_whole: a clock-time go-back reads its scope before the put-back: proj whole, the lost named", time_whole),
          ("R5: a root on a second disk with no snapshot there: NOT CHECKED, exit 1; the first disk's named", second_volume),
          ("R6: past 500 window rows, the last counts the rest", rows),
          ("budget: the whole-tree look past its name budget: NOT CHECKED, exit 1", budget),
          ("CONTROL: main %s fails A, A2, B, C, D, D-window, time_whole, R5, R6; E/F fail with the gone set off [control fails]" % BASE,
           control)]

if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS2_ROLE") == "control":
        control_child()
        sys.exit(0)
    for name, fn in CHECKS:
        check(name, fn)
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
