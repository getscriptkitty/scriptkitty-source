#!/usr/bin/env python3
"""Checks for skd/mac.py on a Linux machine, with a FAKE Platform.

What this covers: the diary, the choice of what to put back, the snapshot choice, the go-back that can
be taken back, pruning. What it does NOT cover (substituted by the fake): FSEvents (events are
delivered by calling the engine by hand), tmutil, mount_apfs, APFS snapshots (fake snapshots are
copies of the tree), the Data-volume store location, Full Disk Access. A pass here is "compiles and
the fake-platform checks pass", not "works on a Mac".
Also checked: the store folder check (a link planted in its place, open to others, not root's, a disk that
ignores owners or that a person mounted) and root's go-back not following a link a person planted, nor writing
into a hard link of another owner. SUBSTITUTED there: "root" is this test user (FakePlatform.ROOT_UID), the
mount owner and flags come from FakePlatform.mount_info (no fstatfs), and "owned by another user" is a fake
os.fstat (foreign()); a second real uid and a real chown are not exercised.
"""
import contextlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.realpath(os.environ.get("SK_SCRATCH") or tempfile.mkdtemp(prefix="sk-mac-"))   # no link above it (a Mac's /tmp is one)
spec = importlib.util.spec_from_file_location("mac", os.path.join(HERE, "..", "..", "skd", "mac.py"))
mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac)

os.makedirs(SCRATCH, exist_ok=True)
os.umask(0o022)                     # the store check refuses a folder above the volume that others may change
if os.stat(SCRATCH).st_mode & 0o022:
    os.chmod(SCRATCH, 0o755)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scratch_ok import stop_if_scratch_unsafe   # noqa: E402
stop_if_scratch_unsafe(SCRATCH)
RUN = tempfile.mkdtemp(prefix="run-", dir=SCRATCH)
B0 = time.time()  # real time, because link ctime (used for pruning) is real


class FakePlatform(mac.Platform):
    ROOT_UID = os.geteuid()          # SUBSTITUTED: the store is checked to be this user's, not root's
    mount_flags = 0

    def _clone_fd(self, rf, dst):    # SUBSTITUTED: a disk that makes no copy-on-write copies, on a Mac too, so these
        raise OSError(mac.errno.ENOTSUP, "Operation not supported")   # checks keep their meaning (row m1's copies: check-mac-inplace-copies.py)

    def mount_info(self, fd):        # SUBSTITUTED: no fstatfs here; a disk mounted by "root", owners honoured
        return self.ROOT_UID, self.mount_flags

    def __init__(self, root):
        self.root = root
        self.vol = os.path.join(root, "vol")
        self.snapdir = os.path.join(root, "snaps")
        self.clock = B0
        self.fail_link = False
        os.makedirs(self.snapdir, exist_ok=True)

    def now(self):
        return self.clock

    def link(self, src, dst):
        if self.fail_link:
            raise OSError(28, "No space left on device")
        super().link(src, dst)

    def volume_root(self, path):
        return self.vol

    def snapshot_create(self):
        date = "%d" % self.clock
        shutil.copytree(self.vol, os.path.join(self.snapdir, date), symlinks=True,
                        ignore=shutil.ignore_patterns(".scriptkitty"))
        return date

    def snapshots(self):
        return sorted(({"name": d, "date": d, "t": int(d)} for d in os.listdir(self.snapdir)),
                      key=lambda s: s["t"])

    def snapshot_delete(self, date):
        shutil.rmtree(os.path.join(self.snapdir, date))

    def open_snapshot(self, snap, vol):
        import contextlib

        @contextlib.contextmanager
        def cm():
            class R:
                def src_of(s, path):
                    return os.path.join(self.snapdir, snap["date"], os.path.relpath(path, vol))

                def copy_out(s, path, dest):
                    src = s.src_of(path)
                    if not os.path.isfile(src):
                        raise FileNotFoundError("the file is not in that snapshot")
                    self.copy_into(src, dest)
            yield R()
        return cm()


