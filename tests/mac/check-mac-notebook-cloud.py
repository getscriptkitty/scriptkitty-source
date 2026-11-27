#!/usr/bin/env python3
"""n24: the Mac notebook folds an agent's cloud calls. The Mac engine made one group per cloud call, so the notebook
showed 20 deletes as 20 lines (Pi measurement 16 Nov), each telling a Mac user to "open PowerShell as administrator".
Now skd/mac.py cloud_runs folds them as Windows' engine and the room do: same host, same kind (made or not), less
than CLOUD_GAP (60 s) between neighbours; made and deleted are never one line. A Mac cloud line names no command:
since the Mac ships the cloud engine (21 Nov, tests/cloud/check-cloud-mac-extra.py) a line with no owner on it names
`sudo sk undo N` in Terminal, never PowerShell.
Real: skd/mac.py groups_newest_first and Control.show, ui/words.py timeline (the notebook), ui/moments.py (the room).
Made up: the diary lines. NOT covered: a real Mac writing cloud lines (tests/cloud/check-cloud-mac-extra.py has the engine on the Mac code path; tests/mac/real/real-cloud.sh is the real Mac).
Run: python3 tests/mac/check-mac-notebook-cloud.py"""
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
BEFORE_FOLD = 'a3bd70e'        # skd/mac.py and ui/words.py before n24 (one notebook line per cloud call)


