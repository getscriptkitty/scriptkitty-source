"""sysx: the thin layer between ScriptKitty and the Linux kernel (ctypes only, no dependencies).

Everything OS-specific lives here so the same daemon logic can sit on another OS's facility later
(see DESIGN.md, port map). Nothing in this file reads command text or talks to a model.
"""
import bisect, ctypes, errno, fcntl, json, math, os, pickle, re, select, struct, subprocess, sys, threading, time
import stat as _st

libc = ctypes.CDLL(None, use_errno=True)

# ---- fanotify constants (include/uapi/linux/fanotify.h) -------------------------------------
FAN_ACCESS, FAN_MODIFY, FAN_ATTRIB, FAN_CLOSE_WRITE = 0x1, 0x2, 0x4, 0x8
FAN_CLOSE_NOWRITE, FAN_OPEN, FAN_MOVED_FROM, FAN_MOVED_TO = 0x10, 0x20, 0x40, 0x80
FAN_CREATE, FAN_DELETE, FAN_DELETE_SELF, FAN_MOVE_SELF = 0x100, 0x200, 0x400, 0x800
FAN_Q_OVERFLOW = 0x4000
FAN_OPEN_PERM = 0x10000
FAN_RENAME = 0x10000000
FAN_ONDIR = 0x40000000
FAN_CLOEXEC, FAN_NONBLOCK = 0x1, 0x2
FAN_CLASS_NOTIF, FAN_CLASS_CONTENT = 0x0, 0x4
FAN_UNLIMITED_QUEUE, FAN_UNLIMITED_MARKS = 0x10, 0x20
FAN_REPORT_FID, FAN_REPORT_DIR_FID, FAN_REPORT_NAME, FAN_REPORT_TARGET_FID = 0x200, 0x400, 0x800, 0x1000
FAN_REPORT_DFID_NAME_TARGET = FAN_REPORT_FID | FAN_REPORT_DIR_FID | FAN_REPORT_NAME | FAN_REPORT_TARGET_FID
FAN_MARK_ADD, FAN_MARK_REMOVE, FAN_MARK_FILESYSTEM = 0x1, 0x2, 0x100
FAN_ALLOW, FAN_DENY = 0x1, 0x2
FAN_NOFD = -1
INFO_FID, INFO_DFID_NAME, INFO_DFID, INFO_OLD_DFID_NAME, INFO_NEW_DFID_NAME = 1, 2, 3, 10, 12

AT_FDCWD = -100
AT_EMPTY_PATH = 0x1000
AT_SYMLINK_FOLLOW = 0x400
O_PATH = 0o10000000
F_SETLEASE, F_RDLCK, F_UNLCK = 1024, 0, 2
F_GETLEASE, F_SETSIG = 1025, 10
FICLONE = 0x40049409
MAX_HANDLE_SZ = 128
META = struct.Struct("<IBBHQii")       # event_len, vers, reserved, metadata_len, mask, fd, pid
RESP = struct.Struct("<iI")            # fd, response


def _err(name):
    e = ctypes.get_errno()
    raise OSError(e, f"{name}: {os.strerror(e)}")


libc.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
libc.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]
libc.linkat.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
libc.name_to_handle_at.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.c_int]
libc.open_by_handle_at.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
libc.statfs.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p]
libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]


# Reads of a person's files leave their access times alone (audit, 28 Nov: every read the service made moved
# them, a change to the user's file nobody asked for).  O_NOATIME needs the file's owner or CAP_FOWNER: the
# service runs as root and has it; anywhere it does not, the open is made again without it rather than failing.
NOATIME = getattr(os, "O_NOATIME", 0o1000000)


def _ro(flags):
    """Is this an open for reading only (not O_PATH), the kind that can carry O_NOATIME?"""
    return (flags & os.O_ACCMODE) == os.O_RDONLY and not flags & O_PATH and not flags & os.O_DIRECTORY


def open_ro(path, flags, dir_fd=None):
    """os.open for reading a person's file, with O_NOATIME where the system allows it."""
    if _ro(flags):
        try:
            return os.open(path, flags | NOATIME, dir_fd=dir_fd)
        except PermissionError:
            pass
    return os.open(path, flags, dir_fd=dir_fd)


def fanotify_init(flags, event_f_flags=os.O_RDONLY | os.O_LARGEFILE | os.O_CLOEXEC | NOATIME):
    # the event's own fd is opened by the kernel with these flags: reading through it moves no access time
    fd = libc.fanotify_init(flags, event_f_flags)
    if fd < 0 and event_f_flags & NOATIME and ctypes.get_errno() == errno.EINVAL:
        fd = libc.fanotify_init(flags, event_f_flags & ~NOATIME)    # a kernel that will not take it: as before
    if fd < 0:
        _err("fanotify_init")
    return fd


def fanotify_mark(fan_fd, flags, mask, path, dirfd=None):
    """With dirfd and no path: the mark goes on (or comes off) the thing that descriptor has open, whatever its
    old path leads to by now."""
    if libc.fanotify_mark(fan_fd, flags, mask, AT_FDCWD if dirfd is None else dirfd,
                          os.fsencode(path) if path is not None else None) < 0:
        _err("fanotify_mark")


def linkat_fd(src_fd, dst_dirfd, dst_name):
    """Give the open file src_fd a second name. No path of the source is involved (no race, no lookup)."""
    if libc.linkat(src_fd, b"", dst_dirfd, os.fsencode(dst_name), AT_EMPTY_PATH) < 0:
        _err("linkat")


def linkat(src_dirfd, src_name, dst_dirfd, dst_name):
    if libc.linkat(src_dirfd, os.fsencode(src_name), dst_dirfd, os.fsencode(dst_name), 0) < 0:
        _err("linkat")


def handle_of(fd=None, path=None, dirfd=AT_FDCWD):
    """-> bytes: handle_type(4) + f_handle. Stable identity of an inode (inode number + generation)."""
    buf = ctypes.create_string_buffer(8 + MAX_HANDLE_SZ)
    struct.pack_into("<I", buf, 0, MAX_HANDLE_SZ)
    mid = ctypes.c_int()
    if fd is not None:
        r = libc.name_to_handle_at(fd, b"", buf, ctypes.byref(mid), AT_EMPTY_PATH)
    else:
        r = libc.name_to_handle_at(dirfd, os.fsencode(path), buf, ctypes.byref(mid), 0)
    if r < 0:
        _err("name_to_handle_at")
    n, typ = struct.unpack_from("<Ii", buf, 0)
    return struct.pack("<i", typ) + buf.raw[8:8 + n]


def open_handle(mount_fd, hbytes, flags=os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK):
    typ = struct.unpack_from("<i", hbytes, 0)[0]
    fh = hbytes[4:]
    buf = ctypes.create_string_buffer(struct.pack("<Ii", len(fh), typ) + fh)
    fd = -1
    if _ro(flags):
        fd = libc.open_by_handle_at(mount_fd, buf, flags | NOATIME)      # leave the access time alone (open_ro)
        if fd < 0 and ctypes.get_errno() != errno.EPERM:
            _err("open_by_handle_at")
    if fd < 0:
        fd = libc.open_by_handle_at(mount_fd, buf, flags)
    if fd < 0:
        _err("open_by_handle_at")
    return fd


def fsid_of(path):
    buf = ctypes.create_string_buffer(256)
    if libc.statfs(os.fsencode(path), buf) < 0:
        _err("statfs")
    return buf.raw[56:64]


def no_writers_lease(fd):
    """True  = nobody has this file open for writing, AND we now hold a read lease: no writer can get in
               (not even truncate) until drop_lease(fd).
       False = somebody has it open for writing (or leases are unsupported here: treated as 'has writers')."""
    try:
        fcntl.fcntl(fd, F_SETLEASE, F_RDLCK)
        return True
    except OSError:
        return False


def drop_lease(fd):
    try:
        fcntl.fcntl(fd, F_SETLEASE, F_UNLCK)
    except OSError:
        pass


def writer_state(fd):
    """Has some program this file open for writing?  Asked with a read lease, as no_writers_lease, but the answer
    has three values, because only one refusal means a writer (row-70 fault 1, 30 Nov):
       True  = somebody has it open for writing (the lease is refused with EAGAIN).
       False = nobody has it open for writing, and we now hold a read lease until drop_lease(fd).
       None  = cannot tell here: the lease is refused for another reason (a filesystem without leases, such as
               FUSE, NFS or overlay: EINVAL; leases turned off: ENOLCK; a file we do not own without CAP_LEASE:
               EACCES).  Taking that as 'has a writer' made a whole copy on every kept-file delete there."""
    try:
        fcntl.fcntl(fd, F_SETLEASE, F_RDLCK)
        return False
    except OSError as e:
        return True if e.errno == errno.EAGAIN else None


