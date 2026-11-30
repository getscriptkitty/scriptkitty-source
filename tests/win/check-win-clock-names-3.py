#!/usr/bin/env python3
"""Windows: a clock-time go-back run while a service that has just started is still on its first walk never calls a
file it owes "already gone" (lane clock-names-3; gate on 2225854, 11-28, W1), and its "cannot tell" line names the stops
it means (W2).

The gate: the service stopped after T, a file deleted while it was stopped, the service started again, and `sk back T`
run while it was still on its first walk.  Its start line (Keeper.up_note) is written only after the walk, and
Keeper.caught did not know the walk was running, so the newest stop had no span, an older stop (before T) was the only
one after the copy, and the file was said "already gone at that time; left as it is", exit 0.  8bf9b8b: NOT PUT BACK,
exit 1.  W2: a "span" verdict from stops on both sides of T was said with the first stop only, "which takes in that
time", which it did not.

  walking      a stop between the bookmark's copy and T (its start line written), T, stopped again, d3's 6 files
               deleted, started again and still on its first walk (progress.json says walking, no start line yet):
               `sk back T` puts nothing back, exit 3, "first look", no "already gone" line.
  walking-as   the same with --as-written: exit 1, each d3 file NOT PUT BACK, "cannot tell", none said already gone.
  walking-in   inside the service (its queue set) with k.walking set: caught() says walking, with the down_from time.
  both-sides   a stop before T and a stop after it, d3's files deleted in the second, both start lines written: exit 1,
               each NOT PUT BACK, the line names the stop before that time and the stop after it, and never says "which
               takes in that time".
  down-from    up_note: down_from is the earlier of the last progress time and its behind_from.

CONTROL: 2225854's skd/win.py (SK_CN3_BASE) fails all five.
REAL: skd/win.py Keeper.caught, write_progress, up_note, Cli.back_to (with --as-written), _name_losses, gone_when,
span_words, on tests/win/check-win.py's fake platform.  STAND-IN: the first walk is a progress.json with walking true
(what serve's heartbeat now writes during its scan) or k.walking set by hand; serve itself is not run.  BACK_WAIT and
MARK_WAIT are set to 0 for the go-back.  Not covered: real VSS, a real restart (a VM gate follows).
"""
import importlib.util, json, os, queue, sys, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn3_win_cn2', os.path.join(HERE, 'check-win-clock-names-2.py'))
cn2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn2)
nl, win, need = cn2.nl, cn2.win, cn2.need
BASE = os.environ.get('SK_CN3_BASE') or '2225854'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def fails(fn, *a):
    try:
        fn(*a)
    except Exception as e:
        return '%s: %s' % (e.__class__.__name__, e)
    return None


def back(w, as_written=False):
    mod, said, old = w['mod'], [], {}
    for n in ('BACK_WAIT', 'MARK_WAIT'):
        if hasattr(mod, n):
            old[n] = getattr(mod, n)
            setattr(mod, n, 0)
    try:
        rc = mod.Cli(w['k'], say=said.append).back_to(w['T'], as_written=as_written)
    finally:
        for n, v in old.items():
            setattr(mod, n, v)
    return rc, said


def back_beat(w, step=None, gap=0.5):
    """`sk back T` with the running service's next heartbeat after the press, as on a real machine within BACK_WAIT:
    back_to takes need = now and waits for progress.json's `at` to pass it.  With BACK_WAIT at 0 here, the heartbeat
    comes on the first Keeper.caught call: the clock moves on by `gap` (with `step`, the monotonic clock too, so it is
    not read as a set-back) and write_progress runs.  -> back's (rc, said)"""
    k, plat, done = w['k'], w['plat'], [False]
    orig = k.caught

    def caught(need):
        if not done[0]:
            done[0] = True
            if step is not None:
                step(gap)
            else:
                plat.clock += gap
            k.write_progress()
        return orig(need)
    k.caught = caught
    try:
        return back(w)
    finally:
        del k.caught




def base_world(mod, case):
    """nl.world, its first start line before the copy, then a stop and start with nothing lost (its start line)."""
    w = nl.world(mod, case)
    plat, k = w['plat'], w['k']
    c = plat.clock
    plat.clock -= 8
    cn2.up(mod, k, None)
    plat.clock = c
    cn2.stop_lose(w, [])
    plat.clock += 5
    w['T'] = plat.now()
    plat.clock += 5
    return w


def walking_scene(mod, case):
    w = base_world(mod, case)
    plat, k = w['plat'], w['k']
    was = plat.now()
    plat.clock += 2
    lost = cn2.folder(w, 3)
    for f in lost:
        os.remove(f)
    plat.clock += 2
    # started again, still on its first walk: what its heartbeat writes then ('at' past the go-back's press)
    with open(k.progress_file(), 'w', encoding='utf-8') as f:
        json.dump({'at': plat.now() + 1000, 'wall': time.time(), 'behind_from': None, 'waiting': 0, 'walking': True,
                   'down_from': was}, f)
    return w, lost


