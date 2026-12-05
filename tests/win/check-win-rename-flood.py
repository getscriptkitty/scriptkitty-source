#!/usr/bin/env python3
"""Windows service: a rename flood by one account does not leave ScriptKitty minutes behind, so another account's go-back
is not refused (limits.html, Windows row 7; VM 118, 12-01: 751,941 renames in 60.1 s by ben, 2.2 million events not written
down, 11 minutes behind ten minutes later, about 610 events a second, anna's go-back refused "2m behind").

REAL: skd/win.py Keeper.handle (and the new _fold_move, fold_close, fold_mend), Cli.back_to, Views.back_ask, Keeper.catch_up,
on tests/win/check-win.py's fake platform. Files are really renamed on disk for the go-back cases.
STAND-IN: the watcher (ReadDirectoryChangesW) is a list of (action, path, time) pairs: RENAMED_OLD then RENAMED_NEW per
rename and then a MODIFIED of the folder itself (its last-write time: VM 118 saw 2.2 million events for 751,941
renames, 2.9 a rename), a swap of a.txt and b.txt through t.tmp being three renames, 750,000 renames evenly over 60 s.
MODEL (COMPUTED, said in every number it touches): on Linux a file open costs far less than on Windows, so main keeps up
here (about 32,000 events a second against the 25,000 the flood makes). So time is counted as: the CPU time measured here,
plus a Windows cost for each platform call the loop makes (an open of the file folder by folder, Platform.held, and a diary
line). That cost is set from VM 118 on main: main's calls per event here, and 610 events a second there. The loop's other
work between batches (tick, pump) and the watcher thread's own time are not counted.
Checks:
 flood_time_behind: the 60 s flood, batches of up to 5000 as serve takes them: the most the loop is behind, and how
   long after the flood it is caught up. PASS: never more than WINDOW_BEHIND (3 s) behind.
 flood_refusal_window: for a go-back pressed at any moment of the flood or after it, how long it waits for the loop
   (catch_up) and whether it is refused (it would still be behind after WINDOW_DRAIN). PASS: refused at no moment.
 flood_diary_bounded: the flood leaves at most 200 diary lines (one fold-open and one close per stretch, plus the
   renames before the file was known to be churning), and the closes count every rename not written.
 flood_real_drain: the whole 2.25 million event journal queued at once (the service stopped and started again behind),
   then anna presses go-back in the window: catch_up handles it all (real time, this box) within WINDOW_DRAIN.
 anna_back_during_flood: ben floods his own folder, anna's file is deleted in the middle of it, anna goes back from the
   window: not refused, her file back with its bytes, ben's folder never named to her.
 admin_back_names_fold: an administrator's sk back to before the flood: exit 1, ben's folder named NOT PUT BACK with
   the count, and ben's two files left as they are now (no rename put back one by one over the flood); sk status lists
   the stretch.
 replace_not_folded: a rename onto a name ScriptKitty knows (a save by rename) in the middle of the flood is written as
   its own replace line and put back.
 stop_mid_flood: the service stops with a fold open and no close; the next start writes the close, cut; a go-back
   names the folder with the cut words.
CONTROL: main b67b94b (SK_FLOOD_BASE) fails flood_time_behind, flood_refusal_window and flood_diary_bounded.
"""
import importlib.util, json, os, queue, shutil, subprocess, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin_flood', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
need, wr, rd = cw.need, cw.wr, cw.rd
BASE = os.environ.get('SK_FLOOD_BASE', 'b67b94b')   # main before this branch
RENAMES, SECS = int(os.environ.get('SK_FLOOD_RENAMES', '750000')), 60.0
VM_RATE = 610.0             # events a second main handled on VM 118 (win-shared-20261201 row 7: 175,000 in 286 s)
ok_n, fail_n = [0], [0]
RESULTS = {}


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def fake_for(mod):
    """check-win.py's Fake on this module's Platform, counting the platform calls a Windows loop pays for."""
    body = {k: v for k, v in cw.Fake.__dict__.items() if k not in ('__dict__', '__weakref__')}

    def held(self, *a, **kw):
        self.calls += 1
        return mod.Platform.held(self, *a, **kw)
    body['held'] = held
    body['calls'] = 0
    return type('FloodFake', (mod.Platform,), body)


