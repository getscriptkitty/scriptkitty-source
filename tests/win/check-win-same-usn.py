#!/usr/bin/env python3
"""Two time-keeping copies from sources with equal last-write time, ChangeTime and size are two writes (round 8).

Round 8 left (Windows run 25, sandbox/winrec/run-25 (196)): cmd's copy and robocopy /COPY:DAT give the destination the
SOURCE's last-write time AND ChangeTime, so two such copies from sources whose last-write time, ChangeTime and size are all
equal leave two change lines with equal `mt`, `ct` and size, and Views.same_write read them as ONE write: the Undo of the
later one alone (or the tap, oldest line last) was moved to the earlier line and wrote the file as it was before BOTH,
losing what the first copy wrote.
Now a change line also carries the file's USN (`usn`, Platform.ctime_usn: FSCTL_READ_FILE_USN_DATA through the handle
the change time is read with), and same_write and the late-echo test need it equal where both carry it. Measured on Windows
(run 26 in sandbox/winrec/README.md, sandbox/winrec/run-26/): the USN of such two copies differs, a read does not move
it, and 35 pairs of lines of one write noticed twice kept one USN.

REAL: skd/win.py (Keeper._inplace: the diary lines; Views.undo, same_write, _oldest_same_change), ui/moments.py for the tap.
STAND-IN: Windows itself (tests/win/check-win.py's Disks fake and person_world; os.utime as the tool that keeps the time).
The fake's ChangeTime is held at ONE value for every write (as NTFS gives two copies of equal sources); its USN is Linux's
st_ctime_ns, which every write moves and a read does not (NTFS's own numbers are the VM run's).
Checks:
 two_copies_two_writes: two copies with equal mt, ct and size are two lines with different usn; same_write says two.
 undo_later_gives_first: the Undo of the later line alone writes the bytes the first copy wrote (SHA-256).
 tap_over_equal_sources: a wreck (4 deletes) that also copies such a file over x.txt: the tap gives every file as just
   before the wreck, x.txt the first copy's bytes.
 second_copy_in_one_interval: run 26's real case (q-x3b.txt): the second copy 105 s after the first with no shadow copy
   between had NO line (Keeper._inplace's late-echo test: same copy, size, mt, ct, within LATE_ECHO); now the echo test
   needs the usn equal too: the copy has its line, and one write noticed again 30 s on still has none. Its Undo gives the
   file as before both copies (no copy holds A: one shadow interval), as for any two writes in one interval.
 one_write_still_one: run 24 finding 183's shape (one write, ScriptKitty's copy, the same write seen again), ct held too:
   one usn, one write, and the Undo of the later line gives c.txt as before; run 24's real lines (no ct, no usn) and run
   25's (ct, no usn) keep the old rule.
CONTROL: the parent ff5c05f fails all five: two_copies_two_writes, undo_later_gives_first and tap_over_equal_sources
(it wrote x.txt as before both copies), second_copy_in_one_interval (one line), and one_write_still_one only because its
lines carry no usn
(tests/win-same-usn-control-20261123.txt)."""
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
CT = 134398835548624401          # the ChangeTime both sources have (NTFS: the copy takes its source's)


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def ntfs_like(plat):
    """ChangeTime one value for every write (equal sources); USN moved by every write, not by a read."""
    def usn(p):
        try:
            return os.stat(p, follow_symlinks=False).st_ctime_ns
        except OSError:
            return None
    plat.ctime = lambda p: CT if os.path.exists(p) else None
    plat.ctime_usn = lambda p: ((CT, usn(p)) if os.path.exists(p) else (None, None))
    return plat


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
    ntfs_like(plat)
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
    plat, k, v, pa, folder, x, A, B = two_writes('sameu-two')
    ls = changes(plat, x)
    ok = (len(ls) == 2 and ls[0].get('mt') == ls[1].get('mt') == M and ls[0]['size'] == ls[1]['size']
          and ls[0].get('ct') == ls[1].get('ct') == CT and ls[0].get('usn') != ls[1].get('usn')
          and not win.Views.same_write(ls[0], ls[1]))
    return ok, 'lines %s; same_write %s' % ([(l['n'], l.get('mt'), l['size'], l.get('ct'), l.get('usn')) for l in ls],
                                            win.Views.same_write(ls[0], ls[1]) if len(ls) == 2 else None)


def c_undo_later():
    plat, k, v, pa, folder, x, A, B = two_writes('sameu-undo')
    ls = changes(plat, x)
    r = v.undo(pa, ls[-1]['n'])
    got = cw.rd(x)
    return (got == A, 'Undo of line %s: ok %s; x.txt now %r (A %s, the bytes before L1 %s)'
            % (ls[-1]['n'], r.get('ok'), got, got == A, got == b'V0 before both copies....'))


