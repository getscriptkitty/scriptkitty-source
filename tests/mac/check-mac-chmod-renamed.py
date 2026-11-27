#!/usr/bin/env python3
"""Mac engine: a file chmodded under another name (moved away, chmodded, moved back) gets its permissions back on a
go-back (round 9: the stated limit left in tests/mac/check-mac-same-settings.py link_same_file).

At the parent e94955d: the go-back makes the place again from its kept link, and the kept link IS that file (one inode),
so the chmod made under the other name is in it too: the place came back 0600, not 0644, and the preview said "already
as it was".  Two causes, read in skd/mac.py: (1) the chmod's "attr" line is under the other name (e.txt), and collect
looked for a place's settings only among its own lines; (2) when the chmod and the rename back came in ONE notice, no
attr line was written at all (the rename branch of Engine._present did not compare the settings).  Now (1) collect
matches a kept link ("<dev>-<ino>") to the first chosen chmod/chown line of that inode under any name
(_under_another_name) and gives those settings after the bytes; (2) a rename whose file's settings changed since its
last notice writes an attr line for them.

REAL: skd/mac.py (Engine._present, collect, plan_back, dry_back, say_dry, back_core, run_back, cmd_list), ui/words.py.
STAND-IN: macOS (check-mac-inplace-copies.py's World: ClonePlatform, no snapshots); FSEvents is the test calling
Engine.reconcile_paths with the paths a rename notice names.  NOT shown here: a real Mac (whether FSEvents gives the
chmod its own notice or folds it into the rename's is not known; both are run here); a change of OWNER to another uid.
THE JUDGE: os.stat permissions and SHA-256 of the file at the bookmark, before and after the go-back.
CONTROL: the parent e94955d fails the first three cases (tests/mac/chmod-renamed-control-20261123.txt)."""
import hashlib
import importlib.util
import io
import json
import os
import sys
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("check_mac_inplace", os.path.join(HERE, "check-mac-inplace-copies.py"))
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)
mac = ic.mac
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "ui"))
import words  # noqa: E402


def state(p):
    st = os.stat(p)
    return {"perm": "%04o" % (st.st_mode & 0o7777), "sha": hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]}


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back" in out


def project():
    w = ic.World()
    w.write("d.txt", "d.txt " * 400)
    os.chmod(w.path("d.txt"), 0o644)
    w.eng.walk_all()
    w.adv(10)
    mk, _ = w.eng.mark()
    w.adv(5)
    return w, mk


def dry(w, spec):
    rows_seen = []
    real = mac.say_dry

    def grab(rows, left, failed, out):
        rows_seen.append(rows)
        return real(rows, left, failed, out)
    mac.say_dry = grab
    try:
        out = io.StringIO()
        mac.run_back(w.eng, spec, out, dry=True)
    finally:
        mac.say_dry = real
    plan = rows_seen[-1] if rows_seen else []
    said = " ".join(s["text"] for s in words.back_plan({"dry": True, "plan": plan}, w.p.now() - 60)["sentences"])
    return out.getvalue(), said


def short(w, text):
    return " | ".join(ln.replace(w.home + "/", "") for ln in text.splitlines() if "--as-tried" not in ln)


def lines(w, mk):
    return [{k: (v.replace(w.home + "/", "") if isinstance(v, str) else v) for k, v in r.items()
             if k in ("n", "op", "path", "from", "fx", "before", "after")} for r in w.eng.diary.read() if r["n"] > mk]


def goback_and_take_back(w, mk, at, was_there=True):
    p = w.path("d.txt")
    text, said = dry(w, "m%d" % mk)
    print("      --dry-run: %s" % short(w, text))
    print("      window preview: %s" % said)
    said_back = "its permissions go from 0600 to 0644" in [ln for ln in text.splitlines() if (" " + p + " ") in ln][0]
    rc, outb = w.back("m%d" % mk)          # run either way, so that a FAIL also shows what the go-back did
    after = state(p)
    print("      go-back rc %s: %s" % (rc, short(w, outb)))
    print("      STATE d.txt at the bookmark %s, after the go-back %s" % (at, after))
    assert said_back and r2(rc, outb) and after == at, (
        ("" if said_back else "the preview does not say d.txt's permissions go back; ") +
        ("" if r2(rc, outb) and after == at else "d.txt is not as it was at the bookmark: %s, after the go-back %s" % (at, after)))
    mk2 = w.bookmark(outb)
    w.adv(30)
    rc2, out2 = w.back(mk2)
    print("      take-back (back %s) rc %s: %s; d.txt now %s" % (mk2, rc2, short(w, out2), state(p) if os.path.exists(p) else "not there"))
    if was_there:
        assert r2(rc2, out2) and state(p)["perm"] == "0600" and state(p)["sha"] == at["sha"], "the take-back did not give 0600 back"
    else:
        # d.txt was not there at the take-back's time: the Mac's go-back leaves a file made after its time as it is
        # (its "made after that time; left as it is" line), as before this change; only that it runs is held here
        assert r2(rc2, out2) and "left as it is: %s" % p in out2, "the take-back did not run as the Mac's go-back does"
    return text, said


