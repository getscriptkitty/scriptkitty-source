#!/usr/bin/env python3
"""Mac, open-list row m6: a file put back from its KEPT LINK and then edited in place can be taken back again to the bytes
it had at the bookmark (real Mac run 23, tests/mac/real-runs/run-23/: over.txt was put back by `sudo sk back
m160` from the kept link, edited in place, and every later go-back said "could not put back: over.txt: the kept file
was changed in place after the copy from 16:19 and no older copy of it is kept"; the bookmark's version was lost).

What this measures (inode numbers and link counts, on the Pi, through skd/mac.py's own go-back): after the put-back, is
the person's file the kept file itself (one inode, so an edit in place writes into the only kept version)?  Then the
sequence run 23 did: put back from the kept link, edit in place, go back again; SHA-256 of the file against the
bookmark's.

REAL: skd/mac.py (Engine, run_back, back_core, _put_link, verify_put, GuardedPlatform, _AdminPlatform).
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform; the check tells the engine what changed with
reconcile_paths, as the other Mac checks do).  Three ways in, each run in its own World:
  root-noclone   `sudo sk back mN` on a disk that cannot clone (the fake answers ENOTSUP, as HFS+/exFAT would)
  root-clone     `sudo sk back mN` on a disk that clones (APFS; the clone is a full copy here, as in
                 check-mac-inplace-copies.py: copy-on-write itself is NOT shown)
  person-clone   the person's own go-back (the window's api runs it through GuardedPlatform, as runner did in run 23)
Checks per way: first_back_bytes; put_back_is_a_clone (the two -clone ways: the put-back made its file with the
clone call); kept_link_apart (the cause: the file's inode is not the kept link's);
kept_version_kept_after_edit (the kept link still holds the bookmark's SHA-256 after the edit in place);
edit_taken_back_again (the second go-back: rc 0, nothing "could not put back", SHA-256 equal to the bookmark's);
no_temp_names.
CONTROL: the parent adb9e20 fails kept_link_apart, kept_version_kept_after_edit and edit_taken_back_again in every
way, and put_back_is_a_clone in the two -clone ways (tests/mac/back-edit-again-control-20261122.txt)."""
import errno
import hashlib
import importlib.util
import io
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World = ui.mac, ui.World

ok_n, fail_n = [0], [0]


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back" in out


def goback_ok(way, rc, out):
    """the root go-back (mac.run_back) has no snapshot here, so it must end as R2 says; the person's go-back (back_core) is not
    given the whole-place look and still ends 0 with no NOT CHECKED"""
    if way.startswith("person"):
        return rc == 0 and "NOT CHECKED" not in out
    return r2(rc, out)


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    try:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


HOME_CLONES = []          # names of clones made into a person's folder (a go-back's put-back), not into the store