class World:
    counter = 0

    def __init__(self, keep=24 * 3600):
        World.counter += 1
        self.root = os.path.join(RUN, "w%d" % World.counter)
        self.home = os.path.join(self.root, "vol", "home")
        os.makedirs(self.home)
        self.p = FakePlatform(self.root)
        self.eng = mac.Engine(self.p, os.path.join(self.root, "state"), [self.home], keep)

    def path(self, name):
        return os.path.join(self.home, name)

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), "w") as f:
            f.write(text)

    def inplace(self, name, text):
        with open(self.path(name), "r+") as f:
            f.seek(0)
            f.truncate()
            f.write(text)

    def read(self, name):
        try:
            with open(self.path(name)) as f:
                return f.read()
        except FileNotFoundError:
            return None

    def ev(self, *names, dropped=False):
        self.eng.reconcile_paths([self.path(n) for n in names], dropped)

    def adv(self, s):
        self.p.clock += s

    def back(self, spec):
        out = io.StringIO()
        rc = mac.run_back(self.eng, spec, out)
        return rc, out.getvalue()

    def bookmark(self, text):
        import re
        return re.search(r"back (m\d+)", text).group(1)


def r2(rc, out):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: it ends 1 with NOT CHECKED, and nothing else went wrong."""
    return rc == 1 and "NOT CHECKED: no snapshot of ours" in out and " 0 could not be put back." in out


def same(w, name, text):
    """The comparison every check relies on."""
    return w.read(name) == text


# ---------------------------------------------------------------------------------------------
def c_delete_back():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    rec = [r for r in w.eng.diary.read() if r.get("op") == "delete"]
    assert rec and rec[0]["kept"]["kind"] == "link", rec
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "a.txt", "v0"), (rc, out, w.read("a.txt"))


def c_replace_by_rename_unseen_tmp():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    w.write("a.tmp", "v1")
    os.replace(w.path("a.tmp"), w.path("a.txt"))
    w.ev("a.tmp", "a.txt")
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "a.txt", "v0") and w.read("a.tmp") is None, (rc, out)


def c_replace_by_rename_seen_tmp():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    w.write("a.tmp", "v1")
    w.ev("a.tmp")
    w.adv(1)
    os.replace(w.path("a.tmp"), w.path("a.txt"))
    w.ev("a.tmp", "a.txt")
    ops = [r["op"] for r in w.eng.diary.read()]
    assert "rename" in ops, ops
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "a.txt", "v0"), (rc, out, w.read("a.txt"))


def c_inplace_from_snapshot():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.adv(60)
    w.eng.tick()   # a change was seen: a snapshot is taken (holds v1)
    snaps = w.p.snapshots()
    assert len(snaps) == 1, snaps
    w.adv(30)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")
    last = w.eng.diary.read()[-1]
    assert last["kept"]["kind"] == "snapshot", last
    w.adv(10)
    rc, out = w.back("20s")      # a time between the snapshot and the second edit
    assert rc == 0 and same(w, "a.txt", "v1"), (rc, out, w.read("a.txt"))


def c_inplace_no_snapshot():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.adv(5)
    rc, out = w.back("10s")
    assert rc == 1 and w.path("a.txt") in out and "could not put back" in out, (rc, out)
    assert same(w, "a.txt", "v1"), "the file must be left as it is"


def c_snapshot_margin():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(1)
    w.eng.take_snapshot()
    w.adv(2)           # change 2 s after the snapshot: too close to tell which side it fell on
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    last = w.eng.diary.read()[-1]
    assert last["kept"]["kind"] == "none", last


def c_dropped_events():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(1)
    w.eng.take_snapshot()
    w.adv(60)
    w.inplace("a.txt", "v1")
    w.ev("a.txt", dropped=True)
    w.adv(5)
    rc, out = w.back("30s")
    assert rc == 1 and "dropped" in out and same(w, "a.txt", "v1"), (rc, out)


def c_keeps_now_and_takes_back_inplace():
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
    rc, out = w.back("20s")
    assert rc == 0 and same(w, "a.txt", "v1"), (rc, out)
    mk = w.bookmark(out)
    w.ev("a.txt")           # the service sees the go-back's own write
    w.adv(10)
    rc2, out2 = w.back(mk)
    assert rc2 == 0 and same(w, "a.txt", "v2"), (rc2, out2, w.read("a.txt"))
    copies = os.listdir(w.eng.now_dir(w.p.vol))
    assert any(c.startswith("m") for c in copies), copies


def c_takes_back_replaced():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    w.write("a.tmp", "v1")
    os.replace(w.path("a.tmp"), w.path("a.txt"))
    w.ev("a.tmp", "a.txt")
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "a.txt", "v0"), (rc, out)
    mk = w.bookmark(out)
    w.ev("a.txt")
    w.adv(10)
    rc2, out2 = w.back(mk)
    assert rc2 == 0 and same(w, "a.txt", "v1"), (rc2, out2, w.read("a.txt"))


def c_delete_restore_takeback_leaves_file():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    w.adv(100)
    rc, out = w.back("150s")
    mk = w.bookmark(out)
    w.ev("a.txt")
    w.adv(10)
    rc2, out2 = w.back(mk)
    assert rc2 == 0 and same(w, "a.txt", "v0") and "left as it is" in out2, (rc2, out2)


def c_creates_left_in_place():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    w.write("b.txt", "new")
    w.ev("b.txt")
    rec = w.eng.diary.read()[-1]
    assert rec["op"] == "create" and rec["kept"]["kind"] == "none", rec
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "b.txt", "new") and "made after that time; left as it is" in out, (rc, out)


def c_link_failure_named():
    w = World()
    w.p.fail_link = True
    w.write("a.txt", "v0")
    w.eng.walk_all()           # no room for a link: the file is simply not protected
    w.p.fail_link = False
    w.adv(100)
    os.unlink(w.path("a.txt"))  # the delete is never held back
    w.ev("a.txt")
    w.adv(100)
    rc, out = w.back("150s")
    assert rc == 1 and w.path("a.txt") in out and w.read("a.txt") is None, (rc, out)


def c_folder_delete_back():
    w = World()
    w.write("d/x.txt", "X")
    w.write("d/sub/y.txt", "Y")
    w.eng.walk_all()
    w.adv(100)
    shutil.rmtree(w.path("d"))
    w.eng.handle_events([(w.path("d"), mac.F_ISDIR | mac.F_REMOVED)])
    w.adv(100)
    rc, out = w.back("150s")
    assert r2(rc, out) and same(w, "d/x.txt", "X") and same(w, "d/sub/y.txt", "Y"), (rc, out)


def c_link_pruned_past_keep():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    link_dir = w.eng.links_dir(w.p.vol)
    assert len(os.listdir(link_dir)) == 1
    w.adv(10 * 3600)
    w.eng.prune(w.p.now())
    assert len(os.listdir(link_dir)) == 1, "inside the keep time it must stay"
    w.adv(30 * 3600)
    w.eng.prune(w.p.now())
    assert os.listdir(link_dir) == [], os.listdir(link_dir)
    rc, out = w.back("%ds" % (40 * 3600 + 500))
    assert rc == 1 and "let go after the keep time" in out, (rc, out)


def c_live_link_not_pruned():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(40 * 3600)
    w.eng.prune(w.p.now())
    assert len(os.listdir(w.eng.links_dir(w.p.vol))) == 1


def c_snapshot_pruned_when_unnamed():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    w.eng.take_snapshot()        # X: nothing will name it
    x = w.p.snapshots()[0]["date"]
    w.adv(20)
    w.inplace("a.txt", "v1")
    w.ev("a.txt")                # names X
    w.adv(60)
    w.eng.take_snapshot()        # Y
    w.adv(60)
    w.eng.take_snapshot()        # Z
    w.adv(1)
    w.eng.prune(w.p.now())
    dates = [s["date"] for s in w.p.snapshots()]
    assert x in dates and len(dates) == 2, dates   # X (named) and Z (newest) stay; Y is empty


def c_snapshot_pruned_past_keep():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.eng.take_snapshot()
    w.adv(30 * 3600)
    w.eng.prune(w.p.now())
    assert w.p.snapshots() == [], w.p.snapshots()


def c_tick_snapshots_only_after_change():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(120)
    w.eng.tick()
    assert w.p.snapshots() == [], "no change seen: no snapshot"
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    w.eng.tick()
    assert len(w.p.snapshots()) == 1
    w.adv(10)
    w.inplace("a.txt", "v2")
    w.ev("a.txt")
    w.eng.tick()
    assert len(w.p.snapshots()) == 1, "at most one a minute"


def c_diary_fields():
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.write("b.txt", "bb")
    w.ev("b.txt")
    w.inplace("a.txt", "v1")
    w.ev("a.txt")
    os.unlink(w.path("b.txt"))
    w.ev("b.txt")
    recs = [r for r in w.eng.diary.read() if r["op"] in ("create", "change", "delete", "rename")]
    assert [r["op"] for r in recs] == ["create", "change", "delete"], recs
    for r in recs:
        for k in ("n", "t", "op", "path", "size", "kept"):
            assert k in r, (k, r)
    assert oct(os.stat(w.eng.diary.path).st_mode & 0o777) == "0o600"


def c_undo_n():
    w = World()
    w.write("a.txt", "v0")
    w.write("b.txt", "B")
    w.eng.walk_all()
    w.adv(10)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    n = w.eng.diary.read()[-1]["n"]
    w.adv(10)
    os.unlink(w.path("b.txt"))
    w.ev("b.txt")
    out = io.StringIO()
    rc = mac.run_undo(w.eng, n, out)
    assert rc == 0 and same(w, "a.txt", "v0") and w.read("b.txt") is None, (rc, out.getvalue())


def c_parse_when():
    now = time.time()
    assert abs(mac.parse_when("10m", now) - (now - 600)) < 1e-6
    assert abs(mac.parse_when("2h", now) - (now - 7200)) < 1e-6
    t = mac.parse_when("14:32", now)
    assert 0 < now - t <= 86400 and time.localtime(t).tm_hour == 14 and time.localtime(t).tm_min == 32
    assert mac.parse_when("soon", now) is None and mac.parse_when("m12", now) is None


def c_bad_spec_exit_2():
    w = World()
    w.eng.walk_all()
    rc, out = w.back("soon")
    rc2, _ = w.back("m999")
    assert rc == 2 and rc2 == 2


@contextlib.contextmanager
def foreign(*paths):
    """SUBSTITUTED (no second user here): fstat reports the inodes of paths as owned by another uid."""
    marks = {(os.stat(p).st_dev, os.stat(p).st_ino) for p in paths}
    real = os.fstat

    def fake(fd):
        st = real(fd)
        if (st.st_dev, st.st_ino) in marks:
            t = list(st)
            t[4] = st.st_uid + 1
            return os.stat_result(t, {"st_atime_ns": st.st_atime_ns, "st_mtime_ns": st.st_mtime_ns,
                                      "st_ctime_ns": st.st_ctime_ns})
        return st
    os.fstat = fake
    try:
        yield
    finally:
        os.fstat = real


def c_back_reply_names_sk_not_mac_py():
    """real Mac run 8: `sudo sk undo 437` answered "To take this go-back back: mac.py back m110"; on a Mac the command
    is sk (the socket's own reply already said `sudo sk back`)."""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(10)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    out = io.StringIO()
    rc = mac.run_undo(w.eng, w.eng.diary.read()[-1]["n"], out)
    said = out.getvalue()
    assert rc == 0, (rc, said)
    assert "To take this back: sudo sk back m" in said and "mac.py" not in said, said
    assert "go-back" not in said, said       # real Mac run 9: an undo called itself a go-back (exam 21 Nov, finding 10)


def _library_world():
    """the person's file and a macOS file in their ~/Library, both deleted after bookmark mN; /Users is the fake
    volume and "home" the person (SUBSTITUTED: mac.USERS)"""
    w = World()
    w.write("p/a.txt", "mine")
    w.write("Library/Preferences/com.apple.xpc.activity2.plist", "macos v0")
    w.write("Pictures/Photos Library.photoslibrary/resources/thumbnailConfiguration", "photos v0")
    w.eng.walk_all()
    w.adv(10)
    n, _ = w.eng.mark()
    w.adv(10)
    for name in ("p/a.txt", "Library/Preferences/com.apple.xpc.activity2.plist",
                 "Pictures/Photos Library.photoslibrary/resources/thumbnailConfiguration"):
        os.unlink(w.path(name))
        w.ev(name)
    w.adv(5)
    return w, "m%d" % n


def c_goback_leaves_library_alone():
    """real Mac run 9 (21 Nov): `sudo sk back m105` put back macOS's com.apple.xpc.activity2.plist under a running
    service (exam 21 Nov, finding 7). A go-back now leaves ~/Library alone and says so; --library includes it."""
    users = mac.USERS
    try:
        w, spec = _library_world()
        mac.USERS = os.path.dirname(w.home)
        rc, out = w.back(spec)
        assert rc == 0 and same(w, "p/a.txt", "mine"), (rc, out)
        assert w.read("Library/Preferences/com.apple.xpc.activity2.plist") is None, out
        # real Mac run 10: the go-back put back a file inside ~/Pictures/Photos Library.photoslibrary
        assert w.read("Pictures/Photos Library.photoslibrary/resources/thumbnailConfiguration") is None, out
        assert "2 of macOS's and apps' own files (in ~/Library or a Photos library)" in out and "sudo sk back %s --library" % spec in out, out
        w, spec = _library_world()
        mac.USERS = os.path.dirname(w.home)
        o = io.StringIO()
        rc = mac.run_back(w.eng, spec, o, library=True)
        assert rc == 0 and same(w, "Library/Preferences/com.apple.xpc.activity2.plist", "macos v0"), o.getvalue()
        assert same(w, "Pictures/Photos Library.photoslibrary/resources/thumbnailConfiguration", "photos v0"), o.getvalue()
        assert same(w, "p/a.txt", "mine") and "~/Library" not in o.getvalue(), o.getvalue()
    finally:
        mac.USERS = users


def c_list_folds_library_lines():
    """real Mac run 9 (21 Nov): 30 of `sudo sk list`'s 40 lines were macOS's own ~/Library files (exam 21 Nov,
    finding 6). Now they are one line; --all shows each."""
    users = mac.USERS
    try:
        w, spec = _library_world()
        mac.USERS = os.path.dirname(w.home)
        for i in range(30):
            w.write("Library/Biome/s%d.db" % i, "x")
            w.ev("Library/Biome/s%d.db" % i)
        out = io.StringIO()
        mac.cmd_list(w.eng, out)
        said = out.getvalue()
        assert "/Library/" not in said.replace("in ~/Library", "") and ".photoslibrary/" not in said, said
        assert "p/a.txt" in said and "macOS and apps changed 32 of their own files (in ~/Library or a Photos library)" in said, said
        out = io.StringIO()
        mac.cmd_list(w.eng, out, every=True)
        assert out.getvalue().count("/Library/") >= 30, out.getvalue()     # CONTROL: --all shows each
    finally:
        mac.USERS = users


def c_denied_folder_tried_again_without_a_restart():
    """exam 21 Nov, finding 4: Full Disk Access given after the start did nothing until `sudo sk restart`, because the
    denied folders were never tried again. Now tick tries them each minute. SUBSTITUTED: "not allowed" is a scandir
    that raises PermissionError for that folder (no TCC here)."""
    w = World()
    w.write("Documents/d.txt", "doc")
    w.write("a.txt", "v0")
    docs = w.path("Documents")
    allowed = [False]
    real = os.scandir

    def scandir(p="."):
        if str(p) == docs and not allowed[0]:
            raise PermissionError(1, "Operation not permitted")
        return real(p)
    os.scandir = scandir
    try:
        w.eng.walk_all()
        assert docs in w.eng.denied and w.path("Documents/d.txt") not in w.eng.index, w.eng.denied
        w.adv(70)
        w.eng.tick()
        assert docs in w.eng.denied, "CONTROL: still not allowed, still denied"
        allowed[0] = True                   # the person gives Full Disk Access
        w.adv(70)
        w.eng.tick()
        assert docs not in w.eng.denied and w.path("Documents/d.txt") in w.eng.index, w.eng.denied
    finally:
        os.scandir = real
    w.adv(10)
    os.unlink(w.path("Documents/d.txt"))
    w.ev("Documents/d.txt")
    w.adv(10)
    rc, out = w.back("15s")
    assert r2(rc, out) and same(w, "Documents/d.txt", "doc"), (rc, out)


def c_goback_never_writes_a_shm_or_wal_in_place():
    """exam 21 Nov, finding 7: an old -shm written in place over a database's live one can break the database"""
    w = World()
    w.write("db.sqlite-shm", "v0")
    w.write("db.sqlite", "d0")
    w.eng.walk_all()
    w.adv(10)
    for name, text in (("db.sqlite-shm", "v1"), ("db.sqlite", "d1")):
        w.inplace(name, text)
        w.ev(name)
    w.adv(60)
    w.eng.tick()       # a change was seen: a snapshot holding v1 and d1
    w.adv(30)
    for name, text in (("db.sqlite-shm", "v2"), ("db.sqlite", "d2")):
        w.inplace(name, text)
        w.ev(name)
    w.adv(10)
    rc, out = w.back("20s")
    assert rc == 1 and same(w, "db.sqlite-shm", "v2") and "-shm or -wal" in out, (rc, out, w.read("db.sqlite-shm"))
    assert same(w, "db.sqlite", "d1"), (out, w.read("db.sqlite"))      # CONTROL: the same snapshot put the database back


def c_control_goback_library_check_can_fail():
    def patch():
        f = mac.set_library_apart
        mac.set_library_apart = lambda todo: (todo, [])
        return lambda: setattr(mac, "set_library_apart", f)
    _must_fail(c_goback_leaves_library_alone, patch)


def _must_fail(check, patch):
    undo = patch()
    try:
        check()
    except AssertionError:
        return
    finally:
        undo()
    raise AssertionError("the control did not make the check fail: the check cannot fail")


def _one_delete(w):
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    w.adv(100)


def c_store_folder_link_planted_keeps_nothing():
    """a link planted where the store folder goes (a person made it before ScriptKitty used the volume): nothing is
    written through it, nothing is kept on that volume, the diary says so, a go-back names the file"""
    w = World()
    target = os.path.join(w.root, "elsewhere")
    os.makedirs(target)
    os.symlink(target, os.path.join(w.p.vol, ".scriptkitty"))
    _one_delete(w)
    rc, out = w.back("150s")
    assert os.listdir(target) == [], os.listdir(target)
    assert rc == 1 and w.read("a.txt") is None, (rc, out)
    assert any("nothing is kept on" in (r.get("note") or "") for r in w.eng.diary.read())
    w.eng.prune(w.p.now() + 10 ** 6)
    assert os.listdir(target) == [], os.listdir(target)


def c_store_folder_open_to_others_or_not_roots_refused():
    for how in ("mode", "owner", "above"):
        w = World()
        st = os.path.join(w.p.vol, ".scriptkitty")
        if how == "mode":
            os.makedirs(st)
            os.chmod(st, 0o777)
        elif how == "above":
            os.chmod(os.path.dirname(w.p.vol), 0o777)
        else:
            os.makedirs(st, 0o700)
        with (foreign(st) if how == "owner" else contextlib.nullcontext()):
            why = w.eng.store_why(w.p.vol)
        assert why, how
        assert not os.path.exists(os.path.join(st, "links")), how
    w = World()
    assert w.eng.store_why(w.p.vol) is None
    assert os.stat(os.path.join(w.p.vol, ".scriptkitty")).st_mode & 0o777 == 0o700


def c_store_on_a_disk_ignoring_owners_or_mounted_by_a_person_refused():
    for flags, owner in ((0x00200000, None), (0, os.geteuid() + 1)):
        w = World()
        w.p.mount_flags = flags
        if owner is not None:
            w.p.mount_info = lambda fd, o=owner: (o, 0)
        _one_delete(w)
        assert w.eng.store_why(w.p.vol), (flags, owner)
        assert not os.path.exists(os.path.join(w.p.vol, ".scriptkitty", "links")), (flags, owner)
        rc, out = w.back("150s")
        assert rc == 1 and w.read("a.txt") is None, (rc, out)


def _inplace_world():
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
    victim = os.path.join(w.root, "etc-victim")       # stands for /etc/sudoers
    with open(victim, "w") as f:
        f.write("root only")
    return w, victim


def c_root_goback_not_through_a_final_link():
    """root's go-back (sudo mac.py back): the person turned the file into a link to a system file; the old version
    is not written through it"""
    w, victim = _inplace_world()
    os.unlink(w.path("a.txt"))
    os.symlink(victim, w.path("a.txt"))
    rc, out = w.back("20s")
    assert open(victim).read() == "root only", out
    assert rc == 1 and "link" in out, (rc, out)


def c_root_goback_not_through_a_folder_link():
    w = World()
    w.write("d/a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("d/a.txt"))
    w.ev("d/a.txt")
    w.adv(100)
    target = os.path.join(w.root, "LaunchDaemons")
    os.makedirs(target)
    os.rename(w.path("d"), w.path("d_old"))
    os.symlink(target, w.path("d"))
    rc, out = w.back("150s")
    assert os.listdir(target) == [], os.listdir(target)
    assert rc == 1, (rc, out)


def c_root_goback_not_into_a_hard_link_of_another_owner():
    """the file is a hard link to a file someone else owns: root does not write the person's old version into it"""
    # in the kept version owner's own folder: never written into; the old version comes back as a new file of that
    # owner, renamed over the name (real Mac run 2, 21 Nov: refusing left the person's file as root's)
    w, victim = _inplace_world()
    want = w.read("a.txt")
    os.unlink(w.path("a.txt"))
    os.link(victim, w.path("a.txt"))
    with foreign(victim):
        rc, out = w.back("20s")
    assert open(victim).read() == "root only", out
    assert rc == 0 and w.read("a.txt") != "root only", (rc, out, w.read("a.txt"))
    assert os.stat(w.path("a.txt")).st_ino != os.stat(victim).st_ino, "the name still leads to the other file"
    # in a folder that is not the kept version owner's: refused, nothing written
    w, victim = _inplace_world()
    os.unlink(w.path("a.txt"))
    os.link(victim, w.path("a.txt"))
    with foreign(victim, w.home):
        rc, out = w.back("20s")
    assert open(victim).read() == "root only", out
    assert rc == 1 and "someone other than the owner" in out, (rc, out)


def c_store_copy_keeps_its_owner():
    """a copy root makes into its store (a go-back's 'now' copy, plain or through the walk without links, and a
    snapshot's temporary copy) is given to the owner of the file it was copied from, so a later undo by a person
    can tell it is not theirs"""
    w = World()
    w.write("h.txt", "someone else's")
    w.eng.walk_all()
    date = w.p.snapshot_create()
    snapcopy = os.path.join(w.p.snapdir, date, "home", "h.txt")
    now = os.path.join(w.p.vol, ".scriptkitty", "now")
    uid = os.stat(w.path("h.txt")).st_uid
    seen = []
    real = os.fchown
    os.fchown = lambda fd, u, g: seen.append(u)
    try:
        with foreign(w.path("h.txt"), snapcopy):
            w.p.copy_into(w.path("h.txt"), os.path.join(now, "c1"))
            mac.GuardedPlatform(w.p, w.home, admin=True).copy_into(w.path("h.txt"), os.path.join(now, "c2"))
            ap = mac._AdminPlatform(w.p, [w.home])
            with ap.open_snapshot({"date": date}, w.p.vol) as r:
                r.copy_out(w.path("h.txt"), os.path.join(now, "c3"))
    finally:
        os.fchown = real
    assert seen == [uid + 1] * 3, seen
    assert open(os.path.join(now, "c3")).read() == "someone else's"


# --- controls: these must be able to FAIL
def c_control_store_unchecked():
    """the store gate removed: the folder is opened by whatever the path leads to, and nothing re-checks it"""
    orig_open, orig_check = mac.Platform.open_store, mac.Store.check

    def patch():
        def blind(self, store, vol):
            os.makedirs(store, exist_ok=True)
            fd = os.open(store, os.O_RDONLY)
            return mac.Store(store, fd, (0, self.ROOT_UID)), None
        mac.Platform.open_store = blind
        mac.Store.check = lambda self: None
        def undo():
            mac.Platform.open_store, mac.Store.check = orig_open, orig_check
        return undo
    _must_fail(c_store_folder_link_planted_keeps_nothing, patch)
    _must_fail(c_store_folder_open_to_others_or_not_roots_refused, patch)
    _must_fail(c_store_on_a_disk_ignoring_owners_or_mounted_by_a_person_refused, patch)


def c_control_store_mount_and_mode_unchecked():
    orig_t, orig_ign = mac.Platform._open_trusted, mac.Platform.MNT_IGNORE_OWNERSHIP
    def any_folder():
        def opened(self, d, what, dir_fd=None):
            try:
                return os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd), None
            except OSError as e:
                return None, str(e)
        mac.Platform._open_trusted = opened
        return lambda: setattr(mac.Platform, "_open_trusted", orig_t)
    _must_fail(c_store_folder_open_to_others_or_not_roots_refused, any_folder)
    def flags_ignored():
        mac.Platform.MNT_IGNORE_OWNERSHIP = 0
        return lambda: setattr(mac.Platform, "MNT_IGNORE_OWNERSHIP", orig_ign)
    _must_fail(c_store_on_a_disk_ignoring_owners_or_mounted_by_a_person_refused, flags_ignored)


def c_control_root_goback_by_plain_path():
    orig = mac.back_core
    def patch():
        mac.back_core = mac._back_core
        return lambda: setattr(mac, "back_core", orig)
    _must_fail(c_root_goback_not_through_a_final_link, patch)
    _must_fail(c_root_goback_not_through_a_folder_link, patch)
    _must_fail(c_root_goback_not_into_a_hard_link_of_another_owner, patch)
    orig_same = mac.GuardedPlatform._same_as
    def any_owner():
        mac.GuardedPlatform._same_as = staticmethod(lambda wf, st: None)
        return lambda: setattr(mac.GuardedPlatform, "_same_as", orig_same)
    _must_fail(c_root_goback_not_into_a_hard_link_of_another_owner, any_owner)


def c_control_store_copy_owner_dropped():
    orig = mac._same_owner
    def patch():
        mac._same_owner = lambda wf, st: None
        return lambda: setattr(mac, "_same_owner", orig)
    _must_fail(c_store_copy_keeps_its_owner, patch)


def c_control_same_detects_wrong():
    """CONTROL 1: the comparison used above says False for a file that was NOT put back."""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    assert same(w, "a.txt", "v0") is False


def c_control_no_diary_no_restore():
    """CONTROL 2: the delete-then-back result comes from the diary and the link, not from the test:
    with the diary removed the same go-back restores nothing."""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    os.unlink(w.eng.diary.path)
    w.adv(100)
    rc, out = w.back("150s")
    assert w.read("a.txt") is None and "0 put back" in out, (rc, out)


def c_control_link_removed_no_restore():
    """CONTROL 3: with the kept link removed by hand the go-back names the file and exits 1."""
    w = World()
    w.write("a.txt", "v0")
    w.eng.walk_all()
    w.adv(100)
    os.unlink(w.path("a.txt"))
    w.ev("a.txt")
    ld = w.eng.links_dir(w.p.vol)
    for n in os.listdir(ld):
        os.unlink(os.path.join(ld, n))
    w.adv(100)
    rc, out = w.back("150s")
    assert rc == 1 and w.read("a.txt") is None, (rc, out)


CHECKS = [v for k, v in sorted(globals().items(), key=lambda kv: kv[1].__code__.co_firstlineno
                               if callable(kv[1]) and hasattr(kv[1], "__code__") else 0)
          if k.startswith("c_")]


def main():
    ok = fail = 0
    for fn in CHECKS:
        name = fn.__name__[2:]
        try:
            fn()
            print("ok    %s" % name)
            ok += 1
        except Exception as e:
            fail += 1
            tb = traceback.extract_tb(sys.exc_info()[2])[-1]
            print("FAIL  %s: %s %s (line %d)" % (name, type(e).__name__, str(e)[:300], tb.lineno))
    print("%d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
