#!/usr/bin/env python3
"""Windows: the second gate on branch name-every-loss-2 (the name-every-loss-2-gate notes, kept private), D1 and D2
(lane nl3-1127).

  D1  calm: a window go-back to a bookmark on a PC with a second fixed disk (watched whole by default) ends ok true with
      no NOT CHECKED when nothing is missing, as main does.  The branch tip 9957d1e said "NOT CHECKED: files on ...\\Data
      ... were not looked for from here" and ok false on every such go-back.  Now the window reads the other disk too,
      names a missing file there only when a line says it is this person's (its owner), and says NOT CHECKED, unnamed,
      only when something there IS missing with nothing saying whose it is.
  D1-lost   the other disk lost someone's files with no line: the window still says NOT CHECKED for that disk, ok
      false, and names none of them.
  D1-mine   the other disk lost a file whose line names this person as its owner: the window names it.
  D2  files the diary saw made after the newest shadow copy and before T, lost with no line, are the only loss: named,
      exit 1 (the tip and main: exit 0, unnamed).  Shapes: a window bookmark (no copy of its own), `sk mark` with its
      copy refused (64 used), a clock-time go-back, and the window's own go-back.

CONTROL: the branch tip 9957d1e must fail D1 and every D2 case; main 543c186 must pass D1 (the calm case was calm on
main) and fail D2 (pre-existing there).  SK_NAMELOSS3_TIP / SK_NAMELOSS3_MAIN override the two trees.
REAL: skd/win.py Keeper, Cli.mark, Cli.back_to, _plan, _do, _loss_scope, _name_losses, _made_since, Views.back_ask, on
tests/win/check-win.py's fake platform.  SUBSTITUTED: a shadow copy is a copy of the fake volume; the second disk is a
second watched root on the same fake volume (a real D: is its own volume with its own copies: not covered); a file's
owner is the fake's owners map.
"""
import importlib.util, os, shutil, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('nl_win_3', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
win, need, wr = nl.win, nl.need, nl.wr
TIP = os.environ.get('SK_NAMELOSS3_TIP') or '9957d1e'
MAIN = os.environ.get('SK_NAMELOSS3_MAIN') or '543c186'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def two_disks(mod, case, theirs=('g.bin',), mine_other=()):
    """A profile with 6 files, a second watched root <vol>\\Data (a disk watched whole) holding `theirs`, and
    `mine_other` there owned by this person (the fake's owners map); seen, a copy made, `sk mark`.  -> world dict"""
    if mod is win:
        plat, k, _c, root, _o, _vol = nl.mk(case)
    else:
        plat, k, root = nl.old_mk(mod, case)
    other = os.path.join(plat.vol, 'Data')
    os.makedirs(other, exist_ok=True)
    k.cfg.roots.append(other)
    sid = 'S-1-5-21-1111111111-2222222222-3333333333-1001'
    base = os.path.join(root, 'skb', 'c12')
    fs = [os.path.join(base, 'd0', 'f%03d.bin' % i) for i in range(6)]
    for i, f in enumerate(fs):
        wr(f, nl.body(i))
    th = [os.path.join(other, 'games', x) for x in theirs]
    mo = [os.path.join(other, 'mine', x) for x in mine_other]
    for f in th:
        wr(f, b'other disk ' + f.encode())
    if mo:
        # this person's profile and an owner by folder, as check-win.py's Disks fake does it
        own = {os.path.join(other, 'mine'): sid}
        plat.profiles = lambda: [(sid, root)]
        plat.owner_of = lambda path, also=None: next((v for p, v in own.items() if path == p or path.startswith(p + os.sep)),
                                                     None)
    k.scan()
    if mo:
        # made after the first walk: lines of their own, which carry their owner (Keeper._owner_wanted)
        t = plat.now()
        for f in mo:
            wr(f, b'other disk ' + f.encode())
        k.handle([(mod.ADDED, f, t) for f in mo])
        plat.clock += 2
    k.tick()
    plat.clock += 5
    said = []
    mod.Cli(k, say=said.append).mark()
    plat.clock += 5
    return {'mod': mod, 'plat': plat, 'k': k, 'root': root, 'base': base, 'dirs': [os.path.join(base, 'd0')], 'fs': fs,
            'T': k.reg.marks()[max(k.reg.marks())], 'other': other, 'theirs': th, 'mine_other': mo, 'sid': sid}


def nc_steps(*rs):
    return [x for r in rs for x in (r.get('steps') or []) if 'NOT CHECKED' in str(x)]


def d1_calm(mod, case='nl3-d1-calm'):
    w = two_disks(mod, case)
    nl.wreck(w, w['fs'])                        # every line heard: everything comes back
    m = max(w['k'].reg.marks())
    dry = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 'mark': m, 'dry': True})
    r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 'mark': m})
    need(not nl.missing(w), 'the case: %d files still missing' % len(nl.missing(w)))
    need(r.get('ok') is True and dry.get('ok') is not False and not nc_steps(r, dry),
         'D1: ok %s, preview ok %s, NOT CHECKED %s' % (r.get('ok'), dry.get('ok'), [str(x)[:150] for x in nc_steps(r, dry)]))


