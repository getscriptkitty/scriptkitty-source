#!/usr/bin/env python3
"""A file put back on Windows keeps its old creation time and last-access time (site/limits.html, Windows).

Before: InProfile._copy set only last-access and last-write on the file it wrote, so a file that came back got a new
creation time; and the check of what a put-back wrote (InProfile.digest, a SHA-256 read) then moved its last-access
time to now, as NTFS does on a read. Now _NtAt.times reads the creation time too and _NtAt.set_times writes it, and
the check reads the put-back file through a 'read-quiet' handle: on Windows LastAccessTime -1 (not updated for that
handle), here O_NOATIME. The _NtAt rows run its code with ctypes structures and a recorded NtSetInformationFile, since
the Pi has no Windows; the last row reads a real file on the Pi's own disk.
Rows: n1 n2 n3 n4 c1 c2 p1 p2 (p2 NOT COVERED where the disk never moves last-access times, with its CONTROL)."""
import ctypes
import hashlib
import importlib.util
import os
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('win', os.path.join(HERE, '..', '..', 'skd', 'win.py'))
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)
EPOCH = 116444736000000000
ok = fail = nc = 0


def row(name, cond, why=''):
    global ok, fail
    if cond:
        ok += 1
        print('ok    %s' % name)
    else:
        fail += 1
        print('FAIL  %s %s' % (name, why))


class BASIC(ctypes.Structure):
    _fields_ = [('CreationTime', ctypes.c_longlong), ('LastAccessTime', ctypes.c_longlong),
                ('LastWriteTime', ctypes.c_longlong), ('ChangeTime', ctypes.c_longlong), ('FileAttributes', ctypes.c_ulong)]


def nt(refuse_attr=False):
    """An _NtAt whose calls into Windows are recorded: _open returns 7, _set keeps a copy of what it was given."""
    at = win._NtAt.__new__(win._NtAt)
    at.c, at.BASIC = ctypes, BASIC
    at.opened, at.sets = [], []

    def _open(parent, name, access, share, disp, opts, attrs=0, sync=True):
        if refuse_attr and access & at.FILE_WRITE_ATTRIBUTES:
            raise PermissionError(13, 'Access is denied')
        at.opened.append(access)
        return 7
    at._open = _open
    at._check = lambda h, d: h
    at._set = lambda h, cls, info: at.sets.append((cls, BASIC.from_buffer_copy(info))) or 0
    return at


