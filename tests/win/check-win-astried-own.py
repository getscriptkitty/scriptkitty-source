#!/usr/bin/env python3
"""Windows `sk back T --as-tried <promise>` and the window's go-back words: Windows' own files are counted in one line, not
said among the person's own NOT AS PREVIEWED lines; every one is listed under --all and --json (Windows run 23
finding 178, sandbox/winrec/run-23/b-astried.txt: PowerShell rewrote its own
AppData\\Local\\Microsoft\\Windows\\PowerShell\\StartupProfileData-NonInteractive between the preview and the press, and
`sk back m5 --as-tried` said "NOT AS PREVIEWED: StartupProfileData-NonInteractive changed at 19:39:4x, after the preview;
..." beside c.txt, while its own count line already hid Windows' own files behind --all).

REAL: skd/win.py (Keeper, Views, Cli: back_to, _say_differs, promise_check, promise_differs, churn_kind), ui/server.py,
ui/engine.py, ui/words.py (report: the `differs` lines and the verdict).
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake); PowerShell's rewrite is a write and a watcher event made by
the check, between the preview and the press, as run 23 measured it.
Checks:
 cli_own_file_not_said_among_mine: plain `sk back T --as-tried`: c.txt (the person's, changed after the preview) has its
   NOT AS PREVIEWED line; no NOT AS PREVIEWED line names StartupProfileData-NonInteractive.
 cli_own_file_counted: the same output has one counted line "NOT AS PREVIEWED: and 1 of Windows' own files in AppData
   ... (--all lists them)".
 cli_all_lists_it: with --all (Cli show_all) the line naming StartupProfileData-NonInteractive is there and no counted line.
 cli_json_lists_it: `sk back ... --json` (win.main's own path: say into a list with show_all) lists it.
 cli_promise_check_marks_churn: promise_check marks the Windows-own line `churn: appdata` and not c.txt's.
 window_engine_never_names_it: the window's preview then go-back, with the same rewrite between: the reply's `differs`
   names c.txt and no Windows-own file (the window leaves those for an administrator: system_left).
 words_fold_own_line / words_own_only_is_calm: ui/words.py report, given a `differs` with a churn-marked line (as the engine
   marks it): the person's places are said with their header counting only them, the Windows-own one is one counted line
   that does not name it; with only a Windows-own line there is no "did not do just what its preview said" verdict.
CONTROL: tests/win-astried-own-control-20261122.txt (this check in a tree of the parent 7c929b9 and on the branch)."""
import importlib.util, json, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, server, cw, mk, ev, Service, via_engine = ui.win, ui.server, ui.cw, ui.mk, ui.ev, ui.Service, ui.via_engine
sys.path.insert(0, os.path.join(ui.ROOT, 'ui'))
import words  # noqa: E402

ok_n, fail_n = [0], [0]
OWN = 'StartupProfileData-NonInteractive'


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def world(name):
    plat, k, v, cli, pa, pb, folder = mk(name)
    docs = os.path.join(pa, 'docs')
    P = {n: os.path.join(docs, n) for n in ('a.txt', 'c.txt')}
    P['own'] = os.path.join(pa, 'AppData', 'Local', 'Microsoft', 'Windows', 'PowerShell', OWN)
    for n, data in (('a.txt', b'A0' * 50), ('c.txt', b'C0' * 30), ('own', b'PS0' * 40)):
        cw.wr(P[n], data)
    k.scan()
    k.tick()                                # a shadow copy: c.txt's and the PowerShell file's old versions are in it
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    os.remove(P['a.txt'])
    ev(plat, k, (win.REMOVED, P['a.txt']))
    for n, data in (('c.txt', b'C1-agent'), ('own', b'PS1')):
        with open(P[n], 'r+b') as f:
            f.write(data)
        ev(plat, k, (win.MODIFIED, P[n]))
    v.pump(force=True)
    return plat, k, v, P, T0, folder


def change_after_preview(plat, k, P):
    """dev writes c.txt again; PowerShell rewrites its own StartupProfileData-NonInteractive (run 23, 19:39:46)."""
    plat.clock += 20
    for n, data in (('c.txt', b'C2-later'), ('own', b'PS2-by-powershell')):
        with open(P[n], 'r+b') as f:
            f.write(data)
        ev(plat, k, (win.MODIFIED, P[n]))
    plat.clock += 20


def cli_run(name, show_all=False):
    plat, k, v, P, T0, folder = world(name)
    out = []
    win.Cli(k, say=out.append, show_all=show_all).back_to(T0, dry=True)
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
    if not tok:
        return None, 'no --as-tried line in the dry run: %s' % out[-2:]
    change_after_preview(plat, k, P)
    said = []
    cli = win.Cli(k, say=said.append, show_all=show_all)
    rc = cli.back_to(T0, promise=tok)
    return said, 'rc=%s' % rc


said, why = cli_run('own-cli-plain')
np = [s for s in said or [] if 'NOT AS PREVIEWED' in s]
check('cli_own_file_not_said_among_mine: c.txt has its NOT AS PREVIEWED line and none names ' + OWN,
      any('c.txt' in s for s in np) and not any(OWN in s for s in np), '%s %s' % (why, np))