def c_walking(mod, case='cn3-walk'):
    w, lost = walking_scene(mod, case)
    rc, said = back(w)
    txt = '\n'.join(said)
    need(not cn2.gone_lines(said), 'walking: said already gone: %s' % cn2.gone_lines(said)[:1])
    need(rc == 3 and 'Nothing was put back' in txt and 'first look' in txt, 'walking: exit %s: %s' % (rc, txt[-400:]))


def c_walking_as(mod, case='cn3-walkas'):
    w, lost = walking_scene(mod, case)
    rc, said = back(w, as_written=True)
    lines = [x for x in cn2.npb(said) if any(f in x for f in lost)]
    named = [f for f in lost if any(f in x for x in lines)]
    need(not any(f in x for f in lost for x in cn2.gone_lines(said)), 'walking-as: an owed file said already gone: %s'
         % cn2.gone_lines(said)[:1])
    need(rc == 1 and len(named) == len(lost), 'walking-as: exit %s, %d of %d named NOT PUT BACK: %s'
         % (rc, len(named), len(lost), '\n'.join(said)[-400:]))
    need(all('cannot tell whether the file went before that time' in x for x in lines), 'walking-as: %s' % lines[:1])


def c_walking_in(mod, case='cn3-walkin'):
    plat, k, _cli, _root, _out, _vol = nl.mk(case) if mod is win else nl.old_mk(mod, case) + (None, None, None)
    q0 = k.lag.q
    k.lag.q = queue.Queue()
    try:
        k.walking = {'from': 123.0}
        st = k.caught(plat.now())
        need(st[0] == 'walking' and st[1] == 123.0, 'walking-in: caught() said %s' % (st,))
        k.walking = None
        st = k.caught(plat.now())
        need(st[0] == 'caught', 'walking-in: after the walk caught() said %s' % (st,))
    finally:
        k.lag.q = q0
        k.walking = None


def c_both_sides(mod, case='cn3-both'):
    w = base_world(mod, case)
    lost = cn2.folder(w, 3)
    cn2.stop_lose(w, lost)
    w['plat'].clock += 2
    rc, said = back(w)
    lines = [x for x in cn2.npb(said) if any(f in x for f in lost)]
    named = [f for f in lost if any(f in x for x in lines)]
    need(rc == 1 and len(named) == len(lost), 'both-sides: exit %s, %d of %d named NOT PUT BACK: %s'
         % (rc, len(named), len(lost), '\n'.join(said)[-400:]))
    need(all('cannot tell' in x for x in lines), 'both-sides: no cannot tell: %s' % lines[:1])
    need(not any('which takes in that time' in x for x in lines), 'both-sides: says a stop took in that time: %s' % lines[:1])
    need(all(', before that time, and from ' in x and ', after it, so it cannot tell' in x for x in lines),
         'both-sides: the line does not name the stop before and the stop after: %s' % lines[:1])


def c_down_from(mod, case='cn3-down'):
    plat, k, _cli, _root, _out, _vol = nl.mk(case) if mod is win else nl.old_mk(mod, case) + (None, None, None)
    t0 = plat.now()
    plat.clock += 3
    n = k.up_note({'at': t0, 'behind_from': t0 - 30})
    ln = [x for x in k.diary.read() if x.get('n') == n]
    need(ln and abs(ln[0].get('down_from', 0) - (t0 - 30)) < 0.01, 'down-from: %s' % ln)


CASES = [('walking', lambda m: c_walking(m, 'cn3-ctl-walk')), ('walking-as', lambda m: c_walking_as(m, 'cn3-ctl-walkas')),
         ('walking-in', lambda m: c_walking_in(m, 'cn3-ctl-walkin')), ('both-sides', lambda m: c_both_sides(m, 'cn3-ctl-both')),
         ('down-from', lambda m: c_down_from(m, 'cn3-ctl-down'))]


def control():
    m, src = nl.tree_at(BASE, 'win_cn3_base')
    need('def unheard_spans(' in src and 'def span_words(' not in src, 'CONTROL: %s is not the tree before this fix' % BASE)
    res = {n: fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    bad = [n for n, v in res.items() if v is None]
    need(not bad, 'CONTROL: %s passed a case, so the check does not show the bug: %s' % (BASE, bad))


CHECKS = [('walking: go-back during the first walk after a restart: nothing put back, exit 3, no "already gone"',
           lambda: c_walking(win)),
          ('walking-as: the same with --as-written: exit 1, each NOT PUT BACK, "cannot tell"', lambda: c_walking_as(win)),
          ('walking-in: inside the service, caught() says walking while the first walk runs', lambda: c_walking_in(win)),
          ('both-sides: stops before and after T: the line names both, never "which takes in that time"',
           lambda: c_both_sides(win)),
          ('down-from: up_note takes the earlier of at and behind_from', lambda: c_down_from(win)),
          ('CONTROL: %s fails all five [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
