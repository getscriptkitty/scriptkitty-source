#!/usr/bin/env python3
"""ScriptKitty for macOS (v1 port, written on Linux, NEVER RUN ON A MAC).

An undo button, never a judge: it does not block, refuse, delay or warn about a program's change.
Nothing here sits in the path of a program's file calls; it only watches and keeps. When it cannot
keep something the change goes on and the diary line says so, and a go-back over that file names it
and ends non-zero.

SHAPE (decided by the owner): a diary of every change; edits and deletes keep the old version first;
creates get a diary line only. On macOS, with no entitlement and no signed driver:
  * deletes, and saves that replace a file by rename (most editors): the POINTER TRICK. Every regular
    file under the watched roots has a second hard link in <volume root>/.scriptkitty/links/<dev>-<ino>,
    made at the first walk and on create/change events. A delete or replace then leaves the old data
    reachable through our link. Files only (hard links to directories are impossible).
  * edits in place (same inode, the link shows the new bytes): APFS local snapshots through
    `tmutil localsnapshot`, at most one a minute and only in a minute in which an in-place change was
    seen. A snapshot that no diary line or bookmark names is "empty" and is pruned; so is any past the
    keep time (default 24 h). The diary line of an in-place change names the newest snapshot taken
    before the change (with a safety margin), or says none covers it.
  * edits in place without a snapshot (row m1: GitHub's Mac refused every snapshot, runs 2-13): THE
    SHELF. Every covered file also has an APFS clone (fclonefileat) of how it was last seen in
    <volume root>/.scriptkitty/shelf/<dev>-<ino>, made at the first walk and after every create or change
    line. A clone shares the file's blocks, so it costs no room until the file is written. When an
    in-place change is noticed, that clone (if it holds the state the diary last saw) is moved to now/ and
    named on the line as the kept old version ("kind": "copy", with its owner), and a new clone is made.
    A snapshot that covers the change stays first; the clone then goes on the line beside it ("copy").
    The same Linux idea as a shadow taken on btrfs/xfs, except that here nothing waits: the clone is made
    AFTER each change, so two writes inside one notice are one line that keeps the version before the
    first. No clones on a disk that cannot make them (HFS+, exFAT: one diary note), or while the disk has
    less free room than SHELF_FLOOR (5% of it if that is less). A file over SHELF_MAX (1 GB) gets its clone
    only while the disk's free room, less that floor, could hold all of it (an edit that wrote all of it
    over would keep that much); otherwise its line says its size and the free room there was.

Commands:  mac.py serve | status | list [--all] | mark | undo N | back TIME|mN [--library] | window
  TIME is 10m, 2h, 1d, 90s or 14:32 (today; yesterday if that is still ahead); mN is a bookmark that
  `mark` printed (a go-back also makes one first, so that the go-back can be taken back with
  `mac.py back mK`). Run the CLI with sudo: the diary is root-only. `window` opens the room (ui/window.py)
  as YOU, never with sudo.
  The service also answers the window on a unix socket (see "THE WINDOW'S SOCKET" below).
  A go-back keeps how each file is now first (our link, or a copy in <volume>/.scriptkitty/now for an
  in-place edit), then puts the old version back from the link (as a NEW file made from it, an APFS clone or a
  copy, never the kept file itself: row m6) or from the snapshot. It names every
  file it could not put back, with the reason, and exits 1 if any; else 0. It does NOT remove files
  that were created after that time: they are listed as "made after that time; left as it is" (the
  Linux version removes them; this port leaves them). Because of that, a go-back that re-creates a
  deleted file cannot be taken back by removing it: take-back leaves it too. A go-back leaves the files in
  each person's ~/Library (macOS's and apps' own) as they are and says how many; `back TIME|mN --library`
  includes them. A database's -shm or -wal file is never written over in place.

LIMITS KNOWN FROM THE DESIGN (not guesses about APIs):
  * Changes made while the service is not running are not in the diary (the index is rebuilt by a
    walk at start; links are made for what exists then).
  * The diary is not rotated in v1.
  * Every protected file has link count 2 (same trade-off as ext4 on Linux).
  * A file created and deleted within the moments before we look has no link: "none kept".
  * Symlinks, directories and special files are not kept or logged.
  * A chmod, chgrp or chown alone (23 Nov, real Mac run 27's mode.txt) is an "attr" line that keeps the permissions,
    owner and group before it; a go-back or undo gives them back (set-id bits never). Followed across names (round 9):
    a file renamed, chmodded under its new name (in its own notice or in the rename's) and renamed back comes from its
    kept link, which is that same file; the chmod's line is matched to the link by its inode, and the settings before
    it are given after the bytes (collect: _under_another_name; tests/mac/check-mac-chmod-renamed.py). Not followed:
    `sudo sk undo N` of that chmod's line alone, once the file has another name again (it says the file is not
    there). root gives an owner back only to the
    person whose folder it is in; a person's own undo never gives a file away, nor a group they are not in.
  * The shelf: a file written while its clone is made (its size or time moved between the two looks) gets
    no clone until its next change, and that change says no copy was made. Immutable and append-only files,
    iCloud files whose data is not on the Mac (SF_DATALESS), and databases' -shm/-wal files get none. Each clone is one more file in the store, so the first walk does a
    clone, two looks and a chown per file on top of the link.

NOT TESTED  (nothing below has run on a macOS machine; "compiles, and the fake-platform checks pass"
is all that can be claimed)
  The shelf (row m1): fclonefileat through ctypes (argtypes int, int, char*, uint32; AT_FDCWD = -2), that
   root's clone carries the source's owner and mode, that clonefile is whole against a write running
   beside it (the two fstat looks only catch a write that moved size or time), the room clones take on a
   real disk, and how long the first walk takes with them: tests/mac/real/real-inplace.sh measures these.
  FSEvents, all from memory:
   - FSEventStreamCreate argtypes (allocator, callback, context, CFArrayRef paths, sinceWhen uint64,
     latency double, flags uint32) and its return value.
   - Callback signature (streamRef, info, numEvents size_t, eventPaths void*, const uint32* flags,
     const uint64* ids); with kFSEventStreamCreateFlagUseCFTypes NOT set, eventPaths is a char** .
   - Flag values: stream flags NoDefer=0x2, FileEvents=0x10; event flags MustScanSubDirs=0x1,
     UserDropped=0x2, KernelDropped=0x4, ItemCreated=0x100, ItemRemoved=0x200, ItemRenamed=0x800,
     ItemModified=0x1000, ItemIsFile=0x10000, ItemIsDir=0x20000, ItemIsSymlink=0x40000.
   - That a chmod/chgrp/chown alone raises a notice for the file at all (FSEvents.h documents ItemInodeMetaMod=0x400 and
     ItemChangeOwner=0x4000 for file events; handle_events looks at any file path whatever its flags, so if the notice
     comes the attr line is written; no Mac run has logged one).
   - kFSEventStreamEventIdSinceNow = 0xFFFFFFFFFFFFFFFF; kCFStringEncodingUTF8 = 0x08000100.
   - Loading kCFTypeArrayCallBacks and kCFRunLoopDefaultMode with in_dll; find_library names for
     CoreFoundation and CoreServices; scheduling with FSEventStreamScheduleWithRunLoop + CFRunLoopRun
     (the dispatch-queue route was not used).
   - Whether event paths come back as /Users/... or /System/Volumes/Data/Users/... (I strip the
     Data prefix; unconfirmed that this is the only variant).
   - Whether FSEvents reports files that arrive inside a moved-in directory (I rescan the directory
     on a directory create/rename event to cover it).
  Commands and flags:
   - `tmutil localsnapshot` with Time Machine never set up; its output wording (I read a date
     YYYY-MM-DD-HHMMSS out of it); whether it needs Full Disk Access for the calling process.
   - `tmutil listlocalsnapshots <vol>` output form (com.apple.TimeMachine.<date>[.local]);
     `tmutil deletelocalsnapshots <date>`; whether listing the Data volume path or / is the right one
     (I use /System/Volumes/Data when it exists, else /).
   - `mount_apfs -o rdonly,nobrowse -s <snapshot name> <device> <dir>`: the snapshot name form (with
     or without the .local suffix), whether -s needs Full Disk Access, and the device lookup through
     `df -P` (I expect /dev/diskNsM for the Data volume); unmount with /sbin/umount.
   - tmutil localsnapshot takes a snapshot of every volume Time Machine could back up; the date it
     reports is whole seconds in LOCAL time (I read it as local time).
  The window's socket (written from memory, nothing run on a Mac):
   - getsockopt(SOL_LOCAL=0, LOCAL_PEERCRED=0x001) on an accepted unix socket, answering a struct xucred:
     u_int cr_version (0), uid_t cr_uid, short cr_ngroups, gid_t cr_groups[16] (+ a pointer-sized
     padding on some releases, so the buffer asked for is 128 bytes and only the first 10 are read).
   - That /var/run is writable by root at boot when launchd starts the job, and that a mode 0666 socket
     there is connectable by any user.
  Filesystem behaviour:
   - Full Disk Access: on recent macOS the service cannot read ~/Documents, ~/Desktop, ~/Downloads,
     iCloud and other protected folders, and cannot hard-link there, without Full Disk Access granted
     to the launchd job's program (/usr/bin/python3) in System Settings > Privacy & Security. Without
     it the walk skips those folders; `status` lists the folders it was denied, and nothing in them
     is kept. This is a manual step an administrator must do; no profile can be written here.
   - Where the store goes: the user data is the Data volume, firmlinked into /; the sealed system
     volume is read-only. I put the store at /System/Volumes/Data/.scriptkitty. Whether root may
     create it there, and whether hard links between /Users/... and it work, is untested.
   - st_dev is not stable across macOS reboots; link names carry it, but lookups go by inode alone
     (the store is per volume, and an inode held by a link is never reused).
   - Whether python's os.link follows symlinks differently on macOS (the sources are regular files).
   - Hard-linking files with the uchg/immutable flag, or files inside app containers: unknown.
   - ctime of a link as the "deleted at" time for pruning (link count change updates ctime on APFS:
     assumed).
  The store folder check (Platform.store_problem), from memory:
   - struct statfs (64-bit inode form) with f_owner at byte 56 and f_flags at byte 64, through the symbol
     fstatfs$INODE64 on x86_64 and fstatfs on arm64; MNT_IGNORE_OWNERSHIP = 0x00200000. If the call fails,
     nothing is kept on that volume (the Data volume and / are not asked: they are the system's own).
   - That /System/Volumes/Data is a real folder owned by root, writable at most by the admin group (gid 80)
     or sticky. If not, NOTHING is kept anywhere: the diary says "nothing is kept on ...".
   - External disks and disk images a person mounts usually have f_owner = that person or ignore owners:
     nothing is kept on them (a watched root on such a disk is listed but unprotected). A folder above a volume
     that a non-admin owns (a disk image mounted inside a home) refuses that volume too.
   - That root may fchown a copy in the store to the owner of the file it copied (APFS: assumed).

SAFETY AGAINST A PERSON ON THE SAME MAC (checked with fake platforms only, tests/mac/*):
  * A person's own undo (GuardedPlatform) puts kept content into the home only when it is theirs: a store link
    is the old file itself (same owner); a copy root makes in the store (a go-back's "now" copy, a snapshot's
    temporary copy) carries the owner of the file it came from, and its diary line says so ("owner"). So a system
    file or another person's file that a person hard-linked into their home is refused ("not your own file ...
    sudo sk undo"). A copy kept before this rule has no "owner" on its line and is root's: refused for a person
    (fail closed) in plain words with the command that works ("This old copy was kept before ScriptKitty marked
    copies with their owner. Put it back with: sudo sk undo N"); the window's list and status count these apart
    (admin_only), so a go-back preview does not promise them. Nothing is let through.
  * The store folder <volume>/.scriptkitty is used only when it is a real folder owned by root that no one else
    can write, on the volume's own device, on a volume mounted by the system with owners honoured, below folders
    only an administrator can change; it is made 0700 when missing. Else nothing is kept on that volume.
    HELD, not re-resolved (defect 6): the folder is opened once (O_DIRECTORY|O_NOFOLLOW), checked by fstat, and
    kept open (class Store). Every file call inside it is relative to that open folder (class StorePath: openat,
    linkat, renameat, unlinkat, fstatat with no link followed), and each use re-checks the held folder (same
    device and inode, still there, still root's, closed to others, and the path still leads to it): a swap of the
    folder, or of the whole volume, after the check is refused and nothing is written through it. A Python
    without *at calls keeps nothing (dir_fd_problem). The two sub-folders (links, now) are named relative to the
    held folder and are root's own inside a folder only root can change.
  * root's own go-back (sudo mac.py back/undo, the window asked by root) walks from the watched root without
    following any link (_AdminPlatform), never follows a final link, and:
    - puts a kept LINK (the same inode as the old file) back only into a place owned by the owner of that inode
      (the person whose home it is: the folder just below a root-owned watched root, else the watched root);
      else it refuses and names whose file it is (defect 7);
    - writes into a file in place only when it belongs to the owner of the kept version AND has no name other
      than its own and ScriptKitty's own pointer (st_nlink from the opened file, O_NOFOLLOW); a file with another
      hard link is replaced instead: the new file is written beside it and renamed over the name, so the other
      name keeps what it had (defect 8). A file it makes gets that owner.
  * A disk that keeps no owners, or that a person mounted, keeps nothing: `sk status` and the window say so per
    disk, in plain words, with what would cover it (defect 10). That is all that is done about it: no old versions
    are kept there.
  NOT PROVEN until a real Mac run: that fstat on a folder fd, st_dev/st_ino of the store against the volume's, the
  *at calls (linkat with no follow, renameat, fstatat with AT_SYMLINK_NOFOLLOW, scandir on a dup'd fd, mkdirat) and
  the "path still leads to it" check behave as the fake (Linux) platform shows them on APFS and HFS+, including
  after a volume is unmounted and another mounted at the same path; that st_nlink on APFS counts our pointer as
  one name (the rule above allows two names when the second is our own); that fchown by root works as assumed;
  and the disk words for a real external disk (mount_info, diskutil enableOwnership). The fake platform stands in
  for root (the test user), for a second user (a fake fstat owner) and for the mount flags.
  NOT CLOSED: a person who can change a folder above a non-Data volume (an administrator) or eject and remount a
  disk the system mounted, between the open and the next use, is caught only by the held fstat/path check, which
  cannot see a swap done and undone inside one call; the sub-folder names inside the held folder are not held
  open separately; a file that gains a hard link between the fstat and the write of an in-place go-back is still
  written through (the other name would be the person's own).

Pure Python 3 standard library plus ctypes. Every operating-system call goes through class Platform
(a fake replaces its snapshot, volume and clock calls in tests/mac/check-mac.py).
"""
import collections
import contextlib
import ctypes
import ctypes.util
import datetime
import errno
import fcntl
import hashlib
import io
import json
import os
import pwd
import queue
import re
import shlex
import shutil
import socket
import stat as _stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

STATE_DIR = "/var/db/scriptkitty"
DEFAULT_ROOTS = ["/Users"]
DEFAULT_KEEP = 24 * 3600
# Not watched: caches, and the window's own small files (its address file lives in each person's
# ~/Library/Application Support/ScriptKitty): otherwise opening the window would show up as a change.
SKIP_PARTS = ("/Library/Caches/", "/Library/Application Support/ScriptKitty/")
# A put-back is checked against the copy it chose (a rule since 16 Nov: never say "back" for a wrong copy).  Up to
# this size the written file and the chosen copy are each read once, streaming, and their sha256 compared; above it
# reading both again would double a big put-back, so only the size is compared (and, for a link, the identity).
VERIFY_HASH_MAX = 256 << 20
MARGIN = 3            # seconds: how late a change notice can be behind the write itself
SNAP_EVERY = 60       # at most one snapshot a minute
RETRY_DENIED = 60     # a folder ScriptKitty was not allowed to read is tried again this often (Full Disk Access given later)
SOCK_PATH = "/var/run/scriptkitty.sock"
VERSION = "mac-0.1"
MAX_REQ = 64 * 1024   # the biggest request line the window's socket reads
# A request must come in whole within REQ_SECS, and one person may hold only so many of the socket's 64 at once (red-team
# R2, the Linux fix of skd/daemon.py ported, 27 Nov: each read waited up to 10 seconds for its next bytes with no limit on
# the whole, so one ordinary user sending a byte at a time could hold all 64 and no one else, an administrator's sk
# included, was answered).  Root is not counted.
REQ_SECS = 30.0
CONN_PER_UID = 8
_CONNS = {}
_CONNS_LOCK = threading.Lock()
# How far behind its own FSEvents queue the service is (Lag; finding M1, the Windows diary-gap shape on a Mac; real Mac
# break run 26 Nov: 20,000 files rm -rf'd and `sudo sk back mN` at once put back 2,035 and said "0 could not be put back",
# rc 0, with 18,000 missing: their deletes were still in the service's queue, and root's sk reads only the diary).  A
# go-back waits up to BACK_WAIT for the service to write down every change heard before it was asked, then refuses (rc 3)
# and says how far behind it is.  A bookmark waits up to MARK_WAIT, then is taken anyway and says so.
BACK_WAIT = 300.0
DRY_WAIT = 90.0         # the window's preview asks with 120 s (ui/server.py)
MARK_WAIT = 45.0        # the window's go-back takes a bookmark first and asks with 60 s
# FSEvents hands a change over 0.2 s after it (Platform.watch latency).  A change heard this close to the press may still
# have neighbours on the way, so the service is called caught up only once this long has passed since the press, or
# when nothing was heard in the SETTLE before it (the ordinary case: no wait at all).
SETTLE = 1.0
GROUP_GAP = 4.0       # seconds: lines closer than this belong to one change in the window's list
# Edits inside a file where no snapshot covers them (row m1: GitHub's Mac took no snapshot in runs 2-13). Every covered
# file has a copy-on-write copy of how it was last seen (an APFS clone, Engine.shelve) in <store>/shelf. It costs no room
# while the file stays as it is; when a change inside the file is noticed, that copy becomes the change's kept old
# version and a new copy is made. None are made while the disk is nearly full. The clone is made in the store on the
# file's own volume (sp(vol, ...)) and fclonefileat never falls back to copying (a disk that cannot clone refuses, and
# copies are off there), so a clone is never a real copy and there is no size cap on it. What a big file can cost is
# the old blocks an edit writes over, kept for the keep time: up to the whole file when an app rewrites all of it. So a
# file over SHELF_MAX gets its clone only while the free room, less the floor, is at least its size (row m1's limit
# "files over 1 GB", lifted 22 Nov); a file that does not fit is said on its line with both numbers.
SHELF_MAX = 1000 ** 3     # bytes ("1 GB" in the words): above it, a clone needs room for the whole file
SHELF_FLOOR = 2 << 30     # free bytes below which no copies are made (or 5% of the disk, whichever is smaller)
ROOM_EVERY = 60           # seconds between looks at the free room
# no copy of: immutable or append-only files (UF/SF_IMMUTABLE, UF/SF_APPEND: nobody edits them inside, and their clone,
# flags cloned too, could not be moved or removed), and files whose data is not on this Mac (SF_DATALESS, an iCloud file
# kept in the cloud only: a copy must not make macOS download it). A database's -shm and -wal files get none either: a
# go-back never writes them over (exam 21 Nov, finding 7), so their copies would only take room.
SHELF_SKIP_FLAGS = 0x00000002 | 0x00000004 | 0x00020000 | 0x00040000 | 0x40000000
NO_CLONES = {errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP), errno.EXDEV, errno.ENOSYS}



def _gb(n):
    """bytes as a person reads them on a Mac (decimal, as Finder does): 1.5 GB, 800 MB"""
    return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%d MB" % round(n / 1e6)


F_MUSTSCAN, F_UDROP, F_KDROP = 0x1, 0x2, 0x4
F_CREATED, F_REMOVED, F_RENAMED, F_MODIFIED = 0x100, 0x200, 0x800, 0x1000
F_ISFILE, F_ISDIR, F_ISSYMLINK = 0x10000, 0x20000, 0x40000

NONE_CREATE = {"kind": "none", "why": "a new file: only this line is kept"}
# A folder seen for the first time (an "mkdir" line): a go-back to before it leaves it as it is, as it leaves the files
# made in it. Folders have lines since 1 Dec (real Mac, XB12: three empty folders of a deleted Git repository were
# neither made again nor named, because only files were kept).
NONE_FOLDER = {"kind": "none", "why": "a new folder: only this line is kept", "folder": True}
# A chmod, chgrp or chown alone (real Mac run 27): what its line keeps is the settings themselves.
SETTINGS_FROM = "the settings its line kept"
SETTINGS_OTHER_FILE = ("a different file is at that place now than the one whose settings were changed, so its settings "
                       "were not changed")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def _copy_fd(rf, wf):
    while True:
        buf = os.read(rf, 1 << 20)
        if not buf:
            return
        view = memoryview(buf)
        while view:
            view = view[os.write(wf, view):]


def _same_owner(wf, st):
    """wf (a copy in root's store) is given to whoever owns st's file. If that fails the copy stays root's, and a
    person's own undo then refuses it (fail closed)."""
    with contextlib.suppress(OSError):
        os.fchown(wf, st.st_uid, st.st_gid)


# ---------------------------------------------------------------------------------------------
# The store folder, HELD: opened once (and checked by fstat), kept as an open folder, and every step on a file
# inside it names only a part relative to that folder (openat/linkat/renameat/unlinkat). Each use re-checks the
# held folder (same device and inode as when it was checked, still there, still root's, still closed to others)
# and that the path still leads to it, so a swap of the folder or of the whole volume after the check is refused,
# never written through. A Python without *at calls cannot hold it: nothing is kept (fail closed).
# ---------------------------------------------------------------------------------------------
_DIRF = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def dir_fd_problem():
    """None when this Python can work relative to a held folder, else why not."""
    sd = getattr(os, "supports_dir_fd", set())
    sf = getattr(os, "supports_follow_symlinks", set())
    miss = [f.__name__ for f in (os.open, os.mkdir, os.stat, os.unlink, os.rename, os.link) if f not in sd]
    if os.link not in sf or os.stat not in sf:
        miss.append("follow_symlinks=False")
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        miss.append("O_DIRECTORY/O_NOFOLLOW")
    return ("this system cannot work relative to an open folder (%s)" % ", ".join(miss)) if miss else None


class Store:
    """An open, checked store folder (<volume>/.scriptkitty)."""

    def __init__(self, path, fd, root_uids):
        self.path, self.fd, self.root_uids = path, fd, tuple(root_uids)
        st = os.fstat(fd)
        self.ident = (st.st_dev, st.st_ino)

    def check(self):
        """Raise OSError(EPERM) unless the held folder is still the folder that was checked."""
        try:
            st = os.fstat(self.fd)
        except OSError as e:
            raise OSError(errno.EPERM, "the store folder can no longer be read (%s)" % (e.strerror or e))
        if (st.st_dev, st.st_ino) != self.ident or st.st_nlink == 0:
            raise OSError(errno.EPERM, "the store folder was removed or replaced")
        if st.st_uid not in self.root_uids or st.st_mode & 0o022:
            raise OSError(errno.EPERM, "the store folder is no longer root's own")
        try:
            cur = os.lstat(self.path)
        except OSError:
            raise OSError(errno.EPERM, "the store folder was moved away") from None
        if (cur.st_dev, cur.st_ino) != self.ident:
            raise OSError(errno.EPERM, "the store folder was swapped for another")

    def use(self):
        self.check()
        return self.fd

    def mkdir(self, rel):
        try:
            os.mkdir(rel, 0o700, dir_fd=self.use())
        except FileExistsError:
            pass

    def listdir(self, rel):
        try:
            fd = os.open(rel, _DIRF, dir_fd=self.use())
        except FileNotFoundError:
            return []
        try:
            return os.listdir(fd)
        finally:
            os.close(fd)

    def close(self):
        fd, self.fd = self.fd, -1
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)

    def __del__(self):
        self.close()


class StorePath(str):
    """A place inside a held store: its text is the real path (for words and for tests), but every file call made
    on it goes relative to the held folder (see Store)."""

    def __new__(cls, store, rel):
        s = str.__new__(cls, os.path.join(store.path, rel))
        s.store, s.rel = store, rel
        return s


def _fd_of(p):
    if isinstance(p, StorePath):
        return p.store.use()
    return p.dirfd if isinstance(p, _AtPath) else None


def _name_of(p):
    if isinstance(p, StorePath):
        return p.rel
    return p.name if isinstance(p, _AtPath) else str(p)


class _AtPath(str):
    """A name inside a folder already opened (GuardedPlatform): (dirfd, name), so a step there follows no link."""

    def __new__(cls, dirfd, name, shown):
        s = str.__new__(cls, shown)
        s.dirfd, s.name = dirfd, name
        return s


def _dirpath(p):
    """The folder a path is in; for a place in the store, still a place in the store ('' = the store itself)."""
    if isinstance(p, StorePath):
        d = os.path.dirname(p.rel)
        return StorePath(p.store, d) if d else None
    return os.path.dirname(p)


def _osopen(p, flags, mode=0o600):
    return os.open(_name_of(p), flags, mode, dir_fd=_fd_of(p))


def _digest_fd(fd, limit):
    """Closes fd.  See Platform.digest."""
    try:
        st = os.fstat(fd)
        sha = None
        if _stat.S_ISREG(st.st_mode) and st.st_size <= limit:
            h = hashlib.sha256()
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    break
                h.update(b)
            sha = h.hexdigest()
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "dev": st.st_dev, "ino": st.st_ino, "sha": sha,
                "mode": st.st_mode, "uid": st.st_uid, "gid": st.st_gid}
    finally:
        os.close(fd)


class NotYours(PermissionError):
    """A kept file that is not the person's own (root_owned: it is root's). Raised for a person's own undo."""

    def __init__(self, msg, root_owned=False):
        super().__init__(msg)
        self.root_owned = root_owned


def uncovered_words(vol, why):
    """What a person is told about a disk that keeps nothing. (The word 'watch' is not used in anything said.)"""
    if Platform.NO_OWNERS in why or Platform.BY_PERSON in why:
        try:
            top_admins = os.stat(vol).st_uid == 0
        except OSError:
            top_admins = False
        if top_admins:
            return ("Nothing on %s can be undone: it does not keep owners (or a person mounted it), so ScriptKitty "
                    "cannot keep old versions there safely. To cover it, mount it with owners on: "
                    "sudo diskutil enableOwnership %s" % (vol, shlex.quote(vol)))
        # real Mac run 9 (21 Nov): the second command showed only after the first was typed (exam 21 Nov, finding 9)
        q = shlex.quote(vol)
        return ("Nothing on %s can be undone: it does not keep owners (or a person mounted it), so ScriptKitty "
                "cannot keep old versions there safely. To cover it, mount it with owners on and give its top folder "
                "to an administrator; everyone can still add files there: "
                "sudo diskutil enableOwnership %s && sudo chown root:wheel %s && sudo chmod 1777 %s" % (vol, q, q, q))
    if why == "the top folder of %s could be changed by someone other than an administrator" % vol:
        # real Mac run 3 (21 Nov): after `sudo diskutil enableOwnership` a person's own disk met this reason, and it named
        # no way on. An administrator's top folder that everyone may still add to (sticky, as /tmp) is one ScriptKitty trusts.
        return ("Nothing on %s can be undone: its top folder belongs to a person, so someone other than an administrator "
                "could change what ScriptKitty keeps there. To cover it, give the top folder to an administrator; everyone "
                "can still add files there: sudo chown root:wheel %s && sudo chmod 1777 %s" % (vol, shlex.quote(vol), shlex.quote(vol)))
    return "Nothing on %s can be undone: %s, so ScriptKitty cannot keep old versions there safely." % (vol, why)


