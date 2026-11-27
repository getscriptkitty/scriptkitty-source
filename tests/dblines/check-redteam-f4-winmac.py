#!/usr/bin/env python3
"""Windows and Mac engines: does red-team finding 4 have a form here?  (Linux form and fix: d2e02f3,
tests/dblines/check-redteam-f4-linux.py.)

Finding 4 on Linux: as mallory, a go-back with "only" (the victim's folder, or "/") listed in not_restored the full
path of every file and folder the victim had deleted in their own private folder.  On Windows a person's go-back is
Views.back_ask (skd/win.py): it keeps only the paths under the asker's own profile (or lines the service marked with
the asker's SID), and "only" can only narrow that.  On a Mac it is Control.back (skd/mac.py): the scope's vis() keeps
only records whose every path is in the asker's home, and "only" and "library" narrow it further.  This file checks
that by behaviour, the same cases as the Linux check.

Checks (none is expected to fail on main; see CONTROL):
 w4_only_profile_dry   Ben, dry, "only" = Anna's profile: none of Anna's 5 planted names anywhere in the reply.
 w4_only_folder_dry    Ben, dry, "only" = Anna's deleted folder itself: none of the names.
 w4_only_root_dry      Ben, dry, "only" = "/" (and the volume's top): none of the names.
 w4_no_only_dry        Ben, dry, no "only": none of the names.
 w4_only_profile_real  Ben, for real, "only" = Anna's profile: none of the names, and nothing of Anna's comes back.
 w4_owner_preview      Anna's own preview of the same go-back still names her files (the names are reachable).
 m4_only_home_dry      Bob, dry, "only" = Alice's home: none of Alice's planted names (her folder and her ~/Library).
 m4_only_root_dry      Bob, dry, "only" = "/", and "library": true: none of the names.
 m4_no_only_dry        Bob, dry, no "only", "library": true: none of the names.
 m4_only_home_real     Bob, for real, "only" = Alice's home, "library": true: none of the names, nothing of Alice's back.
 m4_owner_preview      Alice's own preview still names her files.
 sabotage_detects      the same cases with the ownership filter switched off (win.under / mac.inside_home made always
                       true, in a child process) DO name the planted files: the checks above can fail.

Runs on the Pi, no VM, no root.  REAL: skd/win.py (Views.back_ask, Cli._plan, InProfile), skd/mac.py (Control.back,
_dry_back, _do_undo, collect, set_library_apart).  STAND-IN: the harnesses of tests/win/check-win-ui.py and
tests/mac/check-mac-ui.py: a temp folder as the disk, made-up SIDs and uids, every file owned by this Pi user, so the
OS's own folder permissions play no part (what is under test is only what the service chooses to name).
NOT covered: a real Windows ACL or macOS permission (VM 121 covers Windows; a Mac by this file and code read only); the
administrator's `sk back` (its diary is administrator/root-only, so only an administrator runs it, and it names
everything by design); macOS's ~/Library set-apart itself (library_path wants /Users/<name>/Library at the top of
the path, and the fake's homes sit deep in a temp folder, so here "library": true only exercises the flag, and the
Library file is planted as an ordinary one); cloud rows (shown to every person on purpose, win.py "CLOUD LINES IN THE WINDOW").
CONTROL: SK_F4WM_TREE=<tree of the commit before d2e02f3> runs the same cases there (win.py and mac.py are the same in
both, so the same result is expected); SK_F4WM_SABOTAGE=1 is the run that must fail.
"""
import importlib.util, json, os, shutil, subprocess, sys

sys.dont_write_bytecode = True
HERE = os.path.abspath(os.path.dirname(__file__))
R = os.environ.get("SK_F4WM_TREE") or os.path.abspath(os.path.join(HERE, "..", ".."))
SAB = os.environ.get("SK_F4WM_SABOTAGE") == "1"
fails, NOK = [], [0]
PLANT_W = ("medical-HIDDEN", "diagnosis-HIDDEN.txt", "sub-CODENAME-ZEBRA", "plan-MERGER-ACME.txt", "budget-LAYOFFS.bin")
PLANT_M = ("medical-HIDDEN", "diagnosis-HIDDEN.txt", "plan-MERGER-ACME.txt", "budget-LAYOFFS.bin", "prefs-HIDDEN.plist")


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def told(rep, plants):
    blob = json.dumps(rep)
    return [n for n in plants if n in blob]


