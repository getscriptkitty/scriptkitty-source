#!/usr/bin/env python3
"""Row m1 on the Pi: edits made inside a file come back on a Mac that takes no snapshot, from the copy-on-write copy
(an APFS clone) skd/mac.py keeps of each covered file (Engine.shelve), with the store's rules (owner, held store,
pruning) applied to it. Run on Linux with check-mac.py's FAKE Platform.

SUBSTITUTED here: APFS's clone (fclonefileat) is a full copy made by ClonePlatform._clone_fd (the same bytes; what
is NOT shown is copy-on-write itself: the room a clone saves, and that clonefile is whole against a write running
beside it); tmutil refuses every snapshot, as GitHub's Mac did in runs 2-13 (backupd: TM_MSG_CREATE_LOCAL_SNAPSHOTS
message failed!); FSEvents is the test calling the engine by hand; root is this test user; another owner is a fake
fstat (check-mac.py foreign()); the free room is a number the test sets.
A pass here is "the fake-platform checks pass", not "works on a Mac": tests/mac/real/real-inplace.sh is the real one.

Every check compares SHA-256 of the file after the put-back with the SHA-256 taken of it before the wreck.
CONTROL: run this file against the tree before the fix (a worktree at its parent) and the restore checks fail there.
"""
import contextlib
import errno
import hashlib
import importlib.util
import io
import json
import os
import sys
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("check_mac", os.path.join(HERE, "check-mac.py"))
cm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cm)
mac = cm.mac


def sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except FileNotFoundError:
        return None


