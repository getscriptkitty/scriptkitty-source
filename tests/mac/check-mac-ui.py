#!/usr/bin/env python3
"""Checks for the window's socket in skd/mac.py, on a Linux machine, with a FAKE Platform.

What this covers: the framing (through the real ui/engine.py client over a real unix socket), the
answers of status/list/undo in the shapes ui/words.py reads, who sees and may undo what, a refused
caller, a request over 64 KB, the symbolic-link guard of an undo, kept content that is not the person's own
(a hard-linked system file; SUBSTITUTED: "another owner" is a fake os.fstat), root's undo not redirected by a
folder link, the struct xucred parser, and that
the check of each of those can fail (the CONTROLS at the end change the code under test and expect a
failure). What it does NOT cover (substituted): LOCAL_PEERCRED itself (the peer uid is faked; the
struct parser is checked on bytes laid out from memory), a launchd-started service, /var/run, a Mac.
A pass here is "compiles and the fake-platform checks pass", not "works on a Mac".
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SCRATCH = os.path.realpath(os.environ.get("SK_SCRATCH") or tempfile.mkdtemp(prefix="sk-macui-"))   # no link above it (a Mac's /tmp is one)
sys.path.insert(0, os.path.join(ROOT, "ui"))
spec = importlib.util.spec_from_file_location("mac", os.path.join(ROOT, "skd", "mac.py"))
mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac)
import engine   # noqa: E402  (ui/engine.py: the client the window uses)
import cat      # noqa: E402
import mac_tray # noqa: E402
import zlib
import words    # noqa: E402

os.makedirs(SCRATCH, exist_ok=True)
os.umask(0o022)                     # the store check refuses a folder above the volume that others may change
if os.stat(SCRATCH).st_mode & 0o022:
    os.chmod(SCRATCH, 0o755)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scratch_ok import stop_if_scratch_unsafe   # noqa: E402
stop_if_scratch_unsafe(SCRATCH)
RUN = tempfile.mkdtemp(prefix="run-", dir=SCRATCH)
if not os.environ.get("SK_SCRATCH"):     # our own scratch goes at exit (11-27: 225 of them filled the Pi's 4 GB /tmp)
    import atexit

    def _drop_scratch(path=SCRATCH):
        def unlock(fn, q, _e):          # a folder a case left at mode 000
            try:
                os.chmod(q if os.path.isdir(q) else os.path.dirname(q), 0o700)
                fn(q)
            except OSError:
                pass
        for d, subs, _f in os.walk(path):
            for n in subs:
                q = os.path.join(d, n)
                try:
                    if not os.path.islink(q):
                        os.chmod(q, 0o700)
                except OSError:
                    pass
        shutil.rmtree(path, onerror=unlock)
    atexit.register(_drop_scratch)
ALICE, BOB = 1001, 1002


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
        self.clock = time.time() - 5000
        self.uid = None

    def now(self):
        return self.clock

    def peer_uid(self, conn):
        return self.uid

    def volume_root(self, path):
        return self.vol

    def snapshot_create(self):
        raise OSError("no tmutil here")

    def snapshots(self):
        return []


class World:
    n = 0

    def __init__(self, watching=True):
        World.n += 1
        self.root = os.path.join(RUN, "w%d" % World.n)
        self.vol = os.path.join(self.root, "vol")
        self.alice = os.path.join(self.vol, "Users", "alice")
        self.bob = os.path.join(self.vol, "Users", "bob")
        self.other = os.path.join(self.vol, "outside")
        for d in (self.alice, self.bob, self.other):
            os.makedirs(d)
        self.p = FakePlatform(self.root)
        self.eng = mac.Engine(self.p, os.path.join(self.root, "state"),
                              [os.path.join(self.vol, "Users"), self.other], 24 * 3600)
        self.state = mac.ServiceState(self.p.now)
        self.homes = {ALICE: self.alice, BOB: self.bob}
        self.ctl = mac.Control(self.eng, self.state, home_of=lambda uid: self.homes[uid])
        self.sock = "sk.sock"       # relative to w.root (a unix socket path is limited to ~104 characters)
        self.srv = None
        self.watching = watching

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def walk(self):
        self.eng.walk_all()
        if self.watching:
            self.state.note_started()
            self.state.note_walked()

    def gone(self, path):
        """delete a file the engine has seen and tell it, a minute on"""
        self.p.clock += 60
        os.unlink(path)
        self.eng.reconcile_paths([path])

    def up(self):
        os.chdir(self.root)
        self.srv = self.ctl.start(self.sock)
        return self

    def ask(self, uid, req, timeout=20):
        self.p.uid = uid
        return engine.call(req, timeout, path=self.sock)

    def raw(self, uid, data, shut=False):
        self.p.uid = uid
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(self.sock)
        s.sendall(data)
        buf = b""
        while b"\n" not in buf:
            c = s.recv(65536)
            if not c:
                break
            buf += c
        s.close()
        return json.loads(buf.split(b"\n", 1)[0])


def three_deletes():
    """alice, bob and an outside file each deleted in their own minute; returns the World, up."""
    w = World()
    w.write(os.path.join(w.alice, "a1.txt"), "alice one")
    w.write(os.path.join(w.bob, "b1.txt"), "bob one")
    w.write(os.path.join(w.other, "o1.txt"), "outside one")
    w.walk()
    for p in (os.path.join(w.alice, "a1.txt"), os.path.join(w.bob, "b1.txt"), os.path.join(w.other, "o1.txt")):
        w.gone(p)
    w.p.clock += 600
    return w.up()


def paths_of(lst):
    return sorted(p for g in lst["groups"] for p in g["paths"])


# ---------------------------------------------------------------------------------------------
def c_status_shape_and_words():
    w = three_deletes()
    st = w.ask(0, {"cmd": "status"})
    assert st["ok"] and st["watching"] is True and st["scanning"] is False and st["version"] == mac.VERSION, st
    assert isinstance(st["since"], float) and st["held"] == [] and st["keep_hours"] == 24.0, st
    assert isinstance(st["oldest"], float) and st["protected"], st
    for left_out in ("files", "folders", "filesystems", "kept", "gaps", "databases"):
        assert left_out not in st, left_out          # the diary cannot fill these: left out, not invented
    lst = w.ask(0, {"cmd": "list", "all": True, "limit": 50})
    out = words.window(st, lst, None, w.p.now(), reach=True)
    assert out["reach"] and out["sentence"]["text"].startswith("I've recorded"), out["sentence"]
    assert out["cat"]["look"] == "asleep", out["cat"]
    ids = [ln["undo"]["request"]["id"] for ln in _lines(out)]
    assert len(ids) == 3 and all(isinstance(i, int) for i in ids), ids


def _lines(out):
    res = []
    for row in out["timeline"]:
        res.extend(row.get("lines") or [row])
    return [r for r in res if r.get("undo", {}).get("can")]


def c_list_shape():
    w = three_deletes()
    lst = w.ask(0, {"cmd": "list"})
    assert lst["ok"] and len(lst["groups"]) == 3, lst            # all=false: destructive only: all three are
    g = lst["groups"][0]
    for k in ("id", "t0", "t1", "counts", "where", "paths", "n", "destructive", "lost", "by_sk", "undone"):
        assert k in g, k
    assert g["counts"] == {"delete": 1} and g["destructive"] is True and g["undone"] is False and g["by_sk"] is False
    assert g["bytes"] == len("alice one") and g["lost"] == 0, g
    assert not any(k.startswith("_") for k in g), g
    assert [x["t1"] for x in lst["groups"]] == sorted(x["t1"] for x in lst["groups"])      # oldest first
    one = w.ask(0, {"cmd": "list", "all": True, "limit": 1})
    assert len(one["groups"]) == 1 and one["groups"][0]["id"] == lst["groups"][-1]["id"]    # the newest one
    cut = w.ask(0, {"cmd": "list", "all": True, "since": lst["groups"][1]["t1"]})
    assert len(cut["groups"]) == 2, cut
    assert w.ask(0, {"cmd": "list", "limit": "many"})["ok"] is False


def c_nonroot_sees_only_own_home():
    w = three_deletes()
    root = paths_of(w.ask(0, {"cmd": "list", "all": True}))
    assert len(root) == 3, root
    a = paths_of(w.ask(ALICE, {"cmd": "list", "all": True}))
    b = paths_of(w.ask(BOB, {"cmd": "list", "all": True}))
    assert a == [os.path.join(w.alice, "a1.txt")] and b == [os.path.join(w.bob, "b1.txt")], (a, b)
    sa = w.ask(ALICE, {"cmd": "status"})
    assert sa["protected"] == [w.alice], sa["protected"]


def c_nonroot_refused_undo_outside_home():
    w = three_deletes()
    bob_id = w.ask(BOB, {"cmd": "list", "all": True})["groups"][0]["id"]
    out_id = [g["id"] for g in w.ask(0, {"cmd": "list", "all": True})["groups"] if g["where"].startswith(w.other)][0]
    for gid in (bob_id, out_id):
        r = w.ask(ALICE, {"cmd": "undo", "id": gid})
        assert r["ok"] is False and "restored" not in r, r
    assert not os.path.exists(os.path.join(w.bob, "b1.txt")) and not os.path.exists(os.path.join(w.other, "o1.txt"))
    assert w.ask(ALICE, {"cmd": "undo", "id": "x"})["ok"] is False


def c_own_undo_puts_back_and_marks_undone():
    w = three_deletes()
    g = w.ask(ALICE, {"cmd": "list", "all": True})["groups"][0]
    r = w.ask(ALICE, {"cmd": "undo", "id": g["id"]})
    assert r["ok"] is True and r["restored"] == 1 and r["not_restored"] == [], r
    assert open(os.path.join(w.alice, "a1.txt")).read() == "alice one"
    rep = words.report(r, "undo")
    assert rep["outcome"] == "all_back" and rep["head"]["text"].startswith("Put back 1 file"), rep["head"]
    again = w.ask(ALICE, {"cmd": "list", "all": True})
    mine = [x for x in again["groups"] if not x["by_sk"]]
    assert len(mine) == 1 and mine[0]["undone"] is True, again
    assert any(x["by_sk"] for x in again["groups"]), "the put-back's own lines are listed as ours"
    assert w.ask(ALICE, {"cmd": "undo", "id": g["id"]})["ok"] is False        # not twice
    bobs = w.ask(0, {"cmd": "list", "all": True})
    assert not os.path.exists(os.path.join(w.bob, "b1.txt")) and len(bobs["groups"]) >= 3


def c_undo_last():
    w = three_deletes()
    r = w.ask(ALICE, {"cmd": "undo", "last": True})
    assert r["ok"] and os.path.exists(os.path.join(w.alice, "a1.txt")), r


def c_no_uid_refused():
    w = three_deletes()
    for req in ({"cmd": "status"}, {"cmd": "list"}, {"cmd": "undo", "id": 1}):
        r = w.ask(None, req)
        assert r["ok"] is False and r.get("denied") is True and "groups" not in r, r
    assert w.ask(777, {"cmd": "status"})["ok"] is False              # a uid with no home: refused too


def c_request_over_64k_refused():
    w = three_deletes()
    big = json.dumps({"cmd": "status", "pad": "x" * 70000}).encode() + b"\n"
    r = w.raw(0, big)
    assert r["ok"] is False and "too big" in r["say"], r
    r = w.raw(0, b"y" * 70000)                                       # no newline at all
    assert r["ok"] is False and "too big" in r["say"], r
    ok = w.raw(0, json.dumps({"cmd": "status", "pad": "x" * 30000}).encode() + b"\n")
    assert ok["ok"] is True, ok                                      # under the cap still works


def c_bad_requests_answered_in_words():
    w = three_deletes()
    for data in (b"not json\n", b"\n", b"[1,2]\n", b'{"cmd": 5}\n', b'{"cmd":"free","path":"/"}\n'):
        r = w.raw(0, data)
        assert r["ok"] is False and isinstance(r["say"], str) and r["say"], (data, r)


def c_undo_waits_for_the_first_look():
    w = World(watching=False)
    w.write(os.path.join(w.alice, "a1.txt"), "x")
    w.walk()
    w.gone(os.path.join(w.alice, "a1.txt"))
    w.up()
    st = w.ask(0, {"cmd": "status"})
    assert st["watching"] is False and st["scanning"] is True and "since" not in st, st
    g = w.ask(0, {"cmd": "list", "all": True})["groups"][0]
    r = w.ask(0, {"cmd": "undo", "id": g["id"]})
    assert r["ok"] is False and "first look" in r["say"], r
    assert words.window(st, w.ask(0, {"cmd": "list"}), None, w.p.now())["cat"]["look"] == "not_protecting"


def c_symlink_swap_is_not_followed():
    w = World()
    d = os.path.join(w.alice, "d")
    target = os.path.join(w.other, "target")
    os.makedirs(target)
    w.write(os.path.join(d, "f.txt"), "secret old")
    w.walk()
    w.gone(os.path.join(d, "f.txt"))
    os.rename(d, d + "_old")                       # the user swaps the folder for a link to elsewhere
    os.symlink(target, d)
    w.up()
    g = w.ask(ALICE, {"cmd": "list", "all": True})["groups"][0]
    r = w.ask(ALICE, {"cmd": "undo", "id": g["id"]})
    assert r["ok"] is False and r["restored"] == 0 and len(r["not_restored"]) == 1, r
    assert os.listdir(target) == [], os.listdir(target)           # nothing was written through the link
    assert "inside your own folder" in r["not_restored"][0]["why"], r


def _guard_world():
    w = World()
    d = os.path.join(w.alice, "d")
    target = os.path.join(w.other, "target")
    os.makedirs(d)
    os.makedirs(target)
    src = os.path.join(w.other, "kept-old.txt")      # stands in for a copy in the root-only store
    w.write(src, "old text")
    return w, d, target, src, mac.GuardedPlatform(w.p, w.alice)


def c_swap_after_the_folder_was_opened():
    """the race the old guard left open: the folder is swapped for a link AFTER the guard looked"""
    w, d, target, src, gp = _guard_world()
    real_dir = mac.GuardedPlatform._dir
    swapped = []
    def racing(self, dd, make=False, mode=0o755):
        fd = real_dir(self, dd, make, mode)
        if os.path.normpath(dd) == d and not swapped:
            os.rename(d, d + "_real")                  # the user wins the race: the folder becomes a link
            os.symlink(target, d)
            swapped.append(1)
        return fd
    mac.GuardedPlatform._dir = racing
    try:
        gp.link(src, os.path.join(d, "f.tmp"))         # held folder: lands in the real folder
        refused = 0
        for step in (lambda: gp.replace(os.path.join(d, "f.tmp"), os.path.join(d, "f.txt")),
                     lambda: gp.copy_into(src, os.path.join(d, "g.txt"))):
            try:
                step()
            except PermissionError:
                refused += 1
            except OSError:
                pass
    finally:
        mac.GuardedPlatform._dir = real_dir
    assert swapped and os.listdir(target) == [], os.listdir(target)    # nothing went through the link
    assert os.listdir(d + "_real") == ["f.tmp"], os.listdir(d + "_real")
    assert refused == 2, "the steps after the swap should be refused as a link in the way"


def c_link_as_the_file_is_not_written_or_read():
    w, d, target, src, gp = _guard_world()
    victim = os.path.join(target, "victim.txt")
    w.write(victim, "not yours")
    f = os.path.join(d, "f.txt")
    os.symlink(victim, f)
    for step in (lambda: gp.write_in_place(src, f),
                 lambda: gp.copy_into(f, os.path.join(w.other, "store-copy")),
                 lambda: gp.copy_into(src, f)):
        try:
            step()
        except PermissionError:
            pass
    assert open(victim).read() == "not yours"
    assert not os.path.exists(os.path.join(w.other, "store-copy")), "read through the link into the store"
    assert not os.path.islink(f) or open(victim).read() == "not yours"


def c_guard_plain_steps_still_work():
    w, d, target, src, gp = _guard_world()
    f = os.path.join(d, "sub", "f.txt")
    gp.makedirs(os.path.dirname(f), 0o755)
    gp.copy_into(src, f + ".tmp")
    gp.replace(f + ".tmp", f)
    assert open(f).read() == "old text"
    w.write(src, "newer")
    gp.write_in_place(src, f)
    assert open(f).read() == "newer"
    gp.link(f, os.path.join(w.other, "store-link"))
    assert os.stat(f).st_ino == os.stat(os.path.join(w.other, "store-link")).st_ino
    gp.unlink(f)
    assert not os.path.exists(f)


def _snap_world(plant):
    """alice's d/n.txt read back out of a snapshot; plant: in the snapshot, d is a link to a folder on the live disk
    (made before the snapshot was taken) holding a secret n.txt. Returns (what landed in the store, the refusal)."""
    import shutil
    w, d, target, src, gp = _guard_world()
    f = os.path.join(d, "n.txt")
    w.write(f, "now")
    snapd = os.path.join(w.root, "snap")
    shome = os.path.join(snapd, os.path.relpath(w.alice, w.vol))
    w.write(os.path.join(shome, "d", "n.txt"), "old text")
    w.write(os.path.join(target, "n.txt"), "secret")
    if plant:
        shutil.rmtree(os.path.join(shome, "d"))
        os.symlink(target, os.path.join(shome, "d"))

    class R:                                              # the plain reader: it opens the path as given
        def src_of(s, path):
            return os.path.join(snapd, os.path.relpath(path, w.vol))

        def copy_out(s, path, dest):
            shutil.copyfile(s.src_of(path), dest)

    @contextlib.contextmanager
    def fake_open(snap, vol):
        yield R()
    w.p.open_snapshot = fake_open
    dest = os.path.join(w.other, "snap-out")
    try:
        with gp.open_snapshot({"date": "1"}, w.vol) as r:
            r.copy_out(f, dest)
    except PermissionError as e:
        return (open(dest).read() if os.path.exists(dest) else None), e
    return open(dest).read(), None


def c_snapshot_read_without_links():
    """a clean snapshot gives the old text; a link kept in the snapshot is not followed onto the live disk"""
    got, err = _snap_world(False)
    assert err is None and got == "old text", (got, err)
    got, err = _snap_world(True)
    assert got != "secret", "the live file behind the link was read"
    assert err is not None and "link" in str(err), err


def c_not_their_file_is_not_written_or_read():
    """a file in the home that is not the person's own (a hard link to a system file) is neither written in place
    nor read for them; their own file still is"""
    w, d, target, src, gp = _guard_world()
    f = os.path.join(d, "x.txt")
    w.write(f, "mine")
    gp.write_in_place(src, f)
    assert open(f).read() == "old text"
    w.write(f, "mine")
    uid = os.stat(w.alice).st_uid
    gp._owner = lambda: (uid + 1, 0)                     # the file now belongs to someone else
    for step in (lambda: gp.write_in_place(src, f), lambda: gp.copy_into(f, os.path.join(w.other, "kept"))):
        try:
            step()
            raise AssertionError("a file that is not theirs was used")
        except PermissionError as e:
            assert "not your own" in str(e), e
    assert open(f).read() == "mine" and not os.path.exists(os.path.join(w.other, "kept"))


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


def c_undo_does_not_hand_over_a_linked_system_file():
    """the read-side hard link: alice links a file she cannot read (here: owned by another uid) into her home, the
    watcher keeps it, she deletes her link and undoes. The kept file is not put back into her home; her own
    deleted file in the same change still is."""
    w = World()
    secret = os.path.join(w.other, "master.passwd")
    w.write(secret, "secret")
    os.link(secret, os.path.join(w.alice, "s.txt"))
    w.write(os.path.join(w.alice, "own.txt"), "own")
    w.walk()
    w.p.clock += 60
    os.unlink(os.path.join(w.alice, "s.txt"))
    os.unlink(os.path.join(w.alice, "own.txt"))
    w.eng.reconcile_paths([os.path.join(w.alice, "s.txt"), os.path.join(w.alice, "own.txt")])
    w.up()
    g = w.ask(ALICE, {"cmd": "list", "all": True})["groups"][-1]
    with foreign(secret):
        r = w.ask(ALICE, {"cmd": "undo", "id": g["id"]})
    assert not os.path.exists(os.path.join(w.alice, "s.txt")), "the kept system file was put into her home"
    assert open(os.path.join(w.alice, "own.txt")).read() == "own", r
    assert r["ok"] is False and len(r["not_restored"]) == 1, r
    assert "not your own" in r["not_restored"][0]["why"] and "sudo sk undo" in r["not_restored"][0]["why"], r


def c_kept_copy_not_theirs_is_not_written_into_the_home():
    """a kept copy in the store that is not the person's (a 'now' copy root made of a system file hard-linked in
    the home) is not written into the person's file, or made as a new one; her own kept copy still is"""
    w, d, target, src, gp = _guard_world()
    f = os.path.join(d, "x.txt")
    w.write(f, "mine")
    with foreign(src):
        for step in (lambda: gp.write_in_place(src, f), lambda: gp.copy_into(src, os.path.join(d, "new.txt"))):
            try:
                step()
                raise AssertionError("a kept copy that is not hers was put into her home")
            except PermissionError as e:
                assert "not your own" in str(e), e
    assert open(f).read() == "mine" and not os.path.exists(os.path.join(d, "new.txt"))
    gp.write_in_place(src, f)
    assert open(f).read() == "old text"


