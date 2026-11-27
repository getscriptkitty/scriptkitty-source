#!/usr/bin/env python3
"""Safety checks for the Mac engine (HANDOFF-finish.md defects 6 to 10), on a Linux machine, with the fake platform
of check-mac.py. Every check has a CONTROL: the fix is switched off by a monkeypatch and the check must then FAIL.

What a pass here is: "the fake platform shows the fix working". NOT PROVEN until a real Mac: fstat/dir_fd semantics
on APFS and HFS+ (the held store folder, linkat/renameat/fstatat with no link followed), st_nlink counting our pointer
as one name, a real second user and a real chown (here a fake fstat owner stands in), real mount flags and diskutil.
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("SK_SCRATCH", os.path.realpath(tempfile.mkdtemp(prefix="sk-macsafety-")))
sys.path.insert(0, os.path.join(HERE, "..", "..", "ui"))
spec = importlib.util.spec_from_file_location("checkmac", os.path.join(HERE, "check-mac.py"))
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)
mac, World, foreign, must_fail = cm.mac, cm.World, cm.foreign, cm._must_fail
ROOT = os.geteuid()


def store_of(w):
    return os.path.join(w.p.vol, ".scriptkitty")


def swap_store(w, how):
    """A person swaps the store folder after ScriptKitty checked it: the real one is moved away; in its place a
    plain folder (how='folder') or a link to a folder of theirs (how='link')."""
    st = store_of(w)
    os.rename(st, st + ".real")
    target = os.path.join(w.root, "theirs")
    os.makedirs(os.path.join(target, "links"), exist_ok=True)
    if how == "link":
        os.symlink(target, st)
    else:
        os.rename(target, st)
        target = st
    return target


# ---------------------------------------------------------------- defect 6: the store is held
def c_store_swapped_after_check_is_not_written_through():
    for how in ("folder", "link"):
        w = World()
        w.write("a.txt", "v0")
        w.eng.walk_all()
        assert w.eng.store_why(w.p.vol) is None
        theirs = swap_store(w, how)
        before = sorted(os.listdir(os.path.join(store_of(w) + ".real", "links")))
        w.adv(10)
        w.write("b.txt", "new")
        w.ev("b.txt")
        assert os.listdir(os.path.join(theirs, "links")) == [], (how, "something was written into the swapped folder")
        assert sorted(os.listdir(os.path.join(store_of(w) + ".real", "links"))) == before, how
        why = w.eng.store_why(w.p.vol)
        assert why and "changed" in why, (how, why)
        # and a go-back does not read through the swapped place either
        os.unlink(w.path("a.txt"))
        w.ev("a.txt")
        w.adv(10)
        rc, out = w.back("15s")
        assert rc == 1 and w.read("a.txt") is None, (how, rc, out)
        assert os.listdir(os.path.join(theirs, "links")) == [], how


def c_main_disk_store_failing_is_said():
    """exam 21 Nov, finding 8: after the main disk's store was swapped (row 6) only a diary note said that nothing is
    kept; `sk status`, the notebook and the cat stayed as they were. Now status names it as a disk that keeps nothing
    (the cat shows not protecting) and `sk status` says it. SUBSTITUTED: the fake volume plays the Mac's Data volume."""
    sys.path.insert(0, os.path.join(HERE, "..", "..", "ui"))
    import cat
    import words
    w = World()
    w.p.DATA = w.p.vol
    w.write("a.txt", "v0")
    w.eng.walk_all()
    state = mac.ServiceState(w.p.now)
    state.note_started()
    state.note_walked()
    ctl = mac.Control(w.eng, state, home_of=lambda uid: w.home)
    st = ctl.status(ctl.scope(0))
    assert not any(x.get("path") == "This Mac" for x in st["not_kept"]), st["not_kept"]      # CONTROL: a good store
    swap_store(w, "folder")
    w.adv(10)
    w.write("b.txt", "new")
    w.ev("b.txt")
    st = ctl.status(ctl.scope(0))
    main = [x for x in st["not_kept"] if x.get("path") == "This Mac"]
    assert main and "Nothing on this Mac can be undone" in main[0]["why"], st["not_kept"]
    assert cat.look(st, [], [], w.p.now())["look"] == "not_protecting", cat.look(st, [], [], w.p.now())
    assert any("Nothing on this Mac can be undone" in x["text"] for x in words.notices(st, w.p.now())), words.notices(st)
    out = io.StringIO()
    with foreign(store_of(w)):      # on the real Mac the folder put in the store's place was the runner's, not root's
        mac.cmd_status(mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep), out)
    assert "Nothing on this Mac can be undone" in out.getvalue(), out.getvalue()


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back." in out


