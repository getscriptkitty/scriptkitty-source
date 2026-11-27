#!/usr/bin/env python3
"""The room's cloud moments on the Mac engine (follow-up to n20, run 12). Since n24 (21 Nov) the Mac engine folds a burst
itself (skd/mac.py cloud_runs), by the same rule; the room's own fold of single calls stays for lone calls. The Mac engine makes one group per cloud call, so
showing every group as its own moment made the room noisy: 20 calls in 30 s were 20 moments. The room now folds groups that are
SINGLE calls the engine did not fold (no `cloud_who`) by the notebook's own rule: same host, same kind (made or not), less than
CLOUD_GAP (60 s) between neighbours; the moment keeps its members' ids. Two runs 2 minutes apart stay two moments (the
cross-run merge of the old room is not back). Windows' lines (always `cloud_who`, already folded by the engine) stay one moment each.
Real: skd/mac.py groups_newest_first (the real groups), ui/moments.py. Made up: the diary lines. NOT covered: a real Mac.
Run: python3 tests/mac/check-mac-room-cloud.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'ui'))
OLD_ONE_PER_GROUP = 'd0da3d6'       # ui/moments.py with one moment per engine group (20 calls = 20 moments)
OLD_MAC_ONE_PER_CALL = 'a3bd70e'    # skd/mac.py with one group per cloud call (before n24)


def load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


mac = load('mac', os.path.join(ROOT, 'skd', 'mac.py'))
moments = load('moments_new', os.path.join(ROOT, 'ui', 'moments.py'))


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


NOW = time.time()


def calls(spec, eng=None):
    """spec: (seconds ago, method, host, class) -> the Mac engine's groups, the way `list` answers them."""
    eng = eng or mac
    recs = [{'n': i + 1, 't': NOW - 600 + off, 'op': 'adapter', 'kind': 'cloud.call', 'cls': cls, 'destructive': cls != 'create',
             'kept': True, 'path': '%s https://%s/bkt/o%d' % (method, host, i)} for i, (off, method, host, cls) in enumerate(spec)]
    gs = [eng._public(g) for g in eng.groups_newest_first(recs, lambda r: True, set())]
    return gs, {'ok': True, 'groups': gs}


def members(gs, ids):
    """how many calls the groups with these ids hold"""
    return sum(g['n'] for g in gs if g['id'] in ids)


def cloud_moments(mod, reply):
    return [m for m in mod.model(reply, NOW)['moments'] if m.get('kind') == 'cloud']


TWENTY = [(i * 1.5, 'PUT', 'play.min.io', 'create') for i in range(20)]
TWO_RUNS = [(i * 2.0, 'PUT', 'play.min.io', 'create') for i in range(10)] + \
           [(120 + i * 2.0, 'PUT', 'play.min.io', 'create') for i in range(10)]


def c_mac_20_calls_in_30_s_are_one_moment():
    gs, reply = calls(TWENTY)
    cm = cloud_moments(moments, reply)
    print('      20 calls in 30 s: %d group(s), %d moment(s): %r' % (len(gs), len(cm), [m['line']['text'] for m in cm]))
    need(len(cm) == 1 and cm[0]['line']['text'] == 'An agent made 20 new things on play.min.io.', [m['line']['text'] for m in cm])
    need(sorted(cm[0]['ids']) == sorted(g['id'] for g in gs) and members(gs, cm[0]['ids']) == 20,
         'the moment must hold exactly its 20 calls: %s' % cm[0]['ids'])


def c_mac_two_runs_2_min_apart_stay_two_moments():
    gs, reply = calls(TWO_RUNS)
    cm = sorted(cloud_moments(moments, reply), key=lambda m: m['t'])
    print('      two runs 2 min apart: %d moments, sizes %s' % (len(cm), [len(m['ids']) for m in cm]))
    need(len(cm) == 2 and [members(gs, m['ids']) for m in cm] == [10, 10], 'moments: %s' % [m['ids'] for m in cm])
    need(set(cm[0]['ids']).isdisjoint(cm[1]['ids']), 'a member sits in both moments')


def c_mac_other_host_and_other_kind_stay_apart():
    spec = [(0, 'PUT', 'a.example.com', 'create'), (5, 'PUT', 'b.example.com', 'create'), (10, 'DELETE', 'a.example.com', 'destructive'),
            (15, 'PUT', 'a.example.com', 'create')]
    cm = cloud_moments(moments, calls(spec)[1])
    print('      other host / other kind: %r' % sorted(m['line']['text'] for m in cm))
    need(len(cm) == 3, 'moments: %s' % [m['line']['text'] for m in cm])
    gs = calls(spec)[0]
    need(sorted(members(gs, m['ids']) for m in cm) == [1, 1, 2], 'sizes %s' % [members(gs, m['ids']) for m in cm])


def c_windows_lines_stay_one_moment_each():
    t = NOW - 300
    g = lambda i, off: {'id': i, 't0': t + off, 't1': t + off, 'who': {}, 'by': [], 'counts': {}, 'where': '', 'paths': [], 'n': 1,
                        'destructive': False, 'lost': 0, 'by_sk': False, 'kinds': ['cloud'], 'undone': False, 'cloud_who': 'mine',
                        'cloud': [{'verb': 'made', 'host': 'play.min.io', 'path': '/b/o%d' % i, 'kept': True}]}
    cm = cloud_moments(moments, {'ok': True, 'groups': [g(1, 0), g(2, 20), g(3, 40)]})
    need(len(cm) == 3 and [m['ids'] for m in cm] == [[1], [2], [3]], 'Windows lines were folded: %s' % [m['ids'] for m in cm])


def c_control_one_moment_per_group_is_noisy():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:ui/moments.py' % OLD_ONE_PER_GROUP], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old ui/moments.py: %s' % t.stderr[:200])
    p = os.path.join(tempfile.mkdtemp(prefix='sk-oldroom-'), 'moments_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    old = load('moments_old', p)
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/mac.py' % OLD_MAC_ONE_PER_CALL], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/mac.py: %s' % t.stderr[:200])
    pm = os.path.join(os.path.dirname(p), 'mac_old.py')
    open(pm, 'w', encoding='utf-8').write(t.stdout)
    cm = cloud_moments(old, calls(TWENTY, load('mac_old', pm))[1])
    print('      one moment per group: %d moments for 20 calls' % len(cm))
    need(len(cm) == 20, 'CONTROL: the old room gave %d moments, so this check could not tell the fix apart' % len(cm))


CHECKS = [('Mac: 20 cloud calls in 30 s are ONE room moment with its 20 ids (mac_20_calls_in_30_s_are_one_moment)', c_mac_20_calls_in_30_s_are_one_moment),
          ('Mac: two runs 2 minutes apart are TWO moments (mac_two_runs_2_min_apart_stay_two_moments)', c_mac_two_runs_2_min_apart_stay_two_moments),
          ('Mac: another host or another kind is its own moment', c_mac_other_host_and_other_kind_stay_apart),
          ('Windows: already-folded lines stay one moment each', c_windows_lines_stay_one_moment_each),
          ('CONTROL: one moment per engine group gives 20 moments for 20 calls', c_control_one_moment_per_group_is_noisy)]

if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e))
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
