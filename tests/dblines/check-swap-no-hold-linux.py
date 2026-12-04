#!/usr/bin/env python3
"""Linux engine: a swap file is never given a second name in the store, not even to hold it against deletion.

Found on a real machine, 3 Dec: release 0.2.1117 covering / hard-linked /swap.img (Ubuntu's own swap
file, 8 GB, in use) into /.scriptkitty/cur/.  While a file is swap the kernel refuses to delete any name of it
(EPERM), so after uninstall `sudo rm -rf /.scriptkitty` stopped on it until a restart.  Two ways in: /swap.img was not
in EXCLUDES (only /swapfile was), and a file in use as a disk (S.nopic, swap files included) was held on purpose by a
second name at its first change (_settle) and at the first walk.

s1  policy leaves out /swap.img and /var/swap (dphys-swapfile) as it did /swapfile; an ordinary file is still kept
s2  swaps_now reads files only from a /proc/swaps text (not partitions or zram), with the kernel's \\040 for a space
s3  _settle on a file in use as swap (in S.nopic and S.swapnow), on a disk without clones: no second name is asked for
s4  control: a mounted disk image (in S.nopic, not swap) is still held against deletion by a second name
s5  disks_in_files still lists swap files (they stay "in use as a disk": never pictured)

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (EXCLUDES, build_policy, policy, swaps_now, _settle's branch for
files in use as a disk).  STAND-IN: the disk (an object with cow False) and ensure_tracker/lease_want, which are
replaced by recorders so no name is made; the first walk's link site has the same check but is not run here.
CONTROL: on main s1 (/swap.img, /var/swap), s2 and s5 (no swaps_now) and s3 fail; s4 passes on both.
"""
import os, sys, tempfile

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


daemon.S = S = daemon.State()
W = tempfile.mkdtemp(prefix="swaprow.")

# s1
try:
    S.fss = []
    daemon.build_policy()
    got = {p: daemon.policy(p) for p in ("/swapfile", "/swap.img", "/var/swap", "/home/a/notes.txt")}
    check("s1_policy: swap files left out, an ordinary file kept",
          got == {"/swapfile": False, "/swap.img": False, "/var/swap": False, "/home/a/notes.txt": True}, repr(got))
except Exception as e:
    check("s1_policy", False, "%s: %s" % (type(e).__name__, e))

# s2
src = os.path.join(W, "swaps")
with open(src, "w") as f:
    f.write("Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
            "/swap.img                               file\t\t8388604\t\t0\t\t-2\n"
            "/data/my\\040swap                        file\t\t1048572\t\t0\t\t-3\n"
            "/dev/zram0                              partition\t4194288\t\t0\t\t100\n"
            "/dev/sda2                               partition\t4194288\t\t0\t\t-4\n")
try:
    got = daemon.swaps_now(src)
    check("s2_swaps_now: files only, \\040 read as a space", got == {"/swap.img", "/data/my swap"}, repr(got))
except Exception as e:
    check("s2_swaps_now", False, "%s: %s" % (type(e).__name__, e))


class Disk:
    cow = False
    sfd = -1


asked = []
daemon.ensure_tracker = lambda fs, hk, fd: asked.append(hk) or True
daemon.lease_want = lambda fs, hk, path: None


def settle(path, swap):
    with open(path, "wb") as f:
        f.write(b"x" * 300000)
    fd = os.open(path, os.O_RDONLY)
    try:
        st = os.fstat(fd)
        hk = b"t" + os.urandom(8)
        S.nopic = {path}
        S.swapnow = {path} if swap else set()
        n = len(asked)
        daemon._settle(Disk(), path, hk, fd, st, None)
        return len(asked) > n
    finally:
        os.close(fd)


# s3
try:
    linked = settle(os.path.join(W, "swap.img"), True)
    check("s3_swap_not_held: no second name asked for a swap file in use", not linked, "asked=%s" % linked)
except Exception as e:
    check("s3_swap_not_held", False, "%s: %s" % (type(e).__name__, e))

# s4
try:
    linked = settle(os.path.join(W, "disk.img"), False)
    check("s4_control_image_held: a mounted image is still held by a second name", linked, "asked=%s" % linked)
except Exception as e:
    check("s4_control_image_held", False, "%s: %s" % (type(e).__name__, e))

# s5
real = getattr(daemon, "swaps_now", None)
try:
    daemon.swaps_now = lambda src="/proc/swaps": {"/swap.img"}
    got = daemon.disks_in_files()
    check("s5_still_in_use_as_disk: disks_in_files lists the swap file", "/swap.img" in got, repr(sorted(got))[:200])
except Exception as e:
    check("s5_still_in_use_as_disk", False, "%s: %s" % (type(e).__name__, e))
finally:
    if real is not None:
        daemon.swaps_now = real

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
