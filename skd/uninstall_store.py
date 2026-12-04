#!/usr/bin/env python3
"""The store step of the Linux uninstall (install.sh --uninstall).  Run by install.sh from the unpacked folder, after the
service is stopped and its covers are off, so it still runs once the program folder is gone.

What it does, in order:
  1. Finds this computer's stores: <disk>/.scriptkitty on each local disk in the mount table (and under each of our
     covers).  A store must be a real folder (never a link) that root owns.  Only one that carries this computer's mark
     (or the system disk's own, which nobody else can have made) is ours; any other is named and left alone, the same
     rule as daemon.wipe().
  2. Says where each store is and how much it holds, every file counted once however many names it has in the store,
     and how much deleting it would free (only files whose every name is in the store: a kept copy that is a second
     name of a file still in someone's folder takes no room of its own).  Real PC run of 3 Dec: 58 GB, not said.
  3. Asks once whether to delete them too, default no; --delete / --keep for scripts; with no terminal it keeps.
  4. Deletes only through the store folder it opened: never through a link, never into another disk mounted inside,
     names unlinked one by one (a kept copy that is a second name of a live file loses only that name: the live
     file's bytes are not touched).  A name the system will not let go of because it is the swap file in use (EPERM on
     an inode /proc/swaps lists) is named with why, never counted as deleted.  Says how much was freed.

Exit: 0 kept, or deleted everything asked; 3 asked to delete and something stayed; 2 could not run (install.sh then
says the old words).  Paths (mount table, swaps, machine id, notes folder) are arguments so a check can run it on a
made-up disk in a scratch folder (tests/install/check-uninstall-store-extra.sh)."""
import argparse, errno, hashlib, os, re, stat, sys

# Disks a store can be on and where the kernel itself says what a link is.  No FUSE type: a FUSE disk may show a link
# as the folder it points to (sshfs does: found 3 Dec on the lanes box, where a test's link to a live folder was
# walked into), and then no O_NOFOLLOW can tell.  A store on one is named and left alone (none should exist).
LOCAL = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "zfs", "jfs", "reiserfs", "bcachefs", "vfat", "exfat",
         "ntfs3"}
# Disks where a kept copy may be a clone that shares blocks with the file it was copied from: what deleting frees is
# then "up to" the sum, not the sum.
SHARE = {"btrfs", "xfs", "bcachefs", "zfs"}
MARK_FILE = "owner"


def plural(n, one, many):
    return "%s %s" % ("{:,}".format(n), one if n == 1 else many)


