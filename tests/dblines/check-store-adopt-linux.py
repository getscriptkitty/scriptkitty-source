#!/usr/bin/env python3
"""Linux engine: the store folder <disk>/.scriptkitty is taken up only as a real
folder root owns, and never through a link.

It was made with makedirs, then chowned, chmodded and opened by its path, each step following a link: a link left at
<disk>/.scriptkitty before ScriptKitty first kept that disk turned root's chown and chmod onto what it pointed at (/etc,
say) and made that the store, and a folder an ordinary user made was taken over as root's store with what they had put
in it.  Now daemon.open_store opens it once with O_NOFOLLOW, checks what it opened, and changes it through that fd.

s1  missing: made, a folder, mode 0700, owned as asked
s2  an existing folder of the owner's, mode 0755: taken up, now 0700
s3  a link to a folder: refused in words that say it is a link and how to go on; the folder it points at keeps its mode
s4  a folder owned by someone else: refused in words that name that user; its mode stays
s5  a file: refused, the file stays as it was
s6  the real FS() of the service on a disk whose .scriptkitty is a link: refused with those words, nothing changed,
    no open folder left behind
s7  that FS() asks this computer's mark only of a disk that carries one (a sandbox has no machine id to make it from)
s8  a step that fails before the store is opened still closes the disk's folder
control: the old steps (makedirs, chown, chmod) on that link change the mode of the folder it points at
r1  as root (the gate's run; the Pi suite runs as a user and prints these as NOT COVERED): a link at .scriptkitty to
    a folder root owns, so the owner check alone would let it by: refused, and that folder keeps its mode 0755;
    root control: the old steps as root chmod that folder (the link's target) to 0700
r2  as root: the store is opened, then its path is swapped for a link to another folder before the cover goes on;
    sysx.mount_tmpfs_over(sp, note, fd=the open store) covers the store folder itself, not the link's target;
    sysx.umount(sp, fd=...) through the link is refused and leaves the cover; by the store's own path it comes off

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (open_store, FS.__init__ up to the store).  STAND-IN: the owner
(this test's own user stands for root in s1-s5; s6 asks for root, which the folders here are not owned by).
CONTROL: on main before this commit s1-s6 fail (there is no open_store; FS() follows the link and fails only on chown
with no words); the control row passes on both.
"""
import os, stat, sys, tempfile, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


UID, GID = os.getuid(), os.getgid()
W = tempfile.mkdtemp(prefix="adopt.")


def disk(name):
    d = os.path.join(W, name)
    os.makedirs(d)
    return d, os.path.join(d, ".scriptkitty")


def mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def try_open(sp, uid=UID, gid=GID):
    """-> (fd or None, the words of a refusal or None)"""
    try:
        return daemon.open_store(sp, uid, gid), None
    except OSError as e:
        return None, "%s|%s" % (e.errno, e.strerror)
    except Exception as e:
        return None, "%s: %s" % (type(e).__name__, e)


# s1
d, sp = disk("s1")
fd, why = try_open(sp)
ok = fd is not None and stat.S_ISDIR(os.fstat(fd).st_mode) and mode(sp) == 0o700 and os.fstat(fd).st_uid == UID
check("s1_missing_made: a missing store folder is made 0700 and opened", ok, "why %r" % (why,))
if fd is not None:
    os.close(fd)

# s2
d, sp = disk("s2")
os.mkdir(sp, 0o755)
os.chmod(sp, 0o755)
fd, why = try_open(sp)
check("s2_own_folder_taken: an existing folder of the owner's is taken up and made 0700",
      fd is not None and mode(sp) == 0o700, "why %r mode %o" % (why, mode(sp)))
if fd is not None:
    os.close(fd)

# s3
d, sp = disk("s3")
target = os.path.join(W, "s3-elsewhere")
os.mkdir(target)
os.chmod(target, 0o755)
os.symlink(target, sp)
fd, why = try_open(sp)
check("s3_link_refused: a link at .scriptkitty is refused in words, with the way on",
      fd is None and why is not None and why.startswith("%d|" % daemon.errno.EPERM) and "link or a file" in why
      and "sudo sk keep" in why, "%r" % (why,))
check("s3_target_untouched: the folder the link points at keeps its mode, the link stays",
      mode(target) == 0o755 and os.path.islink(sp), "mode %o" % mode(target))
if fd is not None:
    os.close(fd)