# n1: set_times with a creation time writes CreationTime; without one leaves it 0 (as it is)
at = nt()
at.set_times(7, 1_600_000_000_000_000_000, 1_600_000_100_000_000_000, 1_500_000_000_000_000_000)
at.set_times(7, 1_600_000_000_000_000_000, 1_600_000_100_000_000_000)
b1, b2 = at.sets[0][1], at.sets[1][1]
row('n1_set_creation', b1.CreationTime == 1_500_000_000_000_000_000 // 100 + EPOCH and b2.CreationTime == 0
    and b1.LastWriteTime == 1_600_000_100_000_000_000 // 100 + EPOCH, (b1.CreationTime, b2.CreationTime))


# n2: times reads the creation time (FILE_BASIC_INFO from GetFileInformationByHandleEx)
class K:
    def GetFileInformationByHandleEx(self, h, cls, ref, size):
        b = ctypes.cast(ref, ctypes.POINTER(BASIC)).contents
        b.CreationTime, b.LastAccessTime, b.LastWriteTime = EPOCH + 10, EPOCH + 30, EPOCH + 20
        return 1


at = nt()
at.k = K()
row('n2_times_creation', at.times(7) == (3000, 2000, 1000), at.times(7))

# n3: a quiet read asks to write attributes and sets LastAccessTime -1 on its handle
at = nt()
h = at.open_file(9, 'a.txt', 'read-quiet')
row('n3_quiet_handle', h == 7 and at.opened and at.opened[0] & at.FILE_WRITE_ATTRIBUTES and len(at.sets) == 1
    and at.sets[0][1].LastAccessTime == -1 and at.sets[0][1].LastWriteTime == 0 and at.sets[0][1].CreationTime == 0,
    (at.opened, [s[1].LastAccessTime for s in at.sets]))

# n4: refused the right to write attributes, it is a plain read (no time set)
at = nt(refuse_attr=True)
h = at.open_file(9, 'a.txt', 'read-quiet')
row('n4_quiet_falls_back', h == 7 and at.opened == [at.FILE_READ_DATA | at.FILE_READ_ATTRIBUTES | at.SYNCHRONIZE]
    and not at.sets, (at.opened, len(at.sets)))


class Rec(win._PosixAt):
    """The Pi's backend, recording opens and set_times, with times() answering a creation time as _NtAt does."""
    def __init__(self):
        super().__init__()
        self.hows, self.set = [], []

    def open_file(self, fd, name, how):
        self.hows.append(how)
        return super().open_file(fd, name, how)

    def times(self, h):
        t = super().times(h)
        return None if t is None else (t[0], t[1], 1_400_000_000_000_000_000)

    def set_times(self, h, atime_ns, mtime_ns, created_ns=None):
        self.set.append((atime_ns, mtime_ns, created_ns))
        return super().set_times(h, atime_ns, mtime_ns, created_ns)


base = os.environ.get('SK_SCRATCH') or tempfile.gettempdir()
top = tempfile.mkdtemp(prefix='sk-oldtimes-', dir=base)
home = os.path.join(top, 'home')
snap = os.path.join(top, 'snap', 'home')
os.makedirs(home)
os.makedirs(snap)
with open(os.path.join(snap, 'a.txt'), 'wb') as f:
    f.write(b'old version\n' * 100)
old_a, old_m = 1_500_000_000_000_000_000, 1_500_000_500_000_000_000
os.utime(os.path.join(snap, 'a.txt'), ns=(old_a, old_m))

# c1: a put-back from a shadow copy carries the old version's creation time to the file it writes
rec = Rec()
ip = win.InProfile(win.Platform.__new__(win.Platform), home, at=rec)
src = os.path.join(top, 'snap', 'home', 'a.txt')
ip._shadow[src] = (snap, os.path.join(home, 'a.txt'))
dst = os.path.join(home, '.sk-back-a.txt-1')
ip._copy(src, dst, True)
row('c1_copy_keeps_creation', rec.set and rec.set[-1] == (old_a, old_m, 1_400_000_000_000_000_000), rec.set)

# c2: written in place (not create), times are left alone, as before
rec.set.clear()
ip._copy(src, dst, False)
row('c2_overwrite_unchanged', rec.set == [], rec.set)

# p1: the check reads a live file quietly, a shadow copy's version plainly
rec.hows.clear()
ip.digest(dst)
ip.digest(src)
row('p1_digest_quiet_live_only', rec.hows == ['read-quiet', 'read'], rec.hows)

# p2: on the Pi's own disk the check leaves the last-access time where the put-back set it
live = os.path.join(home, 'b.txt')
with open(live, 'wb') as f:
    f.write(b'x' * 4096)
day = 3 * 86400 * 10**9
os.utime(live, ns=(time.time_ns() - day, time.time_ns() - 2 * day))     # older than its write: relatime moves it
ctl = os.path.join(home, 'c.txt')
with open(ctl, 'wb') as f:
    f.write(b'x' * 4096)
os.utime(ctl, ns=(time.time_ns() - day, time.time_ns() - 2 * day))
a0 = os.stat(ctl).st_atime_ns
with open(ctl, 'rb') as f:
    f.read()
moved = os.stat(ctl).st_atime_ns != a0
if not moved:
    nc += 1
    print('NOT COVERED  p2_digest_keeps_access (CONTROL: a plain read does not move last-access times on this disk)')
else:
    print('ok    CONTROL: a plain read moved c.txt last-access time')
    a1 = os.stat(live).st_atime_ns
    d = win.InProfile(win.Platform.__new__(win.Platform), home, at=win._PosixAt()).digest(live)
    row('p2_digest_keeps_access', d == hashlib.sha256(b'x' * 4096).hexdigest() and os.stat(live).st_atime_ns == a1,
        (a1, os.stat(live).st_atime_ns))

if not os.environ.get('SK_KEEP_SCRATCH'):
    import shutil
    shutil.rmtree(top, ignore_errors=True)
print('%d ok, %d FAIL%s' % (ok, fail, ', %d NOT COVERED' % nc if nc else ''))
sys.exit(1 if fail else 0)