def d1_lost(mod, case='nl3-d1-lost'):
    w = two_disks(mod, case, theirs=tuple('g%d.bin' % i for i in range(5)))
    nl.wreck(w, w['fs'])
    shutil.rmtree(os.path.join(w['other'], 'games'))      # someone's files, lost with the queue: no line
    m = max(w['k'].reg.marks())
    r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 'mark': m})
    steps = [x for x in nc_steps(r) if w['other'] in x]
    nr = ' '.join(str(x.get('path')) for x in r.get('not_restored') or [] if isinstance(x, dict))
    need(r.get('ok') is False and steps, 'D1-lost: ok %s, no NOT CHECKED for %s: %s' % (r.get('ok'), w['other'],
                                                                                         r.get('steps')))
    need(not any(f in nr or any(f in str(s) for s in r.get('steps') or []) for f in w['theirs']),
         'D1-lost: named another person\'s file: %s' % nr[:200])


def d1_mine(mod, case='nl3-d1-mine'):
    w = two_disks(mod, case, mine_other=('m0.bin', 'm1.bin'))
    nl.wreck(w, w['fs'])
    for f in w['mine_other']:
        os.remove(f)                           # this person's files on the other disk, lost with no line
    k = w['k']
    owned = [ln for ln in k.diary.read() if ln.get('path') in w['mine_other'] and ln.get('owner') == w['sid']]
    m = max(k.reg.marks())
    v = mod.Views(k)
    v.users = {w['sid']: w['root']}             # what Views._pump reads from the profiles every 30 s
    r = v.back_ask(w['root'], {'cmd': 'back', 'mark': m})
    nr = ' '.join(str(x.get('path')) for x in r.get('not_restored') or [] if isinstance(x, dict))
    if not owned:
        # the service writes no line with an owner for them (seen by the first walk only): nothing says whose they are,
        # so the honest answer is NOT CHECKED for the disk, unnamed, ok false
        need(r.get('ok') is False and [x for x in nc_steps(r) if w['other'] in x],
             'D1-mine (no owner line): ok %s, steps %s' % (r.get('ok'), r.get('steps')))
        print('      D1-mine: no line carries their owner; said NOT CHECKED for the disk instead', flush=True)
        return
    need(r.get('ok') is False and all(f in nr for f in w['mine_other']),
         'D1-mine: ok %s, not named: %s' % (r.get('ok'), nr[:200]))


def d2(mod, kind, case=None):
    """files made (lines written) after the newest copy and before T; then lost with no line, the only loss."""
    w = nl.world(mod, case or 'nl3-d2-' + kind)
    plat, k = w['plat'], w['k']
    nd = os.path.join(w['base'], 'dnew')
    newf = [os.path.join(nd, 'n%02d.bin' % i) for i in range(5)]
    t = plat.now()
    for f in newf:
        wr(f, b'new ' + f.encode())
    k.handle([(mod.ADDED, f, t) for f in newf])
    plat.clock += 5
    if kind in ('window', 'window-ask'):
        m = k.reg.add_mark(plat.now())
        w['T'] = k.reg.marks()[m]
    elif kind == 'failed':
        plat.max_total = len(plat.live)
        said = []
        mod.Cli(k, say=said.append).mark()
        w['T'] = k.reg.marks()[max(k.reg.marks())]
        need(len(k.reg.ours()) == 2 and k.reg.ours()[-1]['t'] < t, 'the case: the mark made a copy after all')
    else:
        w['T'] = plat.now()
    plat.clock += 5
    shutil.rmtree(nd)                          # gone, the service never heard it (its queue was lost)
    plat.clock += 5
    if kind == 'window-ask':
        r = mod.Views(k).back_ask(w['root'], {'cmd': 'back', 'mark': max(k.reg.marks())})
        nr = ' '.join(str(x.get('path')) for x in r.get('not_restored') or [] if isinstance(x, dict))
        named = [f for f in newf if f in nr]
        need(r.get('ok') is False and len(named) == len(newf),
             'D2 window-ask: ok %s, named %d of %d: %s' % (r.get('ok'), len(named), len(newf), str(r)[:200]))
        return
    rc, said = nl.back(w)
    own, _counts, unc = nl.account(said, newf)
    need(rc not in (0, None) and not unc, 'D2 %s: exit %s, %d of %d unnamed' % (kind, rc, len(unc), len(newf)))
    need(all(not os.path.exists(f) for f in newf), 'D2 %s: a lost file came back (no copy holds it)' % kind)