def world(mod, case):
    """Two people: anna with a file of her own, ben with a.txt and b.txt in his folder rf."""
    base = os.path.join(cw.SCR, 'flood-' + case)
    shutil.rmtree(base, ignore_errors=True)
    vol = os.path.join(base, 'vol')
    anna, ben = os.path.join(vol, 'Users', 'anna'), os.path.join(vol, 'Users', 'ben')
    os.makedirs(os.path.join(base, 'shadows'))
    plat = fake_for(mod)(vol, os.path.join(base, 'state'), os.path.join(base, 'shadows'))
    k = mod.Keeper(plat, mod.Config(roots=[anna, ben], state=os.path.join(base, 'state')))
    orig = k.diary.append

    def append(rec):
        plat.calls += 1
        return orig(rec)
    k.diary.append = append
    rf = os.path.join(ben, 'rf')
    w = {'plat': plat, 'k': k, 'anna': anna, 'ben': ben, 'rf': rf, 'vol': vol, 'out': [],
         'doc': os.path.join(anna, 'doc.txt'), 'a': os.path.join(rf, 'a.txt'), 'b': os.path.join(rf, 'b.txt'),
         't': os.path.join(rf, 't.tmp')}
    wr(w['doc'], b'anna wrote this\n' * 10)
    wr(w['a'], b'AAAA')
    wr(w['b'], b'BBBBBBBB')
    k.scan()
    k.tick()        # the service's first copy (with no copy of ours a go-back ends NOT CHECKED)
    w['cli'] = mod.Cli(k, say=w['out'].append)
    return w


def swap_events(mod, w, n_renames, t0, secs):
    """The watcher's view of n_renames renames (a.txt <-> b.txt through t.tmp), spread evenly over secs from t0."""
    a, b, t, rf = w['a'], w['b'], w['t'], w['rf']
    steps = ((a, t), (b, a), (t, b))
    dt = secs / n_renames
    for i in range(n_renames):
        o, n = steps[i % 3]
        tt = t0 + i * dt
        yield (mod.RENAMED_OLD, o, tt)
        yield (mod.RENAMED_NEW, n, tt)
        yield (mod.MODIFIED, rf, tt)


def load_main():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % BASE], capture_output=True, text=True, timeout=60)
    need(t.returncode == 0, 'CONTROL could not read %s:skd/win.py: %s' % (BASE, t.stderr[:200]))
    d = tempfile.mkdtemp(prefix='sk-flood-base-')
    p = os.path.join(d, 'win.py')
    with open(p, 'w') as f:
        f.write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_base_flood', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def call_cost():
    """Seconds one platform call costs on Windows (COMPUTED): main on VM 118 handled 610 events a second; main's calls per
    event, counted here on the same flood, share that time out. Measured once on main, used for both trees."""
    if 'C' in RESULTS:
        return RESULTS['C']
    m = load_main()
    w = world(m, 'calib')
    evs = list(swap_events(m, w, 30000, 1000.0, 30000 * SECS / RENAMES))
    c0, t0 = w['plat'].calls, time.process_time()
    for i in range(0, len(evs), 5000):
        w['k'].handle(evs[i:i + 5000])
    cpu = time.process_time() - t0
    per_ev = (w['plat'].calls - c0) / len(evs)
    RESULTS['C'] = max(0.0, (1.0 / VM_RATE - cpu / len(evs)) / per_ev)
    RESULTS['main_calls_per_event'] = per_ev
    return RESULTS['C']


def simulate(mod, case, stop_behind=None):
    """serve's loop over the flood in modelled time (see MODEL). -> dict with the most behind, when caught up, and the
    handled-up-to curve [(loop time, newest event time handled)]."""
    C = call_cost()
    w = world(mod, case)
    k, plat = w['k'], w['plat']
    t0 = 1000.0
    evs = swap_events(mod, w, RENAMES, t0, SECS)
    pending = []
    s, nxt, done = t0, next(evs, None), False
    curve, worst, cpu_all, calls_all, handled = [], 0.0, 0.0, 0, 0
    while True:
        while nxt is not None and nxt[2] <= s and len(pending) < 5000:
            pending.append(nxt)
            nxt = next(evs, None)
        if not pending:
            if nxt is None:
                break
            s = nxt[2]
            continue
        worst = max(worst, s - pending[0][2])
        c0, p0 = plat.calls, time.process_time()
        k.handle(pending)
        k.fold_close() if hasattr(k, 'fold_close') else None
        cpu = time.process_time() - p0
        calls = plat.calls - c0
        cpu_all, calls_all, handled = cpu_all + cpu, calls_all + calls, handled + len(pending)
        s += cpu + C * calls
        curve.append((s, pending[-1][2]))
        pending = []
        if nxt is not None and nxt[2] < s:
            worst = max(worst, s - nxt[2])
        if stop_behind is not None and worst > stop_behind:
            done = True
            break
    if hasattr(k, 'fold_close'):
        time.sleep(mod.CHURN_S + 0.1)       # the flood is over: the loop's next tick after a quiet CHURN_S closes it
        k.fold_close()
    end = t0 + SECS
    r = {'worst': worst, 'caught_at': s, 'after_flood': max(0.0, s - end), 'curve': curve, 'cut_short': done,
         'handled': handled, 'events_per_s': handled / max(1e-9, cpu_all + C * calls_all),
         'calls_per_event': calls_all / max(1, handled), 'cpu_us_per_event': cpu_all / max(1, handled) * 1e6,
         'lines': sum(1 for _ in open(k.diary.path)), 'w': w}
    if done:        # COMPUTED past the cut: the rest of the flood at the rate measured so far
        left = RENAMES * 3 - handled
        r['after_flood'] = max(0.0, (s - t0) + left / r['events_per_s'] - SECS)
    return r