DIR_NOATIME = getattr(os, "O_NOATIME", 0o1000000)


def open_dir_ro(path, dir_fd=None):
    """A folder opened to read its names without moving its access time (the noatime gate's should-fix, 28 Nov:
    files were read with O_NOATIME, but listing a folder still moved the folder's time, so every folder ScriptKitty
    looked through showed ScriptKitty as the last one to look).  O_NOATIME is refused (EPERM) when the caller
    neither owns the folder nor may act as its owner: then it is opened as before, and the time moves as with any
    listing.  -> the open folder (an fd)."""
    fl = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    try:
        return os.open(path, fl | DIR_NOATIME, dir_fd=dir_fd)
    except PermissionError:
        return os.open(path, fl, dir_fd=dir_fd)


class scandir_ro:
    """with scandir_ro(path) as it: os.scandir(path) without moving the folder's access time (open_dir_ro).  Each
    entry's stat() is made through the folder opened here, so it stays open until the with block ends.  An entry's
    .path is its name alone (scandir of an open folder gives it so): join it to the folder yourself."""

    def __init__(self, path):
        self.fd = open_dir_ro(path)
        try:
            self.it = os.scandir(self.fd)
        except BaseException:
            os.close(self.fd)
            raise

    def __enter__(self):
        return self.it

    def __exit__(self, *a):
        try:
            self.it.close()
        finally:
            os.close(self.fd)


def standing_lease(fd, sig):
    """Hold a read lease on fd; the kernel sends `sig` (naming this fd) when somebody wants to write to the file
    or to empty it by path, and makes them wait until the lease is given up.  OSError: a writer has it open."""
    fcntl.fcntl(fd, F_SETSIG, sig)
    fcntl.fcntl(fd, F_SETLEASE, F_RDLCK)


def lease_asked_for(fd):
    """True when somebody is waiting for the lease on fd to be given up."""
    return fcntl.fcntl(fd, F_GETLEASE) != F_RDLCK


def signal_fd(sigs):
    """A descriptor that becomes readable when one of these (blocked) signals is waiting."""
    mask = bytearray(128)
    for s in sigs:
        mask[(s - 1) // 8] |= 1 << ((s - 1) % 8)
    fd = libc.signalfd(-1, (ctypes.c_ubyte * 128).from_buffer(mask), 0o4000 | 0o2000000)   # NONBLOCK | CLOEXEC
    if fd < 0:
        _err("signalfd")
    return fd


def signal_fd_read(sfd):
    """-> the descriptors named by the signals waiting now."""
    out = []
    while True:
        try:
            buf = os.read(sfd, 128 * 64)
        except BlockingIOError:
            break
        except OSError:
            break
        if not buf:
            break
        for off in range(0, len(buf) - 127, 128):
            out.append(struct.unpack_from("i", buf, off + 20)[0])
        if len(buf) < 128 * 64:
            break
    return out


def readable(fds, timeout):
    """Which of these descriptors have something to read, waiting at most `timeout` seconds (None: for ever).
    poll, never select: select fails on descriptor numbers past 1023, and the service keeps many files open."""
    p = select.poll()
    for fd in fds:
        p.register(fd, select.POLLIN)
    try:
        return [fd for fd, _ in p.poll(None if timeout is None else max(0, int(timeout * 1000 + 0.999)))]
    except InterruptedError:
        return []


def clone_file(src_fd, dst_fd):
    """Copy-on-write clone (shares blocks; costs nothing at any size). Raises OSError where unsupported."""
    fcntl.ioctl(dst_fd, FICLONE, src_fd)


# ---- how long the system makes a program wait for a lease (limits.html line 63) -------------------------------
LEASE_BREAK = "/proc/sys/fs/lease-break-time"
LEASE_STATE = "/var/lib/scriptkitty/lease-break-time.json"
COPY_RATE = "/var/lib/scriptkitty/copy-rate"


def _num(path):
    try:
        with open(path) as f:
            return int(float(f.read().split()[0]))
    except (OSError, ValueError, IndexError, TypeError):
        return None


def _put(path, text, sync=False):
    """Write a small note whole (a crash leaves the old one or the new one, never half)."""
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, text.encode())
        if sync:
            os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(tmp, path)


def _set_limit(path, v):
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_CLOEXEC)
    try:
        os.write(fd, b"%d\n" % int(v))
    finally:
        os.close(fd)


class LeaseCap:
    """limits.html line 63.  A program that empties or cuts a big file by path (truncate, `: > f`) waits in the
    kernel while the service copies the file first, but only up to fs.lease-break-time (45 s by default): a file
    too big to copy in that time was lost.  While the service runs this raises that limit to what the biggest file
    under a lease needs at the copy rate measured on this computer (x MARGIN, + EXTRA s), never past the ceiling
    from the settings and never lower than the system's own.  The lease is given up the moment its copy is done
    (daemon.lease_broken), so a program waits as long as the copy, not as long as the limit.
    The system's own value is written down (fsync'd) before the first raise.  A clean stop puts it back; a start
    that finds it written down (the run before did not stop: a crash, kill -9, a power cut) puts it back first.
    Only a value this service set is put back: one somebody else set while it ran is left as theirs."""
    DEFAULT_RATE = 20 << 20        # bytes a second until a copy here has been timed (a slow SD card)
    MARGIN, EXTRA = 1.5, 5
    RATE_MIN = 16 << 20            # copies smaller than this are too short to time

    def __init__(self, ceiling=300, fixed=0, proc=LEASE_BREAK, state=LEASE_STATE, rate_path=COPY_RATE, log=None):
        self.ceiling = max(1, int(ceiling))
        self.fixed = max(0, int(fixed or 0))
        self.proc, self.state, self.rate_path = proc, state, rate_path
        self.log = log or (lambda *a: None)
        self.was, self.sets, self.stale, self.refused, self.biggest = None, [], None, None, 0
        r = _num(rate_path) if rate_path else None
        self.rate = self._saved = (r if r and r > 0 else None)
        self.lock = threading.Lock()

    def now(self):
        return _num(self.proc)

    def want(self, size):
        rate = self.rate if self.rate else self.DEFAULT_RATE
        return min(self.ceiling, int(math.ceil(size / float(rate) * self.MARGIN)) + self.EXTRA)

    def _forget(self):
        try:
            os.unlink(self.state)
        except OSError:
            pass

    def start(self):
        """The system's own value, after putting back a raise a run that did not stop left behind."""
        with self.lock:
            cur = self.now()
            try:
                with open(self.state) as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = None
            if isinstance(old, dict) and isinstance(old.get("was"), int):
                sets = [x for x in old.get("sets") or [] if isinstance(x, int)]
                if cur == old["was"]:
                    self.stale = "was already back"
                    self._forget()
                elif cur in sets:
                    try:
                        _set_limit(self.proc, old["was"])
                        self.log("lease wait: a run that did not stop left it raised to %s s; put back the system's "
                                 "own %d s" % (cur, old["was"]))
                        self.stale, cur = "put back", old["was"]
                        self._forget()
                    except OSError as e:
                        self.stale = "could not put back"
                        self.log("lease wait: a run that did not stop left it raised to %s s, and the system's own "
                                 "%d s could not be put back (%r); trying again at stop" % (cur, old["was"], e))
                        self.was, self.sets = old["was"], sets
                        return self.was
                else:
                    self.stale = "left"
                    self.log("lease wait: a run that did not stop had raised it; it is %s s now, set by somebody "
                             "else, and is left as it is" % (cur,))
                    self._forget()
            self.was = cur
            self.log("lease wait: the system's own is %s s (ScriptKitty raises it for big files up to %d s)"
                     % (cur, self.ceiling))
            if self.fixed:
                self._raise(min(self.fixed, self.ceiling))
            return cur

    def need(self, size):
        """A lease is held on a file of this size: make sure the limit gives its copy time."""
        with self.lock:
            if size <= self.biggest:
                return None
            self.biggest = size
            if self.fixed:
                return None
            return self._raise(self.want(size))

    def saw_copy(self, size, secs):
        """A full copy of `size` bytes took `secs`: the rate, for the next want()."""
        if size < self.RATE_MIN or secs <= 0:
            return
        with self.lock:
            r = size / float(secs)
            self.rate = r if not self.rate else min(r, 0.7 * self.rate + 0.3 * r)   # a slow copy counts at once
            if self.rate_path and (not self._saved or abs(self.rate - self._saved) > 0.2 * self._saved):
                try:
                    _put(self.rate_path, "%d\n" % int(self.rate))
                    self._saved = self.rate
                except OSError:
                    pass
            if self.biggest and not self.fixed:
                self._raise(self.want(self.biggest))

    def _raise(self, s):
        if self.was is None or self.refused:
            return None
        cur = self.now()
        if self.sets and cur not in self.sets:
            self.log("lease wait: somebody else set it to %s s while ScriptKitty ran; that is theirs from here on" % (cur,))
            self.was, self.sets = cur, []
            self._forget()
        if cur is None or s <= max([cur, self.was] + self.sets[-1:]):
            return None
        try:
            _put(self.state, json.dumps({"was": self.was, "sets": self.sets + [s]}), sync=True)
            _set_limit(self.proc, s)
        except OSError as e:
            self.refused = repr(e)
            self.log("lease wait: could not raise it to %d s (%r); it stays %s s" % (s, e, cur))
            if not self.sets:
                self._forget()
            return None
        self.sets.append(s)
        self.log("lease wait: raised from %s s to %d s (a file of %d MB at %.0f MB/s)"
                 % (cur, s, self.biggest >> 20, (self.rate or self.DEFAULT_RATE) / 1e6))
        return s

    def stop(self):
        """Put the system's own value back (only if it is still one we set)."""
        with self.lock:
            if not self.sets:
                return None
            cur = self.now()
            if cur in self.sets:
                try:
                    _set_limit(self.proc, self.was)
                except OSError as e:
                    self.log("lease wait: the system's own %s s could not be put back (%r); the next start does it"
                             % (self.was, e))
                    return None
                self.log("lease wait: put back the system's own %s s" % (self.was,))
            else:
                self.log("lease wait: it is %s s now, set by somebody else, and is left as it is" % (cur,))
            self.sets = []
            self._forget()
            return self.was

    def view(self):
        return {"was": self.was, "now": self.now(), "ceiling": self.ceiling, "fixed": self.fixed or None,
                "raised": bool(self.sets), "rate_mb_s": round(self.rate / 1e6, 1) if self.rate else None,
                "found_left_raised": self.stale, "refused": self.refused}