def full_copy_clone(rf, dst):
    """SUBSTITUTED APFS clone (fclonefileat): a full copy at dst, which must not exist (as check-mac-inplace-copies.py)."""
    if isinstance(dst, getattr(mac, "_AtPath", ())):
        HOME_CLONES.append(mac._name_of(dst))
    st = os.fstat(rf)
    wf = os.open(mac._name_of(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, st.st_mode & 0o777,
                 dir_fd=mac._fd_of(dst))
    try:
        off = 0
        while True:
            b = os.pread(rf, 1 << 20, off)
            if not b:
                break
            os.write(wf, b)
            off += len(b)
    finally:
        os.close(wf)


def inode(p):
    try:
        st = os.lstat(p)
        return st.st_ino, st.st_nlink
    except OSError:
        return None, None


def one_way(way):
    w = World()
    if way.endswith("-clone"):
        w.p._clone_fd = full_copy_clone
    proj = os.path.join(w.alice, "proj")
    over = os.path.join(proj, "over.txt")
    os.makedirs(proj)
    with open(over, "w") as f:
        f.write("over.txt as it was at the bookmark\n" * 50)
    w.walk()
    h0 = sha(over)
    w.p.clock += 60
    n_mark, _ = w.eng.mark()
    w.p.clock += 60
    tmp = os.path.join(proj, ".over.txt.swp")             # the wreck: written over by a rename, as run 23 did
    with open(tmp, "w") as f:
        f.write("written over by a rename\n")
    os.replace(tmp, over)
    w.eng.reconcile_paths([tmp, over])
    wreck = [r for r in w.eng.diary.read() if r.get("path") == over and r["n"] > n_mark][0]
    kept = wreck.get("kept") or {}
    klink = w.eng.sp(kept.get("vol"), "links/" + kept["name"]) if kept.get("kind") == "link" else None
    kpath = os.path.join(klink.store.path, klink.rel) if klink is not None else None

    def back():
        w.p.clock += 30
        out = io.StringIO()
        if way.startswith("person"):
            ueng = mac.Engine(mac.GuardedPlatform(w.p, w.alice), w.eng.state_dir, w.eng.roots, w.eng.keep)
            todo, by_path = mac.collect(ueng.diary.read(), lambda r: r["n"] > n_mark)
            try:
                rc = mac.back_core(ueng, todo, by_path, out)
            finally:
                ueng.close_stores()
        else:
            rc = mac.run_back(w.eng, "m%d" % n_mark, out)
        w.p.clock += 30
        w.eng.reconcile_paths([over])
        return rc, out.getvalue()

    print("---- %s (kept link of the wreck's line: %s)" % (way, kept.get("name")))
    rc1, o1 = back()
    fi, fn = inode(over)
    ki, kn = inode(kpath)
    print("     after the first go-back: over.txt inode %s, %s names; the kept link inode %s, %s names; rc %s"
          % (fi, fn, ki, kn, rc1))
    check(way + " first_back_bytes", sha(over) == h0 and goback_ok(way, rc1, o1), "rc %s; %s" % (rc1, o1.strip().splitlines()[-1]))
    if way.endswith("-clone"):
        check(way + " put_back_is_a_clone", bool(HOME_CLONES), "clones made into the folder: %s" % (HOME_CLONES or "none"))
        del HOME_CLONES[:]
    check(way + " kept_link_apart", fi is not None and ki is not None and fi != ki,
          "over.txt %s, kept link %s: %s" % (fi, ki, "two files" if fi != ki else "ONE file"))
    w.p.clock += 60
    with open(over, "r+b") as f:                              # an edit in place: the same inode, new bytes
        f.write(b"EDITED IN PLACE after the put-back\n")
        f.truncate()
    w.eng.reconcile_paths([over])
    print("     after the edit in place: over.txt inode %s; kept link SHA-256 %s"
          % (inode(over)[0], "equal to the bookmark's" if sha(kpath) == h0 else "NOT the bookmark's"))
    check(way + " kept_version_kept_after_edit", sha(kpath) == h0,
          "kept link %s" % ("holds the bookmark's bytes" if sha(kpath) == h0 else "was written by the edit"))
    rc2, o2 = back()
    print("     after the second go-back: over.txt inode %s; rc %s" % (inode(over)[0], rc2))
    check(way + " edit_taken_back_again", goback_ok(way, rc2, o2) and "could not put back" not in o2 and sha(over) == h0,
          "rc %s; SHA-256 %s; %s" % (rc2, "equal to the bookmark's" if sha(over) == h0 else "NOT the bookmark's",
                                    " | ".join(x for x in o2.strip().splitlines() if over in x)))
    temps = sorted(n for n in os.listdir(proj) if ".sk-" in n)
    check(way + " no_temp_names", not temps, "in proj/: %s" % (temps or "nothing else"))


for way in ("root-noclone", "root-clone", "person-clone"):
    try:
        one_way(way)
    except Exception as e:                   # a crash is a FAIL of that way, the others still run
        check(way + " ran", False, repr(e))
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
