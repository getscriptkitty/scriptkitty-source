#!/usr/bin/env python3
"""Windows: a go-back to a clock time reads every folder of the copy, as a go-back to a bookmark does (found
in testing 27 Nov; the limits page of 1f13c1d said "Two gaps are left. The first").

On main 1f13c1d, _loss_scope read the whole tree only when T was a bookmark's time.  A go-back to a clock time read the
copy only in the folders it put something back in, so a file in the copy that was lost with no change written down, in a
folder nothing else in that go-back touched, went unnamed and the go-back could end exit 0 (the window: ok true).

  G1-cli      `sk back <time>`, one change heard after T in d0 (put back), a file of d4 lost with no line: exit 1, named.
  G1-nothing  the same with nothing heard after T at all: exit 1, named (main: "put back: 0 ... not put back: 0", exit 0).
  G1-deep     the lost file 3 folders down under a folder nothing touched: named.
  G1-window   the window's own clock-time go-back (Views.back_ask): ok false, named; its preview names it too.
  G1-counted  60 files of d1..d4 lost with no line: counted per folder, every one accounted, exit 1.
  calm        the same clock times with nothing lost: exit 0 (window ok true), no NOT CHECKED, nothing named.
  calm-gone   a folder deleted with its lines before T: not named (the diary says it was gone at T).

CONTROL: main 1f13c1d's skd/win.py (SK_CLOCKNAMES_MAIN) fails every G case and is calm on every calm case.
REAL: skd/win.py Keeper, Cli.mark, Cli.back_to, _plan, _loss_scope, _name_losses, _made_since, Views.back_ask, on
tests/win/check-win.py's fake platform (a shadow copy is a copy of the fake volume).  Not covered: real VSS (VM proof
in the clock-names report).
"""
import importlib.util, os, shutil, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn_win_nl', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
win, need, wr, rd = nl.win, nl.need, nl.wr, nl.rd
MAIN = os.environ.get('SK_CLOCKNAMES_MAIN') or '1f13c1d'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def scene(mod, case, heard=True, lose=(), deep=False, gone_before=False):
    """nl.world (5 folders of 6 files, `sk mark`, its copy); a clock time T after it.  heard: d0's first file deleted
    after T with its line (the go-back puts it back).  lose: files deleted after T with no line.  -> (w, lost)"""
    extra = (os.path.join('x', 'y', 'z', 'deep.bin'),) if deep else ()
    w = nl.world(mod, case, extra=extra)
    plat, k = w['plat'], w['k']
    w['want'] = {f: nl.body(i) for i, f in enumerate(w['fs'])}
    if gone_before:
        # d3 deleted on purpose, its lines heard, before T: not owed
        d3 = w['dirs'][3]
        gone = [f for f in w['fs'] if os.path.dirname(f) == d3]
        shutil.rmtree(d3)
        t = plat.now()
        plat.clock += 1
        k.handle([(mod.REMOVED, f, t) for f in gone] + [(mod.REMOVED, d3, t)])
        w['fs'] = [f for f in w['fs'] if f not in gone]
    plat.clock += 5
    w['T'] = plat.now()                        # a clock time, not a bookmark's
    plat.clock += 5
    if heard:
        f0 = w['fs'][0]
        os.remove(f0)
        t = plat.now()
        plat.clock += 1
        k.handle([(mod.REMOVED, f0, t)])
    for f in lose:
        os.remove(f)                           # lost: no line
    plat.clock += 5
    return w, list(lose)


def missing(w):
    return [f for f in w['fs'] if rd(f) != w['want'][f]]


def d4(w, n=1):
    return [f for f in w['fs'] if os.path.dirname(f) == w['dirs'][4]][:n]


def g_cli(mod, heard=True, case='cn-g1'):
    w, _ = scene(mod, case, heard)
    lost = d4(w)
    for f in lost:
        os.remove(f)
    rc, said = nl.back(w)
    miss = missing(w)
    need(miss == lost, 'G1: missing %s, expected %s' % (miss, lost))
    nl.rule(rc, said, miss, 'G1 %s' % ('heard' if heard else 'nothing heard'))
    if heard:
        need(rd(w['fs'][0]) == w['want'][w['fs'][0]], 'G1: d0\'s file with its line was not put back')


def g_deep(mod, case='cn-g1-deep'):
    w, _ = scene(mod, case, True, deep=True)
    lost = [w['fs'][-1]]
    need(lost[0].endswith('deep.bin'), 'G1-deep case: %s' % lost)
    os.remove(lost[0])
    rc, said = nl.back(w)
    nl.rule(rc, said, missing(w), 'G1-deep')


def g_counted(mod, case='cn-g1-counted'):
    w, _ = scene(mod, case, True)
    lost = [f for f in w['fs'] if os.path.dirname(f) != w['dirs'][0]]
    for f in lost:
        os.remove(f)
    rc, said = nl.back(w)
    miss = missing(w)
    need(len(miss) == len(lost) == 24, 'G1-counted case: %d missing' % len(miss))
    nl.rule(rc, said, miss, 'G1-counted')


