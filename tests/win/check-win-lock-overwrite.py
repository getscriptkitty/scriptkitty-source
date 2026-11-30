#!/usr/bin/env python3
"""A go-back's write in place into a file another program holds part of (a byte-range lock) leaves the file as it was,
not emptied (site/limits.html, Windows).

When the rename over a file is refused (the file is open in another program), Cli._restore writes the old version into
the file in place. That write cut the file to nothing first and then wrote; where a byte-range lock refuses the write
and not the cut, the file was left empty and the go-back said only that it could not be written (whether real NTFS lets
the cut through is row r4 of tests/win/lock-overwrite-real.py). The write in place now writes
over from the start and cuts to length after: a refusal at the first write leaves the file as it was, and one part way
names the file as partly written. Fakes only (check-win.py's Fake platform, the Pi's _PosixAt backend): the lock is a
write that is refused for the locked file, as NTFS refuses WriteFile with error 33 (ERROR_LOCK_VIOLATION).
The same on a real NTFS file: tests/win/lock-overwrite-real.py, run on a Windows VM."""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, ev, need = cw.win, cw.mk, cw.wr, cw.rd, cw.ev, cw.need
LOCKED = 'The process cannot access the file because another process has locked a portion of the file'
BUSY = 'The process cannot access the file because it is being used by another process'


def three(case, size=4):
    """a.txt, b.txt and c.txt edited in place after a shadow copy: the world and the go-back time before the edits."""
    plat, k, cli, root, out, vol = mk(case)
    ps = [os.path.join(root, n) for n in ('a.txt', 'b.txt', 'c.txt')]
    for p in ps:
        wr(p, b'OLD-' + os.path.basename(p).encode() + b'.' * size)
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    for p in ps:
        with open(p, 'r+b') as f:
            f.write(b'NEW!')
    ev(plat, k, *[(win.MODIFIED, p) for p in ps])
    plat.clock += 5
    return plat, k, cli, root, out, ps, t0


def lock(cli, name, after=0):
    """`name` held open by another program with bytes from `after` on locked: its rename is refused (in use) and every
    write into it that reaches the locked bytes is refused (OSError, as WriteFile's error 33). The cut to length is not
    refused here (on real NTFS: lock-overwrite-real.py r4). Returns the list of refused writes."""
    refused = []
    r0 = cli.plat.replace

    def replace(src, dst):
        if os.path.basename(dst) == name and os.path.basename(src).startswith('.sk-back-'):
            return False, BUSY
        return r0(src, dst)
    cli.plat.replace = replace
    ins = list(getattr(cli.plat, '_ins', None) or [])
    need(ins, 'the go-back does not write through InProfile here, so this check proves nothing')
    for ip in ins:
        at = ip._backend()
        o0, w0, c0 = at.open_file, at.write, at.close
        held = {}               # handle -> bytes written so far; a handle number is used again once closed

        def close(h, c0=c0, held=held):
            held.pop(h, None)
            return c0(h)

        def open_file(fd, nm, how, o0=o0, held=held):
            h = o0(fd, nm, how)
            if nm == name and how == 'write':
                held[h] = 0
            return h

        def write(h, data, w0=w0, held=held):
            if h in held:
                pos = held[h]
                if pos + len(data) > after:
                    ok = max(0, after - pos)
                    if ok:
                        w0(h, bytes(data[:ok]))
                        held[h] += ok
                    refused.append(name)
                    raise OSError(13, LOCKED)
                held[h] += len(data)
            return w0(h, data)
        at.open_file, at.write, at.close = open_file, write, close
    return refused


def go(cli, t0):
    try:
        return cli.back_to(t0), None
    except Exception as e:
        return None, e


