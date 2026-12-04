#!/usr/bin/env python3
"""One account's held file can never hold up another account's ask (site/limits.html, Windows: "one account can
keep ScriptKitty waiting on a file of its own").

A standard user changed a file of their own, held a Read-Write-Handle oplock on it and never acknowledged the break, and
asked a go-back covering it. The service's open of the file waited for the break with no time limit, in its one main
loop, so nothing else was answered: another account's mark waited 94.0 s (control 0.9 to 1.1 s), a 120 s hold made
another account's go-back take 89.0 s (win-shared 1 Dec, row 5). Now every step that another program's oplock can hold up
(_NtAt: an open asking for data or delete, a rename over a file, a delete) is first looked at with
FILE_OPEN_REQUIRING_OPLOCK, which never waits, and made on a helper thread with a limit (HELD_WAIT) when an oplock is in
the way; past it the step is cancelled (CancelSynchronousIo) and the file named. All such waits share a budget
(HELD_BURST, refilled HELD_RATE per second). The go-back names a held file "not put back" and does not write it in place.

h1  an open for writing of a held file ends within the limit with the held words, and the open was made once, by name
    relative to the held folder with OBJ_DONT_REPARSE (the same open as before: the 1 Dec swap defence is NTFS's)
h2  a rename over a held file ends within the limit with the held words (the rename is the go-back's put-back)
h3  a delete of a held file ends within the limit with the held words
h4  six held files in a row (one account asking again and again): all named, all together within the budget, not 6 x
h5  files nobody holds: opened at once; one only slow (a busy disk, no oplock) is waited for and opened, not cancelled
h6  the holder lets go while the service waits: the open goes through and its handle is used (both builds)
h7  a cancel that does not end the call: the step is given up on after the limit and its grace, and the handle the late
    call gets (and a rename's own handle) is closed when it ends; nothing is opened again by name meanwhile
h8  go-back: the rename over b.txt said held: b.txt is named "not put back" with the words, not written in place, the
    other two come back, an error end, no temporary file left
h9  go-back: keeping how b.txt is now (its copy into the store) said held: the same, and the rename is never tried
h10 400 files each under a well-behaved oplock (its holder lets go 5 ms after the break, as Windows Search or a sync
    client does), opened one after another: every one opens, none is named held, and the budget is not used up by them,
    so a file held for real just after still gets the whole wait (FILE_OPEN_REQUIRING_OPLOCK says "held" for both kinds;
    the first HELD_FREE of a wait is not charged)

REAL: skd/win.py _NtAt._open / _open_held / _held_look / _held_set / rename / unlink / open_file, _HeldWait, Cli._restore.
STAND-IN: Windows. ntdll and kernel32 are stand-ins (ctypes.WinDLL replaced while _NtAt is built): a held name answers
an open asking for FILE_OPEN_REQUIRING_OPLOCK with STATUS_CANNOT_BREAK_OPLOCK, and any other open or rename or delete of
it waits until the holder lets go or CancelSynchronousIo is called on its thread (then STATUS_CANCELLED). Whether the real
CancelSynchronousIo ends a real open or rename waiting on an oplock break is measured on VM 118 (gate ws1, 3 Dec), not
here. h8 and h9 use check-win.py's Fake platform.
CONTROL: on main h1, h2, h3, h4 and h7 fail (the step is still waiting when the row gives up on it, 3 s), h8 and h9 fail
(the put-back writes b.txt in place, or no held words exist); h5 and h6 pass on both. h10 fails on main (the real hold
after the 400 is waited for until the row gives up) and on 15126c7, this branch's first commit (250 of the 400 refused as held
once their quick waits had used the budget up).
"""
import ctypes
import importlib.util
import os
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_win', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win = cw.win
ok_n, fail_n = [0], [0]
GIVE_UP = 3.0               # a step still waiting after this: the row fails (main waits until the holder lets go)
HELD_MARK = 'it keeps an oplock on it'
CANNOT_BREAK, CANCELLED = 0xC0000909, 0xC0000120
REQUIRING = 0x00010000
DONT_REPARSE = 0x1000
NO_BREAK = 0x80 | 0x100 | 0x100000


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