def whose(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except (KeyError, OverflowError, TypeError):
        return "someone else (user %s)" % uid


OLD_COPIES_SAY = ("%d old copies were kept before ScriptKitty marked copies with their owner, so only an "
                  "administrator can put them back: sudo sk undo and the number of the change")
OLD_COPY_SAY_ONE = ("1 old copy was kept before ScriptKitty marked copies with their owner, so only an "
                    "administrator can put it back: sudo sk undo and the number of the change")


def old_copies_say(n):
    """The count sentence for old owner-less copies, in agreement with its number (round 6)."""
    return OLD_COPY_SAY_ONE if n == 1 else OLD_COPIES_SAY % n


def made_after_words(n):
    """A go-back's line for the files made after its time (the Mac leaves them), 1 or many (round 6: the
    window said "1 of these were made after that time")."""
    return ("%s made after that time. ScriptKitty on a Mac leaves new files as they are; it does not remove %s."
            % ("1 of these was" if n == 1 else "%d of these were" % n, "it" if n == 1 else "them"))
OLD_COPY = ("This old copy was kept before ScriptKitty marked copies with their owner. "
            "Put it back with: sudo sk undo %d")


# ---------------------------------------------------------------------------------------------
# Platform: every operating-system call lives here.
# ---------------------------------------------------------------------------------------------
class Platform:
    DATA = "/System/Volumes/Data"

    def now(self):
        return time.time()

    # --- files
    def lstat(self, path):
        try:
            if isinstance(path, StorePath):
                return os.stat(path.rel, dir_fd=path.store.use(), follow_symlinks=False)
            return os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None

    def walk_files(self, root, skip, denied, dirs=None):
        """(path, lstat) of every plain file under root. dirs: a dict that also gets every folder under root the walk
        goes into (not root itself), path -> lstat (Engine.dirs)."""
        stack = [root]
        while stack:
            d = stack.pop()
            if skip(d):
                continue
            try:
                it = os.scandir(d)
            except OSError:
                denied.add(d)
                continue
            with it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                            if dirs is not None and not skip(e.path):
                                dirs[e.path] = e.stat(follow_symlinks=False)
                        elif e.is_file(follow_symlinks=False):
                            yield e.path, e.stat(follow_symlinks=False)
                    except OSError:
                        continue

    def link(self, src, dst):
        if isinstance(src, StorePath) or isinstance(dst, StorePath):     # a place in the held store
            os.link(_name_of(src), _name_of(dst), src_dir_fd=_fd_of(src), dst_dir_fd=_fd_of(dst),
                    follow_symlinks=False)
            return
        os.link(src, dst)

    def unlink(self, path):
        if isinstance(path, StorePath):
            os.unlink(path.rel, dir_fd=path.store.use())
            return
        os.unlink(path)

    def replace(self, src, dst):
        if isinstance(src, StorePath) or isinstance(dst, StorePath):
            os.rename(_name_of(src), _name_of(dst), src_dir_fd=_fd_of(src), dst_dir_fd=_fd_of(dst))
            return
        os.replace(src, dst)

    def makedirs(self, path, mode=0o700):
        if isinstance(path, StorePath):
            path.store.mkdir(path.rel)
            return
        os.makedirs(path, mode=mode, exist_ok=True)

    def listdir_inodes(self, d):
        out = {}
        try:
            if isinstance(d, StorePath):
                fd = os.open(d.rel, _DIRF, dir_fd=d.store.use())
                try:
                    with os.scandir(fd) as it:
                        for e in it:
                            out[e.inode()] = e.name
                finally:
                    os.close(fd)
                return out
            with os.scandir(d) as it:
                for e in it:
                    out[e.inode()] = e.name
        except FileNotFoundError:
            pass
        return out

    def copy_into(self, src, dst):
        """A copy of src at dst (in root's own store) that belongs to whoever src's file belongs to, read from the
        file actually opened (fstat): a copy of a file that was not the person's stays not theirs, so a later
        undo by that person refuses it (GuardedPlatform._theirs)."""
        if _dirpath(dst):
            self.makedirs(_dirpath(dst))
        nf = getattr(os, "O_NOFOLLOW", 0)
        rf = _osopen(src, os.O_RDONLY | nf | getattr(os, "O_NONBLOCK", 0))
        try:
            st = os.fstat(rf)
            if not _stat.S_ISREG(st.st_mode):
                raise OSError(errno.EINVAL, "that is not a plain file")
            wf = _osopen(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | nf, 0o600)
            try:
                _copy_fd(rf, wf)
                _same_owner(wf, st)
                os.fchmod(wf, _stat.S_IMODE(st.st_mode) & 0o777)
                with contextlib.suppress(OSError, NotImplementedError):
                    os.utime(wf, ns=(st.st_atime_ns, st.st_mtime_ns))
                os.fsync(wf)
            finally:
                os.close(wf)
        finally:
            os.close(rf)

    # --- copy-on-write copies (APFS clones) for edits inside a file (Engine.shelve)
    _libc = None

    def _clone_fd(self, rf, dst):
        """An APFS clone of the open file rf at dst, a place in the held store that must not exist yet: it shares the
        file's blocks until one of them is written. macOS only: fclonefileat(srcfd, dst_dirfd, name, flags), macOS
        10.13 and later, from its man page (not run on a Mac by this author). A disk that cannot clone (HFS+, exFAT)
        answers ENOTSUP; another disk than the file's answers EXDEV."""
        if sys.platform != "darwin":
            raise OSError(errno.ENOTSUP, "copy-on-write copies are made on a Mac only")
        if Platform._libc is None:
            lib = ctypes.CDLL(None, use_errno=True)
            lib.fclonefileat.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            lib.fclonefileat.restype = ctypes.c_int
            Platform._libc = lib
        dfd = _fd_of(dst)
        if Platform._libc.fclonefileat(rf, -2 if dfd is None else dfd, os.fsencode(_name_of(dst)), 0) != 0:
            e = ctypes.get_errno()
            raise OSError(e, os.strerror(e))

    def clone_into(self, src, dst):
        """A copy-on-write copy of src at dst (in root's held store), owned like src (as copy_into does, so a person's
        own undo can tell whose it is). -> the fstat of src that the copy holds. If src was written while the copy was
        made (its size or time moved), the copy is removed and OSError(EAGAIN) raised: it may hold half of a write."""
        nf = getattr(os, "O_NOFOLLOW", 0)
        nb = getattr(os, "O_NONBLOCK", 0)
        rf = _osopen(src, os.O_RDONLY | nf | nb)
        try:
            st = os.fstat(rf)
            if not _stat.S_ISREG(st.st_mode):
                raise OSError(errno.EINVAL, "that is not a plain file")
            self._clone_fd(rf, dst)
            st2 = os.fstat(rf)
            if (st2.st_size, st2.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
                with contextlib.suppress(OSError):
                    self.unlink(dst)
                raise OSError(errno.EAGAIN, "it was being written while its copy was made")
            wf = _osopen(dst, os.O_RDONLY | nf | nb)
            try:
                _same_owner(wf, st)
            finally:
                os.close(wf)
            return st
        finally:
            os.close(rf)

    def clone_out(self, src, dst):
        """A NEW file at dst (which must not exist) with src's bytes, owner, mode and times: an APFS clone where the disk
        can make one (it shares src's blocks until one of them is written, so it costs no room), else a copy. The go-back
        puts a kept link back this way (row m6, real Mac run 23): never the kept file itself, so an edit in place after
        the put-back writes into the person's own file and the kept version stays as it was.  -> "clone" or "copy"."""
        nf = getattr(os, "O_NOFOLLOW", 0)
        rf = _osopen(src, os.O_RDONLY | nf | getattr(os, "O_NONBLOCK", 0))
        try:
            st = os.fstat(rf)
            if not _stat.S_ISREG(st.st_mode):
                raise OSError(errno.EINVAL, "that is not a plain file")
            try:
                self._clone_fd(rf, dst)
                how = "clone"
            except OSError as e:
                if e.errno not in NO_CLONES:
                    raise
                how = "copy"
                wf = os.open(_name_of(dst), os.O_WRONLY | os.O_CREAT | os.O_EXCL | nf, 0o600, dir_fd=_fd_of(dst))
                try:
                    os.lseek(rf, 0, os.SEEK_SET)
                    _copy_fd(rf, wf)
                except BaseException:
                    os.close(wf)
                    with contextlib.suppress(OSError):
                        os.unlink(_name_of(dst), dir_fd=_fd_of(dst))
                    raise
                os.close(wf)
            try:
                # Opened to READ only: owner, mode and times are set by fchown/fchmod/futimens, which need the file's
                # owner (or root), not a right to write. A clone carries the kept file's mode, so a kept 0444 file
                # (read-only) made a clone the caller could not reopen for writing unless it was root (a checker's nit
                # on row m6, measured: tests/mac/check-mac-clone-readonly.py).
                wf = os.open(_name_of(dst), os.O_RDONLY | nf | getattr(os, "O_NONBLOCK", 0), dir_fd=_fd_of(dst))
                try:
                    # The name was made a moment ago in the person's folder, and the person may rename anything over it
                    # between the clone and this open (a hard link to another person's file, a fifo): only the clone
                    # just made gets an owner and a mode, never what was swapped in (6 Dec).
                    nst = os.fstat(wf)
                    if not _stat.S_ISREG(nst.st_mode) or nst.st_nlink != 1 or nst.st_uid not in (st.st_uid, os.geteuid()):
                        raise PermissionError("something else was put at %s while ScriptKitty made it, so ScriptKitty "
                                              "did not touch it" % _name_of(dst))
                    _same_owner(wf, st)
                    os.fchmod(wf, _stat.S_IMODE(st.st_mode) & 0o777)     # as copy_into: no set-id bit is handed on
                    with contextlib.suppress(OSError, NotImplementedError):
                        os.utime(wf, ns=(st.st_atime_ns, st.st_mtime_ns))
                    os.fsync(wf)
                finally:
                    os.close(wf)
            except BaseException:
                with contextlib.suppress(OSError):          # no half-made file is left in the person's folder
                    os.unlink(_name_of(dst), dir_fd=_fd_of(dst))
                raise
            return how
        finally:
            os.close(rf)

    def free_room(self, vol):
        """(free bytes, size in bytes) of the disk mounted at vol (it only reads; nothing is written by path)."""
        s = os.statvfs(vol)
        return s.f_bavail * s.f_frsize, s.f_blocks * s.f_frsize

    # --- the store's own folder (<volume>/.scriptkitty)
    ROOT_UID = 0                      # who must own the store and the folders above it (a fake changes it)
    MNT_IGNORE_OWNERSHIP = 0x00200000

    def mount_info(self, fd):
        """(f_owner, f_flags) of the file system fd is on (macOS fstatfs through ctypes), or None."""
        if sys.platform != "darwin":
            return None
        try:
            import platform as _pf
            libc = ctypes.CDLL(None, use_errno=True)
            fn = libc["fstatfs$INODE64"] if _pf.machine() == "x86_64" else libc["fstatfs"]
            buf = ctypes.create_string_buffer(4096)          # struct statfs (64-bit inode form) is 2168 bytes
            if fn(ctypes.c_int(fd), buf) != 0:
                return None
            return struct.unpack_from("=I", buf, 56)[0], struct.unpack_from("=I", buf, 64)[0]
        except (OSError, AttributeError, ValueError):
            return None

    def _open_trusted(self, d, what, dir_fd=None):
        """(fd of folder d, None) when d is a real folder owned by root that no one else may change entries of;
        else (None, why)."""
        try:
            fd = os.open(d, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
        except OSError as e:
            return None, "%s is not a plain folder (%s)" % (what, e.strerror or e)
        st = os.fstat(fd)
        m = st.st_mode
        if (st.st_uid not in (0, self.ROOT_UID) or (m & _stat.S_IWOTH and not m & _stat.S_ISVTX)
                or (m & _stat.S_IWGRP and st.st_gid not in (0, 80) and not m & _stat.S_ISVTX)):
            os.close(fd)
            return None, "%s could be changed by someone other than an administrator" % what
        return fd, None

    NO_OWNERS = "it is set to ignore who owns its files"
    BY_PERSON = "it was mounted by a person, not by the system"

    def _check_volume(self, vol):
        """(fd of the volume's top folder, None) when the disk itself is one ScriptKitty may keep files on; else
        (None, why). Every folder above the volume is a real folder only an administrator can change; the volume is
        mounted by the system with owners honoured (a disk a person mounted, or one set to ignore owners, as most
        external disks are, keeps nothing)."""
        vol = os.path.normpath(vol)
        if vol not in (self.DATA, "/"):
            # How the disk is mounted comes first: on a real Mac (run 2, 21 Nov) a disk with owners off and one a
            # person mounted were both said as "its top folder could be changed by someone other than an
            # administrator" (on such a disk every folder looks like the viewer's), so the plain reason and the
            # command that covers it (enableOwnership) never showed.
            try:
                mfd = os.open(vol, _DIRF)
            except OSError as e:
                return None, "the top folder of %s is not a plain folder (%s)" % (vol, e.strerror or e)
            try:
                mi = self.mount_info(mfd)
            finally:
                os.close(mfd)
            if mi is None:
                return None, "the disk %s could not be checked" % vol
            if mi[0] not in (0, self.ROOT_UID):
                return None, "the disk %s: %s" % (vol, self.BY_PERSON)
            if mi[1] & self.MNT_IGNORE_OWNERSHIP:
                return None, "the disk %s: %s" % (vol, self.NO_OWNERS)
            parts = vol.strip("/").split("/")
            for i in range(len(parts)):
                fd, why = self._open_trusted("/" + "/".join(parts[:i]), "a folder above " + vol)
                if fd is None:
                    return None, why
                os.close(fd)
        vfd, why = self._open_trusted(vol, "the top folder of " + vol)
        if vfd is None:
            return None, why
        if vol not in (self.DATA, "/"):
            mi = self.mount_info(vfd)            # again on the folder held: the disk may have changed since
            why = None
            if mi is None:
                why = "the disk %s could not be checked" % vol
            elif mi[0] not in (0, self.ROOT_UID):
                why = "the disk %s: %s" % (vol, self.BY_PERSON)
            elif mi[1] & self.MNT_IGNORE_OWNERSHIP:
                why = "the disk %s: %s" % (vol, self.NO_OWNERS)
            if why:
                os.close(vfd)
                return None, why
        return vfd, None

    def disk_problem(self, vol):
        """None when the disk itself is fine for keeping old versions; else why not. Makes nothing."""
        vfd, why = self._check_volume(vol)
        if vfd is not None:
            os.close(vfd)
        return why

    def external_volumes(self):
        """Mount points of disks other than the system's own (a USB disk, a disk image): /Volumes/<name> that is a
        real folder on its own device. Nothing off a Mac."""
        if sys.platform != "darwin":
            return []
        out = []
        try:
            sysdev = os.stat(self.DATA).st_dev
            with os.scandir("/Volumes") as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False) and e.stat(follow_symlinks=False).st_dev != sysdev:
                            out.append(e.path)
                    except OSError:
                        continue
        except OSError:
            pass
        return sorted(out)

    def open_store(self, store, vol):
        """(a held Store, None) when root may keep files in store (<vol>/.scriptkitty, made 0700 if missing); else
        (None, why). A person must not be able to make that folder, or a link in its place, before ScriptKitty first
        uses the volume: they would then choose where root writes and what a restore reads. So: the disk is fine
        (_check_volume); the store is a real folder (never a link), on that disk, owned by root, that no one else can
        write; and it is then HELD open: every later step goes relative to it (class Store)."""
        why = dir_fd_problem()
        if why:
            return None, why
        vol = os.path.normpath(vol)
        vfd, why = self._check_volume(vol)
        if vfd is None:
            return None, why
        try:
            name = os.path.basename(store)
            try:
                os.mkdir(name, 0o700, dir_fd=vfd)
            except FileExistsError:
                pass
            except OSError as e:
                return None, "its store folder could not be made (%s)" % (e.strerror or e)
            sfd, why = self._open_trusted(name, "the store folder " + store, dir_fd=vfd)
            if sfd is None:
                return None, why
            st = os.fstat(sfd)
            if st.st_uid != self.ROOT_UID or st.st_mode & 0o022:
                os.close(sfd)
                return None, "the store folder %s is not root's own" % store
            if st.st_dev != os.fstat(vfd).st_dev:
                os.close(sfd)
                return None, "the store folder %s is on a different disk than %s" % (store, vol)
            return Store(store, sfd, (0, self.ROOT_UID)), None
        finally:
            os.close(vfd)

    def store_problem(self, store, vol):
        """None when root may keep files in store; else why not (the store is opened, checked and closed)."""
        h, why = self.open_store(store, vol)
        if h is not None:
            h.close()
        return why

    def digest(self, path, limit=VERIFY_HASH_MAX):
        """-> {size, mtime_ns, dev, ino, sha} of a plain file (sha None above `limit`, said in VERIFY_HASH_MAX's
        comment), or None when it is not there.  Opened with no link followed and without waiting (a fifo put at the
        name would keep the open waiting for a writer forever: hosted Mac 6 Dec, mac-shared).  Streaming: 1 MiB at a time."""
        try:
            fd = _osopen(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        except (FileNotFoundError, NotADirectoryError):
            return None
        return _digest_fd(fd, limit)

    def write_in_place(self, src, dst):
        """Put src's bytes into dst keeping dst's inode (and its mode); make dst if it is missing."""
        nf = getattr(os, "O_NOFOLLOW", 0)
        if self.lstat(dst) is None:
            self.makedirs(os.path.dirname(dst), 0o755)
            rf = _osopen(src, os.O_RDONLY | nf | getattr(os, "O_NONBLOCK", 0))
            try:
                st = os.fstat(rf)
                wf = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nf, _stat.S_IMODE(st.st_mode) or 0o600)
                try:
                    _copy_fd(rf, wf)
                    with contextlib.suppress(OSError, NotImplementedError):
                        os.utime(wf, ns=(st.st_atime_ns, st.st_mtime_ns))
                finally:
                    os.close(wf)
            finally:
                os.close(rf)
            return
        nb = getattr(os, "O_NONBLOCK", 0)
        dfd = os.open(dst, os.O_RDWR | nb)          # without waiting: a fifo at the name would wait for a reader
        if not _stat.S_ISREG(os.fstat(dfd).st_mode):
            os.close(dfd)
            raise PermissionError("that is not a plain file, so ScriptKitty did not write it")
        with os.fdopen(_osopen(src, os.O_RDONLY | nf | nb), "rb") as s, os.fdopen(dfd, "r+b") as d:
            d.seek(0)
            d.truncate()
            shutil.copyfileobj(s, d)
            d.flush()
            os.fsync(d.fileno())

    def set_settings(self, path, ws):
        """Give the file at path the permissions, owner and group in ws (a line's kept settings), never following a
        link; checked on the opened file (_settings_checks).  The go-back's own platforms check more (GuardedPlatform)."""
        fd = _osopen(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            st = os.fstat(fd)
            _settings_checks(st, ws)
            _apply_settings(fd, st, ws)
        finally:
            os.close(fd)

    # --- volumes
    def volume_root(self, path):
        if sys.platform == "darwin" and os.path.isdir(self.DATA):
            try:
                if os.stat(path).st_dev == os.stat(self.DATA).st_dev:
                    return self.DATA
            except OSError:
                pass
        p = os.path.abspath(path)
        dev = os.stat(p).st_dev
        while p != "/" and os.stat(os.path.dirname(p)).st_dev == dev:
            p = os.path.dirname(p)
        return p

    def volume_rel(self, vol, path):
        if vol == self.DATA and not path.startswith(self.DATA):
            return path.lstrip("/")
        return os.path.relpath(path, vol)

    # --- snapshots (tmutil, mount_apfs)
    def _run(self, argv, timeout=180):
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    def _snap_vol(self):
        return self.DATA if os.path.isdir(self.DATA) else "/"

    def snapshot_create(self):
        rc, out, err = self._run(["/usr/bin/tmutil", "localsnapshot"])
        m = re.search(r"(\d{4}-\d\d-\d\d-\d{6})", out)
        if rc != 0 or not m:
            raise OSError((err or out or "tmutil failed").strip())
        return m.group(1)

    @staticmethod
    def snap_epoch(date):
        return time.mktime(datetime.datetime.strptime(date, "%Y-%m-%d-%H%M%S").timetuple())

    def snapshots(self):
        rc, out, err = self._run(["/usr/bin/tmutil", "listlocalsnapshots", self._snap_vol()])
        if rc != 0:
            raise OSError((err or out or "tmutil failed").strip())
        res = []
        for m in re.finditer(r"(com\.apple\.TimeMachine\.(\d{4}-\d\d-\d\d-\d{6})(?:\.local)?)", out):
            res.append({"name": m.group(1), "date": m.group(2), "t": self.snap_epoch(m.group(2))})
        return sorted(res, key=lambda s: s["t"])

    def snapshot_delete(self, date):
        rc, out, err = self._run(["/usr/bin/tmutil", "deletelocalsnapshots", date])
        if rc != 0:
            raise OSError((err or out or "tmutil failed").strip())

    @contextlib.contextmanager
    def open_snapshot(self, snap, vol):
        rc, out, err = self._run(["/bin/df", "-P", vol])
        lines = out.strip().splitlines()
        if rc != 0 or len(lines) < 2:
            raise OSError("could not find the disk device of " + vol)
        dev = lines[1].split()[0]
        mnt = tempfile.mkdtemp(prefix="sk-snap-")
        rc, out, err = self._run(["/sbin/mount_apfs", "-o", "rdonly,nobrowse", "-s", snap["name"], dev, mnt])
        if rc != 0:
            os.rmdir(mnt)
            raise OSError("could not open the snapshot: " + (err or out).strip())
        try:
            yield _SnapReader(mnt, self, vol)
        finally:
            self._run(["/sbin/umount", mnt])
            with contextlib.suppress(OSError):
                os.rmdir(mnt)

    # --- who is on the other end of a unix socket
    def peer_uid(self, conn):
        """The uid of the process that connected, or None (the caller is then refused)."""
        try:
            if sys.platform == "darwin":
                return parse_xucred(conn.getsockopt(0, 1, 128))   # SOL_LOCAL, LOCAL_PEERCRED
            return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                       struct.calcsize("3i")))[1]
        except Exception:       # any failure at all: no uid, so the caller is refused
            return None

    # --- FSEvents (blocks forever)
    def watch(self, roots, callback, latency=0.2, started=None):
        c = ctypes
        cf = c.CDLL(ctypes.util.find_library("CoreFoundation"))
        cs = c.CDLL(ctypes.util.find_library("CoreServices"))
        cf.CFStringCreateWithCString.restype = c.c_void_p
        cf.CFStringCreateWithCString.argtypes = [c.c_void_p, c.c_char_p, c.c_uint32]
        cf.CFArrayCreateMutable.restype = c.c_void_p
        cf.CFArrayCreateMutable.argtypes = [c.c_void_p, c.c_long, c.c_void_p]
        cf.CFArrayAppendValue.argtypes = [c.c_void_p, c.c_void_p]
        cbs = c.addressof(c.c_char.in_dll(cf, "kCFTypeArrayCallBacks"))
        arr = cf.CFArrayCreateMutable(None, 0, cbs)
        for r in roots:
            cf.CFArrayAppendValue(arr, cf.CFStringCreateWithCString(None, os.fsencode(r), 0x08000100))
        CB = c.CFUNCTYPE(None, c.c_void_p, c.c_void_p, c.c_size_t, c.c_void_p,
                         c.POINTER(c.c_uint32), c.POINTER(c.c_uint64))
        data = self.DATA

        def _cb(stream, info, n, paths, flags, ids):
            try:
                a = c.cast(paths, c.POINTER(c.c_char_p))
                evs = []
                for i in range(n):
                    p = os.fsdecode(a[i])
                    if p.startswith(data + "/"):
                        p = p[len(data):]
                    evs.append((p, flags[i]))
                callback(evs)
            except Exception as e:  # never let an exception cross back into CoreServices
                log("fsevents callback error:", repr(e))
        self._cb = CB(_cb)  # keep alive
        cs.FSEventStreamCreate.restype = c.c_void_p
        cs.FSEventStreamCreate.argtypes = [c.c_void_p, CB, c.c_void_p, c.c_void_p, c.c_uint64,
                                           c.c_double, c.c_uint32]
        stream = cs.FSEventStreamCreate(None, self._cb, None, arr, 0xFFFFFFFFFFFFFFFF, latency,
                                        0x10 | 0x2)  # FileEvents | NoDefer
        if not stream:
            raise OSError("FSEventStreamCreate failed")
        cf.CFRunLoopGetCurrent.restype = c.c_void_p
        mode = c.c_void_p.in_dll(cf, "kCFRunLoopDefaultMode")
        cs.FSEventStreamScheduleWithRunLoop.argtypes = [c.c_void_p, c.c_void_p, c.c_void_p]
        cs.FSEventStreamStart.argtypes = [c.c_void_p]
        cs.FSEventStreamStart.restype = c.c_ubyte
        cs.FSEventStreamScheduleWithRunLoop(stream, cf.CFRunLoopGetCurrent(), mode)
        if not cs.FSEventStreamStart(stream):
            raise OSError("FSEventStreamStart failed")
        if started:
            started()
        cf.CFRunLoopRun()


def parse_xucred(buf):
    """uid out of a struct xucred (u_int cr_version; uid_t cr_uid; short cr_ngroups; gid_t cr_groups[16]).
    None unless the version is 0 and the group count is sane: a layout that is not the one expected
    must refuse, not guess."""
    if not isinstance(buf, (bytes, bytearray)) or len(buf) < 10:
        return None
    version, uid, ngroups = struct.unpack("=IIh", bytes(buf[:10]))
    if version != 0 or not 0 <= ngroups <= 16:
        return None
    return uid


class _SnapReader:
    def __init__(self, mnt, p, vol):
        self.mnt, self.p, self.vol = mnt, p, vol

    def src_of(self, path):
        """Where path is inside the mounted snapshot."""
        return os.path.join(self.mnt, self.p.volume_rel(self.vol, path))

    def copy_out(self, path, dest):
        src = self.src_of(path)
        if not os.path.isfile(src):
            raise FileNotFoundError("the file is not in that snapshot")
        self.p.copy_into(src, dest)


# ---------------------------------------------------------------------------------------------
# Diary
# ---------------------------------------------------------------------------------------------
class Diary:
    def __init__(self, path):
        self.path = path
        self.lockpath = path + ".lock"

    def _last_n(self):
        try:
            with open(self.path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 65536))
                tail = f.read().splitlines()
        except FileNotFoundError:
            return 0
        for line in reversed(tail):
            try:
                return int(json.loads(line)["n"])
            except Exception:
                continue
        return 0

    def append(self, now, **fields):
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        with open(self.lockpath, "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            rec = {"n": self._last_n() + 1, "t": round(now, 3)}
            rec.update(fields)
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (json.dumps(rec, separators=(",", ":")) + "\n").encode())
            finally:
                os.close(fd)
            return rec

    def append_linked(self, now1, fields1, now2, fields2, link):
        """Two lines, numbered one after the other under one lock and written in one write, the first naming the
        second's number in `link` (gate name-every-loss-4, 11-27: the Mac bookmark line now comes after its snapshot's
        line, and the snapshot still says which bookmark it was taken for)."""
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        with open(self.lockpath, "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            n = self._last_n() + 1
            a = {"n": n, "t": round(now1, 3)}
            a.update(fields1)
            a[link] = n + 1
            b = {"n": n + 1, "t": round(max(now2, now1), 3)}
            b.update(fields2)
            data = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in (a, b)).encode()
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
            return a, b

    def read(self):
        out = []
        try:
            with open(self.path, "rb") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except FileNotFoundError:
            pass
        return out


