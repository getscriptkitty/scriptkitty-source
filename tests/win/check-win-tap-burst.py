#!/usr/bin/env python3
"""The room's tap on a tipped plant puts back the whole burst, not only its big line (Windows run 24, README
finding 182: one wreck in the same second deleted and wrote over 6 files in C:\\Users\\dev\\r24 (a big line) and deleted one
file and wrote over one in D:\\r24 (a small line: 2 < moments.BIG_REMOVED). The tap put back C: only and the cat said "They
are back."; D:\\r24\\da.txt and db.bin stayed wrecked until the notebook's own Undo on the D: line).

REAL: skd/win.py (Views.fold and group_of_lines: the engine's list), ui/moments.py (model: the moments, their `open`
lines, `ids` and line), the real diary lines of that wreck (sandbox/winrec/run-24/c-diary-wrecked-r24.jsonl, read off the
VM: lines 110-117, the wreck in C:\\Users\\dev\\r24 and D:\\r24 at 21:00:29); ui/server.py and the window's undo for the second
half.
STAND-IN: for the put-back half, Windows itself (tests/win/check-win.py's Disks fake and person_world: the fake has one
volume, so the engine writes that burst as ONE line there; the half checks that the window's undo of every id of the
tap puts every file back, which is what room.js undo(o.ids) sends, one api/undo per id).
Checks:
 real_two_lines: the engine, over the real lines, makes the wreck two lines in the same second: C: big, D: small.
 tap_takes_the_burst: the room's open moment's `ids` (what room.js tapThing sends) hold both, and its line counts both
   (5 files deleted, 3 changed).
 later_small_stays_out: a small change of the person's own 3 minutes later (same ten-minute moment) is not in the tap.
 far_small_alone_stays: a small line alone, with no big one, still tips nothing (no open moment).
 slow_burst_chained: run 24's fourth wreck (i-diary-tap.jsonl): a line 6 s after the big one, 1 s after a joined one, joins.
 tap_puts_it_all_back: on the fake, the window's undo of each id of the tap: every file holds its SHA-256 from before.
CONTROL: tests/win-tap-burst-control-20261122.txt (this check in a tree of the parent and on the branch; for
slow_burst_chained, of d03b161, whose join was not chained)."""
import copy, hashlib, importlib.util, json, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, server, cw, ev, Service, via_engine, read_view, moments = (ui.win, ui.server, ui.cw, ui.ev, ui.Service, ui.via_engine,
                                                                ui.read_view, ui.moments)
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


# ---- the real lines, through the engine's own grouping, into the room's model
REAL = os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', 'c-diary-wrecked-r24.jsonl')
lines = [json.loads(ln) for ln in open(REAL, encoding='utf-8-sig') if ln.strip()]
wreck = [x for x in lines if 110 <= x['n'] <= 117]
groups = [win.Views.group_of_lines(run, False) for run in win.Views.fold(wreck)]
gs = sorted(groups, key=lambda g: g['t1'])
big = [g for g in gs if moments.size_of(g) == 'big']
small = [g for g in gs if moments.size_of(g) != 'big']
check('real_two_lines: the real wreck is two lines of the engine\'s list in the same second, C: big and D: small',
      len(big) == 1 and len(small) == 1 and big[0]['where'].startswith('C:') and small[0]['where'].startswith('D:')
      and abs(big[0]['t1'] - small[0]['t1']) < 1,
      str([(g['id'], moments.size_of(g), g['where'], g['counts']) for g in gs]))
T = max(g['t1'] for g in gs)
later = copy.deepcopy(small[0]) if small else {}
later.update({'id': 999, 't0': T + 180, 't1': T + 180, 'counts': {'change': 1}, 'overwritten': 1,
              'paths': ['C:\\Users\\dev\\r24\\mine.txt'], 'where': 'C:\\Users\\dev\\r24\\mine.txt', 'n': 1})
room = moments.model({'ok': True, 'groups': gs + [later]}, T + 200)
opn = [o for m in room['moments'] for o in m['open']]
ids = opn[0]['ids'] if opn else []
line = opn[0]['line']['text'] if opn else ''
check('tap_takes_the_burst: the tap\'s ids (room.js tapThing sends o.ids) hold the C: line and the D: line, and its line '
      'counts both', len(opn) == 1 and big and small and set(ids) == {big[0]['id'], small[0]['id']}
      and line.startswith('5 files') and '3 ' in line, 'ids=%s line=%r' % (ids, line))