def c_root_undo_not_redirected_by_a_folder_link():
    """root asks the window to undo alice's change; she has turned the folder into a link to a system folder"""
    w = World()
    d = os.path.join(w.alice, "d")
    target = os.path.join(w.other, "LaunchDaemons")
    os.makedirs(target)
    w.write(os.path.join(d, "f.plist"), "hers")
    w.walk()
    w.gone(os.path.join(d, "f.plist"))
    os.rename(d, d + "_old")
    os.symlink(target, d)
    w.up()
    g = w.ask(0, {"cmd": "list", "all": True})["groups"][-1]
    r = w.ask(0, {"cmd": "undo", "id": g["id"]})
    assert os.listdir(target) == [], os.listdir(target)
    assert r["ok"] is False and r["restored"] == 0, r


def c_netting_and_grouping():
    w = World()
    w.walk()
    a = os.path.join(w.alice, "tmp.txt")
    w.write(a, "x")
    w.eng.reconcile_paths([a])
    w.p.clock += 1
    os.unlink(a)
    w.eng.reconcile_paths([a])                       # made and removed inside one change: nothing to show
    keep = os.path.join(w.alice, "keep.txt")
    w.p.clock += 60
    w.write(keep, "k")
    w.eng.reconcile_paths([keep])
    w.write(os.path.join(w.alice, "k2.txt"), "k")
    w.eng.reconcile_paths([os.path.join(w.alice, "k2.txt")])
    w.up()
    gs = w.ask(ALICE, {"cmd": "list", "all": True})["groups"]
    assert len(gs) == 1 and gs[0]["counts"] == {"create": 2} and gs[0]["destructive"] is False, gs
    assert w.ask(ALICE, {"cmd": "list"})["groups"] == []              # all=false hides non-destructive


