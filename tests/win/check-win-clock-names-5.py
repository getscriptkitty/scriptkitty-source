#!/usr/bin/env python3
"""Windows: a clock-time go-back never calls a file "already gone" when the clock was set back past its time while the
service ran, before a stop, a delete and a restart (lane clock-names-5; gate on fac6be9, 11-28, FAIL: Windows, the
clock set back across T while the service runs, then a stop, a delete, a restart).

The gate: T, the service heard after T, the clock set back to before T while it still ran, its heartbeat wrote
progress.json again (`at` now before T), it stopped, a file was deleted (after T, in real time), it started again.
fac6be9's up_note saw `at` before now, wrote down_from, the stop's span ended before T, gone_when said 'before', and the
file was said already gone (hidden), exit 0, unnamed, though it was there at T and owed.
The fix: write_progress keeps heard_max, the latest time any service heard, read back from progress.json each time so
it outlives a restart and is never lowered by a clock set back; up_note keeps the later of `at` and heard_max as
clock_back_from when it is after now, so unheard_spans says nothing can be told (lane clock-names-4).

  clockback-running  the scene above, through write_progress and read_progress, `sk back T`: exit 1, each of d3's
                     files NOT PUT BACK, none said already gone.
  progress           write_progress, the clock set back, write_progress: `at` follows the clock, heard_max stays.
  start-line         up_note with `at` before now and heard_max after it: clock_back_from is heard_max, no down_from.

CONTROL: fac6be9's skd/win.py (SK_CN5_BASE) fails all three.
REAL: skd/win.py Keeper.write_progress, read_progress, up_note, Cli.back_to, _name_losses, unheard_spans, gone_when on
tests/win/check-win.py's fake platform.  STAND-IN: the service's heartbeat is a call to write_progress, its stop is
read_progress (what serve reads before it starts), its restart is up_note; serve is not run, and the clock is the fake
platform's.  BACK_WAIT and MARK_WAIT are 0.  Not covered: a real clock change on a VM; a clock set back by less than
the time the service takes to start again (its start line's time is then after heard_max, so nothing shows it).
"""
import importlib.util, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn5_win_cn3', os.path.join(HERE, 'check-win-clock-names-3.py'))
cn3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn3)
cn2, nl, win, need = cn3.cn2, cn3.nl, cn3.win, cn3.need
BASE = os.environ.get('SK_CN5_BASE') or 'fac6be9'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def c_running(mod, case='cn5-back'):
    w = cn3.base_world(mod, case)
    plat, k, T = w['plat'], w['k'], w['T']
    k.write_progress()                          # the running service's heartbeat, after T
    plat.clock -= (plat.now() - T) + 5          # the clock set back past T while it runs
    k.write_progress()                          # its next heartbeat: `at` is before T now
    was = k.read_progress()                     # it stops: what the next service reads before it starts
    plat.clock += 1
    lost = cn2.folder(w, 3)
    for f in lost:
        os.remove(f)                            # gone after T in real time, with no line
    plat.clock += 1
    cn2.up(mod, k, was)                         # the start line, its time before T
    plat.clock += 30
    k.write_progress()                          # the restarted service's heartbeat (lane clock-names-6, gate on b451cd5:
                                                # without it progress.json was 32 s old, "silent", exit 3 on both trees)
    rc, said = cn3.back_beat(w)                 # its next heartbeat after the press: back_to's need is the press time
                                                # (lane clock-names-6, gate on 91e703e: `at` == need was 'early', exit 3)
    lines = [x for x in cn2.npb(said) if any(f in x for f in lost)]
    named = [f for f in lost if any(f in x for x in lines)]
    need(not any(f in x for f in lost for x in cn2.gone_lines(said)), 'clockback-running: an owed file said already '
         'gone: %s' % cn2.gone_lines(said)[:1])
    need(rc == 1 and len(named) == len(lost), 'clockback-running: exit %s, %d of %d named NOT PUT BACK: %s'
         % (rc, len(named), len(lost), '\n'.join(said)[-400:]))


def _mk(mod, case):
    plat, k, _cli, _root, _out, _vol = nl.mk(case) if mod is win else nl.old_mk(mod, case) + (None, None, None)
    return plat, k


def c_progress(mod, case='cn5-prog'):
    plat, k = _mk(mod, case)
    k.write_progress()
    t0 = plat.now()
    plat.clock -= 50
    k.write_progress()
    j = k.read_progress()
    need(j and j['at'] < t0 - 40 and abs((j.get('heard_max') or 0) - t0) < 0.01, 'progress: %s' % (j,))


def c_start_line(mod, case='cn5-line'):
    plat, k = _mk(mod, case)
    t0 = plat.now()
    n = k.up_note({'at': t0 - 10, 'heard_max': t0 + 100})
    ln = [x for x in k.diary.read() if x.get('n') == n]
    need(ln and abs(ln[0].get('clock_back_from', 0) - (t0 + 100)) < 0.01 and 'down_from' not in ln[0],
         'start-line: %s' % ln)


CASES = [('clockback-running', lambda m: c_running(m, 'cn5-ctl-back')),
         ('progress', lambda m: c_progress(m, 'cn5-ctl-prog')),
         ('start-line', lambda m: c_start_line(m, 'cn5-ctl-line'))]


def control():
    m, src = nl.tree_at(BASE, 'win_cn5_base')
    need('def clock_went_back(' in src and 'heard_max' not in src, 'CONTROL: %s is not the tree before this fix' % BASE)
    res = {n: cn3.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    bad = [n for n, v in res.items() if v is None]
    need(not bad, 'CONTROL: %s passed a case, so the check does not show the bug: %s' % (BASE, bad))


CHECKS = [('clockback-running: the clock set back past T while the service ran, then a stop, a delete, a restart: '
           'exit 1, each NOT PUT BACK, none "already gone"', lambda: c_running(win)),
          ('progress: write_progress keeps heard_max across a clock set back', lambda: c_progress(win)),
          ('start-line: up_note keeps a heard_max later than now as clock_back_from', lambda: c_start_line(win)),
          ('CONTROL: %s fails all three [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
