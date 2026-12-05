#!/usr/bin/env python3
"""Windows service: a go-back's words about a rename flood cover the whole flood, not its first stretch (VM 118, 12-04,
fa-A-1 on lane/win-flood 7811ff6: a 60 s flood renamed 505,500 names in D:\\teamfull\\rf; two window go-backs during it
each closed the stretch, so `sk status` listed 3 stretches; then the admin `sk back m1 --dry-run`, m1 before the flood,
printed one line "its names were changed 227,040 times between 05:27:14 and 05:27:44": stretch 1 only, the count and the
times short).

REAL: skd/win.py Keeper.handle, _fold_move, fold_close, Views.back_ask (the window's go-back, which closes the stretch),
Cli.back_to (dry and real), Cli._events, Cli._plan, on tests/win/check-win.py's fake platform. Files are really renamed
on disk.
STAND-IN: the watcher is a list of (action, path, time) triples (RENAMED_OLD, RENAMED_NEW, MODIFIED of the folder per
rename), handed to Keeper.handle as serve would; the clock is the fake platform's (1 ms a call).
Shape: ben swaps a.txt and b.txt in his folder rf through t.tmp, in three runs of SWAPS swaps; between runs anna presses a
dry go-back in her window (Views.back_ask), which closes the stretch, so the diary holds 3 closing lines for rf.
Checks:
 three_stretches: the diary holds 3 closing lines (kind fold) for rf, and sk status says "3 stretches".
 admin_dry_whole: Cli.back_to(T, dry=True), T before the flood: rf is named in exactly one line, whose count is the sum
   of the 3 closing lines' counts and whose times run from the first stretch's start to the last stretch's end.
 admin_real_whole: Cli.back_to(T): the same one line, exit 1, ben's two files left as they are now, anna's file as it was.
 window_dry_whole: ben's own dry go-back from the window to T: rf named once, with the same words.
 between_stretches: a go-back to a time between stretch 1's end and stretch 2's start: rf named once, with the sum of
   stretches 2 and 3 and their times (stretch 1 is before that time, so not in the words).
 span_words_open_cut: the words alone: a last stretch still open says FOLD_OPEN from the first start; one cut by a stop
   says an unknown number of times with FOLD_CUT.
CONTROL: lane/win-flood 7811ff6 (SK_STRETCH_BASE) fails admin_dry_whole, admin_real_whole and window_dry_whole.
One line, not one per stretch: the go-back's problems are keyed by place (its counting, the promise token, the window's
list), the folder is one place left as it is now, and one true line says it once.
"""
import importlib.util, json, os, queue, shutil, subprocess, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin_stretch', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
need, wr, rd = cw.need, cw.wr, cw.rd
BASE = os.environ.get('SK_STRETCH_BASE', '7811ff6')
SWAPS = int(os.environ.get('SK_STRETCH_SWAPS', '150'))     # per run; 3 renames a swap
ok_n, fail_n = [0], [0]
DIRS = []


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def world(mod, case):
    base = os.path.join(cw.SCR, 'stretch-' + case)
    shutil.rmtree(base, ignore_errors=True)
    DIRS.append(base)
    vol = os.path.join(base, 'vol')
    anna, ben = os.path.join(vol, 'Users', 'anna'), os.path.join(vol, 'Users', 'ben')
    os.makedirs(os.path.join(base, 'shadows'))
    plat = cw.Fake(vol, os.path.join(base, 'state'), os.path.join(base, 'shadows'))
    k = mod.Keeper(plat, mod.Config(roots=[anna, ben], state=os.path.join(base, 'state')))
    rf = os.path.join(ben, 'rf')
    w = {'plat': plat, 'k': k, 'anna': anna, 'ben': ben, 'rf': rf, 'out': [],
         'doc': os.path.join(anna, 'doc.txt'), 'a': os.path.join(rf, 'a.txt'), 'b': os.path.join(rf, 'b.txt'),
         't': os.path.join(rf, 't.tmp')}
    wr(w['doc'], b'anna wrote this\n' * 10)
    wr(w['a'], b'AAAA')
    wr(w['b'], b'BBBBBBBB')
    k.scan()
    k.tick()
    k.lag.q = queue.Queue()
    w['cli'] = mod.Cli(k, say=w['out'].append)
    return w