def c_store_calls_are_relative_to_the_held_folder():
    """every file call that touches the store (walk, delete, in-place go-back with a copy, undo, prune) names a part
    relative to the held folder: none is made on a full path through the store"""
    seen, bad = [], []
    names = ("open", "link", "rename", "replace", "unlink", "mkdir", "stat", "lstat", "scandir", "listdir", "makedirs",
             "utime", "chmod", "chown")
    real = {n: getattr(os, n) for n in names}

    def wrap(n):
        def f(*a, **k):
            if a and isinstance(a[0], str) and "/.scriptkitty/" in a[0] and k.get("dir_fd") is None:
                bad.append((n, a[0]))
            if k.get("dir_fd") is not None or k.get("src_dir_fd") is not None or k.get("dst_dir_fd") is not None:
                seen.append(n)
            return real[n](*a, **k)
        return f
    w = World()
    w.write("a.txt", "v0")
    w.write("b.txt", "b0")
    w.eng.walk_all()
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.adv(60)
    w.eng.tick()
    w.adv(30)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")
    w.adv(10)
    os.unlink(w.path("b.txt"))
    w.ev("b.txt")
    w.adv(10)
    for n in names:
        setattr(os, n, wrap(n))
    try:
        rc, out = w.back("60s")
        w.eng.prune(w.p.now() + 10 ** 6)
    finally:
        for n in names:
            setattr(os, n, real[n])
    assert r2(rc, out) and "put back" in out, (rc, out)
    assert not bad, bad[:5]
    # row m6: the deleted b.txt comes back as a NEW file made from its kept link (Platform.clone_out opens the
    # link relative to the held folder), no longer as a second name of the kept file, so no link call is made here
    assert {"open"} <= set(seen) and ({"rename", "replace"} & set(seen)), sorted(set(seen))


def c_store_refused_when_the_system_has_no_at_calls():
    w = World()
    real = os.supports_dir_fd
    os.supports_dir_fd = real - {os.link}
    try:
        w.write("a.txt", "v0")
        w.eng.walk_all()
        why = w.eng.store_why(w.p.vol)
    finally:
        os.supports_dir_fd = real
    assert why and "relative to an open folder" in why, why
    assert not os.path.exists(store_of(w)), "a store was made although it could not be held"


def _fd_path(fd):
    """The path an open fd names: /proc on Linux, F_GETPATH on a Mac (run 5: /proc does not exist there)."""
    if os.path.isdir("/proc/self/fd"):
        return os.readlink("/proc/self/fd/%d" % fd)
    import fcntl
    return fcntl.fcntl(fd, 50, b"\0" * 1024).split(b"\0", 1)[0].decode()      # F_GETPATH


def _on_another_device(diverge):
    w = World()
    st_real = os.fstat

    def other_dev(fd):
        st = st_real(fd)
        if diverge and os.path.basename(_fd_path(fd)) == ".scriptkitty":
            t = list(st)
            t[2] = st.st_dev + 1
            return os.stat_result(t, {"st_atime_ns": st.st_atime_ns, "st_mtime_ns": st.st_mtime_ns,
                                      "st_ctime_ns": st.st_ctime_ns})
        return st
    os.fstat = other_dev
    try:
        why = w.eng.store_why(w.p.vol)
    finally:
        os.fstat = st_real
    assert why and "different disk" in why, why


def c_store_must_be_on_the_volumes_own_device():
    _on_another_device(True)