# s4
d, sp = disk("s4")
os.mkdir(sp, 0o755)
os.chmod(sp, 0o755)
fd, why = try_open(sp, uid=UID + 1)
check("s4_other_owner_refused: a folder that someone else made is refused, naming that user",
      fd is None and why is not None and ("(user %d)" % UID) in why and "sudo sk keep" in why, "%r" % (why,))
check("s4_left_alone: its mode stays", mode(sp) == 0o755, "mode %o" % mode(sp))
if fd is not None:
    os.close(fd)

# s5
d, sp = disk("s5")
with open(sp, "w") as f:
    f.write("not a folder\n")
os.chmod(sp, 0o644)
fd, why = try_open(sp)
check("s5_file_refused: a file at .scriptkitty is refused, and stays as it was",
      fd is None and why is not None and "link or a file" in why and mode(sp) == 0o644
      and open(sp).read() == "not a folder\n", "%r" % (why,))
if fd is not None:
    os.close(fd)

# s6: the service's own FS() on such a disk
d, sp = disk("s6")
target = os.path.join(W, "s6-elsewhere")
os.mkdir(target)
os.chmod(target, 0o755)
os.symlink(target, sp)
fds0 = set(os.listdir("/proc/self/fd"))
try:
    daemon.FS(1, d, "ext4")
    why = "taken up"
except OSError as e:
    why = "%s|%s" % (e.errno, e.strerror)
except Exception as e:
    why = "%s: %s" % (type(e).__name__, e)
fds1 = set(os.listdir("/proc/self/fd"))
check("s6_fs_refuses_link: the service does not take up a disk whose .scriptkitty is a link, and says why",
      "link or a file" in why and mode(target) == 0o755 and os.path.islink(sp) and not os.listdir(target),
      "%r mode %o" % (why, mode(target)))
check("s6_no_fd_left: and leaves no open folder behind", fds1 <= fds0, "new fds %s" % sorted(fds1 - fds0))

# s7: FS() asks for this computer's mark only when the disk carries one; a sandbox with no /etc/machine-id makes
#     my_mark() write under /var/lib, which an ordinary user may not
d, sp = disk("s7")
target = os.path.join(W, "s7-elsewhere")
os.mkdir(target)
os.symlink(target, sp)
real_mark = daemon.my_mark


def no_mark():
    raise PermissionError(daemon.errno.EACCES, "my_mark was asked")


daemon.my_mark = no_mark
fds0 = set(os.listdir("/proc/self/fd"))
try:
    daemon.FS(1, d, "ext4")
    why = "taken up"
except OSError as e:
    why = "%s|%s" % (e.errno, e.strerror)
except Exception as e:
    why = "%s: %s" % (type(e).__name__, e)
finally:
    daemon.my_mark = real_mark
fds1 = set(os.listdir("/proc/self/fd"))
check("s7_mark_not_asked: a disk with no mark is refused for its link without asking this computer's mark",
      "link or a file" in why, "%r" % (why,))

# s8: a step that fails before the store is opened (here the mark, asked of a disk that carries one) still closes
#     the disk's folder
d, sp = disk("s8")
real_store_mark = daemon.store_mark
daemon.store_mark = lambda p: "f" * 32
daemon.my_mark = no_mark
fds0 = set(os.listdir("/proc/self/fd"))
try:
    daemon.FS(1, d, "ext4")
    why = "taken up"
except OSError as e:
    why = "%s|%s" % (e.errno, e.strerror)
except Exception as e:
    why = "%s: %s" % (type(e).__name__, e)
finally:
    daemon.my_mark, daemon.store_mark = real_mark, real_store_mark
fds1 = set(os.listdir("/proc/self/fd"))
check("s8_no_fd_left: a refusal before the store is opened closes the disk's folder too",
      why != "taken up" and fds1 <= fds0, "%r; new fds %s" % (why, sorted(fds1 - fds0)))

# control: the old steps follow the link
d, sp = disk("ctl")
target = os.path.join(W, "ctl-elsewhere")
os.mkdir(target)
os.chmod(target, 0o755)
os.symlink(target, sp)
os.makedirs(sp, mode=0o700, exist_ok=True)
os.chown(sp, UID, GID)
os.chmod(sp, 0o700)
check("control_old_steps_follow_link: the old makedirs/chown/chmod change the mode of what the link points at",
      mode(target) == 0o700, "mode %o" % mode(target))