D2_KINDS = ('window', 'failed', 'time', 'window-ask')


def d2_calm(mod, kind, fate, case=None):
    """False-line guards for D2: the same new files deleted WITH their lines before T ('heard'), or still there
    ('there'), with everything else heard: calm, none named."""
    w = nl.world(mod, case or 'nl3-d2c-%s-%s' % (kind, fate))
    plat, k = w['plat'], w['k']
    nd = os.path.join(os.path.dirname(w['base']), 'dnew')      # beside skb\c12, which the wreck below removes
    newf = [os.path.join(nd, 'n%02d.bin' % i) for i in range(5)]
    t = plat.now()
    for f in newf:
        wr(f, b'new ' + f.encode())
    k.handle([(mod.ADDED, f, t) for f in newf])
    plat.clock += 5
    if fate == 'heard':
        shutil.rmtree(nd)
        t = plat.now()
        k.handle([(mod.REMOVED, f, t) for f in newf])
        plat.clock += 5
    if kind == 'window':
        m = k.reg.add_mark(plat.now())
        w['T'] = k.reg.marks()[m]
    else:
        w['T'] = plat.now()
    plat.clock += 5
    nl.wreck(w, w['fs'])                        # every line heard
    rc, said = nl.back(w)
    named = [f for f in newf if f in '\n'.join(said)]
    nc = [x for x in said if 'NOT CHECKED' in x]
    need(not named and rc == 0 and not nc and not nl.missing(w),
         'D2-%s %s: exit %s, named %d, NOT CHECKED %s, missing %d' % (fate, kind, rc, len(named), nc[:1],
                                                                     len(nl.missing(w))))
    if fate == 'there':
        need(all(os.path.exists(f) for f in newf), 'D2-there %s: the new files were touched' % kind)


D2_CALM = (('window', 'heard'), ('time', 'heard'), ('window', 'there'), ('time', 'there'))


def control():
    res = {}
    for rev, tag in ((TIP, 'tip'), (MAIN, 'main')):
        m, src = nl.tree_at(rev, 'win_nl3_' + tag)
        need('def _name_losses(' in src and 'def _made_since(' not in src,
             'CONTROL: %s is not before this fix (no loss look, or the fix already)' % rev)
        res[tag] = {'D1': nl.fails(d1_calm, m, 'nl3-ctl-%s-d1' % tag)}
        for kd in D2_KINDS:
            res[tag]['D2-' + kd] = nl.fails(d2, m, kd, 'nl3-ctl-%s-d2-%s' % (tag, kd))
        for kd, fate in D2_CALM:
            res[tag]['calm-%s-%s' % (fate, kd)] = nl.fails(d2_calm, m, kd, fate, 'nl3-ctl-%s-c-%s-%s' % (tag, kd, fate))
        for n, v in res[tag].items():
            print('      control %s %s %s: %s' % (tag, rev, n, (v or 'PASSED')[:170]), flush=True)
    not_calm = ['%s %s' % (tag, n) for tag in res for n, v in res[tag].items() if n.startswith('calm') and v is not None]
    need(not not_calm, 'CONTROL: not calm on the old trees, so the guard itself is wrong: %s' % not_calm)
    tip_passed = [n for n, v in res['tip'].items() if v is None and not n.startswith('calm')]
    need(not tip_passed, 'CONTROL: the tip %s passed %s, so these checks do not show the bug there' % (TIP, tip_passed))
    need(res['main']['D1'] is None, 'CONTROL: main %s is not calm on D1: %s' % (MAIN, res['main']['D1']))
    main_d2 = [n for n, v in res['main'].items() if n.startswith('D2') and v is None]
    need(not main_d2, 'CONTROL: main %s passed %s (D2 is pre-existing there)' % (MAIN, main_d2))


CHECKS = [('D1: calm window bookmark go-back, a second watched disk, nothing missing: ok true, no NOT CHECKED',
           lambda: d1_calm(win)),
          ('D1-lost: the second disk lost someone\'s files with no line: NOT CHECKED for it, ok false, none named',
           lambda: d1_lost(win)),
          ('D1-mine: the second disk lost this person\'s files with no line: named (or NOT CHECKED if no owner line)',
           lambda: d1_mine(win))]
CHECKS += [('D2 %s: files made after the newest copy, before T, lost with no line: named, exit 1' % kd,
            (lambda kd: lambda: d2(win, kd))(kd)) for kd in D2_KINDS]
CHECKS += [('D2-%s %s: the same files %s: not named, calm' % (fate, kd, 'deleted with their lines before T' if fate ==
                                                               'heard' else 'still there'),
            (lambda kd, fate: lambda: d2_calm(win, kd, fate))(kd, fate)) for kd, fate in D2_CALM]
CHECKS += [('CONTROL: tip %s fails D1 and D2; main %s passes D1, fails D2 [control fails]' % (TIP, MAIN), control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