def c_locked_left_as_it_was():
    """b.txt held with a lock from its first byte: the rename is refused, the write in place is refused, and b.txt is
    left as it was (not emptied), named, the other two come back, an error end."""
    plat, k, cli, root, out, ps, t0 = three('lock-first-byte')
    refused = lock(cli, 'b.txt', after=0)
    rc, ex = go(cli, t0)
    need(ex is None, 'the go-back raised %r: %s' % (ex, out))
    need(refused, 'the locked write was never reached, so this row proves nothing: %s' % out)
    need(rc not in (0, None), 'the go-back ended with %r though b.txt was not put back: %s' % (rc, out))
    need(rd(ps[1]) == b'NEW!b.txt....', 'b.txt is not as it was after a refused write in place: %r' % rd(ps[1]))
    need(rd(ps[0]) == b'OLD-a.txt....' and rd(ps[2]) == b'OLD-c.txt....',
         'the other two did not come back: a=%r c=%r' % (rd(ps[0]), rd(ps[2])))
    text = '\n'.join(map(str, out))
    need('b.txt' in text, 'b.txt is not named: %s' % text)
    need(not [n for n in os.listdir(root) if n.startswith('.sk-back-')], 'temporary files left: %s' % os.listdir(root))


def c_locked_part_way_named():
    """A file bigger than one write (1 MiB) locked from 1 MiB on: the first MiB is written, the rest refused. The file is
    named as partly written (it is no longer as it was nor the old version), an error end, the other two come back."""
    big = 1 << 20
    plat, k, cli, root, out, ps, t0 = three('lock-part-way', size=big + 10)
    refused = lock(cli, 'b.txt', after=big)
    rc, ex = go(cli, t0)
    need(ex is None, 'the go-back raised %r: %s' % (ex, out))
    need(refused, 'the locked write was never reached, so this row proves nothing: %s' % out)
    need(rc not in (0, None), 'the go-back ended with %r: %s' % (rc, out))
    text = '\n'.join(map(str, out))
    need('b.txt' in text and 'partly written' in text, 'b.txt is not named as partly written: %s' % text)
    need(rd(ps[0]).startswith(b'OLD-a.txt') and rd(ps[2]).startswith(b'OLD-c.txt'), 'the other two did not come back')


def c_plain_overwrite_refused_left():
    """Outside every watched root (Platform.overwrite): a write refused at its first byte leaves the file as it was."""
    plat, k, cli, root, out, vol = mk('lock-plain')
    src, dst = os.path.join(vol, 'src.bin'), os.path.join(vol, 'dst.bin')
    wr(src, b'OLD-VERSION')
    wr(dst, b'WHAT-IS-THERE-NOW')
    c0 = win.shutil.copyfileobj

    def refused(a, b, *x, **kw):
        raise OSError(13, LOCKED)
    win.shutil.copyfileobj = refused
    try:
        ok, why = win.Platform.overwrite(plat, src, dst)
    finally:
        win.shutil.copyfileobj = c0
    need(not ok, 'a refused write in place said done')
    need(rd(dst) == b'WHAT-IS-THERE-NOW', 'the file was changed by a write in place that was refused: %r' % rd(dst))


def c_plain_overwrite_shorter():
    """Outside every watched root: a write in place of a shorter old version still leaves exactly the old version."""
    plat, k, cli, root, out, vol = mk('lock-plain-short')
    src, dst = os.path.join(vol, 'src.bin'), os.path.join(vol, 'dst.bin')
    wr(src, b'OLD')
    wr(dst, b'MUCH-LONGER-NOW')
    ok, why = win.Platform.overwrite(plat, src, dst)
    need(ok and rd(dst) == b'OLD', 'a write in place of a shorter version left %r (%s)' % (rd(dst), why))


def c_control():
    """CONTROL: with no lock, the rename refused alone, b.txt comes back by the write in place (the rows above can pass
    only because of the lock), at its old length."""
    plat, k, cli, root, out, ps, t0 = three('lock-control')
    lock(cli, 'b.txt', after=10 ** 9)
    rc, ex = go(cli, t0)
    need(ex is None and rc == 0, 'control: go-back %r %r: %s' % (rc, ex, out))
    need(rd(ps[1]) == b'OLD-b.txt....', 'control: b.txt did not come back by the write in place: %r' % rd(ps[1]))


CHECKS = [('locked from the first byte: refused, b.txt left as it was, named, the others back', c_locked_left_as_it_was),
          ('locked part way: named as partly written, the others back', c_locked_part_way_named),
          ('outside the roots: a refused write in place leaves the file as it was', c_plain_overwrite_refused_left),
          ('outside the roots: a shorter old version is written to its own length', c_plain_overwrite_shorter),
          ('CONTROL: no lock, rename refused: b.txt comes back by the write in place', c_control)]

if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e))
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