FS_IOC_FIEMAP, FIEMAP_EXTENT_LAST, FIEMAP_EXTENT_SHARED = 0xC020660B, 0x1, 0x2000
FIEMAP_NO_PLACE = 0x2 | 0x4 | 0x200           # place unknown, not written out yet, kept inside the file's own record
_FM, _FE = struct.Struct("=QQIIII"), struct.Struct("=QQQQQIIII")


def extents(fd, limit=200000):
    """Where a file's bytes lie on its disk: [(first byte on the disk, how many, shared with another file)].
    None where the disk cannot say."""
    out, start, n = [], 0, 512
    buf = bytearray(_FM.size + n * _FE.size)
    while len(out) < limit:
        _FM.pack_into(buf, 0, start, 0xFFFFFFFFFFFFFFFF - start, 0, 0, n, 0)
        try:
            fcntl.ioctl(fd, FS_IOC_FIEMAP, buf)
        except OSError:
            return None
        got = _FM.unpack_from(buf, 0)[3]
        last = got == 0
        for i in range(got):
            lo, ph, ln, _a, _b, fl, _c, _d, _e = _FE.unpack_from(buf, _FM.size + i * _FE.size)
            if not fl & FIEMAP_NO_PLACE:
                out.append((ph, ln, bool(fl & FIEMAP_EXTENT_SHARED)))
            start = lo + ln
            last = last or bool(fl & FIEMAP_EXTENT_LAST)
        if last:
            break
    return out


def share_blocks(a, b):
    """Do the stretches of a that are marked shared lie on any block of b?  (Both as extents() gives them.)"""
    if not a or not b:
        return False
    a = sorted((p, p + n) for p, n, sh in a if sh)
    b = sorted((p, p + n) for p, n, _s in b)
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i][1] <= b[j][0]:
            i += 1
        elif b[j][1] <= a[i][0]:
            j += 1
        else:
            return True
    return False


PAGE = os.sysconf("SC_PAGE_SIZE")
RWF_NOWAIT = getattr(os, "RWF_NOWAIT", 0)
_SWAP_SIGS = (b"SWAPSPACE2", b"SWAP-SPACE")


def swap_header(fd, size, here=False):
    """Does the file carry a swap header (the ten bytes mkswap writes at the end of its first page)?
    here: asked by the answering thread, which must never wait for a disk: only this machine's page size, and
    only from memory.  None when the page would have to be read from the disk first."""
    if here:
        if size < PAGE * 10:
            return False
        if not RWF_NOWAIT or not hasattr(os, "preadv"):
            return None
        buf = bytearray(10)
        try:
            n = os.preadv(fd, [buf], PAGE - 10, RWF_NOWAIT)
        except OSError:
            return None
        return n == 10 and bytes(buf) in _SWAP_SIGS
    for pg in sorted({4096, 8192, 16384, 65536, PAGE}):
        if size < pg * 10:
            break
        try:
            if os.pread(fd, 10, pg - 10) in _SWAP_SIGS:
                return True
        except OSError:
            return False
    return False


_SWAPON_NR = {"x86_64": 167, "aarch64": 224, "riscv64": 224, "loongarch64": 224, "i386": 87, "i686": 87,
              "armv6l": 87, "armv7l": 87, "armv8l": 87, "ppc64": 87, "ppc64le": 87, "s390x": 87}.get(os.uname().machine)


def in_swapon(pid):
    """Is this process inside the swapon system call right now, in any of its threads (it waits there for our
    answer)?  -> "call" or "name" (the call's number is not known for this kind of machine, or could not be
    read, and the program is called swapon) or None."""
    if _SWAPON_NR is not None:
        want = str(_SWAPON_NR)
        try:
            tids = os.listdir("/proc/%d/task" % pid)[:64]
        except OSError:
            tids = []
        for t in tids:
            try:
                with open("/proc/%d/task/%s/syscall" % (pid, t)) as f:
                    if f.read(24).split()[:1] == [want]:
                        return "call"
            except OSError:
                pass
    try:
        with open("/proc/%d/comm" % pid) as f:
            return "name" if f.read().strip() == "swapon" else None
    except OSError:
        return None


# ---- is the program that waits for our answer opening the file to read it, or to change it?  (exam/REVIEW.md R50)
# The call's number -> (its frame in the kernel stack, where its flags are in the call line; None: creat, which
# always writes).  Only the machine type this was run on: elsewhere the table is None and nothing is ever certain.
_OPEN_CALLS = {"x86_64": {2: ("__x64_sys_open", 1), 257: ("__x64_sys_openat", 2),
                          85: ("__x64_sys_creat", None)}}.get(os.uname().machine)
_NOT_ITS_OWN = 0x10 | 0x4000 | 0x200000        # PF_IO_WORKER, PF_USER_WORKER, PF_KTHREAD (linux/sched.h)
_HOOK = ("fanotify_", "fsnotify", "__fsnotify")
_WHOLE = ("entry_SYSCALL_64", "ret_from_fork")  # where a kernel stack that was read to its end stops
# Every frame an ordinary open may show between the wait for our answer and the call itself.  A frame that is not
# here means the open we were asked about may not be the call's own (a file system that opens another file inside
# its open, as eCryptfs does; a read done inside an open): could not tell.
_OPEN_PATH = frozenset(("fsnotify", "__fsnotify_parent", "fsnotify_open_perm", "security_file_open",
                        "do_dentry_open", "vfs_open", "path_openat", "do_filp_open", "do_sys_openat2", "do_sys_open"))
_CALL_GATE = frozenset(("do_syscall_64", "x64_sys_call"))          # between the call's frame and the entry


def _stat_tail(path):
    """/proc/.../stat after the name (which may hold blanks and brackets): [0] state ... [6] flags ... [17] threads."""
    with open(path) as f:
        return f.read(1024).rsplit(")", 1)[1].split()


def _call(base):
    """The call a thread is asleep in, as /proc shows it: number, arguments, stack pointer, place.  ["running"]:
    not asleep.  (The kernel gives the line only for a thread it found on no processor, before and after.)"""
    with open(base + "syscall") as f:
        return f.read(256).split()


def _switches(base):
    """How many times a thread has left a processor so far: both counters of /proc/.../status."""
    with open(base + "status") as f:
        text = f.read(65536)
    w = text[text.index("\nvoluntary_ctxt_switches:"):].split()
    if w[0] != "voluntary_ctxt_switches:" or w[2] != "nonvoluntary_ctxt_switches:":
        raise ValueError(w[:4])
    return int(w[1]), int(w[3])


def _frames(base):
    """Where in the kernel a sleeping thread is: the function names of its kernel stack, innermost first (root only)."""
    with open(base + "stack") as f:
        text = f.read(16384)
    out = []
    for l in text.splitlines():
        if "] " in l:
            rest = l.split("] ", 1)[1].rstrip()
            name = rest.split("+", 1)[0].strip()
            name = name[2:] if name.startswith("? ") else name
            # a function of a loadable module keeps its tag: its NAME alone could be anybody's (_plain_open)
            out.append(name + " [module]" if rest.endswith("]") else name)
    return out


