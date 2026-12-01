#!/usr/bin/env python3
"""Mac engine: a chmod, chgrp or chown alone is a change a go-back or an undo puts back (real Mac run 27).

Real Mac run 27 (tests/mac/real-runs/run-27/run27.txt): mode.txt was chmodded 644 -> 600 in the wreck; after the room's
go-back its SHA-256 was the same and its mode was still 600.  The cause, read in skd/mac.py at the parent ff5c05f: the
index held (dev, ino, size, mtime_ns) per file and Engine._present returned when size and mtime were as last seen, so a
change of permissions, owner or group alone wrote no diary line, and nothing was there for a go-back to put back.
Now the index also holds (permissions, uid, gid) as one shared tuple (Engine._meta), a change of those alone is an "attr"
line (op and words as on Linux: "changed settings on 1 file") that keeps what they were, and the go-back gives them back
after the bytes (collect/_with_settings, decide "settings", _put_settings, Platform/GuardedPlatform.set_settings).

REAL: skd/mac.py (Engine, collect, plan_back, dry_back, say_dry, back_core, run_back, run_undo, cmd_list, Control over its
socket for the person's own undo), ui/words.py (the window's preview sentence).  STAND-IN: macOS (check-mac-inplace-copies.py's
World: ClonePlatform, no snapshots; check-mac-ui.py's World for the window); FSEvents is the test calling
Engine.reconcile_paths for the path, as a notice with kFSEventStreamEventFlagItemInodeMetaMod (0x400) or
ItemChangeOwner (0x4000) would (handle_events adds any file path whatever its flags).  NOT shown here: a real Mac; that
FSEvents sends a notice for a chmod or chown alone at all (Apple's FSEvents.h documents ItemInodeMetaMod and
ItemChangeOwner; no run has logged one); a change of OWNER to another uid (root is this test user: the group is changed,
to a second group of this user, when there is one).
THE JUDGE: os.stat (permissions, uid, gid) and SHA-256 of the file at the bookmark, after the wreck and after the go-back.
CONTROL: the parent ff5c05f fails all 8 cases (tests/mac/chmod-alone-control-20261123.txt, with this tree's 8 ok and the
index's cost, tests/mac/measure-mac-index-meta.py: +8 bytes and about +0.4 us per file)."""
import hashlib
import importlib.util
import io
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


def _other_gid():
    """A second group of this user that chown really takes, or None.  In a user namespace (the sandboxed Pi suite)
    getgroups() also lists groups that are not mapped there, and a chown to one of them fails with EINVAL."""
    import tempfile
    d = tempfile.mkdtemp(prefix="gidprobe.")
    p = os.path.join(d, "f")
    open(p, "w").close()
    try:
        for g in os.getgroups():
            if g == os.getgid():
                continue
            try:
                os.chown(p, -1, g)
                return g
            except OSError:
                pass
        return None
    finally:
        os.remove(p)
        os.rmdir(d)


OTHER_GID = _other_gid()


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back" in out


def state(p):
    st = os.stat(p)
    return {"perm": "%04o" % (st.st_mode & 0o7777), "gid": st.st_gid,
            "sha": hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]}


def project():
    """run 27's ~/sk27 in small: mode.txt and keep.txt at 0644, seen by the first look, then a bookmark."""
    w = ic.World()
    for n in ("mode.txt", "keep.txt"):
        w.write(n, ("%s " % n) * 400)
        os.chmod(w.path(n), 0o644)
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


def c_run27_mode_txt_goback_and_take_back():
    """run 27's mode.txt: chmod 600 after the bookmark; `sk list` names it, the preview says it, the go-back puts 0644
    back with the same SHA-256, and its bookmark takes that back to 0600."""
    w, mk = project()
    p = w.path("mode.txt")
    at = state(p)
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    w.adv(30)
    out = io.StringIO()
    mac.cmd_list(w.eng, out)
    listed = [ln for ln in out.getvalue().splitlines() if ln.rstrip().find(p) >= 0]
    print("      sudo sk list: %s" % short(w, "\n".join(listed) or "(nothing names mode.txt)"))
    assert listed and " attr " in listed[0] and "settings were 0644" in listed[0], "sk list does not name mode.txt's chmod"
    text, said = dry(w, "m%d" % mk)
    print("      --dry-run: %s" % short(w, text))
    print("      window preview: %s" % said)
    assert ("settings put back: %s (its bytes stay as they are, SHA-256 " % p) in text \
        and "its permissions go from 0600 to 0644" in text, "the preview does not say the permissions go back"
    assert "1 file whose bytes stay and whose settings are put back" in said, said
    rc, outb = w.back("m%d" % mk)
    after = state(p)
    print("      go-back rc %s: %s" % (rc, short(w, outb)))
    print("      STATE mode.txt at the bookmark %s, after the go-back %s" % (at, after))
    assert r2(rc, outb) and after == at, ("mode.txt is not as it was at the bookmark", at, after)
    assert state(w.path("keep.txt"))["perm"] == "0644"
    mk2 = w.bookmark(outb)
    w.adv(30)
    rc2, out2 = w.back(mk2)
    print("      take-back (back %s) rc %s: %s; mode.txt now %s" % (mk2, rc2, short(w, out2), state(p)["perm"]))
    assert r2(rc2, out2) and state(p)["perm"] == "0600" and state(p)["sha"] == at["sha"], "the take-back did not give 0600 back"


