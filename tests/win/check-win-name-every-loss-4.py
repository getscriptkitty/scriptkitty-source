#!/usr/bin/env python3
"""Windows: the gate on branch name-every-loss-2 564786d (the name-every-loss-3-gate notes, kept private), F1 and F2
(lane nl4-1127).

  F1  the window's clock-time go-back, when no line after T falls in the person's profile and the only loss is files the
      diary saw made after the newest copy (lost with no line): main feee01e answered {"ok": true, "nothing": true} and
      never ran the loss look, though its own preview and `sk back` for the same T named them.  Now: ok false, all named.
  F1-calm  the same window clock-time go-back with nothing lost: still {"ok": true, "nothing": true}, no steps.
  F2  a file whose line falls DURING create_shadow (after the copy's instant, before the call returns) was taken to be
      in the copy (the copy's time was read after the call), so lost with no line it went unnamed, exit 0.  Now the
      bound is the time before the call: named, exit 1.  Shapes: `sk mark` (its own copy) and a clock time.
  F2-incopy  a file made during the call but before the copy's instant is in the copy: lost with no line, named once
      (by the walk), exit 1.
  F2-calm  the same slow copy with the file kept: exit 0, no NOT CHECKED, nothing named.

CONTROL: main feee01e (SK_NAMELOSS4_MAIN) must fail F1 and both F2 cases and pass every calm case.
REAL: skd/win.py Keeper.copy (create_shadow call), Cli.mark, Cli.back_to, _plan, _do, _name_losses, _made_since,
Views.back_ask / _put_back, on tests/win/check-win.py's fake platform.  SUBSTITUTED: a shadow copy is a copy of the fake
volume made at the instant create_shadow is called; the time VSS takes inside the call is the fake clock moved by hand
(its real width on a PC is not measured here).
"""
import importlib.util, os, shutil, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('nl_win_4', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
win, need, wr = nl.win, nl.need, nl.wr
MAIN = os.environ.get('SK_NAMELOSS4_MAIN') or 'feee01e'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def f1(mod, fate='lost', case=None):
    """5 files made after the copy (lines heard), T = now, then lost with no line ('lost') or kept ('there');
    nothing else changes after T.  The window's own clock-time go-back."""
    w = nl.world(mod, case or 'nl4-f1-' + fate)
    plat, k = w['plat'], w['k']
    nd = os.path.join(w['base'], 'dnew')
    newf = [os.path.join(nd, 'n%02d.bin' % i) for i in range(5)]
    t = plat.now()
    for f in newf:
        wr(f, b'new ' + f.encode())
    k.handle([(mod.ADDED, f, t) for f in newf])
    plat.clock += 5
    T = plat.now()
    plat.clock += 5
    if fate == 'lost':
        shutil.rmtree(nd)                      # gone, no line
    plat.clock += 5
    pv = mod.Views(k).back_ask(w['root'], {'cmd': 'back', 't': T, 'dry': True})
    r = mod.Views(k).back_ask(w['root'], {'cmd': 'back', 't': T})
    nr = ' '.join(str(x.get('path')) for x in r.get('not_restored') or [] if isinstance(x, dict))
    named = [f for f in newf if f in nr]
    if fate == 'lost':
        pvn = ' '.join(str(x.get('path')) for x in pv.get('not_restored') or [] if isinstance(x, dict))
        need(all(f in pvn for f in newf), 'F1 case: the preview did not name the 5 (%s)' % str(pv)[:200])
        need(r.get('ok') is False and not r.get('nothing') and len(named) == len(newf),
             'F1: ok %s, nothing %s, named %d of %d: %s' % (r.get('ok'), r.get('nothing'), len(named), len(newf),
                                                            str(r)[:240]))
    else:
        nc = [s for s in r.get('steps') or [] if 'NOT CHECKED' in str(s)]
        need(r.get('ok') is True and not named and not nc and all(os.path.exists(f) for f in newf),
             'F1-calm: ok %s, named %d, NOT CHECKED %s: %s' % (r.get('ok'), len(named), nc[:1], str(r)[:240]))


def slow_copy(plat, before=(), during=(), k=None, mod=None):
    """create_shadow made slow: files in `before` are written inside the call before the copy's instant (so the copy
    holds them), files in `during` after it (the copy does not), each with its line; the call returns 2 s later."""
    orig = plat.create_shadow
    ev = []

    def slow(vol):
        plat.clock += 0.5
        for f in before:
            wr(f, b'before ' + f.encode())
            ev.append((mod.ADDED, f, plat.now()))
        r = orig(vol)                          # the copy's instant
        plat.clock += 1.0
        for f in during:
            wr(f, b'during ' + f.encode())
            ev.append((mod.ADDED, f, plat.now()))
        plat.clock += 1.0
        return r
    plat.create_shadow = slow
    return orig, ev


def f2(mod, kind, fate='lost', where='during', case=None):
    w = nl.world(mod, case or 'nl4-f2-%s-%s-%s' % (kind, fate, where))
    plat, k = w['plat'], w['k']
    nf = os.path.join(w['base'], 'during.bin')
    plat.clock += 5
    orig, ev = slow_copy(plat, before=[nf] if where == 'before' else [], during=[nf] if where == 'during' else [],
                         k=k, mod=mod)
    n0 = len(k.reg.ours())
    said = []
    mod.Cli(k, say=said.append).mark()        # a second bookmark, its own copy
    plat.create_shadow = orig
    need(len(k.reg.ours()) == n0 + 1, 'F2 case: the mark made no copy: %s' % said)
    k.handle(ev)                               # the line, heard
    plat.clock += 5
    w['T'] = k.reg.marks()[max(k.reg.marks())] if kind == 'mark' else plat.now()
    plat.clock += 5
    if fate == 'lost':
        os.remove(nf)                          # lost, no line
    plat.clock += 5
    rc, said = nl.back(w)
    txt = '\n'.join(said)
    nc = [x for x in said if 'NOT CHECKED' in x]
    if fate == 'lost':
        own, _c, unc = nl.account(said, [nf])
        need(rc not in (0, None) and not unc, 'F2 %s %s: exit %s, unnamed %d: %s' % (kind, where, rc, len(unc),
                                                                                    txt[-300:]))
        need(txt.count(nf) == 1 or (where == 'before' and txt.count(nf) >= 1),
             'F2 %s %s: named %d times' % (kind, where, txt.count(nf)))
    else:
        need(rc == 0 and not nc and nf not in txt and os.path.exists(nf) and not nl.missing(w),
             'F2-calm %s: exit %s, NOT CHECKED %s, named %s: %s' % (kind, rc, nc[:1], nf in txt, txt[-300:]))


CASES = [('F1', lambda m: f1(m)),
         ('F2-mark', lambda m: f2(m, 'mark')),
         ('F2-time', lambda m: f2(m, 'time')),
         ('calm-F1', lambda m: f1(m, 'there')),
         ('calm-F2-mark', lambda m: f2(m, 'mark', 'there')),
         ('calm-F2-time', lambda m: f2(m, 'time', 'there')),
         ('calm-F2-incopy-mark', lambda m: f2(m, 'mark', 'lost', 'before'))]


def control():
    m, src = nl.tree_at(MAIN, 'win_nl4_main')
    need("'t0': before" not in src, 'CONTROL: %s already has this fix' % MAIN)
    res = {n: nl.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control main %s %s: %s' % (MAIN, n, (v or 'PASSED')[:170]), flush=True)
    passed = [n for n, v in res.items() if not n.startswith('calm') and v is None]
    need(not passed, 'CONTROL: main %s passed %s, so the check does not show the bug there' % (MAIN, passed))
    not_calm = [n for n, v in res.items() if n.startswith('calm') and v is not None]
    need(not not_calm, 'CONTROL: main %s not calm on %s, so the guard itself is wrong' % (MAIN, not_calm))


CHECKS = [('F1: window clock-time go-back, the only loss is files made after the copy, nothing after T: ok false, all '
           'named (its preview names them too)', lambda: f1(win)),
          ('F1-calm: the same go-back, nothing lost: ok true, nothing named, no NOT CHECKED', lambda: f1(win, 'there')),
          ('F2 mark: a file whose line falls during create_shadow, lost with no line: named once, exit 1',
           lambda: f2(win, 'mark')),
          ('F2 time: the same, a clock-time go-back: named once, exit 1', lambda: f2(win, 'time')),
          ('F2-incopy: made during the call before the copy\'s instant (in the copy), lost: named, exit 1',
           lambda: f2(win, 'mark', 'lost', 'before')),
          ('F2-calm mark: the slow copy, the file kept: exit 0, no NOT CHECKED, nothing named',
           lambda: f2(win, 'mark', 'there')),
          ('F2-calm time: the same, a clock time: exit 0, no NOT CHECKED', lambda: f2(win, 'time', 'there')),
          ('CONTROL: main %s fails F1, F2 mark, F2 time and is calm on every calm case [control fails]' % MAIN,
           control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
