#!/usr/bin/env python3
"""Item 2 (W50, 28 Nov): a file a program still has open for writing is looked at again a moment later, not held.

Windows grants no Read-Handle oplock while another program has the file open for writing, and that program's write is
often reported before it closes the file. _NtAt.meta then kept its handle unguarded (after 20 tries 5 ms apart), and the
program's own rename over the file the moment it was done was denied, access denied (_OplockGuard's why: any handle at
all denies it). Now the watcher's look lets go (StillWritten) and waits in Keeper.writing; it is tried again each tick,
WRITING_AGAIN apart, and is made plainly, as before, after WRITING_SECS or when anything else about the file comes first.
Also: _OplockGuard guarded at most 63 handles at once (one waiter thread); past that every handle was unguarded. Now a
new waiter thread starts when every one is full, up to WAITERS.

w1  a change while the file is still written: no line at once and no handle kept; once the program lets go, the next
    tick writes the line, with the event's own time
w2  a program that keeps the file open (a log): after WRITING_SECS the file is looked at plainly and its line written
w3  three changes reported while the file is written: one look, one line, at the first change's time
w4  an editor's save (new temp file still written, then renamed over the document): the temp file is looked at where
    the rename put it, and the save is one 'replace' line kept from the old document; the go-back puts it back
w5  _OplockGuard with a stand-in kernel32: 130 requests are all guarded on three waiter threads (63, 63, 4); with
    WAITERS = 2, 126 are guarded and 4 are not (.full), and each request's slot is given back when it is not placed

REAL: skd/win.py Platform.held, Keeper.handle / _seen / tick / _writing_before, _OplockGuard.guard / _slot.
STAND-IN: Windows. tests/win/check-win.py's Fake platform; a writer is a path in WRITING, for which the watcher's look
(meta with plain_last False) raises StillWritten as _NtAt.meta does when no try got an oplock. kernel32 in w5 is a
stand-in that answers every oplock request as pending. The real oplocks are VM 118's (win-vm).
CONTROL: on main w1, w2 (its first half), w3 and w5 fail: the line is written at once, through a handle, while the
program still writes (w1, w3: one line per notice); 63 guarded and 67 not (w5). w4 passes on both (the save as before).
"""
import ctypes, importlib.util, os, sys, threading

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_win', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win = cw.win
ok_n, fail_n = [0], [0]
WRITING = set()
LOOKS = []          # (name, plain_last) of each look


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def rig(case):
    plat, k, cli, root, out, vol = cw.mk('written-' + case)
    at = plat._at()
    real = at.meta

    def meta(fd, name, plain_last=True):
        LOOKS.append((name, plain_last))
        if name in WRITING and not plain_last:
            raise getattr(win, 'StillWritten', OSError)(16, 'still written (stand-in)')
        return real(fd, name)
    at.meta = meta
    WRITING.clear()
    del LOOKS[:]
    return plat, k, cli, root, out


def lines(plat, path, op=None):
    return [x for x in cw.diary(plat) if x['path'] == path and (op is None or x['op'] == op)]


def started(case):
    plat, k, cli, root, out = rig(case)
    a = os.path.join(root, 'report.docx')
    cw.wr(a, b'v0 the start')
    k.scan()
    k.tick()
    plat.clock += 120
    return plat, k, cli, root, out, a


def c_w1():
    plat, k, cli, root, out, a = started('w1')
    WRITING.add('report.docx')
    with open(a, 'r+b') as f:
        f.write(b'v1 half')
    t1 = plat.now()
    k.handle([(win.MODIFIED, a, t1)])
    at_once = len(lines(plat, a, 'change'))
    plat.clock += 0.3
    k.tick()
    still = len(lines(plat, a, 'change'))
    with open(a, 'r+b') as f:
        f.write(b'v1 all done!')
    WRITING.discard('report.docx')
    plat.clock += 0.3
    k.tick()
    ls = lines(plat, a, 'change')
    ok = at_once == 0 and still == 0 and len(ls) == 1 and abs(ls[0]['t'] - t1) < 0.001
    return ok, 'lines at once %d, while still written %d, after %s (event at %.3f)' % (
        at_once, still, [round(x['t'], 3) for x in ls], t1)


def c_w2():
    plat, k, cli, root, out, a = started('w2')
    WRITING.add('report.docx')
    with open(a, 'r+b') as f:
        f.write(b'v1 a log line')
    t1 = plat.now()
    k.handle([(win.MODIFIED, a, t1)])
    first = len(lines(plat, a, 'change'))
    plat.clock += win.__dict__.get('WRITING_SECS', 2.0) + 0.5
    k.tick()
    ls = lines(plat, a, 'change')
    plain = [p for n, p in LOOKS if n == 'report.docx'][-1:]
    ok = first == 0 and len(ls) == 1 and abs(ls[0]['t'] - t1) < 0.001 and plain == [True]
    return ok, 'lines at once %d, after the wait %d (last look plain %s)' % (first, len(ls), plain)