def g_window(mod, case='cn-g1-window'):
    w, _ = scene(mod, case, False)
    lost = d4(w, 2)
    for f in lost:
        os.remove(f)
    pv = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T'], 'dry': True})
    r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T']})
    rows = lambda x: ' '.join(str(q.get('path')) for q in x.get('not_restored') or [] if isinstance(q, dict))  # noqa
    named = [f for f in lost if f in rows(r)]
    need(all(f in rows(pv) for f in lost), 'G1-window preview: named %d of %d: %s'
         % (len([f for f in lost if f in rows(pv)]), len(lost), str(pv)[:200]))
    need(r.get('ok') is False and len(named) == len(lost), 'G1-window: ok %s, nothing %s, named %d of %d: %s'
         % (r.get('ok'), r.get('nothing'), len(named), len(lost), str(r)[:240]))


def calm(mod, via, heard=True, gone_before=False, case='cn-calm'):
    w, _ = scene(mod, '%s-%s-%s-%s' % (case, via, heard, gone_before), heard, gone_before=gone_before)
    if via == 'window':
        r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T']})
        nc = [s for s in r.get('steps') or [] if 'NOT CHECKED' in str(s)]
        need(r.get('ok') is True and not r.get('not_restored') and not nc,
             'calm window: ok %s, not_restored %s, NOT CHECKED %s' % (r.get('ok'), r.get('not_restored'), nc[:1]))
        return
    rc, said = nl.back(w)
    txt = '\n'.join(said)
    nc = [x for x in said if 'NOT CHECKED' in x]
    need(rc == 0 and not nc and 'NOT PUT BACK' not in txt and not missing(w),
         'calm %s: exit %s, NOT CHECKED %s, missing %s: %s' % ('gone-before' if gone_before else via, rc, nc[:1],
                                                               missing(w)[:2], txt[-300:]))
    if gone_before:
        d3 = w['dirs'][3]
        need(d3 not in txt and not os.path.exists(d3), 'calm-gone: the folder deleted with its lines before T was '
             'named or put back: %s' % txt[-300:])


CASES = [('G1-cli', lambda m: g_cli(m, True, 'cn-ctl-g1')),
         ('G1-nothing', lambda m: g_cli(m, False, 'cn-ctl-g1n')),
         ('G1-deep', lambda m: g_deep(m, 'cn-ctl-deep')),
         ('G1-counted', lambda m: g_counted(m, 'cn-ctl-cnt')),
         ('G1-window', lambda m: g_window(m, 'cn-ctl-win')),
         ('calm-cli', lambda m: calm(m, 'cli', True, case='cn-ctl-calm')),
         ('calm-nothing', lambda m: calm(m, 'cli', False, case='cn-ctl-calm')),
         ('calm-window', lambda m: calm(m, 'window', False, case='cn-ctl-calm')),
         ('calm-gone', lambda m: calm(m, 'cli', True, True, case='cn-ctl-calm'))]


def control():
    m, src = nl.tree_at(MAIN, 'win_cn_main')
    need('if T in set(self.k.reg.marks().values()):' in src, 'CONTROL: %s already has this fix' % MAIN)
    res = {n: nl.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control main %s %s: %s' % (MAIN, n, (v or 'PASSED')[:170]), flush=True)
    passed = [n for n, v in res.items() if not n.startswith('calm') and v is None]
    need(not passed, 'CONTROL: main %s passed %s, so the check does not show the gap there' % (MAIN, passed))
    not_calm = [n for n, v in res.items() if n.startswith('calm') and v is not None]
    need(not not_calm, 'CONTROL: main %s not calm on %s, so the guard itself is wrong' % (MAIN, not_calm))


CHECKS = [('G1 cli: clock time, one change heard after T, a file of an untouched folder lost with no line: exit 1, named',
           lambda: g_cli(win, True)),
          ('G1 nothing heard after T at all, the same loss: exit 1, named', lambda: g_cli(win, False, 'cn-g1n')),
          ('G1 deep: the lost file 3 folders down under a folder nothing touched: named', lambda: g_deep(win)),
          ('G1 counted: 24 files of 4 untouched folders lost: every one named or counted, exit 1', lambda: g_counted(win)),
          ('G1 window: the window\'s clock-time go-back: ok false, both named; its preview names them',
           lambda: g_window(win)),
          ('calm cli: nothing lost: exit 0, no NOT CHECKED, nothing named', lambda: calm(win, 'cli', True)),
          ('calm nothing heard, nothing lost: exit 0', lambda: calm(win, 'cli', False)),
          ('calm window: ok true, no NOT CHECKED', lambda: calm(win, 'window', False)),
          ('calm-gone: a folder deleted with its lines before T is not named', lambda: calm(win, 'cli', True, True)),
          ('CONTROL: main %s fails every G case and is calm on every calm case [control fails]' % MAIN, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