class World:
    """The stand-in Windows: names, who holds which, the handles given out, and every call made."""

    def __init__(self):
        self.lock = threading.Lock()
        self.held = {}                  # name -> threading.Event set when the holder lets go
        self.slow = {}                  # name -> seconds an open of it takes (a busy disk, no oplock)
        self.quick = {}                 # name -> seconds its holder takes to let go once asked (a well-behaved oplock)
        self.cancel_ok = True           # False: CancelSynchronousIo does not end the call (h7)
        self.cancels = {}               # native thread id -> Event
        self.names = {}                 # handle -> name
        self.next = 1000
        self.opens = []                 # (name, root, access, opts, attributes of the object)
        self.sets = []                  # (name, class)
        self.closed = []
        self.waiting = 0

    def handle(self, name):
        with self.lock:
            self.next += 4
            self.names[self.next] = name
            return self.next

    def ev(self):
        tid = threading.get_native_id()
        with self.lock:
            return self.cancels.setdefault(tid, threading.Event())

    def wait_holder(self, name):
        """The wait for the holder: its let-go, or a cancel of this thread. Returns 0 or STATUS_CANCELLED."""
        let_go, cancel = self.held[name], self.ev()
        cancel.clear()
        with self.lock:
            self.waiting += 1
        try:
            while True:
                if let_go.wait(0.01):
                    return 0
                if cancel.is_set() and self.cancel_ok:
                    cancel.clear()
                    return CANCELLED
        finally:
            with self.lock:
                self.waiting -= 1


W = World()


class Fn:
    """A stand-in function: argtypes and restype may be set on it, as on a ctypes function."""

    def __init__(self, f):
        self.f = f

    def __call__(self, *a):
        return self.f(*a)


def nt_create(ph, access, poa, piosb, alloc, attrs, share, disp, opts, ea, ealen):
    oa = poa._obj
    us = oa.ObjectName.contents
    name = ctypes.string_at(us.Buffer, us.Length).decode('utf-16-le')
    W.opens.append((name, oa.RootDirectory, access, opts, oa.Attributes))
    if name in W.slow:
        time.sleep(W.slow[name])
    breaks = access & ~NO_BREAK
    if name in W.quick and breaks:
        if opts & REQUIRING:
            return CANNOT_BREAK
        time.sleep(W.quick[name])
    if name in W.held and not W.held[name].is_set() and breaks:
        if opts & REQUIRING:
            return CANNOT_BREAK
        st = W.wait_holder(name)
        if st:
            return st
    ph._obj.value = W.handle(name)
    return 0


def nt_set(h, piosb, pinfo, size, cls):
    name = W.names.get(h)
    if cls == 10:                                       # FileRenameInformation: the name it goes to
        info = pinfo._obj
        n = info.FileNameLength
        target = ctypes.string_at(ctypes.addressof(info) + type(info).FileName.offset, n).decode('utf-16-le')
    else:
        target = name
    W.sets.append((target, cls))
    if cls in (10, 13) and target in W.held and not W.held[target].is_set():
        return W.wait_holder(target)
    return 0


def attrs(h, cls, pinfo, size):
    pinfo._obj.FileAttributes = 0x80                    # a plain file, no reparse point
    pinfo._obj.ReparseTag = 0
    return 1


def close(h):
    W.closed.append(h)
    return 1


def cancel(th):
    with W.lock:
        e = W.cancels.setdefault(th, threading.Event())
    e.set()
    return 1


class Lib:
    def __init__(self, name):
        self.name = name

    def __getattr__(self, a):
        f = {'NtCreateFile': nt_create, 'NtSetInformationFile': nt_set, 'GetFileInformationByHandleEx': attrs,
             'CloseHandle': close, 'OpenThread': lambda acc, inh, tid: tid, 'CancelSynchronousIo': cancel,
             'RtlNtStatusToDosError': lambda st: 0}.get(a, lambda *x: 1)
        fn = Fn(f)
        object.__setattr__(self, a, fn)
        return fn