def c_control_store_swap():
    orig_check = mac.Store.check
    orig_sp, orig_cs = mac.Engine.sp, mac.Engine.check_store

    def no_recheck():
        mac.Store.check = lambda self: None
        return lambda: setattr(mac.Store, "check", orig_check)
    must_fail(c_store_swapped_after_check_is_not_written_through, no_recheck)

    class PlainStore:
        def __init__(self, path):
            self.path = path

        def listdir(self, rel):
            try:
                return os.listdir(os.path.join(self.path, rel))
            except FileNotFoundError:
                return []

    def by_path():
        mac.Engine.check_store = lambda self, vol: PlainStore(self.store(vol))
        mac.Engine.sp = lambda self, vol, rel: os.path.join(self.store(vol), rel)

        def undo():
            mac.Engine.sp, mac.Engine.check_store = orig_sp, orig_cs
        return undo
    must_fail(c_store_swapped_after_check_is_not_written_through, by_path)
    must_fail(c_store_calls_are_relative_to_the_held_folder, by_path)

    orig_p = mac.dir_fd_problem

    def no_gate():
        mac.dir_fd_problem = lambda: None
        return lambda: setattr(mac, "dir_fd_problem", orig_p)
    must_fail(c_store_refused_when_the_system_has_no_at_calls, no_gate)

    must_fail(lambda: _on_another_device(False), lambda: (lambda: None))     # no divergence: the check has nothing to refuse