def c_denied_places_named_to_their_owner_only():
    w = three_deletes()
    w.eng.denied.update([os.path.join(w.alice, "Documents"), os.path.join(w.bob, "Documents")])
    sa = w.ask(ALICE, {"cmd": "status"})
    assert [x["path"] for x in sa["not_kept"]] == [os.path.join(w.alice, "Documents")] and sa["not_kept_hidden"] == 1, sa
    assert len(w.ask(0, {"cmd": "status"})["not_kept"]) == 2
    import cat
    assert cat.look(sa, [], [], reach=True)["look"] == "not_protecting"


def c_diary_tail_reads_only_whole_lines():
    w = World()
    path = w.eng.diary.path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    t = w.p.now()
    with open(path, "w") as f:
        f.write(json.dumps({"n": 0, "t": t - 7200, "op": "mark"}) + "\n"        # older than the keep time
                + json.dumps({"n": 1, "t": t, "op": "mark"}) + "\n" + '{"n": 2, "t": ')
    tail = mac.DiaryTail(path, 3600, w.p.now)
    assert [r["n"] for r in tail.records()] == [1]
    with open(path, "a") as f:
        f.write('%s}\n' % t)
    assert [r["n"] for r in tail.records()] == [1, 2]
    with open(path, "a") as f:
        f.write(json.dumps({"n": 3, "t": t, "op": "mark"}) + "\n")
    assert [r["n"] for r in tail.records()] == [1, 2, 3]


