#!/usr/bin/env python3
"""Mac, open-list row m6's tails: (1) a checker's nit: Platform.clone_out made the clone (which carries the kept
file's mode, as macOS's fclonefileat does) and then reopened it FOR WRITING to set owner, mode and times; a kept file of
mode 0444 (read-only) then cannot be reopened by a caller that is not root, the clone is removed and the put-back fails.
(2) clone_out's answer ("clone" or "copy") was not said anywhere, so real Mac run 24 could not tell which it was.

What this measures, on the Pi, as the user running it (NOT root: the non-root caller of the nit). REAL: skd/mac.py
(Platform.clone_out, _put_link, _back_core, run_back, back_core, GuardedPlatform, Control's undo reply).
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform); the APFS clone is SUBSTITUTED by a full copy that
keeps the source's mode and times (clonefile(2) copies the mode; copy-on-write itself is NOT shown here). The product's
callers on a Mac are root (the service, `sudo sk`), and root may open a 0444 file for writing: this measures the code
path, the real Mac run measures root's and a person's clone of a 0444 file with the real fclonefileat.
Checks:
  clone_of_readonly_by_nonroot   clone_out of a 0444 file as this (non-root) user: returns "clone", the new file has
                                 the kept bytes, mode 0444 and the kept mtime, nothing else left in the folder
  copy_of_readonly_by_nonroot    the same on a disk that cannot clone: "copy", mode 0444, same bytes (passes before too)
  person_goback_readonly         the person's own go-back (GuardedPlatform, as the window's api runs it) of a 0444 file
                                 written over by a rename, with clones: rc 0, the bookmark's SHA-256, mode 0444
  root_words_clone / root_words_copy   `sudo sk back mN`'s line for a file put back from its kept link says how its
                                 new file was made: "as a clone" on a disk that clones, "as a full copy" on one that cannot
  reply_made_as                  the service's answer to a person's undo names it too: made_as [{"path", "as": "copy"}]
CONTROL: the parent d7b88bf fails clone_of_readonly_by_nonroot, person_goback_readonly, root_words_clone, root_words_copy
and reply_made_as (tests/mac/clone-readonly-control-20261122.txt)."""
import hashlib
import importlib.util
import io
import os
import stat
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World, ALICE = ui.mac, ui.World, ui.ALICE

ok_n, fail_n = [0], [0]


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back" in out


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    try:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def mode(p):
    try:
        return oct(stat.S_IMODE(os.lstat(p).st_mode))
    except OSError:
        return None


