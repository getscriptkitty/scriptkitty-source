#!/usr/bin/env python3
"""Two writes with the same last-write time and size are two writes (a checker's nit on Views.same_write, d03b161:
it takes two change lines of one path with equal `mt` (last-write ns) and size as ONE write, run 24 finding 183's fix;
a tool that keeps timestamps, robocopy /COPY:T, can write different bytes of the same size under the same last-write time).

Measured: the diary had nothing else to tell them apart. Every change line of the recorded Windows runs (817 change and
replace lines in sandbox/winrec/run-*/*.jsonl, runs 4 to 24) carries n, t, op, path, size, kept, mt and sometimes owner;
no hash; `kept` names a copy, and for run 24's one write written down twice (e-diary-tail.jsonl 179 and 183) the two
copies differ (03588B73 and 15319349), as they would for two real writes with a copy between. So it is real: here, a
file written by such a copy (L1), ScriptKitty's next copy, and the same copy-keeping tool writing other bytes of the same
size and time (L2): the Undo of L2 alone was moved to L1 (Views._oldest_same_change, same_write) and wrote the file as it
was BEFORE L1, so the bytes L1 wrote were lost. Fixed: a change line carries the file's change time `ct` (Platform.ctime:
NTFS ChangeTime, which every write and SetFileTime itself moves; st_ctime_ns on the Pi's fake), and same_write needs it
equal when both lines carry it.

REAL: skd/win.py (Keeper: the diary lines; Views.undo, same_write, _oldest_same_change; the copy registry), ui/moments.py
for the tap. STAND-IN: Windows itself (tests/win/check-win.py's Disks fake and person_world; os.utime as the tool that
keeps the time; the fake's change time is Linux's st_ctime_ns, not NTFS's ChangeTime: the VM run measures that one).
Checks:
 kept_time_two_lines: the two writes are two lines with the same mt and size; same_write says they are two (ct differs).
 undo_later_gives_first: the Undo of L2 alone writes the bytes L1 wrote (SHA-256), not the ones before L1.
 tap_over_kept_time_copy: a wreck (4 deletes) that also copies such a file over x.txt; the tap puts every file back to
   how it was just before the wreck, x.txt to L1's bytes.
 one_write_still_one: run 24 finding 183's shape on the fake (one write, a new copy, the same write seen again): one write
   (same ct), and the tap still ends with c.txt as before; run 24's real lines 179/183 and 180/184 (no ct) still one write.
CONTROL: tests/win-same-write-control-20261123.txt (this check in a tree of the parent 94c90fe and on the branch)."""
import hashlib
import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, cw, moments, read_view = ui.win, ui.cw, ui.moments, ui.read_view
ok_n, fail_n = [0], [0]
M = 1795400000123456700          # the last-write time both copies keep (ns)


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    try:
        with open(p, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def kept_copy(plat, k, path, data):
    """The tool that keeps the time: new bytes in place, then the source's last-write time set on it."""
    with open(path, 'r+b') as f:
        f.write(data)
        f.truncate()
    os.utime(path, ns=(M, M))
    cw.ev(plat, k, (win.MODIFIED, path))


def changes(plat, path):
    return [x for x in cw.diary(plat) if x['path'] == path and x['op'] == 'change']


def two_writes(case):
    plat, k, v, pa, pb, dd, folder = cw.person_world(case)
    x = os.path.join(pa, 'docs', 'x.txt')
    cw.wr(x, b'V0 before both copies....')
    k.scan()
    k.tick()
    plat.clock += 60
    A, B = b'A: what the first copy put', b'B: what the 2nd copy put!!'
    assert len(A) == len(B)
    kept_copy(plat, k, x, A)                  # L1
    v.pump(force=True)
    plat.clock += k.cfg.interval + 1
    k.tick()                                  # ScriptKitty's next copy: it holds A
    plat.clock += 60
    kept_copy(plat, k, x, B)                  # L2
    v.pump(force=True)
    return plat, k, v, pa, folder, x, A, B


def c_two_lines():
    plat, k, v, pa, folder, x, A, B = two_writes('samew-two')
    ls = changes(plat, x)
    ok = (len(ls) == 2 and ls[0].get('mt') == ls[1].get('mt') == M and ls[0]['size'] == ls[1]['size']
          and not win.Views.same_write(ls[0], ls[1]))
    return ok, 'lines %s; same_write %s' % ([(l['n'], l.get('mt'), l['size'], l.get('ct'), (l.get('kept') or {}).get('id'))
                                             for l in ls], win.Views.same_write(ls[0], ls[1]) if len(ls) == 2 else None)


def c_undo_later():
    plat, k, v, pa, folder, x, A, B = two_writes('samew-undo')
    ls = changes(plat, x)
    r = v.undo(pa, ls[-1]['n'])
    got = cw.rd(x)
    return (got == A, 'Undo of line %s: ok %s; x.txt now %r (A %s, the bytes before L1 %s)'
            % (ls[-1]['n'], r.get('ok'), got, got == A, got == b'V0 before both copies....'))


def c_tap():
    plat, k, v, pa, pb, dd, folder = cw.person_world('samew-tap')
    C = os.path.join(pa, 'r25')
    P = {n: os.path.join(C, n) for n in ('a.txt', 'b.txt', 'c.txt', 'd.txt', 'x.txt')}
    for n, p in P.items():
        cw.wr(p, (n * 5).encode())
    k.scan()
    k.tick()
    plat.clock += 60
    A, B = b'A: what the first copy put', b'B: the wreck copied this!!'
    assert len(A) == len(B)
    kept_copy(plat, k, P['x.txt'], A)         # the person's own copy-keeping write, minutes before
    v.pump(force=True)
    plat.clock += k.cfg.interval + 1
    k.tick()
    plat.clock += 120
    before = {n: sha(p) for n, p in P.items()}
    for n in ('a.txt', 'b.txt', 'c.txt', 'd.txt'):
        os.remove(P[n])
    cw.ev(plat, k, *[(win.REMOVED, P[n]) for n in ('a.txt', 'b.txt', 'c.txt', 'd.txt')])
    kept_copy(plat, k, P['x.txt'], B)         # the wreck's own copy that keeps the time
    v.pump(force=True)
    m = moments.model(read_view(folder)['list'], plat.now() + 5)
    ids = [i for mm in m['moments'] for o in mm['open'][:1] for i in o['ids']]
    for i in ids:
        v.pump(force=True)
        if any(g['id'] == i and g['undone'] for g in read_view(folder)['list']['groups']):
            continue
        v.undo(pa, i)
    v.pump(force=True)
    wrong = [n for n, p in P.items() if sha(p) != before[n]]
    return bool(ids) and not wrong, 'tap ids %s; not as just before the wreck: %s; x.txt %r' % (ids, wrong, cw.rd(P['x.txt']))


def c_one_write():
    plat, k, v, pa, pb, dd, folder = cw.person_world('samew-one')
    c = os.path.join(pa, 'r24', 'c.txt')
    cw.wr(c, b'c before the wreck')
    k.scan()
    k.tick()
    before = sha(c)
    plat.clock += 60
    with open(c, 'wb') as f:
        f.write(b'c overwritten by the wreck')
    cw.ev(plat, k, (win.MODIFIED, c))
    plat.clock += 2.3
    k.tick()                                  # ScriptKitty's copy after the write: it holds the wrecked c.txt
    cw.ev(plat, k, (win.MODIFIED, c))         # the same write seen again
    v.pump(force=True)
    ls = changes(plat, c)
    one = len(ls) == 2 and win.Views.same_write(ls[0], ls[1])
    r = v.undo(pa, ls[-1]['n'])                # the later line alone: the bytes before the write (finding 183's fix)
    real = [json.loads(ln) for ln in open(os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', 'e-diary-tail.jsonl'),
                                          encoding='utf-8-sig') if ln.strip().startswith('{')]
    by = {x['n']: x for x in real}
    old = win.Views.same_write(by[179], by[183]) and win.Views.same_write(by[180], by[184])
    return (one and sha(c) == before and old,
            'fake lines %s, one write %s; Undo of the later line: c.txt as before %s; run 24 179/183 and 180/184 one write %s'
            % ([(l['n'], l.get('mt'), l.get('ct')) for l in ls], one, sha(c) == before, old))


check('kept_time_two_lines: two copies keeping one last-write time are two lines and two writes', c_two_lines)
check('undo_later_gives_first: the Undo of the later line alone gives the bytes the first copy wrote', c_undo_later)
check('tap_over_kept_time_copy: a wreck that copies such a file over x.txt: the tap gives every file as just before it', c_tap)
check('one_write_still_one: one write seen twice is still one write (finding 183), on the fake and on run 24\'s lines', c_one_write)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