class ClonePlatform(cm.FakePlatform):
    """GitHub's Mac as runs 2-13 measured it (no snapshot, whoever asks), with a disk that clones (APFS)."""
    clones = True
    free = (50 << 30, 500 << 30)
    during_clone = None          # a function run between the copy and the second look (a write racing the copy)

    def snapshot_create(self):
        raise OSError("Failed to create APFS snapshot: TM_MSG_CREATE_LOCAL_SNAPSHOTS message failed!")

    def _clone_fd(self, rf, dst):
        if not self.clones:
            raise OSError(errno.ENOTSUP, "Operation not supported")
        st = os.fstat(rf)
        wf = os.open(mac._name_of(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     st.st_mode & 0o777, dir_fd=mac._fd_of(dst))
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
        if self.during_clone:
            self.during_clone()

    def free_room(self, vol):
        return self.free


class World(cm.World):
    def __init__(self, keep=24 * 3600, clones=True):
        super().__init__(keep)
        self.p = ClonePlatform(self.root)
        self.p.clones = clones
        self.eng = mac.Engine(self.p, os.path.join(self.root, "state"), [self.home], keep)

    def sha(self, name):
        return sha(self.path(name))

    def undo(self, n):
        out = io.StringIO()
        rc = mac.run_undo(self.eng, n, out)
        return rc, out.getvalue()

    def line(self, op, name):
        return [r for r in self.eng.diary.read() if r.get("op") == op and r.get("path") == self.path(name)][-1]


def _project(w):
    """real-undo.sh's project: src/f1..f8 and docs/n1..n3, every file covered by the first look."""
    for i in range(1, 9):
        w.write("src/f%d.txt" % i, ("f%d " % i) * (2000 + i * 977 // 8))
    for i in range(1, 4):
        w.write("docs/n%d.md" % i, "notes %d\n" % i)
    w.eng.walk_all()
    return {n: w.sha(n) for n in ["src/f%d.txt" % i for i in range(1, 9)] + ["docs/n%d.md" % i for i in range(1, 4)]}


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back." in out


def c_f3_f4_back_to_the_bookmark_without_a_snapshot():
    """real-undo.sh steps 1-3 on the fake Mac: deletes, f3 and f4 edited in place (same inode), f5 replaced, a new
    file; `sk back mN` puts every file back with the SHA-256 it had before the wreck, and exits 0"""
    w = World()
    before = _project(w)
    w.adv(10)
    mk, snap = w.eng.mark()
    assert snap is None, "this fake Mac must refuse snapshots, as GitHub's did"
    w.adv(2)
    ino3 = os.stat(w.path("src/f3.txt")).st_ino
    for n in ("src/f1.txt", "src/f2.txt", "docs/n1.md", "docs/n2.md", "docs/n3.md"):
        os.unlink(w.path(n))
    os.rmdir(w.path("docs"))
    w.inplace("src/f3.txt", "gone")
    w.inplace("src/f4.txt", "")
    w.write("src/f5.tmp", "new\n")
    os.replace(w.path("src/f5.tmp"), w.path("src/f5.txt"))
    w.write("src/new.txt", "made-after\n")
    assert os.stat(w.path("src/f3.txt")).st_ino == ino3, "f3 must be edited in place for this check"
    w.ev("src/f1.txt", "src/f2.txt", "docs/n1.md", "docs/n2.md", "docs/n3.md", "src/f3.txt", "src/f4.txt",
         "src/f5.tmp", "src/f5.txt", "src/new.txt")
    l3 = w.line("change", "src/f3.txt")
    assert l3["in_place"] and l3["kept"]["kind"] == "copy", l3
    w.adv(6)
    rc, out = w.back("m%d" % mk)
    after = {n: w.sha(n) for n in before}
    assert after == before, ("not every SHA-256 equal", {n: (before[n][:8], (after[n] or "gone")[:8])
                                                         for n in before if after[n] != before[n]}, out)
    assert r2(rc, out), (rc, out)
    assert "put back: %s (from a kept copy)" % w.path("src/f3.txt") in out, out
    assert w.read("src/new.txt") == "made-after\n", "the file made after the bookmark must be left"


def c_f3_undo_by_its_number_and_take_back():
    """`sk undo N` of f3's in-place line puts its SHA-256 back; the go-back's own bookmark takes it back again"""
    w = World()
    before = _project(w)
    w.adv(10)
    w.inplace("src/f3.txt", "gone")
    w.ev("src/f3.txt")
    edited = w.sha("src/f3.txt")
    n = w.line("change", "src/f3.txt")["n"]
    w.adv(5)
    rc, out = w.undo(n)
    assert rc == 0 and w.sha("src/f3.txt") == before["src/f3.txt"], (rc, out)
    mk = w.bookmark(out)
    w.ev("src/f3.txt")                 # the service sees the undo's own write
    w.adv(5)
    rc2, out2 = w.back(mk)
    assert r2(rc2, out2) and w.sha("src/f3.txt") == edited, (rc2, out2)


def c_each_edit_keeps_its_own_old_version():
    """three edits inside one file, each seen: undoing each line gives the version just before it, never an older or
    the newer one (the copy is made again after every change)"""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    shas = [w.sha("a.txt")]
    for v in ("v1", "v2-longer", "v3"):
        w.adv(10)
        w.inplace("a.txt", v)
        w.ev("a.txt")
        shas.append(w.sha("a.txt"))
    lines = [r for r in w.eng.diary.read() if r.get("op") == "change" and r.get("path") == w.path("a.txt")]
    assert len(lines) == 3 and all(r["kept"]["kind"] == "copy" for r in lines), lines
    names = {r["kept"]["name"] for r in lines}
    assert len(names) == 3, names
    for i in (2, 1, 0):
        w.adv(5)
        rc, out = w.undo(lines[i]["n"])
        assert rc == 0 and w.sha("a.txt") == shas[i], (i, rc, out)
        w.ev("a.txt")


def c_two_writes_before_one_notice_are_one_line_with_the_first_old_version():
    """two writes reach the engine as one notice (FSEvents folds them): one line, and it keeps the version from
    before the first write"""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    h0 = w.sha("a.txt")
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.inplace("a.txt", "v2 two")
    w.ev("a.txt")
    w.adv(5)
    rc, out = w.undo(w.line("change", "a.txt")["n"])
    assert rc == 0 and w.sha("a.txt") == h0, (rc, out)


def c_a_write_racing_the_copy_never_gives_a_wrong_version():
    """a write lands while the copy is made: that copy is thrown away, the next line says no copy was made, and
    nothing is put back from a copy that may hold half a write"""
    w = World()
    w.write("a.txt", "v0")
    w.p.during_clone = lambda: w.inplace("a.txt", "v0 changed during the copy")
    w.eng.walk_all()
    w.p.during_clone = None
    assert w.eng.shelf == {}, w.eng.shelf
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    k = w.line("change", "a.txt")["kept"]
    assert k["kind"] == "none" and "no copy of it had been made" in k["why"], k
    w.adv(5)
    rc, out = w.undo(w.line("change", "a.txt")["n"])
    assert rc == 1 and w.read("a.txt") == "v1", (rc, out)
    # and the next edit is covered again (a copy was made after the line)
    w.adv(10)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")
    w.adv(5)
    rc, out = w.undo(w.line("change", "a.txt")["n"])
    assert rc == 0 and w.read("a.txt") == "v1", (rc, out)


def c_written_inside_then_deleted_before_any_notice():
    """written inside and then deleted, both before the engine looks (one batch): the kept link holds the new bytes;
    the copy beside it holds the version the diary last saw, and that is what comes back"""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    h0 = w.sha("a.txt")
    w.adv(10)
    w.inplace("a.txt", "v1 never seen")
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    k = w.line("delete", "a.txt")["kept"]
    assert k["kind"] == "link" and k.get("copy"), k
    w.adv(5)
    rc, out = w.back("10s")
    assert r2(rc, out) and w.sha("a.txt") == h0, (rc, out)


def c_snapshot_stays_first_and_the_copy_is_the_fallback():
    """on a Mac that takes snapshots, an edit covered by one is put back from the snapshot; the copy is on the line
    beside it and is used when the snapshot is gone"""
    w = World()
    w.p.snapshot_create = lambda: cm.FakePlatform.snapshot_create(w.p)
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    w.eng.take_snapshot()
    w.adv(10)
    h0 = w.sha("a.txt")
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    first = w.line("change", "a.txt")
    k = first["kept"]
    assert k["kind"] == "snapshot" and k.get("copy"), k
    w.adv(5)
    rc, out = w.back("8s")
    assert rc == 0 and w.sha("a.txt") == h0 and "(from a snapshot)" in out, (rc, out)
    mk = w.bookmark(out)
    w.ev("a.txt")
    w.adv(5)
    w.back(mk)                                    # v1 again
    for s in w.p.snapshots():
        w.p.snapshot_delete(s["date"])
    w.eng.refresh_snaps()
    w.adv(5)
    rc, out = w.undo(first["n"])
    assert rc == 0 and w.sha("a.txt") == h0 and "(from a kept copy)" in out, (rc, out)


def c_root_owned_file_hard_linked_in_comes_back_as_the_persons_own():
    """row 8's restore half, without a snapshot: a.txt edited in place, then replaced by a hard link to a file root
    owns; root's undo leaves root's file as it was and puts a.txt's old version back as its own file"""
    w = World()
    w.write("a.txt", "v0 original text")
    w.eng.walk_all()
    h0 = w.sha("a.txt")
    w.adv(10)
    w.inplace("a.txt", "v2 edited in place")
    w.ev("a.txt")
    n = w.line("change", "a.txt")["n"]
    victim = os.path.join(w.root, "Shared-sk-victim")
    with open(victim, "w") as f:
        f.write("root only")
    os.unlink(w.path("a.txt"))
    os.link(victim, w.path("a.txt"))
    w.ev("a.txt")                          # the service sees it: a replace, and a pointer to root's file in the store
    links = os.stat(victim).st_nlink
    w.adv(5)
    with cm.foreign(victim):
        rc, out = w.undo(n)
    assert open(victim).read() == "root only", out
    assert rc == 0 and w.sha("a.txt") == h0, (rc, out, w.read("a.txt"))
    assert os.stat(w.path("a.txt")).st_ino != os.stat(victim).st_ino and os.stat(victim).st_nlink == links - 1


def c_a_persons_own_undo_and_anothers_copy():
    """the copy carries the owner of the file it came from: a person's own undo (GuardedPlatform) puts their edit back;
    a copy of a file someone else owns is refused for them"""
    w = World()
    w.write("a.txt", "mine v0")
    w.write("b.txt", "theirs v0")
    w.eng.walk_all()
    ha = w.sha("a.txt")
    w.adv(10)
    w.inplace("a.txt", "mine v1")
    w.inplace("b.txt", "theirs v1")
    w.ev("a.txt", "b.txt")
    na, nb = w.line("change", "a.txt")["n"], w.line("change", "b.txt")["n"]
    g = mac.GuardedPlatform(w.p, w.home)
    eng = mac.Engine(g, w.eng.state_dir, [w.home])
    out = io.StringIO()
    todo, by = mac.collect(eng.diary.read(), lambda r: r["n"] == na)
    rc = mac.back_core(eng, todo, by, out)
    assert rc == 0 and w.sha("a.txt") == ha, (rc, out.getvalue())
    bcopy = os.path.join(w.eng.now_dir(w.p.vol), w.line("change", "b.txt")["kept"]["name"])
    out = io.StringIO()
    todo, by = mac.collect(eng.diary.read(), lambda r: r["n"] == nb)
    with cm.foreign(bcopy):
        rc = mac.back_core(eng, todo, by, out)
    assert rc == 1 and w.read("b.txt") == "theirs v1" and "not your own" in out.getvalue(), (rc, out.getvalue())


def c_a_disk_that_cannot_clone_says_so():
    """a disk that cannot clone (HFS+, exFAT; here the fake answers ENOTSUP): no copy, one diary note, the line says
    why, and with snapshots refused too the no-snapshot sentence stays"""
    w = World(clones=False)
    w.write("a.txt", "v0")
    w.eng.walk_all()
    assert w.eng.shelf == {} and w.p.vol in w.eng.no_clones
    notes = [r["note"] for r in w.eng.diary.read() if r.get("op") == "note"]
    assert sum("cannot make copy-on-write copies" in x for x in notes) == 1, notes
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    k = w.line("change", "a.txt")["kept"]
    assert k["kind"] == "none" and "cannot make copy-on-write copies" in k["why"], k
    w.eng.first_snapshot()
    assert mac.snapshots_failing(w.eng.diary.read(), len(w.eng.shelf)), "the sentence must stay: nothing keeps edits"


def _status(w):
    with open(os.path.join(w.eng.state_dir, "status.json"), "w") as f:
        json.dump({"t": w.p.now(), "files": len(w.eng.index), "unprotected": 0, "denied": [],
                   "copies": len(w.eng.shelf), "no_copies": dict(w.eng.no_clones), "room_low": w.eng.room_low}, f)
    out = io.StringIO()
    mac.cmd_status(w.eng, out)
    ctl = mac.Control(w.eng, mac.ServiceState())
    return out.getvalue(), ctl.status(ctl.scope(0))


def c_words_stay_true():
    """with copies kept and snapshots refused, nothing says edits inside files can't be undone, and `sk status` says
    how many files have a copy; CONTROL: the same Mac with a disk that cannot clone says the sentence"""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.eng.first_snapshot()
    text, st = _status(w)
    assert "isn't letting me take snapshots" not in text and "no_snapshots" not in st, (text, st)
    assert "files with a copy kept for an edit inside them: 1" in text, text
    w2 = World(clones=False)
    w2.write("a.txt", "v0")
    w2.eng.walk_all()
    w2.eng.first_snapshot()
    text2, st2 = _status(w2)
    assert "isn't letting me take snapshots" in text2 and "no_snapshots" in st2, (text2, st2)
    assert "none on %s" % w2.p.vol in text2, text2


def c_a_file_over_1_gb_gets_a_copy_while_the_room_holds_it():
    """row m1's limit "files over 1 GB" lifted: a clone on the file's own APFS volume shares its blocks, so a
    file over SHELF_MAX gets one while the free room, less the floor, holds the whole file; edited in place it comes
    back by `sk undo N` with its SHA-256. SUBSTITUTED: SHELF_MAX is 10 bytes here and the file 11 (the fake clone is a
    real copy; a 1.5 GB file is real-inplace.sh's section 7). CONTROL: on the tree before (115a278..f11b664) no copy"""
    w = World()
    old = mac.SHELF_MAX
    mac.SHELF_MAX = 10
    try:
        w.write("big.bin", "x" * 11)
        w.write("small.txt", "s")
        w.eng.walk_all()
        h = w.sha("big.bin")
        inos = {k[1] for k in w.eng.shelf}
        assert os.stat(w.path("big.bin")).st_ino in inos, ("no copy of the file over SHELF_MAX", w.eng.shelf)
        w.adv(10)
        w.inplace("big.bin", "y" * 11)
        w.ev("big.bin")
        ln = w.line("change", "big.bin")
        assert ln["kept"]["kind"] == "copy", ln["kept"]
        w.adv(5)
        rc, out = w.undo(ln["n"])
        assert rc == 0 and w.sha("big.bin") == h, (rc, out)
    finally:
        mac.SHELF_MAX = old


def c_a_file_over_1_gb_where_the_room_is_short_says_its_size_and_the_room():
    """a file over SHELF_MAX on a disk whose free room, less the floor, is smaller than the file: no copy (an edit
    writing all of it over could not keep its old version), the disk is NOT "nearly full" for the small files, and the
    change line says the file's size and the free room; with room again its next change keeps a copy.
    CONTROL: on the tree before, the words are "bigger than 1 GB" and name no room"""
    w = World()
    old = mac.SHELF_MAX
    mac.SHELF_MAX = 10
    try:
        w.p.free = ((2 << 30) + 5, 500 << 30)       # 5 bytes over the floor (2 GiB): room for a small copy, not the 11 bytes
        w.write("big.bin", "x" * 11)
        w.write("small.txt", "s")
        w.eng.walk_all()
        assert list(k[1] for k in w.eng.shelf) == [os.stat(w.path("small.txt")).st_ino], w.eng.shelf
        assert not w.eng.room_low
        w.adv(10)
        w.inplace("big.bin", "y" * 11)
        w.ev("big.bin")
        why = w.line("change", "big.bin")["kept"]["why"]
        assert "too little to keep its old version if all of it were written over" in why and "2.1 GB free" in why, why
        assert mac._gb(1500 * 1000 ** 2) == "1.5 GB" and mac._gb(800 * 1000 ** 2) == "800 MB"
        w.p.free = (50 << 30, 500 << 30)
        for v in ("z" * 11, "w" * 11):
            w.adv(10)
            w.inplace("big.bin", v)
            w.ev("big.bin")
        assert w.line("change", "big.bin")["kept"]["kind"] == "copy", "with room again a copy from the next change on"
    finally:
        mac.SHELF_MAX = old


def c_no_copy_of_database_working_files_nor_of_files_not_on_this_mac():
    """-shm/-wal (a go-back never writes them over) and an iCloud file whose data is in the cloud only (SF_DATALESS,
    SUBSTITUTED: a fake st_flags) get no copy; one file a clone refuses does not turn copies off for the disk"""
    w = World()
    w.write("db.sqlite-wal", "w0")
    w.write("cloud.txt", "c0")
    w.write("ok.txt", "o0")
    w.write("odd.txt", "x0")
    real_lstat, real_clone = os.lstat, w.p._clone_fd
    cloud_ino = os.stat(w.path("cloud.txt")).st_ino

    class Flagged:
        def __init__(self, st):
            self._st = st
            self.st_flags = 0x40000000

        def __getattr__(self, k):
            return getattr(self._st, k)

    def lstat(path, **kw):
        st = real_lstat(path, **kw)
        return Flagged(st) if st.st_ino == cloud_ino else st

    def clone(rf, dst):
        if os.fstat(rf).st_size == 2 and os.pread(rf, 2, 0) == b"x0":
            raise OSError(errno.ENOTSUP, "Operation not supported")
        return real_clone(rf, dst)
    w.p._clone_fd = clone
    mac.os.lstat = lstat
    try:
        names = ["odd.txt", "db.sqlite-wal", "cloud.txt", "ok.txt"]     # the refused file first: before any clone was made
        for n in names:
            w.eng.shelve(w.path(n), lstat(w.path(n)))
    finally:
        mac.os.lstat = real_lstat
    inos = {k[1] for k in w.eng.shelf}
    assert inos == {os.stat(w.path("ok.txt")).st_ino}, (inos, names)
    assert w.p.vol not in w.eng.no_clones, "one refused file turned copies off for the whole disk"


def c_no_copies_while_the_disk_is_nearly_full():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.eng._store(w.p.vol)
    w.p.free = (1 << 20, 100 << 30)
    w.adv(120)
    w.eng.tick()
    assert w.eng.room_low and w.eng.shelf == {} and os.listdir(os.path.join(w.eng.store(w.p.vol), "shelf")) == []
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    assert "nearly full" in w.line("change", "a.txt")["kept"]["why"]
    w.p.free = (50 << 30, 100 << 30)
    w.adv(120)
    w.eng.tick()
    assert not w.eng.room_low
    w.adv(10)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")                           # no copy of v1 had been made: said
    w.adv(10)
    w.inplace("a.txt", "v3")
    w.ev("a.txt")
    assert w.line("change", "a.txt")["kept"]["kind"] == "copy", "copies again from the next change on"


def c_copies_pruned_past_the_keep_time_and_strays_removed():
    w = World(keep=3600)
    w.write("a.txt", "v0")
    w.write("b.txt", "b0")
    w.eng.walk_all()
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    name = w.line("change", "a.txt")["kept"]["name"]
    nowd = w.eng.now_dir(w.p.vol)
    shelfd = os.path.join(w.eng.store(w.p.vol), "shelf")
    w.adv(60)
    w.eng.prune(w.p.now())
    assert name in os.listdir(nowd), "a copy a recent line names stays"
    os.unlink(w.path("b.txt"))
    w.ev("b.txt")
    w.eng.prune(w.p.now())
    left = os.listdir(shelfd)
    ino_b = str(os.stat(os.path.join(w.eng.links_dir(w.p.vol), w.line("delete", "b.txt")["kept"]["name"])).st_ino)
    assert not any(x.endswith("-" + ino_b) for x in left), ("a deleted file's copy goes from the shelf", left)
    assert len(left) == 1, left                              # a.txt's copy of v1 only
    # past the keep time (a store file's ctime is real time, so the clock is moved past it)
    w.p.clock = cm.time.time() + 3 * 3600
    w.eng.prune(w.p.now())
    assert name not in os.listdir(nowd), os.listdir(nowd)


def c_a_restart_makes_the_copies_again():
    """a new start (the service restarted) makes a copy of every file again, removes copies of files gone while it
    was stopped, and an edit after it comes back"""
    w = World()
    w.write("a.txt", "v0")
    w.write("gone.txt", "g")
    w.eng.walk_all()
    w.eng.close_stores()
    os.unlink(w.path("gone.txt"))
    w.write("a.txt", "v0 changed while stopped")
    h = w.sha("a.txt")
    w.eng = mac.Engine(w.p, w.eng.state_dir, [w.home])
    w.eng.walk_all()
    w.adv(1)
    w.eng.prune(w.p.now())
    assert len(os.listdir(os.path.join(w.eng.store(w.p.vol), "shelf"))) == 1
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.adv(5)
    rc, out = w.undo(w.line("change", "a.txt")["n"])
    assert rc == 0 and w.sha("a.txt") == h, (rc, out)


CHECKS = [v for k, v in sorted(globals().items(), key=lambda kv: kv[1].__code__.co_firstlineno
                               if callable(kv[1]) and hasattr(kv[1], "__code__") else 0)
          if k.startswith("c_")]


def main():
    ok = fail = 0
    for fn in CHECKS:
        try:
            fn()
            print("ok    %s" % fn.__name__[2:])
            ok += 1
        except Exception as e:
            fail += 1
            tb = traceback.extract_tb(sys.exc_info()[2])[-1]
            print("FAIL  %s: %s %s (line %d)" % (fn.__name__[2:], type(e).__name__, str(e)[:300], tb.lineno))
    print("%d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