def clonefile_like(rf, dst):
    """SUBSTITUTED APFS clone (fclonefileat): a new file at dst with the source's bytes and MODE (clonefile(2) copies the
    mode; it shares blocks, which a copy here does not)."""
    st = os.fstat(rf)
    old = os.umask(0)
    try:
        wf = os.open(mac._name_of(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, st.st_mode & 0o777,
                     dir_fd=mac._fd_of(dst))
    finally:
        os.umask(old)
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


if os.geteuid() == 0:
    print("NOTE: run as root: root may open a 0444 file for writing, so the nit is not measured here")

# ---- 1. Platform.clone_out itself, as this non-root user
for way in ("clone", "copy"):
    w = World()
    if way == "clone":
        w.p._clone_fd = clonefile_like
    d = os.path.join(w.other, "pc")
    os.makedirs(d)
    src, dst = os.path.join(d, "kept.txt"), os.path.join(d, "new.txt")
    with open(src, "w") as f:
        f.write("the kept version, read-only\n" * 40)
    os.chmod(src, 0o444)
    os.utime(src, (1700000000, 1700000000))
    try:
        how = w.p.clone_out(src, dst)
        err = None
    except OSError as e:
        how, err = None, e
    left = sorted(n for n in os.listdir(d) if n not in ("kept.txt", "new.txt"))
    got = (how, sha(dst) == sha(src), mode(dst), os.path.exists(dst) and int(os.lstat(dst).st_mtime) == 1700000000)
    check("%s_of_readonly_by_nonroot" % way, got == (way, True, "0o444", True) and not left,
          "uid %d; clone_out -> %r%s; new file: same bytes %s, mode %s, kept mtime %s; other names %s"
          % (os.geteuid(), how, (" (%s: %s)" % (type(err).__name__, err)) if err else "", got[1], got[2], got[3], left or "none"))

# ---- 2. the person's own go-back of a 0444 file, with clones (the window's api runs it through GuardedPlatform)
w = World()
w.p._clone_fd = clonefile_like
proj = os.path.join(w.alice, "proj")
ro = os.path.join(proj, "ro.txt")
os.makedirs(proj)
with open(ro, "w") as f:
    f.write("ro.txt at the bookmark, read-only\n" * 30)
os.chmod(ro, 0o444)
w.walk()
h0 = sha(ro)
w.p.clock += 60
n_mark, _ = w.eng.mark()
w.p.clock += 60
tmp = os.path.join(proj, ".ro.txt.new")
with open(tmp, "w") as f:
    f.write("written over by a rename\n")
os.replace(tmp, ro)
w.eng.reconcile_paths([tmp, ro])
w.p.clock += 30
ueng = mac.Engine(mac.GuardedPlatform(w.p, w.alice), w.eng.state_dir, w.eng.roots, w.eng.keep)
todo, by_path = mac.collect(ueng.diary.read(), lambda r: r["n"] > n_mark)
out = io.StringIO()
res = {}
try:
    rc = mac.back_core(ueng, todo, by_path, out, res)
finally:
    ueng.close_stores()
lines = [x for x in out.getvalue().splitlines() if "ro.txt" in x]
check("person_goback_readonly", rc == 0 and sha(ro) == h0 and mode(ro) == "0o444",
      "rc %s; SHA-256 %s; mode %s; %s" % (rc, "the bookmark's" if sha(ro) == h0 else "NOT the bookmark's", mode(ro),
                                           " | ".join(lines).replace(w.root, "<w>") or "no line for ro.txt"))

# ---- 3. root's `sudo sk back mN`: the line says how the new file was made
for way in ("clone", "copy"):
    w = World()
    if way == "clone":
        w.p._clone_fd = clonefile_like
    proj = os.path.join(w.alice, "proj")
    f1 = os.path.join(proj, "a.txt")
    os.makedirs(proj)
    with open(f1, "w") as f:
        f.write("a.txt at the bookmark\n" * 30)
    w.walk()
    w.p.clock += 60
    n_mark, _ = w.eng.mark()
    w.p.clock += 60
    tmp = os.path.join(proj, ".a.new")
    with open(tmp, "w") as f:
        f.write("written over\n")
    os.replace(tmp, f1)
    w.eng.reconcile_paths([tmp, f1])
    w.p.clock += 30
    out = io.StringIO()
    rc = mac.run_back(w.eng, "m%d" % n_mark, out)
    line = next((x for x in out.getvalue().splitlines() if x.startswith("put back: " + f1)), "")
    want = {"clone": "(from the kept link, as a clone: it takes no new room until one of the two is changed)",
            "copy": "(from the kept link, as a full copy: this disk cannot make clones)"}[way]
    check("root_words_%s" % way, r2(rc, out.getvalue()) and line.endswith(want), "rc %s; %r" % (rc, line.replace(w.root, "<w>")))

# ---- 4. the service's answer to a person's undo (the window's api) names how each file came back
w = World()
d = os.path.join(w.alice, "docs")
os.makedirs(d)
w.write(os.path.join(d, "gone.txt"), "deleted, then undone\n" * 20)
w.walk()
w.gone(os.path.join(d, "gone.txt"))
w.up()                                       # the socket's accept loop is a daemon thread: it ends with this check
g = w.ask(ALICE, {"cmd": "list", "all": True})["groups"][0]
r = w.ask(ALICE, {"cmd": "undo", "id": g["id"]})
ma = r.get("made_as")
check("reply_made_as", r.get("ok") is True and ma == [{"path": os.path.join(d, "gone.txt"), "as": "copy"}],
      "ok %s, restored %s, made_as %s" % (r.get("ok"), r.get("restored"), str(ma).replace(w.root, "<w>")))

print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