def c_window_own_files_not_watched():
    w = World()
    assert w.eng.skip("/Users/a/Library/Application Support/ScriptKitty/window/url") is True
    assert w.eng.skip("/Users/a/Library/Caches/x") is True
    assert w.eng.skip("/Users/a/Library/Application Support/Other/x") is False
    assert w.eng.skip("/Users/a/Documents/ScriptKitty/notes.txt") is False


def c_xucred_parser():
    good = struct.pack("=IIh", 0, 501, 3) + b"\0" * 80
    assert mac.parse_xucred(good) == 501
    assert mac.parse_xucred(struct.pack("=IIh", 1, 501, 3)) is None       # another layout version: refuse
    assert mac.parse_xucred(struct.pack("=IIh", 0, 501, 99)) is None
    assert mac.parse_xucred(b"\0" * 6) is None and mac.parse_xucred(None) is None


def c_real_platform_peer_uid_on_this_machine():
    """The Linux branch of Platform.peer_uid on a real socket pair: it returns this process's own uid."""
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        assert mac.Platform().peer_uid(a) == os.getuid()
    finally:
        a.close()
        b.close()
    assert mac.Platform().peer_uid(object()) is None


def c_cli_window_refuses_root_and_missing_ui():
    real, err = os.geteuid, sys.stderr
    sys.stderr = open(os.devnull, "w")
    try:
        os.geteuid = lambda: 0
        assert mac.cmd_window("/nowhere/mac.py") == 2
        os.geteuid = lambda: 1000
        assert mac.cmd_window(os.path.join(RUN, "no-ui-here", "mac.py")) == 1
    finally:
        os.geteuid = real
        sys.stderr = err