print("tree: %s%s" % (R, "  (SABOTAGE: ownership filter off)" if SAB else ""), flush=True)

# =============================================================================================== Windows
wui = load("check_win_ui", os.path.join(R, "tests", "win", "check-win-ui.py"))
win, cw, mk, ev = wui.win, wui.cw, wui.mk, wui.ev
if SAB:
    win.under = lambda path, folder: bool(path) and bool(folder)


def wworld(name):
    plat, k, v, cli, pa, pb, folder = mk(name)
    med = os.path.join(pa, "private", "medical-HIDDEN")
    proj = os.path.join(pa, "work", "sub-CODENAME-ZEBRA")
    files = [os.path.join(med, "sub", "diagnosis-HIDDEN.txt"), os.path.join(proj, "plan-MERGER-ACME.txt"),
             os.path.join(pa, "work", "budget-LAYOFFS.bin")]
    for i, f in enumerate(files):
        cw.wr(f, b"anna private %d\n" % i * 20)
    cw.wr(os.path.join(pb, "mine.txt"), b"ben's own")
    k.scan()
    k.tick()
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    gone = []
    for top in (med, proj):            # rm -rf, deepest first, one notice per name
        for dp, dns, fns in os.walk(top, topdown=False):
            for fn in fns:
                gone.append(os.path.join(dp, fn))
                os.remove(gone[-1])
            gone.append(dp)
            os.rmdir(dp)
    os.remove(files[2])
    gone.append(files[2])
    os.remove(os.path.join(pb, "mine.txt"))
    gone.append(os.path.join(pb, "mine.txt"))
    ev(plat, k, *[(win.REMOVED, p) for p in gone])
    v.pump(force=True)
    return plat, k, v, pa, pb, med, T0


def wask(v, profile, T0, only=None, dry=True):
    j = {"cmd": "back", "t": T0}
    if dry:
        j["dry"] = True
    if only is not None:
        j["only"] = only
    return v.back_ask(profile, j)


plat, k, v, pa, pb, med, T0 = wworld("f4wm-w1")
top = os.path.dirname(os.path.dirname(pa))       # the fake volume's top (its "C:\")
for nm, only in (("w4_only_profile_dry", pa), ("w4_only_folder_dry", med), ("w4_only_root_dry", "/")):
    rep = wask(v, pb, T0, only)
    t = told(rep, PLANT_W)
    if nm == "w4_only_root_dry":
        rep2 = wask(v, pb, T0, top)
        t += told(rep2, PLANT_W)
        rep = {"slash": rep, "top": rep2}
    check("%s: Ben, dry, only=%s: none of Anna's planted names" % (nm, "/" if only == "/" else only.replace(pa, "<anna>")),
          not t, "told %s; reply %s" % (sorted(set(t)), json.dumps(rep)[:300]))
rep = wask(v, pb, T0)
t = told(rep, PLANT_W)
check("w4_no_only_dry: Ben, dry, no only: none of the names", not t, "told %s" % t)
rep = wask(v, pb, T0, pa, dry=False)
t = told(rep, PLANT_W)
check("w4_only_profile_real: Ben, for real, only=<anna>: none of the names, nothing of Anna's written back",
      not t and not os.path.exists(med), "told %s; back=%s; reply %s" % (t, os.path.exists(med), json.dumps(rep)[:300]))
rep = wask(v, pa, T0, pa)
t = told(rep, PLANT_W)
check("w4_owner_preview: Anna's own preview, only=<anna>, names her deleted files (positive control)",
      len(set(t)) >= 3, "told %s" % sorted(set(t)))

# =============================================================================================== Mac
mui = load("check_mac_ui", os.path.join(R, "tests", "mac", "check-mac-ui.py"))
mac, World, ALICE, BOB = mui.mac, mui.World, mui.ALICE, mui.BOB
if SAB:
    mac.inside_home = lambda home, path: True