def _still(base, looks):
    """One thread, seen standing still: -> (the call it sleeps in, its kernel stack), or None: it would not hold still.

    A stack read while its thread runs is worth nothing, and a thread that waits for our answer does run, for an
    instant, every time we answer anybody (the kernel wakes all who wait).  So the read is fenced: the switch
    counters, the call line, the stack, the call line again, the counters again.  A call line is only given for
    a thread that is on no processor; a thread cannot leave a processor without a counter going up.  The same
    line twice and the same counters: it was on no processor from the first line to the second, so the stack
    between them did not move while it was read."""
    while True:
        sw = _switches(base)
        line = _call(base)
        if line[:1] != ["running"]:
            names = _frames(base)
            if _call(base) == line and _switches(base) == sw:
                return line, names
        if looks[0] <= 0:
            return None
        looks[0] -= 1                           # the opener is not asleep yet for an instant, or was woken: look again
        select.select([], [], [], 0.0004)


def opener_kind(pid):
    """The program with this number is stopped inside an open of a file, and waits for our answer.  Is that open
    for reading only?  -> "read" (certain), "write" (certain), or None (could not tell).

    The kernel names the program, not the thread, and not the open's mode.  And the call a thread shows in /proc
    is the call it ENTERED: the kernel can run another open on that thread before it returns (an io_uring open
    done as task work), so the call alone proves nothing.  What proves it is the thread's kernel stack, read
    while the thread provably stood still (_still):
      - every thread of the program is looked at; the list must be whole (the kernel's count, read first, must
        equal the list: a list is cut short when a thread leaves at the wrong instant) and at most 64 long;
      - a thread that will not stand still may be the opener: could not tell;
      - a thread whose stack, read to its end, does not pass through the notification hook is not waiting for
        an answer, so it is not the opener, whatever call it is in.  A stack that does not reach its end (cut
        short, or of a kind never seen here): could not tell;
      - a thread that does wait for an answer must be the program's own (not an io_uring worker or any other
        thread the kernel runs for it), and its stack must be an ordinary open and nothing else (_plain_open):
        then the open it waits in is the call's own, and the flags /proc shows are that open's flags.
    "read" only when every waiting thread found is opening for reading only (access mode O_RDONLY, no O_TRUNC).
    None for everything else: no stack to read (a kernel built without it), a thread that stays busy, openat2
    and every other call, more than 64 threads, a machine type this was not run on (only x86_64 is in the
    table), a kernel whose open path shows other frames than the ones known here, and a machine where eCryptfs
    is loaded (it opens the file underneath for writing whatever the program asked for; the stack rule alone
    already refuses that, this is the second lock, and it is closed when the list cannot be read).  Any
    error: None."""
    try:
        if _OPEN_CALLS is None:
            return None
        with open("/proc/filesystems") as f:
            if "ecryptfs" in f.read(65536):
                return None
        n = int(_stat_tail("/proc/%d/stat" % pid)[17])
        tids = os.listdir("/proc/%d/task" % pid)
        if len(tids) != n or not 0 < n <= 64:
            return None
        kinds, looks = set(), [3]
        for t in tids:
            base = "/proc/%d/task/%s/" % (pid, t)
            seen = _still(base, looks)
            if seen is None:
                return None
            line, names = seen
            if not names:
                if _stat_tail(base + "stat")[0] in ("Z", "X"):
                    continue                   # a thread that has ended waits for nothing
                return None
            if not any(x.startswith(_HOOK) for x in names):
                if not names[-1].startswith(_WHOLE):
                    return None
                continue                       # asleep somewhere else: not waiting for an answer, so not the opener
            if int(_stat_tail(base + "stat")[6]) & _NOT_ITS_OWN:
                return None
            call = _OPEN_CALLS.get(int(line[0]))
            if call is None or not _plain_open(names, call[0]):
                return None
            if call[1] is None:
                kinds.add("write")
            else:
                fl = int(line[1 + call[1]], 16) & 0xffffffff
                kinds.add("read" if (fl & os.O_ACCMODE) == os.O_RDONLY and not fl & os.O_TRUNC else "write")
        return kinds.pop() if len(kinds) == 1 else None
    except Exception:
        return None


def _plain_open(names, call):
    """Is this kernel stack (innermost first) one ordinary open, waiting for an answer, and nothing else?

    The shape, exactly: the wait (fanotify_...), then only frames of _OPEN_PATH with do_dentry_open ONCE, then
    the frame of the call /proc names (`call`), then the way in (_CALL_GATE), then the 64-bit entry.  An open
    made inside another open (a stacking file system opening the file underneath with a mode of its own) shows
    do_dentry_open twice and frames of that file system between; an open the kernel runs for io_uring, or as
    task work, never shows the call's frame.  All of those: False.  So does any frame of a loadable module
    (the open path itself is never one; a module may name a function of its own like one of ours) and any
    frame the kernel shows as a bare address.  A kernel that names or folds these frames differently also
    gives False: could not tell, never a wrong "read"."""
    if not names[0].startswith("fanotify_") or not names[-1].startswith("entry_SYSCALL_64"):
        return False
    if any(x.endswith("]") or x.startswith("0x") for x in names):
        return False                           # a loadable module's function, or one the kernel could not name
    if names.count(call) != 1 or names.count("do_dentry_open") != 1:
        return False
    i = names.index(call)
    return (all(x in _OPEN_PATH or x.startswith("fanotify_") for x in names[:i])
            and all(x in _CALL_GATE for x in names[i + 1:-1]))


def what_it_holds(fd, size, budget=256 << 20):
    """What a file holds, found cheaply: "data" (a byte that is not zero was found), "zeros" (every byte it holds
    was read, or the disk says it holds nothing), "zeros?" (zeros as far as was looked: the first `budget` bytes
    of what it holds and 33 places spread over the rest)."""
    z = bytes(1 << 20)
    off = done = 0
    while off < size:
        d, h = off, size
        try:
            d = min(os.lseek(fd, off, os.SEEK_DATA), size)
            if d < size:
                h = min(os.lseek(fd, d, os.SEEK_HOLE), size)
        except OSError as e:
            if e.errno == errno.ENXIO:
                return "zeros"                 # nothing but emptiness from here to the end
            d, h = off, size                   # this disk cannot say where the data is: every byte is read
        if h <= d:
            h = size
        while d < h:
            if done >= budget:
                for i in range(33):
                    b = os.pread(fd, 4096, d + max(0, size - 4096 - d) * i // 32)
                    if b.strip(b"\0"):
                        return "data"
                return "zeros?"
            b = os.pread(fd, min(len(z), h - d), d)
            if not b:
                return "zeros"                 # it ends here
            if b != (z if len(b) == len(z) else z[:len(b)]):
                return "data"
            d += len(b)
            done += len(b)
        off = h
    return "zeros"


FALLOC_FL_KEEP_SIZE, FALLOC_FL_PUNCH_HOLE = 1, 2
libc.fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong]


def need_bytes(st):
    """The room a separate copy of this file takes: what it really holds on the disk, never more than its length.
    (A disk image 8 GiB long with 200 MB written into it needs 200 MB.)"""
    return min(st.st_size, st.st_blocks * 512)


def _data_spans(fd, size, off=0):
    """The stretches of fd from off up to size that hold data, as (start, end); all of it where the disk cannot say."""
    spans = []
    while off < size:
        try:
            d = os.lseek(fd, off, os.SEEK_DATA)
        except OSError as e:
            if e.errno == errno.ENXIO:
                break                          # nothing but emptiness from here to the end
            spans.append((off, size))          # this disk cannot say where the data is: all the rest
            break
        if d >= size:
            break
        try:
            h = min(os.lseek(fd, d, os.SEEK_HOLE), size)
        except OSError:
            h = size
        if h <= d:                             # it changed under us: take the rest as it comes
            h = size
        spans.append((d, h))
        off = h
    return spans


def _empty_range(fd, off, n):
    """Make this stretch of an existing file read as empty, giving its room back where the disk can.  Where it
    cannot punch a hole (ext2, ext3, vfat), zeros are written only over what holds data: a hole there already reads
    as empty, and writing zeros into it would take room the go-back has not counted (gate, 29 Nov)."""
    end = min(off + n, os.fstat(fd).st_size)
    if end <= off:
        return                                 # past its end: setting the length afterwards does it
    if libc.fallocate(fd, FALLOC_FL_PUNCH_HOLE | FALLOC_FL_KEEP_SIZE, off, end - off) == 0:
        return
    z = bytes(1 << 20)
    for d, h in _data_spans(fd, end, off):
        while d < h:
            d += os.pwrite(fd, z[:min(len(z), h - d)], d)