# --- the cat in the menu bar (ui/mac_tray.py); the JXA child is replaced by a fake osascript
def decode_png(b):
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(b):
        n = struct.unpack(">I", b[pos:pos + 4])[0]
        tag, data = b[pos + 4:pos + 8], b[pos + 8:pos + 8 + n]
        assert struct.unpack(">I", b[pos + 8 + n:pos + 12 + n])[0] == zlib.crc32(tag + data) & 0xFFFFFFFF
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", data[:10])
            assert (depth, ctype) == (8, 6)
        elif tag == b"IDAT":
            idat += data
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride = w * 4 + 1
    assert all(raw[y * stride] == 0 for y in range(h))
    return w, h, lambda x, y: tuple(raw[y * stride + 1 + x * 4:y * stride + 5 + x * 4])


def c_svg_drawn_to_png():
    svg = open(os.path.join(ROOT, "ui", "web", "looks", "tray", "dark", "scriptkitty-asleep.svg")).read()
    data, (w, h) = mac_tray.svg_to_png(svg)
    assert (w, h) == (88, 88)
    pw, ph, px = decode_png(data)
    assert (pw, ph) == (88, 88)
    # the first path of that file is  fill #FF8BE6  M19 0h3v1h-3z : cells x 19..21, y 0, drawn 4 px each
    assert px(19 * 4, 0) == (255, 139, 230, 255) and px(21 * 4 + 3, 3) == (255, 139, 230, 255)
    assert px(0, 0)[3] == 0 and px(18 * 4 + 3, 0)[3] == 0 and px(19 * 4, 4)[3] == 0     # transparent around it
    try:
        from PIL import Image
    except ImportError:
        print("      (PIL not installed: the PNG was decoded by the check's own reader only)")
        return
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    assert im.size == (88, 88) and im.getpixel((19 * 4, 0)) == (255, 139, 230, 255) and im.getpixel((0, 0))[3] == 0
    for kind in ("dark", "light"):
        for look in cat.LOOKS:
            f = os.path.join(ROOT, "ui", "web", "looks", "tray", kind, "scriptkitty-%s.svg" % look.replace("_", "-"))
            d, _ = mac_tray.svg_to_png(open(f).read())
            assert Image.open(io.BytesIO(d)).convert("RGBA").getbbox() is not None, f      # something is drawn


def c_svg_not_understood_is_refused():
    for bad in ('<svg viewBox="0 0 4 4"><path fill="#000000" d="M0 0L3 3z"/></svg>', '<svg><path fill="#000000" d="M0 0h1z"/></svg>',
                '<svg viewBox="0 0 4 4"></svg>'):
        try:
            mac_tray.svg_to_png(bad)
        except ValueError:
            continue
        raise AssertionError("accepted: " + bad)


def c_tray_look_from_the_socket():
    w = three_deletes()
    os.environ["SK_SOCK"] = w.sock
    try:
        w.p.uid = ALICE
        assert mac_tray.read_look()["look"] == "asleep"
        # a change made right now: the cat is awake
        w.p.clock = time.time()
        f = os.path.join(w.alice, "new.txt")
        w.write(f, "x")
        w.eng.reconcile_paths([f])
        lk = mac_tray.read_look()
        assert lk["look"] == "watching", lk
        os.environ["SK_SOCK"] = "nothing-listens-here.sock"
        assert mac_tray.read_look()["look"] == "not_protecting"      # no answer: never a sleeping cat
    finally:
        os.environ.pop("SK_SOCK", None)


def _fake(mode, out):
    """A stand-in for `osascript -l JavaScript FILE STATEFILE`: acts like the child in one of three ways."""
    path = os.path.join(RUN, "fake-osascript-%s" % mode)
    body = {
        "click": "print('open', flush=True); time.sleep(0.4); shutil.copy(state, %r); print('quit', flush=True)" % out,
        "fail": "sys.stderr.write('execution error: no display (-1)\\n'); sys.exit(1)",
    }[mode]
    with open(path, "w") as f:
        f.write("#!/usr/bin/env python3\nimport shutil, sys, time\nstate = sys.argv[-1]\nassert sys.argv[1:3] == ['-l', 'JavaScript']\n"
                "time.sleep(0.2)\n" + body + "\n")
    os.chmod(path, 0o755)
    return path


