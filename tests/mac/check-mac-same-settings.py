#!/usr/bin/env python3
"""Mac engine: the preview's "already as it was" and what the go-back does to a file's owner, permissions and time
(row 13; a checker on 52b1765, round 6).

The preview (dry_back) called a place "already as it was" when it held the bytes it would be put back with: it compared
size and SHA-256 only.  The go-back writes more than the bytes.  From the kept link it makes a NEW file with the kept file's
owner and group, permissions and modified time (Platform.clone_out, row m6); from a kept copy it writes the bytes into the
file there (write_in_place), whose owner and permissions stay.  So after a chmod or chgrp that left the bytes alone, the
preview said "its bytes do not change" and nothing else, while the go-back changed the permissions or the group.

Measured on the Pi first, on the parent 7c929b9 (tests/same-settings-control-20261123.txt, PARENT section): case
link_perm_round2 (d.txt 0644 at the bookmark, renamed away, put back by a first go-back, then chmod 0600): the preview
said "already as it was: d.txt (...; it is written again from it and its bytes do not change)"; the go-back made it 0644.
Case link_group_round2 (the same with chgrp to another group of this user): the group went back; the preview said nothing.
Case copy_perm (f.txt 0644, edited in place twice back to the same bytes, then chmod 0600: its line has a kept copy):
"already as it was" while the go-back left it 0600, not as it was.
Now the preview says what the go-back does: "settings put back: d.txt (SHA-256 ..., the bytes of the kept link, which it
already holds; it is made again from it: its bytes do not change, its permissions go from 0600 to 0644)"; for a kept copy
"bytes already as they were: f.txt (...; it is written again in place: its bytes do not change, its permissions stay 0600
as they are now (0644 when it was kept))"; "already as it was" only where owner, group, permissions and time all agree.
The window's preview counts the first as "1 file whose bytes stay and whose settings are put back", not as a place as it is
now.  What is put back does not change: every case's state after the go-back (SHA-256, permissions, owner, group) is printed
and is the same on the parent (the control file holds both).

REAL: skd/mac.py (Engine, run_back, dry_core/dry_back, settings_change, say_dry, back_core, clone_out, write_in_place),
ui/words.py back_plan.  STAND-IN: macOS (tests/mac/check-mac-inplace-copies.py's World: ClonePlatform, no snapshots, the
check tells the engine what changed with reconcile_paths); root is this test user, so a change of OWNER (another uid) is
not made here: the group is (a group this user is in).  NOT shown here: a real Mac; a place owned by another person than
its kept copy's owner (an administrator's go-back then makes a new file of the copy's owner: GuardedPlatform._open_target,
said by the code, not measured).  Case link_same_file (moved away, chmod 0600, moved back: one inode with its kept link,
so the chmod is in the kept link too): since round 9 (23 Nov) the rename writes an "attr" line for the chmod and collect
finds it under the other name (_under_another_name), so the go-back gives d.txt 0644 back and the preview says "settings
put back" (tests/mac/check-mac-chmod-renamed.py; before, it stayed 0600 and was "already as it was").
Since 23 Nov copy_perm's chmod has its own line too, so the go-back gives f.txt 0644 back and the preview says
"settings put back" (the judge below follows what the go-back did, so the same cases hold both ways).
THE JUDGE reads the place before and after the real go-back (os.stat: permissions, uid, gid; SHA-256) and holds the dry
run's line for that place to it: a permissions or group change must be named with both values, and "already as it was"
only where nothing of these changed.
CONTROL: the parent 7c929b9 fails link_perm_round2, link_group_round2 and copy_perm (tests/same-settings-control-20261123.txt)."""
import grp, hashlib, importlib.util, io, os, pwd, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("check_mac_inplace", os.path.join(HERE, "check-mac-inplace-copies.py"))
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)
mac = ic.mac
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "ui"))
import words  # noqa: E402

ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def state(p):
    st = os.stat(p)
    return {"perm": "%04o" % (st.st_mode & 0o7777), "uid": st.st_uid, "gid": st.st_gid,
            "sha": hashlib.sha256(open(p, "rb").read()).hexdigest()}


def who(uid, gid):
    try:
        u = pwd.getpwuid(uid).pw_name
    except KeyError:
        u = str(uid)
    try:
        g = grp.getgrgid(gid).gr_name
    except KeyError:
        g = str(gid)
    return "%s:%s" % (u, g)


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


