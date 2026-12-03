#!/usr/bin/env python3
"""Linux engine, the walk-skips VM gate's finding (2 Dec, from-pi/walkskips-gate-20261202.md, Verdict 1): something
mounted over a folder that holds files (`mount --bind c a`, or c propagated onto a by a stacked shared bind), the
service started again while it was covered, a bookmark, an umount, then a go-back to that bookmark: rc 0,
restored=0 removed=2002, and a/ empty, though a's 2,000 files were on disk the whole time.  The first look after the
start could not see under the mount, so gap_pass wrote a's files down as deleted (2,000 delete and 2 rmdir lines),
and the next look after the umount wrote them down as made again.

Now gap_pass keeps what it knew under a covered folder as it was (carry_covered): not looked at, not gone.

g1  covered, first look after a start: no line about anything under a/ (no delete, no rmdir)
g2  covered: every name we knew under a/ is still in the maps, with the same handle (so a save keeps them)
g3  the check is not blind: a file really removed while the service was stopped, outside a/, is still written
    down as deleted by that same pass
g4  after the umount, the next first look: no line about anything under a/ (no create, no delete)
g5  the propagated shape: a/ covered through a peer of a shared bind (the gate's stacked shared), g1 and g2 hold
g6  a different disk (a memory disk) over a/: no line about anything under a/, and its names are kept
c1  (control of the setup) with the cover in place a/ shows c/'s files (the disk), and the walk itself learns no
    name under a/ (read before gap_pass: after it the maps hold a/'s old names on purpose, g2)
c2  after the gap pass a/ holds no name it did not hold before: none of c/'s files are learned as a/'s

Runs on the Pi, no VM: in a mount namespace of its own (and a user namespace when not root), so no mount is ever
seen outside this check.  SKIP when this place gives no namespaces.  g5 and g6 SKIP alone (with the reason) when the
namespace refuses a shared bind or a memory disk.
REAL: skd/daemon.py scan_dir, gap_pass, carry_covered, really_gone; skd/sysx.py.  STAND-IN: the disk (FakeFS over a
temp folder, as in check-bind-self-linux.py), the saved state (the maps copied from the earlier look, as old_for
gives them), and the diary (name_gone, on_create, on_rename, on_attrib record what they would write).
CONTROL: on main g1, g2, g4, g5 and g6 fail: every file and both folders under a/ written down as gone while it is
covered, and as made again at the first look after the umount.
The real go-back on a real disk is the VM gate's row.
"""
import ctypes, os, sys, tempfile, shutil

libc = ctypes.CDLL(None, use_errno=True)
CLONE_NEWNS, CLONE_NEWUSER = 0x00020000, 0x10000000
MS_BIND, MS_REC, MS_PRIVATE, MS_SHARED = 4096, 16384, 1 << 18, 1 << 20


def skip(why):
    print("SKIP: " + why)
    sys.exit(0)


uid, gid = os.getuid(), os.getgid()
if libc.unshare(CLONE_NEWNS | (0 if uid == 0 else CLONE_NEWUSER)) != 0:
    skip("no mount namespace here (unshare: %s), so no mount can be made without touching this machine"
         % os.strerror(ctypes.get_errno()))
if uid != 0:
    try:
        with open("/proc/self/setgroups", "w") as f:
            f.write("deny")
        with open("/proc/self/uid_map", "w") as f:
            f.write("0 %d 1" % uid)
        with open("/proc/self/gid_map", "w") as f:
            f.write("0 %d 1" % gid)
    except OSError as e:
        skip("the user namespace would not map this user (%s)" % e)
if libc.mount(b"none", b"/", None, MS_REC | MS_PRIVATE, None) != 0:
    skip("could not make the mounts private in the new namespace (%s)" % os.strerror(ctypes.get_errno()))

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = os.path.realpath(tempfile.mkdtemp(prefix="covergap."))
TOP, RR = W + "/top", W + "/rr"
A, C, D = TOP + "/a", TOP + "/c", TOP + "/d"
for p in (A + "/sub", A + "/sub2", C, D, RR):
    os.makedirs(p)
for j in range(20):
    with open("%s/f%d" % (A, j), "w") as fh:
        fh.write("a" * 50)