def refusal(sim, mod):
    """For a press at time P: it waits until every change from before P is handled (catch_up), at most WINDOW_DRAIN, and
    is refused when changes older than P - WINDOW_BEHIND are still not handled then. -> (longest wait, seconds of the
    flood and after it during which a press is refused)."""
    curve, t0 = sim['curve'], 1000.0
    if sim['cut_short']:
        # past the cut: the loop goes on at the rate it had (COMPUTED); events arrive at 3 * RENAMES / SECS a second
        rate, s_last, h_last = sim['events_per_s'], curve[-1][0], curve[-1][1]
        arrive = 3 * RENAMES / SECS
        ext, s, h = [], s_last, h_last
        while h < t0 + SECS - SECS / RENAMES:
            s += 1.0
            h = min(t0 + SECS, h + rate / arrive)
            ext.append((s, h))
        curve = curve + ext
    longest, refused, step = 0.0, 0.0, 0.25
    last = t0 + SECS - SECS / RENAMES             # the flood's last event
    P, j = t0, 0
    end = max(t0 + SECS, curve[-1][0]) + 5
    while P <= end:
        while j < len(curve) and curve[j][1] < min(P - mod.WINDOW_BEHIND, last):
            j += 1
        ready = curve[j][0] if j < len(curve) else P
        wait = max(0.0, ready - P)
        longest = max(longest, min(wait, mod.WINDOW_DRAIN))
        if wait > mod.WINDOW_DRAIN:
            refused += step
        P += step
    return longest, refused


SIMS = {}


def sim_of(mod, tag):
    if tag not in SIMS:
        SIMS[tag] = simulate(mod, 'sim-' + tag, stop_behind=None if tag == 'fix' else 300.0)
    return SIMS[tag]


def c_flood_time_behind(mod, tag):
    def run():
        r = sim_of(mod, tag)
        RESULTS[tag + '_behind'] = (round(r['worst'], 2), round(r['after_flood'], 2), round(r['events_per_s']),
                                     round(r['calls_per_event'], 3), round(r['cpu_us_per_event'], 2))
        print('      %s: most behind %.2f s%s; caught up %.2f s after the flood; %d events/s (COMPUTED: %.3f calls an event '
              'x %.2f ms + CPU %.2f us an event, this box)' % (tag, r['worst'], ' (cut at 300 s, the rest COMPUTED)'
                                                            if r['cut_short'] else '', r['after_flood'], r['events_per_s'],
                                                            r['calls_per_event'], RESULTS['C'] * 1000,
                                                            r['cpu_us_per_event']), flush=True)
        need(r['worst'] <= mod.WINDOW_BEHIND, 'the loop was %.1f s behind (more than WINDOW_BEHIND %.0f s)'
             % (r['worst'], mod.WINDOW_BEHIND))
    return run


def c_flood_refusal_window(mod, tag):
    def run():
        r = sim_of(mod, tag)
        longest, refused = refusal(r, mod)
        RESULTS[tag + '_refusal'] = (round(longest, 2), round(refused, 2))
        print('      %s: a go-back pressed during or after the flood waits at most %.2f s; refused for %.1f s in all'
              % (tag, longest, refused), flush=True)
        need(refused == 0.0, 'a go-back is refused for %.0f s' % refused)
    return run