def run_swaps(mod, w, n):
    a, b, t, rf, plat = w['a'], w['b'], w['t'], w['rf'], w['plat']
    evs = []
    for _ in range(n):
        for o, nn in ((a, t), (b, a), (t, b)):
            os.rename(o, nn)
            tt = plat.now()
            evs += [(mod.RENAMED_OLD, o, tt), (mod.RENAMED_NEW, nn, tt), (mod.MODIFIED, rf, tt)]
    for i in range(0, len(evs), 5000):
        w['k'].handle(evs[i:i + 5000])


def window_back(mod, w, who, T, dry=True):
    k = w['k']
    with k.beat.step('goback'):
        return mod.Views(k).back_ask(who, {'cmd': 'back', 't': T, 'dry': dry})


def flood(mod, case):
    """T before the flood; three runs of renames with anna's dry window go-back between them; then the flood stops and
    the last stretch is closed (as the loop does once rf is quiet CHURN_S)."""
    w = world(mod, case)
    k, plat = w['k'], w['plat']
    plat.clock += 60
    w['T'] = plat.now()
    plat.clock += 5
    gaps = []
    for i in range(3):
        run_swaps(mod, w, SWAPS)
        if i < 2:
            plat.clock += 2
            gaps.append(plat.now())             # a time between this stretch's end and the next one's start
            r = window_back(mod, w, w['anna'], w['T'])
            need(r.get('ok') is True, 'anna\'s window go-back mid-flood: %s' % str(r)[:300])
            plat.clock += 2
    plat.clock += 10
    k._flush_held(older=k.HOLD_SECS)
    k.fold_close(force=True)
    closes = [x for x in k.diary.read() if x.get('op') == 'gap' and x.get('kind') == 'fold'
              and x.get('path') == w['rf']]
    w.update(closes=closes, gaps=gaps)
    return w


def want_words(mod, closes):
    n = sum(c['count'] for c in closes)
    return n, 'its names were changed %s between %s and %s' % (mod.times_words(n), mod.clock(closes[0]['frm']),
                                                              mod.clock(closes[-1]['to']))


def lines_naming(said, rf):
    return [ln for ln in said.splitlines() if rf in ln]


def c_three_stretches(mod, tag):
    def run():
        w = flood(mod, 'three-' + tag)
        need(len(w['closes']) == 3, '%d closing lines for rf, not 3' % len(w['closes']))
        need(all(isinstance(c.get('count'), int) and c['count'] > 0 for c in w['closes']), 'counts: %s'
             % [c.get('count') for c in w['closes']])
        w['out'].clear()
        w['cli'].status()
        st = '\n'.join(w['out'])
        need('Renames too fast to write down one by one: 3 stretches' in st, 'sk status: %s' % st[-400:])
    return run


def admin_case(mod, tag, dry):
    def run():
        w = flood(mod, ('dry-' if dry else 'real-') + tag)
        n, words = want_words(mod, w['closes'])
        before = (rd(w['a']), rd(w['b']))
        w['out'].clear()
        rc = w['cli'].back_to(w['T'], dry=dry)
        said = '\n'.join(w['out'])
        named = lines_naming(said, w['rf'])
        need(len(named) == 1, 'rf named in %d lines, not 1: %s' % (len(named), named[:4]))
        need(words in named[0], 'the line is not the whole flood (%s renames in 3 stretches): want "%s", said "%s"'
             % (format(n, ','), words, named[0][:300]))
        if not dry:
            need(rc == 1, 'exit %s, not 1: %s' % (rc, said[-400:]))
            need((rd(w['a']), rd(w['b'])) == before, 'ben\'s files were changed by the go-back')
            need(rd(w['doc']) == b'anna wrote this\n' * 10, 'anna\'s file changed')
    return run


