#!/usr/bin/env python3
"""Windows engine: a go-back that follows its preview says where it did not do what the preview said (row 13).

Real Windows run 20, part 1 (sandbox/winrec/README.md finding 154): the preview at 09:00 named 10 places and 3 AppData
files; the go-back at 09:10 put back 19 (9 AppData) and nothing told the person it differed. Now the preview hands back a
`promise` (skd/win.py promise_token: per place what it said, the time, the last diary line it read); the window
(ui/server.py) carries it to the next go-back to that time, `sk back T --dry-run` prints it for `--as-tried`; after the
go-back skd/win.py promise_differs reads each place again and the reply's `differs` names each place that is not as the
preview said or that changed after it (with the diary's time); nothing more when they agree. ui/words.py report says it.

REAL: skd/win.py (Keeper, Views, Cli), ui/server.py, ui/engine.py, ui/words.py.
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake: folders for a volume and for shadow copies, watcher events
handed in by the check).
Checks:
 agree_window_says_nothing_extra: preview, then the window's go-back with nothing changed between: no `differs`, no
   sentence about the preview in the report.
 changed_window_*: preview, then c.txt (in the preview) written again and d.txt (not in it) deleted, then the window's
   go-back: `differs` names c.txt as changed after the preview and d.txt as not in the preview, nothing else; the
   window's report says it.
 cli_agree_says_nothing_extra / cli_changed_names_the_file: `sk back T --dry-run` prints `--as-tried <promise>`; `sk back
   T --as-tried <promise>` says NOT AS PREVIEWED for c.txt after the change, and nothing of the kind with no change.
CONTROL: the parent (no promise) fails the changed_* and cli_* checks.
NOT covered: real Windows (run 21), a file open in another program at the press."""
import importlib.util, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, server, cw, mk, ev, Service, via_engine = ui.win, ui.server, ui.cw, ui.mk, ui.ev, ui.Service, ui.via_engine
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def world(name):
    plat, k, v, cli, pa, pb, folder = mk(name)
    docs = os.path.join(pa, 'docs')
    P = {n: os.path.join(docs, n) for n in ('a.txt', 'b.txt', 'c.txt', 'd.txt')}
    for n, data in (('a.txt', b'A0' * 50), ('b.txt', b'B0' * 70), ('c.txt', b'C0' * 30), ('d.txt', b'D0' * 40)):
        cw.wr(P[n], data)
    k.scan()
    k.tick()                                # a shadow copy: c.txt's old version is in it
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    for n in ('a.txt', 'b.txt'):
        os.remove(P[n])
    ev(plat, k, *[(win.REMOVED, P[n]) for n in ('a.txt', 'b.txt')])
    with open(P['c.txt'], 'r+b') as f:
        f.write(b'C1-agent')
    ev(plat, k, (win.MODIFIED, P['c.txt']))
    cw.wr(os.path.join(pa, 'new1.txt'), b'new by the agent')
    ev(plat, k, (win.ADDED, os.path.join(pa, 'new1.txt')))
    v.pump(force=True)
    return plat, k, v, P, T0, folder


def change_after_preview(plat, k, P):
    plat.clock += 30
    with open(P['c.txt'], 'r+b') as f:
        f.write(b'C2-later')
    os.remove(P['d.txt'])
    ev(plat, k, (win.MODIFIED, P['c.txt']), (win.REMOVED, P['d.txt']))
    plat.clock += 30


def texts(rep):
    return [str(s.get('text')) for s in (rep.get('lines') or []) + (rep.get('steps') or []) if isinstance(s, dict)]


def window(name, change):
    plat, k, v, P, T0, folder = world(name)
    app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
    with Service(v):
        pv = via_engine(folder, lambda: app.preview(T0))
    if change:
        change_after_preview(plat, k, P)
        v.pump(force=True)
    with Service(v):
        res = via_engine(folder, lambda: app.back(t=T0, raw=True))
    return pv, res


pv, res = window('promise-agree', False)
raw = (res.get('raw') or {}).get('back') or {}
said = [t for t in texts(res) if 'preview' in t]
check('agree_window_says_nothing_extra: preview then the window\'s go-back, nothing changed between: no differs, no '
      'sentence about the preview', bool((pv.get('preview') or {}).get('dry')) and raw.get('restored', 0) >= 2
      and not raw.get('differs') and not said and not res.get('differs'),
      'restored=%s differs=%s said=%s' % (raw.get('restored'), raw.get('differs'), said))

pv, res = window('promise-changed', True)
raw = (res.get('raw') or {}).get('back') or {}
dif = raw.get('differs') or []
c_say = [x.get('say') for x in dif if str(x.get('path', '')).endswith('c.txt')]
d_say = [x.get('say') for x in dif if str(x.get('path', '')).endswith('d.txt')]
check('changed_window_names_the_file: c.txt written after the preview is named, with "after the preview"',
      bool(c_say) and 'after the preview' in c_say[0], 'differs=%s' % dif)
check('changed_window_names_a_place_not_in_the_preview: d.txt deleted after the preview is named as not in it',
      bool(d_say) and 'was not in the preview' in d_say[0], 'differs=%s' % dif)
words_said = texts(res)
check('changed_window_report_says_it: the window\'s report has a line naming c.txt and the verdict says the go-back was '
      'not just what its preview said', any('c.txt' in t and 'preview' in t for t in words_said)
      and 'preview' in str((res.get('verdict') or {}).get('text', '')),
      'lines=%s verdict=%s' % (words_said[:4], res.get('verdict')))
others = [x for x in dif if not str(x.get('path', '')).endswith(('c.txt', 'd.txt'))]
check('changed_window_names_only_those: no other place is named (a.txt, b.txt, new1.txt are as the preview said)',
      bool(dif) and not others, 'others=%s' % others)


def cli_run(name, change):
    plat, k, v, P, T0, folder = world(name)
    out = []
    try:
        rc0 = win.Cli(k, say=out.append).back_to(T0, dry=True)
    except TypeError as ex:
        return None, 'TypeError: %s' % ex
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
    if not tok:
        return None, 'no --as-tried line in the dry run (rc %s): %s' % (rc0, out[-2:])
    if change:
        change_after_preview(plat, k, P)
    said = []
    try:
        rc = win.Cli(k, say=said.append).back_to(T0, promise=tok)
    except TypeError as ex:
        return None, 'TypeError: %s' % ex
    return said, 'rc=%s' % rc


said, why = cli_run('promise-cli-agree', False)
check('cli_agree_says_nothing_extra: `sk back T --as-tried <the dry run\'s promise>` with nothing changed says no NOT AS '
      'PREVIEWED', said is not None and not any('NOT AS PREVIEWED' in s for s in said), why)
said, why = cli_run('promise-cli-changed', True)
check('cli_changed_names_the_file: after c.txt changed, `sk back T --as-tried` says NOT AS PREVIEWED: c.txt changed at '
      '... after the preview', said is not None and any('NOT AS PREVIEWED' in s and 'c.txt' in s and 'after the preview' in s
                                                       for s in said), '%s %s' % (why, [s for s in said or [] if 'PREVIEW' in s]))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