def c_moved_away_chmodded_moved_back_in_one_notice():
    """mv d.txt e.txt (a notice); chmod 600 e.txt; mv e.txt d.txt; ONE notice for the chmod and the rename back."""
    w, mk = project()
    p = w.path("d.txt")
    at = state(p)
    os.rename(p, w.path("e.txt"))
    w.ev("d.txt", "e.txt")
    os.chmod(w.path("e.txt"), 0o600)
    os.rename(w.path("e.txt"), p)
    w.ev("d.txt", "e.txt")
    w.adv(30)
    print("      lines: %s" % json.dumps(lines(w, mk)))
    text, said = goback_and_take_back(w, mk, at)
    assert ("settings put back: %s " % p) in text, "not said as settings put back"
    assert "1 file whose bytes stay and whose settings are put back" in said, said


def c_moved_away_chmodded_moved_back_each_its_notice():
    """the same with a notice for each step (the chmod's attr line is under e.txt)."""
    w, mk = project()
    p = w.path("d.txt")
    at = state(p)
    os.rename(p, w.path("e.txt"))
    w.ev("d.txt", "e.txt")
    w.adv(2)
    os.chmod(w.path("e.txt"), 0o600)
    w.ev("e.txt")
    w.adv(2)
    os.rename(w.path("e.txt"), p)
    w.ev("d.txt", "e.txt")
    w.adv(30)
    print("      lines: %s" % json.dumps(lines(w, mk)))
    text, said = goback_and_take_back(w, mk, at)
    assert ("settings put back: %s " % p) in text, "not said as settings put back"


def c_moved_away_and_chmodded_there():
    """mv d.txt e.txt; chmod 600 e.txt; it stays e.txt: the go-back makes d.txt again at 0644 (e.txt, made after that
    time, is left as it is: what the Mac's go-back does with any new file)."""
    w, mk = project()
    p = w.path("d.txt")
    at = state(p)
    os.rename(p, w.path("e.txt"))
    w.ev("d.txt", "e.txt")
    w.adv(2)
    os.chmod(w.path("e.txt"), 0o600)
    w.ev("e.txt")
    w.adv(30)
    print("      lines: %s" % json.dumps(lines(w, mk)))
    text, said = goback_and_take_back(w, mk, at, was_there=False)
    assert ("then the settings its line kept, not the kept link's: its permissions go from 0600 to 0644") in text, text
    assert "left as it is: %s" % w.path("e.txt") in text and state(w.path("e.txt"))["perm"] == "0600", "e.txt touched"


def c_a_rename_with_no_chmod_says_no_settings():
    """mv away and back with no chmod: no attr line, and the preview says nothing about settings (no false line)."""
    w, mk = project()
    p = w.path("d.txt")
    at = state(p)
    os.rename(p, w.path("e.txt"))
    w.ev("d.txt", "e.txt")
    os.rename(w.path("e.txt"), p)
    w.ev("d.txt", "e.txt")
    w.adv(30)
    ls = lines(w, mk)
    print("      lines: %s" % json.dumps(ls))
    assert not [x for x in ls if x.get("op") == "attr"], "an attr line with no chmod"
    text, said = dry(w, "m%d" % mk)
    print("      --dry-run: %s" % short(w, text))
    assert "settings" not in text and " go from " not in text, "settings said with no chmod"
    rc, outb = w.back("m%d" % mk)
    assert r2(rc, outb) and state(p) == at, ("d.txt changed", at, state(p))


CHECKS = [c_moved_away_chmodded_moved_back_in_one_notice, c_moved_away_chmodded_moved_back_each_its_notice,
          c_moved_away_and_chmodded_there, c_a_rename_with_no_chmod_says_no_settings]


def main():
    ok = fail = 0
    for c in CHECKS:
        name = c.__name__[2:]
        try:
            c()
            print("ok    " + name)
            ok += 1
        except Exception as e:
            tb = traceback.extract_tb(e.__traceback__)
            print("FAIL  %s: %s %s (line %s)" % (name, type(e).__name__, str(e)[:400], tb[-1].lineno if tb else "?"))
            fail += 1
    print("%d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