for j in range(5):
    with open("%s/sub/g%d" % (A, j), "w") as fh:
        fh.write("s" * 50)
for j in range(3):
    with open("%s/h%d" % (C, j), "w") as fh:
        fh.write("c" * 50)
with open(D + "/x1", "w") as fh:
    fh.write("x")
UNDER_A = 20 + 5 + 2                                   # files and folders under a/


class FakeFS:
    tag, cow, type, old, sfd = b"\x00", False, "ext4", None, -1

    def __init__(self):
        self.dev = os.stat(TOP).st_dev
        self.mnt = TOP
        self.n = 0

    def pack_put(self, data):
        self.n += 1
        return "p%d.0" % self.n


daemon.log = lambda *a, **k: None
daemon.lease_want = lambda *a, **k: None
daemon.opath = lambda fs, hk: None
daemon.settle = lambda *a, **k: None
LINES = []
WALKED = [{}]                                          # the names the walk itself learned, before gap_pass
def gone(fs, D_, name, hk, who, how="delete"):
    LINES.append(("gone", daemon.pjoin(D_, name)))
    daemon.S.names.pop((D_, name), None)                    # as the real name_gone does: the name leaves the maps


daemon.name_gone = gone
daemon.on_create = lambda fs, D_, name, hk, who, moved_in=False: LINES.append(("create", daemon.pjoin(D_, name)))
daemon.on_rename = lambda fs, o, n, hk, who: LINES.append(("move", daemon.pjoin(*o), daemon.pjoin(*n)))
daemon.on_attrib = lambda fs, D_, name, hk, who: LINES.append(("attrib", daemon.dir_path(D_) if name == "."
                                                                else daemon.pjoin(D_, name)))
MAPS = ("files", "small", "shadow", "tsig", "xat", "sym", "rdev", "wopen")


def look(old=None):
    """A fresh start: the first look over TOP, then (with old, the maps of an earlier run) the gap pass.
    -> (S, the lines it would write, top handle)"""
    daemon.S = daemon.State()
    S = daemon.S
    S.rules = []
    fs = FakeFS()
    top_hk = fs.tag + X.handle_of(path=TOP)
    S.dirs[top_hk] = [None, TOP, True, os.stat(TOP).st_mtime_ns]
    S.files[top_hk] = daemon.meta_of(os.stat(TOP))
    fs.old = old                                             # as sync_mounts sets it (old_for) before the look
    daemon.scan_dir(fs, TOP, top_hk)
    WALKED[0] = dict(S.names)
    del LINES[:]
    if old is not None:
        S.fss = [fs]
        S.gap_from, S.old_done = None, None
        daemon.gap_pass()
    return S, list(LINES), top_hk


def saved(S, n):
    """The maps as old_for gives them back after a start."""
    out = {t: dict(getattr(S, t)) for t in MAPS}
    out["dirs"] = {k: list(v) for k, v in S.dirs.items()}
    out["names"] = dict(S.names)
    out["packs"] = set(range(1, n + 1))
    return out


def under(lines, top):
    return [l for l in lines if any(isinstance(p, str) and (p == top or p.startswith(top + "/")) for p in l[1:])]


def mounted_at(p):
    """Is something mounted on p in this namespace?  os.path.ismount cannot tell for a bind of the same disk: the
    device is the same and the folder there is another folder than its parent, so it answers no (why g5 skipped)."""
    with open("/proc/self/mountinfo") as f:
        return any(len(l.split()) > 4 and l.split()[4] == p for l in f)


def known_under(S, old, a_hk):
    """How many of the names old knew under a/ are in S's maps with the same handle."""
    kids, stack, n, want = {}, [a_hk], 0, 0
    for (Dh, name), hk in old["names"].items():
        kids.setdefault(Dh, []).append((name, hk))
    while stack:
        Dh = stack.pop()
        for name, hk in kids.get(Dh, ()):
            want += 1
            n += S.names.get((Dh, name)) == hk
            if hk in old["dirs"]:
                stack.append(hk)
    return n, want