def c_tap():
    plat, k, v, pa, pb, dd, folder = cw.person_world('sameu-tap')
    ntfs_like(plat)
    C = os.path.join(pa, 'r26')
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
    kept_copy(plat, k, P['x.txt'], B)         # the wreck's own copy, from a source equal in mt, ct and size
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
    plat, k, v, pa, pb, dd, folder = cw.person_world('sameu-one')
    ntfs_like(plat)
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
    one = len(ls) == 2 and ls[0].get('usn') is not None and ls[0].get('usn') == ls[1].get('usn') and win.Views.same_write(ls[0], ls[1])
    r = v.undo(pa, ls[-1]['n'])
    real = [json.loads(ln) for ln in open(os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', 'e-diary-tail.jsonl'),
                                          encoding='utf-8-sig') if ln.strip().startswith('{')]
    by = {x['n']: x for x in real}
    old = win.Views.same_write(by[179], by[183]) and win.Views.same_write(by[180], by[184])
    txt = ''.join(ln.rstrip('\r\n') for ln in open(os.path.join(ROOT, 'sandbox', 'winrec', 'run-25', 'n-diary-x.jsonl'),
                                                   encoding='utf-8-sig'))      # its lines are wrapped at 120
    r25, i, dec = [], 0, json.JSONDecoder()
    while '{' in txt[i:]:
        x, i = dec.raw_decode(txt, txt.index('{', i))
        r25.append(x)
    x25 = {x['n']: x for x in r25}
    two25 = 149 in x25 and 170 in x25 and not win.Views.same_write(x25[149], x25[170])
    return (one and sha(c) == before and old and two25,
            'fake lines %s, one write %s; Undo of the later line: c.txt as before %s; run 24 179/183 and 180/184 one write %s; '
            'run 25 149/170 (ct differs) two writes %s'
            % ([(l['n'], l.get('mt'), l.get('ct'), l.get('usn')) for l in ls], one, sha(c) == before, old, two25))


def c_echo_window():
    """Run 26's real case (sandbox/winrec/run-26, q-x3b.txt): the second copy 105 s after the first, no shadow copy between,
    so the late-echo test of Keeper._inplace (same shadow copy, size, mt, ct, within LATE_ECHO) saw it as the first write's
    echo and wrote no line. And one write noticed twice in that window still gets one line."""
    plat, k, v, pa, pb, dd, folder = cw.person_world('sameu-echo')
    ntfs_like(plat)
    x = os.path.join(pa, 'docs', 'x.txt')
    cw.wr(x, b'V0 before both copies....')
    k.scan()
    k.tick()
    plat.clock += 60
    A, B = b'A: what the first copy put', b'B: what the 2nd copy put!!'
    kept_copy(plat, k, x, A)                  # L1
    v.pump(force=True)
    plat.clock += 30
    cw.ev(plat, k, (win.MODIFIED, x))         # the same write noticed again, 30 s on: no line
    v.pump(force=True)
    n1 = len(changes(plat, x))
    plat.clock += 75                          # 105 s after the first copy, no k.tick: one shadow interval
    kept_copy(plat, k, x, B)                  # L2
    v.pump(force=True)
    ls = changes(plat, x)
    r = v.undo(pa, ls[-1]['n']) if len(ls) == 2 else {}
    got = cw.rd(x)
    ok = n1 == 1 and len(ls) == 2 and ls[0].get('usn') != ls[1].get('usn') and not win.Views.same_write(ls[0], ls[1])
    return ok, ('lines after the first copy and its echo: %d; after the second copy: %d %s; the Undo of the later line: ok %s '
                '(%s), x.txt now %r' % (n1, len(ls), [(l['n'], l.get('ct'), l.get('usn')) for l in ls], r.get('ok'),
                                        (r.get('error') or r.get('message') or '')[:160], got))


check('two_copies_two_writes: two copies keeping one last-write time and one ChangeTime are two lines and two writes', c_two_lines)
check('undo_later_gives_first: the Undo of the later line alone gives the bytes the first copy wrote', c_undo_later)
check('tap_over_equal_sources: a wreck that copies such a file over x.txt: the tap gives every file as just before it', c_tap)
check('second_copy_in_one_interval: a second such copy 105 s after the first, no shadow copy between, has its own line', c_echo_window)
check('one_write_still_one: one write seen twice is still one write (finding 183), on the fake and on runs 24 and 25', c_one_write)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
