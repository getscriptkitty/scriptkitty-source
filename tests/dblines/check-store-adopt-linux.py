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
control: the old steps (makedirs, chown, chmod) on that link change the mode of the folder it points at

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (open_store, FS.__init__ up to the store).  STAND-IN: the owner
(this test's own user stands for root in s1-s5; s6 asks for root, which the folders here are not owned by).
CONTROL: on main before this commit s1-s6 fail (there is no open_store; FS() follows the link and fails only on chown
with no words); the control row passes on both.
"""
import os, stat, sys, tempfile, shutil

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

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

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
