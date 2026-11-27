#!/usr/bin/env python3
"""Two time-keeping copies handled late are still two lines (round 9, real Windows run 27 on VM 118).

Run 27 (sandbox/winrec/README.md (208), run-27/h-diary-x5.txt, h-trace4.txt): `cmd copy` of A.txt over x.txt at 03:42:52
and of B.txt over it at 03:43:01, the two sources equal in last-write time, ChangeTime and size (round 9's b75dcd0 case).
The service's loop was then waiting 318 s on a look at Windows' list of copies (finding 202), so both events were handled
together at about 03:47:52. Keeper._inplace read the file's last-write time, ChangeTime and USN when it HANDLED each event,
so both readings were the later copy's; the late-echo test (same shadow copy, size, mt, ct, USN, within LATE_ECHO) took the
second copy for the echo of the first, and it had no line: line 210 (03:42:52, usn 109974576) and nothing for 03:43:01.
Now the echo test also needs the first line's reading to have been taken before the second event: a reading taken after it
already holds what that event reports.

REAL: skd/win.py Keeper.handle / _seen_file / _inplace (the diary lines), Views.same_write and Views.undo.
STAND-IN: Windows (tests/win/check-win.py's Disks fake and person_world; check-win-same-usn.py's ntfs_like: one ChangeTime
for every write, a USN that every write moves); the hold-up of the loop is the two events handed to Keeper.handle in one
batch after both writes, as serve() does after a long step.
Checks:
 two_copies_handled_late: the run 27 shape: two lines, the second at the second event's time (before: one line).
 echo_still_one: one write noticed twice, 30 s apart, each handled as it comes: one line (the rule kept, finding 27/32).
 echo_handled_late_one_write: one write noticed twice, both handled late: one write (the parent: one line; now two lines,
   the cost said in skd/win.py, that Views.same_write calls one write by their equal USN), and the Undo of the later line
   gives the file as before that write.
NOT changed: in two_copies_handled_late both lines carry the USN read late (the later copy's), so Views.same_write calls
them one write and an Undo of the later goes to the earlier: the file as before both copies. That is all any copy holds
there (no shadow copy was made between them: the loop was waiting), the same as check-win-same-usn.py's
second_copy_in_one_interval.
CONTROL: tests/win-late-read-control-20261123.txt (this file in a tree of the parent 62dc113: two_copies_handled_late FAILS, one line)."""
import hashlib, importlib.util, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, cw = ui.win, ui.cw
ok_n, fail_n = [0], [0]
M = 1795422185609900500          # the last-write time both sources have (ns; run 27's h-src0.txt)
CT = 134398957856099005          # their ChangeTime (run 27's)


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def ntfs_like(plat):
    def usn(p):
        try:
            return os.stat(p, follow_symlinks=False).st_ctime_ns
        except OSError:
            return None
    plat.ctime = lambda p: CT if os.path.exists(p) else None
    plat.ctime_usn = lambda p: ((CT, usn(p)) if os.path.exists(p) else (None, None))


def put(path, data):
    """cmd copy: new bytes in place, the source's last-write time kept."""
    with open(path, 'r+b') as f:
        f.write(data)
        f.truncate()
    os.utime(path, ns=(M, M))


def sha(p):
    with open(p, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def changes(plat, path):
    return [x for x in cw.diary(plat) if x['path'] == path and x['op'] == 'change']


def world(case):
    plat, k, v, pa, pb, dd, folder = cw.person_world(case)
    ntfs_like(plat)
    x = os.path.join(pa, 'r27', 'x', 'x.txt')
    cw.wr(x, b'B: round 1 second copy....')
    k.scan()
    k.tick()
    plat.clock += 60
    return plat, k, v, pa, x


def c_late():
    plat, k, v, pa, x = world('lateread-two')
    A, B = b'A: what the first copy put', b'B: what the 2nd copy put!!'
    t1 = plat.now()
    put(x, A)
    plat.clock += 9
    t2 = plat.now()
    put(x, B)
    plat.clock += 318                           # the loop waits on a look; then both events in one batch
    k.handle([(win.MODIFIED, x, t1), (win.MODIFIED, x, t2)])
    v.pump(force=True)
    ls = changes(plat, x)
    ok = len(ls) == 2 and abs(ls[1]['t'] - t2) < 0.01 and abs(ls[0]['t'] - t1) < 0.01
    return ok, 'lines %s (event times 0 and 9 s); same_write %s' % (
        [(l['n'], round(l['t'] - t1, 1), l.get('usn')) for l in ls], win.Views.same_write(ls[0], ls[1]) if len(ls) == 2 else None)


def c_echo():
    plat, k, v, pa, x = world('lateread-echo')
    put(x, b'A: what the first copy put')
    cw.ev(plat, k, (win.MODIFIED, x))
    plat.clock += 30
    cw.ev(plat, k, (win.MODIFIED, x))
    v.pump(force=True)
    ls = changes(plat, x)
    return len(ls) == 1, 'lines %s' % [(l['n'], l.get('usn')) for l in ls]


def c_echo_late():
    plat, k, v, pa, x = world('lateread-echo-late')
    before = sha(x)
    t1 = plat.now()
    put(x, b'A: what the first copy put')
    plat.clock += 30
    t2 = plat.now()
    plat.clock += 318
    k.handle([(win.MODIFIED, x, t1), (win.MODIFIED, x, t2)])
    v.pump(force=True)
    ls = changes(plat, x)
    one = len(ls) == 1 or (len(ls) == 2 and win.Views.same_write(ls[0], ls[1]))
    r = v.undo(pa, ls[-1]['n']) if ls else {}
    return (one and sha(x) == before, 'lines %s, one write %s; Undo of the later: ok %s, x.txt as before %s'
            % ([(l['n'], l.get('usn')) for l in ls], one, r.get('ok'), sha(x) == before))


check('two_copies_handled_late: two time-keeping copies 9 s apart, handled together 318 s later, are two lines', c_late)
check('echo_still_one: one write noticed twice 30 s apart, each handled as it comes, is one line', c_echo)
check('echo_handled_late_one_write: one write noticed twice and handled late is one write to same_write and Undo', c_echo_late)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
