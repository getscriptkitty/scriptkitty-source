#!/usr/bin/env python3
"""The go-back's guard for things that were never really gone (VM gate, 2 Dec, from-pi/walkskips-gate-20261202.md):
a diary already holding a gap pass's delete lines for files a mount covered, and create lines for the same files
once it was gone, emptied the folder on a go-back to a bookmark between them.  never_gone names the create (mkdir)
lines a go-back leaves alone; run_undo skips them and does not count their files as made after the time asked for.

k1  a gap pass's delete ("off") then a create of the same thing at the same place: left alone
k2  the same for a folder: a gap pass's rmdir, then a mkdir of the same folder: left alone
k3  the delete is before the time asked for (only in the whole diary, not among the lines gone back over): left alone
n1  a delete seen as it happened (no "off"), then a create with the same handle: taken away as before
n2  a gap pass's delete, then a create of another thing (another handle): taken away as before
n3  another disk's delete line at that place: taken away as before
n4  a line in between at that place (the thing moved away and back): the newest line before the create decides
n5  no create lines at all: nothing
r1  realoff: a real delete while stopped (a gap pass's, "off"), then a go-back's put-back (a live create, same handle)
r2  realoff for a folder: a gap pass's rmdir, then a go-back's live mkdir of the same folder: taken away as before

REAL: skd/daemon.py never_gone, root_of.  STAND-IN: the diary (lines written here as the daemon writes them).
CONTROL: on e59f11f and 4681ab3 never_gone is missing; every k row fails there (the create lines are taken away).
"""
import os, sys

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


fn = getattr(daemon, "never_gone", None)
if fn is None:
    for k in ("k1", "k2", "k3"):
        check(k + ": never_gone is there", False, "skd/daemon.py has no never_gone")
    print("%d ok, %d FAIL" % (NOK[0], len(fails)))
    sys.exit(1)
daemon.S = daemon.State()
M, P, Q = "/mnt/d", "/mnt/d/top/a/f0", "/mnt/d/top/a/sub"


def L(n, op, path, h, off=False, fs=M, **kw):
    e = {"n": n, "t": 1000.0 + n, "op": op, "path": path, "h": h, "fs": fs}
    if off:
        e["off"] = 1
    e.update(kw)
    return e


def run(lines, mark):
    ents = [e for e in lines if e["n"] > mark]
    return fn(ents, lines)


j = [L(1, "delete", P, "aa", off=True), L(2, "mark", None, None), L(3, "create", P, "aa", off=True)]
check("k1_gap_delete_then_create_same: left alone", run(j, 2) == {3}, str(run(j, 2)))
j = [L(1, "rmdir", Q, "bb", off=True), L(2, "mkdir", Q, "bb", off=True)]
check("k2_gap_rmdir_then_mkdir_same: left alone", run(j, 1) == {2}, str(run(j, 1)))
j = [L(1, "delete", P, "aa", off=True), L(2, "change", "/mnt/d/top/x", "cc"), L(3, "create", P, "aa", off=True)]
check("k3_delete_before_the_mark: left alone", run(j, 2) == {3}, str(run(j, 2)))
# the n rows' creates are a gap pass's ("off"), so each fails only on the one thing it names
j = [L(1, "delete", P, "aa"), L(2, "create", P, "aa", off=True)]
check("n1_live_delete: taken away as before", run(j, 0) == set(), str(run(j, 0)))
j = [L(1, "delete", P, "aa", off=True), L(2, "create", P, "dd", off=True)]
check("n2_other_thing: taken away as before", run(j, 0) == set(), str(run(j, 0)))
j = [L(1, "delete", P, "aa", off=True, fs="/mnt/e"), L(2, "create", P, "aa", off=True)]
check("n3_other_disk: taken away as before", run(j, 0) == set(), str(run(j, 0)))
j = [L(1, "delete", P, "aa", off=True), L(2, "rename", "/mnt/d/top/z", "aa", to=P), L(3, "delete", P, "aa"),
     L(4, "create", P, "aa", off=True)]
check("n4_newest_line_decides: taken away as before", run(j, 0) == set(), str(run(j, 0)))
check("n5_no_creates: nothing", run([L(1, "delete", P, "aa", off=True)], 0) == set())
# realoff (VM gate, 2 Dec): delete for real while stopped, go back to before it (a live put-back), then to after it
j = [L(1, "mark", None, None), L(2, "delete", P, "aa", off=True), L(3, "mark", None, None), L(4, "create", P, "aa")]
check("r1_realoff_putback_live: taken away as before", run(j, 3) == set(), str(run(j, 3)))
j = [L(1, "rmdir", Q, "bb", off=True), L(2, "mark", None, None), L(3, "mkdir", Q, "bb")]
check("r2_realoff_folder_live_mkdir: taken away as before", run(j, 2) == set(), str(run(j, 2)))

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
