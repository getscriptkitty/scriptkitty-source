#!/usr/bin/env python3
"""Real Mac run 3 (21 Nov): a person's delete of their own file was ONE group with macOS's own ~/Library databases
(Biome, Trial, StatusKit) written in the same seconds, so the person's undo of it reached into those and answered
"not back" for files the person never touched. Now a ~/Library line is never in one group with a line outside it,
and the room calls those three folders macOS's own background.
Real: skd/mac.py groups_newest_first, ui/moments.py quiet_os. Made up: the diary lines.
Run: python3 tests/mac/check-mac-library-apart.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
BEFORE = '4f091d9'      # skd/mac.py before the split


def load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


mac = load('mac', os.path.join(ROOT, 'skd', 'mac.py'))
moments = load('moments', os.path.join(ROOT, 'ui', 'moments.py'))
T = time.time() - 600
# as run 3's group 340: the person's delete among macOS's background writes, all within a second or two
RECS = [{'n': 1, 't': T, 'op': 'change', 'path': '/Users/runner/Library/Biome/sync/sync.db-shm', 'size': 1, 'in_place': True, 'fx': 'edited', 'kept': {'kind': 'none'}},
        {'n': 2, 't': T + 0.5, 'op': 'delete', 'path': '/Users/runner/sk-safe/mine.txt', 'size': 9, 'fx': 'gone', 'kept': {'kind': 'link', 'name': 'x', 'vol': '/System/Volumes/Data'}},
        {'n': 3, 't': T + 1.0, 'op': 'change', 'path': '/Users/runner/Library/Trial/v7/Database/triald.db', 'size': 1, 'in_place': True, 'fx': 'edited', 'kept': {'kind': 'none'}},
        {'n': 4, 't': T + 1.2, 'op': 'change', 'path': '/Users/runner/Library/StatusKit/database/statuskit-local-v1.db-shm', 'size': 1, 'in_place': True, 'fx': 'edited', 'kept': {'kind': 'none'}}]


def groups(m):
    return [m._public(g) for g in m.groups_newest_first(RECS, lambda r: True, set())]


def theirs(gs):
    return [g for g in gs if '/Users/runner/sk-safe/mine.txt' in g['paths']]


def main():
    ok = bad = 0
    gs = groups(mac)
    mine = theirs(gs)
    res = []
    res.append(('the person\'s delete is a group of its own, with no ~/Library file in it',
                len(mine) == 1 and mine[0]['paths'] == ['/Users/runner/sk-safe/mine.txt'], [g['paths'] for g in gs]))
    lib = [g for g in gs if g not in mine]
    res.append(('the ~/Library writes are the room\'s quiet background (macOS), not a moment',
                lib and all(moments.quiet_os(p) == 'mac' for g in lib for p in g['paths']), [g['paths'] for g in lib]))
    res.append(('a ~/Library-free group is unchanged (two of the person\'s own files a second apart stay one group)',
                len([g for g in mac.groups_newest_first([dict(RECS[1]), dict(RECS[1], n=5, t=T + 1, path='/Users/runner/sk-safe/b.txt')],
                                                        lambda r: True, set())]) == 1, None))
    d = tempfile.mkdtemp(prefix='sk-lib-old-')
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/mac.py' % BEFORE], capture_output=True, text=True, timeout=30)
    if t.returncode == 0:
        open(os.path.join(d, 'mac_old.py'), 'w').write(t.stdout)
        old = theirs(groups(load('mac_old', os.path.join(d, 'mac_old.py'))))
        res.append(('CONTROL: before the split, the person\'s delete shared its group with ~/Library files',
                    len(old) == 1 and len(old[0]['paths']) > 1, [g['paths'] for g in old]))
    else:
        res.append(('CONTROL: read skd/mac.py at %s' % BEFORE, False, t.stderr[:200]))
    for name, good, seen in res:
        print(('ok    ' if good else 'FAIL  ') + name + ('' if good else ': %r' % (seen,)))
        ok, bad = ok + bool(good), bad + (not good)
    print('%d ok, %d FAIL' % (ok, bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