check("cli_own_file_counted: one counted line for Windows' own files in AppData, ending (--all lists them)",
      sum(1 for s in np if "and 1 of Windows' own files in AppData" in s and '--all lists them' in s) == 1, str(np))

said, why = cli_run('own-cli-all', show_all=True)
np = [s for s in said or [] if 'NOT AS PREVIEWED' in s]
check('cli_all_lists_it: with --all the NOT AS PREVIEWED line naming %s is there, and no counted line' % OWN,
      any(OWN in s and 'after the preview' in s for s in np) and not any('--all lists them' in s for s in np), str(np))

# --json: win.main runs `said = []; cli.say, cli.show_all = said.append, True` then cli.back(...); the same here
plat, k, v, P, T0, folder = world('own-cli-json')
out = []
win.Cli(k, say=out.append).back_to(T0, dry=True)
tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), '')
change_after_preview(plat, k, P)
cli = win.Cli(k, say=lambda *a: None, show_all=False)
said = []
cli.say, cli.show_all = said.append, True
rc = cli.back_to(T0, promise=tok)
blob = json.dumps({'ok': rc == 0, 'exit': rc, 'lines': said})
check('cli_json_lists_it: the --json answer lists the NOT AS PREVIEWED line naming ' + OWN,
      OWN in blob and 'NOT AS PREVIEWED' in blob and '--all lists them' not in blob, str([s for s in said if 'PREVIEW' in s]))

# promise_check marks the line
plat, k, v, P, T0, folder = world('own-mark')
out = []
win.Cli(k, say=out.append).back_to(T0, dry=True)
tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), '')
change_after_preview(plat, k, P)
n_press = max([x.get('n', 0) for x in k.diary.read()] or [0])
pv = win.promise_read(tok)
sel = {win._norm(p): p for p in (P['c.txt'], P['own'], P['a.txt'])}
d = win.Cli.promise_check(k, pv, sel, {}, n_press) if pv else []
own_l = [x for x in d if OWN in str(x.get('path'))]
c_l = [x for x in d if str(x.get('path')).endswith('c.txt')]
check("cli_promise_check_marks_churn: the Windows-own line carries churn 'appdata', c.txt's carries none",
      bool(own_l) and own_l[0].get('churn') == 'appdata' and bool(c_l) and not c_l[0].get('churn'), str(d))


# the window: preview, the same rewrite, then the go-back
def texts(rep):
    return [str(s.get('text')) for s in (rep.get('lines') or []) + (rep.get('steps') or []) if isinstance(s, dict)]


plat, k, v, P, T0, folder = world('own-window')
app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
with Service(v):
    pvw = via_engine(folder, lambda: app.preview(T0))
change_after_preview(plat, k, P)
v.pump(force=True)
with Service(v):
    res = via_engine(folder, lambda: app.back(t=T0, raw=True))
raw = (res.get('raw') or {}).get('back') or {}
dif = raw.get('differs') or []
check("window_engine_never_names_it: the window's differs names c.txt and no Windows-own file (left for an administrator)",
      any(str(x.get('path', '')).endswith('c.txt') for x in dif) and not any(OWN in json.dumps(x) for x in dif)
      and not any(OWN in t for t in texts(res)), 'differs=%s system_left=%s' % (dif, raw.get('system_left')))

# ui/words.py report over a differs with a churn-marked line, as the engine marks it
own_path = 'C:\\Users\\dev\\AppData\\Local\\Microsoft\\Windows\\PowerShell\\' + OWN
rep = {'ok': True, 'restored': 3, 'differs': [
    {'path': 'C:\\Users\\dev\\r24\\c.txt', 'say': 'c.txt changed at 19:39:46, after the preview; the go-back put it back as '
                                                 'the preview said, so that later change was undone too.'},
    {'path': own_path, 'churn': 'appdata', 'say': OWN + ' changed at 19:39:46, after the preview; the go-back put it back '
                                                        'as the preview said, so that later change was undone too.'}]}
out = words.report(rep, kind='back')
lines = [str(s.get('text')) for s in out.get('differs') or []]
check("words_fold_own_line: the header counts 1 place, c.txt is said, the Windows-own file is one counted line that does "
      "not name it", bool(lines) and 'in 1 place' in lines[0] and any('c.txt' in t for t in lines)
      and not any(OWN in t for t in texts(out)) and any("one of Windows' own files in AppData" in t for t in lines)
      and 'preview' in str((out.get('verdict') or {}).get('text', '')), 'lines=%s verdict=%s' % (lines, out.get('verdict')))
rep2 = {'ok': True, 'restored': 3, 'differs': [rep['differs'][1]]}
out2 = words.report(rep2, kind='back')
lines2 = [str(s.get('text')) for s in out2.get('differs') or []]
check("words_own_only_is_calm: only a Windows-own line: one counted line, no verdict that the go-back was not what its "
      "preview said, and the file is not named", len(lines2) == 1 and "Windows' own files in AppData" in lines2[0]
      and 'preview said' not in str((out2.get('verdict') or {}).get('text', '')) and not any(OWN in t for t in texts(out2)),
      'lines=%s verdict=%s' % (lines2, out2.get('verdict')))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