def _quiet_run(c, looks, poll=0.1):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = c.run(poll=poll, looks=looks)
    return rc, err.getvalue()


def c_tray_child_clicks_and_state_file():
    out = os.path.join(RUN, "state-seen.json")
    marker = os.path.join(RUN, "window-opened")
    win = os.path.join(RUN, "fake-window.py")
    with open(win, "w") as f:
        f.write("open(%r, 'w').write('yes')\n" % marker)
    old = mac_tray.WINDOW_PY
    mac_tray.WINDOW_PY = win
    try:
        c = mac_tray.MacCat(work=tempfile.mkdtemp(prefix="cat-", dir=RUN), osascript=_fake("click", out))
        rc, err = _quiet_run(c, lambda: cat.look({"ok": True, "watching": True}, [], [], reach=True))
    finally:
        mac_tray.WINDOW_PY = old
    assert rc == 0, (rc, err)
    for _ in range(50):
        if os.path.exists(marker):
            break
        time.sleep(0.1)
    assert open(marker).read() == "yes", "Open ScriptKitty did not run window.py"
    st = json.load(open(out))
    assert st["v"] == 1 and abs(st["t"] - time.time()) < 60 and st["look"] == "asleep", st
    assert st["tooltip"].startswith("ScriptKitty: Asleep. ") and st["line"].startswith("Asleep. "), st
    assert st["image"] is None or st["image"].endswith("-asleep.png"), st
    assert not os.path.exists(c.work), "the private folder was left behind"


def c_tray_image_in_state_is_a_png():
    c = mac_tray.MacCat(work=tempfile.mkdtemp(prefix="cat-", dir=RUN), osascript="unused")
    st = c.write_state(cat.look(None, [], [], reach=False), kind="dark")
    assert st["image"] and os.path.basename(st["image"]) == "dark-not_protecting.png", st
    w, h, _ = decode_png(open(st["image"], "rb").read())
    assert (w, h) == (88, 88)
    assert oct(os.stat(c.work).st_mode & 0o777) == "0o700" and oct(os.stat(c.state_file).st_mode & 0o777) == "0o600"
    shutil.rmtree(c.work)


def c_tray_v_changes_only_with_the_look():
    c = mac_tray.MacCat(work=tempfile.mkdtemp(prefix="cat-", dir=RUN), osascript="unused")
    a = cat.look({"ok": True, "watching": True}, [], [], reach=True)
    b = cat.look(None, [], [], reach=False)
    v = [c.write_state(x, kind="dark")["v"] for x in (a, a, b, b, a)]
    assert v == [1, 1, 2, 2, 3], v
    shutil.rmtree(c.work)


def c_tray_osascript_missing_or_failing_is_a_plain_sentence():
    look = lambda: cat.look(None, [], [], reach=False)
    c = mac_tray.MacCat(work=tempfile.mkdtemp(prefix="cat-", dir=RUN), osascript=os.path.join(RUN, "no-such-osascript"))
    rc, err = _quiet_run(c, look)
    assert rc == 1 and "could not be shown in the menu bar" in err and "keeps protecting" in err, (rc, err)
    c = mac_tray.MacCat(work=tempfile.mkdtemp(prefix="cat-", dir=RUN), osascript=_fake("fail", ""))
    rc, err = _quiet_run(c, look)
    assert rc == 1 and "osascript said: execution error: no display" in err, (rc, err)
    assert not os.path.exists(c.work)


def c_tray_main_refuses_root():
    real = os.geteuid
    err = io.StringIO()
    try:
        os.geteuid = lambda: 0
        with contextlib.redirect_stderr(err):
            assert mac_tray.main([]) == 2
    finally:
        os.geteuid = real
    assert "not as root" in err.getvalue()


def c_jxa_syntax_if_node():
    js = os.path.join(ROOT, "ui", "mac_tray.js")
    if not shutil.which("node"):
        print("      (node is not installed: the JXA file was NOT syntax-checked)")
        return
    assert os.path.isfile(js), js
    src = open(js).read()
    wrapped = os.path.join(RUN, "jxa-wrapped.js")
    with open(wrapped, "w") as f:
        f.write("(function (ObjC, $, Application, NSApplication) {\n" + src + "\n});\n")
    r = subprocess.run(["node", "--check", wrapped], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:500]


def r2w(r):
    """gate R2 (11-27): no snapshot of ours at or before the time, so the go-back cannot look for files lost with no line: the reply is ok False with NOT CHECKED in its steps, and nothing was left unrestored."""
    return (r.get("ok") is False and r.get("not_restored") == []
            and any("NOT CHECKED: no snapshot of ours" in x for x in r.get("steps") or []))


def c_back_to_a_time_puts_back_only_mine():
    """the window's go-back: a bookmark first, then back to a time; alice's file only, never bob's or outside"""
    w = three_deletes()
    m = w.ask(ALICE, {"cmd": "mark"})
    assert m["ok"] is True and isinstance(m["mark"], int), m
    req = {"cmd": "back", "t": w.p.now() - 100000}
    r = w.ask(ALICE, req)
    assert r2w(r) and r["restored"] == 1, r
    assert open(os.path.join(w.alice, "a1.txt")).read() == "alice one"
    assert not os.path.exists(os.path.join(w.bob, "b1.txt")) and not os.path.exists(os.path.join(w.other, "o1.txt"))
    rep = words.report(r, "back", before_mark=m["mark"], request=req)
    # this fake takes no snapshots, so the look for files lost with no line could not be done (gate R2, 11-27): the
    # window never says all back then, and says so in its own sentence, not "Not everything could be put back"
    assert rep["outcome"] == "partly" and not rep["left_out"] and [x["text"] for x in rep["lines"]] == [
        "Everything I had a record of is back, but not every place could be checked: read the lines below."], rep