# ---------------------------------------------------------------------------------------------
# Engine: watches, keeps, logs. Plain Python over Platform.
# ---------------------------------------------------------------------------------------------
class Engine:
    def __init__(self, p, state_dir=STATE_DIR, roots=None, keep=DEFAULT_KEEP):
        self.p = p
        self.state_dir = state_dir
        self.roots = list(roots or DEFAULT_ROOTS)
        self.keep = keep
        self.diary = Diary(os.path.join(state_dir, "diary.jsonl"))
        # (need, limit) -> None, or how late the service still is: how a go-back's own bookmark ("To take this back")
        # waits for the service after its snapshot (gate name-every-loss-6 risk 0, 11-27). None: no wait (a check's engine).
        self.mark_wait = None
        self.mark_sleep = time.sleep    # how that wait sleeps until SETTLE has passed (a check gives its fake clock's)
        self.lock = threading.RLock()
        self.index = {}      # path -> (dev, ino, size, mtime_ns, (permissions, uid, gid)): the last item is shared (_meta)
        # folder path -> (permissions, uid, gid) when last seen: a folder deleted gets an "rmdir" line that keeps them, so
        # a go-back makes it again, empty or not (reconcile_dirs)
        self.dirs = {}
        self._metas = {}     # (permissions, uid, gid) -> that same tuple, so each file's entry holds one pointer to it
        self.ino_path = {}   # (dev, ino) -> path
        self.vols = {}       # dev -> volume root
        self.store_idx = {}  # volume root -> {ino: link name}
        self.snaps = []
        self.snap_error = None
        self.denied = set()
        self.unprotected = 0
        self.inplace_seen = False
        self.last_snap = 0.0
        self.last_prune = 0.0
        self.last_retry = 0.0
        self._store_why = {}  # volume root -> why nothing is kept there (only failures are remembered)
        self._stores = {}     # volume root -> the HELD Store (class Store), opened and checked once
        self._store_noted = set()
        self.shelf = {}       # (volume root, ino) -> (name in <store>/shelf, size, mtime_ns, uid) of the copy kept now
        self.no_clones = {}   # volume root -> why no copy-on-write copy can be made there (until the next start)
        self.room_low = False # the disk is nearly full: no copies are made (SHELF_FLOOR)
        self.big_short = {}   # (volume root, ino) -> (size, free room) of a file over SHELF_MAX left without a copy
        self.last_room = 0.0
        self._eseq = 0
        self._cloned_on = set()   # volume roots where a clone has been made
        self._shelf_made = set()  # volume roots whose <store>/shelf folder was made by this run

    # --- store layout
    def store(self, vol):
        return os.path.join(vol, ".scriptkitty")

    def links_dir(self, vol):
        return os.path.join(self.store(vol), "links")

    def now_dir(self, vol):
        return os.path.join(self.store(vol), "now")

    def _note_nothing(self, vol, why):
        if vol not in self._store_noted:
            self._store_noted.add(vol)
            self.diary.append(self.p.now(), op="note", note="nothing is kept on %s: %s" % (vol, why))

    def _store(self, vol):
        """(the held Store, None) or (None, why). The folder is opened and checked ONCE and then held; each call
        re-checks the held folder by fstat (and that the path still leads to it), so a swap after the check is
        refused. A refusal is remembered until the next walk, prune or go-back tries again from the path."""
        h = self._stores.get(vol)
        if h is not None:
            try:
                h.check()
                return h, None
            except OSError as e:
                self._stores.pop(vol).close()
                why = "its store folder changed after it was checked (%s)" % (e.strerror or e)
                self._store_why[vol] = why
                self._note_nothing(vol, why)
                return None, why
        if vol in self._store_why:
            return None, self._store_why[vol]
        try:
            h, why = self.p.open_store(self.store(vol), vol)
        except OSError as e:
            h, why = None, "its store folder could not be checked (%s)" % (e.strerror or e)
        if h is None:
            self._store_why[vol] = why
            self._note_nothing(vol, why)
            return None, why
        self._stores[vol] = h
        return h, None

    def main_disk_words(self, check=False):
        """The sentence for a Mac whose main disk keeps nothing (its store failed; real Mac row 6, 21 Nov, where only a
        diary note said so; exam 21 Nov, finding 8), or None. check: look again from the path (`sk status` runs in a
        process of its own); else only what the service already found."""
        why = self.store_why(self.p.DATA) if check else self._store_why.get(self.p.DATA)
        return ("Nothing on this Mac can be undone right now: %s. Restart ScriptKitty with sudo sk restart; if this "
                "stays, reinstall it." % why.rstrip(".")) if why else None

    def store_why(self, vol):
        """None when the store of vol is safe to use (Platform.open_store), else why nothing is kept there."""
        return self._store(vol)[1]

    def check_store(self, vol):
        """The held store of vol, or OSError(EPERM, why)."""
        h, why = self._store(vol)
        if h is None:
            raise OSError(errno.EPERM, why)
        return h

    def sp(self, vol, rel):
        """A place in the held store of vol (every file call on it goes relative to the held folder)."""
        return StorePath(self.check_store(vol), rel)

    def recheck_stores(self):
        """Try again, from the path, the volumes that were refused. A held store is never re-resolved by path."""
        self._store_why.clear()

    def close_stores(self):
        for h in self._stores.values():
            h.close()
        self._stores.clear()

    def link_is_ours(self, path, st):
        """True when the other link of this file (st: its fstat) is our own pointer in the store, so a count of two
        is the file plus our link and not a link someone else made."""
        try:
            vol = self.vol_of(path, st)
            if self.store_why(vol):
                return False
            lst = self.p.lstat(self.sp(vol, "links/%d-%d" % (st.st_dev, st.st_ino)))
        except OSError:
            return False
        return lst is not None and (lst.st_dev, lst.st_ino) == (st.st_dev, st.st_ino)

    def uncovered_disks(self):
        """[(disk, sentence)]: every disk with watched folders on it, and every other disk that is mounted, where
        NOTHING can be kept (it does not keep owners, or a person mounted it, or its store could not be made safe).
        Nothing is made on a disk to find this out. The system's own volume is never in it."""
        vols = set(self.vols.values())
        for r in self.roots:
            with contextlib.suppress(OSError):
                vols.add(self.p.volume_root(r))
        with contextlib.suppress(OSError):
            vols.update(self.p.external_volumes())
        out = []
        for v in sorted(vols):
            if v in (self.p.DATA, "/"):
                continue
            try:
                why = self.p.disk_problem(v) or self._store_why.get(v)
            except OSError as e:
                why = "it could not be checked (%s)" % (e.strerror or e)
            if why:
                out.append((v, uncovered_words(v, why)))
        return out

    def skip(self, path):
        s = path + "/"
        return "/.scriptkitty/" in s or any(x in s for x in SKIP_PARTS)

    def vol_of(self, path, st):
        v = self.vols.get(st.st_dev)
        if v is None:
            v = self.vols[st.st_dev] = self.p.volume_root(path)
        return v

    def _sidx(self, vol):
        if self.store_why(vol):
            return {}
        if vol not in self.store_idx:
            self.store_idx[vol] = self.p.listdir_inodes(self.sp(vol, "links"))
        return self.store_idx[vol]

    # --- links (the pointer trick)
    def ensure_link(self, path, st):
        """Return (name, stat_linked, why). name is None when no link could be made."""
        vol = self.vol_of(path, st)
        idx = self._sidx(vol)
        if st.st_ino in idx:
            return idx[st.st_ino], st, None
        try:
            self.check_store(vol)
            self.p.makedirs(self.sp(vol, "links"))
            tmp = self.sp(vol, "links/.new-%d" % os.getpid())
            with contextlib.suppress(FileNotFoundError):
                self.p.unlink(tmp)
            self.p.link(path, tmp)
            st2 = self.p.lstat(tmp)
            name = "%d-%d" % (st2.st_dev, st2.st_ino)
            self.p.replace(tmp, self.sp(vol, "links/" + name))
            idx[st2.st_ino] = name
            return name, st2, None
        except OSError as e:
            self.unprotected += 1
            return None, st, "could not make a link: " + (e.strerror or str(e))

    def kept_link(self, key, vol, state=None):
        """state = (size, mtime_ns) the diary last saw for this file.  The link is the very file, so a write in place
        that no notice caught (and then a delete or a replace) leaves it holding NEW bytes.  The state goes on the
        line; a go-back compares the kept file with it (decide) and takes the newest snapshot that matches instead."""
        name = self._sidx(vol).get(key[1])
        if name:
            k = {"kind": "link", "name": name, "vol": vol}
            if state:
                k["size"], k["mt"] = state[0], state[1]
            return k
        return {"kind": "none", "why": "no link had been made for the old file before the change"}

    # --- copies kept before edits inside a file (see SHELF_MAX)
    def shelve(self, path, st):
        """Make the copy-on-write copy of how the file at path is now, the old version its next edit inside will keep.
        -> the fstat the copy holds (the index takes it: a write between the look and the copy is then in the copy, and
        no later line can name a copy of the file as it already is), or None when no copy was made."""
        vol = self.vol_of(path, st)
        key = (vol, st.st_ino)
        had = self.shelf.get(key)
        if had and (had[1], had[2]) == (st.st_size, st.st_mtime_ns):
            return None                     # already a copy of it as it is (a rename keeps the file)
        self._unshelve(vol, st.st_ino)
        if vol in self.no_clones or self.room_low:
            return None
        if st.st_size > SHELF_MAX and not self._room_for_big(vol, st):
            return None
        if getattr(st, "st_flags", 0) & SHELF_SKIP_FLAGS or path.endswith(("-shm", "-wal")):
            return None
        try:
            self.check_store(vol)
            if vol not in self._shelf_made:
                self.p.makedirs(self.sp(vol, "shelf"))
                self._shelf_made.add(vol)
            tmp = self.sp(vol, "shelf/.new-%d" % os.getpid())
            with contextlib.suppress(FileNotFoundError):
                self.p.unlink(tmp)
            cst = self.p.clone_into(path, tmp)
            if (cst.st_dev, cst.st_ino) != (st.st_dev, st.st_ino):
                self.p.unlink(tmp)          # another file is at that name now: its own notice comes
                return None
            name = "%d-%d" % (cst.st_dev, cst.st_ino)
            self.p.replace(tmp, self.sp(vol, "shelf/" + name))
            self.shelf[key] = (name, cst.st_size, cst.st_mtime_ns, cst.st_uid)
            self._cloned_on.add(vol)
            return cst
        except OSError as e:
            # one file a clone refuses (a kind of file APFS will not clone) does not turn copies off for the disk:
            # a small file of ScriptKitty's own is cloned to tell the two apart
            if e.errno in NO_CLONES and vol not in self.no_clones and not self._probe_clones(vol):
                self.no_clones[vol] = e.strerror or str(e)
                self.diary.append(self.p.now(), op="note", note="edits inside files on %s cannot be kept as copies: "
                                  "this disk cannot make copy-on-write copies (%s)" % (vol, e.strerror or e))
            return None

    def _room_for_big(self, vol, st):
        """A file over SHELF_MAX: is there room for its old version if an edit wrote all of it over (free room, less
        the floor, at least its size)? When not, why is kept for its next change line (Engine.shelf_why)."""
        self.big_short.pop((vol, st.st_ino), None)
        try:
            free, size = self.p.free_room(vol)
        except OSError:
            return True                 # not measured: the clone itself costs nothing; the room look turns copies off
        if free - min(SHELF_FLOOR, size // 20) >= st.st_size:
            return True
        self.big_short[(vol, st.st_ino)] = (st.st_size, free)
        return False

    def _probe_clones(self, vol):
        """True when a clone can be made on vol (one was, or a small file of our own in the store clones now)."""
        if vol in self._cloned_on:
            return True
        a, b = self.sp(vol, "shelf/.probe-a"), self.sp(vol, "shelf/.probe-b")
        try:
            for x in (a, b):
                with contextlib.suppress(FileNotFoundError):
                    self.p.unlink(x)
            fd = _osopen(a, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                os.write(fd, b"ScriptKitty")
            finally:
                os.close(fd)
            self.p.clone_into(a, b)
            self._cloned_on.add(vol)
            return True
        except OSError:
            return False
        finally:
            for x in (a, b):
                with contextlib.suppress(OSError):
                    self.p.unlink(x)

    def _unshelve(self, vol, ino):
        self.big_short.pop((vol, ino), None)
        had = self.shelf.pop((vol, ino), None)
        if had:
            with contextlib.suppress(OSError):
                self.p.unlink(self.sp(vol, "shelf/" + had[0]))

    def _take_shelf(self, vol, old, t):
        """The copy of the file as the diary last saw it (old: its index entry), moved to <store>/now as a change's kept
        old version: {"name", "owner"}, or None when there is none of that version."""
        had = self.shelf.get((vol, old[1]))
        if not had or (had[1], had[2]) != (old[2], old[3]):
            return None
        self._eseq += 1
        name = "e%d-%d-%s" % (int(t), self._eseq, had[0])
        try:
            self.p.makedirs(self.sp(vol, "now"))
            self.p.replace(self.sp(vol, "shelf/" + had[0]), self.sp(vol, "now/" + name))
        except OSError as e:
            log("a kept copy could not be moved:", e)
            self._unshelve(vol, old[1])
            return None
        del self.shelf[(vol, old[1])]
        return {"name": name, "owner": had[3]}

    def shelf_why(self, vol, size, ino=None):
        """Why no copy of a file of this size is kept on vol before an edit inside it."""
        if vol in self.no_clones:
            return "this disk cannot make copy-on-write copies"
        short = self.big_short.get((vol, ino))
        if short:
            return ("it is %s and the disk had %s free when it was last seen, too little to keep its old version if all "
                    "of it were written over, so no copy of it was kept" % (_gb(short[0]), _gb(short[1])))
        if self.room_low:
            return "the disk was nearly full, so no copy of it was kept"
        return "no copy of it had been made"

    def check_room(self, now):
        """No copies while the disk is nearly full (an edit to a file with a copy needs new room for the blocks it
        writes; the copy keeps the old ones). Back above twice the floor, copies are made again from each file's next
        change on."""
        if now - self.last_room < ROOM_EVERY:
            return
        self.last_room = now
        vol = self.p.DATA if self.p.DATA in self._stores else next(iter(sorted(self._stores)), None)
        if vol is None:
            return
        try:
            free, size = self.p.free_room(vol)
        except OSError:
            return
        floor = min(SHELF_FLOOR, size // 20)
        if not self.room_low and free < floor:
            self.room_low = True
            for v, ino in list(self.shelf):
                self._unshelve(v, ino)
            self.diary.append(now, op="note", note="the disk is nearly full (%d MB free): edits inside files are not "
                              "kept as copies until there is room again" % (free >> 20))
        elif self.room_low and free >= 2 * floor:
            self.room_low = False
            self.diary.append(now, op="note", note="room again (%d MB free): edits inside files are kept as copies "
                              "from each file's next change on" % (free >> 20))

    # --- index
    def _meta(self, st):
        """(permissions with set-id and sticky bits, uid, gid) of a file, as ONE tuple shared by every file that has the
        same three (a chmod or chown alone is a change since 23 Nov: real Mac run 27's mode.txt).  Shared, each
        index entry costs one more pointer (8 bytes), not three more numbers: tests/mac/mac-meta-index-20261123.txt."""
        m = (_stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)
        return self._metas.setdefault(m, m)

    def _set(self, path, st):
        self.index[path] = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, self._meta(st))
        self.ino_path[(st.st_dev, st.st_ino)] = path

    def walk_all(self):
        self.recheck_stores()
        n = 0
        for root in self.roots:
            found = {}
            for path, st in self.p.walk_files(root, self.skip, self.denied, found):
                _, st2, _ = self.ensure_link(path, st)
                self._set(path, self.shelve(path, st) or st)
                n += 1
            for d, dst in found.items():
                self.dirs[d] = self._meta(dst)
        self.diary.append(self.p.now(), op="start", roots=self.roots, files=n, denied=sorted(self.denied)[:50],
                          copies=len(self.shelf), **({"no_copies": dict(self.no_clones)} if self.no_clones else {}))
        return n

    def retry_denied(self):
        """Try again the folders ScriptKitty was not allowed to read. Full Disk Access given after the start used to do
        nothing until `sudo sk restart` (exam 21 Nov, finding 4: `denied` only grew). A folder now readable is looked at
        once, as the first walk does, and kept from then on; one diary note says so."""
        with self.lock:
            for d in sorted(self.denied):
                try:
                    st = self.p.lstat(d)
                except OSError:
                    continue
                if st is None or not _stat.S_ISDIR(st.st_mode):
                    self.denied.discard(d)          # gone, or a file: its next change is looked at as usual
                    continue
                still = set()
                try:
                    found = list(self.p.walk_files(d, self.skip, still))
                except OSError:
                    continue
                if d in still:
                    continue
                self.denied.discard(d)
                self.denied.update(still)
                n = 0
                for path, fst in found:
                    if path not in self.index:
                        self.ensure_link(path, fst)
                        self._set(path, self.shelve(path, fst) or fst)
                        n += 1
                self.diary.append(self.p.now(), op="note", note="now allowed to read %s: %d file%s kept from now on" % (d, n, "" if n == 1 else "s"))

    # --- snapshots
    def refresh_snaps(self):
        try:
            self.snaps = self.p.snapshots()
            self.snap_error = None
        except (OSError, subprocess.SubprocessError) as e:
            self.snap_error = str(e)

    def take_snapshot(self, mark=False, after=None, **why):
        """-> the snapshot's date; with mark, (date, the bookmark's line), the bookmark written after the snapshot.
        after: called once tmutil has returned and before the pair is written (gate name-every-loss-5 P-3, 11-27)."""
        before = self.p.now()       # gate F2 (11-27): the snapshot's instant is inside the call, so the bound is before it
        date = self.p.snapshot_create()
        self.last_snap = self.p.now()
        fields = dict(op="snapshot", date=date, ours=True, t0=round(before, 3), **why)
        if mark:
            if after:
                # gate name-every-loss-5 P-3 (11-27): FSEvents hands a change over 0.2 s late, so a file made in
                # tmutil's last moments is written down after this moment.  Wait for the service to catch up to it, so
                # that file's line comes before the bookmark's and a go-back to the bookmark names it if it is lost.
                after()
            # gate name-every-loss-4 (11-27): the bookmark line after tmutil returns, as Windows writes its bookmark
            # after its copy (win.py Cli.mark). A file made or deleted while tmutil ran is then before the bookmark:
            # it is in the snapshot or after its t0 bound, so a go-back to the bookmark names it if it is lost.
            _, rec = self.diary.append_linked(self.last_snap, fields, self.p.now(), {"op": "mark"}, "for_mark")
            self.refresh_snaps()
            return date, rec
        self.diary.append(self.last_snap, **fields)
        self.refresh_snaps()
        return date

    def first_snapshot(self):
        """One snapshot at the first look, so whether this Mac takes them is said before any edit needs one (exam
        21 Nov, finding 2). A failure is a diary note, which status reads (snapshots_failing)."""
        with self.lock:
            try:
                return self.take_snapshot(why="the first look")
            except (OSError, subprocess.SubprocessError) as e:
                self.snap_error = str(e)
                self.diary.append(self.p.now(), op="note", note="snapshot failed: %s" % e)
                return None

    def cover(self, t, vol):
        best = None
        for s in self.snaps:
            if s["t"] + 1 + MARGIN <= t and (best is None or s["t"] > best["t"]):
                best = s
        if best:
            return {"kind": "snapshot", "snap": best["date"], "vol": vol}
        return {"kind": "none", "why": "no snapshot had been taken before this change"
                + (" (snapshots could not be listed: %s)" % self.snap_error if self.snap_error else "")}

    def mark(self, after=None):
        """-> (the bookmark's n, the snapshot's date or None).  after: see take_snapshot; called on the failure path
        too, before the bookmark line, since a failing tmutil can take its time as well."""
        try:
            snap, rec = self.take_snapshot(mark=True, after=after)
        except (OSError, subprocess.SubprocessError) as e:
            if after:
                after()
            rec = self.diary.append(self.p.now(), op="mark")
            self.diary.append(self.p.now(), op="note", note="no snapshot with mark m%d: %s" % (rec["n"], e))
            return rec["n"], None
        return rec["n"], snap

    # --- events
    def handle_events(self, events):
        files, dropped, tops, now_dirs = set(), False, [], {}
        for path, fl in events:
            if self.skip(path):
                continue
            if fl & (F_MUSTSCAN | F_UDROP | F_KDROP):
                dropped = True
                files.update(self._expand_dir(path, now_dirs))
                tops.append(path)
            if fl & F_ISDIR:
                if fl & (F_CREATED | F_RENAMED | F_REMOVED):
                    files.update(self._expand_dir(path, now_dirs))
                    tops.append(path)
            elif not fl & F_ISSYMLINK:
                files.add(path)
        self.reconcile_paths(sorted(files), dropped)
        if tops:
            self.reconcile_dirs(tops, now_dirs)

    def _expand_dir(self, d, dirs=None):
        out = [p for p in self.index if p.startswith(d + "/")]
        st = self.p.lstat(d)
        if st is not None and _stat.S_ISDIR(st.st_mode):
            out += [p for p, _ in self.p.walk_files(d, self.skip, self.denied, dirs)]
            if dirs is not None and d not in self.roots and any(inside_home(r, d) for r in self.roots):
                dirs[d] = st
        return out

    def reconcile_dirs(self, tops, now):
        """The folders at and under each top (a folder FSEvents named), after their files' lines (reconcile_paths).
        now: the folders there now that the walk found ({path: lstat}). A folder seen before and gone now gets an
        "rmdir" line that keeps its permissions, owner and group, deepest first, as a delete removes them; a folder not
        seen before gets an "mkdir" line. Real Mac, 1 Dec (XB12): the engine kept only files, so the three empty folders
        of a deleted Git repository had no line, and a go-back neither made them again nor named them."""
        with self.lock:
            t = self.p.now()
            for top in sorted(set(tops)):
                was = sorted((x for x in self.dirs if x == top or x.startswith(top + "/")),
                             key=lambda x: (-x.count("/"), x))
                for d in was:
                    if d in now:
                        continue
                    st = self.p.lstat(d)
                    if st is not None and _stat.S_ISDIR(st.st_mode):
                        continue            # still there (a folder the walk does not go into)
                    m = self.dirs.pop(d)
                    self.diary.append(t, op="rmdir", path=d, size=0, fx="gone",
                                      kept={"kind": "folder", "mode": m[0], "uid": m[1], "gid": m[2]})
            for d in sorted(now):
                if d not in self.dirs:
                    self.diary.append(t, op="mkdir", path=d, size=0, fx="made", kept=dict(NONE_FOLDER))
                self.dirs[d] = self._meta(now[d])

    def reconcile_paths(self, paths, dropped=False):
        with self.lock:
            t = self.p.now()
            sts = {}
            for path in paths:
                if self.skip(path):
                    continue
                try:
                    sts[path] = self.p.lstat(path)
                except OSError:
                    self.denied.add(path)
            reg = lambda s: s is not None and _stat.S_ISREG(s.st_mode)
            for path in sorted(sts):
                if reg(sts[path]):
                    self._present(path, sts[path], t, dropped)
            for path in sorted(sts):
                if not reg(sts[path]) and path in self.index:
                    self._gone(path, t)

    def _present(self, path, st, t, dropped):
        key = (st.st_dev, st.st_ino)
        old = self.index.get(path)
        vol = self.vol_of(path, st)
        if old and (old[0], old[1]) == key:
            if (old[2], old[3]) == (st.st_size, st.st_mtime_ns):
                # The bytes are as last seen. A chmod, chgrp or chown alone (real Mac run 27: mode.txt came back 600, not
                # 644, because the index kept no permissions) is a line of its own, "attr" as on Linux, and it keeps
                # what the settings were: a go-back or an undo puts them back (decide: "settings").
                was, now = (old[4] if len(old) > 4 else None), self._meta(st)
                if was is not None and was != now:
                    self.diary.append(t, op="attr", path=path, size=st.st_size, fx="settings",
                                      before=list(was), after=list(now),
                                      kept={"kind": "settings", "mode": was[0], "uid": was[1], "gid": was[2],
                                            "ino": st.st_ino, "vol": vol})
                    if was[1:] != now[1:]:
                        # the copy kept for the next edit inside carries the file's owner (copy_into): a new owner gets a
                        # new copy, so that person's own undo of that edit is not refused as "not your own file"
                        self._unshelve(vol, st.st_ino)
                        st = self.shelve(path, st) or st
                    self._set(path, st)
                return
            if dropped:
                kept = {"kind": "none", "why": "the system dropped some change notices; when this file changed is not known"}
            else:
                kept = self.cover(t, vol)
            # The copy made when the file was last seen holds the version before this change, whenever it happened
            # (dropped notices included). A snapshot that covers the change stays first; the copy goes on the line
            # beside it, for when that snapshot is gone or cannot be read.
            cp = self._take_shelf(vol, old, t)
            if cp and kept.get("kind") == "snapshot":
                kept.update(copy=cp["name"], owner=cp["owner"])
            elif cp:
                kept = {"kind": "copy", "name": cp["name"], "vol": vol, "owner": cp["owner"], "how": "clone"}
            elif kept.get("kind") == "none" and not dropped:
                kept["why"] += "; " + self.shelf_why(vol, old[2], old[1])
            extra = {}
            if len(old) > 4 and old[4] != self._meta(st):     # its settings changed in the same notice: kept too
                extra = {"before": list(old[4]), "after": list(self._meta(st))}
            self.diary.append(t, op="change", path=path, size=st.st_size, in_place=True, fx="edited", kept=kept, **extra)
            self._set(path, self.shelve(path, st) or st)
            self.inplace_seen = True
            return
        name, st, why = self.ensure_link(path, st)
        replaced = None
        if old:
            replaced = self._old_kept((old[0], old[1]), self.vols.get(old[0], vol), old, t)
            if self.ino_path.get((old[0], old[1])) == path:
                del self.ino_path[(old[0], old[1])]
            if (old[0], old[1]) not in self.ino_path:
                self._unshelve(self.vols.get(old[0], vol), old[1])
        src = self.ino_path.get(key)
        if src and src != path and self.p.lstat(src) is None:
            from_kept = {"kind": "link", "name": name, "vol": vol} if name else \
                {"kind": "none", "why": why or "no link"}
            self.diary.append(t, op="rename", path=path, size=st.st_size, **{"from": src},
                              fx="replaced" if old else "made", kept=replaced or NONE_CREATE,
                              from_fx="gone", from_kept=from_kept)
            was_src = self.index.pop(src, None)
            was, now = (was_src[4] if was_src and len(was_src) > 4 else None), self._meta(st)
            if was is not None and was != now and not old:
                # chmodded or chowned between its last notice and this rename, both in one notice (moved away,
                # chmodded, moved back): the settings it had go on a line of their own, as for a chmod alone, so a
                # go-back from its kept link (the same file) gives them back (collect: _under_another_name)
                self.diary.append(t, op="attr", path=path, size=st.st_size, fx="settings",
                                  before=list(was), after=list(now),
                                  kept={"kind": "settings", "mode": was[0], "uid": was[1], "gid": was[2],
                                        "ino": st.st_ino, "vol": vol})
        elif old:
            self.diary.append(t, op="change", path=path, size=st.st_size, in_place=False,
                              fx="replaced", kept=replaced)
        else:
            rec = dict(NONE_CREATE)
            if why:
                rec["why"] += "; " + why
            self.diary.append(t, op="create", path=path, size=st.st_size, fx="made", kept=rec)
        self._set(path, self.shelve(path, st) or st)

    def _old_kept(self, key, vol, old, t):
        """What is kept of a file that was deleted or replaced: its link, and, when the link no longer holds the bytes
        the diary last saw (written inside with no notice before it went), the copy of that version beside it."""
        k = self.kept_link(key, vol, (old[2], old[3]))
        if k.get("kind") == "link":
            try:
                ls = self.p.lstat(self.sp(vol, "links/" + k["name"]))
            except OSError:
                ls = None
            if ls is not None and (ls.st_size, ls.st_mtime_ns) != (old[2], old[3]):
                cp = self._take_shelf(vol, old, t)
                if cp:
                    k.update(copy=cp["name"], owner=cp["owner"])
        return k

    def _gone(self, path, t):
        old = self.index.pop(path)
        key = (old[0], old[1])
        if self.ino_path.get(key) == path:
            del self.ino_path[key]
        vol = self.vols.get(old[0]) or self.p.volume_root(os.path.dirname(path))
        self.diary.append(t, op="delete", path=path, size=old[2], fx="gone", kept=self._old_kept(key, vol, old, t))
        if key not in self.ino_path:
            self._unshelve(vol, old[1])

    # --- periodic work
    def tick(self):
        with self.lock:
            now = self.p.now()
            self.refresh_snaps()
            if self.inplace_seen and now - self.last_snap >= SNAP_EVERY:
                self.inplace_seen = False
                try:
                    self.take_snapshot(why="an in-place change was seen")
                except (OSError, subprocess.SubprocessError) as e:
                    self.snap_error = str(e)
                    self.diary.append(self.p.now(), op="note", note="snapshot failed: %s" % e)
            self.check_room(now)
            if self.denied and now - self.last_retry >= RETRY_DENIED:
                self.last_retry = now
                self.retry_denied()
            if now - self.last_prune >= 600:
                self.last_prune = now
                self.prune(now)

    def prune(self, now):
        """Past-keep links, copies and snapshots go; snapshots no line names ("empty") go."""
        cut = now - self.keep
        self.recheck_stores()
        recs = self.diary.read()
        ref, named = set(), set()
        for r in recs:
            recent = r["t"] >= cut
            for k in (r.get("kept"), r.get("from_kept")):
                if k and k.get("kind") in ("link", "copy") and recent:
                    ref.add((k["vol"], k["kind"], k["name"]))
                if k and k.get("copy") and k.get("vol") and recent:      # the copy beside a snapshot or a link
                    ref.add((k["vol"], "copy", k["copy"]))
            if r.get("op") == "snapshot" and r.get("for_mark") and recent:
                named.add(r["date"])
            for k in (r.get("kept"),):
                if k and k.get("kind") == "snapshot" and recent:
                    named.add(k["snap"])
        vols = set(self.store_idx) | set(self.vols.values())
        gone = 0
        for vol in vols:
            if self.store_why(vol):
                continue
            try:
                h = self.check_store(vol)
                for ino, name in list(self._sidx(vol).items()):
                    if (vol, "link", name) in ref:
                        continue
                    sp = self.sp(vol, "links/" + name)
                    st = self.p.lstat(sp)
                    if st is None:
                        self._sidx(vol).pop(ino, None)
                        continue
                    if st.st_nlink > 1:
                        continue  # the file is still alive
                    if st.st_ctime < cut:
                        self.p.unlink(sp)
                        self._sidx(vol).pop(ino, None)
                        gone += 1
                for name in h.listdir("now"):
                    sp = self.sp(vol, "now/" + name)
                    st = self.p.lstat(sp)
                    if st and (vol, "copy", name) not in ref and st.st_ctime < cut:
                        self.p.unlink(sp)
                        gone += 1
                live = {v[0] for (vv, _), v in self.shelf.items() if vv == vol}
                for name in h.listdir("shelf"):        # copies of files no longer covered (gone while stopped)
                    if name not in live:
                        try:
                            self.p.unlink(self.sp(vol, "shelf/" + name))
                        except FileNotFoundError:
                            pass
                        except OSError as e:
                            log("prune: a stray copy could not be removed:", name, e)
            except OSError as e:
                log("prune: the store of", vol, "could not be used:", e)
        ours = [r for r in recs if r.get("op") == "snapshot" and r.get("ours")]
        newest = max((r["t"] for r in ours), default=None)
        have = {s["date"] for s in self.snaps}
        for r in ours:
            if r["date"] not in have:
                continue
            if r["t"] == newest and r["t"] >= cut:
                continue
            if r["date"] in named and r["t"] >= cut:
                continue
            try:
                self.p.snapshot_delete(r["date"])
                gone += 1
            except (OSError, subprocess.SubprocessError) as e:
                log("could not delete snapshot", r["date"], e)
        self.refresh_snaps()
        return gone


# ---------------------------------------------------------------------------------------------
# Go-back: choose what to put back, then do it
# ---------------------------------------------------------------------------------------------
def effects(rec):
    out = []
    if rec.get("fx") and rec.get("path"):
        out.append((rec["path"], rec["fx"], rec.get("kept") or {}))
    if rec.get("from_fx") and rec.get("from"):
        out.append((rec["from"], rec["from_fx"], rec.get("from_kept") or {}))
    return out


def collect(recs, which):
    by_path = {}
    for r in recs:
        for path, fx, k in effects(r):
            by_path.setdefault(path, []).append((r, fx, k))
    todo = {}
    on_ino = {}     # (vol, ino) -> the first chosen chmod/chown line of that file, under whatever name it had then
    for r in recs:
        if r.get("fx") == "settings" and which(r):
            k = r.get("kept") or {}
            if all(x in k for x in ("mode", "uid", "gid", "ino", "vol")):
                on_ino.setdefault((k["vol"], k["ino"]), k)
    for path, lst in by_path.items():
        mine = [item for item in lst if which(item[0])]
        if mine:
            todo[path] = _under_another_name(_with_settings(mine), on_ino)   # the FIRST change after the cut decides
    return todo, by_path


def _under_another_name(item, on_ino):
    """A place whose first change kept its file as a link (moved away, deleted, replaced) comes back from that link,
    which IS that file (one inode): a chmod or chown of it under another name after the cut (moved away, chmodded,
    moved back: tests/mac/check-mac-same-settings.py link_same_file) is in the link too.  The first such line of that
    file (on_ino, matched by its volume and inode: the link's name is "<dev>-<ino>", Engine.ensure_link) says the
    settings it had before; they are given after the bytes (put_settings), as for a chmod under the place's own name.
    Inode numbers: APFS takes each new file's id from a counter in the volume (Apple's APFS reference, the
    superblock's next object id), so one number names one file there; not measured on a real Mac."""
    r, fx, k = item
    if fx in ("settings", "edited") or want_settings(k) is not None or not isinstance(k, dict) or k.get("kind") != "link":
        return item
    name = str(k.get("name") or "")
    ino = name.rsplit("-", 1)[-1]
    if not ino.isdigit():
        return item
    s = on_ino.get((k.get("vol"), int(ino)))
    if s is None:
        return item
    return (r, fx, dict(k, put_settings={"mode": s["mode"], "uid": s["uid"], "gid": s["gid"], "ino": None}))


def _with_settings(items):
    """The chosen changes of one place, oldest first -> the one item the put-back works from (r, fx, kept), with the
    settings (permissions, owner, group) the place had before the first of them in kept["put_settings"] when a line says
    them (real Mac run 27: a chmod alone was not put back).
      - the first is a chmod/chown alone ("settings"): those are the settings before it; the bytes come from the next
        change that touched the bytes, if there is one, else only the settings are put back;
      - the first is an edit inside (the same file stays): the settings before it are the first ones a line names
        among that run of edits and settings changes (an edit's own "before" when its settings changed with it);
      - anything else (a delete, a replace, a rename): the put-back makes a new file from the kept old file, which
        already has the settings it had then (Platform.clone_out); nothing more is said.
    Lines from before 23 Nov name no settings: what they do does not change."""
    first = items[0]
    want = None
    if first[1] == "settings":
        k = first[2]
        if all(x in k for x in ("mode", "uid", "gid")):
            want = {"mode": k["mode"], "uid": k["uid"], "gid": k["gid"], "ino": k.get("ino")}
        nxt = next((it for it in items[1:] if it[1] != "settings"), None)
        if nxt is not None and want is not None:
            want = dict(want, ino=None)                 # the bytes are put back first; the file may be a new one
            return (nxt[0], nxt[1], dict(nxt[2], put_settings=want))
        return first if want is None else (first[0], first[1], dict(first[2], put_settings=want))
    if first[1] == "edited":
        for r, fx, k in items:
            if fx == "settings" and all(x in k for x in ("mode", "uid", "gid")):
                want = {"mode": k["mode"], "uid": k["uid"], "gid": k["gid"], "ino": None}
            elif fx == "edited" and isinstance(r.get("before"), list) and len(r["before"]) == 3:
                want = {"mode": r["before"][0], "uid": r["before"][1], "gid": r["before"][2], "ino": None}
            elif fx != "edited":
                break
            if want is not None:
                return (first[0], first[1], dict(first[2], put_settings=want))
    return first


def want_settings(k):
    """The settings a put-back gives the place after its bytes (collect's put_settings), or None."""
    w = k.get("put_settings") if isinstance(k, dict) else None
    return w if isinstance(w, dict) else None


def valid_snapshot(eng, path, r, by_path):
    """Newest snapshot that shows the file as it was before record r, or None.
    A snapshot is good when it was taken (with a margin) before r, and the file had no other change
    noticed at or after the snapshot's second and before r."""
    best = None
    for s in eng.snaps:
        if s["t"] + 1 + MARGIN > r["t"]:
            continue
        if any(e["n"] < r["n"] and e["t"] >= s["t"] and fx != "settings" for e, fx, _ in by_path.get(path, [])):
            continue
        if best is None or s["t"] > best["t"]:
            best = s
    return best


def decide(eng, path, r, fx, k, by_path):
    p = eng.p
    kind = k.get("kind")
    if fx == "settings":
        if want_settings(k) is None:
            return ("fail", "its line does not say what its settings were")
        return ("settings",)
    if kind in ("link", "copy") and eng.store_why(k["vol"]):
        return ("fail", "its kept copy is in a store that is not safe to read: " + eng.store_why(k["vol"]))
    if kind == "link":
        sp = eng.sp(k["vol"], "links/" + k["name"])
        ls = p.lstat(sp)
        if ls is None:
            return ("fail", "its kept copy was let go after the keep time")
        if k.get("size") is not None and k.get("mt") is not None and (ls.st_size, ls.st_mtime_ns) != (k["size"], k["mt"]):
            # The Windows shape (16 Nov): the file was written in place after the last state the diary saw, no line
            # followed, and then it was deleted or replaced, so the link holds the NEW bytes.  The newest snapshot
            # that shows the file before this change is the copy that matches; with none, nothing is written.
            s = valid_snapshot(eng, path, r, by_path)
            if s is not None:
                return ("snap", s, k.get("vol"), (k["size"], k["mt"]))
            c = _beside(eng, k)
            if c is not None:
                return c
            return ("fail", "the kept file was changed in place after the copy from %s and no older copy of it is kept, "
                            "so it was not put back" % _hm(r.get("t")))
        return ("link", sp)
    if kind == "copy":
        cp = eng.sp(k["vol"], "now/" + k["name"])
        if p.lstat(cp) is None:
            return ("fail", "its kept copy was let go after the keep time")
        return ("copy", cp, "owner" not in k)       # no owner on the line: kept before copies were marked
    if fx == "edited" and kind == "none":
        # recorded as not covered (no snapshot before it, or the notices were dropped): a snapshot
        # taken later cannot be trusted for it, so none is searched for
        return ("fail", k.get("why") or "changed in place and no snapshot was taken before the change; "
                                        "the old contents were not kept")
    if fx == "edited":
        vol = k.get("vol")
        if not vol:
            d = os.path.dirname(path)
            while d != "/" and p.lstat(d) is None:
                d = os.path.dirname(d)
            vol = p.volume_root(d)
        s = valid_snapshot(eng, path, r, by_path)
        if s is not None:
            return ("snap", s, vol)
        c = _beside(eng, k)
        if c is not None:
            return c
        if kind == "snapshot":
            return ("fail", "changed in place; the snapshot taken before it is gone or the file changed again "
                            "too close to it to tell which version it holds")
        return ("fail", k.get("why") or "changed in place and no snapshot was taken before the change; "
                                        "the old contents were not kept")
    return ("fail", k.get("why") or "nothing was kept for it")


def _beside(eng, k):
    """The copy-on-write copy a line names beside its snapshot or link ("copy"), as a put-back choice, or None."""
    if not k.get("copy") or not k.get("vol") or eng.store_why(k["vol"]):
        return None
    cp = eng.sp(k["vol"], "now/" + k["copy"])
    if eng.p.lstat(cp) is None:
        return None
    return ("copy", cp, "owner" not in k)


def _hm(t):
    try:
        return time.strftime("%H:%M", time.localtime(float(t)))
    except (TypeError, ValueError, OverflowError, OSError):
        return "earlier"


class Differs(Exception):
    """What a put-back wrote is not the copy it chose."""


def verify_put(eng, path, d, src, r):
    """THE RULE: "back" only when what was written is the copy that was chosen.  link: a new file made from the kept
    link (never the kept file itself, row m6), checked as a copy is.  copy / snapshot: size and sha256 (up to
    VERIFY_HASH_MAX) of the written file against the copy it was made from, and the size against the state the line recorded, when it recorded one.  Raises Differs."""
    p = eng.p
    now = p.digest(path)
    when = _hm(r.get("t"))
    if now is None:
        raise Differs("it is not there after it was put back")
    if d[0] == "link":          # a new file made from the kept link (_put_link): its bytes against the kept file's
        src = d[1]
        kf = p.digest(src, 0)
        if kf is not None and (kf["dev"], kf["ino"]) == (now["dev"], now["ino"]):
            raise Differs("it came back as the kept file itself, so an edit in it would change the only kept version")
    want = p.digest(src)
    bad = []
    if want is None:
        bad.append("the copy it was made from could not be read again")
    elif now["size"] != want["size"]:
        bad.append("it is %d bytes long and the copy is %d" % (now["size"], want["size"]))
    elif want["sha"] is not None and now["sha"] != want["sha"]:
        bad.append("its bytes are not the copy's")
    if len(d) > 3 and d[3] and now["size"] != d[3][0]:
        bad.append("it is %d bytes long and the file was %d when last seen" % (now["size"], d[3][0]))
    if bad:
        raise Differs("it came back different from the copy from %s: %s" % (when, "; ".join(bad)))


def back_core(eng, todo, by_path, out, result=None, T=None, mark=None, library=False):
    """Put back todo. root's own go-back (a plain Platform) goes through _AdminPlatform, so a link a person put in
    their home cannot send root's writes elsewhere; a person's undo already comes with a GuardedPlatform."""
    eng.recheck_stores()
    if isinstance(eng.p, (GuardedPlatform, _AdminPlatform)):
        return _back_core(eng, todo, by_path, out, result, T, mark, library)
    plain = eng.p
    eng.p = _AdminPlatform(plain, eng.roots)
    try:
        return _back_core(eng, todo, by_path, out, result, T, mark, library)
    finally:
        eng.p = plain


# ---- a preview is a promise only if the press says where it was not kept (row 13; Windows run 20 finding 154:
# the preview named 10 places and 3 AppData files, the go-back put back 19, and nothing said so).  The preview hands
# back a `promise`: what it said each place will hold, the time it was for and the last diary line it read.  The press
# carries it (the window keeps it; `sk back T --dry-run` prints it for `--as-tried`), and after the go-back each place
# is read again and set against it: where they differ, or where a place changed after the preview, the reply's
# `differs` says so, and why when the diary shows it.  The same text is in skd/daemon.py, skd/win.py and skd/mac.py.
PROMISE_MAX = 60000          # longer than this is not carried (the window's request must stay small); said so
# Signed, and for one caller, when the service makes it for the window (red-team finding 3, the Linux R3 fix of
# skd/daemon.py ported, 27 Nov: an unsigned promise was base64 of zlib JSON, so any user could write one naming a file in
# another user's home, and the root service, measuring each place after the go-back, told them whether it was there and
# the first 12 hex digits of its SHA-256).  The key lives only in this process: a preview made before ScriptKitty last
# started is not checked, and the reply says so.  `sudo sk back T --dry-run` and `--as-tried` run in a process of their
# own, so that promise stays unsigned (p1); they run as root, who can read every file.
PROMISE_KEY = os.urandom(32)
PROMISE_UNCHECKED = ("that preview was not made for you by ScriptKitty since it last started (or could not be read), so "
                     "the go-back was not checked against it. Run the preview again to have it checked")


def _promise_mac(body):
    import hmac
    return hmac.new(PROMISE_KEY, body.encode(), hashlib.sha256).hexdigest()[:32]


def promise_token(t, only, upto, plan, not_paths, left_paths, who=None):
    """-> the preview's promise as one short string, or None when it is too long to carry.  who: the uid the service
    made it for (the window's preview): it is then signed (p2) and promise_read takes it from that uid only; None:
    `sudo sk back --dry-run` (p1)."""
    import base64, zlib
    p = {}
    for x in plan:
        a, sha = x.get('after'), x.get('sha256')
        p[str(x.get('path'))] = (('f:' + sha[:16]) if a in ('file', 'moved back') and sha else
                                 'f' if a in ('file', 'moved back') else 'n' if a == 'nothing' else
                                 'd' if a == 'folder' else 'o')
    for q in not_paths:
        p.setdefault(str(q), 'x')
    for q in left_paths:
        p.setdefault(str(q), 'l')
    if who is None:
        raw = json.dumps({'v': 1, 't': float(t), 'only': only, 'u': upto, 'p': p}, separators=(',', ':'),
                         sort_keys=True)
        tok = 'p1.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')
    else:
        raw = json.dumps({'v': 2, 't': float(t), 'only': only, 'u': upto, 'w': who, 'p': p}, separators=(',', ':'),
                         sort_keys=True)
        body = 'p2.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')
        tok = body + '.' + _promise_mac(body)
    return tok if len(tok) <= PROMISE_MAX else None