def c_flood_diary_bounded(mod, tag):
    def run():
        r = sim_of(mod, tag)
        lines = [json.loads(x) for x in open(r['w']['k'].diary.path)]
        RESULTS[tag + '_lines'] = len(lines)
        need(len(lines) <= 200, '%d diary lines for the flood (more than 200)%s'
             % (len(lines), ' (cut short at 300 s behind)' if r['cut_short'] else ''))
        closes = [x for x in lines if x.get('op') == 'gap' and x.get('kind') == 'fold']
        opens = [x for x in lines if x.get('op') == 'gap' and x.get('kind') == 'fold-open']
        renames = [x for x in lines if x.get('op') in ('rename', 'replace')]
        need(closes and len(opens) == len(closes) and all(c.get('open') in {o['n'] for o in opens} for c in closes),
             'opens %d, closes %d' % (len(opens), len(closes)))
        counted = sum(c.get('count') or 0 for c in closes)
        # every rename of a.txt, b.txt and t.tmp is counted in its one folder, but for the first CHURN_N of each file
        # (handled in full) and the ones handled in full each time a file's CHURN_S window starts again
        need(RENAMES - 200 <= counted <= RENAMES, 'counted %d (written lines %d) against %d renames'
             % (counted, len(renames), RENAMES))
    return run


def c_flood_real_drain(mod, tag):
    def run():
        w = world(mod, 'drain-' + tag)
        k, plat = w['k'], w['plat']
        q = queue.Queue()
        t0 = plat.clock + 1
        for e in swap_events(mod, w, RENAMES, t0, SECS):
            q.put(e)
        plat.clock = t0 + SECS + 1
        k.lag.q = q
        a0 = time.time()
        with k.beat.step('goback'):
            r = mod.Views(k).back_ask(w['anna'], {'cmd': 'back', 't': t0 - 0.5})
        secs = time.time() - a0
        RESULTS[tag + '_drain'] = round(secs, 1)
        print('      %s: the go-back handled %d queued events and answered in %.1f s (real, this box)'
              % (tag, RENAMES * 3, secs), flush=True)
        need(r.get('ok') is not False and q.qsize() == 0, 'reply %s, %d left in the queue' % (str(r)[:300], q.qsize()))
        need(secs < mod.WINDOW_DRAIN, 'took %.0f s' % secs)
    return run


def flood_with_wreck(mod, case, n_swaps=400, replace=False):
    """ben swaps a.txt and b.txt n_swaps times for real on disk; in the middle anna's doc.txt is deleted (and, replace,
    ben saves c.txt by renaming c.tmp over it). The events go through a queue, as serve's watcher puts them."""
    w = world(mod, case)
    k, plat = w['k'], w['plat']
    a, b, t = w['a'], w['b'], w['t']
    c, ct = os.path.join(w['rf'], 'c.txt'), os.path.join(w['rf'], 'c.tmp')
    if replace:
        wr(c, b'c before\n')
        k.handle([(mod.ADDED, c, plat.now())])
    plat.clock += 60
    T = plat.now()
    plat.clock += 5
    evs = []
    for i in range(n_swaps):
        for o, n in ((a, t), (b, a), (t, b)):
            os.rename(o, n)
            tt = plat.now()
            evs += [(mod.RENAMED_OLD, o, tt), (mod.RENAMED_NEW, n, tt), (mod.MODIFIED, w['rf'], tt)]
        if i == n_swaps // 2:
            os.remove(w['doc'])
            evs.append((mod.REMOVED, w['doc'], plat.now()))
            if replace:
                wr(ct, b'c after\n')
                tt = plat.now()
                evs += [(mod.ADDED, ct, tt), (mod.MODIFIED, ct, tt)]
                os.replace(ct, c)
                tt = plat.now()
                evs += [(mod.REMOVED, c, tt), (mod.RENAMED_OLD, ct, tt), (mod.RENAMED_NEW, c, tt)]
    w.update(T=T, evs=evs, c=c)
    return w


def c_anna_back_during_flood(mod, tag):
    def run():
        w = flood_with_wreck(mod, 'anna-' + tag)
        k, plat = w['k'], w['plat']
        half = len(w['evs']) // 2 + 2           # the loop has reached anna's delete (and its hold is over, as at a tick)
        k.handle(w['evs'][:half])
        plat.clock += 10
        k._flush_held(older=k.HOLD_SECS)
        q = queue.Queue()
        for e in w['evs'][half:]:               # the rest of ben's flood is queued when anna presses go-back
            q.put(e)
        k.lag.q = q
        plat.clock += 10
        with k.beat.step('goback'):
            r = mod.Views(k).back_ask(w['anna'], {'cmd': 'back', 't': w['T']})
        need(r.get('ok') is True, 'reply: %s' % str(r)[:400])
        need(rd(w['doc']) == b'anna wrote this\n' * 10, 'her file: %r' % rd(w['doc']))
        said = json.dumps(r)
        need(w['rf'] not in said and 'ben' not in said, 'ben\'s folder named to anna: %s' % said[:400])
    return run