def build():
    """A fresh _NtAt on the stand-ins, and a fresh bounded wait (its budget full)."""
    real, gle = ctypes.WinDLL if hasattr(ctypes, 'WinDLL') else None, getattr(ctypes, 'get_last_error', None)
    ctypes.WinDLL = lambda name, use_last_error=False: Lib(name)
    ctypes.get_last_error = lambda: 0
    try:
        if hasattr(win, '_HELD'):
            win._HELD['w'] = None
            win._held_wait()                            # built here, on the stand-in kernel32
        at = win._NtAt()
    finally:
        if real is None:
            del ctypes.WinDLL
        else:
            ctypes.WinDLL = real
        if gle is not None:
            ctypes.get_last_error = gle
    return at


def reset():
    for e in W.held.values():
        e.set()                                         # anything still waiting from an earlier row ends
    deadline = time.time() + 2
    while W.waiting and time.time() < deadline:
        time.sleep(0.01)
    W.held.clear(); W.slow.clear(); W.quick.clear(); W.opens.clear(); W.sets.clear(); W.closed.clear()
    W.cancel_ok = True


def hold(*names):
    for n in names:
        W.held[n] = threading.Event()


def timed(fn):
    """fn() on a thread: (seconds, result, error, still waiting after GIVE_UP)."""
    box = {}

    def run():
        try:
            box['r'] = fn()
        except BaseException as e:
            box['e'] = e
    t = threading.Thread(target=run, daemon=True)
    t0 = time.monotonic()
    t.start()
    t.join(GIVE_UP)
    return time.monotonic() - t0, box.get('r'), box.get('e'), t.is_alive()


PARENT = 0x7700


def bounded(what, fn, limit=1.5):
    secs, r, e, alive = timed(fn)
    if alive:
        return False, '%s still waiting after %.0f s (no limit on the wait)' % (what, GIVE_UP)
    if e is None:
        return False, '%s returned %r though the file is held' % (what, r)
    why = win.why_of(e)
    if HELD_MARK not in why:
        return False, '%s failed without the held words: %r' % (what, why)
    if secs > limit:
        return False, '%s took %.2f s (limit %.1f)' % (what, secs, limit)
    return True, '%.2f s: "%s"' % (secs, why)


def h1():
    reset(); at = build(); hold('ben.txt')
    ok, d = bounded('the write open', lambda: at.open_file(PARENT, 'ben.txt', 'write'))
    if not ok:
        return ok, d
    plain = [o for o in W.opens if o[0] == 'ben.txt' and not o[3] & REQUIRING]
    if len(plain) != 1:
        return False, 'the plain open was made %d times' % len(plain)
    bad = [o for o in W.opens if o[0] == 'ben.txt' and (o[1] != PARENT or not o[4] & DONT_REPARSE)]
    if bad:
        return False, 'an open not relative to the held folder, or that may reparse: %r' % bad
    return True, d


def h2():
    reset(); at = build(); hold('ben.txt')
    ok, d = bounded('the rename over it', lambda: at.rename(PARENT, '.sk-back-ben.txt-3', PARENT, 'ben.txt'))
    if ok and not [s for s in W.sets if s == ('ben.txt', 10)]:
        return False, 'the rename was never tried'
    return ok, d


def h3():
    reset(); at = build(); hold('ben.txt')
    return bounded('the delete', lambda: at.unlink(PARENT, 'ben.txt'))


def h4():
    reset(); at = build()
    names = ['b%d.txt' % i for i in range(6)]
    hold(*names)

    def six():
        out = []
        for n in names:
            try:
                at.open_file(PARENT, n, 'write')
                out.append((n, 'opened'))
            except OSError as e:
                out.append((n, win.why_of(e)))
        return out
    secs, r, e, alive = timed(six)
    if alive:
        return False, 'still waiting after %.0f s' % GIVE_UP
    if e is not None:
        return False, 'raised %r' % e
    named = [n for n, w in r if HELD_MARK in w]
    if len(named) != 6:
        return False, 'named held: %d of 6 (%r)' % (len(named), r)
    if secs > 1.5:
        return False, 'six held files took %.2f s together (budget about 0.75 s)' % secs
    return True, 'six named in %.2f s together' % secs