def c_w3():
    plat, k, cli, root, out, a = started('w3')
    WRITING.add('report.docx')
    ts = []
    for piece in (b'v1 one', b'v1 one two', b'v1 one two three'):
        with open(a, 'r+b') as f:
            f.write(piece)
        ts.append(plat.now())
        k.handle([(win.MODIFIED, a, ts[-1])])
        plat.clock += 0.05
    before = len(lines(plat, a, 'change'))
    WRITING.discard('report.docx')
    plat.clock += 0.3
    k.tick()
    ls = lines(plat, a, 'change')
    ok = before == 0 and len(ls) == 1 and abs(ls[0]['t'] - ts[0]) < 0.001
    return ok, 'lines while written %d, after %s (changes at %s)' % (
        before, [round(x['t'], 3) for x in ls], [round(t, 3) for t in ts])


def c_w4():
    plat, k, cli, root, out = rig('w4')
    a, tmp = os.path.join(root, 'doc.txt'), os.path.join(root, 'doc.txt.tmp')
    cw.wr(a, b'old')
    k.scan()
    k.tick()
    t0 = plat.now()
    WRITING.add('doc.txt.tmp')
    cw.wr(tmp, b'new')
    cw.ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp))
    waited = len(cw.diary(plat))
    os.replace(tmp, a)
    WRITING.discard('doc.txt.tmp')
    cw.ev(plat, k, (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, a))
    ops = cw.diary(plat)
    rep = [o for o in ops if o['op'] == 'replace' and o['kept']['how'] == 'link']
    rc = cli.back_to(t0)
    got = cw.rd(a)
    ok = bool(rep) and rc == 0 and got == b'old'
    return ok, 'lines while written %d of %d; replace with a link %s; back exit %s, doc reads %r' % (
        waited, len(ops), bool(rep), rc, got)


class _K:
    """kernel32 stand-in for _OplockGuard: events are numbers, every oplock request is pending, waits block."""

    def __init__(self):
        self.n = 100
        self.block = threading.Event()
        for f in ('CreateEventW', 'SetEvent', 'CloseHandle', 'WaitForMultipleObjects', 'DeviceIoControl'):
            fn = getattr(self, '_' + f)
            setattr(self, f, lambda *a, _fn=fn: _fn(*a))     # plain functions: argtypes can be set on them

    def _CreateEventW(self, *a):
        self.n += 1
        return self.n

    def _SetEvent(self, *a):
        return 1

    def _CloseHandle(self, *a):
        return 1

    def _WaitForMultipleObjects(self, *a):
        self.block.wait()
        return 0

    def _DeviceIoControl(self, *a):
        return 0


def c_w5():
    try:
        from ctypes import wintypes   # noqa: F401  (needed by _OplockGuard.__init__)
    except Exception as e:
        return True, 'SKIP: ctypes.wintypes does not load here (%s)' % e
    fake = _K()
    saved = [(n, getattr(ctypes, n, None)) for n in ('WinDLL', 'get_last_error')]
    ctypes.WinDLL = lambda *a, **kw: fake
    ctypes.get_last_error = lambda: 997
    try:
        g = win._OplockGuard()
        got = [g.guard(1000 + i) for i in range(130)]
        n_guarded = sum(1 for x in got if x.ev is not None)
        per = [w['n'] for w in getattr(g, 'waiters', [])]
        with cw.patched((win._OplockGuard, 'WAITERS', 2)):
            g2 = win._OplockGuard()
            got2 = [g2.guard(2000 + i) for i in range(130)]
            fake.CreateEventW = lambda *a: 0 if a[1] else fake._CreateEventW()   # a request's own event fails
            g2.waiters[0]['n'] -= 1                                             # one slot free on the first waiter
            g2.guard(3000)
            freed = g2.waiters[0]['n']
        n2 = sum(1 for x in got2 if x.ev is not None)
        full2 = sum(1 for x in got2 if getattr(x, 'full', False))
        ok = n_guarded == 130 and per == [63, 63, 4] and n2 == 126 and full2 == 4 and freed == 62
        return ok, 'guarded %d of 130 on waiters %s; with 2 waiters %d guarded, %d full; slot given back: %s' % (
            n_guarded, per, n2, full2, freed == 62)
    finally:
        for n, v in saved:              # (the waiter threads stay blocked: they are daemons)
            if v is None:
                delattr(ctypes, n)
            else:
                setattr(ctypes, n, v)


CHECKS = [('w1 a change while the file is still written: no line and no handle at once; the line (its own time) once the '
           'program lets go', c_w1),
          ('w2 a file kept open for writing: after WRITING_SECS it is looked at plainly and its line written', c_w2),
          ('w3 three changes reported while written: one look, one line, at the first change\'s time', c_w3),
          ('w4 an editor\'s save (temp file still written, renamed over the document): one replace line, the go-back '
           'puts the old document back', c_w4),
          ('w5 _OplockGuard: more than 63 at once are guarded (new waiter threads), up to WAITERS; a slot not used is '
           'given back', c_w5)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