def size_words(b):
    if b < 1024 * 1024:
        return "%d KB" % ((b + 1023) // 1024)
    if b < 1024 ** 3:
        return "%.1f MB" % (b / 1024.0 ** 2)
    return "%.1f GB" % (b / 1024.0 ** 3)


def unescape(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def my_mark(machine_id, notes):
    """The same mark daemon.my_mark() writes into every store this computer makes."""
    mid = ""
    try:
        with open(machine_id) as f:
            mid = f.read().strip()
    except OSError:
        pass
    if len(mid) >= 16 and mid != "uninitialized":
        return hashlib.sha256(b"scriptkitty store owner\n" + mid.encode()).hexdigest()[:32]
    try:
        with open(os.path.join(notes, "store-id")) as f:
            m = f.read().strip()
        return m if len(m) == 32 else None
    except OSError:
        return None


def mark_in(dfd, uid):
    try:
        fd = os.open(MARK_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except OSError:
        return ""
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != uid:
            return ""
        return os.read(fd, 64).decode("ascii", "replace").strip()
    except OSError:
        return ""
    finally:
        os.close(fd)


def disks(mounts):
    """Folders where a store may be: each local disk's top folder, and the folder under each of our covers."""
    out = []
    try:
        with open(mounts) as f:
            rows = f.read().splitlines()
    except OSError:
        return out
    for ln in rows:
        a = ln.split()
        if len(a) < 3:
            continue
        src, mnt, typ = unescape(a[0]), unescape(a[1]), a[2]
        if typ == "tmpfs" and src == "scriptkitty" and mnt.rstrip("/").endswith("/.scriptkitty"):
            mnt = os.path.dirname(mnt.rstrip("/")) or "/"
        elif typ not in LOCAL or "/.scriptkitty" in mnt:
            continue
        if mnt not in [m for m, t in out]:
            out.append((mnt, typ))
    return out


def swap_inodes(swaps):
    """(dev, ino) -> path, for each file the system is using as swap right now."""
    out = {}
    try:
        with open(swaps) as f:
            for ln in f.read().splitlines()[1:]:
                b = ln.split()
                if len(b) > 1 and b[1] == "file":
                    p = unescape(b[0])
                    if p.endswith("\\040(deleted)"):
                        continue
                    try:
                        st = os.stat(p)
                        out[(st.st_dev, st.st_ino)] = p
                    except OSError:
                        pass
    except OSError:
        pass
    return out


class Store:
    def __init__(self, mnt):
        self.mnt, self.sp = mnt, os.path.join(mnt, ".scriptkitty")
        self.pfd = self.fd = None
        self.why = None            # set: left alone, and why
        self.ours = False
        self.inodes = {}           # ino -> [bytes, nlink, names here] (files and links; folders apart)
        self.dirs_bytes = 0
        self.files = 0
        self.inside = []           # (path, why) not read: another disk mounted inside
        self.swap = []             # the swap file in use, where a name of it is in here

    def close(self):
        for fd in (self.fd, self.pfd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def holds(self):
        return self.dirs_bytes + sum(v[0] for v in self.inodes.values())

    def frees(self):
        return self.dirs_bytes + sum(v[0] for v in self.inodes.values() if v[2] >= v[1])


def open_store(mnt, uid, mark, seen):
    """-> a Store (ours or not), or None where there is no store at all."""
    s = Store(mnt)
    try:
        s.pfd = os.open(mnt, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        lst = os.stat(".scriptkitty", dir_fd=s.pfd, follow_symlinks=False)
    except OSError:
        os.close(s.pfd)
        return None
    if stat.S_ISLNK(lst.st_mode):
        s.why = "it is a link, not ScriptKitty's own folder, so nothing was read or deleted through it"
        return s
    if not stat.S_ISDIR(lst.st_mode):
        os.close(s.pfd)
        return None
    try:
        s.fd = os.open(".scriptkitty", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=s.pfd)
    except OSError as e:
        s.why = "it could not be opened (%s)" % e.strerror
        return s
    st = os.fstat(s.fd)
    if (st.st_dev, st.st_ino) != (lst.st_dev, lst.st_ino):
        s.why = "it changed while it was being opened, so it was left alone"
        return s
    key = (st.st_dev, st.st_ino)
    if key in seen:
        s.close()
        return None                                # the same disk shown at a second folder
    seen.add(key)
    if st.st_uid != uid:
        s.close()
        return None                                # a folder someone else made proves nothing: not a store
    if st.st_dev != os.fstat(s.pfd).st_dev:
        s.why = "something is still mounted over it (its cover), so it could not be read. Restart, then run this again"
        return s
    m = mark_in(s.fd, uid)
    if (mark and m == mark) or (mnt == "/" and m == ""):
        s.ours = True
    elif m:
        s.why = "another computer's ScriptKitty made it, and the copies in it are that computer's"
    else:
        s.why = "it does not carry this computer's mark"
    return s


def _subdir(dfd, name, lst):
    """Open the folder name in dfd, never through a link, and only if it is the one lstat saw."""
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
    st = os.fstat(fd)
    if (st.st_dev, st.st_ino) != (lst.st_dev, lst.st_ino):
        os.close(fd)
        raise OSError(errno.ESTALE, "changed while it was being read")
    return fd


def scan(s, swaps):
    dev = os.fstat(s.fd).st_dev

    been = {os.fstat(s.fd).st_ino}

    def walk(dfd, rel):
        with os.scandir(dfd) as it:
            ents = list(it)
        for e in ents:
            p = rel + "/" + e.name
            try:
                st = os.stat(e.name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if st.st_dev != dev:
                    s.inside.append((s.sp + p, "another disk is mounted there, so it was left alone"))
                    continue
                if st.st_ino in been:
                    s.inside.append((s.sp + p, "it is a folder seen twice, so it was left alone"))
                    continue
                been.add(st.st_ino)
                s.dirs_bytes += st.st_blocks * 512
                try:
                    cfd = _subdir(dfd, e.name, st)
                except OSError:
                    continue
                try:
                    walk(cfd, p)
                finally:
                    os.close(cfd)
                continue
            s.files += 1
            v = s.inodes.get(st.st_ino)
            if v is None:
                s.inodes[st.st_ino] = [st.st_blocks * 512, st.st_nlink, 1]
            else:
                v[2] += 1
            if (st.st_dev, st.st_ino) in swaps:
                s.swap.append(swaps[(st.st_dev, st.st_ino)])

    s.dirs_bytes += os.fstat(s.fd).st_blocks * 512
    walk(s.fd, "")


def delete(s, swaps):
    """-> (bytes freed, [(path, why)] not deleted).  Names go one by one through the open folders."""
    dev = os.fstat(s.fd).st_dev
    gone = {}                                      # ino -> names removed
    left = list(s.inside)
    freed = [0]
    skip = {x[0] for x in s.inside}                # not read by scan(): never walked into here either

    def walk(dfd, rel):
        with os.scandir(dfd) as it:
            ents = list(it)
        for e in ents:
            p = s.sp + rel + "/" + e.name
            try:
                st = os.stat(e.name, dir_fd=dfd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if st.st_dev != dev or p in skip:
                    continue                       # named already (s.inside)
                try:
                    cfd = _subdir(dfd, e.name, st)
                except OSError as x:
                    left.append((p, "could not be deleted (%s)" % (x.strerror or x)))
                    continue
                try:
                    walk(cfd, rel + "/" + e.name)
                finally:
                    os.close(cfd)
                try:
                    os.rmdir(e.name, dir_fd=dfd)
                    freed[0] += st.st_blocks * 512
                except OSError as x:
                    if x.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                        left.append((p, "could not be deleted (%s)" % x.strerror))
                continue
            try:
                os.unlink(e.name, dir_fd=dfd)     # a link is removed itself; what it points to is never touched
            except OSError as x:
                if x.errno == errno.EPERM and (st.st_dev, st.st_ino) in swaps:
                    left.append((p, "your swap file; delete this folder again after a restart"))
                else:
                    left.append((p, "could not be deleted (%s)" % x.strerror))
                continue
            n = gone[st.st_ino] = gone.get(st.st_ino, 0) + 1
            v = s.inodes.get(st.st_ino)
            if v is not None and n >= v[1]:
                freed[0] += v[0]                   # its last name went: its room is free

    walk(s.fd, "")
    top = os.fstat(s.fd).st_blocks * 512
    try:
        os.rmdir(".scriptkitty", dir_fd=s.pfd)
        freed[0] += top
    except OSError:
        pass
    return freed[0], left


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--mode", choices=("ask", "delete", "keep"), default="ask")
    a.add_argument("--mounts", default="/proc/mounts")
    a.add_argument("--swaps", default="/proc/swaps")
    a.add_argument("--machine-id", default="/etc/machine-id")
    a.add_argument("--notes", default="/var/lib/scriptkitty")
    a.add_argument("--again", default="sudo ./install.sh --uninstall --delete-kept")
    a.add_argument("--running", action="store_true", help="the service is still running: keep")
    a.add_argument("--owner-uid", type=int, default=0, help="who must own a store (root; a check uses its own)")
    o = a.parse_args(argv)

    mark = my_mark(o.machine_id, o.notes)
    swaps = swap_inodes(o.swaps)
    seen, stores = set(), []
    for mnt, typ in disks(o.mounts):
        s = open_store(mnt, o.owner_uid, mark, seen)
        if s is not None:
            s.share = typ in SHARE or typ == "tmpfs"     # tmpfs: found only under a cover, its disk's type unknown
            stores.append(s)
    ours = [s for s in stores if s.ours and s.why is None]
    for s in ours:
        scan(s, swaps)
    notes = o.notes if os.path.isdir(o.notes) and not os.path.islink(o.notes) else None

    for s in stores:
        if s.why:
            print("Left alone: %s (%s)." % (s.sp, s.why))
    if not ours:
        if notes:
            print("ScriptKitty's own notes are still in %s." % notes)
            print("To delete them too:  sudo rm -rf %s" % notes)
        return 0

    holds = sum(s.holds() for s in ours)
    frees = sum(s.frees() for s in ours)
    about = "up to" if any(s.share for s in ours) else "about"
    print("The old copies it kept and its diary are still on this computer:")
    for s in ours:
        print("  %s  holds %s in %s" % (s.sp, size_words(s.holds()), plural(s.files, "file", "files")))
    if holds - frees >= 1024 * 1024:
        print("Deleting them would free %s %s. The rest are second names of files still in your folders, "
              "which take no room of their own." % (about, size_words(frees)))
    else:
        print("Deleting them would free %s %s." % (about, size_words(frees)))
    sw = [p for s in ours for p in s.swap]
    if sw:
        print("One name in it is your swap file (%s). Linux will not delete that name while swap is on, so it "
              "stays until you restart." % sw[0])

    mode = o.mode
    if o.running:
        print("Kept, because ScriptKitty is still running.")
        mode = "kept-running"
    elif mode == "ask":
        if sys.stdin is not None and sys.stdin.isatty():
            sys.stdout.write("Delete the old copies and the diary too? This cannot be undone. [y/N] ")
            sys.stdout.flush()
            ans = sys.stdin.readline().strip().lower()
            mode = "delete" if ans in ("y", "yes") else "no"
            if mode == "no":
                print("Kept.")
        else:
            print("Kept, because there is no one at a terminal to ask.")
            mode = "no"
    elif mode == "keep":
        print("Kept, as asked.")

    if mode != "delete":
        paths = " ".join(s.sp for s in ours) + (" " + notes if notes else "")
        print("To delete them too:  sudo rm -rf %s" % paths)
        if sw:
            print("That stops on your swap file until you restart; run it again after.")
        print("(or run the uninstall again with --delete-kept:  %s)" % o.again)
        return 0

    print("Deleting the old copies and the diary...")
    freed, left = 0, []
    for s in ours:
        f, l = delete(s, swaps)
        freed += f
        left += l
    if left:
        print("Not deleted, %s:" % plural(len(left), "name", "names"))
        for p, why in left[:20]:
            print("  %s: %s" % (p, why))
        if len(left) > 20:
            print("  and %s more" % "{:,}".format(len(left) - 20))
    for s in ours:
        if not os.path.lexists(s.sp):
            print("Deleted %s." % s.sp)
        else:
            print("%s is still there, holding only what could not be deleted." % s.sp)
    if about == "up to":
        print("Freed up to %s (an old copy that shared its blocks with your file frees less)." % size_words(freed))
    else:
        print("Freed %s." % size_words(freed))
    if notes:
        print("ScriptKitty's own notes stay in %s. To delete them too:  sudo rm -rf %s" % (notes, notes))
    return 3 if left else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        print("Stopped. Nothing more was deleted.")
        sys.exit(3)