def c_window_dry_whole(mod, tag):
    def run():
        w = flood(mod, 'win-' + tag)
        n, words = want_words(mod, w['closes'])
        r = window_back(mod, w, w['ben'], w['T'])
        need(r.get('ok') is True, 'ben\'s window go-back: %s' % str(r)[:300])
        said = json.dumps(r)
        need(said.count(json.dumps(w['rf'])[1:-1]) == 1, 'rf named %d times in the reply, not once: %s'
             % (said.count(json.dumps(w['rf'])[1:-1]), said[:600]))
        need(words in said, 'want "%s" in %s' % (words, said[:600]))
    return run


def c_between_stretches(mod, tag):
    def run():
        w = flood(mod, 'between-' + tag)
        n, words = want_words(mod, w['closes'][1:])
        w['out'].clear()
        w['cli'].back_to(w['gaps'][0], dry=True)
        said = '\n'.join(w['out'])
        named = lines_naming(said, w['rf'])
        need(len(named) == 1, 'rf named in %d lines, not 1: %s' % (len(named), named[:4]))
        need(words in named[0], 'want "%s", said "%s"' % (words, named[0][:300]))
    return run


def c_span_words_open_cut(mod, tag):
    """fold_span_why on its own: a last stretch still open (no closing line) says FOLD_OPEN from the first start; one
    cut by a stop (count None) says an unknown number of times and FOLD_CUT; all closed: the sum."""
    def run():
        f = mod.fold_span_why
        a = {'t': 110.0, 'line': {'frm': 100.0, 'to': 110.0, 'count': 5}}
        b = {'t': 130.0, 'line': {'frm': 120.0, 'to': 130.0, 'count': 7}}
        need(f([a, b]) == mod.FOLD_WHY % ('12 times', mod.clock(100.0), mod.clock(130.0)), f([a, b]))
        o = {'t': float('inf'), 'line': {'t': 125.0, 'frm': 125.0, 'kind': 'fold-open'}}
        need(f([a, o]) == mod.FOLD_OPEN % mod.clock(100.0), f([a, o]))
        c = {'t': 140.0, 'line': {'frm': 120.0, 'to': 140.0, 'count': None, 'cut': True}}
        need(f([a, c]) == mod.FOLD_WHY % ('an unknown number of times', mod.clock(100.0), mod.clock(140.0)) + '. '
             + mod.FOLD_CUT, f([a, c]))
    return run


def load_base():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % BASE], capture_output=True, text=True, timeout=60)
    need(t.returncode == 0, 'CONTROL could not read %s:skd/win.py: %s' % (BASE, t.stderr[:200]))
    d = tempfile.mkdtemp(prefix='sk-stretch-base-')
    DIRS.append(d)
    p = os.path.join(d, 'win.py')
    with open(p, 'w') as f:
        f.write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_base_stretch', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


CASES = [('three_stretches', c_three_stretches), ('admin_dry_whole', lambda m, t: admin_case(m, t, True)),
         ('admin_real_whole', lambda m, t: admin_case(m, t, False)), ('window_dry_whole', c_window_dry_whole),
         ('between_stretches', c_between_stretches), ('span_words_open_cut', c_span_words_open_cut)]
CONTROL = ('admin_dry_whole', 'admin_real_whole', 'window_dry_whole')

if __name__ == '__main__':
    try:
        which = os.environ.get('SK_STRETCH_TREE', 'both')
        if which in ('both', 'fix'):
            for name, fn in CASES:
                check(name, fn(cw.win, 'fix'))
        if which in ('both', 'base'):
            m = load_base()
            for name, fn in CASES:
                if name not in CONTROL:
                    continue
                try:
                    fn(m, 'base')()
                    print('FAIL  CONTROL %s: passes on %s, so it does not show the fault' % (name, BASE), flush=True)
                    fail_n[0] += 1
                except Exception as e:
                    if 'want "' not in str(e):      # it must fail on the words, not on the harness
                        print('FAIL  CONTROL %s fails on %s for another reason: %s' % (name, BASE, str(e)[:240]),
                              flush=True)
                        fail_n[0] += 1
                        continue
                    print('ok    CONTROL %s fails on %s: %s' % (name, BASE, str(e)[:240]), flush=True)
                    ok_n[0] += 1
    finally:
        for d in DIRS:
            shutil.rmtree(d, ignore_errors=True)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