def load(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


mac = load('mac', os.path.join(ROOT, 'skd', 'mac.py'))
words = load('words', os.path.join(ROOT, 'ui', 'words.py'))
moments = load('moments', os.path.join(ROOT, 'ui', 'moments.py'))
NOW = time.time()


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def recs_of(spec):
    """spec: (seconds after the start, method, host, class) -> diary lines as the cloud engine writes them."""
    return [{'n': i + 1, 't': NOW - 900 + off, 'op': 'adapter', 'kind': 'cloud.call', 'cls': cls, 'destructive': cls != 'create',
             'kept': True, 'path': '%s https://%s/bkt/o%d' % (method, host, i)} for i, (off, method, host, cls) in enumerate(spec)]


def groups(eng_mod, recs):
    return [eng_mod._public(g) for g in eng_mod.groups_newest_first(recs, lambda r: True, set())]


def cloud_rows(words_mod, gs):
    """Every cloud line of the notebook, also those inside a row of small changes that opens (made things are small)."""
    out = []
    for x in words_mod.timeline(gs, NOW):
        out.extend(y for y in ([x] if x.get('row') != 'fold' else x.get('lines', [])) if y.get('kind') == 'cloud')
    return out


TWENTY_DELETES = [(i * 1.5, 'DELETE', 'play.min.io', 'destructive') for i in range(20)]
TWO_RUNS = [(i * 2.0, 'DELETE', 'play.min.io', 'destructive') for i in range(10)] + \
           [(120 + i * 2.0, 'DELETE', 'play.min.io', 'destructive') for i in range(10)]
MIXED = [(0, 'PUT', 'a.example.com', 'create'), (5, 'PUT', 'b.example.com', 'create'),
         (10, 'DELETE', 'a.example.com', 'destructive'), (15, 'PUT', 'a.example.com', 'create'),
         (20, 'DELETE', 'a.example.com', 'destructive')]


def c_mac_notebook_folds_cloud_runs():
    recs = recs_of(TWENTY_DELETES)
    gs = groups(mac, recs)
    rows = cloud_rows(words, gs)
    print('      20 deletes in 30 s: %d notebook line(s): %r' % (len(rows), [r['sentence']['text'] for r in rows]))
    need(len(gs) == 1 and gs[0]['n'] == 20, 'the engine made %d groups (n %s)' % (len(gs), [g['n'] for g in gs]))
    need(len(rows) == 1 and rows[0]['sentence']['text'] == 'An agent deleted 20 things on play.min.io.',
         [r['sentence']['text'] for r in rows])
    # the line opens to all 20 calls (the window's `show`)
    eng = type('E', (), {})()
    ctl = mac.Control.__new__(mac.Control)
    ctl._view = lambda sc: (recs, set())
    shown = ctl.show((lambda r: True, None), {'id': gs[0]['id'], 'limit': 200})
    need(shown.get('ok') and len(shown['entries']) == 20, 'show gave %r' % shown)
    need([e['n'] for e in shown['entries']] == list(range(1, 21)), [e['n'] for e in shown['entries']])
    need(all(e['what'].startswith('an agent deleted something on play.min.io: /bkt/o') for e in shown['entries']), shown['entries'][:2])
    # and the window's undo of a line that carries no owner is refused in words, naming the administrator's command
    ctl.state = type('S', (), {'watching': True})()
    ctl.undo_lock = None
    ans = ctl.undo(501, (lambda r: True, None), {'id': gs[0]['id']})
    need(ans.get('ok') is False and 'only an administrator can put it back' in str(ans) and 'sudo sk undo %d' % gs[0]['id'] in str(ans), ans)


def c_mac_burst_past_20_is_counted_whole():
    """the group's `cloud` list stops at 20 calls; the line counts every call (the engine's `cloud_verbs`)"""
    gs = groups(mac, recs_of([(i * 0.5, 'DELETE', 'play.min.io', 'destructive') for i in range(50)]))
    rows = [r['sentence']['text'] for r in cloud_rows(words, gs)]
    cm = [m['line']['text'] for m in moments.model({'ok': True, 'groups': gs}, NOW)['moments'] if m.get('kind') == 'cloud']
    print('      50 deletes: notebook %r, room %r' % (rows, cm))
    need(rows == ['An agent deleted 50 things on play.min.io.'] and cm == rows, (rows, cm))


def c_mac_notebook_two_runs_stay_two_lines():
    gs = groups(mac, recs_of(TWO_RUNS))
    rows = cloud_rows(words, gs)
    print('      two runs 2 min apart: %r' % [r['sentence']['text'] for r in rows])
    need(len(rows) == 2 and all(r['sentence']['text'] == 'An agent deleted 10 things on play.min.io.' for r in rows),
         [r['sentence']['text'] for r in rows])


def c_mac_notebook_made_deleted_and_hosts_apart():
    gs = groups(mac, recs_of(MIXED))
    rows = sorted(r['sentence']['text'] for r in cloud_rows(words, gs))
    print('      made / deleted / other host: %r' % rows)
    need(rows == sorted(['An agent made 2 new things on a.example.com.', 'An agent deleted 2 things on a.example.com.',
                         'An agent made something on b.example.com: /bkt/o1.']), rows)


def c_mac_cloud_line_names_terminal_not_powershell():
    for spec in (TWENTY_DELETES, TWENTY_DELETES[:1]):
        for r in cloud_rows(words, groups(mac, recs_of(spec))):
            said = str(r['undo']) + str(r['go_back'])
            need('PowerShell' not in said and "'@" not in said, said)
            need(r['undo']['typed'] == 'sudo sk undo %d' % r['id'] and 'open Terminal' in r['undo']['why']['text'], r['undo'])
            need(r['go_back']['typed'] == 'sudo sk undo %d' % r['id'], r['go_back'])


def c_room_and_notebook_agree_on_the_mac():
    for name, spec in (('twenty', TWENTY_DELETES), ('two runs', TWO_RUNS), ('mixed', MIXED)):
        gs = groups(mac, recs_of(spec))
        cm = [m for m in moments.model({'ok': True, 'groups': gs}, NOW)['moments'] if m.get('kind') == 'cloud']
        rows = cloud_rows(words, gs)
        need(len(cm) == len(rows), (name, [m['line']['text'] for m in cm], [r['sentence']['text'] for r in rows]))
        need(sorted(m['ids'] for m in cm) == sorted([r['id']] for r in rows), (name, [m['ids'] for m in cm], [r['id'] for r in rows]))


def c_windows_cloud_words_unchanged():
    g = {'id': 7, 't0': NOW - 60, 't1': NOW - 60, 'who': {}, 'by': [], 'counts': {}, 'where': '', 'paths': [], 'n': 1,
         'destructive': True, 'lost': 0, 'by_sk': False, 'kinds': ['cloud'], 'undone': False, 'cloud_who': 'unknown', 'cloud_admin': True,
         'cloud': [{'verb': 'deleted', 'host': 'play.min.io', 'path': '/b/o', 'kept': True}]}
    r = cloud_rows(words, [g])[0]
    need('open PowerShell as administrator and run sk undo 7' in r['undo']['why']['text'], r['undo'])


def c_control_before_the_fold():
    d = tempfile.mkdtemp(prefix='sk-n24-old-')
    for rel, nm in (('skd/mac.py', 'mac_old.py'), ('ui/words.py', 'words_old.py')):
        t = subprocess.run(['git', '-C', ROOT, 'show', '%s:%s' % (BEFORE_FOLD, rel)], capture_output=True, text=True, timeout=30)
        need(t.returncode == 0, 'CONTROL could not read %s at %s: %s' % (rel, BEFORE_FOLD, t.stderr[:200]))
        open(os.path.join(d, nm), 'w', encoding='utf-8').write(t.stdout)
    old_mac, old_words = load('mac_old', os.path.join(d, 'mac_old.py')), load('words_old', os.path.join(d, 'words_old.py'))
    rows = cloud_rows(old_words, groups(old_mac, recs_of(TWENTY_DELETES)))
    print('      before the fold: %d notebook lines for 20 deletes' % len(rows))
    need(len(rows) == 20, 'CONTROL: the old notebook gave %d lines, so this check could not tell the fix apart' % len(rows))
    need('PowerShell' in str(rows[0]['undo']), 'CONTROL: the old Mac line did not name PowerShell')


CHECKS = [('n24: 20 cloud deletes in 30 s are ONE notebook line that opens to all 20 (mac_notebook_folds_cloud_runs)', c_mac_notebook_folds_cloud_runs),
          ('a burst of 50 reads 50 in the notebook and the room, not 20', c_mac_burst_past_20_is_counted_whole),
          ('two runs 2 minutes apart are two lines', c_mac_notebook_two_runs_stay_two_lines),
          ('made and deleted, and another host, are lines of their own', c_mac_notebook_made_deleted_and_hosts_apart),
          ('a Mac cloud line with no owner names `sudo sk undo N` in Terminal: no PowerShell, no @time', c_mac_cloud_line_names_terminal_not_powershell),
          ('the room and the notebook show the same number of cloud lines on the Mac', c_room_and_notebook_agree_on_the_mac),
          ('Windows cloud words are unchanged', c_windows_cloud_words_unchanged),
          ('CONTROL: before the fold, 20 lines and PowerShell words', c_control_before_the_fold)]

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
