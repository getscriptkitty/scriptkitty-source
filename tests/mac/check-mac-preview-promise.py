#!/usr/bin/env python3
"""Mac engine: a go-back that follows its preview says where it did not do what the preview said (row 13).

Real Windows run 20 part 1 (sandbox/winrec/README.md finding 154): the preview named 10 places and 3 AppData files, the go-back
put back 19, and nothing said so. On a Mac now: the window socket's `back` with `dry` hands back a `promise` (skd/mac.py
promise_token); the window (ui/server.py) carries it to the go-back; `sudo sk back T --dry-run` prints it for `--as-tried`;
after the go-back promise_check / promise_differs read each place again and name each one not as the preview said or changed
after it (the diary's time); nothing more when they agree.

REAL: skd/mac.py (Engine, Control and its socket, run_back, back_core), ui/server.py, ui/engine.py, ui/words.py.
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform; the check tells the engine what changed with
reconcile_paths, as the other Mac checks do).
Checks: agree_window_says_nothing_extra; changed_window_names_the_file (a1.txt, in the preview, made again after it);
changed_window_names_a_place_not_in_the_preview (a4.txt deleted after it); changed_window_names_only_those;
cli_agree_says_nothing_extra / cli_changed_names_the_file (`sudo sk back Ns --dry-run`, then `... --as-tried <promise>`).
CONTROL: the parent (no promise) fails the changed_* and cli_* checks (tests/preview-promise-control-20261122.txt)."""
import importlib.util, io, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_mac_ui', os.path.join(HERE, 'check-mac-ui.py'))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World, ALICE = ui.mac, ui.World, ui.ALICE
sys.path.insert(0, os.path.join(ui.ROOT, 'ui'))
import server  # noqa: E402

ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def world():
    w = World()
    P = {n: os.path.join(w.alice, n) for n in ('a1.txt', 'a2.txt', 'a3.txt', 'a4.txt')}
    for n, t in (('a1.txt', 'alice one ' * 20), ('a2.txt', 'alice two ' * 30), ('a3.txt', 'alice three ' * 10),
                 ('a4.txt', 'alice four ' * 9)):
        w.write(P[n], t)
    w.walk()
    w.p.clock += 120
    T0 = w.p.now()
    for n in ('a1.txt', 'a2.txt'):
        w.gone(P[n])
    w.p.clock += 60
    w.write(os.path.join(w.alice, 'n1.txt'), 'new by the agent')
    w.eng.reconcile_paths([os.path.join(w.alice, 'n1.txt')])
    w.p.clock += 600
    return w, P, T0


def change(w, P):
    w.p.clock += 30
    w.write(P['a1.txt'], 'made again after the preview')
    w.eng.reconcile_paths([P['a1.txt']])
    w.gone(P['a4.txt'])
    w.p.clock += 30


def texts(rep):
    return [str(s.get('text')) for s in (rep.get('lines') or []) if isinstance(s, dict)]


def window(chg):
    w, P, T0 = world()
    w.up()
    os.environ['SK_SOCK'] = w.sock
    w.p.uid = ALICE
    app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
    pv = app.preview(T0)
    if chg:
        change(w, P)
    res = app.back(t=T0, raw=True)
    try:
        w.srv.close()
    except Exception:
        pass
    return pv, res


pv, res = window(False)
raw = (res.get('raw') or {}).get('back') or {}
check('agree_window_says_nothing_extra: preview then the window\'s go-back, nothing changed between: no differs, no sentence '
      'about the preview', bool((pv.get('preview') or {}).get('dry')) and raw.get('restored', 0) >= 2 and not raw.get('differs')
      and not [t for t in texts(res) if 'preview' in t], 'restored=%s differs=%s' % (raw.get('restored'), raw.get('differs')))
pv, res = window(True)
raw = (res.get('raw') or {}).get('back') or {}
dif = raw.get('differs') or []
a1 = [x.get('say') for x in dif if str(x.get('path', '')).endswith('a1.txt')]
a4 = [x.get('say') for x in dif if str(x.get('path', '')).endswith('a4.txt')]
check('changed_window_names_the_file: a1.txt made again after the preview is named, changed after the preview',
      bool(a1) and 'after the preview' in a1[0], 'differs=%s' % dif)
check('changed_window_names_a_place_not_in_the_preview: a4.txt deleted after the preview is named as not in it',
      bool(a4) and 'was not in the preview' in a4[0], 'differs=%s' % dif)
check('changed_window_names_only_those, and the window\'s report says it',
      bool(dif) and all(str(x.get('path', '')).endswith(('a1.txt', 'a4.txt')) for x in dif)
      and any('a1.txt' in t for t in texts(res)), 'differs=%s lines=%s' % (dif, texts(res)[:3]))


def cli(chg):
    w, P, T0 = world()
    w.up()                     # as in the window case: the service has taken in every line before sk runs
    w.p.uid = 0
    eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
    out = io.StringIO()
    rc = mac.run_back(eng, '%ds' % round(w.p.now() - T0), out, dry=True)
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out.getvalue().splitlines() if '--as-tried ' in ln), None)
    if not tok:
        return None, 'no --as-tried line (rc %s): %s' % (rc, out.getvalue()[-300:])
    if chg:
        change(w, P)
    out = io.StringIO()
    try:
        rc = mac.run_back(eng, '%ds' % round(w.p.now() - T0), out, promise=tok)
    except TypeError as ex:
        return None, 'TypeError: %s' % ex
    eng.close_stores()
    try:
        w.srv.close()
    except Exception:
        pass
    return out.getvalue().splitlines(), 'rc=%s' % rc


said, why = cli(False)
check('cli_agree_says_nothing_extra: `sudo sk back Ns --as-tried <the dry run\'s promise>` with nothing changed: no NOT AS '
      'PREVIEWED', said is not None and not any('NOT AS PREVIEWED' in s for s in said), '%s %s' % (why, (said or [])[-6:]))
said, why = cli(True)
check('cli_changed_names_the_file: after a1.txt changed, NOT AS PREVIEWED names it, changed after the preview',
      said is not None and any('NOT AS PREVIEWED' in s and 'a1.txt' in s and 'after the preview' in s for s in said),
      '%s %s' % (why, [s for s in said or [] if 'PREVIEW' in s]))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