def c_back_to_a_bookmark_and_one_folder():
    w = three_deletes()
    m = w.ask(0, {"cmd": "mark"})["mark"]
    w.write(os.path.join(w.alice, "keep", "k.txt"), "kept text")
    w.write(os.path.join(w.alice, "z.txt"), "zed")
    w.walk()
    w.gone(os.path.join(w.alice, "keep", "k.txt"))
    w.gone(os.path.join(w.alice, "z.txt"))
    r = w.ask(0, {"cmd": "back", "mark": m, "only": os.path.join(w.alice, "keep")})
    assert r2w(r) and r["restored"] == 1, r
    assert open(os.path.join(w.alice, "keep", "k.txt")).read() == "kept text"
    assert not os.path.exists(os.path.join(w.alice, "z.txt"))           # outside "only": left as it is
    assert not os.path.exists(os.path.join(w.alice, "a1.txt"))          # before the bookmark: left as it is


def _library_deletes():
    w = World()
    w.write(os.path.join(w.alice, "a1.txt"), "alice one")
    w.write(os.path.join(w.alice, "Library", "AddressBook", "ab.plist"), "macos v0")
    w.walk()
    w = w.up()
    m = w.ask(0, {"cmd": "mark"})["mark"]
    w.gone(os.path.join(w.alice, "a1.txt"))
    w.gone(os.path.join(w.alice, "Library", "AddressBook", "ab.plist"))
    w.p.clock += 60
    return w, m


def c_window_goback_leaves_library_alone():
    """the window's "Go back to here" uses the same back() (exam 21 Nov, finding 7): ~/Library is left as it is and
    the reply says so in words the window shows; asked with library, it is put back too"""
    users = mac.USERS
    try:
        w, m = _library_deletes()
        mac.USERS = os.path.join(w.vol, "Users")
        r = w.ask(0, {"cmd": "back", "mark": m})
        assert r2w(r) and r["restored"] == 1, r
        assert not os.path.exists(os.path.join(w.alice, "Library", "AddressBook", "ab.plist")), r
        lib = [x for x in r.get("left") or [] if x.get("kind") == "library"]
        assert lib and lib[0]["count"] == 1 and "~/Library" in lib[0]["say"], r
        rep = words.report(r, "back", before_mark=m, request={"cmd": "back", "mark": m})
        assert any("~/Library" in x["sentence"]["text"] for x in rep["left_alone"]), rep
        w, m = _library_deletes()
        mac.USERS = os.path.join(w.vol, "Users")
        r = w.ask(0, {"cmd": "back", "mark": m, "library": True})
        assert r2w(r) and r["restored"] == 2 and not r.get("left"), r
    finally:
        mac.USERS = users


def c_control_window_goback_library_check_can_fail():
    f = mac.set_library_apart
    mac.set_library_apart = lambda todo: (todo, [])
    try:
        c_window_goback_leaves_library_alone()
    except AssertionError:
        return
    finally:
        mac.set_library_apart = f
    raise AssertionError("the control did not make the check fail")


def c_no_snapshots_said_up_front_until_one_works():
    """real Mac runs 2-9 (21 Nov): no snapshot was ever taken, and nothing said so before a person's own edit could not
    be put back (exam 21 Nov, finding 2). Now the first look tries one; while they fail, status, the notebook and the
    room's standing line say so; once one is taken, the line goes. SUBSTITUTED: tmutil (this FakePlatform raises)."""
    import server
    w = World()
    w.write(os.path.join(w.alice, "a1.txt"), "alice one")
    w.walk()
    assert w.eng.first_snapshot() is None
    w.up()
    st = w.ask(ALICE, {"cmd": "status"})
    ns = st.get("no_snapshots")
    assert isinstance(ns, dict) and "edits made inside files can't be undone" in ns["say"], st
    assert any("snapshots" in x["text"] and x["tone"] == "alarm" for x in words.notices(st)), words.notices(st)
    old = os.environ.get("SK_SOCK")
    os.environ["SK_SOCK"] = w.sock
    try:
        room = server.App(os.path.join(ROOT, "ui", "web")).room()
    finally:
        os.environ.pop("SK_SOCK") if old is None else os.environ.__setitem__("SK_SOCK", old)
    head = room.get("headline") or {}
    assert head.get("short") == words.ROOM_SHORT["no_snapshots"], room.get("headline")
    out = io.StringIO()
    mac.cmd_status(w.eng, out)
    assert "isn't letting me take snapshots" in out.getvalue(), out.getvalue()
    # CONTROL: once a snapshot is taken, nothing more is said
    w.p.snapshot_create = lambda: "%d" % w.p.now()
    w.p.snapshots = lambda: []
    w.p.clock += 10
    w.eng.take_snapshot(why="test")
    assert "no_snapshots" not in w.ask(ALICE, {"cmd": "status"}), "still said after a snapshot was taken"


def c_show_and_held():
    w = three_deletes()
    gid = w.ask(ALICE, {"cmd": "list", "all": True})["groups"][0]["id"]
    r = w.ask(ALICE, {"cmd": "show", "id": gid})
    assert r["ok"] and [e["path"] for e in r["entries"]] == [os.path.join(w.alice, "a1.txt")], r
    assert r["entries"][0]["op"] == "delete" and set(r["entries"][0]) <= {"n", "t", "op", "path", "to", "size"}, r
    sw = words.show_words(r)
    assert sw["ok"] and len(sw["entries"]) == 1, sw
    bob_id = w.ask(BOB, {"cmd": "list", "all": True})["groups"][0]["id"]
    assert w.ask(ALICE, {"cmd": "show", "id": bob_id})["ok"] is False          # not hers: not shown
    assert w.ask(ALICE, {"cmd": "held"}) == {"ok": True, "held": []}


def c_back_bad_requests_answered_in_words():
    w = three_deletes()
    for req in ({"cmd": "back"}, {"cmd": "back", "t": True}, {"cmd": "back", "t": "10m"},
                {"cmd": "back", "mark": 999}, {"cmd": "back", "mark": "m1"},
                {"cmd": "back", "t": 1, "only": "relative/path"}):
        r = w.ask(ALICE, req)
        assert r["ok"] is False and isinstance(r["say"], str) and r["say"] and "restored" not in r, (req, r)
    assert not os.path.exists(os.path.join(w.alice, "a1.txt"))


