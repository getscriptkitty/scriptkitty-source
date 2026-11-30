"""lock-overwrite-real.py: a go-back's write in place into a real NTFS file that another process holds part of (a
byte-range lock), on Windows. Run with ScriptKitty's embedded Python, as an administrator:
    python lock-overwrite-real.py <folder holding win.py> <work folder>
Needs no service. A second process opens each target and locks bytes with msvcrt.locking (LockFile), then holds it.
Rows, each written as ok or FAIL with what the file holds after:
  r1 InProfile write in place (the go-back's path under a watched root), lock from byte 0: refused, file as it was.
  r2 Platform.overwrite (outside every root), lock from byte 0: refused, file as it was.
  r3 InProfile, a 2 MiB file locked from 1 MiB: refused, the words say partly written.
  r4 CONTROL, the cut to nothing that the old code did first (SetEndOfFile 0) under the same lock: if it is refused too,
     the old code never emptied a locked file on this Windows and rows r1 r2 prove nothing here; say so.
Exit 0 only when r1 r2 r3 pass and r4 shows the cut goes through."""
import os
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
import win  # noqa: E402

work = os.path.abspath(sys.argv[2])
os.makedirs(work, exist_ok=True)
LOCKER = r'''
import msvcrt, sys, time
f = open(sys.argv[1], 'r+b')
f.seek(int(sys.argv[2]))
msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, int(sys.argv[3]))
print('locked', flush=True)
time.sleep(60)
'''


def mk(name, data):
    p = os.path.join(work, name)
    with open(p, 'wb') as f:
        f.write(data)
    return p


def rd(p):
    with open(p, 'rb') as f:
        return f.read()


def held(p, start, length):
    q = subprocess.Popen([sys.executable, '-c', LOCKER, p, str(start), str(length)], stdout=subprocess.PIPE, text=True)
    line = q.stdout.readline().strip()
    if line != 'locked':
        q.kill()
        raise SystemExit('the locker could not lock %s: %r' % (p, line))
    return q


plat = win.Platform()
ip = win.InProfile(plat, work, admin=True)
res = {}
NOW, OLD = b'WHAT-IS-THERE-NOW\r\n' * 4, b'OLD-VERSION\r\n'

for row, how in (('r1', 'inprofile'), ('r2', 'plain')):
    dst, src = mk(row + '.txt', NOW), mk(row + '.old', OLD)
    q = held(dst, 0, 1 << 30)
    try:
        ok, why = (ip.overwrite if how == 'inprofile' else plat.overwrite)(src, dst)
    finally:
        q.kill()
        q.wait()
    after = rd(dst)
    res[row] = (not ok and after == NOW, 'said %s (%s), holds %d bytes, as it was: %s' % (ok, why, len(after), after == NOW))

big = 1 << 20
dst, src = mk('r3.bin', b'N' * (2 * big)), mk('r3.old', b'O' * (2 * big + 10))
q = held(dst, big, 1 << 30)
try:
    ok, why = ip.overwrite(src, dst)
finally:
    q.kill()
    q.wait()
res['r3'] = (not ok and 'partly written' in why, 'said %s (%s), holds %d bytes' % (ok, why, os.path.getsize(dst)))

dst = mk('r4.txt', NOW)
q = held(dst, 0, 1 << 30)
try:
    try:
        with open(dst, 'r+b') as f:
            f.truncate(0)
        cut = True
        err = ''
    except OSError as e:
        cut, err = False, '%s %s' % (getattr(e, 'winerror', ''), e)
finally:
    q.kill()
    q.wait()
res['r4'] = (cut, 'the cut to nothing under the lock %s %s; file holds %d bytes' % (
    'went through' if cut else 'was refused', err, os.path.getsize(dst)))

for row in ('r1', 'r2', 'r3', 'r4'):
    good, words = res[row]
    print('%s %-4s %s' % (row, 'ok' if good else 'FAIL', words))
if not res['r4'][0]:
    print('r4: this Windows refuses the cut under a byte-range lock, so the old code did not empty the file here; '
          'r1 r2 are no-regression rows only on this machine')
sys.exit(0 if all(res[r][0] for r in ('r1', 'r2', 'r3', 'r4')) else 1)