def run(case):
    w = ic.World()
    name = "f.txt" if case == "copy_perm" else "d.txt"
    p = w.path(name)
    w.write(name, ("%s " % name) * 300)
    os.chmod(p, 0o644)
    w.write("other.txt", "other " * 50)
    w.eng.walk_all()
    at_t = state(p)
    w.adv(10)
    mk, _ = w.eng.mark()
    w.adv(5)
    if case in ("link_perm_round2", "link_group_round2"):
        os.rename(p, w.path("e.txt"))
        w.ev(name, "e.txt")
        w.adv(5)
        rc, out = w.back("m%d" % mk)            # the first go-back: d.txt made again from its kept link
        print("---- %s: first go-back (rc %s): %s" % (case, rc, " | ".join(out.replace(w.home + "/", "").splitlines()[:3])))
        w.ev(name, "e.txt")
        w.adv(5)
        if case == "link_perm_round2":
            os.chmod(p, 0o600)
        else:
            os.chown(p, -1, OTHER_GID)
        w.ev(name)
    elif case == "copy_perm":
        orig = w.read(name)
        w.inplace(name, "gone")
        w.ev(name)
        w.adv(5)
        w.inplace(name, orig)
        w.ev(name)
        w.adv(5)
        os.chmod(p, 0o600)
        w.ev(name)
        line = [r for r in w.eng.diary.read() if r.get("path") == p and r.get("op") == "change"][0]
        print("---- %s: the first line after the bookmark keeps: %s" % (case, line.get("kept", {}).get("kind")))
    elif case == "link_same_file":
        os.rename(p, w.path("e.txt"))           # moved away and back: the same file as its kept link (one inode)
        w.ev(name, "e.txt")
        os.chmod(w.path("e.txt"), 0o600)
        os.rename(w.path("e.txt"), p)
        w.ev(name, "e.txt")
    os.unlink(w.path("other.txt"))              # a real put-back beside it
    w.ev("other.txt")
    w.adv(30)
    rows_seen = []
    real_say = mac.say_dry

    def grab(rows, left, failed, out):
        rows_seen.append(rows)
        return real_say(rows, left, failed, out)
    mac.say_dry = grab
    try:
        out = io.StringIO()
        mac.run_back(w.eng, "m%d" % mk, out, dry=True)
    finally:
        mac.say_dry = real_say
    dry = out.getvalue()
    print("---- %s: sudo sk back m%d --dry-run" % (case, mk))
    print("\n".join(ln.replace(w.home + "/", "") for ln in dry.splitlines() if "--as-tried" not in ln))
    plan = rows_seen[-1] if rows_seen else []
    said = " ".join(s["text"] for s in words.back_plan({"dry": True, "plan": plan}, w.p.now() - 60)["sentences"])
    print("window preview: " + said)
    before = state(p)
    rc, outb = w.back("m%d" % mk)
    after = state(p)
    print("---- %s: sudo sk back m%d (rc %s)" % (case, mk, rc))
    print("\n".join(ln.replace(w.home + "/", "") for ln in outb.splitlines()[:6]))
    print("STATE %s: at the bookmark %s; before the go-back %s; after it %s" % (
        case, {k: v if k != "sha" else v[:12] for k, v in at_t.items()}, {k: v if k != "sha" else v[:12] for k, v in before.items()},
        {k: v if k != "sha" else v[:12] for k, v in after.items()}))
    ln = [x for x in dry.splitlines() if x.split(": ", 1)[-1].startswith(p + " ")]
    ln = ln[0] if len(ln) == 1 else "(%d lines for it)" % len(ln)
    short = ln.replace(w.home + "/", "")
    changed = [k for k in ("perm", "uid", "gid") if before[k] != after[k]]
    check("%s.bytes_kept: its SHA-256 before and after the go-back is its SHA-256 at the bookmark" % case,
          before["sha"] == after["sha"] == at_t["sha"], "")
    if changed:
        want = []
        if "perm" in changed:
            want.append("its permissions go from %s to %s" % (before["perm"], after["perm"]))
        if "uid" in changed or "gid" in changed:
            want.append("its owner and group go from %s to %s" % (who(before["uid"], before["gid"]), who(after["uid"], after["gid"])))
        check("%s.preview_names_what_changes: the go-back changed %s, so the preview says \"settings put back\" with %s"
              % (case, "/".join(changed), "; ".join(want)),
              ln.startswith("settings put back: " + p) and all(x in ln for x in want), short)
        check("%s.window_counts_it: \"1 file whose bytes stay and whose settings are put back\"" % case,
              "1 file whose bytes stay and whose settings are put back" in said and "as it is now" not in said, said)
    else:
        check("%s.preview_says_nothing_changes_wrongly: owner, group and permissions stay, so no \"go from\"" % case,
              ln.startswith(("already as it was: " + p, "bytes already as they were: " + p)) and " go from " not in ln, short)
        if case == "link_same_file":
            # (before round 9) the kept link IS this file (one inode) and no line said the chmod: nothing about the
            # permissions may be said then; since round 9 the go-back gives them back and the branch above judges it
            check("%s.preview_claims_nothing_about_settings: the kept link is this very file, so neither \"go from\" nor "
                  "\"stay\"" % case, ln.startswith("already as it was: " + p) and " stay" not in ln, short)
        elif before["perm"] != at_t["perm"]:
            check("%s.preview_says_they_stay: the permissions stay %s (they were %s at the bookmark), and it says so"
                  % (case, before["perm"], at_t["perm"]),
                  ln.startswith("bytes already as they were: " + p) and ("its permissions stay %s as they are now (%s when it was kept)"
                                                                          % (before["perm"], at_t["perm"])) in ln, short)
        check("%s.window_counts_it: \"1 place as it is now\"" % case, "1 place as it is now" in said, said)
    check("%s.other_put_back: other.txt put back" % case, os.path.exists(w.path("other.txt")), "")


CASES = ["link_perm_round2", "link_group_round2", "copy_perm", "link_same_file"]
if OTHER_GID is None:
    print("NOT COVERED: link_group_round2: this user has no second group that chown takes here (none, or not mapped in this sandbox)")
    CASES.remove("link_group_round2")
for c in CASES:
    run(c)
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
