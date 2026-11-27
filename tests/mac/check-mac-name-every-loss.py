#!/usr/bin/env python3
"""A Mac go-back never says less than it lost: every file the bookmark's snapshot holds under the folders a go-back
handles that is still missing when it ends, and that no line names, is named (or counted per folder), and the exit is
not 0.

The shape (VM 118 cases 12b and 3 on Windows, 11-26; the Mac has the same hole by code read): the service is killed
while what it heard waits in its queue, so those deletes get no line; it starts again and walks (Engine.walk_all: the
index is rebuilt from the disk, and the docstring says changes made while it was not running are not in the diary).

FAKE Platform (tests/mac/check-mac-ui.py): SUBSTITUTED: a snapshot is a copy of the fake volume made at the bookmark,
read through the same reader shape (src_of, copy_out) as an APFS snapshot mounted by mount_apfs. Not covered: tmutil,
mount_apfs, FSEvents, a Mac.
CONTROL: the same cases on main 386be51's skd/mac.py (or SK_NAMELOSS_BASE): it must leave them unnamed."""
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
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
COUNT = re.compile(r"(\d+) files under (.+?) (?:could|would) not be put back and have no line of their own")
ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + ((": " + detail) if detail else ""), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def fake_snaps(w, mac):
    """SUBSTITUTED: each snapshot a copy of the fake volume."""
    snaps = []

    def create():
        date = "2026-11-27-%06d" % (len(snaps) + 1)
        d = os.path.join(w.root, "snaps", date)
        shutil.copytree(w.vol, d, symlinks=True,
                        ignore=lambda src, names: [n for n in names if n == ".scriptkitty"])
        snaps.append({"name": "com.apple.TimeMachine.%s.local" % date, "date": date, "t": w.p.now(), "dir": d})
        return date

    class R:
        def __init__(s, d):
            s.d = d

        def src_of(s, path):
            return os.path.join(s.d, os.path.relpath(path, w.vol))

        def copy_out(s, path, dest):
            src = s.src_of(path)
            if not os.path.isfile(src):
                raise FileNotFoundError("the file is not in that snapshot")
            shutil.copyfile(src, dest)

    @contextlib.contextmanager
    def opener(snap, vol):
        s = next(x for x in snaps if x["date"] == (snap.get("date") if isinstance(snap, dict) else snap))
        yield R(s["dir"])

    w.p.snapshot_create = create
    w.p.snapshots = lambda: [{k: v for k, v in s.items() if k != "dir"} for s in snaps]
    w.p.open_snapshot = opener
    return snaps


def world(mac, nd=4, per=6, extra=()):
    ui.mac = mac
    w = ui.World(watching=False)
    fake_snaps(w, mac)
    top = os.path.join(w.alice, "proj")
    dirs = [os.path.join(top, "d%d" % i) for i in range(nd)]
    files = [os.path.join(d, "f%03d.txt" % j) for d in dirs for j in range(per)] + [os.path.join(top, e) for e in extra]
    for p in files:
        w.write(p, "%s\n" % p * 3)
    want = {p: open(p).read() for p in files}
    w.walk()
    w.p.clock += 5
    mk, snap = w.eng.mark()
    w.p.clock += 5
    return {"w": w, "mac": mac, "top": top, "dirs": dirs, "files": files, "want": want, "mk": mk, "snap": snap}


def restart(x):
    """The service killed and started again: a new Engine on the same state, walking the disk."""
    w, mac = x["w"], x["mac"]
    w.p.clock += 30
    w.eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
    w.eng.walk_all()
    w.p.clock += 5


def missing(x):
    out = []
    for p in x["files"]:
        try:
            if open(p).read() == x["want"][p]:
                continue
        except OSError:
            pass
        out.append(p)
    return out


def back(x, *more):
    mac = x["mac"]
    o = io.StringIO()
    rc = mac.run_back(x["w"].eng, "m%d" % x["mk"], o, *more)
    return rc, o.getvalue()


def account(text, miss):
    own = [p for p in miss if (p + ":") in text or (p + " ") in text or text.rstrip().endswith(p) or (p + "\n") in text]
    counted = 0
    for n, folder in COUNT.findall(text):
        counted += int(n)
    return own, counted