def free_room(fd):
    """The room free on fd's disk, in bytes, as an ordinary write may use it (ext4 keeps some back even from root)."""
    v = os.fstatvfs(fd)
    return v.f_bavail * v.f_frsize


def _merge_runs(runs):
    """Runs of whole numbers (first, last), inclusive, sorted and joined where they touch or overlap."""
    out = []
    for a, b in sorted(runs):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def map_blocks(runs, bs):
    """How many blocks of block numbers an ext2/ext3 file keeps when its data sits in these runs of its blocks
    (first, last), inclusive.  The inode holds 12 block numbers; a block of bs bytes holds p = bs/4 more.  Block 12 on
    needs the one single-indirect block; block 12+p on the double-indirect block and one second-level block for every
    p blocks; block 12+p+p^2 on the triple-indirect block, a second-level block for every p^2 and a third-level one for
    every p.  Counted exactly, not as a share of the data (gate 29 Nov: on 1 KB blocks a file growing past block 268
    took the double-indirect block and its first second-level block that need//256 missed, and was left part way)."""
    p = bs // 4
    D = 12 + p
    T = D + p * p
    E = T + p * p * p
    n = 0
    for lo, hi, u in ((12, D, p), (D, T, p * p), (D, T, p), (T, E, p ** 3), (T, E, p * p), (T, E, p)):
        ids = [((max(a, lo) - lo) // u, (min(b, hi - 1) - lo) // u) for a, b in runs if b >= lo and a < hi]
        n += sum(y - x + 1 for x, y in _merge_runs(ids))
    return n


def _block_runs(spans, bs):
    return [(d // bs, (h - 1) // bs) for d, h in spans if h > d]


EXT4_EXTENTS_FL = 0x00080000
FS_IOC_GETFLAGS = 0x80000000 | (ctypes.sizeof(ctypes.c_long) << 16) | (ord("f") << 8) | 1
EXT_MAX_LEN = 32767                    # blocks one ext4 extent holds at most (32767 unwritten, 32768 written)


def _has_extents(fd):
    """Does fd's file keep its block records as an ext4 extent tree (inode flag EXTENTS_FL)?  False where the
    disk has no such flags (tmpfs, vfat) or keeps block numbers (ext2, ext3)."""
    try:
        b = bytearray(8)
        fcntl.ioctl(fd, FS_IOC_GETFLAGS, b, True)
        return bool(struct.unpack_from("=I", b)[0] & EXT4_EXTENTS_FL)
    except OSError:
        return False


def extent_blocks(runs, bs):
    """How many blocks an ext4 file's extent tree keeps outside its inode when its data sits in these runs of its
    blocks (first, last), inclusive.  One extent for each run (a run longer than EXT_MAX_LEN blocks takes more).
    The inode holds 4 entries; past 4 extents they go to leaf blocks of (bs-12)/12 entries each, and past 4 leaves
    their index entries go to index blocks of the same size, and so on up.  Counted from the number of runs as
    the file is laid out by offset, so a disk that splits one run into pieces (no room in one place) can take more
    (gate 29 Nov: a fragmented ext4 file, about 200 data stretches on 1 KB blocks, took 3 leaf blocks for its copy
    that copy_room left out, so the preview said it fits and the go-back then named it)."""
    e = sum(-(-(b - a + 1) // EXT_MAX_LEN) for a, b in _merge_runs(runs))
    per = max(1, (bs - 12) // 12)
    n = 0
    while e > 4:
        e = -(-e // per)
        n += e
    return n


EXT_SIM_MAX = 200000                   # extents extent_growth follows one by one (past it: nodes a quarter full)


def _ext_starts(runs):
    """The first block of every extent these runs (merged) take: one per run, more for a run over EXT_MAX_LEN."""
    return [a + k * EXT_MAX_LEN for a, b in runs for k in range(-(-(b - a + 1) // EXT_MAX_LEN))]


def _hold_gaps(old, new):
    """The stretches of new (merged runs, (first, last) inclusive) that old does not cover: what the hold fills."""
    gaps = []
    for a, b in new:
        x = a
        for c, d in old:
            if d < x:
                continue
            if c > b:
                break
            if c > x:
                gaps.append((x, c - 1))
            x = max(x, d + 1)
            if x > b:
                break
        if x <= b:
            gaps.append((x, b))
    return gaps


def _tree_follow(old, gaps, bs, pieces):
    """Follow an ext4 extent tree (see extent_growth) from the extents of old, built in order, as extents start at
    each of gaps: one extent per gap (pieces False), or one per block of each gap (pieces True).  -> (blocks the
    tree gained, its levels below the inode after, the entries in the inode after), or None past EXT_SIM_MAX extents."""
    before = _ext_starts(old)
    n = sum(b - a + 1 for a, b in gaps) if pieces else len(_ext_starts(gaps))
    if len(before) + n > EXT_SIM_MAX:
        return None
    t = _ExtTree(max(1, (bs - 12) // 12))
    for s in before:
        t.add(s)
    was = t.blocks
    for s in ((x for a, b in gaps for x in range(a, b + 1)) if pieces else _ext_starts(gaps)):
        t.add(s)
    return t.blocks - was, t.levels(), len(t.root.k)


def extent_growth(old, new, bs):
    """How many blocks an ext4 file's extent tree gains while the go-back holds room over these runs: old, the runs
    that hold data now; new, those and the runs written (both merged, (first, last) inclusive).  reserve's fallocate
    fills each gap of old that new covers, left to right, with an unwritten extent of its own: it cannot join the
    written ones beside it, so a file of 200 extents briefly has 400.  Followed one extent at a time by ext4's own
    rules (fs/ext4/extents.c): the inode holds 4 entries, a block (bs-12)/12; a full leaf splits after the extent
    the new one follows (the entries past it go to a new leaf, so the leaves left behind are far from full), or the
    new one goes first in the next leaf when it follows the leaf's last extent and that leaf has room; a full index
    splits the same way, and with no room up to the inode the tree grows a level.  The tree is never made smaller
    when the write then turns the holes into data and the extents join (gate 29 Nov: a 1 KB file of 200 extents
    went from 3 tree blocks to 16, the go-back's hold took 213 blocks where 200 were counted).
    Near a full disk the free room is in pieces (the hold's own one-block fills cut it up), so a gap longer than one
    block, the room past the file's end above all, can be held as many extents: each block of such a gap is followed
    as an extent of its own (measured, 30 Nov: 4 KB, a file of 1500 blocks with data in every 3rd grown to 1800, one
    block free past the count: the 300 blocks past its end were held as 2-block pieces, 1030 extents where 1000 were
    followed, one leaf more than counted, the hold ran out and the go-back named the file).  And one split more than
    followed, all the way up the tree (one block for each level below the inode; with all of it in the inode, one
    block only where 2 more extents would not fit there), for what the write's own
    conversions can add (gate 29 Nov, on the Pi: a punched 4 KB file came out one block over the count).  So it can
    count more than the hold takes: never fewer.  Past EXT_SIM_MAX extents: nodes a quarter full, the pieces in
    leaves half full."""
    gaps = _hold_gaps(old, new)
    if not gaps:
        return 0
    got = _tree_follow(old, gaps, bs, True)
    if got is None:                            # too many to follow: nodes a quarter full, a level's margin each,
        per = max(1, (bs - 12) // 12)          # and the pieces past one per gap in leaves half full
        e, q, n = len(_ext_starts(old)) + len(_ext_starts(gaps)), max(1, per // 4), 0
        while e > 4:
            e = -(-e // q)
            n += 1 + e
        n += -(-max(0, sum(b - a + 1 for a, b in gaps) - len(_ext_starts(gaps))) // max(1, per // 2))
        return max(0, n - extent_blocks(old, bs))
    grew, levels, inode = got
    return grew + (levels or (1 if inode + 2 > 4 else 0))   # all in the inode: a block only if the write's two
                                                            # extra pieces of a conversion could push it out


class _ExtNode:
    __slots__ = ("leaf", "k", "c")

    def __init__(self, leaf):
        self.leaf, self.k, self.c = leaf, [], []


class _ExtTree:
    """An ext4 extent tree as extent_growth follows it: the first block of each extent, in leaves and index blocks;
    blocks counts the blocks outside the inode."""

    def __init__(self, per):
        self.per, self.root, self.blocks = per, _ExtNode(True), 0

    def _cap(self, n):
        return 4 if n is self.root else self.per

    def levels(self):
        """How many levels of blocks the tree has below the inode (0: all its extents sit in the inode)."""
        n, k = self.root, 0
        while not n.leaf:
            n, k = n.c[0], k + 1
        return k

    def _path(self, b):
        p, n = [], self.root
        while True:
            i = max(0, bisect.bisect_right(n.k, b) - 1)
            p.append((n, i))
            if n.leaf:
                return p
            n = n.c[i]

    def add(self, b):
        while True:
            p = self._path(b)
            leaf = p[-1][0]
            if len(leaf.k) < self._cap(leaf):
                bisect.insort(leaf.k, b)
                return
            if leaf.k and b > leaf.k[-1]:      # it follows this leaf's last extent: the next leaf, if it has room
                for lvl in range(len(p) - 2, -1, -1):
                    n, j = p[lvl]
                    if j + 1 < len(n.c):
                        m, q = n.c[j + 1], [(n, j + 1)]
                        while not m.leaf:
                            q.append((m, 0))
                            m = m.c[0]
                        if len(m.k) < self.per:
                            m.k.insert(0, b)
                            for nn, jj in reversed(q):     # its first block moved: the index entries above follow
                                nn.k[jj] = b
                                if jj:
                                    break
                            return
                        break
            at = len(p) - 1
            while at > 0 and len(p[at][0].k) >= self._cap(p[at][0]):
                at -= 1
            if at < len(p) - 1 and len(p[at][0].k) < self._cap(p[at][0]):
                self._split(p, at, b)
            else:
                self._grow()

    def _split(self, p, at, b):
        depth = len(p) - 1
        leaf = p[depth][0]
        pe = max(0, bisect.bisect_right(leaf.k, b) - 1)
        if pe != len(leaf.k) - 1:
            border, moved = leaf.k[pe + 1], leaf.k[pe + 1:]
            del leaf.k[pe + 1:]
        else:
            border, moved = b, []
        child = _ExtNode(True)
        child.k = moved
        self.blocks += 1
        for lvl in range(depth - 1, at, -1):
            n, j = p[lvl]
            ni = _ExtNode(False)
            self.blocks += 1
            ni.k, ni.c = [border] + n.k[j + 1:], [child] + n.c[j + 1:]
            del n.k[j + 1:]
            del n.c[j + 1:]
            child = ni
        n, j = p[at]
        n.k.insert(j + 1, border)
        n.c.insert(j + 1, child)

    def _grow(self):
        r = self.root
        nb = _ExtNode(r.leaf)
        nb.k, nb.c = r.k, r.c
        self.blocks += 1
        self.root = _ExtNode(False)
        self.root.k, self.root.c = [nb.k[0] if nb.k else 0], [nb]


def room_needed(fd, spans):
    """The new room that writing these stretches into fd takes: the parts of them where fd holds nothing now (a hole,
    or past its end), in whole blocks of its disk, and the disk's own records of them.  Those are counted exactly as
    ext2 and ext3 keep them (map_blocks: the blocks of block numbers the file needs after, less those it has now), and
    for an ext4 file with an extent tree also as it keeps them (extent_growth: the blocks its tree gains while
    reserve's hold fills its holes, which it keeps after; never less than extent_blocks after, less now), the larger
    of the two, and never less than one block's worth for every 256 written (others that keep their records apart).
    Never less than it takes."""
    try:
        bs = os.fstatvfs(fd).f_bsize or 4096
    except OSError:
        bs = 4096
    have = _data_spans(fd, os.fstat(fd).st_size)
    ends = [y for x, y in have]

    def held(b):                               # does block b of fd hold data now?  (by bisect: a file of 30,000
        i = bisect.bisect_right(ends, b * bs)  # stretches took 122 s here when every one was looked at, gate 29 Nov)
        return i < len(have) and have[i][0] < (b + 1) * bs
    need = 0
    for d, h in spans:
        a = d
        for x, y in have[bisect.bisect_right(ends, d):] + [(h, h)]:
            if y <= a:
                continue
            g = min(x, h)
            if g > a:                          # [a, g) holds nothing in fd now
                first, last = a // bs, (g - 1) // bs
                n = last - first + 1
                if held(first):
                    n -= 1
                if last != first and held(last):
                    n -= 1
                need += max(0, n) * bs
            a = max(a, y)
            if a >= h:
                break
    old = _merge_runs(_block_runs(have, bs))
    new = _merge_runs([tuple(r) for r in old] + _block_runs(spans, bs))
    meta = max(0, map_blocks(new, bs) - map_blocks(old, bs))
    if _has_extents(fd):
        meta = max(meta, extent_blocks(new, bs) - extent_blocks(old, bs), extent_growth(old, new, bs))
    meta *= bs
    return need + max(meta, need // 256)


def copy_room(fd, kind=None):
    """The room a separate copy of fd's file takes where it is written as copy_file writes it (only the stretches
    that hold data): those stretches in whole blocks, and the disk's own records of them, counted as room_needed
    a copy of it takes on ext2 and ext3 (kind: the disk's type; map_blocks), on ext4 the blocks of its extent tree
    past the 4 entries its inode holds (extent_blocks), and none elsewhere, where the copy keeps its records in
    the disk's own table (vfat).  Exact, not a floor: the copy
    has no reserve of its own (gate 29 Nov: need_bytes, capped at the file's length, left out the blocks of block
    numbers an ext2 copy over 12 blocks keeps, so the preview said a file fits that the go-back then named)."""
    try:
        bs = os.fstatvfs(fd).f_bsize or 4096
    except OSError:
        bs = 4096
    runs = _merge_runs(_block_runs(_data_spans(fd, os.fstat(fd).st_size), bs))
    need = sum(b - a + 1 for a, b in runs) * bs
    if kind in ("ext2", "ext3"):
        return need + map_blocks(runs, bs) * bs
    if kind == "ext4":
        return need + extent_blocks(runs, bs) * bs
    return need


def sync_slack(fd, kind=None):
    """The room writing the disk out (syncfs) right after the go-back's copy of how a file is now can take beyond
    what copy_room counts for that copy: one block of fd's disk, on ext4 only (kind: the disk's type).  The go-back
    and its preview both write the disk out before their first room count (daemon Undoer.settle), so what a
    program wrote before is in the room free already; this is the copy's own write-out.  Measured on ext4 loop
    disks (gate 30 Nov): with the disk written out first, the go-back needed one block more than counted at one
    value of free room in 1 of 960 go-backs; with that block counted, in none of 2,880.  The cost: where the
    write-out takes nothing, the preview names a file one block of free room early (one block, never a miss).
    Not counted where it was not seen: ext2 and ext3 (no delayed writes: a copy takes its block numbers as it is
    written, and copy_room counts them), vfat, tmpfs (nothing to write out)."""
    if kind != "ext4":
        return 0
    try:
        return os.fstatvfs(fd).f_bsize or 4096
    except OSError:
        return 4096


def write_spans(size, src_fd=None):
    """The stretches of a file that writing `size` bytes into it writes, as reserve counts them: all of it, or with
    src_fd only the stretches that hold data in that copy.  The preview (daemon.DryUndoer._change_room) counts with
    these very stretches and room_needed, so it names the same files the go-back names (gate 29 Nov: it counted only
    how much bigger the file comes back, and said a file fits that the go-back then left as it was)."""
    return [(0, size)] if src_fd is None else _data_spans(src_fd, size)


def reserve(fd, size, src_fd=None):
    """Make sure of the room that writing `size` bytes into fd takes, before a byte of fd changes, so that a full disk
    fails here and not part way through the write (gate case E, 28 Nov: a go-back that wrote a changed file back
    bigger on a nearly full disk left it neither as it was nor as the copy).  With src_fd only the stretches that
    hold data in it count, so a mostly empty copy asks for what it holds, not for its length.  The file's length and
    bytes are not changed.
    First the room is counted (room_needed against free_room): too little raises ENOSPC with nothing touched, on
    every disk.  Then, where the disk can, it is held (fallocate, length kept).  -> True when held; False when this
    disk cannot hold room ahead (ext2, ext3: no fallocate), so the count is all there is: a program that fills the
    disk between the count and the write can still cut that write short.  A hold that fails (ENOSPC, EDQUOT) raises
    OSError after giving back all it took: fd is cut back to its own length, which frees what was held past its end
    on ext4, vfat and tmpfs (gate 29 Nov: a hole punched past the end did not give it back on ext4 or vfat), and
    the holes inside it that the hold filled are punched again (_give_back).
    NOT a promise on btrfs or xfs: a write over a shared (cloned) block there needs new room even after this."""
    spans = write_spans(size, src_fd)
    need, free = room_needed(fd, spans), free_room(fd)
    if need > free:
        raise _no_room(errno.ENOSPC, need, free)
    end = os.fstat(fd).st_size
    holes = _holes_in(fd, spans, end)          # what the hold fills inside the file: given back if it fails
    held = False
    for d, h in spans:
        if libc.fallocate(fd, FALLOC_FL_KEEP_SIZE, d, h - d) != 0:
            err = ctypes.get_errno()
            if err in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
                if held:
                    _give_back(fd, holes, end) # what an earlier stretch held, past the end and in the holes
                return False
            _give_back(fd, holes, end)         # what was held, a failed part included
            raise _no_room(err, need, free)
        held = True
    return True


def _holes_in(fd, spans, end):
    """The stretches of spans before end where fd holds nothing now (its holes the hold will fill)."""
    have, out = _data_spans(fd, end), []
    ends = [y for x, y in have]
    for d, h in spans:
        a, h = d, min(h, end)
        if a >= h:
            continue
        for x, y in have[bisect.bisect_right(ends, d):] + [(h, h)]:
            if y <= a:
                continue
            if min(x, h) > a:
                out.append((a, min(x, h)))
            a = max(a, y)
            if a >= h:
                break
    return out


def _give_back(fd, holes, end):
    """Give back the room a hold took: cut fd back to its length (past its end), and punch out of each hole it filled
    what still reads as empty (an unwritten extent; data written there since is left alone).  Measured 30 Nov, 4 KB
    ext4: a hold over a file with data in every 3rd block ran out of room part way and was cut back to the length
    alone; the 1009 holes it had already filled stayed held, so the go-back said it left the file as it was while
    the file's st_blocks went from 4016 to 12088 and the disk had 1009 blocks less free.  What the hold's splits
    added to the extent tree stays (ext4 never gives tree blocks back): a few blocks, counted by room_needed."""
    os.ftruncate(fd, end)
    left = holes
    while left:                                # a punch can need a block of its own on a disk with none free: the
        again = []                             # ones that could not run go again once others have given room back
        for d, h in left:
            for x, y in _holes_of(fd, d, h):
                if libc.fallocate(fd, FALLOC_FL_PUNCH_HOLE | FALLOC_FL_KEEP_SIZE, x, y - x) != 0:
                    again.append((x, y))
        if len(again) >= len(left):
            break
        left = again


def _holes_of(fd, d, h):
    """The stretches of [d, h) of fd that hold nothing now: read as empty (an unwritten extent), or hold only zeros
    (ext4 that runs out of room part way through a hold writes zeros into some of the holes it filled and keeps them
    as data, measured 30 Nov: 29 of 500).  Called only on stretches that were holes before the hold, so zeros there
    are the hold's own."""
    out, a = [], d
    for x, y in _data_spans(fd, h, d) + [(h, h)]:
        if x > a:
            out.append((a, x))
        while x < y:                           # data there now: the hold's zeros?  in pieces of 1 MB at most
            n = min(y - x, 1 << 20)
            if os.pread(fd, n, x).count(0) != n:
                break
            out.append((x, x + n))
            x += n
        a = max(a, y)
    return out


def _no_room(err, need, free):
    """The OSError reserve raises, carrying the room it counted and the room it saw free (.need, .free), so the
    words a person reads name the same numbers the count used (gate 29 Nov)."""
    ex = OSError(err, os.strerror(err))
    ex.need, ex.free = need, free
    return ex


def _copy_range(src_fd, dst_fd, off, end, progress):
    while off < end:
        try:
            n = os.copy_file_range(src_fd, dst_fd, min(end - off, 64 << 20), off, off)
        except OSError as e:
            if e.errno in (errno.EXDEV, errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
                n = os.pwrite(dst_fd, os.pread(src_fd, min(end - off, 4 << 20), off), off)
            else:
                raise
        if n == 0:
            break
        off += n
        if progress:
            progress(off)
    return off


def copy_file(src_fd, dst_fd, size, progress=None, punch=False):
    """Real byte copy, in the kernel: the honest cost on a filesystem with no copy-on-write.
    Only the stretches that hold data are copied, so a mostly empty file costs what is in it, not its length.
    punch: the target already has content (an old version put back in place), so its stretches that are empty in
    the source are emptied too.  The target ends up at least as long as what was copied.
    src_fd must be ours alone: its read position is moved."""
    off = 0
    holes = True
    while off < size:
        d, h = off, size
        if holes:
            try:
                d = min(os.lseek(src_fd, off, os.SEEK_DATA), size)
            except OSError as e:
                if e.errno == errno.ENXIO:
                    d = size                   # nothing but emptiness from here to the end
                else:
                    holes = False              # this disk cannot say where the data is: copy every byte
        if d > off and punch:
            _empty_range(dst_fd, off, d - off)
        if d >= size:
            off = size
            break
        if holes:
            try:
                h = min(os.lseek(src_fd, d, os.SEEK_HOLE), size)
            except OSError:
                h = size
            if h <= d:                         # it changed under us: take the rest as it comes
                h = size
        got = _copy_range(src_fd, dst_fd, d, h, progress)
        off = got
        if got < h:
            break                              # the source ended early
    if os.fstat(dst_fd).st_size < off:
        os.ftruncate(dst_fd, off)
    return off


libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
libc.statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]


libc.syncfs.argtypes = [ctypes.c_int]


def syncfs(fd):
    """Push everything not yet written on this disk out to it."""
    libc.syncfs(fd)


def die_with_parent(sig=9):
    """Ask the kernel to kill this process when its parent goes away (PR_SET_PDEATHSIG)."""
    libc.prctl(1, sig, 0, 0, 0)


def queued_bytes(fd):
    """Exact number of bytes waiting to be read on fd (FIONREAD). Measured exact for fanotify: probe P9c."""
    b = bytearray(4)
    fcntl.ioctl(fd, 0x541B, b)
    return struct.unpack("i", b)[0]


def btime(fd):
    """When the file was born, from the filesystem's own stamp (statx). None where there is none."""
    buf = ctypes.create_string_buffer(256)
    if libc.statx(fd, b"", AT_EMPTY_PATH, 0x800, buf) < 0:
        return None
    if not struct.unpack_from("<I", buf, 0)[0] & 0x800:
        return None
    sec, nsec = struct.unpack_from("<qI", buf, 80)
    return sec + nsec / 1e9


def parse_events(buf):
    """Yield (mask, fd, pid, infos) for each fanotify event in buf.
    infos: list of (info_type, fsid(8 bytes), handle bytes [type+f_handle], name or None)."""
    for _off, mask, fd, pid, infos in parse_events_at(buf):
        yield mask, fd, pid, infos


def parse_events_at(buf):
    """parse_events, each event with the place in buf it starts at first: (offset, mask, fd, pid, infos)."""
    off, n = 0, len(buf)
    while off + META.size <= n:
        ev_len, vers, _r, meta_len, mask, fd, pid = META.unpack_from(buf, off)
        if ev_len < META.size:
            break
        infos, p, end = [], off + meta_len, off + ev_len
        while p + 4 <= end:
            itype, _pad, ilen = struct.unpack_from("<BBH", buf, p)
            if ilen < 4:
                break
            if itype in (INFO_FID, INFO_DFID_NAME, INFO_DFID, INFO_OLD_DFID_NAME, INFO_NEW_DFID_NAME):
                fsid = bytes(buf[p + 4:p + 12])
                hb, htype = struct.unpack_from("<Ii", buf, p + 12)
                h = struct.pack("<i", htype) + bytes(buf[p + 20:p + 20 + hb])
                name = None
                if itype in (INFO_DFID_NAME, INFO_OLD_DFID_NAME, INFO_NEW_DFID_NAME):
                    raw = bytes(buf[p + 20 + hb:p + ilen])
                    name = os.fsdecode(raw.split(b"\0", 1)[0])
                infos.append((itype, fsid, h, name))
            p += ilen
        yield off, mask, fd, pid, infos
        off += ev_len


MNT_DETACH, UMOUNT_NOFOLLOW = 2, 8


def _mnt_id(fd):
    """The id of the mount an open fd is on, as /proc/self/mountinfo numbers mounts."""
    with open("/proc/self/fdinfo/%d" % fd) as f:
        for ln in f:
            if ln.startswith("mnt_id:"):
                return int(ln.split()[1])
    raise OSError(errno.ENOENT, "no mnt_id for fd %d" % fd)


def _mounts():
    """/proc/self/mountinfo -> {mount id: (parent id, mount point (bytes), fs type, source)}."""
    rows = {}
    with open("/proc/self/mountinfo", "rb") as f:
        for ln in f:
            a = ln.split()
            i = a.index(b"-")
            at = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), a[4])
            rows[int(a[0])] = (int(a[1]), at, a[i + 1], a[i + 2])
    return rows


def covers(cfd, sfd):
    """Is the mount whose top folder cfd has open a cover of ours (tmpfs, source "scriptkitty") sitting on the very
    folder sfd has open, perhaps over other covers of ours on that same folder?  Read from /proc/self/mountinfo: the
    cover's parent mount and the folder it is mounted on, walked down to sfd's own mount and sfd's own folder."""
    rows, at, base, mid = _mounts(), os.readlink(b"/proc/self/fd/%d" % sfd), _mnt_id(sfd), _mnt_id(cfd)
    for _ in range(16):
        r = rows.get(mid)
        if not r or r[1] != at or r[2] != b"tmpfs" or r[3] != b"scriptkitty":
            return False
        if r[0] == base:
            return True
        mid = r[0]
    return False


def _cover_fd(path, sfd=None):
    """The top folder of the mount at path, opened without following a link there (O_PATH).  sfd: it must be a
    cover of ours over the folder sfd has open (covers), or OSError(EPERM) and nothing is left open."""
    cfd = os.open(path, O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if sfd is not None and not covers(cfd, sfd):
            raise OSError(errno.EPERM, "%s is not a cover of ours over the store folder held open" % path)
    except BaseException:
        os.close(cfd)
        raise
    return cfd


def mount_tmpfs_over(path, note=None, fd=None):
    """Cover a directory with a read-only mount so nothing can reach what is underneath by path.  note: a short
    text left readable in the cover (README.txt), so whoever finds the folder learns what it is; if that cannot
    be set up, the cover is the old empty, unreadable one.
    fd: that directory, already open (the store gate's should-fix, 28 Nov: the cover went on by path, so a link
    swapped in at path after the store was opened got the cover, and the store did not).  The cover is then put on
    /proc/self/fd/<fd>, which mount resolves to the folder that fd has open, whatever path leads to by now; the note
    is written only through a cover checked to sit on that folder (covers).  If path no longer leads to the cover,
    the cover stays on the store (it still hides it), with no note in it."""
    p = os.fsencode(path)
    at = p if fd is None else b"/proc/self/fd/%d" % fd
    if note and libc.mount(b"scriptkitty", at, b"tmpfs", 2 | 4 | 8, b"size=16k,mode=555") == 0:   # NOSUID|NODEV|NOEXEC
        try:
            cfd = _cover_fd(path, fd)
        except OSError:
            if fd is not None:
                return
            cfd = None
        if cfd is not None:
            top = b"/proc/self/fd/%d" % cfd
            try:
                w = os.open("README.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444, dir_fd=cfd)
                try:
                    os.write(w, note.encode())
                finally:
                    os.close(w)
                if libc.mount(b"scriptkitty", top, b"tmpfs", 32 | 1 | 2 | 4 | 8, b"size=16k") == 0:  # MS_REMOUNT, read-only
                    return
            except OSError:
                pass
            libc.umount2(top, MNT_DETACH)
            os.close(cfd)
        else:
            libc.umount2(p, MNT_DETACH | UMOUNT_NOFOLLOW)
    if libc.mount(b"scriptkitty", at, b"tmpfs", 1 | 2 | 4 | 8, b"size=4k,mode=000") < 0:  # RO|NOSUID|NODEV|NOEXEC
        _err("mount")


def umount(path, fd=None):
    """Take the mount at path off (MNT_DETACH), never following a link at path's last part (UMOUNT_NOFOLLOW).
    fd: the store folder, already open, that the mount must be a cover of ours over (covers); anything else at
    path, a link swapped in there included: OSError(EPERM) or the open's own error, and nothing is taken off."""
    if fd is None:
        if libc.umount2(os.fsencode(path), MNT_DETACH | UMOUNT_NOFOLLOW) < 0:
            _err("umount")
        return
    cfd = _cover_fd(path, fd)
    try:
        if libc.umount2(b"/proc/self/fd/%d" % cfd, MNT_DETACH) < 0:
            _err("umount")
    finally:
        os.close(cfd)


CLONE_NEWNS, MS_REC, MS_PRIVATE = 0x00020000, 16384, 1 << 18

# covered_dirs reads the folders under mount points in a helper process of its own: a fresh Python started from
# this one's interpreter (subprocess: the new program replaces the copy at once), never a fork of this process that
# keeps running.  A forked copy of a large service shares its memory only until the service touches its objects
# again (every reference count is a write), and then each touched page is copied: measured, a 771 MB process and
# its fork ended at 754 + 753 MB.  The helper is single-threaded and starts small, so it can make the mount
# namespace (unshare(CLONE_NEWNS) is refused to a process with other threads) without counting twice.
# The paths go in on its command line, the answer comes back on its standard output (pickle, protocol below).
# The parent never waits on it unbounded: after COVERED_WAIT seconds it kills the helper, reaps it, and answers {}
# (the walk then counts the names in mount_points_unlearned).  After a hang it answers {} at once for
# COVERED_BACKOFF seconds, so a folder-move scan that asks again does not wait again each time.
COVERED_WAIT = 10.0
COVERED_BACKOFF = 300.0
COVERED_PROTO = 4
_covered_stuck_until = 0.0
_covered_child_hook = None          # checks only: Python source text the helper runs first (a row makes it hang)
_COVERED_HELPER = ("import sys\n"
                   "sys.path.insert(0, sys.argv[1])\n"
                   "import sysx\n"
                   "sysx._covered_child(sys.argv[2], sys.argv[3:])\n")


def _covered_child(hook, paths):
    """The helper's side of covered_dirs: run the hook (if any), make a private mount namespace, take the mounts at
    paths off, and write [(index, handle, os.stat_result, {xattr name: value})] for the folders to fd 1."""
    if hook:
        exec(hook, {"__name__": "covered_hook"})
    out = []
    if libc.unshare(CLONE_NEWNS) == 0 and libc.mount(b"none", b"/", None, MS_REC | MS_PRIVATE, None) == 0:
        for p in paths:
            bp = os.fsencode(p)
            for _ in range(64):                  # mounted there more than once: each comes off in turn
                if libc.umount2(bp, MNT_DETACH | UMOUNT_NOFOLLOW) != 0:
                    break
        for i, p in enumerate(paths):
            try:
                st = os.lstat(p)
                if not _st.S_ISDIR(st.st_mode):
                    continue
                xa = {}
                try:
                    for a in os.listxattr(p, follow_symlinks=False):
                        xa[a] = os.getxattr(p, a, follow_symlinks=False)
                except OSError:
                    pass
                out.append((i, handle_of(path=p), st, xa))
            except OSError:
                pass
    data = memoryview(pickle.dumps(out, protocol=COVERED_PROTO))
    while data:
        data = data[os.write(1, data):]


def covered_dirs(paths, friends=None):
    """The folder each mount point in paths covers -> {path: (handle, os.stat_result, {xattr name: value})}, for
    folders only.  While a mount sits on it, a folder's path and its handle both lead to the mount's top, so it is
    read in a helper process with a mount namespace of its own (made private first, so nothing it does reaches this
    one), where the mounts are taken off.  This process's mounts are never touched.  {} where no namespace can be
    made (not root, or not allowed here), or where the helper gave no answer in COVERED_WAIT seconds (it is killed):
    the caller then learns nothing about these folders.  friends: a set the helper's pid is in while it runs (the
    service answers its opens at once)."""
    global _covered_stuck_until
    paths = sorted(set(paths), key=len)          # outer mounts first: taking one off takes off what is inside it
    if not paths:
        return {}
    if time.monotonic() < _covered_stuck_until:
        return {}
    hook = _covered_child_hook
    argv = [os.fsencode(sys.executable or "/usr/bin/python3"), b"-I", b"-S", b"-B", b"-c", _COVERED_HELPER.encode(),
            os.fsencode(os.path.dirname(os.path.abspath(__file__))), (hook or "").encode()]
    argv += [os.fsencode(p) for p in paths]
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd="/", close_fds=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    if friends is not None:
        friends.add(proc.pid)
    r = proc.stdout.fileno()
    got, done = [], False
    end = time.monotonic() + COVERED_WAIT
    try:
        pl = select.poll()                       # never select: it fails on descriptor numbers past 1023
        pl.register(r, select.POLLIN | select.POLLHUP | select.POLLERR)
        while True:
            left = end - time.monotonic()
            if left <= 0 or not pl.poll(max(1, int(left * 1000))):
                break                            # no answer in time: the helper is stuck (or very slow)
            b = os.read(r, 1 << 16)
            if not b:
                done = True
                break
            got.append(b)
    finally:
        proc.stdout.close()
        if not done:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait()                          # after SIGKILL this returns at once: the helper cannot block it
        except ChildProcessError:
            pass
        if friends is not None:
            friends.discard(proc.pid)
    if not done:
        _covered_stuck_until = time.monotonic() + COVERED_BACKOFF
        return {}
    try:
        rows = pickle.loads(b"".join(got)) if got else []
        return {paths[i]: (h, st, xa) for i, h, st, xa in rows}
    except Exception:
        return {}