try:
    S0, _, th0 = look()
    old0 = saved(S0, 10000)
    a_hk = b"\x00" + X.handle_of(path=A)
    os.unlink(D + "/x1")                                     # really removed while the service was stopped

    if libc.mount(C.encode(), A.encode(), None, MS_BIND, None) != 0:
        skip("the bind mount was refused here (%s)" % os.strerror(ctypes.get_errno()))
    try:
        S1, L1, _ = look(old0)
        walked = sorted(nm for (Dh, nm) in WALKED[0] if Dh == a_hk)
        disk = sorted(os.listdir(A))
        check("c1_cover_real: with the bind in place a/ shows c/'s files and the walk learns no name under a/",
              not walked and disk == ["h0", "h1", "h2"],
              "the walk learned %s under a/; a/ lists %s" % (walked[:4], disk[:4]))
        stray = sorted(nm for (Dh, nm) in S1.names if Dh == a_hk and old0["names"].get((Dh, nm)) is None)
        check("c2_no_cover_names: after the gap pass a/ holds no name it did not hold before (none of c/'s)",
              not stray, "new names under a/: %s" % stray[:4])
        u = under(L1, A)
        check("g1_no_lines_while_covered: no line about anything under a/", not u,
              "%d lines, first %s" % (len(u), u[:3]))
        n, want = known_under(S1, old0, a_hk)
        check("g2_names_kept: every name known under a/ is still in the maps, same handle", n == want == UNDER_A,
              "%d of %d (made %d), carried %d" % (n, want, UNDER_A, S1.stats.get("covered_carried", 0)))
        x1 = [l for l in L1 if l == ("gone", D + "/x1")]
        check("g3_not_blind: a file really removed outside a/ is still written down as deleted", len(x1) == 1,
              "lines %s" % [l for l in L1 if l[0] == "gone"][:4])
        old1 = saved(S1, 10000)
    finally:
        libc.umount2(A.encode(), 2)

    S2, L2, _ = look(old1)
    u = under(L2, A)
    check("g4_no_lines_after_umount: the next first look writes nothing about a/", not u,
          "%d lines, first %s" % (len(u), u[:3]))

    # g5: the gate's stacked shared shape.  TOP made a shared mount, RR a peer of it, c bound onto RR/a: the
    # bind reaches TOP/a by propagation, never by a mount call on TOP/a itself.
    ok5 = (libc.mount(TOP.encode(), TOP.encode(), None, MS_BIND, None) == 0
           and libc.mount(b"none", TOP.encode(), None, MS_SHARED, None) == 0
           and libc.mount(TOP.encode(), RR.encode(), None, MS_BIND, None) == 0
           and libc.mount(C.encode(), (RR + "/a").encode(), None, MS_BIND, None) == 0)
    why5 = os.strerror(ctypes.get_errno())
    try:
        if not ok5 or not mounted_at(A):
            print("SKIP g5_propagated: the shared bind could not be made here (%s)" % (why5 if not ok5 else
                  "the bind did not reach top/a"))
        else:
            S5, L5, _ = look(old0)
            u = under(L5, A)
            n, want = known_under(S5, old0, a_hk)
            check("g5_propagated: a/ covered through a peer of a shared bind: no line under a/, names kept",
                  not u and n == want == UNDER_A, "%d lines (first %s), %d of %d names" % (len(u), u[:2], n, want))
    finally:
        libc.umount2((RR + "/a").encode(), 2)
        libc.umount2(RR.encode(), 2)
        libc.umount2(TOP.encode(), 2)

    # g6: another disk over a/ (a memory disk): the walk does not learn a/'s name at all
    if libc.mount(b"tmpfs", A.encode(), b"tmpfs", 0, b"size=1m") != 0:
        print("SKIP g6_other_disk: no memory disk could be mounted here (%s)" % os.strerror(ctypes.get_errno()))
    else:
        try:
            S6, L6, _ = look(old0)
            u = under(L6, A)
            n, want = known_under(S6, old0, a_hk)
            check("g6_other_disk: a memory disk over a/: no line under a/, names kept",
                  not u and n == want == UNDER_A, "%d lines (first %s), %d of %d names" % (len(u), u[:2], n, want))
        finally:
            libc.umount2(A.encode(), 2)
finally:
    shutil.rmtree(W, ignore_errors=True)

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