def can_root_rows():
    """-> None if r1/r2 can run here, else why not.  Decided by trying, not by uid: a sandbox can show uid 0 and
    still refuse chown to root or mount (EPERM), and then these rows would fail for the sandbox, not the code."""
    import ctypes, errno as E
    if os.geteuid() != 0:
        return "this run is uid %d" % os.geteuid()
    p = tempfile.mkdtemp(prefix="probe.", dir=W)
    try:
        os.chown(p, 0, 0)
    except OSError as e:
        return "uid 0 here, but chown to root refused (%s)" % E.errorcode.get(e.errno, e.errno)
    lc = ctypes.CDLL(None, use_errno=True)
    if lc.mount(b"tmpfs", os.fsencode(p), b"tmpfs", 0, b"size=64k") != 0:
        n = ctypes.get_errno()
        return "uid 0 here, but mount refused (%s)" % E.errorcode.get(n, n)
    k = 0
    while os.path.ismount(p) and k < 8:
        lc.umount2(os.fsencode(p), 2)
        k += 1
    if os.path.ismount(p):
        return "uid 0 here, the probe mount would not come off"
    return None


# r1, r2: only where root's chown and mount really work
covers_left = []
no_root = can_root_rows()
if no_root:
    print("NOT COVERED: r1 and r2 need root (a folder root owns, mount); %s. The gate runs this file "
          "as real root" % no_root)
else:
    d, sp = disk("r1")
    target = os.path.join(W, "r1-roots-own")
    os.mkdir(target)
    os.chown(target, 0, 0)
    os.chmod(target, 0o755)
    os.symlink(target, sp)
    fd, why = try_open(sp, 0, 0)
    check("r1_root_link_refused: as root, a link at .scriptkitty to a folder root owns is refused; it keeps 0755",
          fd is None and why is not None and "link or a file" in why and mode(target) == 0o755 and os.path.islink(sp),
          "%r mode %o" % (why, mode(target)))
    if fd is not None:
        os.close(fd)
    d, sp = disk("r1ctl")
    target = os.path.join(W, "r1ctl-roots-own")
    os.mkdir(target)
    os.chown(target, 0, 0)
    os.chmod(target, 0o755)
    os.symlink(target, sp)
    os.makedirs(sp, mode=0o700, exist_ok=True)
    os.chown(sp, 0, 0)
    os.chmod(sp, 0o700)
    check("r1_control_root_old_steps: as root the old makedirs/chown/chmod chmod the link's target to 0700",
          mode(target) == 0o700, "mode %o" % mode(target))

    d, sp = disk("r2")
    moved_to = os.path.join(d, ".store-moved")
    other = os.path.join(W, "r2-elsewhere")
    os.mkdir(other)
    sfd = None
    try:
        sfd = daemon.open_store(sp, 0, 0)
        os.rename(sp, moved_to)
        os.symlink(other, sp)
        covers_left += [moved_to, other]
        try:
            X.mount_tmpfs_over(sp, note="test note", fd=sfd)
            how = "mounted"
        except Exception as e:
            how = "%s: %s" % (type(e).__name__, e)
        check("r2_cover_on_open_store: the cover goes on the store folder held open, not on the link's target",
              os.path.ismount(moved_to) and not os.path.ismount(other),
              "%s; store covered %s, link's target covered %s" % (how, os.path.ismount(moved_to),
                                                                  os.path.ismount(other)))
        try:
            X.umount(sp, fd=sfd)
            how = "taken off"
        except Exception as e:
            how = "%s: %s" % (type(e).__name__, e)
        check("r2_umount_by_link_refused: umount through the swapped-in link is refused, the cover stays",
              how != "taken off" and os.path.ismount(moved_to) and not os.path.ismount(other), how)
        try:
            X.umount(moved_to, fd=sfd)
            how = "taken off"
        except Exception as e:
            how = "%s: %s" % (type(e).__name__, e)
        check("r2_umount_own_path: by the store folder's own path the cover comes off",
              how == "taken off" and not os.path.ismount(moved_to), how)
    except Exception as e:
        check("r2_cover_on_open_store: the cover goes on the store folder held open, not on the link's target",
              False, "%s: %s" % (type(e).__name__, e))
    finally:
        if sfd is not None:
            os.close(sfd)

for p in covers_left:                      # nothing of this run may stay mounted
    n = 0
    while os.path.ismount(p) and n < 8:
        X.libc.umount2(os.fsencode(p), 2)
        n += 1

shutil.rmtree(W, ignore_errors=True)
short = [f.split(":", 1)[0] for f in fails]
print("%d ok, %d FAIL%s (uid %d euid %d%s)" % (NOK[0], len(fails), (": " + ", ".join(short)) if short else "",
                                                os.getuid(), os.geteuid(),
                                                ("; root rows " + no_root) if no_root else ""))
sys.exit(1 if fails else 0)