def promise_read(tok, who=None):
    """-> the promise ({'t', 'only', 'u', 'p'}) or None when it is not one.  who None: `sudo sk back --as-tried`, p1
    only.  who given: only a p2 this process signed for that uid; one made up by hand, or another user's, is never
    read (red-team finding 3)."""
    import base64, hmac, zlib
    if not isinstance(tok, str) or len(tok) > PROMISE_MAX:
        return None
    if who is None:
        if not tok.startswith('p1.'):
            return None
        b = tok[3:]
    else:
        if not tok.startswith('p2.') or tok.count('.') != 2:
            return None
        body, mac = tok.rsplit('.', 1)
        if not hmac.compare_digest(mac.encode(), _promise_mac(body).encode()):
            return None
        b = body[3:]
    try:
        j = json.loads(zlib.decompress(base64.urlsafe_b64decode(b + '=' * (-len(b) % 4)), bufsize=1 << 20))
    except Exception:
        return None
    if not (isinstance(j, dict) and isinstance(j.get('t'), (int, float)) and isinstance(j.get('u'), int)
            and isinstance(j.get('p'), dict)):
        return None
    if who is not None and j.get('w') != who:
        return None
    return j


def promise_ties(pv, t, only):
    """Is this press the go-back that preview was for (the same time, the same folder)?"""
    return bool(pv) and t is not None and abs(float(pv['t']) - float(t)) < 1.0 and (pv.get('only') or None) == (only or None)


def promise_measure(path):
    """What a place holds now: 'n' nothing, 'd' a folder, 'f:<SHA-256, 16>' a file, 'o' anything else.  The file is
    opened without following a link and without waiting, and judged by what was opened, not by its name (a fifo or a
    link swapped in after the look is 'o'; the Linux R4 fix of skd/daemon.py ported)."""
    import hashlib, stat
    try:
        st = os.lstat(path)
    except OSError:
        return 'n'
    if stat.S_ISDIR(st.st_mode):
        return 'd'
    if not stat.S_ISREG(st.st_mode):
        return 'o'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    except OSError:
        return 'o'
    h = hashlib.sha256()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return 'o'
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            h.update(b)
    except OSError:
        return 'o'
    finally:
        os.close(fd)
    return 'f:' + h.hexdigest()[:16]


def _promise_said(c, future):
    if c.startswith('f:'):
        return ('it would hold the version with SHA-256 %s' % c[2:14]) if future else ('it holds a file with SHA-256 %s' % c[2:14])
    return {'f': ('it would be put back' if future else 'it holds a file'),
            'n': ('it would be taken away' if future else 'nothing is there'),
            'd': ('a folder would be made again' if future else 'it is a folder'),
            'x': 'it would not be put back', 'l': 'it would be left as it is'}.get(
        c, 'it would be put back' if future else 'it holds something else')