def h10():
    reset(); at = build()
    names = ['q%d.txt' % i for i in range(400)]
    for n in names:
        W.quick[n] = 0.005

    def many():
        out = []
        for n in names:
            try:
                at.open_file(PARENT, n, 'write')
                out.append((n, 'opened'))
            except OSError as e:
                out.append((n, win.why_of(e)))
        return out
    secs, r, e, alive = timed(many)
    if alive or e is not None:
        return False, 'still waiting or raised %r' % e
    bad = [(n, w) for n, w in r if w != 'opened']
    if bad:
        return False, '%d of 400 not opened, first %r' % (len(bad), bad[0])
    hold('real.txt')
    s2, r2, e2, a2 = timed(lambda: at.open_file(PARENT, 'real.txt', 'write'))
    w2 = win.why_of(e2) if isinstance(e2, OSError) else repr(e2)
    if a2 or HELD_MARK not in w2:
        return False, 'the held file after them: %r' % w2
    if s2 < 0.4:
        return False, 'the held file after them waited only %.2f s: the 400 used the budget up' % s2
    return True, '400 opened in %.2f s, none named held; a real hold after them still waited %.2f s' % (secs, s2)


def h5():
    reset(); at = build()
    W.slow['slow.txt'] = 0.6
    s1, r1, e1, a1 = timed(lambda: at.open_file(PARENT, 'free.txt', 'write'))
    s2, r2, e2, a2 = timed(lambda: at.open_file(PARENT, 'slow.txt', 'read'))
    if a1 or e1 is not None or not r1:
        return False, 'a free file was not opened: %r %r' % (r1, e1)
    if a2 or e2 is not None or not r2:
        return False, 'a slow file (no oplock) was not opened: %r %r' % (r2, e2)
    if s1 > 0.3:
        return False, 'a free file took %.2f s' % s1
    return True, 'free %.2f s, slow %.2f s, both opened' % (s1, s2)


def h6():
    reset(); at = build(); hold('ben.txt')
    threading.Timer(0.2, W.held['ben.txt'].set).start()
    secs, r, e, alive = timed(lambda: at.open_file(PARENT, 'ben.txt', 'write'))
    if alive or e is not None or not r:
        return False, 'the open did not go through once the holder let go: %r %r' % (r, e)
    return True, 'opened after %.2f s' % secs


def h7():
    reset(); at = build(); hold('ben.txt', 'ann.txt')
    W.cancel_ok = False
    ok, d = bounded('the open (cancel does not end it)', lambda: at.open_file(PARENT, 'ben.txt', 'write'), limit=2.0)
    if not ok:
        return ok, d
    ok2, d2 = bounded('the rename (cancel does not end it)',
                      lambda: at.rename(PARENT, '.sk-back-ann.txt-3', PARENT, 'ann.txt'), limit=2.0)
    if not ok2:
        return ok2, d2
    n_open = len([o for o in W.opens if o[0] == 'ben.txt' and not o[3] & REQUIRING])
    closed0 = len(W.closed)
    W.held['ben.txt'].set(); W.held['ann.txt'].set()
    time.sleep(0.3)
    late = [h for h in W.closed[closed0:] if W.names.get(h) in ('ben.txt', '.sk-back-ann.txt-3')]
    if n_open != 1:
        return False, 'ben.txt was opened %d times by name' % n_open
    if len(late) < 2:
        return False, 'the late handles were not closed when the calls ended (closed %r)' % late
    return True, '%s; %s; both late handles closed' % (d, d2)


def three(case):
    plat, k, cli, root, out, vol = cw.mk(case)
    ps = [os.path.join(root, n) for n in ('a.txt', 'b.txt', 'c.txt')]
    for p in ps:
        cw.wr(p, b'OLD-' + os.path.basename(p).encode())
    k.scan(); k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    for p in ps:
        cw.wr(p, b'NEW-' + os.path.basename(p).encode())
    cw.ev(plat, k, *[(win.MODIFIED, p) for p in ps])
    plat.clock += 5
    return plat, k, cli, root, out, ps, t0