def c_undo_by_number():
    """`sudo sk undo N` of the chmod's own line."""
    w, mk = project()
    p = w.path("mode.txt")
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    lines = [r for r in w.eng.diary.read() if r.get("path") == p and r.get("op") == "attr"]
    assert lines, "no line for the chmod alone"
    w.adv(30)
    rc, out = w.undo(lines[0]["n"])
    print("      undo %d rc %s: %s; mode.txt now %s" % (lines[0]["n"], rc, short(w, out), state(p)["perm"]))
    assert rc == 0 and state(p)["perm"] == "0644", "the undo did not put 0644 back"


def c_chgrp_alone():
    """chgrp to a second group of this user (root is this user here, so another OWNER is not tried)."""
    if OTHER_GID is None:
        print("      NOT COVERED: this user has no second group that chown takes here (none, or not mapped in this sandbox): chgrp not tried (said, not passed)")
        return
    w, mk = project()
    p = w.path("mode.txt")
    g0 = os.stat(p).st_gid
    os.chown(p, -1, OTHER_GID)
    w.ev("mode.txt")
    w.adv(30)
    rc, out = w.back("m%d" % mk)
    print("      go-back rc %s: %s; group %s -> %s (at the bookmark %s)" % (rc, short(w, out), OTHER_GID, os.stat(p).st_gid, g0))
    assert r2(rc, out) and os.stat(p).st_gid == g0, "the group did not go back"


def c_chmod_then_edit_inside():
    """chmod 600, then an edit inside: the go-back gives the bookmark's bytes AND its permissions."""
    w, mk = project()
    p = w.path("mode.txt")
    at = state(p)
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    w.adv(5)
    w.inplace("mode.txt", "written over " * 50)
    w.ev("mode.txt")
    w.adv(30)
    rc, out = w.back("m%d" % mk)
    print("      go-back rc %s: %s; at the bookmark %s, after %s" % (rc, short(w, out), at, state(p)))
    assert r2(rc, out) and state(p) == at, ("not as at the bookmark", at, state(p))


def c_edit_and_chmod_in_one_notice():
    """an edit inside and a chmod before one notice: one line, and both go back."""
    w, mk = project()
    p = w.path("mode.txt")
    at = state(p)
    w.inplace("mode.txt", "written over " * 50)
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    w.adv(30)
    rc, out = w.back("m%d" % mk)
    print("      go-back rc %s: %s; at the bookmark %s, after %s" % (rc, short(w, out), at, state(p)))
    assert r2(rc, out) and state(p) == at, ("not as at the bookmark", at, state(p))


def c_another_file_there_now_is_not_touched():
    """chmod 600 (seen), then the file replaced by another with no notice: the undo of the chmod changes nothing on the
    other file and says why."""
    w, mk = project()
    p = w.path("mode.txt")
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    n = [r for r in w.eng.diary.read() if r.get("path") == p and r.get("op") == "attr"]
    assert n, "no line for the chmod alone"
    w.write("mode.new", "another file " * 30)
    os.chmod(w.path("mode.new"), 0o640)
    os.replace(w.path("mode.new"), p)
    w.adv(30)
    rc, out = w.undo(n[0]["n"])
    print("      undo rc %s: %s; the other file's mode %s" % (rc, short(w, out), state(p)["perm"]))
    assert rc == 1 and state(p)["perm"] == "0640" and "a different file is at that place now" in out, out


def c_a_second_name_elsewhere_is_not_changed():
    """chmod 600 (seen), then a second hard link made elsewhere with no notice: root's go-back does not chmod through it."""
    w, mk = project()
    p = w.path("mode.txt")
    os.chmod(p, 0o600)
    w.ev("mode.txt")
    other = os.path.join(w.root, "elsewhere.txt")
    os.link(p, other)
    w.adv(30)
    rc, out = w.back("m%d" % mk)
    print("      go-back rc %s: %s; the other name's mode %s" % (rc, short(w, out), "%04o" % (os.stat(other).st_mode & 0o7777)))
    assert rc == 1 and (os.stat(other).st_mode & 0o7777) == 0o600 and "another name somewhere else" in out, out


def c_the_persons_own_undo_in_the_window():
    """alice chmods her own file; the window lists "changed settings" and her own undo (GuardedPlatform) puts 0644 back."""
    _s = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
    ui = importlib.util.module_from_spec(_s)
    _s.loader.exec_module(ui)
    w = ui.World()
    f = os.path.join(w.alice, "mode.txt")
    w.write(f, "alice's " * 100)
    os.chmod(f, 0o644)
    w.walk()
    w.p.clock += 60
    os.chmod(f, 0o600)
    w.eng.reconcile_paths([f])
    w.p.clock += 600
    w.up()
    try:
        lst = w.ask(ui.ALICE, {"cmd": "list", "all": True})
        g = lst["groups"][0] if lst.get("groups") else {}
        print("      window list: counts %s, paths %s" % (g.get("counts"), [os.path.basename(x) for x in g.get("paths", [])]))
        assert g.get("counts") == {"attr": 1} and g.get("paths") == [f], g
        r = w.ask(ui.ALICE, {"cmd": "undo", "id": g["id"]})
        print("      undo reply ok %s restored %s not_restored %s; mode.txt now %04o" % (
            r.get("ok"), r.get("restored"), r.get("not_restored"), os.stat(f).st_mode & 0o7777))
        assert r.get("ok") is True and r.get("restored") == 1 and (os.stat(f).st_mode & 0o7777) == 0o644, r
    finally:
        if hasattr(w, "down"):
            w.down()


CHECKS = [c_run27_mode_txt_goback_and_take_back, c_undo_by_number, c_chgrp_alone, c_chmod_then_edit_inside,
          c_edit_and_chmod_in_one_notice, c_another_file_there_now_is_not_touched, c_a_second_name_elsewhere_is_not_changed,
          c_the_persons_own_undo_in_the_window]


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