def promise_differs(pv, sel, nr, later, key=lambda p: p, measure=promise_measure):
    """After the press.  pv: the promise; sel: {key(place): place} the press took in; nr: {place: why} it did not put back;
    later: {place: time} of the first diary line after the preview (pv['u']) up to the press's start (the last line
    before it wrote any).
    -> [{'path', 'say'}], one per place where the press did not do what the preview said, or where the place changed
    after the preview; [] when they agree (then nothing more is said)."""
    def hm(t):
        return time.strftime('%H:%M:%S', time.localtime(t))
    out = []
    nrk = {key(p): w for p, w in nr.items()}
    lk = {key(p): t for p, t in later.items()}
    seen = set()
    for p, c in sorted(pv['p'].items()):
        k = key(p)
        seen.add(k)
        ch = lk.get(k)
        name = os.path.basename(p.replace('\\', '/').rstrip('/')) or p
        why_ch = (' It changed at %s, after the preview.' % hm(ch)) if ch is not None else ''
        if c == 'x':
            if k in sel and k not in nrk:
                out.append({'path': p, 'say': '%s: the preview said it would not be put back; the go-back put it back.%s'
                            % (name, why_ch)})
            elif ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was not put back, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        if c == 'l':
            if ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was left as it is, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        got = measure(p)
        same = got == c or (c == 'f' and got.startswith('f:'))
        if not same:
            why = why_ch or ((' It was not put back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else ' Why is not known.')
            out.append({'path': p, 'say': '%s: the preview said %s; now %s.%s' % (
                name, _promise_said(c, True), _promise_said(got, False), why)})
        elif ch is not None:
            out.append({'path': p, 'say': '%s changed at %s, after the preview; the go-back put it back as the preview '
                                          'said, so that later change was undone too.' % (name, hm(ch))})
    for k in sorted(set(sel) - seen):
        ch, q = lk.get(k), sel[k]
        if ch is None and k not in nrk:
            continue                # in the press's selection but not changed since the preview: nothing to say
        name = os.path.basename(str(q).replace('\\', '/').rstrip('/')) or str(q)
        tail = ('the go-back could not put it back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else 'the go-back took it in too.'
        if ch is not None:
            out.append({'path': q, 'say': '%s was not in the preview: it changed at %s, after the preview; %s' % (name, hm(ch), tail)})
        else:
            out.append({'path': q, 'say': '%s was not in the preview, and why is not known; %s' % (name, tail)})
    return out


def promise_check(eng, pv, picked, home, library, nr, n_press):
    """After a go-back its preview promised (row 13): the places it took in (the picked lines' paths, in home,
    ~/Library apart unless asked) and the diary's lines after the preview and before the press -> promise_differs."""
    places = {p: None for r in picked for p in rec_paths(r) if home is None or inside_home(home, p)}
    if not library:
        places, _ = set_library_apart(places)
    later = {}
    for r in eng.diary.read():
        if pv["u"] < r["n"] <= n_press and r.get("op") in DATA_OPS:
            for p in rec_paths(r):
                later.setdefault(p, r["t"])
    return promise_differs(pv, {p: p for p in places}, nr, later)


def plan_back(eng, todo, by_path):
    """The go-back's plan, before anything is written: (plan [(path, decide(), line n)], left, failed).  The real
    go-back (_back_core) carries out exactly this; the preview (dry_back, row 13) only says it."""
    p = eng.p
    left, failed, plan = [], [], []
    for path, (r, fx, k) in sorted(todo.items()):
        folder = isinstance(k, dict) and bool(k.get("folder") or k.get("kind") == "folder")
        if fx == "made":
            if p.lstat(path) is not None and not folder:
                left.append(path)
            continue
        if folder:
            # a folder deleted after that time (its "rmdir" line): made again when it is not there; a folder there
            # already stays as it is, and anything else in its place is said
            cur = p.lstat(path)
            if cur is None:
                plan.append((path, ("folder", k), r["n"]))
            elif not _stat.S_ISDIR(cur.st_mode):
                failed.append((path, "something other than a folder is in its place now, so the folder was not made again"))
            continue
        d = decide(eng, path, r, fx, k, by_path)
        if d[0] == "fail":
            failed.append((path, d[1]))
        elif d[0] in ("snap", "copy") and path.endswith(("-shm", "-wal")):
            # a database's shared-memory or log file: written over in place while the database is open, it can
            # break the database (exam 21 Nov, finding 7)
            failed.append((path, "a database's working file (-shm or -wal) is never written over, because "
                                 "its database may be open"))
        else:
            plan.append((path, d, r["n"]))
    return plan, left, failed


def dry_back(eng, todo, by_path):
    """The same go-back with nothing written and no bookmark (row 13): the window's preview.  -> (rows, left,
    failed).  A row says what the place holds when the go-back ends: a file and the SHA-256 of the kept link or
    copy it comes back from (read now); from a snapshot the bytes are read only when the go-back runs, so no
    SHA-256 is promised for those (`from`: "a snapshot")."""
    p = eng.p
    if hasattr(p, "set_ours"):
        p.set_ours(eng.link_is_ours)
    eng.refresh_snaps()
    plan, left, failed = plan_back(eng, todo, by_path)
    # a stopped go-back's own temporary files: the go-back removes them first, so the preview does not name them
    own = set(own_leftovers(p, {os.path.dirname(x) for x in left}))
    left = [x for x in left if x not in own]
    rows = []
    for path, d, n in plan:
        if d[0] == "folder":
            rows.append({"path": path, "after": "folder", "from": "its line"})
            continue
        ws = want_settings(todo[path][2])
        if d[0] == "settings":
            # a chmod or chown alone (real Mac run 27): the bytes stay; the settings its line kept go back
            dn = p.digest(path)
            if dn is None:
                failed.append((path, "it is not there any more"))
                continue
            if ws.get("ino") is not None and dn.get("ino") != ws["ino"]:
                failed.append((path, SETTINGS_OTHER_FILE))
                continue
            row = {"path": path, "after": "file", "from": SETTINGS_FROM, "same": True}
            if dn.get("sha"):
                row["sha256"] = dn["sha"]
            ch = settings_change(dn, dict(dn, mode=ws["mode"], uid=ws["uid"], gid=ws["gid"]))
            if ch:
                row["settings"] = ch
            rows.append(row)
            continue
        row = {"path": path, "after": "file", "from": {"link": "the kept link", "copy": "a kept copy",
                                                        "snap": "a snapshot"}[d[0]]}
        if d[0] in ("link", "copy"):
            dg = p.digest(d[1])
            if dg is None:
                failed.append((path, "its kept copy could not be read just now"))
                continue
            if dg.get("sha"):
                row["sha256"] = dg["sha"]
                # the place holds these very bytes now (a file moved away and back after that time, or a second
                # go-back to the same time): the go-back writes it again and nothing a person sees changes, so it is
                # not said as a put-back (measured on the Pi: "put back: d.txt" over a d.txt with those bytes)
                cur = p.lstat(path)
                if cur is not None and _stat.S_ISREG(cur.st_mode) and cur.st_size == dg.get("size"):
                    dn = p.digest(path)
                    if dn and dn.get("sha") == dg["sha"]:
                        row["same"] = True
                        # The bytes are not all a go-back writes (a checker on 52b1765): from the kept link it
                        # makes a NEW file with the kept file's owner, permissions and modified time (clone_out, row
                        # m6); from a kept copy it writes the bytes into the file there (write_in_place), whose owner
                        # and permissions stay as they are now, unless that file is not the kept copy's owner's (then
                        # an administrator's go-back makes a new file of that owner with the copy's permissions:
                        # GuardedPlatform._open_target).  Said per place, read from the two files' own fstat.
                        # A line that said the settings before (put_settings, 23 Nov): they are given after the bytes.
                        ch = settings_change(dn, dict(dg, mode=ws["mode"], uid=ws["uid"], gid=ws["gid"]) if ws else dg)
                        if ch and d[0] == "link":
                            row["settings"] = ch
                        elif ws:
                            put = [c for c in ch if c[0] != "modified time"]
                            if put:
                                row["settings"] = put
                                if dn.get("uid") == dg.get("uid"):
                                    row["in_place"] = True
                        elif ch and dn.get("uid") != dg.get("uid"):
                            row["settings"] = [c for c in ch if c[0] != "modified time"]
                        elif ch:
                            stay = [c for c in ch if c[0] != "modified time"]
                            if stay:
                                row["settings_stay"] = stay
            if ws and d[0] == "link" and not row.get("same"):
                # the new file is made from the kept link, then given the settings a line kept, when the link (the
                # very file, chmodded later under another name) no longer has them (_under_another_name, round 9)
                put = [c for c in settings_change(dg, dict(dg, mode=ws["mode"], uid=ws["uid"], gid=ws["gid"]))
                       if c[0] != "modified time"]
                if put:
                    row["settings_given"] = put
        rows.append(row)
    return rows, left, failed


def _perm(mode):
    return "%04o" % (mode & 0o7777)


def _owner_words(uid, gid):
    try:
        u = pwd.getpwuid(uid).pw_name
    except (KeyError, OverflowError, TypeError):
        u = str(uid)
    try:
        import grp
        g = grp.getgrgid(gid).gr_name
    except (ImportError, KeyError, OverflowError, TypeError):
        g = str(gid)
    return "%s:%s" % (u, g)


def _ymdhms_ns(ns):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ns / 1e9))


def settings_change(now, src):
    """What a new file made from src (clone_out: src's owner and group, src's permissions without set-id bits, src's
    modified time) changes on the file there now: [[what, now, after], ...] ([] when nothing).  now/src: digest()s."""
    if not all(k in x for x in (now, src) for k in ("mode", "uid", "gid")):
        return []
    out = []
    if (now["mode"] & 0o7777) != (src["mode"] & 0o777):
        out.append(["permissions", _perm(now["mode"]), _perm(src["mode"] & 0o777)])
    if (now["uid"], now["gid"]) != (src["uid"], src["gid"]):
        out.append(["owner", _owner_words(now["uid"], now["gid"]), _owner_words(src["uid"], src["gid"])])
    if (now.get("mtime_ns") is not None and src.get("mtime_ns") is not None
            and _ymdhms_ns(now["mtime_ns"]) != _ymdhms_ns(src["mtime_ns"])):     # to the second, as it is said
        out.append(["modified time", _ymdhms_ns(now["mtime_ns"]), _ymdhms_ns(src["mtime_ns"])])
    return out


SETTING_VERB = {"permissions": "its permissions go", "owner": "its owner and group go",
                "modified time": "its modified time goes"}


def settings_words(ch):
    """[[what, now, after], ...] -> "its permissions go from 0600 to 0644, its owner and group go from a:b to c:d"."""
    return ", ".join("%s from %s to %s" % (SETTING_VERB.get(w, "its %s goes" % w), a, b) for w, a, b in ch)


def settings_stay_words(ch):
    """[[what, now, kept], ...] -> "its permissions stay 0600 as they are now (0644 when it was kept)"."""
    return ", ".join("its %s %s %s as %s now (%s when it was kept)" % (
        "owner and group" if w == "owner" else w, "stay", a, "they are", b) for w, a, b in ch)


def dry_core(eng, todo, by_path):
    """dry_back through the same platform back_core uses (root's own go-back through _AdminPlatform)."""
    if isinstance(eng.p, (GuardedPlatform, _AdminPlatform)):
        return dry_back(eng, todo, by_path)
    plain = eng.p
    eng.p = _AdminPlatform(plain, eng.roots)
    try:
        return dry_back(eng, todo, by_path)
    finally:
        eng.p = plain


def say_dry(rows, left, failed, out):
    """`sudo sk back TIME --dry-run`: the plan, place by place; nothing was written."""
    print("a go-back would do this (tried just now; nothing was written):", file=out)
    for x in rows:
        if x.get("after") == "folder":
            print("folder made again: %s" % x["path"], file=out)
            continue
        if x.get("from") == SETTINGS_FROM:          # a chmod or chown alone: its bytes are not touched
            sha = (", SHA-256 %s" % x["sha256"][:16]) if x.get("sha256") else ""
            if x.get("settings"):
                print("settings put back: %s (its bytes stay as they are%s; from %s: %s)" % (
                    x["path"], sha, SETTINGS_FROM, settings_words(x["settings"])), file=out)
            else:
                print("already as it was: %s (its settings are already the ones its line kept%s)" % (x["path"], sha), file=out)
            continue
        if x.get("same") and x.get("settings"):
            print("settings put back: %s (SHA-256 %s, the bytes of %s, which it already holds; %s: its bytes do not "
                  "change, %s)" % (x["path"], x["sha256"][:16], x["from"],
                                   "it is written again in place" if x.get("in_place") else "it is made again from it",
                                   settings_words(x["settings"])), file=out)
            continue
        if x.get("same") and x.get("settings_stay"):
            print("bytes already as they were: %s (SHA-256 %s, the bytes of %s; it is written again in place: its bytes "
                  "do not change, %s)" % (x["path"], x["sha256"][:16], x["from"], settings_stay_words(x["settings_stay"])),
                  file=out)
            continue
        if x.get("same"):
            print("already as it was: %s (SHA-256 %s, the bytes of %s; it is written again from it and its bytes do not change)"
                  % (x["path"], x["sha256"][:16], x["from"]), file=out)
            continue
        print("put back: %s (from %s%s%s)" % (x["path"], x["from"], (", SHA-256 %s" % x["sha256"][:16]) if x.get("sha256") else "",
                                             ("; then the settings its line kept, not the kept link's: " +
                                              settings_words(x["settings_given"])) if x.get("settings_given") else ""),
              file=out)
    for path in left:
        print("made after that time; would be left as it is: %s" % path, file=out)
    for path, why in failed:
        print("would NOT be put back: %s: %s" % (path, why), file=out)
    print("this is what the go-back does if nothing changes before you run it", file=out)
    return 0


LOSS_NAME_MAX = 50          # past this many, the files a go-back lost with no line are counted per folder
LOSS_WALK_MAX = 500000      # names read in the bookmark's snapshot before the look stops, said NOT CHECKED


def _raw_platform(p):
    while isinstance(p, (GuardedPlatform, _AdminPlatform)):
        p = p._p
    return p


def loss_snapshot(eng, T, mark=None):
    """The snapshot a go-back to T reads for the files it lost: the one taken with bookmark mN (Engine.mark), else the
    newest of ours taken at or before T. -> {"date", "t"} or None."""
    ours = []
    for r in eng.diary.read():
        if r.get("op") == "snapshot" and r.get("date"):
            ours.append(r)
    if mark is not None:
        for r in ours:
            if r.get("for_mark") == mark:
                return {"date": r["date"], "t": r["t"], "t0": r.get("t0", r["t"])}
    best = None
    for r in ours:
        if r["t"] <= T and (best is None or r["t"] > best["t"]):
            best = r
    return {"date": best["date"], "t": best["t"], "t0": best.get("t0", best["t"])} if best else None


# ---- when ScriptKitty was not hearing changes (lane clock-names-2; gate C1 on 8bf9b8b, 11-28: the Mac fakes, like VM
# 118, named files deleted while the service was stopped, BEFORE a clock time, NOT PUT BACK and ended exit 1, main 0;
# they were not owed).  The service writes a start line (up_note) once it is watching: from `down_from` (the last time
# the service before it wrote status.json) to the line's time nothing was heard.  The Windows words, skd/win.py.
UNHEARD_INF = float("inf")


def up_note(eng, was):
    """The service's start as a diary line, written once it is both walked and watching (ServiceState on_watching), so
    its time is never before the moment changes were heard again.  was: status.json's t before this start. -> rec"""
    t = (int(eng.p.now() * 1000) + 1) / 1000.0
    f = {"op": "note", "up": True}
    if isinstance(was, (int, float)) and not isinstance(was, bool) and was <= t:
        f["down_from"] = int(was * 1000) / 1000.0
        f["note"] = "the service started; changes from %s until now were not heard" % clock(was)
    elif isinstance(was, (int, float)) and not isinstance(was, bool):
        # lane clock-names-4 (the Windows gate on 4605bfa, FAIL 1, clockback-past): the clock was set back while the
        # service was stopped; kept on the line so that unheard_spans knows the times no longer order when a file went
        f["clock_back_from"] = int(was * 1000) / 1000.0
        f["note"] = ("the service started; the clock is earlier than when the service before this one was last heard "
                     "(%s), so changes before now were not heard, and when they were made cannot be told" % clock(was))
    else:
        f["note"] = "the service started; changes before now were not heard"
    return eng.diary.append(t, **f)


def unheard_spans(recs, late=None):
    """-> [(a, b)], the spans in which ScriptKitty did not hear changes (the first from -inf), or None when no start
    line says (an older build's diary).  late: None, or the time from which the service may still not have heard."""
    ups = sorted((r for r in recs if r.get("op") == "note" and r.get("up") is True
                  and isinstance(r.get("t"), (int, float))), key=lambda r: (r["t"], r.get("n", 0)))
    if not ups:
        return None
    if clock_went_back(ups):
        return None
    out, prev = [], None
    for i, r in enumerate(ups):
        a = r.get("down_from")
        if i == 0:
            a = -UNHEARD_INF
        elif not isinstance(a, (int, float)) or isinstance(a, bool):
            a = prev
        out.append((a, r["t"]))
        prev = r["t"]
    if late is not None:
        out.append((late, UNHEARD_INF))
    return out


def clock_went_back(ups):
    """Lane clock-names-4: True when a start line shows the clock was set back while the service was stopped (its
    last-heard time later than its own, or, in the order written, earlier than a start line before it).  Then nothing can
    be told, as with an older build's diary: every file missing with no line is owed.  The Windows words, skd/win.py."""
    for r in ups:
        d = r.get("clock_back_from", r.get("down_from"))
        if isinstance(d, (int, float)) and not isinstance(d, bool) and d > r["t"]:
            return True
    ns = [r for r in ups if isinstance(r.get("n"), int) and not isinstance(r.get("n"), bool)]
    if len(ns) == len(ups):
        ts = [r["t"] for r in sorted(ns, key=lambda x: x["n"])]
        if any(b < a for a, b in zip(ts, ts[1:])):
            return True
    return False


def gone_when(spans, s, T):
    """There at s, missing now with no line since: -> ('before'|'after'|'span'|'unknown', spans it could have gone in).
    before: it was already gone at T (not owed); after: owed; span: a span takes in T (owed, and said it cannot tell)."""
    if spans is None:
        return "unknown", []
    ws = [(max(a, s), b) for a, b in spans if b > s]
    if not ws:
        return "unknown", []
    if all(b <= T for a, b in ws):
        return "before", ws
    if all(a >= T for a, b in ws):
        return "after", ws
    return "span", ws


def span_words(ws, T):
    """The words for when ScriptKitty was not running, for a "span" file (lane clock-names-3, gate W2 on 2225854): the
    stop that takes in T, or the last stop before it and the first after it (the Windows words, skd/win.py)."""
    inside = [(a, b) for a, b in ws if a < T < b]
    if inside:
        return "ScriptKitty was not running %s, which takes in that time" % not_running_words(*inside[0])
    pre = [(a, b) for a, b in ws if b <= T]
    post = [(a, b) for a, b in ws if a >= T]
    if pre and post:
        return ("ScriptKitty was not running %s, before that time, and %s, after it"
                % (not_running_words(*pre[-1]), not_running_words(*post[0])))
    return "ScriptKitty was not running %s" % not_running_words(*ws[0])


def not_running_words(a, b):
    if a == -UNHEARD_INF and b == UNHEARD_INF:
        return "at any time its diary knows of"
    if a == -UNHEARD_INF:
        return "until %s (nothing in its diary says it was running before that)" % clock(b)
    if b == UNHEARD_INF:
        return "from %s until now (it has not caught up)" % clock(a)
    return "from %s to %s" % (clock(a), clock(b))


def _held_later(eng, T, paths):
    """The paths a snapshot of ours begun after T holds: they were there after T, so they are owed. -> set"""
    later = [r for r in eng.diary.read() if r.get("op") == "snapshot" and r.get("date")
             and isinstance(r.get("t0", r.get("t")), (int, float)) and r.get("t0", r["t"]) > T]
    if not later or not paths:
        return set()
    s = min(later, key=lambda r: r.get("t0", r["t"]))
    snap = {"date": s["date"], "t": s["t"], "t0": s.get("t0", s["t"])}
    raw = _raw_platform(eng.p)
    by_vol, out = {}, set()
    for lp in paths:
        a = lp
        while a != "/" and not os.path.lexists(a):
            a = os.path.dirname(a)
        try:
            by_vol.setdefault(raw.volume_root(a), []).append(lp)
        except OSError:
            continue
    for vol, lps in by_vol.items():
        try:
            with raw.open_snapshot(snap, vol) as rd:
                for lp in lps:
                    if os.path.lexists(rd.src_of(lp)):
                        out.add(lp)
        except (OSError, subprocess.SubprocessError):
            continue
    return out


def _split_gone(eng, T, lost, s_lost, fresh):
    """name_losses: the files it found missing with no line, split by when they can have gone (gone_when). -> (lost,
    fresh, before [(path, spans)], span {path: (spans, time, new)}); before: already gone at T, not owed."""
    late = getattr(eng, "loss_late", None)
    if late:            # still behind: from when it may not have heard (unknown: any time, so nothing is "before")
        try:
            late = late[1] if isinstance(late[1], (int, float)) and not isinstance(late[1], bool) else -UNHEARD_INF
        except (TypeError, IndexError, KeyError):
            late = -UNHEARD_INF
    else:
        late = None
    spans = unheard_spans(eng.diary.read(), late)
    cand = [(lp, s_lost, False) for lp in lost] + [(lp, t, True) for lp, t in fresh]
    cls = {lp: gone_when(spans, t, T) for lp, t, _new in cand}
    maybe = [lp for lp, (c, _ws) in cls.items() if c == "before"]
    held = _held_later(eng, T, maybe) if maybe else set()
    before, span, keep_l, keep_f = [], {}, [], []
    for lp, t, new in cand:
        c, ws = cls[lp]
        if c == "before" and lp not in held:
            before.append((lp, ws))
            continue
        if c == "span":
            span[lp] = (ws, t, new)
        if new:
            keep_f.append((lp, t))
        else:
            keep_l.append(lp)
    return keep_l, keep_f, before, span


def _span_why(lp, info, T, snap, dry):
    ws, t, new = info
    head = (("ScriptKitty saw it made or changed at %s, after the newest snapshot of ours from before that time, and it"
             % clock(t)) if new or not snap else ("it is in the snapshot of %s and" % snap["date"]))
    return ("%s is not there %s, with no change written down for it, and %s, so it cannot tell whether the file went "
            "before that time (then it was already gone, and nothing is owed) or after it (then the go-back %s it back)"
            % (head, "now" if dry else "when the go-back ends", span_words(ws, T),
               "would not put" if dry else "did not put"))


def _before_notes(before, dry):
    """The lines for files already gone at the go-back's time: never NOT PUT BACK, no exit 1 (they are notes, and they
    do not make the look broken).  Past LOSS_NAME_MAX, one line per folder with its count."""
    tail = "would be left as it is" if dry else "left as it is"

    def one(p, ws):
        a, b = max(ws, key=lambda w: w[1])
        return ("already gone at that time; %s: %s (no change to it was heard, ScriptKitty was not running %s, before "
                "that time, and it has heard every change since that time, so the file went while it was not running)"
                % (tail, p, not_running_words(a, b)))
    xs = sorted(before)
    if len(xs) <= LOSS_NAME_MAX:
        return [one(p, ws) for p, ws in xs]
    per = {}
    for p, ws in xs:
        per.setdefault(os.path.dirname(p), []).append((p, ws))
    out = []
    for folder, ys in sorted(per.items()):
        if len(ys) == 1:
            out.append(one(*ys[0]))
            continue
        out.append("already gone at that time; %s: %d files under %s (no change to them was heard, and they went while "
                   "ScriptKitty was not running, before that time)"
                   % ("would be left as they are" if dry else "left as they are", len(ys), folder))
    return out


def _tops(xs):
    """xs without the places another of them is under (a NOT CHECKED line named /Users and /Users/alice/proj/d0)."""
    xs = sorted(set(xs), key=len)
    return [d for i, d in enumerate(xs) if not any(d.startswith(x.rstrip("/") + "/") for x in xs[:i])]


def loss_scope(eng, todo, mark=None):
    """Where a go-back looks for files lost with no line, read BEFORE it puts anything back (gate R2, 11-27: read after,
    a folder the put-back made again was only "flat", so its gone siblings were never read): -> (whole, flat, deep).
    whole: each top folder above a place it handles that is gone (read whole); flat: the folder of every other place it
    handles (its own files, and every folder in it that is gone); deep: every root (a person's: their home), read whole
    (gate R4), for a go-back to a bookmark and to a clock time alike (lane clock-names-1127: a clock time read only the
    folders it handled, so a file in the snapshot lost with no line, in a folder nothing else touched, went unnamed,
    exit 0). The snapshot a clock time reads can be older than the time, so a file the service never heard deleted
    between the two is named as well: that errs toward naming, never toward hiding. mark is kept for the callers."""
    p = eng.p
    home = getattr(p, "_home", None) if isinstance(p, GuardedPlatform) else None
    roots = [os.path.normpath(r) for r in eng.roots]
    inside = lambda d: any(d == r or d.startswith(r.rstrip("/") + "/") for r in roots)    # noqa: E731
    lex = lambda d: os.path.lexists(d)                                                     # noqa: E731
    whole, flat = set(), set()
    for path in todo:
        d = os.path.dirname(os.path.normpath(path))
        if not inside(d) or eng.skip(path):
            continue
        if lex(d):
            flat.add(d)
            continue
        while True:
            up = os.path.dirname(d)
            if up == d or not inside(up) or lex(up):
                break
            d = up
        whole.add(d)
    ws = sorted(whole, key=len)
    whole = [d for i, d in enumerate(ws) if not any(d.startswith(w + "/") for w in ws[:i])]
    flat = sorted(d for d in flat if not any(d == w or d.startswith(w + "/") for w in whole))
    # every go-back, to a bookmark or a clock time, reads every root whole (lane clock-names-1127)
    if home is not None:
        hm = os.path.normpath(home)
        deep = [hm] if inside(hm) else [r for r in roots if r.startswith(hm.rstrip("/") + "/")]
    else:
        rs = sorted(roots, key=len)
        deep = [r for i, r in enumerate(rs) if not any(r.startswith(x.rstrip("/") + "/") for x in rs[:i])]
    return whole, flat, deep


def name_losses(eng, todo, by_path, T, mark=None, named=(), dry=False, library=False, scope=None):
    """A go-back never says less than it lost (VM 118, 11-26, the Windows shape; the Mac by code read and by
    tests/mac/check-mac-name-every-loss.py): the service killed while what it heard waited in its queue, or a restart
    that walks the disk anew (Engine.walk_all), leaves deletes with no line, so the go-back does not know of them.
    When it ends (dry: for the preview) every file the bookmark's snapshot holds under the folders it handled that is
    not there, that the diary does not say was gone before T, and that no line of it names is said: one by one, or
    past LOSS_NAME_MAX one entry per folder with its count. Where: loss_scope (read before the put-back when scope is
    given), each disk from its own snapshot. Anything that could not be looked at is broken (exit 1, the window's ok
    false) with a NOT CHECKED note: no snapshot of ours at or before T, a snapshot that cannot be opened or whose top
    cannot be read, a folder anywhere inside that cannot be read, the name budget.
    -> (entries [(path, why)], counted {folder: n}, notes, broken). T None (sk undo N): no look."""
    if T is None:
        return [], {}, [], False
    p = eng.p
    home = getattr(p, "_home", None) if isinstance(p, GuardedPlatform) else None
    lex = lambda d: os.path.lexists(d)                                                     # noqa: E731
    whole, flat, deep_roots = scope if scope is not None else loss_scope(eng, todo, mark)
    scopes = [(d, True) for d in whole] + [(d, False) for d in flat] + [(d, True) for d in deep_roots]
    notes, broken = [], False

    def some(xs):
        xs = sorted(set(xs))
        return ", ".join(xs[:3]) + (" and %d more" % (len(xs) - 3) if len(xs) > 3 else "")
    snap = loss_snapshot(eng, T, mark)
    raw = _raw_platform(p)
    seen0 = set(todo) | set(named)
    if snap is None or not scopes:
        # files the diary saw made after the snapshot (here: there is none of ours at or before T) are named from their
        # lines all the same (gate D2)
        # No scopes at all (no watched root; before lane clock-names-1127, also a clock time with nothing after it,
        # gate F1's Mac shape): then the snapshot's own bound still holds, so only files made after it are named here.
        fresh = made_since(eng, by_path, T, None if snap is None or todo else snap.get("t0", snap["t"]), seen0, home,
                           library, set())
        _l, fresh, before, span = _split_gone(eng, T, [], None, fresh)      # lane clock-names-2
        if snap is None and scopes:
            # no snapshot of ours at or before T (the bookmark's tmutil failed, or every one is gone): the go-back cannot
            # say it did all, for flat scopes too (gate R2: the Mac said nothing at all here, exit 0).  The gate on
            # 8bf9b8b (11-28): say what to do, and name each place once
            notes.append("NOT CHECKED: no snapshot of ours from before that time holds %s, so files there that "
                         "ScriptKitty has no change written down for could not be looked for. A go-back to a bookmark "
                         "(sudo sk list shows them), or to a time after one, can look for them"
                         % some(_tops(d for d, _ in scopes)))
            broken = True
        ents, counted = _loss_cap([], fresh, None, dry)
        ents = [(a, _span_why(a, span[a], T, None, dry) if a in span else b) for a, b in ents]
        return ents, counted, notes + _before_notes(before, dry), broken
    gone = set()
    for path, lst in by_path.items():
        last = None
        for r, fx, k in lst:
            if snap["t"] < r["t"] <= T and (last is None or r["n"] > last[0]):
                last = (r["n"], fx)
        if last and last[1] == "gone":
            gone.add(path)
        if any(r["t"] > T for r, fx, k in lst):  # a line after T names it (as a move's source too): its own line decides
            gone.add(path)
    seen = set(seen0)
    lost, budget = [], [LOSS_WALK_MAX]
    bad_vols = set()        # a disk whose snapshot could not be opened or read: the diary names its files from any time
    # each scope is read from the snapshot of its own disk (gate R5: every scope was read from roots[0]'s, so a root on
    # a second disk read as "made after the snapshot")
    by_vol, novol = {}, []
    for d, deep in scopes:
        a = d
        while a != "/" and not lex(a):
            a = os.path.dirname(a)
        try:
            by_vol.setdefault(raw.volume_root(a), []).append((d, deep))
        except OSError:
            novol.append(d)
    if novol:
        notes.append("NOT CHECKED: the disk of %s could not be told, so files there that ScriptKitty has no change "
                     "written down for could not be looked for" % some(novol))
        broken = True
    deep_done, unreadable, vanished, unlooked = set(), [], [], []
    for vol, scs in sorted(by_vol.items()):
        try:
            with raw.open_snapshot(snap, vol) as rd:
                # the snapshot's top first: a snapshot that is gone or cannot be read is never taken for "this folder
                # was made after the snapshot" (gate R1)
                try:
                    with os.scandir(rd.src_of(vol)) as it:
                        next(it, None)
                except OSError as e:
                    notes.append("NOT CHECKED: the snapshot of %s could not be read at %s (%s), so files under %s that "
                                 "ScriptKitty has no change written down for could not be looked for"
                                 % (snap["date"], vol, e.strerror or e, some(d for d, _ in scs)))
                    broken = True
                    bad_vols.add(vol)
                    continue
                for d, deep in scs:
                    if d in deep_done:
                        continue
                    if budget[0] <= 0:
                        unlooked.append(d)
                        continue
                    if deep:
                        deep_done.add(d)
                    stack = [d]
                    while stack:
                        live = stack.pop()
                        if budget[0] <= 0:
                            unlooked.append(live)
                            unlooked.extend(stack)
                            break
                        try:
                            with os.scandir(rd.src_of(live)) as it:
                                names = [(e.name, e.is_dir(follow_symlinks=False), e.is_file(follow_symlinks=False))
                                         for e in it]
                        except FileNotFoundError as e:
                            if live == d:
                                continue        # made after the snapshot: what is in it has lines of its own
                            vanished.append(live)     # listed by the snapshot a moment ago
                            continue
                        except OSError as e:
                            unreadable.append((live, e.strerror or str(e)))     # anywhere in the scope (gate R3)
                            continue
                        budget[0] -= len(names)
                        for name, isdir, isfile in names:
                            lp = os.path.join(live, name)
                            if eng.skip(lp) or (home is not None and not inside_home(home, lp)):
                                continue
                            if not library and library_path(lp):
                                continue
                            if isdir:
                                if (deep or not lex(lp)) and lp not in deep_done:
                                    stack.append(lp)
                                continue
                            if not isfile or lp in seen or lp in gone or lex(lp):
                                continue
                            lost.append(lp)
                            seen.add(lp)
        except (OSError, subprocess.SubprocessError) as e:
            notes.append("NOT CHECKED: the snapshot of %s could not be opened on %s (%s), so files under %s that "
                         "ScriptKitty has no change written down for could not be looked for"
                         % (snap["date"], vol, getattr(e, "strerror", None) or e, some(d for d, _ in scs)))
            broken = True
            bad_vols.add(vol)
    # files the diary saw made (or changed, or moved in) after the snapshot and before T, with no line after T: the
    # snapshot does not hold them, so the walk above cannot see them (gate D2, 11-27: lost with no line, they went
    # unnamed and the go-back ended exit 0). Named from their lines, wherever they are, whatever the scope.
    fresh = made_since(eng, by_path, T, snap.get("t0", snap["t"]), seen, home, library, bad_vols)   # gate F2: before the call
    # lane clock-names-2 (gate C1 on 8bf9b8b): a file that can only have gone while the service was not running, before
    # T, was already gone at T: said as such, never NOT PUT BACK (_split_gone; a snapshot after T that holds it: owed)
    lost, fresh, before, span = _split_gone(eng, T, lost, snap.get("t0", snap["t"]), fresh)
    if unreadable:
        notes.append("NOT CHECKED: the snapshot could not be read at %s (%s), so files under %s that ScriptKitty has no "
                     "change written down for could not be looked for"
                     % (some(x for x, _ in unreadable), unreadable[0][1], "it" if len(unreadable) == 1 else "them"))
        broken = True
    if vanished:
        notes.append("NOT CHECKED: the snapshot went away while it was read (at %s), so files under %s that ScriptKitty "
                     "has no change written down for could not be looked for"
                     % (some(vanished), "it" if len(vanished) == 1 else "them"))
        broken = True
    if unlooked:
        notes.append("NOT CHECKED: past %d names in the snapshot, the rest was not looked at: %s"
                     % (LOSS_WALK_MAX, some(unlooked)))
        broken = True
    ents, counted = _loss_cap(lost, fresh, snap, dry)
    ents = [(a, _span_why(a, span[a], T, snap, dry) if a in span else b) for a, b in ents]
    return ents, counted, notes + _before_notes(before, dry), broken


def _loss_cap(lost, fresh, snap, dry):
    """name_losses' entries: one per file up to LOSS_NAME_MAX, past it one entry per folder with its count (a folder
    with one such file keeps that file's own line and its own reason). Gate nits 3 and 4 (11-27): files named only from
    their lines (fresh) were named one per line with no cap (1,200 lost: 1,202 lines), and past the cap a lone fresh
    file got the snapshot's reason, which is not true for it. -> (entries, counted {folder: n})"""
    ents = _loss_entries(lost, fresh, snap, dry)
    if len(ents) <= LOSS_NAME_MAX:
        return ents, {}
    own = dict(ents)
    made = {lp for lp, _t in fresh}
    per = {}
    for lp in list(lost) + sorted(made):
        per.setdefault(os.path.dirname(lp), []).append(lp)
    out, counted = [], {}
    for folder, xs in sorted(per.items()):
        if len(xs) == 1:
            out.append((xs[0], own[xs[0]]))
            continue
        n_lost = len(xs)
        counted[folder] = n_lost
        held = [x for x in xs if x not in made]
        if held:
            where = "they are in the snapshot of %s%s and" % (
                snap["date"], " or ScriptKitty saw them made before that time" if len(held) < len(xs) else "")
        else:
            where = ("ScriptKitty saw them made or changed after the newest snapshot of ours from before that time, no "
                     "snapshot holds them, and they are")
        out.append((folder, "%d files under %s %s not be put back and have no line of their own: %s not there %s, and "
                            "ScriptKitty has no change written down for them"
                    % (n_lost, folder, "would" if dry else "could", where, "now" if dry else "when the go-back ends")))
    return out, counted


def made_since(eng, by_path, T, t0, seen, home, library, bad_vols):
    """name_losses, gate D2: the places the diary says were there at T (their last line up to T is not a "gone"), whose
    last line up to T is later than the snapshot read (t0; None: no snapshot, any time; a disk in bad_vols: any time),
    that no line after T names, under a watched root (a person's: their home), not there now, and not yet named. A place
    another one is under is a folder: left out. A place under a folder whose own line says it went before T, after the
    place's line, is left out. -> [(path, time of its last line)]"""
    roots = [os.path.normpath(r) for r in eng.roots]
    inside = lambda d: any(d == r or d.startswith(r.rstrip("/") + "/") for r in roots)    # noqa: E731
    raw = _raw_platform(eng.p)
    state = {}
    for path, lst in by_path.items():
        if any(r["t"] > T for r, fx, k in lst):
            continue                            # a line after T names it: its own line decides
        upto = [(r["n"], r["t"], fx) for r, fx, k in lst if r["t"] <= T]
        if upto:
            n, t, fx = max(upto)
            state[path] = (t, fx != "gone")
    dirs = set()
    for path, (t, there) in state.items():
        if there:
            d = os.path.dirname(path)
            while d not in dirs and d != os.path.dirname(d):
                dirs.add(d)
                d = os.path.dirname(d)
    out = []
    for path, (t, there) in sorted(state.items()):
        if not there or path in dirs or path in seen or not inside(path) or eng.skip(path):
            continue
        if home is not None and not inside_home(home, path):
            continue
        if not library and library_path(path):
            continue
        if t0 is not None and t <= t0:
            lim = True
            if bad_vols:
                a = path
                while a != "/" and not os.path.lexists(a):
                    a = os.path.dirname(a)
                try:
                    lim = raw.volume_root(a) not in bad_vols
                except OSError:
                    lim = False
            if lim:
                continue                        # the snapshot holds it: the walk decides it
        d, up_gone = os.path.dirname(path), False
        while d != os.path.dirname(d):
            st = state.get(d)
            if st and not st[1] and st[0] >= t:
                up_gone = True
                break
            d = os.path.dirname(d)
        if up_gone or os.path.lexists(path):
            continue
        out.append((path, t))
        seen.add(path)
    return out


def _loss_entries(lost, fresh, snap, dry):
    """name_losses' entries, one per file, for files read in the snapshot (lost) and files named from their lines
    (fresh), when they fit LOSS_NAME_MAX or there are only fresh ones."""
    out = []
    if lost:
        why1 = ("it is in the snapshot of %s and is not there %s, and ScriptKitty has no change written down for it (it "
                "was deleted while the service was stopped or far behind), so the go-back %s it back"
                % (snap["date"], "now" if dry else "when the go-back ends", "would not put" if dry else "did not put"))
        out += [(lp, why1) for lp in sorted(lost)]
    for lp, t in sorted(fresh):
        out.append((lp, "ScriptKitty saw it made or changed at %s, after the newest snapshot of ours from before that "
                        "time, and it is not there %s, with no change written down for it since (it was deleted while "
                        "the service was stopped or far behind); no snapshot holds it, so the go-back %s it back"
                    % (time.strftime("%H:%M:%S", time.localtime(t)), "now" if dry else "when the go-back ends",
                       "would not put" if dry else "did not put")))
    return out


def _nr_rows(failed, counted):
    """The window's not_restored rows; a folder entry name_losses counted carries its count (ENGINE-API.md)."""
    counted = counted or {}
    rows = [dict({"path": a, "why": b}, **({"count": counted[a]} if a in counted else {})) for a, b in failed]
    if len(rows) > NR_ROWS:
        # past NR_ROWS rows the rest goes in one row with its count, so a window that sums `count` (ui/words.py) never
        # says fewer than were not put back (gate R6, 11-27: the rows were cut at 500 and the rest dropped)
        rest = rows[NR_ROWS - 1:]
        n = sum(int(r.get("count") or 1) for r in rest)
        many = "file or folder" if n == 1 else "files and folders"
        rows = rows[:NR_ROWS - 1] + [{"path": "%d more %s" % (n, "place" if n == 1 else "places"), "count": n,
                                      "why": "%d more %s could not be put back (the window lists only so many; "
                                             "sudo sk back --dry-run with the same time lists them all)" % (n, many)}]
    return rows


NR_ROWS = 500           # the window's not_restored rows, at most (the last one counts the rest)


def lost_count(failed, counted):
    """How many places failed stands for: a folder entry name_losses counted stands for its files."""
    have = {a for a, _ in failed}
    return len(failed) + sum(n - 1 for f, n in (counted or {}).items() if f in have)


def _back_core(eng, todo, by_path, out, result=None, T=None, mark=None, library=False):
    p = eng.p
    if hasattr(p, "set_ours"):
        p.set_ours(eng.link_is_ours)
    eng.refresh_snaps()
    # gate name-every-loss-6 risk 0 (11-27): the bookmark this go-back tells the person about ("To take this back") waits
    # after its snapshot for the service, as `sudo sk mark` does, so a file made in tmutil's last moments is written down
    # before the bookmark line and a go-back to it names that file if it is lost.
    mw, mlate = getattr(eng, "mark_wait", None), []
    mk, _ = eng.mark(after=settle_after(mw, mlate, p.now, eng.mark_sleep) if mw else None)
    mlate = next((x for x in reversed(mlate) if x), None)
    done, notback = [], []
    folders = []             # folders made again (their "rmdir" lines): said apart, not counted with the files
    made_as = {}             # path -> "clone" or "copy": how a put-back from a kept link made its new file (row m6)
    set_said = {}            # path -> what a settings put-back changed, in words (23 Nov)
    r_of = {path: item[0] for path, item in todo.items()}
    # a stopped go-back's own temporary files beside these places go first: never named as made after the time
    nleft = drop_own_leftovers(eng, p, {os.path.dirname(x) for x in todo})
    plan, left, failed = plan_back(eng, todo, by_path)
    note_goback_places(eng, [path for path, _, _ in plan])
    try:
        scope = loss_scope(eng, todo, mark) if T is not None else None
    except Exception as e:      # said by name_losses below, which reads it again and breaks the same way
        log("loss scope failed:", repr(e))
        scope = None
    readers = {}
    held = {}                # place -> settings it changes ([] for none): places that already held the bytes they are put
    #                          back with (dry_back's "same"), read before each is written
    stack = contextlib.ExitStack()
    with stack:
        for path, d, n in plan:
            cur = p.lstat(path)
            curreg = cur is not None and _stat.S_ISREG(cur.st_mode)
            ws = want_settings(todo[path][2])
            hd = _holds(p, path, d[1], cur) if curreg and d[0] in ("link", "copy") else None
            if hd:
                # counted apart in the reply, as the preview said it (round 8: the Linux reply counted such a file in
                # "Put back 8 files"). Written again all the same: from the kept link that write makes a new file with the
                # kept owner, permissions and modified time (the preview's "settings put back"), so skipping it would
                # leave those as they are now (tests/mac/check-mac-held-reply.py). Its settings as dry_back says them.
                ch = settings_change(*hd)
                if d[0] != "link":
                    ch = [c for c in ch if c[0] != "modified time"] if hd[0].get("uid") != hd[1].get("uid") else []
                held[path] = ch
            try:
                if d[0] == "folder":
                    _put_folder(eng, path, d[1])
                    folders.append(path)
                    continue
                if d[0] == "settings":          # a chmod or chown alone: only the settings its line kept
                    said = _put_settings(eng, path, ws, mk)
                    if said:
                        set_said[path] = said
                    done.append((path, "settings"))
                    continue
                if d[0] == "link":
                    how = _put_link(eng, path, d[1], cur, curreg, mk, notback)
                    if how:
                        made_as[path] = how
                    verify_put(eng, path, d, None, r_of[path])
                else:
                    if d[0] == "snap":
                        key = d[1]["date"]
                        if key not in readers:
                            readers[key] = stack.enter_context(p.open_snapshot(d[1], d[2]))
                        tmpd = eng.sp(d[2], "now/tmp-%d" % os.getpid())
                        p.makedirs(eng.sp(d[2], "now"))
                        readers[key].copy_out(path, tmpd)
                        src = tmpd
                    else:
                        src = d[1]
                        if d[2] and isinstance(p, _AdminPlatform):
                            # an old copy, kept before copies carried their owner (OLD_COPY): the words send a person
                            # to `sudo sk undo N`, and on a real Mac (run 2, 21 Nov) that refused, the copy being
                            # root's. Asked by an administrator, it becomes the copy of the person whose place it is.
                            p.adopt_old_copy(src, path)
                    _keep_copy(eng, path, cur, curreg, mk, notback)
                    p.write_in_place(src, path)
                    try:
                        verify_put(eng, path, d, src, r_of[path])
                    finally:
                        if d[0] == "snap":
                            p.unlink(src)
                if ws:
                    # the settings the place had then, from the line that said them, after its bytes (23 Nov)
                    try:
                        said = _put_settings(eng, path, dict(ws, ino=None), mk)
                    except (Differs, OSError) as e:
                        failed.append((path, "its bytes were put back, but its settings were not: " + (
                            getattr(e, "strerror", None) or str(e))))
                        continue
                    if said:
                        set_said[path] = said
                done.append((path, d[0]))
            except Differs as e:
                failed.append((path, str(e)))
            except FileNotFoundError as e:
                failed.append((path, str(e) if "snapshot" in str(e) else "a folder or file it needs is missing"))
            except NotYours as e:
                if d[0] == "copy" and d[2] and e.root_owned:     # kept before copies were marked with their owner
                    failed.append((path, OLD_COPY % n))
                else:
                    failed.append((path, "the system said: " + str(e)))
            except (OSError, subprocess.SubprocessError) as e:
                failed.append((path, "the system said: " + (getattr(e, "strerror", None) or str(e))))
    try:      # what the bookmark's snapshot holds there and is still not back, with no line (name_losses)
        lost, counted, notes, broken = name_losses(eng, todo, by_path, T, mark, [a for a, _ in failed] + list(left),
                                                   library=library, scope=scope)
    except Exception as e:      # the look broke: said, and the go-back does not say it did all
        lost, counted, broken = [], {}, True
        notes = ["NOT CHECKED: whether files ScriptKitty has no change written down for were lost could not be looked "
                 "at (%s)" % (getattr(e, "strerror", None) or e)]
    failed.extend(lost)
    if mlate:
        notes.append("The bookmark m%d, to take this back, was taken while ScriptKitty was still behind: %s A file made "
                     "just before it that ScriptKitty has not written down yet counts as made after it, so a go-back to "
                     "that bookmark leaves that file as it is." % (mk, late_words(mlate, time.time())))
    done_goback_places(eng)
    if nleft:
        print(LEFTOVER_WORDS % (nleft, "" if nleft == 1 else "s"), file=out)
    for path, how in done:
        if how == "settings":
            print("settings put back: %s (its bytes stay as they are; %s)" % (
                path, set_said.get(path) or "they were already the ones its line kept"), file=out)
            continue
        if path in held:
            print("%s: %s (from %s, written again from it%s: it already held those bytes%s%s)" % (
                "settings put back" if held[path] or path in set_said else "already as it was", path,
                {"link": "the kept link", "copy": "a kept copy"}[how], MADE_AS_WORDS.get(made_as.get(path), ""),
                (", " + settings_words(held[path])) if held[path] else "",
                ("; and its settings as they were: " + set_said[path]) if path in set_said else ""), file=out)
            continue
        print("put back: %s (from %s%s%s)" % (path, {"link": "the kept link", "copy": "a kept copy",
                                                      "snap": "a snapshot"}[how], MADE_AS_WORDS.get(made_as.get(path), ""),
                                             ("; and its settings as they were: " + set_said[path]) if path in set_said else ""),
              file=out)
    for path in folders:
        print("folder made again: %s" % path, file=out)
    for path in left:
        print("made after that time; left as it is: %s" % path, file=out)
    for path in notback:
        print("this go-back cannot be taken back for: %s (no room or no way to keep how it is now)" % path, file=out)
    for path, why in failed:
        print("could not put back: %s: %s" % (path, why), file=out)
    for x in notes:
        print(x, file=out)
    nheld = sum(1 for path, how in done if path in held)
    print("%d put back%s, %d left, %d could not be put back.%s To take this back: sudo sk back m%d"
          % (len(done) - nheld, (", %d already held those bytes" % nheld) if nheld else "", len(left),
             lost_count(failed, counted), " Not every place was checked: see NOT CHECKED above." if broken else "",
             mk), file=out)
    if result is not None:
        result.update(done=done, left=left, failed=failed, notback=notback, mark=mk, made_as=made_as,
                      held=sorted(path for path, how in done if path in held), counted=counted, notes=notes,
                      broken=broken, folders=folders)
    return 1 if failed or broken else 0


def _put_folder(eng, path, k):
    """A folder its "rmdir" line says was deleted, made again (real Mac, 1 Dec, XB12): through the held folders
    (makedirs, never following a link), with the permissions its line kept as far as the umask lets them; its owner is
    the folder above's, as for any folder a put-back makes. The go-back's own line comes first, so a later go-back
    knows this folder was made by it and leaves it as it is."""
    p = eng.p
    eng.diary.append(p.now(), op="back", path=path, size=0, fx="made", kept=dict(NONE_FOLDER), by="go-back")
    p.makedirs(path, int(k.get("mode", 0o755)) & 0o777)
    st = p.lstat(path)
    if st is None or not _stat.S_ISDIR(st.st_mode):
        raise Differs("it is not a folder after it was made again")


def _holds(p, path, src, cur):
    """Does the regular file at path (lstat cur) hold now the very bytes of src, the kept link or copy (dry_back's test)?
    -> (its digest, src's digest) when it does, else None."""
    try:
        dg = p.digest(src)
        if not dg or not dg.get("sha") or cur.st_size != dg.get("size"):
            return None
        dn = p.digest(path)
    except (OSError, ValueError):
        return None         # not read: said as a put-back, as before
    return (dn, dg) if dn and dn.get("sha") == dg["sha"] else None


def _put_settings(eng, path, ws, mk):
    """Give the place the permissions, owner and group a line kept (ws: collect's put_settings).  How they are now goes
    on a "back" line first, so that the go-back's bookmark can take it back.  -> what changed, in words ("" when
    nothing had to).  Set-id bits are never given (as clone_out); the result is read again and held to ws (Differs)."""
    p = eng.p
    now = p.digest(path, 0)
    if now is None:
        raise Differs("it is not there any more")
    if ws.get("ino") is not None and now.get("ino") != ws["ino"]:
        raise Differs(SETTINGS_OTHER_FILE)
    tgt = dict(now, mode=ws["mode"], uid=ws["uid"], gid=ws["gid"])
    ch = settings_change(now, tgt)
    if not ch:
        return ""
    eng.diary.append(p.now(), op="back", path=path, size=now["size"], fx="settings", by="go-back",
                     before=[_stat.S_IMODE(now["mode"]), now["uid"], now["gid"]],
                     after=[ws["mode"] & 0o777, ws["uid"], ws["gid"]],
                     kept={"kind": "settings", "mode": _stat.S_IMODE(now["mode"]), "uid": now["uid"], "gid": now["gid"],
                           "ino": now["ino"]})
    p.set_settings(path, ws)
    got = p.digest(path, 0)
    if got is None:
        raise Differs("it is not there after its settings were put back")
    miss = settings_change(got, tgt)
    if miss:
        raise Differs("its settings are not the ones its line kept after they were put back: " + settings_words(miss))
    return settings_words(ch)


def _settings_checks(st, ws):
    """What every set_settings checks on the opened file before it changes anything."""
    if not _stat.S_ISREG(st.st_mode):
        raise PermissionError("that is not a plain file, so ScriptKitty did not change its settings")
    if ws.get("ino") is not None and st.st_ino != ws["ino"]:
        raise PermissionError(SETTINGS_OTHER_FILE)


def _apply_settings(fd, st, ws):
    """fchown (only what differs), then fchmod (a chown can clear set-id bits; none are ever given)."""
    uid = ws["uid"] if ws["uid"] != st.st_uid else -1
    gid = ws["gid"] if ws["gid"] != st.st_gid else -1
    if uid != -1 or gid != -1:
        os.fchown(fd, uid, gid)
    if _stat.S_IMODE(st.st_mode) != (ws["mode"] & 0o777) or uid != -1 or gid != -1:
        os.fchmod(fd, ws["mode"] & 0o777)


def _in_group(uid, gid):
    """Is the person uid in group gid (their own group or one of their groups)?"""
    try:
        pw = pwd.getpwuid(uid)
        return gid == pw.pw_gid or gid in os.getgrouplist(pw.pw_name, pw.pw_gid)
    except (KeyError, OSError, AttributeError):
        return False


def _keep_copy(eng, path, cur, curreg, mk, notback):
    """Keep how the file is now as a copy (used when the old version is written over it in place)."""
    p = eng.p
    if not curreg:
        eng.diary.append(p.now(), op="back", path=path, size=0, fx="made", kept=dict(NONE_CREATE), by="go-back")
        return
    vol = eng.vol_of(path, cur)
    try:
        eng.check_store(vol)
        name = "m%d-%d" % (mk, len(eng.check_store(vol).listdir("now")))
        p.copy_into(path, eng.sp(vol, "now/" + name))
        kept = {"kind": "copy", "name": name, "vol": vol, "owner": cur.st_uid}   # the owner: see OLD_COPY
    except OSError as e:
        notback.append(path)
        kept = {"kind": "none", "why": "could not keep how it was: %s" % (e.strerror or e)}
    eng.diary.append(p.now(), op="back", path=path, size=cur.st_size, fx="edited", kept=kept, by="go-back")


# How a put-back from a kept link made the person's new file (Platform.clone_out's answer, row m6): said on its line
MADE_AS_WORDS = {"clone": ", as a clone: it takes no new room until one of the two is changed",
                 "copy": ", as a full copy: this disk cannot make clones"}


# A go-back makes a new file beside the place and renames it over the name: NAME.sk-tmp-PID (_put_link) or .NAME.sk-PID
# (_open_target). A stop between the write and the rename (kill -9, a power cut: no Python is left to clean up) leaves
# that name in the person's folder (hosted Mac 4 Dec, mac-worst-1204: f027786.txt.sk-tmp-22533, then named by the next
# go-back as "made after that time; left as it is"). Before it writes, a go-back writes down the folders it will touch
# and its PID (LEFTOVER_FILE in the state folder); the next go-back and the service's start look in those folders, and
# the go-back in the folders of its own places, and remove a name only when it is exactly one of those two shapes, its
# PID is not a running process, and it is a plain file (lstat: a link is never followed, and is left).
LEFTOVER_FILE = "goback-places-%d.json"
LEFTOVER_NAMES = (re.compile(r"(?s)(.+)\.sk-tmp-([1-9][0-9]{0,9})"), re.compile(r"(?s)\.(.+)\.sk-([1-9][0-9]{0,9})"))
LEFTOVER_WORDS = ("removed %d temporary file%s of ScriptKitty's own, left beside the files by a go-back that was "
                  "stopped part way")


def pid_running(pid):
    """True when a process with this PID runs now (any process: a live PID is never taken as a stopped go-back's)."""
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError, OverflowError):
        return True
    return True


def leftover_pid(name):
    """The PID in a go-back's temporary name, or None when the name is not exactly one of the two shapes."""
    for rx in LEFTOVER_NAMES:
        m = rx.fullmatch(name)
        if m:
            return int(m.group(2))
    return None


def own_leftovers(p, dirs):
    """[path] of the go-back temporary files a stopped go-back left in these folders, which may be removed: the exact
    name shape, a PID that is not running, a plain file. Nothing is written."""
    out = []
    for d in sorted(set(dirs)):
        try:
            names = list(p.listdir_inodes(d).values())
        except (OSError, NotImplementedError):
            continue
        for n in sorted(names):
            pid = leftover_pid(n)
            if pid is None or pid_running(pid):
                continue
            path = os.path.join(d, n)
            try:
                st = p.lstat(path)
            except (OSError, NotImplementedError):
                continue
            if st is not None and _stat.S_ISREG(st.st_mode):
                out.append(path)
    return out


def _leftover_records(eng):
    """[(pid, dirs, file)] of every go-back that wrote down its folders and has not ended (one file per go-back)."""
    out = []
    try:
        names = os.listdir(eng.state_dir)
    except OSError:
        return out
    for n in sorted(names):
        m = re.fullmatch(r"goback-places-([1-9][0-9]{0,9})\.json", n)
        if not m:
            continue
        path = os.path.join(eng.state_dir, n)
        try:
            with open(path) as f:
                j = json.load(f)
            dirs = [d for d in j.get("dirs", []) if isinstance(d, str) and os.path.isabs(d)]
        except (OSError, ValueError, AttributeError):
            dirs = []
        out.append((int(m.group(1)), dirs, path))
    return out


def leftover_dirs(eng):
    """The folders go-backs wrote down before they wrote (stopped, or running now): [] when none."""
    return sorted({d for _, dirs, _ in _leftover_records(eng) for d in dirs})


