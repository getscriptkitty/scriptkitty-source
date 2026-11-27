#!/usr/bin/env python3
"""The go-back's preview counts Windows' own files the go-back then leaves, in one line, as the go-back's reply does
(Windows run 24, README finding 189: the notebook's preview said "I tried a go-back to 22:41 just now, changing
nothing. It would leave 5 files put back." and nothing more; the go-back's answer then said "I left one of Windows' own
files as it was: it is Windows' own housekeeping, not your work." for StartupProfileData-NonInteractive in dev's AppData,
written again by the PowerShell that ran the second wreck: run-24/o-diary-back.jsonl lines 409 and 416).

Measured at 94c90fe: skd/win.py Views.back_ask counts those files (`system_left`) in the dry run too (the same selection,
`if system_left: r['system_left'] = system_left` in its `dry` branch), and ui/words.py back_plan never read it: only
report() (the reply) said it. Now words.system_left_words makes the one line for both, "I would leave ..." before and
"I left ..." after, with the same count.

REAL: skd/win.py (Keeper, Views.back_ask with and without dry), ui/server.py (App.preview and App.back over the service's
socket), ui/words.py. STAND-IN: Windows itself (tests/win/check-win-ui.py's fake platform under tests/win/check-win-real-diary.py).
Checks:
 run24_shape: her file deleted and one of Windows' own files (AppData\\Local\\Microsoft\\Windows\\PowerShell\\
   StartupProfileData-NonInteractive) written again after the time: the preview has exactly one line naming Windows' own
   files, "I would leave one of Windows' own files as it is: ...", the go-back's reply "I left one of Windows' own files
   as it was: ...", the same count; the preview's count (what the Go back button stands for) is her one file.
 several_counted: Windows' own files of tests/win/check-win-real-diary.py system_world (the reply counts 2): one line, "2 of Windows'
   own files", the same number as the reply's system_left.
 only_windows_own: only Windows' own file changed after the time: the preview says it would put nothing back, and the
   one line for Windows' own file.
CONTROL: tests/win-preview-own-control-20261123.txt (this check in a tree of the parent 94c90fe and on the branch)."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rd = load('check_win_real_diary', os.path.join(HERE, 'check-win-real-diary.py'))
win, words, server, cw, Service, via_engine, ev = rd.win, rd.words, rd.server, rd.cw, rd.Service, rd.via_engine, rd.ev
ok_n, fail_n = [0], [0]
OWN = "of Windows' own files"


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def texts(xs):
    return [x['text'] if isinstance(x, dict) else str(x) for x in xs or []]


def preview_and_back(folder, v, T0):
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v) as svc:
        pv = via_engine(folder, lambda: app.preview(T0))
        res = via_engine(folder, lambda: app.back(t=T0, raw=True))
    if svc.err is not None:
        raise AssertionError('service raised %r' % svc.err)
    return pv.get('preview') or {}, res


def run24_world(case, hers=True):
    plat, k, v, cli, pa, pb, folder = rd.mk(case)
    a = os.path.join(pa, 'r24', 'g.txt')
    own = os.path.join(pa, 'AppData', 'Local', 'Microsoft', 'Windows', 'PowerShell', 'StartupProfileData-NonInteractive')
    cw.wr(a, b'g before')
    cw.wr(own, b'P' * 1192)
    k.scan()
    T0 = plat.now()
    plat.clock += 1
    if hers:
        os.remove(a)
        ev(plat, k, (win.REMOVED, a))
    with open(own, 'r+b') as f:            # PowerShell writes its startup cache again, in place
        f.write(b'Q' * 1192)
    ev(plat, k, (win.MODIFIED, own))
    v.pump(force=True)
    return folder, v, T0, a, own


def own_lines(pv):
    return [t for t in texts(pv.get('sentences')) if OWN in t or "Windows' own" in t]


def main():
    # 1. run 24's shape
    folder, v, T0, a, own = run24_world('prevown24')
    pv, res = preview_and_back(folder, v, T0)
    raw = (res.get('raw') or {}).get('back') or {}
    said = [x['sentence']['text'] for x in res.get('left_alone') or [] if x.get('kind') == 'system']
    lines = own_lines(pv)
    check('run24_shape: the preview counts the one Windows-own file the go-back then leaves, in one line, and the reply '
          'says the same file',
          raw.get('system_left') == 1 and said == ["I left one of Windows' own files as it was: it is Windows' own "
                                                   "housekeeping, not your work."]
          and lines == ["I would leave one of Windows' own files as it is: it is Windows' own housekeeping, not your work."]
          and pv.get('count') == 1 and cw.rd(a) == b'g before' and cw.rd(own) == b'Q' * 1192,
          'preview %s (count %s); reply system_left %s, said %s; g.txt back %s; the PowerShell file left %s'
          % (texts(pv.get('sentences'))[:3], pv.get('count'), raw.get('system_left'), said, cw.rd(a) == b'g before',
             cw.rd(own) == b'Q' * 1192))

    # 2. several of Windows' own files (system_world: Edge's Preferences, a temp file, a package's state.db)
    plat, k, v2, pa, folder2, a2, sysf, ben, T2 = rd.system_world('prevown3')
    pv2, res2 = preview_and_back(folder2, v2, T2)
    raw2 = (res2.get('raw') or {}).get('back') or {}
    l2 = own_lines(pv2)
    n = raw2.get('system_left')
    check('several_counted: one line in the preview, the same number as the reply\'s system_left',
          isinstance(n, int) and n >= 2 and l2 == ["I would leave %d of Windows' own files as they are: they are Windows' own "
                                                  "housekeeping, not your work." % n],
          'reply system_left %s; preview lines %s' % (n, l2))

    # 3. only Windows' own file changed
    folder3, v3, T3, a3, own3 = run24_world('prevown0', hers=False)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v3):
        pv3 = via_engine(folder3, lambda: app.preview(T3)).get('preview') or {}
    t3 = texts(pv3.get('sentences'))
    check('only_windows_own: nothing of hers changed: the preview says it would put nothing back, and the one line',
          pv3.get('count') == 0 and any('it would put nothing back' in t for t in t3)
          and own_lines(pv3) == ["I would leave one of Windows' own files as it is: it is Windows' own housekeeping, "
                                 "not your work."], 'preview %s' % t3)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)


if __name__ == '__main__':
    main()