def c_admin_back_names_fold(mod, tag):
    def run():
        w = flood_with_wreck(mod, 'admin-' + tag)
        k = w['k']
        k.handle(w['evs'])
        w['plat'].clock += 10
        k._flush_held(older=k.HOLD_SECS)
        k.fold_close(force=True)
        before = (rd(w['a']), rd(w['b']))
        w['out'].clear()
        rc = w['cli'].back_to(w['T'])
        said = '\n'.join(w['out'])
        need(rc == 1, 'exit %s: %s' % (rc, said[-600:]))
        need(w['rf'] in said and 'faster than they could be written down' in said, 'ben\'s folder not named: %s'
             % said[-600:])
        need((rd(w['a']), rd(w['b'])) == before, 'ben\'s files were changed by the go-back')
        need(rd(w['doc']) == b'anna wrote this\n' * 10, 'anna\'s file not back')
        w['out'].clear()
        w['cli'].status()
        st = '\n'.join(w['out'])
        need('Renames too fast to write down one by one: 1 stretch' in st and w['rf'] in st, 'sk status: %s' % st[-500:])
    return run


def c_replace_not_folded(mod, tag):
    def run():
        w = flood_with_wreck(mod, 'replace-' + tag, replace=True)
        k = w['k']
        k.handle(w['evs'])
        w['plat'].clock += 10
        k._flush_held(older=k.HOLD_SECS)
        k.fold_close(force=True)
        lines = [json.loads(x) for x in open(k.diary.path)]
        need(any(x.get('op') == 'replace' and x.get('path') == w['c'] for x in lines), 'no replace line for c.txt')
        rc = w['cli'].back_to(w['T'])
        need(rd(w['c']) == b'c before\n', 'c.txt not put back: %r (exit %s)' % (rd(w['c']), rc))
    return run


def c_stop_mid_flood(mod, tag):
    def run():
        w = flood_with_wreck(mod, 'stop-' + tag)
        k, plat = w['k'], w['plat']
        k.handle(w['evs'])                  # no fold_close: the service stops here (kill, power cut)
        plat.clock += 10
        k._flush_held(older=k.HOLD_SECS)
        k2 = mod.Keeper(plat, k.cfg)
        n = k2.fold_mend()
        need(n == 1, 'fold_mend wrote %s closes' % n)
        out = []
        rc = mod.Cli(k2, say=out.append).back_to(w['T'])
        said = '\n'.join(out)
        need(rc == 1 and w['rf'] in said and 'ScriptKitty stopped while this was going on' in said,
             'exit %s: %s' % (rc, said[-600:]))
        need(k2.fold_mend() == 0, 'a second start wrote another close')
    return run


CASES = [('flood_time_behind', c_flood_time_behind), ('flood_refusal_window', c_flood_refusal_window),
         ('flood_diary_bounded', c_flood_diary_bounded), ('flood_real_drain', c_flood_real_drain),
         ('anna_back_during_flood', c_anna_back_during_flood), ('admin_back_names_fold', c_admin_back_names_fold),
         ('replace_not_folded', c_replace_not_folded), ('stop_mid_flood', c_stop_mid_flood)]
CONTROL = ('flood_time_behind', 'flood_refusal_window', 'flood_diary_bounded')

if __name__ == '__main__':
    import importlib
    win = cw.win
    only = os.environ.get('SK_FLOOD_ONLY')
    which = os.environ.get('SK_FLOOD_TREE', 'both')
    if which in ('both', 'fix'):
        for name, fn in CASES:
            if not only or name in only.split(','):
                check(name, fn(win, 'fix'))
    if which in ('both', 'main'):
        m = load_main()
        for name, fn in CASES:
            if name in CONTROL and (not only or name in only.split(',')):
                before = fail_n[0]
                try:
                    fn(m, 'main')()
                    print('FAIL  CONTROL %s: passes on %s, so it does not show the flood' % (name, BASE), flush=True)
                    fail_n[0] += 1
                except Exception as e:
                    print('ok    CONTROL %s fails on %s: %s' % (name, BASE, str(e)[:200]), flush=True)
                    ok_n[0] += 1
    print('RESULTS %s' % json.dumps({k: v for k, v in RESULTS.items()}), flush=True)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