def note_goback_places(eng, paths):
    """Written down before the first write: the folders this go-back will make files in, in a file named by its PID."""
    rec = os.path.join(eng.state_dir, LEFTOVER_FILE % os.getpid())
    try:
        with open(rec + ".new", "w") as f:
            json.dump({"dirs": sorted({os.path.dirname(x) for x in paths})}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(rec + ".new", rec)
    except OSError as e:
        log("the go-back's folders could not be written down:", repr(e))


def done_goback_places(eng, stopped_only=False):
    """This go-back's record goes when it ends; with stopped_only (the service's start), every record whose go-back
    is not running."""
    for pid, _, path in _leftover_records(eng):
        if (pid != os.getpid()) if not stopped_only else pid_running(pid):
            continue
        with contextlib.suppress(OSError):
            os.unlink(path)


def drop_own_leftovers(eng, p=None, dirs=()):
    """Remove what own_leftovers finds in dirs and in the written-down folders. -> how many were removed."""
    p = p or eng.p
    n, bad = 0, False
    for path in own_leftovers(p, list(dirs) + leftover_dirs(eng)):
        try:
            p.unlink(path)
            n += 1
        except (OSError, NotImplementedError) as e:
            log("a stopped go-back's temporary file could not be removed:", path, repr(e))
            bad = True
    if not bad:         # nothing of theirs is left: the records of go-backs that are not running go
        done_goback_places(eng, stopped_only=True)
    return n


def _put_link(eng, path, link, cur, curreg, mk, notback):
    p = eng.p
    if curreg:
        name, _, why = eng.ensure_link(path, cur)
        vol = eng.vol_of(path, cur)
        kept = {"kind": "link", "name": name, "vol": vol} if name else {"kind": "none", "why": why}
        if not name:
            notback.append(path)
        eng.diary.append(p.now(), op="back", path=path, size=cur.st_size, fx="replaced", kept=kept, by="go-back")
    else:
        eng.diary.append(p.now(), op="back", path=path, size=0, fx="made", kept=dict(NONE_CREATE), by="go-back")
    p.makedirs(os.path.dirname(path), 0o755)
    tmp = "%s.sk-tmp-%d" % (path, os.getpid())
    # Row m6 (real Mac run 23): the kept file is never linked back as the person's file. When it was, the
    # person's file and the only kept version were one file (one inode, measured: tests/mac/check-mac-back-edit-again.py),
    # an edit in place after the put-back wrote into the kept version too, and no go-back could bring the bookmark's
    # bytes back again. Now a NEW file (an APFS clone, or a copy on a disk that cannot clone) is made beside the place and
    # renamed over it; the kept link stays apart. A new file also never meets the place as the same file, so the
    # rename always moves the temp name away (run 23's NAME.sk-tmp-PID and "File exists", ecb4791).
    how = p.clone_out(link, tmp)
    try:
        p.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            p.unlink(tmp)
        raise
    # clone_out's answer is said (row m6: run 24 could not tell a clone from a copy): "clone" or "copy"
    return how if how in ("clone", "copy") else None


def parse_when(s, now):
    m = re.fullmatch(r"(\d+)([smhd])", s)
    if m:
        return now - int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    m = re.fullmatch(r"(\d{1,2}):(\d\d)", s)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        d = datetime.datetime.fromtimestamp(now).replace(hour=int(m.group(1)), minute=int(m.group(2)),
                                                          second=0, microsecond=0)
        t = d.timestamp()
        return t - 86400 if t > now else t
    return None


def run_back(eng, spec, out, library=False, dry=False, promise=None):
    recs = eng.diary.read()
    m = re.fullmatch(r"m(\d+)", spec)
    if m:
        n = int(m.group(1))
        if not any(r["n"] == n and r.get("op") == "mark" for r in recs):
            print("there is no bookmark %s" % spec, file=out)
            return 2
        which = lambda r: r["n"] > n
        T = next((r["t"] for r in recs if r["n"] == n), None)
        mark_n = n
    else:
        t = parse_when(spec, eng.p.now())
        if t is None:
            print("time not understood: %s (use 10m, 2h, 1d, 14:32 or mN)" % spec, file=out)
            return 2
        which = lambda r: r["t"] > t
        T, mark_n = t, None
    todo, by_path = collect(recs, which)
    if not library:
        todo, lib = set_library_apart(todo)
        if lib:
            print(library_words(lib, spec), file=out)
    if dry:
        eng.recheck_stores()
        rows, left, failed = dry_core(eng, todo, by_path)
        try:
            lost, counted, notes, broken = name_losses(eng, todo, by_path, T, mark_n, [a for a, _ in failed] + list(left),
                                                       dry=True, library=library)
        except Exception as e:
            lost, notes, broken = [], ["NOT CHECKED: whether files ScriptKitty has no change written down for would be "
                                       "lost could not be looked at (%s)" % (getattr(e, "strerror", None) or e)], True
        failed = failed + lost
        rc = say_dry(rows, left, failed, out)
        for x in notes:
            print(x, file=out)
        rc = rc or (1 if broken else 0)
        n = len(cloud_pick(recs, which))
        if n:
            print("not tried here: %d cloud change(s); they are looked at only when the go-back runs" % n, file=out)
        tok = promise_token(T, None, max([r["n"] for r in recs] or [0]), rows, [a for a, _ in failed], left)
        print(("to do this go-back and be told where it does not do what this said: sudo sk back %s --as-tried %s" % (spec, tok))
              if tok else "this plan is too long to carry to the go-back, so the go-back cannot check it", file=out)
        return rc
    pv = None
    if promise is not None:
        pv = promise_read(promise)
        if not promise_ties(pv, T, None):
            print("that --as-tried is not from a preview of this go-back (another time, or not read), so it is not "
                  "checked; the go-back runs as asked", file=out)
            pv = None
    n_press = max([r["n"] for r in eng.diary.read()] or [0])
    result = {}
    rc = back_core(eng, todo, by_path, out, result, T, mark_n, library)
    if pv:
        nr = {a: b for a, b in (result.get("failed") or [])} if isinstance(result.get("failed"), list) else {}
        d = promise_check(eng, pv, [r for r in recs if which(r) and r.get("op") in DATA_OPS], None, library, nr, n_press)
        for x in d:
            print("NOT AS PREVIEWED: " + x["say"], file=out)
        if d:
            rc = rc or 1
    clouds = cloud_pick(recs, which)        # the cloud calls after that time too, newest first
    if clouds:
        rep, tried = cloud_put_back(eng, clouds)
        say_cloud(rep, tried, out)
        rc = rc or (1 if rep["not_restored"] else 0)
    return rc


def run_undo_cloud(eng, recs, rec, out):
    """`sudo sk undo N` on a cloud line: the whole burst when N is the first call of one (the number `sk list` shows),
    else that one call."""
    members = [rec]
    for run in cloud_runs(recs):
        if len(run) > 1 and run[0][0]["n"] == rec["n"]:
            members = [r for r, _ in run]
            break
    ids = {r["n"] for r in members}
    todo = cloud_pick(recs, lambda x: x["n"] in ids)
    if not todo:
        print("that cloud change was already put back (or is not one that can be)", file=out)
        return 0
    rep, tried = cloud_put_back(eng, todo)
    say_cloud(rep, tried, out)
    return 1 if rep["not_restored"] else 0


def run_undo(eng, n, out):
    recs = eng.diary.read()
    rec = next((r for r in recs if r["n"] == n), None)
    if rec is not None and cloud_view(rec) is not None:
        return run_undo_cloud(eng, recs, rec, out)
    if rec is None or not effects(rec):
        print("change %d is not one that touched a file" % n, file=out)
        return 2
    todo, by_path = collect(recs, lambda r: r["n"] == n)
    return back_core(eng, todo, by_path, out)


# ---------------------------------------------------------------------------------------------
# THE WINDOW'S SOCKET: the room and the cat ask the service here, as the user they run as.
#   One JSON line in, one JSON line out, the framing ui/engine.py speaks, so engine.py is unchanged
#   (it only needs SK_SOCK or this path as its default: /run does not exist on a Mac).
#   The rights come from the peer's uid (LOCAL_PEERCRED), not from the socket's mode (0666).
#   root sees and may undo everything. Any other uid sees, and may undo, only the changes whose EVERY
#   path is under its own home folder; the others' changes are not shown at all. No uid: refused.
#   Answers: status, list (all, since, limit), undo (id, or last). Anything else is refused in words.
#   Not answered on purpose: held (nothing is ever held here), mark, back, show, space, free.
#   Fields the diary cannot fill are left out: who (FSEvents names no program), by, filesystems, kept,
#   folders, files, gaps, backlog, databases, making, low, stats.
# ---------------------------------------------------------------------------------------------
DATA_OPS = ("create", "change", "delete", "rename", "back", "attr")
DESTRUCTIVE_OPS = ("delete", "change", "rename")
FX_COUNT = {"made": "create", "edited": "change", "replaced": "change", "gone": "delete", "settings": "attr"}


class ServiceState:
    """What the socket reports about the service itself: watching once the first walk is done AND the
    FSEvents stream has started (events wait in a queue until the walk is done)."""
    def __init__(self, clock=time.time, on_watching=None):
        self.clock = clock
        self.started = False
        self.walked = False
        self.since = None
        self.on_watching = on_watching      # serve: up_note, once both are done (lane clock-names-2)
        self.noted = False                  # lane clock-names-4: watching only once the start line is written
        self._lock = threading.Lock()

    def _maybe(self):
        if self.started and self.walked and self.since is None:
            self.since = self.clock()
            if self.on_watching is not None:
                try:
                    self.on_watching()
                except Exception as e:
                    log("the start line could not be written:", repr(e))
            self.noted = True

    def note_started(self):
        with self._lock:
            self.started = True
            self._maybe()

    def note_walked(self):
        with self._lock:
            self.walked = True
            self._maybe()

    @property
    def watching(self):
        # gate on 4605bfa, 11-28 (not a FAIL): watching was true from note_walked on, before on_watching had written
        # the start line, so a go-back asked in that gap read a diary with no span for this stop
        return self.started and self.walked and self.noted

    @property
    def scanning(self):
        return not self.walked


def ago(secs):
    secs = max(0, int(secs))
    if secs < 90:
        return "%ds" % secs
    if secs < 5400:
        return "%dm" % (secs // 60)
    if secs < 172800:
        return "%dh" % (secs // 3600)
    return "%dd" % (secs // 86400)


def clock(t):
    return time.strftime("%H:%M:%S", time.localtime(t))


class Lag:
    """How far behind its FSEvents queue the service's worker is (finding M1).  heard() is the watcher's callback: it
    notes when a batch arrived and puts it on the queue; the worker calls take() before a batch and done() after it.
    caught(need) -> ("caught"|"behind"|"settling", the arrival time of the oldest batch not written down yet, how many
    changes wait).  Times are the wall clock (time.time), the same clock root's sk reads for its press."""

    def __init__(self, q=None, clock=time.time):
        self.q = q if q is not None else queue.Queue()
        self.clock = clock
        self.cv = threading.Condition()
        self.pending = collections.deque()     # (arrived, count), in the queue's own order
        self.batch = None                      # (arrived, count) of the batch the worker is writing down now
        self.last = None                       # when the newest batch was heard

    def heard(self, evs):
        t = self.clock()
        with self.cv:
            self.pending.append((t, len(evs)))
            self.last = t
            self.q.put(evs)

    def take(self):
        evs = self.q.get()
        with self.cv:
            if evs is None:            # a stop put on the queue by hand (run_worker's stop), not a batch heard
                self.batch = None
            else:
                self.batch = self.pending.popleft() if self.pending else (self.clock(), len(evs))
        return evs

    def done(self):
        with self.cv:
            self.batch = None
            self.cv.notify_all()

    def _state(self, need):
        olds = ([self.batch] if self.batch else []) + list(self.pending)
        b = min((a for a, _ in olds), default=None)
        n = sum(c for _, c in olds)
        if b is not None and b <= need:
            return "behind", b, n
        now = self.clock()
        if self.last is not None and self.last > need - SETTLE and now < need + SETTLE:
            return "settling", self.last, n
        return "caught", None, 0

    def caught(self, need):
        with self.cv:
            return self._state(need)

    def wait(self, need, limit):
        """Wait up to `limit` s until every change heard before `need` is written down. -> None, or (state, t, n)."""
        end = time.monotonic() + limit
        with self.cv:
            while True:
                st = self._state(need)
                if st[0] == "caught":
                    return None
                left = end - time.monotonic()
                if left <= 0:
                    return st
                self.cv.wait(min(left, 0.25))


def behind_words(state, b, n, now):
    """What a go-back or a bookmark says when the service has not written down everything before it (the Windows words,
    skd/win.py behind_words)."""
    if state == "walking":
        return ("ScriptKitty's service has just started and is still taking its first look at your files, so changes "
                "made while it was stopped%s are not all written down yet."
                % ((" (from %s)" % clock(b)) if isinstance(b, (int, float)) and not isinstance(b, bool) else ""))
    if state in ("behind", "settling") and b is not None:
        return ("ScriptKitty is still %s behind the changes on this computer: the oldest of the %d it has not written down "
                "yet is from %s." % (ago(max(0.0, now - b)), n, clock(b)))
    return "ScriptKitty's service has not said how far it has got, so the newest changes may not be written down yet."


class DiaryTail:
    """The diary lines of the last `keep` seconds, read incrementally (only what was appended since the
    last call), so a window that asks every two seconds never makes the service re-read the whole file."""
    START_BYTES = 32 * 1024 * 1024

    def __init__(self, path, keep, clock=time.time):
        self.path, self.keep, self.clock = path, keep, clock
        self.recs = []
        self.off = None
        self.lock = threading.Lock()

    def _pull(self):
        try:
            size = os.stat(self.path).st_size
        except FileNotFoundError:
            self.recs, self.off = [], None
            return
        skip_first = False
        if self.off is None or size < self.off:
            self.recs = []
            self.off = max(0, size - self.START_BYTES)
            skip_first = self.off > 0
        if size == self.off:
            return
        with open(self.path, "rb") as f:
            f.seek(self.off)
            data = f.read(size - self.off)
        end = data.rfind(b"\n")
        if end < 0:
            return                      # a line still being written
        self.off += end + 1
        lines = data[:end].split(b"\n")
        if skip_first:
            lines = lines[1:]
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("n"), int) and isinstance(r.get("t"), (int, float)):
                self.recs.append(r)

    def records(self):
        with self.lock:
            self._pull()
            cut = self.clock() - self.keep
            i = 0
            while i < len(self.recs) and self.recs[i]["t"] < cut:
                i += 1
            if i:
                del self.recs[:i]
            return list(self.recs)


def inside_home(home, path):
    p = os.path.normpath(path)
    return p == home or p.startswith(home + "/")


def rec_paths(r):
    return [p for p, _, _ in effects(r)]


def count_key(r, fx):
    return FX_COUNT.get(fx, "change") if r.get("op") == "back" else r.get("op")


def where_of(paths):
    paths = list(dict.fromkeys(paths))
    if not paths:
        return None
    if len(paths) == 1:
        return paths[0]
    cp = os.path.commonpath(paths)
    return os.path.dirname(cp) if cp in paths else cp


def _finish(recs):
    """One group of the window's list from its diary lines (oldest first), or None when everything in
    it was made and removed inside it (nothing left to show or to undo)."""
    first_fx, netted = {}, set()
    for r in recs:
        for path, fx, _ in effects(r):
            if path not in first_fx:
                first_fx[path] = fx
            elif fx == "gone" and first_fx[path] == "made":
                netted.add(path)
    counts, paths, lost, size, size_unknown, n, destructive = {}, [], 0, 0, False, 0, False
    admin_only = 0
    for r in recs:
        eff = [e for e in effects(r) if e[0] not in netted or r.get("op") == "rename"]
        if not eff:
            continue
        n += 1
        if r.get("op") in DESTRUCTIVE_OPS:
            destructive = True
        key = count_key(r, eff[0][1])
        counts[key] = counts.get(key, 0) + 1
        for path, fx, kept in eff:
            paths.append(path)
            k = kept.get("kind")
            if fx in ("gone", "edited", "replaced") and k == "none":
                lost += 1
            if k == "copy" and "owner" not in kept and fx in ("edited", "replaced", "gone"):
                admin_only += 1             # kept before copies carried their owner: only root puts it back
            if k in ("link", "copy", "snapshot"):
                if fx == "gone":
                    size += int(r.get("size") or 0)
                else:
                    size_unknown = True     # how big the old version was is not in the diary
    if not n:
        return None
    g = {"id": recs[0]["n"], "t0": min(r["t"] for r in recs), "t1": max(r["t"] for r in recs),
         "counts": counts, "where": where_of(paths), "paths": list(dict.fromkeys(paths))[:50], "n": n,
         "destructive": destructive, "lost": lost, "by_sk": recs[0].get("op") == "back",
         "_ns": [r["n"] for r in recs if effects(r)]}
    if size and not size_unknown:
        g["bytes"] = size
    if admin_only:
        g["admin_only"] = admin_only
    return g


def cloud_view(ln):
    """What the window may be told of one cloud line (kind 'cloud.*', written by the cloud engine): {verb, host,
    path, kept}.  The line's `path` is 'METHOD scheme://host/path'; the query, any user:password@ and control
    characters are left out, and no key, header or body is on the line.  (The same few lines are in daemon.py
    and win.py.)  Shown to every caller; who may put it back is decided in groups_newest_first and Control.undo."""
    if ln.get("op") != "adapter" or not str(ln.get("kind") or "").startswith("cloud."):
        return None
    m = re.match(r"([A-Za-z]+) [A-Za-z][A-Za-z0-9+.-]*://([^/\s?#]*)([^\s?#]*)", str(ln.get("path") or ""))
    method, host, path = (m.group(1).upper(), m.group(2).rsplit("@", 1)[-1], m.group(3)) if m else ("", "", "")
    verb = "made" if ln.get("cls") == "create" else "deleted" if method == "DELETE" else "changed"
    clean = lambda x, n: "".join(ch for ch in x if ch.isprintable())[:n]
    return {"verb": verb, "host": clean(host, 100) or "an unknown host", "path": clean(path, 200),
            "kept": ln.get("kept") if isinstance(ln.get("kept"), bool) else None}


CLOUD_GAP = 60.0      # seconds: cloud calls this close, one after the other, same host and kind, are ONE line (n24)


def cloud_owner(ln):
    """The uid the cloud engine wrote on a cloud line (the person whose program made the call), or None: an old line, or
    the engine could not tell (skd/cloud.py peer_uid_mac). A call made by root has none either."""
    o = ln.get("owner")
    return o if isinstance(o, int) and not isinstance(o, bool) and o > 0 else None


def _verb_counts(views):
    out = {}
    for cv in views:
        out[cv["verb"]] = out.get(cv["verb"], 0) + 1
    return out


def cloud_runs(recs):
    """The cloud lines of the diary as bursts, oldest first: [[(rec, view), ...], ...]. One agent's burst of calls is
    ONE line in the notebook (n24: 20 deletes were 20 lines): consecutive calls to the same host, of the same kind,
    each less than CLOUD_GAP after the one before (calls elsewhere in between do not break it). What an agent made and
    what it deleted or changed are never one line (examiner finding 9, 16 Nov), as on Windows (skd/win.py cloud_runs)
    and in the room (ui/moments.py). The key is the owner (the person whose program made the call, when the cloud engine
    could tell), the host and the kind: one person's undo never takes in another's calls."""
    chains, out = {}, []
    lines = [(r, cloud_view(r)) for r in recs if isinstance(r.get("n"), int) and isinstance(r.get("t"), (int, float))]
    for r, cv in sorted((x for x in lines if x[1]), key=lambda x: (x[0]["t"], x[0]["n"])):
        key = (cloud_owner(r), cv["host"], cv["verb"] == "made")
        cur = chains.get(key)
        if cur is not None and r["t"] - cur[-1][0]["t"] < CLOUD_GAP:
            cur.append((r, cv))
            continue
        chains[key] = cur = [(r, cv)]
        out.append(cur)
    return out


def cloud_who(run_recs, asker):
    """For THIS asker's view of a burst of cloud calls: 'mine' (every call is the asker's, or the asker is root, who may
    put every cloud change back), 'other' (another person's) or 'unknown' (no owner on a call: only the administrator's
    `sudo sk undo N`). The owner's uid itself is never in the view."""
    owners = {cloud_owner(r) for r in run_recs}
    if None in owners or len(owners) != 1 or asker is None:
        return "unknown"
    if asker == 0 or (isinstance(asker, int) and not isinstance(asker, bool) and owners == {asker}):
        return "mine"
    return "other"


def groups_newest_first(recs, visible, undone, asker=None):
    """The file groups (below) with the cloud lines among them, newest first. A burst of cloud calls (cloud_runs) is
    one group, shown to every caller. `cloud_who` says whether the asker (a uid; None for no one) may put it back from the
    window (`undo`); `undone` holds the numbers of the cloud lines already put back too. The group's id is its first
    call's line number; `_cns` holds every member's."""
    gs = list(_file_groups_newest_first(recs, visible, undone))
    for run in cloud_runs(recs):
        rs = [r for r, _ in run]
        who = cloud_who(rs, asker)
        g = {"id": rs[0]["n"], "t0": rs[0]["t"], "t1": rs[-1]["t"], "who": {}, "by": [], "counts": {}, "where": "",
             "paths": [], "n": len(rs), "destructive": any(bool(r.get("destructive")) for r in rs), "lost": 0,
             "by_sk": False, "kinds": ["cloud"], "cloud": [cv for _, cv in run][:20], "cloud_who": who,
             "cloud_mac": True, "cloud_verbs": _verb_counts(cv for _, cv in run),
             "undone": all(r["n"] in undone for r in rs), "_ns": [], "_cns": [r["n"] for r in rs], "_cloud": True,
             "_owner": cloud_owner(rs[0])}
        if who == "unknown":
            g["cloud_admin"] = True
        gs.append(g)
    gs.sort(key=lambda g: (g["t1"], g["id"]), reverse=True)
    return iter(gs)


NO_SNAPSHOTS_SAY = ("This Mac isn't letting me take snapshots, so edits made inside files can't be undone; "
                    "deleted and replaced files still can.")


def snapshots_failing(recs, copies=0):
    """Since when this Mac has refused ScriptKitty's snapshots, from the diary: the failures after the last snapshot
    taken (real Mac runs 2-9, 21 Nov: every `tmutil localsnapshot` failed, and nothing said so until a person's own
    edit could not be put back; exam 21 Nov, finding 2). -> {"since", "why"} or None while snapshots work.
    copies: how many files have a copy-on-write copy kept for their next edit inside (Engine.shelf). While there are
    any, edits inside files can be undone without a snapshot, so the sentence would not be true: None (row m1)."""
    if copies:
        return None
    first = None
    for r in reversed(recs):
        if r.get("op") == "snapshot":
            break
        note = str(r.get("note") or "") if r.get("op") == "note" else ""
        if note.startswith(("snapshot failed", "no snapshot with mark")):
            first = r
    if first is None:
        return None
    return {"since": first["t"], "why": str(first["note"]).split(": ", 1)[-1][:300], "say": NO_SNAPSHOTS_SAY}


USERS = "/Users"


def library_path(path):
    """True for a file under a person's ~/Library (/Users/<name>/Library/...), or inside a Photos library anywhere in
    their home (real Mac run 10, 21 Nov: macOS's Photos service wrote Photos.sqlite-shm, its .lock and a thumbnail file
    in ~/Pictures/Photos Library.photoslibrary during the wreck, and the go-back put one back): the apps' and macOS's
    own files, not ones the person made."""
    path = str(path or "")
    if not path.startswith(USERS + "/"):
        return False
    p = path[len(USERS) + 1:].split("/")
    return len(p) > 2 and (p[1] == "Library" or any(x.endswith(".photoslibrary") for x in p[1:-1]))


def in_library(r):
    return library_path(r.get("path"))


def set_library_apart(todo):
    """A go-back leaves ~/Library alone unless asked (real Mac run 9, 21 Nov: `sudo sk back m105` put back macOS's
    com.apple.xpc.activity2.plist under a running service, and tried AddressBook's and IdentityServices' -shm files).
    Returns the go-back without those, and the ~/Library paths it left out."""
    lib = sorted(p for p in todo if library_path(p))
    return {k: v for k, v in todo.items() if not library_path(k)}, lib


def library_words(lib, spec):
    n = len(lib)
    return ("%d of macOS's and apps' own files (in ~/Library or a Photos library) changed after that time too; %s left as %s. "
            "To put %s back as well: sudo sk back %s --library" % (
                n, "it was" if n == 1 else "they were", "it is" if n == 1 else "they are",
                "it" if n == 1 else "them", spec))


def _file_groups_newest_first(recs, visible, undone):
    """The window's changes, newest first: the lines this caller may see, split where the gap between
    two is GROUP_GAP seconds or more, or where a go-back's own lines begin or end. A line under ~/Library is never in
    one group with a line outside it (real Mac run 3, 21 Nov: a person's delete of their own file was one group with
    macOS's Biome, Trial and StatusKit databases written in the same seconds, so undoing it reached into those)."""
    cur = []
    for r in reversed(recs):
        if r.get("op") not in DATA_OPS or not effects(r) or not visible(r):
            continue
        if (cur and (cur[-1].get("op") == "back") == (r.get("op") == "back") and cur[-1]["t"] - r["t"] < GROUP_GAP
                and in_library(cur[-1]) == in_library(r)):
            cur.append(r)
            continue
        if cur:
            g = _finish(cur[::-1])
            if g:
                g["undone"] = all(x in undone for x in g["_ns"])
                yield g
        cur = [r]
    if cur:
        g = _finish(cur[::-1])
        if g:
            g["undone"] = all(x in undone for x in g["_ns"])
            yield g


def cloud_pick(recs, pick):
    """The cloud lines pick() wants that no earlier go-back already put back, newest first."""
    done = {x.get("undid_cloud") for x in recs if x.get("op") == "note"}
    return sorted((x for x in recs if cloud_view(x) is not None and pick(x) and x["n"] not in done),
                  key=lambda x: -x["n"])


def cloud_put_back(eng, lines):
    """Put these cloud lines back, newest first, by the cloud engine's own undo (skd/cloud.py, the code Linux and Windows
    run): it reads the thing again, checks it against what was kept and writes it back. Each line that came back (or
    was left as it is on purpose) gets a note in the diary, so it is not tried again. -> (the reply as cloud.undo
    fills it, how many lines were tried)."""
    rep = {"steps": [], "not_restored": []}
    if not lines:
        return rep, 0
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import cloud
    except ImportError as e:
        rep["not_restored"].append({"path": "cloud calls", "why": "the cloud engine is not installed here (%s)" % e})
        return rep, len(lines)

    def noted(ln):
        eng.diary.append(eng.p.now(), op="note", undid_cloud=ln["n"],
                         text="put back the cloud call %s" % (ln.get("what") or ln.get("path") or ln["n"]))
    partly = []                                         # (line, its not_restored item): may be whole once the burst is done
    for ln in lines:
        before = len(rep["not_restored"])
        try:
            cloud.undo(ln, rep)
        except Exception as e:
            rep["not_restored"].append({"path": ln.get("path") or "a cloud call",
                                        "why": "stopped on an unexpected error (%s)" % type(e).__name__})
        if len(rep["not_restored"]) == before:          # came back, or was left as it is on purpose: not tried again
            noted(ln)
        else:
            partly.append((ln, rep["not_restored"][-1]))
    try:
        cleared = cloud.settle(rep)                     # a bucket whose every object came back too is whole
    except Exception:
        cleared = []
    for ln, item in partly:
        if any(item is c for c in cleared):
            noted(ln)
    return rep, len(lines)


def say_cloud(rep, tried, out):
    for st in rep["steps"]:
        print(st, file=out)
    for x in rep.get("left") or []:
        print(x.get("say", ""), file=out)
    for x in rep["not_restored"]:
        print("NOT PUT BACK: %s: %s" % (x.get("path"), x.get("why")), file=out)
    if tried:
        print("put back: %d cloud change(s)%s%s; not put back: %d" % (
            rep.get("cloud", 0), (", only part of %d" % rep["cloud_partly"]) if rep.get("cloud_partly") else "",
            (", removed %d thing(s) the agent made" % rep["cloud_removed"]) if rep.get("cloud_removed") else "",
            len(rep["not_restored"])), file=out)


def cloud_words(run, undone=False):
    """One burst of cloud calls as the line `sk list` shows: what the agent did, and the command that puts it back."""
    vc = _verb_counts(cv for _, cv in run)
    hosts = sorted({cv["host"] for _, cv in run})
    if len(run) == 1:
        cv = run[0][1]
        what = "an agent %s something on %s%s" % (cv["verb"], cv["host"], (": " + cv["path"]) if cv["path"] else "")
    else:
        what = "an agent %s on %s" % (", ".join("%s %d thing%s" % (v, k, "" if k == 1 else "s") for v, k in sorted(vc.items())), ", ".join(hosts))
    nokept = sum(1 for r, cv in run if cv["verb"] != "made" and not r.get("kept"))
    tail = "put back" if undone else "sudo sk undo %d puts back%s" % (
        run[0][0]["n"], " (no copy could be kept for %d of them)" % nokept if nokept else "")
    if not undone and all(cv["verb"] == "made" for _, cv in run):
        tail = "sudo sk undo %d removes what it made" % run[0][0]["n"]
    return "%s; %s" % (what, tail)


def _public(g):
    return {k: v for k, v in g.items() if not k.startswith("_")}


class GuardedPlatform:
    """The engine's platform as an undo for a non-root caller sees it. The service runs as root and the caller
    can put a symbolic link anywhere in its own home, before or during the undo. So every step inside that
    home is made through folders opened one level at a time from the home folder down, never following a
    link (O_NOFOLLOW), and the step itself names only the last part, relative to the folder it holds
    (openat, linkat, renameat, unlinkat, mkdirat). A link put in the way makes that step fail; root never
    reads or writes through it, and swapping a folder after it was opened changes nothing, because the
    step goes on in the folder that was opened. Paths outside the home (the root-only store) pass through.
    If this Python cannot do *at calls, the undo is refused (fail closed).
    Kept content is put into the home only when it is the person's own: a store link is the original file (same
    inode, so the same owner) and a copy in the store carries the owner of the file it was copied from
    (Platform.copy_into, _same_owner), so a file the person merely hard-linked into the home (a system file,
    another person's file) is refused, not handed to them.
    admin=True is root's own go-back (_AdminPlatform): the same walk without links, but any person's file may be
    put back; a file is only written into in place when it belongs to the owner of the kept version, and a file
    made gets that owner."""
    DIRF = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)

    def __init__(self, p, home, admin=False):
        self._p = p
        self._home = os.path.normpath(home)
        self._admin = admin
        self._ours = None

    def __getattr__(self, name):
        return getattr(self._p, name)

    def set_ours(self, fn):
        """fn(path, fstat) -> True when a second link on that file is ScriptKitty's own pointer (Engine.link_is_ours)."""
        self._ours = fn

    def _mine(self, path):
        return not isinstance(path, StorePath) and inside_home(self._home, os.path.abspath(path))

    def _folder_words(self):
        """'your own folder' for the person; for an administrator's go-back, whose folder it is."""
        if not self._admin:
            return "your own folder"
        try:
            return "%s's folder" % pwd.getpwuid(os.stat(self._home).st_uid).pw_name
        except (OSError, KeyError):
            return "the folder %s" % self._home

    def _blocked(self, e):
        if isinstance(e, NotImplementedError) or getattr(e, "errno", None) in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            return PermissionError("a link was put in the way inside %s, so ScriptKitty did not "
                                   "write there" % self._folder_words())
        return e

    def _dir(self, d, make=False, mode=0o755, base=None, owners=None):
        """An open fd of folder d (inside the home), reached without following any link. base: the same walk
        from a snapshot's copy of the home instead (never made). owners: a list that gets the uid of the home and
        of each folder walked into, in order."""
        rel = os.path.relpath(os.path.abspath(d), self._home)
        parts = [] if rel == "." else rel.split(os.sep)
        if any(x in ("", ".", "..") for x in parts):
            raise PermissionError("that place is not inside %s" % self._folder_words())
        try:
            fd = os.open(self._home if base is None else base, self.DIRF)
        except OSError as e:
            raise self._blocked(e)
        try:
            if owners is not None:
                owners.append(os.fstat(fd).st_uid)
            for part in parts:
                try:
                    nfd = os.open(part, self.DIRF, dir_fd=fd)
                except FileNotFoundError:
                    if not make:
                        raise
                    made = True
                    try:
                        os.mkdir(part, mode, dir_fd=fd)
                    except FileExistsError:
                        made = False
                    nfd = os.open(part, self.DIRF, dir_fd=fd)
                    if made:                                   # the folder's owner's, not root's
                        pst = os.fstat(fd)
                        with contextlib.suppress(OSError):
                            os.fchown(nfd, pst.st_uid, pst.st_gid)
                os.close(fd)
                fd = nfd
                if owners is not None:
                    owners.append(os.fstat(fd).st_uid)
            return fd
        except (OSError, NotImplementedError) as e:
            os.close(fd)
            raise self._blocked(e)

    def _at(self, path, make=False):
        """(folder fd or None, name) for a path: a held folder and the last part when it is in the home. A place in
        the held store is (a copy of the held folder's fd, the part relative to it)."""
        if isinstance(path, StorePath):
            return os.dup(path.store.use()), path.rel
        if not self._mine(path):
            return None, path
        ap = os.path.abspath(path)
        if os.path.normpath(ap) == self._home:
            raise PermissionError("ScriptKitty does not replace your home folder itself")
        return self._dir(os.path.dirname(ap), make), os.path.basename(ap)

    @staticmethod
    def _close(*fds):
        for fd in fds:
            if fd is not None:
                os.close(fd)

    def _open(self, path, flags, mode=0o600):
        fd, name = self._at(path)
        try:
            # O_NONBLOCK: the person can swap a fifo in at the name during their go-back, and an open that waits for
            # its other end holds the one go-back lock, so every other person's undo was refused (hosted Mac 6 Dec)
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), mode, dir_fd=fd)
        except (OSError, NotImplementedError) as e:
            raise self._blocked(e)
        finally:
            self._close(fd)

    def link(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.link(src, dst)
        if self._mine(dst) and not self._mine(src):
            if self._admin:
                self._kept_belongs_here(src, dst)     # root: only into the place of the owner of that file
            else:
                self._kept_theirs(src)      # the kept file itself comes back into the home: it must be theirs
        sfd = dfd = None
        try:
            sfd, sname = self._at(src)
            dfd, dname = self._at(dst)
            os.link(sname, dname, src_dir_fd=sfd, dst_dir_fd=dfd, follow_symlinks=False)
        except NotImplementedError as e:
            raise self._blocked(e)
        finally:
            self._close(sfd, dfd)

    def clone_out(self, src, dst):
        """A kept file (src, in root's store) comes back into the home as a NEW file at dst (Platform.clone_out), only
        when it may come back there (as link() asks), made in the folder opened without following a link."""
        if not self._mine(dst):
            return self._p.clone_out(src, dst)
        if self._mine(src):
            raise PermissionError("ScriptKitty puts back only a kept version from its own store")
        if self._admin:
            self._kept_belongs_here(src, dst)     # root: only into the place of the owner of that file
        else:
            self._kept_theirs(src)               # the kept file comes back into the home: it must be theirs
        dfd, dname = self._at(dst)
        try:
            return self._p.clone_out(src, _AtPath(dfd, dname, dst))
        except NotImplementedError as e:
            raise self._blocked(e)
        finally:
            self._close(dfd)

    def replace(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.replace(src, dst)
        sfd = dfd = None
        try:
            sfd, sname = self._at(src)
            dfd, dname = self._at(dst)
            os.replace(sname, dname, src_dir_fd=sfd, dst_dir_fd=dfd)
        except NotImplementedError as e:
            raise self._blocked(e)
        finally:
            self._close(sfd, dfd)

    def unlink(self, path):
        if not self._mine(path):
            return self._p.unlink(path)
        fd, name = self._at(path)
        try:
            os.unlink(name, dir_fd=fd)
        except NotImplementedError as e:
            raise self._blocked(e)
        finally:
            self._close(fd)

    def makedirs(self, path, mode=0o700):
        if not self._mine(path):
            return self._p.makedirs(path, mode)
        self._close(self._dir(path, make=True, mode=mode))

    def _owner(self):
        st = os.stat(self._home)
        return st.st_uid, st.st_gid

    def _theirs(self, fd, what):
        """A file in the home that is not the person's own may be a hard link to a system file (macOS lets anyone
        link a file they can see): root does not write it in place or read it for them."""
        u = os.fstat(fd).st_uid
        if u != self._owner()[0]:
            raise NotYours("%s is not your own file (it may be a link to a system file), so ScriptKitty did "
                           "not touch it; an administrator can put it back with sudo sk undo" % what,
                           root_owned=u in (0, getattr(self._p, "ROOT_UID", 0)))

    def _theirs_here(self, fd, what):
        """_theirs for a file in the home itself (not the kept version): its owner is never an 'old copy'."""
        try:
            self._theirs(fd, what)
        except NotYours as e:
            e.root_owned = False
            raise

    def _place_owner(self, dst):
        """Whose folder dst is in, as root's go-back sees it: when the watched root is root's own (/Users), the folder
        just below it (the person's home); else the watched root itself."""
        owners = []
        self._close(self._dir(os.path.dirname(os.path.abspath(dst)), owners=owners))
        rootish = (0, getattr(self._p, "ROOT_UID", 0))
        return owners[1] if owners[0] in rootish and len(owners) > 1 else owners[0]

    def _kept_belongs_here(self, src, dst):
        """root puts a kept LINK (the same inode as the old file, whoever owns it) back only into a place owned by
        the owner of that inode, the person whose home it is; else it refuses and says whose file it is."""
        fd = _osopen(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            fo = os.fstat(fd).st_uid
        finally:
            os.close(fd)
        po = self._place_owner(dst)
        if fo != po:
            raise PermissionError("the kept old version of that file belongs to %s, but this place is in %s's folder, "
                                  "so ScriptKitty did not put it back here; nothing was changed. If it is right, put it "
                                  "back by hand" % (whose(fo), whose(po)))

    def _links_allowed(self, path, st):
        """How many names a file may have for ScriptKitty to write into it in place: itself, plus our own pointer."""
        try:
            return 1 + (1 if self._ours is not None and self._ours(path, st) else 0)
        except OSError:
            return 1

    def _kept_theirs(self, path):
        """A kept file in root's store (a link to the old file, or a copy that carries its owner) may only come back
        into the home if it is the person's own. The store is root's, so the name cannot be swapped after this."""
        fd = _osopen(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                raise PermissionError("that is not a plain file, so ScriptKitty did not copy it")
            self._theirs(fd, "the kept old version of that file")
        finally:
            os.close(fd)

    @staticmethod
    def _same_as(wf, st):
        """root's go-back: a file is written into in place only when it belongs to the owner of the kept version."""
        if os.fstat(wf).st_uid != st.st_uid:
            raise PermissionError("that file belongs to someone other than the owner of its kept version (it may be "
                                  "a link to a system file), so ScriptKitty did not write into it; put it back by "
                                  "hand if that is right")

    @contextlib.contextmanager
    def open_snapshot(self, snap, vol):
        """A snapshot holds the home as it was, links included, and an absolute link there leads into the live
        disk. So a file of the home is read from the snapshot's copy of the home down, never following a link."""
        with self._p.open_snapshot(snap, vol) as r:
            yield _GuardedSnap(self, r)

    def _copy_fds(self, src, dst, create):
        """src's bytes into dst; each opened without following a link when it is in the home."""
        rf = self._open(src, os.O_RDONLY) if self._mine(src) else _osopen(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            st = os.fstat(rf)
            if not _stat.S_ISREG(st.st_mode):
                raise PermissionError("that is not a plain file, so ScriptKitty did not copy it")
            if not self._admin:                  # the person's own file, and the person's own kept version
                if self._mine(src):
                    self._theirs_here(rf, "that file")
                else:
                    self._theirs(rf, "the kept old version of that file")
            beside = bfd = None
            if create:
                if self._mine(dst):
                    dfd, dname = self._at(dst, make=True)
                    try:
                        try:
                            os.unlink(dname, dir_fd=dfd)         # a name left in the way (a link goes, not its target)
                        except FileNotFoundError:
                            pass
                        wf = os.open(dname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                                     (_stat.S_IMODE(st.st_mode) & 0o777) or 0o600, dir_fd=dfd)
                    except (OSError, NotImplementedError) as e:
                        raise self._blocked(e)
                    finally:
                        self._close(dfd)
                    with contextlib.suppress(OSError):       # the person's file, not root's, in the person's home
                        os.fchown(wf, *((st.st_uid, st.st_gid) if self._admin else self._owner()))
                else:
                    if _dirpath(dst):
                        self._p.makedirs(_dirpath(dst))
                    wf = _osopen(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
                    _same_owner(wf, st)                       # a copy in the store keeps its file's owner
            else:
                if self._mine(dst):
                    beside = self._open_target(dst, st)
                    wf = beside[0]
                    bfd = beside[1][0] if beside[1] else None
                else:
                    wf = _osopen(dst, os.O_WRONLY)
                    if not _stat.S_ISREG(os.fstat(wf).st_mode):
                        os.close(wf)
                        raise PermissionError("that is not a plain file, so ScriptKitty did not write it")
            try:
                os.ftruncate(wf, 0)
                while True:
                    buf = os.read(rf, 1 << 20)
                    if not buf:
                        break
                    view = memoryview(buf)
                    while view:
                        view = view[os.write(wf, view):]
                if create:
                    try:
                        os.utime(wf, ns=(st.st_atime_ns, st.st_mtime_ns))
                    except (OSError, NotImplementedError):
                        pass
                os.fsync(wf)
                if beside is not None and beside[1] is not None:    # written beside: now over the old name
                    dfd, tname, dname = beside[1]
                    os.rename(tname, dname, src_dir_fd=dfd, dst_dir_fd=dfd)
                    beside = (beside[0], None)
            except BaseException:
                if beside is not None and beside[1] is not None:
                    dfd, tname, dname = beside[1]
                    with contextlib.suppress(OSError):
                        os.unlink(tname, dir_fd=dfd)
                raise
            finally:
                os.close(wf)
                if bfd is not None:
                    os.close(bfd)
        finally:
            os.close(rf)

    def _open_target(self, dst, st):
        """(fd to write, None) to write dst in place, or (fd of a new file beside it, (folder fd, temp name, name))
        when it must be replaced instead. In place only when dst is a plain file, owned by whoever may have it (the
        person for their own undo; the owner of the kept version for root's), and has no name other than its own
        and our pointer: a hard link elsewhere is never written through, the new file is renamed over the name and
        the other name keeps what it had. Everything is read from the opened file (fstat), not from the path."""
        nf = getattr(os, "O_NOFOLLOW", 0)
        fd, name = self._at(dst)
        try:
            try:
                wf = os.open(name, os.O_WRONLY | nf | getattr(os, "O_NONBLOCK", 0), dir_fd=fd)   # a fifo: see _open
            except (OSError, NotImplementedError) as e:
                if getattr(e, "errno", None) == errno.ENXIO:       # a fifo nobody reads
                    raise PermissionError("that is not a plain file, so ScriptKitty did not write it")
                raise self._blocked(e)
            try:
                tst = os.fstat(wf)
                if not _stat.S_ISREG(tst.st_mode):
                    raise PermissionError("that is not a plain file, so ScriptKitty did not write it")
                owner = (tst.st_uid, tst.st_gid)
                if self._admin and tst.st_uid != st.st_uid:
                    # The name now holds someone else's file (on a real Mac, run 2: a person hard-linked root's
                    # file over their own name). Never written into; when the folder is the kept version owner's,
                    # the old version comes back as a NEW file of that owner, beside it and renamed over the name,
                    # and the other file keeps what it had. Any other folder: refused, as before.
                    if self._place_owner(dst) != st.st_uid:
                        self._same_as(wf, st)
                    owner = (st.st_uid, st.st_gid)
                elif self._admin:
                    self._same_as(wf, st)
                else:
                    self._theirs_here(wf, "that file")
                if tst.st_uid == owner[0] and tst.st_nlink <= self._links_allowed(dst, tst):
                    return wf, None
            except BaseException:
                os.close(wf)
                raise
            os.close(wf)
            tname = ".%s.sk-%d" % (name, os.getpid())
            try:
                nfd = os.open(tname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nf, 0o600, dir_fd=fd)
            except (OSError, NotImplementedError) as e:
                raise self._blocked(e)
            try:
                with contextlib.suppress(OSError):
                    os.fchown(nfd, *owner)
                os.fchmod(nfd, _stat.S_IMODE(tst.st_mode) if owner[0] == tst.st_uid else (_stat.S_IMODE(st.st_mode) or 0o600))
            except BaseException:
                os.close(nfd)
                with contextlib.suppress(OSError):
                    os.unlink(tname, dir_fd=fd)
                raise
            return nfd, (os.dup(fd), tname, name)
        finally:
            self._close(fd)

    def digest(self, path, limit=VERIFY_HASH_MAX):
        """As Platform.digest; for a person's own go-back or preview, a file that is not theirs (a hard link they made
        to another person's or root's file, at a place in their home or as the kept version of one) is not hashed: no
        SHA-256, so neither the preview's "already as it was" nor a sha256 it shows can tell them what such a file
        holds (hosted Mac 6 Dec, mac-shared A9: right and wrong guesses of the owner's secret answered differently)."""
        if not self._mine(path):
            if self._admin or not isinstance(path, StorePath):
                return self._p.digest(path, limit)
            try:
                fd = _osopen(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            except (FileNotFoundError, NotADirectoryError):
                return None
        else:
            try:
                fd = self._open(path, os.O_RDONLY)
            except (FileNotFoundError, NotADirectoryError):
                return None
        if not self._admin:
            try:
                if os.fstat(fd).st_uid != self._owner()[0]:
                    limit = -1                       # _digest_fd: no SHA-256 for a file above the limit
            except OSError:
                os.close(fd)
                raise
        return _digest_fd(fd, limit)

    def copy_into(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.copy_into(src, dst)
        self._copy_fds(src, dst, create=True)

    def set_settings(self, path, ws):
        """A line's kept permissions, owner and group, given to the file at path (23 Nov), opened through the
        held folders without following a link.  Never through a file with a name other than its own and our pointer
        (the other name would change too).  A person's own undo: only on their own file, never giving it to another
        owner, and a group only one they are in; anything else is said with `sudo sk undo`.  root's go-back: an owner is
        given back only when it is the person whose folder the file is in."""
        if not self._mine(path):
            return self._p.set_settings(path, ws)
        fd = self._open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            st = os.fstat(fd)
            _settings_checks(st, ws)
            if st.st_nlink > self._links_allowed(path, st):
                raise PermissionError("that file has another name somewhere else, which its settings would change too, "
                                      "so ScriptKitty did not change them; put them back by hand if that is right")
            if self._admin:
                if ws["uid"] != st.st_uid and ws["uid"] != self._place_owner(path):
                    raise PermissionError("its owner then was %s, who is not the person whose folder it is in, so "
                                          "ScriptKitty did not give it to them; put it back by hand if that is right"
                                          % whose(ws["uid"]))
            else:
                self._theirs_here(fd, "that file")
                if ws["uid"] != st.st_uid:
                    raise NotYours("its owner then was %s, and only an administrator can give a file to someone: "
                                   "sudo sk undo" % whose(ws["uid"]))
                if ws["gid"] != st.st_gid and not _in_group(st.st_uid, ws["gid"]):
                    raise NotYours("its group then was one you are not in, and only an administrator can give a file "
                                   "that group: sudo sk undo")
            _apply_settings(fd, st, ws)
        except NotImplementedError as e:
            raise self._blocked(e)
        finally:
            os.close(fd)

    def write_in_place(self, src, dst):
        """Put src's bytes into dst keeping dst's inode; make dst if it is missing (as the plain platform does)."""
        if not (self._mine(src) or self._mine(dst)):
            return self._p.write_in_place(src, dst)
        fd, name = self._at(dst)
        try:
            os.stat(name, dir_fd=fd, follow_symlinks=False)
            exists = True
        except FileNotFoundError:
            exists = False
        except (OSError, NotImplementedError) as e:
            self._close(fd)
            raise self._blocked(e)
        self._close(fd)
        self._copy_fds(src, dst, create=not exists)


class _GuardedSnap:
    """A snapshot reader for an undo asked by a non-root person (see GuardedPlatform.open_snapshot)."""

    def __init__(self, g, r):
        self.g, self.r = g, r

    def copy_out(self, path, dest):
        g = self.g
        if not g._mine(path):
            return self.r.copy_out(path, dest)
        src_of = getattr(self.r, "src_of", None)
        ap = os.path.abspath(path)
        if src_of is None or os.path.normpath(ap) == g._home:
            raise PermissionError("ScriptKitty cannot read that snapshot without following links, so it did not")
        nf = getattr(os, "O_NOFOLLOW", 0)
        fd = g._dir(os.path.dirname(ap), base=src_of(g._home))
        try:
            try:
                rf = os.open(os.path.basename(ap), os.O_RDONLY | nf | getattr(os, "O_NONBLOCK", 0), dir_fd=fd)
            except FileNotFoundError:
                raise FileNotFoundError("the file is not in that snapshot") from None
            except (OSError, NotImplementedError) as e:
                raise g._blocked(e)
        finally:
            g._close(fd)
        try:
            st = os.fstat(rf)
            if not _stat.S_ISREG(st.st_mode):
                raise FileNotFoundError("the file is not in that snapshot")
            if not g._admin:
                g._theirs(rf, "that file in the snapshot")
            wf = _osopen(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | nf, 0o600)     # root's own store
            try:
                _copy_fd(rf, wf)
                _same_owner(wf, st)               # the temporary copy keeps the snapshot file's owner
                os.fsync(wf)
            finally:
                os.close(wf)
        finally:
            os.close(rf)


class _AdminPlatform:
    """The engine's platform for root's own go-back (sudo mac.py back/undo, or the window asked by root). A person
    can put a symbolic link in their own home (a folder turned into a link to /Library/LaunchDaemons, a file turned
    into a link to /etc/sudoers); root writing there by plain path would follow it. So every step on a watched path
    goes through GuardedPlatform(admin=True) anchored at the watched root that holds it (a path outside every
    watched root: anchored at /): folders opened one level at a time without following a link, the step named
    relative to the held folder, a final link never followed. Paths in a store (/.scriptkitty/, root's own and
    checked by Engine.store_why) pass through."""

    def __init__(self, p, roots):
        self._p = p
        self._roots = sorted({os.path.normpath(os.path.abspath(r)) for r in roots}, key=len, reverse=True)
        self._g = {}
        self._ours = None

    def set_ours(self, fn):
        self._ours = fn
        for g in self._g.values():
            g.set_ours(fn)

    def __getattr__(self, name):
        return getattr(self._p, name)

    def _for(self, *paths):
        for path in paths:
            ap = os.path.normpath(os.path.abspath(path))
            a = next((r for r in self._roots if inside_home(r, ap)), None)
            if a is None:
                if "/.scriptkitty/" in ap + "/":
                    continue
                a = "/"
            if a not in self._g:
                self._g[a] = GuardedPlatform(self._p, a, admin=True)
                self._g[a].set_ours(self._ours)
            return self._g[a]
        return self._p

    def link(self, src, dst):
        return self._for(dst, src).link(src, dst)

    def clone_out(self, src, dst):
        return self._for(dst, src).clone_out(src, dst)

    def replace(self, src, dst):
        return self._for(dst, src).replace(src, dst)

    def unlink(self, path):
        return self._for(path).unlink(path)

    def makedirs(self, path, mode=0o700):
        return self._for(path).makedirs(path, mode)

    def copy_into(self, src, dst):
        return self._for(dst, src).copy_into(src, dst)

    def digest(self, path, limit=VERIFY_HASH_MAX):
        return self._for(path).digest(path, limit)

    def write_in_place(self, src, dst):
        return self._for(dst, src).write_in_place(src, dst)

    def set_settings(self, path, ws):
        return self._for(path).set_settings(path, ws)

    def adopt_old_copy(self, src, dst):
        """An owner-less copy in root's store (src) is given to the owner of the place dst goes back into."""
        g = self._for(dst)
        uid = g._place_owner(dst) if isinstance(g, GuardedPlatform) else 0
        fd = _osopen(src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            if _stat.S_ISREG(os.fstat(fd).st_mode):
                with contextlib.suppress(OSError):
                    os.fchown(fd, uid, -1)
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def open_snapshot(self, snap, vol):
        with self._p.open_snapshot(snap, vol) as r:
            yield _AdminSnap(self, r)


class _AdminSnap:
    def __init__(self, a, r):
        self.a, self.r = a, r

    def copy_out(self, path, dest):
        g = self.a._for(path)
        if isinstance(g, GuardedPlatform):
            return _GuardedSnap(g, self.r).copy_out(path, dest)
        return self.r.copy_out(path, dest)


def _refuse(say, denied=False):
    a = {"ok": False, "say": say}
    if denied:
        a["denied"] = True
    return a


class Control:
    def __init__(self, eng, state, home_of=None, lag=None):
        self.eng = eng
        self.state = state
        self.lag = lag              # the service's queue (Lag); None in a check's own engine with no queue
        self.home_of = home_of or (lambda uid: pwd.getpwuid(uid).pw_dir)
        self.tail = DiaryTail(eng.diary.path, eng.keep, eng.p.now)
        # A6 (6 Dec): one go-back at a time per person, not per Mac. The uids whose undo or go-back is running, under
        # undo_lock: a person's is refused only while their own or root's runs; root's while anyone's runs.
        self.undo_lock = threading.Lock()
        self.undo_uids = set()
        self.live = 0
        self.live_lock = threading.Lock()

    def _undo_begin(self, uid):
        """True and uid marked running, or False: this person's own, or root's, undo is running (root: anyone's)."""
        with self.undo_lock:
            if uid in self.undo_uids or 0 in self.undo_uids or (uid == 0 and self.undo_uids):
                return False
            self.undo_uids.add(uid)
            return True

    def _undo_end(self, uid):
        with self.undo_lock:
            self.undo_uids.discard(uid)

    # --- who may see what
    def scope(self, uid):
        """(visible predicate, home or None for root), or None when this uid may not ask at all."""
        if not isinstance(uid, int) or isinstance(uid, bool):
            return None
        if uid == 0:
            return (lambda r: True), None
        try:
            home = os.path.normpath(self.home_of(uid) or "")
        except (KeyError, OSError, TypeError):
            return None
        if not home.startswith("/") or home == "/":
            return None
        return (lambda r: all(inside_home(home, p) for p in rec_paths(r))), home

    def _view(self, sc):
        recs = self.tail.records()
        undone = set()
        for r in recs:
            if r.get("op") == "undone" and isinstance(r.get("of"), list):
                undone.update(x for x in r["of"] if isinstance(x, int))
            elif r.get("op") == "note" and isinstance(r.get("undid_cloud"), int):
                undone.add(r["undid_cloud"])        # a cloud call that was put back
        return recs, undone

    # --- the answers
    def status(self, sc):
        vis, home = sc
        e, ss = self.eng, self.state
        now = e.p.now()
        recs, _ = self._view(sc)
        data = [r for r in recs if r.get("op") in DATA_OPS and effects(r) and vis(r)]
        st = {"ok": True, "watching": ss.watching, "scanning": ss.scanning, "version": VERSION,
              "dry_back": True,    # `back` with `dry` plans the go-back and writes nothing (row 13)
              "keep_hours": e.keep / 3600.0, "held": [],
              "oldest": max(data[0]["t"], now - e.keep) if data else None}
        if ss.since:
            st["since"] = ss.since
        if home is None:
            st["protected"] = list(e.roots)
        else:
            st["protected"] = [home] if any(inside_home(os.path.normpath(r), home) for r in e.roots) else []
        denied = sorted(tuple(e.denied))
        mine = [d for d in denied if home is None or inside_home(home, d)]
        st["not_kept"] = [{"path": d, "kind": "volume",
                           "why": "ScriptKitty is not allowed to read it (it needs Full Disk Access)"}
                          for d in mine[:20]]
        if len(mine) > 20:
            st["not_kept_hidden"] = len(mine) - 20
        if home is not None and len(denied) > len(mine):
            st["not_kept_hidden"] = st.get("not_kept_hidden", 0) + len(denied) - len(mine)
        miss = []
        for r in reversed(data):
            for path, fx, kept in effects(r):
                if fx in ("gone", "edited", "replaced") and kept.get("kind") == "none":
                    miss.append({"t": r["t"], "path": path, "why": kept.get("why") or "nothing was kept"})
            if len(miss) >= 20:
                break
        if miss:
            st["unprotected"] = miss[:20]
        for disk, say in e.uncovered_disks():       # a disk that keeps nothing: said plainly, per disk
            st["not_kept"].append({"path": disk, "kind": "disk", "why": say})
        main = e.main_disk_words()
        if main:
            st["not_kept"].insert(0, {"path": "This Mac", "kind": "disk", "why": main})
        ns = snapshots_failing(recs, len(e.shelf))
        if ns:
            st["no_snapshots"] = ns
        if home is not None:
            old = sum(1 for r in data for _, fx, k in effects(r)
                      if k.get("kind") == "copy" and "owner" not in k and fx in ("edited", "replaced", "gone"))
            if old:
                st["admin_only"] = {"count": old, "say": old_copies_say(old)}
        return st

    def listing(self, sc, req, uid=None):
        vis, home = sc
        try:
            limit = 30 if req.get("limit") is None else int(req["limit"])
            since = 0 if req.get("since") is None else float(req["since"])
        except (TypeError, ValueError):
            return _refuse("The limit or the time in that request is not a number.")
        limit = max(1, min(limit, 5000))
        allg = bool(req.get("all"))
        recs, undone = self._view(sc)
        out = []
        for g in groups_newest_first(recs, vis, undone, uid):
            if g["t1"] < since:
                break
            if not allg and (not g["destructive"] or g["by_sk"]):
                continue
            pg = _public(g)
            if home is None:
                pg.pop("admin_only", None)      # root can put every kept copy back
            out.append(pg)
            if len(out) >= limit:
                break
        out.reverse()
        return {"ok": True, "groups": out}

    def undo(self, uid, sc, req):
        vis, home = sc
        if not self.state.watching:
            return _refuse("ScriptKitty is still taking its first look at your files. Try again in a minute.")
        recs, undone = self._view(sc)
        target = None
        if req.get("last"):
            for g in groups_newest_first(recs, vis, undone, uid):
                if g["destructive"] and not g["by_sk"] and not g["undone"] and not g.get("_cloud"):
                    target = g
                    break
        else:
            gid = req.get("id")
            if not isinstance(gid, int) or isinstance(gid, bool):
                return _refuse("Which change? An undo needs the number of one.")
            for g in groups_newest_first(recs, vis, undone, uid):
                if g["id"] == gid:
                    target = g
                    break
                if g["id"] < gid:
                    break
        if target is None:
            return _refuse("There is no change like that of yours to undo. It may be too old, or not yours.")
        if target["undone"]:
            return _refuse("That change was already undone.")
        if target.get("_cloud"):
            if target["cloud_who"] == "unknown":
                return _refuse("No one is on record for this cloud change, so only an administrator can put it back: "
                               "open Terminal and run: sudo sk undo %d" % target["id"])
            if target["cloud_who"] == "other":
                return _refuse("Another person on this Mac made this change; it can be undone from their window.")
        if not self._undo_begin(uid):
            return _refuse("Another undo is still running. Try again when it has finished.")
        try:
            if target.get("_cloud"):
                return self._cloud_undo(recs, target)
            return self._do_undo(uid, home, target)
        finally:
            self._undo_end(uid)

    def _cloud_undo(self, recs, target):
        """The window puts a burst of cloud calls back, by the same path `sudo sk undo N` takes (cloud_put_back, newest
        call first). Who may was decided by the caller (the owner on every call is the asker, or the asker is root).
        Reply: ENGINE-API.md 3.5 plus the cloud fields (cloud, cloud_partly, cloud_removed) as cloud.undo fills them."""
        t0 = time.time()
        ids = set(target["_cns"])
        todo = cloud_pick(recs, lambda x: x["n"] in ids)
        if not todo:
            return {"ok": True, "nothing": True, "not_restored": [], "steps": []}
        rep, _ = cloud_put_back(self.eng, todo)
        r = {"ok": not rep["not_restored"], "not_restored": rep["not_restored"], "steps": rep["steps"],
             "seconds": round(time.time() - t0, 1)}
        for key in ("cloud", "cloud_partly", "cloud_removed", "left"):
            if rep.get(key):
                r[key] = rep[key]
        if r["ok"] and not r.get("cloud_partly") and not r.get("left"):
            r["steps"] = []         # all of it came back: the cloud engine's "put back by ..." lines are not news
        return r

    def _dry_back(self, home, ns, library, spec, T=None, mark=None):
        """The window's go-back preview (row 13): _do_undo's selection and back_core's plan, nothing written."""
        e = self.eng
        p = e.p if home is None else GuardedPlatform(e.p, home)
        ueng = Engine(p, e.state_dir, e.roots, e.keep)
        nset = set(ns)
        todo, by_path = collect(ueng.diary.read(), lambda r: r["n"] in nset)
        if home is not None:
            todo = {k: v for k, v in todo.items() if inside_home(home, k)}
        lib = []
        if not library:
            todo, lib = set_library_apart(todo)
        try:
            rows, left, failed = dry_core(ueng, todo, by_path)
            try:
                lost, counted, notes, broken = name_losses(ueng, todo, by_path, T, mark, [a for a, _ in failed] + list(left),
                                                           dry=True, library=library)
            except Exception as ex:
                lost, counted, broken = [], {}, True
                notes = ["NOT CHECKED: whether files ScriptKitty has no change written down for would be lost could not "
                         "be looked at (%s)" % (getattr(ex, "strerror", None) or ex)]
            failed = failed + lost
        except Exception as ex:
            log("go-back preview failed:", repr(ex))
            return _refuse("The go-back could not be tried just now: " + (getattr(ex, "strerror", None) or str(ex)))
        finally:
            ueng.close_stores()
        reply = {"ok": not broken, "dry": True, "plan": rows, "not_restored": _nr_rows(failed, counted), "unplanned": []}
        if notes:
            reply["steps"] = list(notes)
        if left:
            reply["left"] = [{"kind": "made", "count": len(left), "names": left[:5],
                              "say": made_after_words(len(left))}]
        if lib:
            reply.setdefault("left", []).append({
                "kind": "library", "count": len(lib), "names": lib[:5],
                "say": library_words(lib, spec) if spec else
                "%d of macOS's and apps' own files (in ~/Library or a Photos library) changed after that time too; left as %s." % (
                    len(lib), "it is" if len(lib) == 1 else "they are")})
        if not todo and not lib and not failed and not broken:
            reply["nothing"] = True
        return reply

    def _do_undo(self, uid, home, g):
        e = self.eng
        t0 = time.time()
        p = e.p if home is None else GuardedPlatform(e.p, home)
        ueng = Engine(p, e.state_dir, e.roots, e.keep)
        if self.lag is not None:        # the go-back's own bookmark waits for the service too (gate nl6 risk 0)
            ueng.mark_wait, ueng.mark_sleep = self.lag.wait, e.mark_sleep
        ns = set(g["_ns"])
        recs = ueng.diary.read()
        todo, by_path = collect(recs, lambda r: r["n"] in ns)
        if home is not None:       # belt and braces: the list already showed only these
            todo = {k: v for k, v in todo.items() if inside_home(home, k)}
        lib = []
        if g.get("_library") is False:     # a go-back, not asked to include ~/Library
            todo, lib = set_library_apart(todo)
        res = {}
        out = io.StringIO()
        try:
            back_core(ueng, todo, by_path, out, res, g.get("_T"), g.get("_mark"), g.get("_library") is not False)
        except Exception as ex:   # a failing undo must answer, never end the thread silently
            log("undo failed:", repr(ex))
            return _refuse("That did not work: " + (getattr(ex, "strerror", None) or str(ex)))
        finally:
            ueng.close_stores()
        done, left, failed, notback, mk = res["done"], res["left"], res["failed"], res["notback"], res["mark"]
        if not failed:
            ueng.diary.append(ueng.p.now(), op="undone", of=sorted(ns), uid=uid)
        # The bookmark taken just before the put-back goes in `before` (the key the Linux engine sends; ui/words.py report), and
        # the window offers it as its own "Take it back" button. Real Mac run 27: as a step ("To take this back:
        # sudo sk back mN") it made every go-back and undo in the room end with "There is more I can't show here".
        steps = []
        for path in notback:
            steps.append("How %s is now could not be kept, so this cannot be taken back for it." % path)
        held = res.get("held") or []
        steps += list(res.get("notes") or [])
        reply = {"ok": not failed and not res.get("broken"), "restored": len(done) - len(held),
                 "seconds": round(time.time() - t0, 1), "not_restored": _nr_rows(failed, res.get("counted")), "steps": steps}
        if held:
            reply["held"] = len(held)      # already held the bytes they were put back with (ENGINE-API.md `held`)
        if isinstance(mk, int) and not isinstance(mk, bool) and mk > 0:
            reply["before"] = mk
        if res.get("made_as"):     # row m6: each file put back from its kept link, made as a clone or as a full copy
            reply["made_as"] = [{"path": a, "as": b} for a, b in sorted(res["made_as"].items())][:500]
        if left:
            reply["left"] = [{"kind": "made", "count": len(left), "names": left[:5],
                              "say": made_after_words(len(left))}]
        if lib:
            spec = g.get("_spec")
            reply.setdefault("left", []).append({
                "kind": "library", "count": len(lib), "names": lib[:5],
                "say": library_words(lib, spec) if spec else
                "%d of macOS's and apps' own files (in ~/Library or a Photos library) changed after that time too; left as %s." % (
                    len(lib), "it is" if len(lib) == 1 else "they are")})
        if not todo and not lib and not failed and not res.get("broken"):
            reply["nothing"] = True
        return reply

    def handle(self, req, uid):
        sc = self.scope(uid)
        if sc is None:
            return _refuse("ScriptKitty could not tell who is asking, so it said no.", denied=True)
        if not isinstance(req, dict) or not isinstance(req.get("cmd"), str):
            return _refuse("That request was not one ScriptKitty understands.")
        cmd = req["cmd"]
        if cmd == "status":
            return self.status(sc)
        if cmd == "list":
            return self.listing(sc, req, uid)
        if cmd == "undo":
            return self.undo(uid, sc, req)
        if cmd == "show":
            return self.show(sc, req)
        if cmd == "held":       # nothing is ever held on a Mac: FSEvents reports after the fact
            return {"ok": True, "held": []}
        if cmd == "mark":
            return self.mark()
        if cmd == "back":
            return self.back(uid, sc, req)
        if cmd == "caught":
            return self.caught(uid, req)
        return _refuse("ScriptKitty does not know that request here. On a Mac the window can look at changes, "
                       "undo one, or go back to a time.")

    def show(self, sc, req):
        """The lines of one change the caller may see (ENGINE-API 3.3 keys only)."""
        vis, _ = sc
        gid, limit = req.get("id"), req.get("limit", 200)
        if not isinstance(gid, int) or isinstance(gid, bool) or not isinstance(limit, int) or isinstance(limit, bool):
            return _refuse("Which change? Showing one needs its number.")
        recs, undone = self._view(sc)
        for g in groups_newest_first(recs, vis, undone):
            if g["id"] == gid and g.get("_cloud"):
                by_n = {r["n"]: r for r in recs if isinstance(r.get("n"), int)}
                out = []
                for n in g["_cns"][:max(1, min(limit, 5000))]:
                    c = cloud_view(by_n[n])
                    what = "an agent %s something on %s%s" % (c["verb"], c["host"], (": " + c["path"]) if c["path"] else "")
                    out.append({"n": n, "t": by_n[n]["t"], "op": "adapter", "what": what})
                return {"ok": True, "entries": out}
            if g["id"] == gid:
                ns = set(g["_ns"])
                out = []
                for r in recs:
                    if r["n"] not in ns:
                        continue
                    e = {"n": r["n"], "t": r["t"], "op": r.get("op"), "path": r.get("path")}
                    if r.get("op") == "rename" and r.get("from"):
                        e["path"], e["to"] = r["from"], r.get("path")
                    if isinstance(r.get("size"), int):
                        e["size"] = r["size"]
                    out.append({k: v for k, v in e.items() if v is not None})
                    if len(out) >= max(1, min(limit, 5000)):
                        break
                return {"ok": True, "entries": out}
            if g["id"] < gid:
                break
        return _refuse("There is no change like that of yours to show. It may be too old, or not yours.")

    def caught(self, uid, req):
        """Has the service written down every change it heard before `need` (root's sk asks before a go-back and a
        bookmark, finding M1)?  "lag": False means this service has no queue to ask (a check's own engine)."""
        need = req.get("need")
        if isinstance(need, bool) or not isinstance(need, (int, float)):
            return _refuse("Caught up since when? That needs a time.")
        a = {"ok": True, "watching": self.state.watching, "lag": self.lag is not None, "now": time.time(),
             "down_from": getattr(self.state, "down_from", None)}      # lane clock-names-3: see wait_caught
        if self.lag is not None:
            st, b, n = self.lag.caught(float(need))
            a.update(state=st, behind_from=b, waiting=n if uid == 0 else None)
        else:
            a.update(state="caught", behind_from=None, waiting=0)
        return a

    def mark(self):
        """A bookmark of how things are now: one diary line, no snapshot (the window takes one before going back).
        Taken once the service has written down what it heard up to SETTLE after the press (up to MARK_WAIT), so a file
        saved just before the press, which FSEvents hands over 0.2 s later, does not count as made after it (finding M1;
        gate name-every-loss-6 risk 0, 11-27: the press-time wait alone missed a save 0.1 s before the press).  The wait
        runs in this request's own thread, not the window's: the window's server asks with 60 s from a thread of its
        own (ui/server.py back), so the page stays live, and 1 + MARK_WAIT s stays under that 60.  Still behind after
        MARK_WAIT: the bookmark is taken anyway and the answer says so ("late"), as `sudo sk mark` does."""
        late, clock, sleep = None, self.eng.p.now, self.eng.mark_sleep
        if self.lag is not None:
            need = clock() + SETTLE
            left = need - clock()
            if left > 0:
                sleep(left)
            late = self.lag.wait(need, MARK_WAIT)
        rec = self.eng.diary.append(self.eng.p.now(), op="mark")
        a = {"ok": True, "mark": rec["n"]}
        if late:
            a["late"] = (late_words(late, clock()) + " A file made just before this bookmark that ScriptKitty has not "
                         "written down yet counts as made after it, so a go-back to it leaves that file as it is.")
        return a

    def back(self, uid, sc, req):
        """Every change after a time (or after bookmark mN), put back as it was then. A uid other than root
        goes back only for the changes whose every path is under its own home, like undo."""
        vis, home = sc
        if not self.state.watching:
            return _refuse("ScriptKitty is still taking its first look at your files. Try again in a minute.")
        if self.lag is not None:
            # finding M1: never a go-back over a diary that does not hold yet what the service heard before the press
            need = time.time()
            late = self.lag.wait(need, DRY_WAIT if req.get("dry") is True else BACK_WAIT)
            if late:
                r = _refuse("Nothing was put back. " + behind_words(late[0], late[1], late[2], time.time())
                            + " A go-back now would miss them. Try again in a minute.")
                r["behind"] = round(max(0.0, need - late[1]) if late[1] is not None else 0.0, 1)
                return r
        recs, _ = self._view(sc)
        m, t, only = req.get("mark"), req.get("t"), req.get("only")
        if m is not None:
            if not isinstance(m, int) or isinstance(m, bool):
                return _refuse("Which bookmark? Going back needs the number of one.")
            if not any(r["n"] == m and r.get("op") == "mark" for r in recs):
                return _refuse("There is no bookmark m%d." % m)
            after = lambda r: r["n"] > m
        else:
            if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
                return _refuse("Back to when? Going back needs a time.")
            after = lambda r: r["t"] > t
        if only is not None:
            if not isinstance(only, str) or not only.startswith("/") or "\0" in only or len(only) > 4096:
                return _refuse("That folder is not one ScriptKitty can go back for.")
            only = os.path.normpath(only)
        ns = [r["n"] for r in recs if r.get("op") in DATA_OPS and effects(r) and after(r) and vis(r)
              and (only is None or all(inside_home(only, p) for p in rec_paths(r)))]
        T = t if m is None else next((r["t"] for r in recs if r["n"] == m), None)
        if req.get("dry") is True:
            r = self._dry_back(home, ns, req.get("library") is True, ("m%d" % m) if m is not None else None, T, m)
            if r.get("dry") and T is not None:
                tok = promise_token(T, only, max([x["n"] for x in self.eng.diary.read()] or [0]), r.get("plan") or [],
                                    [x["path"] for x in r.get("not_restored") or []],
                                    [n for x in r.get("left") or [] if x.get("kind") == "made" for n in x.get("names") or []],
                                    who=uid)
                if tok:
                    r["promise"] = tok
            return r
        # only a promise this service signed for this caller's own preview is read (red-team finding 3)
        pv = promise_read(req.get("promise"), who=uid)
        unread = pv is None and req.get("promise") is not None
        pv = pv if promise_ties(pv, T, only) else None
        if not self._undo_begin(uid):
            return _refuse("Another undo is still running. Try again when it has finished.")
        try:
            n_press = max([x["n"] for x in self.eng.diary.read()] or [0])
            r = self._do_undo(uid, home, {"_ns": ns, "_library": req.get("library") is True,
                                          "_spec": ("m%d" % m) if m is not None else None, "_T": T, "_mark": m})
            if pv and isinstance(r, dict):
                d = promise_check(self.eng, pv, [x for x in recs if x["n"] in set(ns)], home, req.get("library") is True,
                                  {x["path"]: x.get("why") for x in r.get("not_restored") or [] if isinstance(x, dict)}, n_press)
                if d:
                    r["differs"] = d
            if unread and isinstance(r, dict):
                r["promise_unchecked"] = PROMISE_UNCHECKED
            return r
        finally:
            self._undo_end(uid)

    # --- the socket
    def _one(self, conn):
        uid, counted = None, False
        try:
            uid = self.eng.p.peer_uid(conn)
            busy = False
            if uid is not None and uid != 0:
                with _CONNS_LOCK:
                    busy = _CONNS.get(uid, 0) >= CONN_PER_UID
                    if not busy:
                        _CONNS[uid] = _CONNS.get(uid, 0) + 1
                        counted = True
            buf, late = b"", False
            if uid is not None and not busy:
                end = time.monotonic() + REQ_SECS
                while b"\n" not in buf and len(buf) <= MAX_REQ:
                    left = end - time.monotonic()
                    if left <= 0:
                        late = True
                        break
                    conn.settimeout(left)
                    try:
                        chunk = conn.recv(4096)
                    except (socket.timeout, TimeoutError):
                        late = True
                        break
                    if not chunk:
                        break
                    buf += chunk
            line = buf.split(b"\n", 1)[0]
            if uid is None:
                ans = _refuse("ScriptKitty could not tell who is asking, so it said no.", denied=True)
            elif busy:
                ans = _refuse("ScriptKitty is already answering as many requests from you as it takes at once (%d). "
                              "Try again when they are done." % CONN_PER_UID)
            elif late:
                ans = _refuse("That request did not arrive whole in time, so ScriptKitty did not read it.")
            elif len(line) > MAX_REQ or (b"\n" not in buf and len(buf) > MAX_REQ):
                ans = _refuse("That request is too big.")
            elif not line.strip():
                ans = _refuse("That request was empty.")
            else:
                try:
                    req = json.loads(line)
                except ValueError:
                    ans = _refuse("That request was not one ScriptKitty understands.")
                else:
                    ans = self.handle(req, uid)
            conn.settimeout(30.0)
            conn.sendall((json.dumps(ans, separators=(",", ":")) + "\n").encode())
            try:     # let the client read the answer before the close can turn into a reset
                conn.shutdown(socket.SHUT_WR)
                conn.settimeout(1.0)
                for _ in range(64):
                    if not conn.recv(65536):
                        break
            except OSError:
                pass
        except Exception as ex:
            log("socket connection failed:", repr(ex))
        finally:
            if counted:
                with _CONNS_LOCK:
                    _CONNS[uid] -= 1
                    if _CONNS[uid] <= 0:
                        del _CONNS[uid]
            with contextlib.suppress(OSError):
                conn.close()
            with self.live_lock:
                self.live -= 1

    def listen(self, path):
        with contextlib.suppress(FileNotFoundError):
            if _stat.S_ISSOCK(os.lstat(path).st_mode):
                os.unlink(path)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(path)
        os.chmod(path, 0o666)
        s.listen(32)
        return s

    def accept_loop(self, srv):
        while True:
            try:
                conn, _ = srv.accept()
            except Exception as ex:      # never end: a full file table or a hiccup passes
                log("socket accept failed:", repr(ex))
                time.sleep(0.5)
                continue
            with self.live_lock:
                if self.live >= 64:
                    conn.close()
                    continue
                self.live += 1
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def start(self, path):
        srv = self.listen(path)
        threading.Thread(target=self.accept_loop, args=(srv,), daemon=True).start()
        return srv


# ---------------------------------------------------------------------------------------------
# CLI and service
# ---------------------------------------------------------------------------------------------
def load_config(state_dir):
    cfg = {"roots": DEFAULT_ROOTS, "keep": "24h"}
    try:
        with open(os.path.join(state_dir, "config.json")) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    t = parse_when(str(cfg["keep"]), 0)
    keep = -t if t is not None and t < 0 else DEFAULT_KEEP
    return cfg["roots"], keep


def fmt_rec(r):
    ts = time.strftime("%H:%M:%S", time.localtime(r["t"]))
    op = r.get("op")
    if op == "mark":
        return "%5d %s mark m%d" % (r["n"], ts, r["n"])
    if op == "adapter" and cloud_view(r) is not None:
        return "%5d %s cloud  %s  [%s]" % (r["n"], ts, r.get("what") or r.get("path") or "",
                                           "kept" if r.get("kept") else "NOT KEPT" if r.get("destructive") else "noted")
    if op in ("snapshot", "start", "note", "undone"):
        return "%5d %s %s %s" % (r["n"], ts, op, r.get("date") or r.get("note") or r.get("text")
                                 or ("undid %s" % r.get("of") if op == "undone" else ""))
    k = r.get("kept") or {}
    how = {"link": "old version kept (link)", "copy": "old version kept (copy)",
           "snapshot": "snapshot %s" % k.get("snap"),
           "settings": "settings were %s %s" % (_perm(k.get("mode") or 0), _owner_words(k.get("uid"), k.get("gid")))
           }.get(k.get("kind"), "none: " + k.get("why", "") if k else "")
    extra = " (from %s)" % r["from"] if r.get("from") else ""
    return "%5d %s %-6s %s%s  %sB  %s" % (r["n"], ts, op, r.get("path", ""), extra, r.get("size", 0), how)


def service_copies(state_dir):
    """How many files the running service keeps a copy of for their next edit inside (its status.json), or 0."""
    try:
        with open(os.path.join(state_dir, "status.json")) as f:
            return int(json.load(f).get("copies") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def cmd_status(eng, out):
    recs = eng.diary.read()
    eng.refresh_snaps()
    ours = [r for r in recs if r.get("op") == "snapshot" and r.get("ours")]
    st = {}
    try:
        with open(os.path.join(eng.state_dir, "status.json")) as f:
            st = json.load(f)
    except (OSError, ValueError):
        pass
    print("diary: %d line%s, last number %d" % (len(recs), "" if len(recs) == 1 else "s", recs[-1]["n"] if recs else 0),
          file=out)
    print("service: %s" % ("last seen %s" % time.strftime("%H:%M:%S", time.localtime(st["t"])) if st else "no status file"), file=out)
    now = time.time()
    cg = ask_service({"cmd": "caught", "need": now - 2 * SETTLE})
    if cg is not None and cg.get("ok") is True and cg.get("lag") is True:
        b = cg.get("behind_from")
        if cg.get("state") == "behind" and isinstance(b, (int, float)):
            print("writing down changes: %s behind (the oldest of the %s not written down yet is from %s)"
                  % (ago(max(0.0, now - b)), cg.get("waiting") if cg.get("waiting") is not None else "changes", clock(b)),
                  file=out)
        else:
            print("writing down changes: caught up", file=out)
    elif cg is not None:
        print("writing down changes: the service has not said how far it has got", file=out)
    print("snapshots listed: %d, taken by us: %d%s" % (len(eng.snaps), len(ours),
          ("; could not list: " + eng.snap_error) if eng.snap_error else ""), file=out)
    ns = snapshots_failing(recs, st.get("copies") or 0)
    if ns:
        print("%s (since %s: %s)" % (ns["say"], time.strftime("%H:%M", time.localtime(ns["since"])), ns["why"]), file=out)
    if st:
        print("files protected: %s, could not protect: %s" % (st.get("files"), st.get("unprotected")), file=out)
        if "copies" in st:
            print("files with a copy kept for an edit inside them: %s%s" % (st["copies"], "".join(
                "; none on %s (%s)" % (v, why) for v, why in sorted((st.get("no_copies") or {}).items()))
                + ("; none while the disk is nearly full" if st.get("room_low") else "")), file=out)
        for d in st.get("denied", [])[:20]:
            print("not allowed to read (needs Full Disk Access?): %s" % d, file=out)
    for _, say in eng.uncovered_disks():
        print(say, file=out)
    try:
        main = eng.main_disk_words(check=True)
    except OSError as e:
        main = "Nothing on this Mac can be undone right now: its store could not be checked (%s)." % (e.strerror or e)
    if main:
        print(main, file=out)
    return 0


def run_worker(eng, lag, stop=None):
    """The service's worker: writes down the queued FSEvents batches, one at a time, and tells the Lag (finding M1)."""
    while stop is None or not stop.is_set():
        evs = lag.take()
        try:
            if evs is not None:
                eng.handle_events(evs)
        except Exception as e:  # a failing line must not stop the watcher
            log("event batch failed:", repr(e))
        finally:
            lag.done()


def sweep_at_start(eng):
    """The service's start: a go-back stopped part way (kill -9, a power cut) left its own temporary files beside the
    places it wrote down; they are removed (own_leftovers' rules), through root's guarded platform. -> how many."""
    try:
        ap = _AdminPlatform(eng.p, eng.roots)
        ap.set_ours(eng.link_is_ours)
        nleft = drop_own_leftovers(eng, ap)
        if nleft:
            log(LEFTOVER_WORDS % (nleft, "" if nleft == 1 else "s"))
        done_goback_places(eng, stopped_only=True)
        return nleft
    except Exception as e:
        log("a stopped go-back's temporary files could not be looked for:", repr(e))
        return 0


def serve(state_dir=STATE_DIR, sock=None):
    roots, keep = load_config(state_dir)
    p = Platform()
    eng = Engine(p, state_dir, roots, keep)
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    sweep_at_start(eng)
    lag = Lag()
    ready = threading.Event()
    try:            # when the service before this one last wrote its status (up_note), before the ticker writes it
        with open(os.path.join(state_dir, "status.json")) as f:
            was = json.load(f).get("t")
    except (OSError, ValueError, AttributeError):
        was = None
    state = ServiceState(on_watching=lambda: up_note(eng, was))
    state.down_from = was if isinstance(was, (int, float)) and not isinstance(was, bool) else None

    def worker():
        ready.wait()
        run_worker(eng, lag)

    def ticker():
        ready.wait()
        while True:
            time.sleep(5)
            try:
                eng.tick()
                with open(os.path.join(state_dir, "status.json"), "w") as f:
                    json.dump({"t": p.now(), "files": len(eng.index), "unprotected": eng.unprotected,
                               "denied": sorted(eng.denied)[:100], "copies": len(eng.shelf),
                               "no_copies": dict(eng.no_clones), "room_low": eng.room_low}, f)
            except Exception as e:
                log("tick failed:", repr(e))

    def walker():
        try:
            eng.refresh_snaps()
            log("first walk:", eng.walk_all(), "files")
        except Exception as e:
            log("first walk failed:", repr(e))
        try:
            eng.first_snapshot()
        except Exception as e:
            log("first snapshot:", repr(e))
        ready.set()
        state.note_walked()

    for fn in (worker, ticker, walker):
        threading.Thread(target=fn, daemon=True).start()
    # The window's socket. If it cannot be made, the watching goes on without it.
    try:
        Control(eng, state, lag=lag).start(sock or os.environ.get("SK_SOCK") or SOCK_PATH)
    except Exception as e:
        log("the window's socket could not be made; watching goes on without it:", repr(e))
    p.watch(roots, lag.heard, started=state.note_started)


def cmd_list(eng, out, every=False):
    """The diary's last 40 lines. macOS's and apps' own files in ~/Library are one line, not one each (real Mac run 9,
    21 Nov: 30 of 40 lines were macOS talking to itself; exam 21 Nov, finding 6); --all shows each. An agent's burst of
    cloud calls is one line (n24), with the number `sudo sk undo` takes; --all shows each call."""
    recs = eng.diary.read()
    if every:
        for r in recs[-40:]:
            print(fmt_rec(r), file=out)
        return 0
    def os_own(r):
        return r.get("op") in DATA_OPS and in_library(r) and (r.get("from") is None or library_path(r["from"]))
    runs = cloud_runs(recs)
    in_run = {r["n"] for run in runs for r, _ in run}
    done = {x.get("undid_cloud") for x in recs if x.get("op") == "note"}
    shown = [r for r in recs if not os_own(r) and r["n"] not in in_run and not (r.get("op") == "note" and "undid_cloud" in r)][-40:]
    lib = [r for r in recs if os_own(r) and (not shown or r["n"] >= shown[0]["n"])]
    items = [(r["n"], fmt_rec(r)) for r in shown]
    for run in runs:
        first = run[0][0]
        if not shown or first["n"] >= shown[0]["n"]:
            ts = time.strftime("%H:%M:%S", time.localtime(first["t"]))
            items.append((first["n"], "%5d %s cloud  %s" % (first["n"], ts, cloud_words(run, all(r["n"] in done for r, _ in run)))))
    for _, line in sorted(items, key=lambda x: x[0])[-40:]:
        print(line, file=out)
    if lib:
        print("macOS and apps changed %d of their own files (in ~/Library or a Photos library) in that time; "
              "sudo sk list --all shows them"
              % len({r.get("path") for r in lib}), file=out)
    return 0


def cmd_window(argv0):
    """Open the room as the user who typed it. Never as root: the window must have only that user's rights."""
    if os.geteuid() == 0:
        print("Run sk window without sudo.", file=sys.stderr)
        return 2
    ui = os.path.join(os.path.dirname(os.path.abspath(argv0)), "ui", "window.py")
    if not os.path.isfile(ui):
        print("The window is not installed: there is no ui folder next to ScriptKitty. "
              "Install it again with the latest installer.", file=sys.stderr)
        return 1
    try:
        subprocess.Popen([sys.executable, ui], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        print("The window could not be started: %s" % (e.strerror or e), file=sys.stderr)
        return 1
    return 0


# What a bare `sk` says. It printed this file's developer notes ("mac.py serve | ...", the window's socket) on the
# hand rehearsal, 21 Nov, GitHub's Mac, 0.2.551.
PERSON_USAGE = """ScriptKitty keeps the old version of your files first, so a change can be put back.
  sk window              open the window (the cat's room), where you can put things back
  sudo sk list           the latest changes, each with its number
  sudo sk undo 12        put back change number 12
  sudo sk back 10m       put everything back as it was ten minutes ago (or 14:32, or a bookmark m1234)
  sudo sk mark           make a bookmark
  sudo sk status         what it covers and how much it keeps
  sudo sk cloud setup    also keep a copy before an agent's cloud call deletes something (sudo sk cloud for the rest)
  sudo sk uninstall      remove ScriptKitty (the old versions it kept stay)
On a Mac, all but sk window need sudo: the diary is readable only by an administrator."""


FIRST_LOOK_BACK = ("ScriptKitty is still taking its first look at your files. What changed since it started is not all "
                   "written down yet, so a go-back now could miss it: it was not tried. Nothing was changed. "
                   "Try again in a minute.")


def first_look_refusal(path=None):
    """Real Mac run 22: with the service's first look still going, `sudo sk back mN --dry-run` said a go-back
    would do nothing and `sudo sk back mN` put back nothing (rc 0), with 5 places changed after mN: the changes wait in
    the service's queue until the look is done, and root's sk reads only the diary.  The window's socket says "still
    taking its first look" then; root's sk now asks the service the same and says so.  -> the words, or None (watching,
    or no service answers: then the diary is all there is to read, as before)."""
    st = ask_service({"cmd": "status"}, path)
    return FIRST_LOOK_BACK if isinstance(st, dict) and st.get("ok") is True and st.get("watching") is False else None


def ask_service(req, path=None, timeout=5):
    """One request to the service's socket. -> its answer (a dict), or None when no service answers."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(path or os.environ.get("SK_SOCK") or SOCK_PATH)
            s.sendall(json.dumps(req).encode() + b"\n")
            buf = b""
            while b"\n" not in buf and len(buf) < 1 << 20:
                c = s.recv(65536)
                if not c:
                    break
                buf += c
        finally:
            s.close()
        st = json.loads(buf.split(b"\n", 1)[0])
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) else None


def wait_caught(need, limit, what, err, path=None):
    """Root's sk, before a go-back or a bookmark (finding M1): wait up to `limit` s until the service has written down
    every change it heard before `need`.  -> None when it has (or when no service answers at all: then the diary is all
    there is, as before), else (state, time, waiting): "behind"/"settling" (time: the oldest change not written down),
    "gone" (the service answered behind, then stopped answering), "unknown" (a service from before this check)."""
    end, said, last = time.monotonic() + limit, False, None
    while True:
        st = ask_service({"cmd": "caught", "need": need}, path)
        if st is None:
            return ("gone",) + last[1:] if last else None
        if st.get("ok") is not True or "lag" not in st:
            return ("unknown", None, 0)
        if st.get("lag") is not False and st.get("watching") is False:
            # lane clock-names-3 (gate W1 on 2225854, 11-28): a service still on its first walk has written no start line
            # (up_note), so the diary cannot say it was stopped just before; never "caught" then (2225854 called a file
            # deleted while it was stopped, after the go-back's time, "already gone at that time", exit 0)
            d = st.get("down_from")
            last = ("walking", d if isinstance(d, (int, float)) and not isinstance(d, bool) else None,
                    st.get("waiting") if isinstance(st.get("waiting"), int) else 0)
        elif st.get("lag") is False or st.get("state") == "caught":
            return None
        else:
            b = st.get("behind_from")
            last = (st.get("state"), b if isinstance(b, (int, float)) and not isinstance(b, bool) else None,
                    st.get("waiting") if isinstance(st.get("waiting"), int) else 0)
        if time.monotonic() >= end:
            return last
        if not said and last[0] == "behind" and last[1] is not None:
            print("ScriptKitty is still writing down changes from %s (%s behind, %d waiting); %s will wait for it to catch "
                  "up, up to %s." % (clock(last[1]), ago(max(0.0, need - last[1])), last[2], what, ago(limit)), file=err)
            said = True
        time.sleep(0.25)


def settle_after(wait, late, clock=time.time, sleep=time.sleep):
    """An Engine.mark `after` (gate name-every-loss-5 P-3): once tmutil has returned, sleep until SETTLE past that moment,
    then wait(need, MARK_WAIT) for the service to write down every change it heard up to then; the result (None, or how
    late it still is) is appended to `late`."""
    def after():
        need = clock() + SETTLE
        left = need - clock()
        if left > 0:
            sleep(left)
        late.append(wait(need, MARK_WAIT))
    return after


def mark_wait_cli(err, wait=None):
    """Engine.mark_wait for root's sk: the service's own Lag over its socket (wait_caught), saying so while it waits."""
    return lambda need, limit: (wait or wait_caught)(need, limit, "the bookmark to take this back", err)


def cmd_mark(eng, out, err, wait=wait_caught, clock=time.time, sleep=time.sleep):
    """`sudo sk mark` -> 0.  Waits for the service to write down what it heard before the press (finding M1), then,
    once tmutil has returned, waits again for what it heard up to that moment (gate name-every-loss-5 P-3, 11-27): a
    file made in tmutil's last moments reaches the service 0.2 s later (Platform.watch latency), and without this wait
    its line came after the bookmark's, so a go-back counted it as made after the bookmark and named it nowhere when it
    was lost.  The second wait asks for every change heard up to SETTLE after tmutil returned, and asks only once that
    moment has passed, so a change made before tmutil returned has been heard by then.  Each wait gives up after
    MARK_WAIT, and the bookmark is then taken anyway and says so, as the press-time wait does."""
    readable = not os.path.exists(eng.diary.path) or os.access(eng.diary.path, os.R_OK)
    late = [wait(clock(), MARK_WAIT, "the bookmark", err) if readable else None]
    n, snap = eng.mark(after=settle_after(lambda need, limit: wait(need, limit, "the bookmark", err), late, clock, sleep)
                       if readable else None)
    worst = next((x for x in reversed(late) if x), None)
    if worst:
        print(late_words(worst, clock()) + " A file made just before this bookmark that ScriptKitty has not "
              "written down yet counts as made after it, so a go-back to it leaves that file as it is.", file=err)
    print("m%d%s" % (n, "" if snap else " (no snapshot could be taken; edits made inside files are covered by the copy "
                     "kept of each file)" if service_copies(STATE_DIR) else
                     " (no snapshot could be taken; in-place edits are not covered by it)"), file=out)
    return 0


def late_words(late, now):
    if late[0] == "gone":
        return ("ScriptKitty's service stopped while it was still writing down changes%s, so what it had not written down "
                "is not in its diary." % ((" (the oldest from %s)" % clock(late[1])) if late[1] is not None else ""))
    return behind_words(late[0], late[1], late[2], now)


def cmd_back(argv, eng, out, err):
    """`sk back TIME|mN [--library] [--dry-run] [--as-tried P] [--as-written]` -> rc, or None when the words are not
    understood.  Every form waits for the service first (finding M1)."""
    args = list(argv[3:])
    as_written = "--as-written" in args
    if as_written:
        args.remove("--as-written")
    if len(argv) < 3:
        return None
    kw = None
    if len(args) >= 2 and "--as-tried" in args[:-1]:
        i = args.index("--as-tried")
        rest = args[:i] + args[i + 2:]
        if set(rest) <= {"--library"} and len(set(rest)) == len(rest):
            kw = {"library": "--library" in rest, "promise": args[i + 1]}
    elif set(args) <= {"--library", "--dry-run"} and len(set(args)) == len(args):
        kw = {"library": "--library" in args, "dry": "--dry-run" in args}
    if kw is None or "--as-written" in args:
        return None
    need, late = time.time(), None
    if not os.path.exists(eng.diary.path) or os.access(eng.diary.path, os.R_OK):    # not readable: says sudo, at once
        late = wait_caught(need, BACK_WAIT, "the go-back", err)
        eng.mark_wait = mark_wait_cli(err)      # its own "To take this back" bookmark waits too (gate nl6 risk 0)
        eng.loss_late = late                    # name_losses: changes from then on may not be heard yet (_split_gone)
    if late and not as_written:
        # never "0 could not be put back" on a diary that is known not to hold everything (finding M1)
        print("Nothing was put back. " + late_words(late, time.time()) + " A go-back now would miss them. Try again when "
              "sudo sk status says it has caught up, or add --as-written to go back with only what is written down.",
              file=err)
        return 3
    if late:
        print("NOT CHECKED: " + late_words(late, time.time()) + " This go-back uses only what is written down "
              "(--as-written), so it can miss changes, and it ends with exit 3 (1 when something was also not put back or not checked).", file=out)
    rc = run_back(eng, argv[2], out, **kw)
    return (rc or 3) if late else rc


def main(argv):
    if len(argv) < 2:
        print(PERSON_USAGE, file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "serve":
        serve()
        return 1
    if cmd == "window":
        return cmd_window(argv[0])
    if cmd == "cloud":         # the cloud engine's own commands (cloud.py), the same words as on Linux
        here = os.path.join(os.path.dirname(os.path.abspath(argv[0])), "cloud.py")
        if not os.path.isfile(here):
            print("The cloud engine is not installed here. Install ScriptKitty again with the current installer.", file=sys.stderr)
            return 1
        os.execv(sys.executable, [sys.executable, here, "cli"] + argv[2:])
    if cmd == "back":
        why = first_look_refusal()
        if why:
            print(why, file=sys.stderr)
            return 2
    roots, keep = load_config(STATE_DIR)
    eng = Engine(Platform(), STATE_DIR, roots, keep)
    try:
        if cmd == "status":
            return cmd_status(eng, sys.stdout)
        if cmd == "list" and len(argv) in (2, 3) and argv[2:] in ([], ["--all"]):
            return cmd_list(eng, sys.stdout, every=argv[2:] == ["--all"])
        if cmd == "mark":
            return cmd_mark(eng, sys.stdout, sys.stderr)
        if cmd == "undo" and len(argv) == 3 and argv[2].isdigit():
            if not os.path.exists(eng.diary.path) or os.access(eng.diary.path, os.R_OK):
                eng.mark_wait = mark_wait_cli(sys.stderr)   # its "To take this back" bookmark waits (gate nl6 risk 0)
            return run_undo(eng, int(argv[2]), sys.stdout)
        if cmd == "back":
            rc = cmd_back(argv, eng, sys.stdout, sys.stderr)
            if rc is not None:
                return rc
    except PermissionError:
        print("On a Mac this needs an administrator. Run:  sudo sk %s" % " ".join(argv[1:]), file=sys.stderr)
        return 2
    print("usage: sk status|list [--all]|mark|undo N|back TIME|mN [--library] [--dry-run] [--as-written]|cloud ...|window|restart|uninstall", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
