#!/usr/bin/env python3
"""Windows: a clock-time go-back never calls a file "already gone" when the clock was set back across its time by less
than the time since the last heartbeat (lane clock-names-6; gate on b451cd5, 11-29, FAIL: a set-back inside one
heartbeat was not seen).

The gate: a heartbeat before T; the clock runs on past T; it is set back to a time before T but still after that
heartbeat; the next heartbeat writes progress.json.  b451cd5's heard_max was the later of the file's and now, both
before T, so the times heard after T were lost: the service stopped, a file was deleted (after T, in real time), it
started again before T by the clock, the stop's span ended before T, and the file was said already gone, exit 0.
The fix: write_progress holds the wall clock against the monotonic clock between two of its writes; the last write's
wall time moved on by the monotonic time since is the latest the clock can have shown, and heard_max takes it when the
wall clock is behind it by more than CLOCK_BACK_TOL.  At the stop (Keeper.down_note) progress.json is written once more,
and a stop line keeps clock_back_from, which unheard_spans reads.

  beat      the scene above, heartbeats through write_progress, `sk back T`: exit 1, each of d3's files NOT PUT BACK,
            none said already gone.
  stop      the set-back after the last heartbeat, then the stop: down_note writes progress.json (heard_max past T) and a
            stop line with clock_back_from; `sk back T` (no restart yet): exit 1, each NOT PUT BACK.
  no-alarm  the wall clock 0.5 s behind the monotonic one between two heartbeats (drift, not a set-back): heard_max is
            now, no clock_back_from, down_note writes no line.

CONTROL: b451cd5's skd/win.py (SK_CN6_BASE) fails beat and stop.
REAL: skd/win.py Keeper.write_progress, down_note, read_progress, up_note, Cli.back_to, _name_losses, unheard_spans,
gone_when on tests/win/check-win.py's fake platform, its mono() a list the check moves with its clock.  STAND-IN: the
heartbeat is a call to write_progress, the stop is read_progress (and down_note), the restart is up_note; serve is not
run.  Not covered: a real clock change on a VM; a service killed without its stop, whose last heartbeat is up to
PROGRESS_EVERY before the kill.
"""
import importlib.util, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn6_win_cn3', os.path.join(HERE, 'check-win-clock-names-3.py'))
cn3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn3)
cn2, nl, win, need = cn3.cn2, cn3.nl, cn3.win, cn3.need
BASE = os.environ.get('SK_CN6_BASE') or 'b451cd5'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def setback_world(mod, case):
    """cn3.base_world, a monotonic clock the check moves, a heartbeat, then T, the clock on 2.5 s past that heartbeat
    and set back by 2 s (to 0.5 s before T, still after the heartbeat).  -> (w, M, step)"""
    w = cn3.base_world(mod, case)
    plat, k = w['plat'], w['k']
    M = [0.0]
    plat.mono = lambda: M[0]

    def step(s):                                # time passes: the wall clock and the monotonic one alike
        plat.clock += s
        M[0] += s
    k.write_progress()                          # a write with the check's monotonic clock to measure from
    step(1.0)
    k.write_progress()                          # the heartbeat before T
    w['T'] = plat.now() + 1.0
    step(2.5)                                   # heard past T
    plat.clock -= 2.0                           # set back to T - 0.5, still after the heartbeat
    return w, M, step


def lose_and_back(w, step, restart=True):
    plat, k, mod = w['plat'], w['k'], w['mod']
    was = k.read_progress()                     # it stops: what the next service reads before it starts
    step(0.1)
    lost = cn2.folder(w, 3)
    for f in lost:
        os.remove(f)                            # gone after T in real time, with no line
    step(0.1)
    if restart:
        cn2.up(mod, k, was)                     # the start line, at T - 0.3 by the clock
    step(30)
    k.write_progress()                          # the running service's heartbeat, so the go-back finds it caught up
    rc, said = cn3.back_beat(w, step)           # and its next one after the press (need is the press time, not T)
    lines = [x for x in cn2.npb(said) if any(f in x for f in lost)]
    named = [f for f in lost if any(f in x for x in lines)]
    need(not any(f in x for f in lost for x in cn2.gone_lines(said)), 'an owed file said already gone: %s'
         % cn2.gone_lines(said)[:1])
    need(rc == 1 and len(named) == len(lost), 'exit %s, %d of %d named NOT PUT BACK: %s'
         % (rc, len(named), len(lost), '\n'.join(said)[-400:]))


def c_beat(mod, case='cn6-beat'):
    w, M, step = setback_world(mod, case)
    w['k'].write_progress()                     # the next heartbeat, after the set-back
    j = w['k'].read_progress()
    need(j and (j.get('heard_max') or 0) > w['T'], 'beat: heard_max not past T: %s, T %s' % (j, w['T']))
    lose_and_back(w, step)


def c_stop(mod, case='cn6-stop'):
    w, M, step = setback_world(mod, case)
    k = w['k']
    n = k.down_note()                           # the stop, before any heartbeat after the set-back
    ln = [x for x in k.diary.read() if x.get('n') == n]
    need(ln and ln[0].get('down') is True and (ln[0].get('clock_back_from') or 0) > w['T'], 'stop line: %s' % ln)
    j = k.read_progress()
    need(j and (j.get('heard_max') or 0) > w['T'], 'stop: heard_max not past T: %s' % (j,))
    lose_and_back(w, step, restart=False)


def c_no_alarm(mod, case='cn6-calm'):
    plat, k = cn3.nl.mk(case)[:2]
    M = [0.0]
    plat.mono = lambda: M[0]
    k.write_progress()
    plat.clock += 2.0
    M[0] += 2.5                                 # the wall clock 0.5 s behind: drift, under CLOCK_BACK_TOL
    k.write_progress()
    j = k.read_progress()
    need(j and abs(j['heard_max'] - plat.now()) < 0.01 and 'clock_back_from' not in j, 'no-alarm: %s' % (j,))
    need(k.down_note() is None, 'no-alarm: down_note wrote a stop line')


CASES = [('beat', lambda m: c_beat(m, 'cn6-ctl-beat')),
         ('stop', lambda m: c_stop(m, 'cn6-ctl-stop'))]


def control():
    m, src = nl.tree_at(BASE, 'win_cn6_base')
    need('heard_max' in src and 'CLOCK_BACK_TOL' not in src, 'CONTROL: %s is not the tree before this fix' % BASE)
    res = {n: cn3.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    bad = [n for n, v in res.items() if v is None]
    need(not bad, 'CONTROL: %s passed a case, so the check does not show the bug: %s' % (BASE, bad))


CHECKS = [('beat: the clock set back across T by less than the time since the heartbeat: exit 1, each NOT PUT BACK',
           lambda: c_beat(win)),
          ('stop: the set-back after the last heartbeat, then the stop: a stop line with clock_back_from, exit 1',
           lambda: c_stop(win)),
          ('no-alarm: the wall clock 0.5 s behind the monotonic one is not a set-back', lambda: c_no_alarm(win)),
          ('CONTROL: %s fails beat and stop [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