def killed(mac):
    """12b: every file of two folders deleted while the queue was lost; then the service starts again."""
    x = world(mac)
    top = x["top"]
    x["w"].p.clock += 5
    heard = [p for p in x["files"] if p.endswith("f000.txt")]
    shutil.rmtree(top)
    x["w"].eng.reconcile_paths(heard)          # the notices it wrote down before it was killed
    restart(x)
    return x


def came_back_only(mac):
    """The only missing files are under folders that came back: d0 rm -rf'd with its notices heard for half its files,
    the rest lost with the queue; the go-back puts back the heard half (d0 comes back)."""
    x = world(mac)
    d0 = x["dirs"][0]
    fs = [p for p in x["files"] if p.startswith(d0 + "/")]
    x["w"].p.clock += 5
    shutil.rmtree(d0)
    x["w"].eng.reconcile_paths(fs[:3])
    restart(x)
    return x


def counted_case(mac):
    """Past LOSS_NAME_MAX: 3 folders of 40, all lost but one heard each: counted per folder."""
    x = world(mac, nd=3, per=40)
    x["w"].p.clock += 5
    shutil.rmtree(x["top"])
    x["w"].eng.reconcile_paths([p for p in x["files"] if p.endswith("f000.txt")])
    restart(x)
    return x


def lost_subfolders(mac):
    """One file of proj (its line written down) and proj still there; two folders in it gone with rm -rf while the
    queue was lost: read from the snapshot in full."""
    x = world(mac, nd=2, extra=("top.txt",))
    x["w"].p.clock += 5
    os.unlink(x["files"][-1])
    for d in x["dirs"]:
        shutil.rmtree(d)
    x["w"].eng.reconcile_paths([x["files"][-1]])
    restart(x)
    return x


def clean_case(mac):
    """Everything heard: everything back, nothing more said."""
    x = world(mac)
    x["w"].p.clock += 5
    shutil.rmtree(x["dirs"][0])
    x["w"].eng.reconcile_paths([p for p in x["files"] if p.startswith(x["dirs"][0] + "/")])
    return x


def case_result(mac, mk):
    x = mk(mac)
    rc, out = back(x)
    miss = missing(x)
    own, counted = account(out, miss)
    return x, rc, out, miss, own, counted


CASES = (("killed", killed), ("came_back_only", came_back_only))


def control_child():
    """Run inside main's tree: print each case's numbers."""
    for name, mk in CASES:
        x, rc, out, miss, own, counted = case_result(ui.mac, mk)
        print("RESULT %s rc=%s missing=%d named=%d counted=%d summary=%r" % (
            name, rc, len(miss), len(own), counted, (out.strip().splitlines() or [""])[-1][:120]), flush=True)


def control_tree(rev):
    """main's skd/mac.py beside this branch's tests/mac and ui (unchanged for the Mac go-back but for the count)."""
    t = subprocess.run(["git", "-C", ROOT, "show", "%s:skd/mac.py" % rev], capture_output=True, text=True, timeout=30)
    if t.returncode != 0:
        return None, "could not read %s:skd/mac.py: %s" % (rev, t.stderr[:200])
    if "def name_losses(" in t.stdout:
        return None, "%s already has the fix" % rev
    d = tempfile.mkdtemp(prefix="sk-nameloss-macctl-")
    os.makedirs(os.path.join(d, "skd"))
    open(os.path.join(d, "skd", "mac.py"), "w").write(t.stdout)
    os.symlink(os.path.join(ROOT, "ui"), os.path.join(d, "ui"))
    shutil.copytree(HERE, os.path.join(d, "tests", "mac"), ignore=shutil.ignore_patterns("__pycache__"))
    r = subprocess.run([sys.executable, os.path.join(d, "tests", "mac", os.path.basename(__file__))],
                       env=dict(os.environ, SK_NAMELOSS_ROLE="control"), capture_output=True, text=True, timeout=600)
    shutil.rmtree(d, ignore_errors=True)
    return r.stdout + r.stderr, None


