#!/usr/bin/env python3
"""Windows: a clock-time go-back never calls a file "already gone" when the clock was set back past its time while the
service was stopped (lane clock-names-4; gate on 4605bfa, 11-28, FAIL 1, the gate's try clockback-past).

The gate: T, the service last heard after T, stopped, the clock set back to before T, a file deleted (after T, in real
time), the service started again: its start line's time is before T, so the stop's span ended before T, gone_when said
'before', and the file was said "already gone at that time; left as it is", exit 0, though it was there at T and owed.
The fix: up_note keeps the later last-heard time on the line (clock_back_from), and unheard_spans says nothing can be
told when a start line's last-heard time is later than its own (or, in the order written, its time is earlier than a
start line before it): every such file is owed, NOT PUT BACK, as with an older build's diary.

  clockback-past  the scene above, `sk back T`: exit 1, each of d3's files NOT PUT BACK, none said already gone.
  start-line      up_note with a last-heard time later than now: the line keeps it as clock_back_from, no down_from.
  spans           unheard_spans on start lines that show the clock went back (a down_from later than the line's time,
                  written by hand or by an older build; a line earlier than the one written before it): None.  On start
                  lines in order: spans, as before.

CONTROL: 4605bfa's skd/win.py (SK_CN4_BASE) fails all three.
REAL: skd/win.py Keeper.up_note, Cli.back_to, _name_losses, unheard_spans, gone_when on tests/win/check-win.py's fake
platform.  STAND-IN: the service stopped and started again is up_note with the progress time before the clock change;
serve is not run, and the clock is the fake platform's.  BACK_WAIT and MARK_WAIT are 0.  Not covered: a real clock
change on a VM (the gate's VM run follows).
"""
import importlib.util, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn4_win_cn3', os.path.join(HERE, 'check-win-clock-names-3.py'))
cn3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn3)
cn2, nl, win, need = cn3.cn2, cn3.nl, cn3.win, cn3.need
BASE = os.environ.get('SK_CN4_BASE') or '4605bfa'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def c_clockback(mod, case='cn4-back'):
    w = cn3.base_world(mod, case)
    plat, k, T = w['plat'], w['k'], w['T']
    plat.clock += 5
    was = {'at': plat.now()}                    # last heard after T
    plat.clock -= (plat.now() - T) + 3          # stopped; the clock set back past T
    lost = cn2.folder(w, 3)
    plat.clock += 1
    for f in lost:
        os.remove(f)                            # gone after T in real time, with no line
    plat.clock += 1
    cn2.up(mod, k, was)                         # the start line, its time before T
    plat.clock += 30
    rc, said = cn3.back(w)
    lines = [x for x in cn2.npb(said) if any(f in x for f in lost)]
    named = [f for f in lost if any(f in x for x in lines)]
    need(not any(f in x for f in lost for x in cn2.gone_lines(said)), 'clockback-past: an owed file said already gone: %s'
         % cn2.gone_lines(said)[:1])
    need(rc == 1 and len(named) == len(lost), 'clockback-past: exit %s, %d of %d named NOT PUT BACK: %s'
         % (rc, len(named), len(lost), '\n'.join(said)[-400:]))


def c_start_line(mod, case='cn4-line'):
    plat, k, _cli, _root, _out, _vol = nl.mk(case) if mod is win else nl.old_mk(mod, case) + (None, None, None)
    t0 = plat.now()
    n = k.up_note({'at': t0 + 100})
    ln = [x for x in k.diary.read() if x.get('n') == n]
    need(ln and abs(ln[0].get('clock_back_from', 0) - (t0 + 100)) < 0.01 and 'down_from' not in ln[0],
         'start-line: %s' % ln)


def c_spans(mod):
    up = lambda t, n, **kw: dict({'op': 'note', 'up': True, 't': t, 'n': n}, **kw)
    need(mod.unheard_spans([up(10.0, 1), up(50.0, 2, down_from=90.0)]) is None, 'spans: down_from after the line: '
         'not None')
    need(mod.unheard_spans([up(10.0, 1), up(50.0, 2, down_from=40.0), up(30.0, 3)]) is None,
         'spans: a line earlier than the one before it: not None')
    sp = mod.unheard_spans([up(10.0, 1), up(50.0, 2, down_from=40.0)])
    need(sp is not None and len(sp) == 2 and sp[1] == (40.0, 50.0), 'spans: lines in order: %s' % (sp,))


CASES = [('clockback-past', lambda m: c_clockback(m, 'cn4-ctl-back')),
         ('start-line', lambda m: c_start_line(m, 'cn4-ctl-line')), ('spans', c_spans)]


def control():
    m, src = nl.tree_at(BASE, 'win_cn4_base')
    need('def span_words(' in src and 'clock_back_from' not in src, 'CONTROL: %s is not the tree before this fix' % BASE)
    res = {n: cn3.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    bad = [n for n, v in res.items() if v is None]
    need(not bad, 'CONTROL: %s passed a case, so the check does not show the bug: %s' % (BASE, bad))


CHECKS = [('clockback-past: the clock set back past T while stopped: exit 1, each NOT PUT BACK, none "already gone"',
           lambda: c_clockback(win)),
          ('start-line: up_note keeps a last-heard time later than now as clock_back_from', lambda: c_start_line(win)),
          ('spans: start lines that show the clock went back: nothing can be told (None); in order: spans',
           lambda: c_spans(win)),
          ('CONTROL: %s fails all three [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