WORDS = ('another program holds it and did not let go of it when asked (it keeps an oplock on it), so ScriptKitty '
         'stopped waiting for it after 0.5 s')


def watch_writes(cli, name):
    wrote = []
    for ip in list(getattr(cli.plat, '_ins', None) or []):
        at = ip._backend()
        o0 = at.open_file

        def open_file(fd, nm, how, o0=o0):
            if nm == name and how in ('write', 'create'):
                wrote.append(how)
            return o0(fd, nm, how)
        at.open_file = open_file
    return wrote


def goback(case, where):
    plat, k, cli, root, out, ps, t0 = three(case)
    cw.need(getattr(cli.plat, '_ins', None), 'the go-back does not write through InProfile here')
    tried = []
    if where == 'rename':
        r0 = cli.plat.replace

        def replace(src, dst):
            if os.path.basename(dst) == 'b.txt':
                tried.append(dst)
                return False, WORDS
            return r0(src, dst)
        cli.plat.replace = replace
    else:
        c0, r0 = cli.plat.copy, cli.plat.replace

        def copy(src, dst):
            if src == ps[1]:
                return False, WORDS
            return c0(src, dst)

        def replace(src, dst):
            if os.path.basename(dst) == 'b.txt':
                tried.append(dst)
            return r0(src, dst)
        cli.plat.copy, cli.plat.replace = copy, replace
    wrote = watch_writes(cli, 'b.txt')
    try:
        rc = cli.back_to(t0)
    except Exception as e:
        return False, 'the go-back raised %r' % e
    text = '\n'.join(map(str, out))
    if rc in (0, None):
        return False, 'the go-back ended %r though b.txt was not put back: %s' % (rc, text[-300:])
    if wrote:
        return False, 'b.txt was written in place (%r) after the held words' % wrote
    if cw.rd(ps[1]) != b'NEW-b.txt':
        return False, 'b.txt is not as it was: %r' % cw.rd(ps[1])
    if not ('b.txt' in text and HELD_MARK in text and 'not put back' in text):
        return False, 'b.txt is not named as not put back with the held words: %s' % text[-400:]
    if cw.rd(ps[0]) != b'OLD-a.txt' or cw.rd(ps[2]) != b'OLD-c.txt':
        return False, 'the other two did not come back'
    if [n for n in os.listdir(root) if n.startswith('.sk-back-')]:
        return False, 'temporary files left: %r' % os.listdir(root)
    if where == 'keep' and tried:
        return False, 'the rename over b.txt was still tried after keeping it said held'
    line = [x for x in text.splitlines() if 'b.txt' in x and HELD_MARK in x]
    return True, (line[0].strip()[:200] if line else '')


def h8():
    return goback('held-rename', 'rename')


def h9():
    return goback('held-keep', 'keep')


ROWS = [('h1 a held file: the write open ends within the limit, named; one open, by name in the held folder', h1),
        ('h2 a held file: the rename over it ends within the limit, named', h2),
        ('h3 a held file: its delete ends within the limit, named', h3),
        ('h4 six held files in a row: all named, together within the budget', h4),
        ('h5 files nobody holds: opened at once; a slow one waited for, not cancelled', h5),
        ('h6 the holder lets go during the wait: the open goes through', h6),
        ('h7 a cancel that does not end the call: given up on, late handles closed, no second open', h7),
        ('h8 go-back, the rename said held: named, not written in place, error end', h8),
        ('h9 go-back, keeping how it is said held: named, no rename, not written in place', h9),
        ('h10 400 files under a well-behaved oplock: all opened, none named, the budget kept for a real hold', h10)]

if __name__ == '__main__':
    only = sys.argv[1:]
    for name, fn in ROWS:
        if not only or name.split()[0] in only:
            check(name, fn)
    reset()
    print('%d ok, %d failed' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