def main():
    mac = ui.mac
    for name, mk in CASES + (("counted", counted_case), ("lost_subfolders", lost_subfolders)):
        x, rc, out, miss, own, counted = case_result(mac, mk)
        cnt = sum(int(n) for n, _ in COUNT.findall(out))
        summ = re.search(r"\d+ left, (\d+) could not be put back", out)
        check(name, miss and rc == 1 and len(own) + counted == len(miss) and summ and int(summ.group(1)) == len(miss)
              and (name != "counted" or cnt > 0),
              "rc %s, %d missing, %d named, %d counted, summary %r" % (
                  rc, len(miss), len(own), counted, summ.group(0) if summ else None))
    x, rc, out, miss, own, counted = case_result(mac, clean_case)
    check("clean", rc == 0 and not miss and "NOT CHECKED" not in out and "could not put back" not in out,
          "rc %s, %d missing; %r" % (rc, len(miss), out.strip()[-200:]))

    # a file deleted, with its line, after the snapshot and before the go-back's time is not named
    x = world(mac)
    w = x["w"]
    early = x["files"][0]
    w.p.clock += 10
    os.unlink(early)
    w.eng.reconcile_paths([early])
    w.p.clock += 170
    late = [p for p in x["files"] if p.startswith(x["dirs"][0] + "/") and p != early]
    t_late = w.p.now()
    for p in late:
        os.unlink(p)
    w.eng.reconcile_paths(late[:2])          # two heard, the rest lost
    restart(x)
    w.p.clock = t_late + 60                  # "2m": T 60 s before the late deletes, well after the early one
    o = io.StringIO()
    rc = mac.run_back(w.eng, "2m", o)
    out = o.getvalue()
    lost = late[2:]
    check("deleted_before_time", rc == 1 and early not in out and all(p in out for p in lost),
          "rc %s, early named %s, %d of %d lost named" % (rc, early in out, sum(p in out for p in lost), len(lost)))

    # the preview names them too and writes nothing
    x = killed(mac)
    m0 = missing(x)
    o = io.StringIO()
    rc = mac.run_back(x["w"].eng, "m%d" % x["mk"], o, False, True)
    out = o.getvalue()
    m1 = missing(x)
    exp = [p for p in m0 if not p.endswith("f000.txt")]
    check("dry_run", m1 == m0 and all(p in out for p in exp) and "would not put it back" in out,
          "%d of %d named, wrote %s" % (sum(p in out for p in exp), len(exp), m1 != m0))

    # the window, as alice (GuardedPlatform): the preview and the go-back
    ui.mac = mac
    x = killed(mac)
    w = x["w"]
    w.state.note_started()
    w.state.note_walked()
    w.up()
    pv = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"], "dry": True}, 60)
    lost = [p for p in missing(x) if not p.endswith("f000.txt")]
    nr = [r for r in (pv.get("not_restored") or [])] if isinstance(pv, dict) else []
    nm = [p for p in lost if any(r.get("path") == p for r in nr)]
    check("window_preview", len(nm) + sum(int(r.get("count") or 0) for r in nr) == len(lost),
          "%d of %d named; %r" % (len(nm), len(lost), str(pv)[:200]))
    r = w.ask(ui.ALICE, {"cmd": "back", "mark": x["mk"]}, 60)
    miss = missing(x)
    nr = [y for y in (r.get("not_restored") or [])] if isinstance(r, dict) else []
    nm = [p for p in miss if any(y.get("path") == p for y in nr)]
    check("window_back", miss and r.get("ok") is False and len(nm) + sum(int(y.get("count") or 0) for y in nr) == len(miss),
          "%d missing, %d named, ok %s; %r" % (len(miss), len(nm), r.get("ok") if isinstance(r, dict) else None, str(r)[:200]))

    base = os.environ.get("SK_NAMELOSS_BASE") or "386be51"
    out, err = control_tree(base)
    if err:
        check("CONTROL main %s" % base, False, err)
    else:
        rows = dict(re.findall(r"RESULT (\w+) (.*)", out))
        print("      control main %s: %s" % (base, rows), flush=True)
        bad = [n for n, v in rows.items()
               if re.search(r"rc=0 ", v) and int(re.search(r"missing=(\d+)", v).group(1)) > 0
               and int(re.search(r"named=(\d+)", v).group(1)) == 0]
        check("CONTROL: main %s leaves them unnamed and ends 0 [control fails]" % base,
              len(rows) == len(CASES) and len(bad) == len(CASES), "%s; %s" % (bad, out[-300:] if len(rows) != len(CASES) else ""))
    print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    return 1 if fail_n[0] else 0


if __name__ == "__main__":
    if os.environ.get("SK_NAMELOSS_ROLE") == "control":
        control_child()
        sys.exit(0)
    sys.exit(main())