# --- controls: each of these changes the code under test and expects the check above to FAIL
def _must_fail(check, patch):
    undo = patch()
    try:
        check()
    except AssertionError:
        return
    finally:
        undo()
    raise AssertionError("the control did not make the check fail: the check cannot fail")


def c_control_scope_all_root():
    orig = mac.Control.scope
    def patch():
        mac.Control.scope = lambda self, uid: ((lambda r: True), None) if isinstance(uid, int) else None
        return lambda: setattr(mac.Control, "scope", orig)
    _must_fail(c_nonroot_sees_only_own_home, patch)


def c_control_back_scope_all_root():
    orig = mac.Control.scope
    def patch():
        mac.Control.scope = lambda self, uid: ((lambda r: True), None) if isinstance(uid, int) else None
        return lambda: setattr(mac.Control, "scope", orig)
    _must_fail(c_back_to_a_time_puts_back_only_mine, patch)


def c_control_back_only_ignored():
    orig = mac.inside_home
    def patch():
        mac.inside_home = lambda home, path: True
        return lambda: setattr(mac, "inside_home", orig)
    _must_fail(c_back_to_a_bookmark_and_one_folder, patch)


def c_control_no_guard():
    orig = mac.GuardedPlatform.DIRF
    def patch():
        mac.GuardedPlatform.DIRF = os.O_RDONLY | os.O_DIRECTORY          # follows links again
        return lambda: setattr(mac.GuardedPlatform, "DIRF", orig)
    _must_fail(c_symlink_swap_is_not_followed, patch)
    _must_fail(c_swap_after_the_folder_was_opened, patch)
    _must_fail(c_snapshot_read_without_links, patch)


def c_control_snapshot_and_owner():
    orig_open, orig_theirs = mac.GuardedPlatform.open_snapshot, mac.GuardedPlatform._theirs
    def plain():
        mac.GuardedPlatform.open_snapshot = lambda self, s, v: self._p.open_snapshot(s, v)
        return lambda: setattr(mac.GuardedPlatform, "open_snapshot", orig_open)
    _must_fail(c_snapshot_read_without_links, plain)
    def any_owner():
        mac.GuardedPlatform._theirs = lambda self, fd, what: None
        return lambda: setattr(mac.GuardedPlatform, "_theirs", orig_theirs)
    _must_fail(c_not_their_file_is_not_written_or_read, any_owner)


def c_control_kept_content_owner_unchecked():
    """the old guard: only files read from the home were checked, never what came out of the store"""
    orig_theirs, orig_kept = mac.GuardedPlatform._theirs, mac.GuardedPlatform._kept_theirs
    def home_only():
        mac.GuardedPlatform._theirs = lambda self, fd, what: orig_theirs(self, fd, what) if what == "that file" else None
        return lambda: setattr(mac.GuardedPlatform, "_theirs", orig_theirs)
    _must_fail(c_undo_does_not_hand_over_a_linked_system_file, home_only)
    _must_fail(c_kept_copy_not_theirs_is_not_written_into_the_home, home_only)
    def no_link_check():
        mac.GuardedPlatform._kept_theirs = lambda self, path: None
        return lambda: setattr(mac.GuardedPlatform, "_kept_theirs", orig_kept)
    _must_fail(c_undo_does_not_hand_over_a_linked_system_file, no_link_check)


def c_control_root_undo_by_plain_path():
    orig = mac.back_core
    def patch():
        mac.back_core = mac._back_core
        return lambda: setattr(mac, "back_core", orig)
    _must_fail(c_root_undo_not_redirected_by_a_folder_link, patch)


def c_control_no_uid_trusted():
    orig = mac.Control.scope
    def patch():
        mac.Control.scope = lambda self, uid: ((lambda r: True), None)
        return lambda: setattr(mac.Control, "scope", orig)
    _must_fail(c_no_uid_refused, patch)


def c_control_cap_removed():
    orig = mac.MAX_REQ
    def patch():
        mac.MAX_REQ = 1 << 30
        return lambda: setattr(mac, "MAX_REQ", orig)
    _must_fail(c_request_over_64k_refused, patch)


def c_control_xucred_version_ignored():
    orig = mac.parse_xucred
    def patch():
        mac.parse_xucred = lambda b: struct.unpack("=IIh", bytes(b[:10]))[1] if len(b) >= 10 else None
        return lambda: setattr(mac, "parse_xucred", orig)
    _must_fail(c_xucred_parser, patch)


def c_control_svg_colour_ignored():
    orig = mac_tray.svg_rects
    def patch():
        mac_tray.svg_rects = lambda svg: ([(x, y, w, h, (0, 0, 0)) for x, y, w, h, _ in orig(svg)[0]], orig(svg)[1])
        return lambda: setattr(mac_tray, "svg_rects", orig)
    _must_fail(c_svg_drawn_to_png, patch)


def c_control_state_always_new():
    orig = mac_tray.MacCat.write_state
    def patch():
        def bump(self, look, kind=None):
            self.last = None
            return orig(self, look, kind)
        mac_tray.MacCat.write_state = bump
        return lambda: setattr(mac_tray.MacCat, "write_state", orig)
    _must_fail(c_tray_v_changes_only_with_the_look, patch)


def c_control_failure_not_reported():
    orig = mac_tray.MacCat.why_it_failed
    def patch():
        mac_tray.MacCat.why_it_failed = lambda self: ""
        return lambda: setattr(mac_tray.MacCat, "why_it_failed", orig)
    _must_fail(c_tray_osascript_missing_or_failing_is_a_plain_sentence, patch)


def c_control_words_sees_a_wrong_shape():
    """the headline check is not satisfied by any answer: a list with no groups gives another sentence"""
    w = three_deletes()
    st = w.ask(0, {"cmd": "status"})
    out = words.window(st, {"ok": True, "groups": []}, None, w.p.now())
    assert not out["sentence"]["text"].startswith("I've recorded"), out["sentence"]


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