check('later_small_stays_out: a small change three minutes later is not in the tap', 999 not in ids, 'ids=%s' % ids)
# the fourth wreck of run 24 (sandbox/winrec/run-24/i-diary-tap.jsonl, lines 280-291): 8 s on a busy VM, so the engine wrote
# the C: big line at :43, e.bin alone at :48 and D:\r24\db.bin alone at :49 (6 s after the big line): the tap took e.bin and
# left db.bin wrecked (i-judge-tap.txt). A burst is chained: each line within BURST_SECONDS of a line already in it.
REAL4 = os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', 'i-diary-tap.jsonl')
w4 = [json.loads(ln) for ln in open(REAL4, encoding='utf-8-sig') if ln.strip().startswith('{')]
w4 = [x for x in w4 if 280 <= x['n'] <= 291]
g4 = [win.Views.group_of_lines(run, False) for run in win.Views.fold(w4)]
m4 = moments.model({'ok': True, 'groups': g4}, max(g['t1'] for g in g4) + 20)
ids4 = [i for mm in m4['moments'] for o in mm['open'][:1] for i in o['ids']]
db = [g['id'] for g in g4 if any(str(p).endswith('db.bin') for p in g.get('paths') or [])]
check('slow_burst_chained: the fourth wreck (8 s on a busy VM): the tap\'s ids hold the D: db.bin line 6 s after the big one',
      bool(db) and db[0] in ids4, 'groups %s; ids %s; db.bin line %s' % ([(g['id'], moments.size_of(g), round(g['t1'] % 100, 1)) for g in g4], ids4, db))
alone = moments.model({'ok': True, 'groups': [small[0]] if small else []}, T + 20)
check('far_small_alone_stays: the small D: line alone tips nothing', bool(small) and not any(m['open'] for m in alone['moments']),
      str([m['open'] for m in alone['moments']]))


# ---- the put-back half on the fake: the window's undo of every id of the tap
def sha(p):
    try:
        with open(p, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


plat, k, v, pa, pb, dd, folder = cw.person_world('tap-burst')
C, D = os.path.join(pa, 'r24'), os.path.join(dd, 'proj', 'r24')
F = {'a.txt': (C, b'A' * 1062), 'b.bin': (C, os.urandom(3000)), 'c.txt': (C, b'C' * 1862), 'e.bin': (C, os.urandom(2621)),
     's1.txt': (C, b'S1' * 141), 's2.bin': (C, os.urandom(655)), 'da.txt': (D, b'DA' * 451), 'db.bin': (D, os.urandom(1048))}
P = {n: os.path.join(d, n) for n, (d, _) in F.items()}
for n, (d, data) in F.items():
    cw.wr(P[n], data)
k.scan()
k.tick()
before = {n: sha(P[n]) for n in P}
plat.clock += 120
for n in ('a.txt', 'b.bin', 's1.txt', 's2.bin', 'da.txt'):
    os.remove(P[n])
for n in ('c.txt', 'e.bin', 'db.bin'):
    with open(P[n], 'r+b') as f:
        f.write(b'WRECKED')
ev(plat, k, *[(win.REMOVED, P[n]) for n in ('a.txt', 'b.bin', 's1.txt', 's2.bin', 'da.txt')],
   *[(win.MODIFIED, P[n]) for n in ('c.txt', 'e.bin', 'db.bin')])
v.pump(force=True)
fm = moments.model(read_view(folder)['list'], plat.now() + 5)
fids = [i for m in fm['moments'] for o in m['open'] for i in o['ids']]
app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
for i in fids:
    with Service(v):
        via_engine(folder, lambda i=i: app.undo(i, raw=True))
    v.pump(force=True)
wrong = [n for n in P if sha(P[n]) != before[n]]
check('tap_puts_it_all_back: the window\'s undo of each id of the tap: every file holds its SHA-256 from before',
      bool(fids) and not wrong, 'ids=%s not back: %s' % (fids, wrong))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