# ---------------------------------------------------------------- defect 7: a kept link only into its owner's place
def _deleted_world(sub=False):
    w = World()
    name = "d/a.txt" if sub else "a.txt"
    w.write(name, "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path(name))
    w.ev(name)
    w.adv(100)
    link = os.path.join(store_of(w), "links", os.listdir(os.path.join(store_of(w), "links"))[0])
    return w, name, link


def c_root_goback_puts_a_link_back_only_into_its_owners_place():
    # the kept old file is another owner's: not put back into this folder
    w, name, link = _deleted_world()
    with foreign(link):
        rc, out = w.back("150s")
    assert rc == 1 and w.read(name) is None, (rc, out)
    assert "belongs to" in out and "did not put it back here" in out, out
    # the folder is another owner's than the kept file's: not put back either
    w, name, link = _deleted_world()
    with foreign(w.home):
        rc, out = w.back("150s")
    assert rc == 1 and w.read(name) is None, (rc, out)
    # root-owned watched root: it is the folder just below it that decides
    w, name, link = _deleted_world(sub=True)
    with foreign(w.path("d")):
        rc, out = w.back("150s")
    assert rc == 1 and w.read(name) is None, (rc, out)
    # and the plain case still works: same owner
    w, name, link = _deleted_world()
    rc, out = w.back("150s")
    assert r2(rc, out) and w.read(name) == "v0", (rc, out)


def c_control_link_owner_rule():
    orig = mac.GuardedPlatform._kept_belongs_here

    def patch():
        mac.GuardedPlatform._kept_belongs_here = lambda self, src, dst: None
        return lambda: setattr(mac.GuardedPlatform, "_kept_belongs_here", orig)
    must_fail(c_root_goback_puts_a_link_back_only_into_its_owners_place, patch)


# ---------------------------------------------------------------- defect 8: never written through a hard link
def _edited_world():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.adv(60)
    w.eng.tick()
    w.adv(30)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")
    w.adv(10)
    return w


def c_root_goback_does_not_write_through_another_hard_link():
    w = _edited_world()
    ino = os.stat(w.path("a.txt")).st_ino
    rc, out = w.back("20s")
    expect = w.read("a.txt")
    assert rc == 0 and expect != "v2", (rc, out, expect)
    # our own pointer is the second name: still written in place (same inode)
    assert os.stat(w.path("a.txt")).st_ino == ino, "a file with only our pointer was not written in place"
    # another hard link (a root-owned file elsewhere): the new file goes beside it and over the name
    w = _edited_world()
    victim = os.path.join(w.root, "other-root-file")
    with open(victim, "w") as f:
        f.write("root only")
    os.unlink(w.path("a.txt"))
    os.link(victim, w.path("a.txt"))
    rc, out = w.back("20s")
    assert open(victim).read() == "root only", ("written through the other name", out)
    assert rc == 0 and w.read("a.txt") == expect, (rc, out, w.read("a.txt"))
    assert os.stat(victim).st_nlink == 1, "the name was not replaced"
    assert sorted(n for n in os.listdir(w.home) if n.startswith(".")) == [], os.listdir(w.home)


def c_control_hard_link_rule():
    orig = mac.GuardedPlatform._links_allowed

    def through():
        mac.GuardedPlatform._links_allowed = lambda self, path, st: 99
        return lambda: setattr(mac.GuardedPlatform, "_links_allowed", orig)
    must_fail(c_root_goback_does_not_write_through_another_hard_link, through)

    def never_in_place():
        mac.GuardedPlatform._links_allowed = lambda self, path, st: 0
        return lambda: setattr(mac.GuardedPlatform, "_links_allowed", orig)
    must_fail(c_root_goback_does_not_write_through_another_hard_link, never_in_place)


# ---------------------------------------------------------------- defect 9: old root-owned copies, said plainly
class _Person(mac.GuardedPlatform):
    def _owner(self):                      # SUBSTITUTED: the person is not the user the fake store calls root
        return ROOT + 1, 0


def _old_copy_world(with_owner):
    w = World()
    w.write("a.txt", "now")
    w.eng.walk_all()
    w.adv(10)
    h = w.eng.check_store(w.p.vol)
    h.mkdir("now")
    with open(os.path.join(store_of(w), "now", "m1-0"), "w") as f:
        f.write("old text")
    kept = {"kind": "copy", "name": "m1-0", "vol": w.p.vol}
    if with_owner:
        kept["owner"] = ROOT
    rec = w.eng.diary.append(w.p.now(), op="change", path=w.path("a.txt"), size=3, fx="edited", kept=kept)
    return w, rec["n"]


def _person_undo(w, n):
    p = _Person(w.p, w.home)
    ueng = mac.Engine(p, w.eng.state_dir, w.eng.roots, w.eng.keep)
    recs = ueng.diary.read()
    todo, by_path = mac.collect(recs, lambda r: r["n"] == n)
    out, res = io.StringIO(), {}
    try:
        rc = mac.back_core(ueng, todo, by_path, out, res)
    finally:
        ueng.close_stores()
    return rc, out.getvalue(), res


def c_old_root_copy_refused_in_plain_words_and_counted():
    w, n = _old_copy_world(with_owner=False)
    rc, out, res = _person_undo(w, n)
    assert rc == 1 and w.read("a.txt") == "now", (rc, out)              # nothing let through
    want = "This old copy was kept before ScriptKitty marked copies with their owner. Put it back with: sudo sk undo %d" % n
    assert [why for _, why in res["failed"]] == [want], res["failed"]
    assert "watch" not in want.lower()
    # the command it names works
    rc2 = mac.run_undo(w.eng, n, io.StringIO())
    assert rc2 == 0 and w.read("a.txt") == "old text", (rc2, w.read("a.txt"))
    # counted apart, for a person; a copy that carries its owner is not
    recs = w.eng.diary.read()
    g = mac._finish([r for r in recs if r["n"] == n])
    assert g.get("admin_only") == 1, g
    w2, n2 = _old_copy_world(with_owner=True)
    assert "admin_only" not in mac._finish([r for r in w2.eng.diary.read() if r["n"] == n2])
    # a marked copy that is root's (a copy of a file that was not theirs) is refused in the older words, not these
    rc3, out3, res3 = _person_undo(w2, n2)
    assert rc3 == 1 and "not your own file" in res3["failed"][0][1], res3["failed"]
    assert "kept before ScriptKitty marked" not in res3["failed"][0][1]
    assert w2.read("a.txt") == "now"


def c_old_copies_are_counted_in_the_list_and_the_preview():
    import words
    w, n = _old_copy_world(with_owner=False)
    state = mac.ServiceState(w.p.now)
    state.note_started()
    state.note_walked()
    ctl = mac.Control(w.eng, state, home_of=lambda uid: w.home)
    lst = ctl.listing(ctl.scope(ROOT + 1), {"all": True})
    gs = [g for g in lst["groups"] if n in (g.get("paths") and [n])] or lst["groups"]
    assert any(g.get("admin_only") == 1 for g in lst["groups"]), lst
    assert not any("admin_only" in g for g in ctl.listing(ctl.scope(0), {"all": True})["groups"])
    pv = words.back_preview(lst["groups"], 0, now=w.p.now() + 100)
    # 1 old copy: "1 of those old copies was kept ... put it back" (round 6: count sentences agree)
    assert any("1 of those old copies was kept" in s["text"] and "only an administrator can put it back" in s["text"]
               for s in pv["sentences"]), pv
    assert not any("administrator" in s["text"] for s in words.back_preview(
        [dict(g, admin_only=0) for g in lst["groups"]], 0, now=w.p.now() + 100)["sentences"])


def c_control_old_copy_words():
    orig = mac.OLD_COPY

    def generic():
        mac.OLD_COPY = "not put back %d"
        return lambda: setattr(mac, "OLD_COPY", orig)
    must_fail(c_old_root_copy_refused_in_plain_words_and_counted, generic)
    orig_f = mac._finish

    def uncounted():
        def f(recs):
            g = orig_f(recs)
            if g:
                g.pop("admin_only", None)
            return g
        mac._finish = f
        return lambda: setattr(mac, "_finish", orig_f)
    must_fail(c_old_root_copy_refused_in_plain_words_and_counted, uncounted)
    must_fail(c_old_copies_are_counted_in_the_list_and_the_preview, uncounted)

    orig_t = mac.GuardedPlatform._theirs

    def hole():
        mac.GuardedPlatform._theirs = lambda self, fd, what: None
        return lambda: setattr(mac.GuardedPlatform, "_theirs", orig_t)
    must_fail(c_old_root_copy_refused_in_plain_words_and_counted, hole)     # the refusal itself is what holds it shut


# ---------------------------------------------------------------- defect 10: a disk that keeps nothing says so
def c_disk_that_keeps_no_owners_is_said_plainly_per_disk():
    w = World()
    w.p.mount_flags = 0x00200000
    w.write("a.txt", "v0")
    w.eng.walk_all()
    rows = w.eng.uncovered_disks()
    assert [v for v, _ in rows] == [w.p.vol], rows
    say = rows[0][1]
    assert say.startswith("Nothing on %s can be undone: it does not keep owners (or a person mounted it), so ScriptKitty "
                          "cannot keep old versions there safely." % w.p.vol), say
    assert "sudo diskutil enableOwnership" in say and "watch" not in say.lower(), say
    # real Mac run 9 (exam 21 Nov, finding 9): the top folder is a person's, so both commands are named at once
    assert ("sudo diskutil enableOwnership %s && sudo chown root:wheel %s && sudo chmod 1777 %s"
            % (w.p.vol, w.p.vol, w.p.vol)) in say, say
    real_stat = os.stat
    os.stat = lambda p, *a, **k: os.stat_result([real_stat(p, *a, **k)[i] if i != 4 else 0 for i in range(10)]) \
        if p == w.p.vol else real_stat(p, *a, **k)
    try:                                        # CONTROL: an administrator's top folder: only the first command
        root_say = mac.uncovered_words(w.p.vol, mac.Platform.NO_OWNERS)
    finally:
        os.stat = real_stat
    assert "enableOwnership" in root_say and "chown" not in root_say, root_say
    assert not os.path.exists(os.path.join(store_of(w), "links")), "something was kept on that disk"
    out = io.StringIO()
    mac.cmd_status(w.eng, out)
    assert say in out.getvalue(), out.getvalue()
    state = mac.ServiceState(w.p.now)
    ctl = mac.Control(w.eng, state, home_of=lambda uid: w.home)
    for uid in (0, ROOT + 1):
        nk = ctl.status(ctl.scope(uid))["not_kept"]
        assert any(x.get("kind") == "disk" and x["path"] == w.p.vol and x["why"] == say for x in nk), (uid, nk)
    # a disk a person mounted, found in the list of mounted disks and not watched at all: said, and nothing made on it
    w = World()
    ext = os.path.join(w.root, "ext")
    os.makedirs(ext)
    ino = os.stat(ext).st_ino
    w.p.external_volumes = lambda: [ext]
    w.p.mount_info = lambda fd: (ROOT + 1, 0) if os.fstat(fd).st_ino == ino else (ROOT, 0)
    w.eng.vols[os.stat(w.home).st_dev] = w.p.vol
    rows = dict(w.eng.uncovered_disks())
    assert ext in rows and "Nothing on %s can be undone" % ext in rows[ext], rows
    assert os.listdir(ext) == [], "something was made on a disk only looked at"
    # a disk that is fine says nothing
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    assert w.eng.uncovered_disks() == []


def c_disk_whose_top_folder_is_a_persons_names_the_way_on():
    """real Mac run 3: after the enableOwnership the words name, a person's own disk met 'the top folder ... could be
    changed by someone other than an administrator' with no way on. The words name the command. Faked: who owns the
    disk's top folder (the Pi cannot chown to root), through the trust check's own reason; the rest is real."""
    w = World()
    ext = os.path.join(w.root, "ext")
    os.makedirs(ext)
    w.p.external_volumes = lambda: [ext]
    w.p.mount_info = lambda fd: (0, 0)          # mounted by the system, owners on
    w.eng.vols[os.stat(w.home).st_dev] = w.p.vol
    orig = w.p._open_trusted
    persons = [True]

    def trusted(d, what, dir_fd=None):
        if persons[0] and what == "the top folder of %s" % ext:
            return None, "%s could be changed by someone other than an administrator" % what
        return orig(d, what, dir_fd=dir_fd)
    w.p._open_trusted = trusted
    rows = dict(w.eng.uncovered_disks())
    say = rows.get(ext, "")
    assert "its top folder belongs to a person" in say, rows
    assert ("sudo chown root:wheel %s && sudo chmod 1777 %s" % (ext, ext)) in say and "watch" not in say.lower(), say
    persons[0] = False                          # the command done: the top folder is an administrator's
    os.chmod(ext, 0o1777)                       # ... sticky and open to everyone, which the real check accepts
    rows = dict(w.eng.uncovered_disks())
    assert ext not in rows, rows
    assert os.listdir(ext) == [], "something was made on a disk only looked at"


def c_control_top_folder_words():
    orig = mac.uncovered_words
    mac.uncovered_words = lambda vol, why: "Nothing on %s can be undone: %s, so ScriptKitty cannot keep old versions there safely." % (vol, why)
    try:
        must_fail(c_disk_whose_top_folder_is_a_persons_names_the_way_on, lambda: (lambda: None))
    finally:
        mac.uncovered_words = orig


def c_control_disk_words():
    orig = mac.Engine.uncovered_disks

    def silent():
        mac.Engine.uncovered_disks = lambda self: []
        return lambda: setattr(mac.Engine, "uncovered_disks", orig)
    must_fail(c_disk_that_keeps_no_owners_is_said_plainly_per_disk, silent)
    orig_w = mac.uncovered_words

    def watch_word():
        mac.uncovered_words = lambda vol, why: "I am not watching %s" % vol
        return lambda: setattr(mac, "uncovered_words", orig_w)
    must_fail(c_disk_that_keeps_no_owners_is_said_plainly_per_disk, watch_word)


# ---------------------------------------------------------------- 16 Nov: a put-back says "back" only for the copy it chose
def _corrupt_after_write():
    """What a bad disk or a racing writer does: our write lands, then one byte of it is not the copy's."""
    orig = mac.GuardedPlatform._copy_fds

    def bad(self, src, dst, create):
        orig(self, src, dst, create)
        with open(str(dst), "r+b") as f:
            f.seek(0)
            f.write(b"X")
    mac.GuardedPlatform._copy_fds = bad
    return lambda: setattr(mac.GuardedPlatform, "_copy_fds", orig)


def _snap_world():
    w = World()
    w.write("a.txt", "v0 original text")
    w.eng.walk_all()
    w.eng.take_snapshot()
    w.adv(10)
    w.inplace("a.txt", "v1 newer text here")
    w.ev("a.txt")
    w.adv(10)
    return w


def _window_reply(w, spec_n):
    """The window's answer for the same go-back: Control._do_undo (the reply the room and `sk undo` read)."""
    ns = [r["n"] for r in w.eng.diary.read() if r.get("op") in mac.DATA_OPS and mac.effects(r) and r["n"] >= spec_n]
    return mac.Control(w.eng, None)._do_undo(os.getuid(), None, {"_ns": ns})


def c_putback_verifies_mac():
    # a file written back from a snapshot that comes out different: not put back, named, rc 1, and the window says so
    for how in ("back", "window"):
        w = _snap_world()
        undo = _corrupt_after_write()
        try:
            if how == "back":
                rc, out = w.back("15s")
                bad = [out] if "could not put back: " in out else []
                said_back = "1 put back," in out
                ok = rc == 0
            else:
                rep = _window_reply(w, 1)
                ok = rep["ok"]
                bad = [x["why"] for x in rep["not_restored"] if x["path"].endswith("a.txt")]
                said_back = rep["restored"] > 0
        finally:
            undo()
        assert not ok and bad and not said_back, (how, ok, bad, said_back)
        assert "different from the copy from" in (bad[0] if how == "window" else out), bad
    # and the honest one is ok (the check does not fail everything)
    w = _snap_world()
    rc, out = w.back("15s")
    assert rc == 0 and w.read("a.txt") == "v0 original text", (rc, out)
    # a deleted file given back from its kept link: since row m6 the name gets a NEW file made from the kept
    # link (Platform.clone_out), so it must hold the kept file's bytes; a file with other bytes made in its place is not that
    w, name, link = _deleted_world()

    def junk_not_the_kept(self, src, dst):
        with open(dst, "w") as f:
            f.write("junk")
        return "copy"
    mac.GuardedPlatform.clone_out, keep = junk_not_the_kept, mac.GuardedPlatform.clone_out
    try:
        rc, out = w.back("150s")
    finally:
        mac.GuardedPlatform.clone_out = keep
    assert rc == 1 and "came back different from the copy from" in out and "1 could not be put back" in out, (rc, out)


def c_control_putback_verifies_mac():
    orig = mac.verify_put

    def cut():
        mac.verify_put = lambda *a, **k: None
        return lambda: setattr(mac, "verify_put", orig)
    must_fail(c_putback_verifies_mac, cut)


def _drift_world(snapshot):
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    if snapshot:
        w.eng.take_snapshot()
    w.adv(100)
    w.inplace("a.txt", "junk bytes")        # written in place; no notice reaches the engine
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    w.adv(100)
    return w


def c_overwrite_then_delete_gives_original_mac():
    # the Windows shape (a delete kept by a link after an in-place overwrite no line saw) exists here: the link IS the file
    w = _drift_world(snapshot=True)
    rc, out = w.back("150s")
    assert rc == 0 and w.read("a.txt") == "v0", ("the original was not chosen", rc, out, w.read("a.txt"))
    # no snapshot: nothing is written, and it is said, never "put back"
    w = _drift_world(snapshot=False)
    rc, out = w.back("150s")
    assert rc == 1 and w.read("a.txt") is None and "changed in place after the copy from" in out and "1 put back" not in out, (rc, out)


def c_control_overwrite_then_delete_gives_original_mac():
    orig = mac.Engine.kept_link

    def forget_state():
        mac.Engine.kept_link = lambda self, key, vol, state=None: orig(self, key, vol)
        return lambda: setattr(mac.Engine, "kept_link", orig)
    must_fail(c_overwrite_then_delete_gives_original_mac, forget_state)


CHECKS = [v for k, v in sorted(globals().items(), key=lambda kv: kv[1].__code__.co_firstlineno
                               if callable(kv[1]) and hasattr(kv[1], "__code__") else 0) if k.startswith("c_")]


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