def mworld():
    w = World()
    med = os.path.join(w.alice, "private", "medical-HIDDEN")
    files = [os.path.join(med, "sub", "diagnosis-HIDDEN.txt"), os.path.join(med, "plan-MERGER-ACME.txt"),
             os.path.join(w.alice, "work", "budget-LAYOFFS.bin"),
             os.path.join(w.alice, "Library", "Preferences", "prefs-HIDDEN.plist")]
    for i, f in enumerate(files):
        w.write(f, "alice private %d " % i * 20)
    w.write(os.path.join(w.bob, "b1.txt"), "bob one")
    w.walk()
    w.p.clock += 120
    T0 = w.p.now()
    w.p.clock += 60
    gone = []
    for dp, dns, fns in os.walk(med, topdown=False):
        for fn in fns:
            gone.append(os.path.join(dp, fn))
            os.unlink(gone[-1])
        gone.append(dp)
        os.rmdir(dp)
    for f in files[2:] + [os.path.join(w.bob, "b1.txt")]:
        os.unlink(f)
        gone.append(f)
    w.eng.reconcile_paths(gone)
    w.p.clock += 600
    w.up()
    return w, med, T0


def r2_only(rep):
    """ok false only for gate R2 (11-27): this fake takes no snapshots, so the preview could not look for files lost
    with no line; nothing else went wrong (the names check above still binds)"""
    st = rep.get("steps") or []
    return not rep.get("not_restored") and st and all(str(x).startswith("NOT CHECKED: no snapshot of ours") for x in st)


w, med, T0 = mworld()
try:
    for nm, req in (("m4_only_home_dry", {"only": w.alice}),
                    ("m4_only_home_dry_library", {"only": w.alice, "library": True}),
                    ("m4_only_folder_dry", {"only": med, "library": True}),
                    ("m4_only_root_dry", {"only": "/", "library": True}),
                    ("m4_no_only_dry", {"library": True})):
        rep = w.ask(BOB, dict({"cmd": "back", "t": T0, "dry": True}, **req))
        t = told(rep, PLANT_M)
        check("%s: Bob, dry, %s: none of Alice's planted names" % (nm, json.dumps(req).replace(w.alice, "<alice>")),
              not t and isinstance(rep, dict) and (rep.get("ok") is not False or r2_only(rep)),
              "told %s; reply %s" % (sorted(set(t)), json.dumps(rep)[:300]))
    rep = w.ask(BOB, {"cmd": "back", "t": T0, "only": w.alice, "library": True})
    t = told(rep, PLANT_M)
    check("m4_only_home_real: Bob, for real, only=<alice>, library: none of the names, nothing of Alice's written back",
          not t and not os.path.exists(med), "told %s; back=%s; reply %s" % (t, os.path.exists(med), json.dumps(rep)[:300]))
    rep = w.ask(ALICE, {"cmd": "back", "t": T0, "dry": True, "only": w.alice})
    t = told(rep, PLANT_M)
    check("m4_owner_preview: Alice's own preview names her deleted files (positive control)",
          len(set(t)) >= 3, "told %s" % sorted(set(t)))
finally:
    if w.srv:
        w.srv.close()

# =============================================================================================== the control that must fail
if not SAB:
    env = dict(os.environ, SK_F4WM_SABOTAGE="1")
    p = subprocess.run([sys.executable, os.path.abspath(__file__)], env=env, capture_output=True, text=True, timeout=600)
    sab_fails = [ln.split(":", 1)[0][5:] for ln in p.stdout.splitlines() if ln.startswith("FAIL ")]
    want = {"w4_only_profile_dry", "w4_only_folder_dry", "w4_no_only_dry", "m4_only_home_dry", "m4_no_only_dry"}
    check("sabotage_detects: with the ownership filter off the checks fail (%s)" % ", ".join(sorted(want)),
          want <= set(sab_fails), "sabotage run FAILs: %s (rc %s)" % (sab_fails, p.returncode))

print("%d ok, %d FAIL%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
