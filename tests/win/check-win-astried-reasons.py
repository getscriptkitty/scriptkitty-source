#!/usr/bin/env python3
"""Windows `sk back T --as-tried <promise>`: a place the go-back could not put back DURING the run is said with the reason
the run found, not "Why is not known" (a checker's finding on skd/win.py Cli.back_to: it handed promise_check
`dict(plan[1])`, read as the not-put-back reasons from before the run).

REAL: skd/win.py (Keeper, Views, Cli: back_to, _run, _restore, promise_check, promise_differs).
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake); the failure is made by the check: the fake's replace and
in-place write refuse c.txt (as a program holding it open without sharing would), only during the go-back.
Checks:
 cli_run_failure_reason_named: after `sk back T --dry-run` planned c.txt and c.txt could not be written during the go-back,
   `sk back T --as-tried` says NOT AS PREVIEWED for c.txt with "It was not put back:" and the run's own reason (the refusal's
   words), and never "Why is not known".
 cli_run_failure_counted: the same go-back's own lines say c.txt was NOT PUT BACK (the failure really happened in the run,
   so the check above is about the run's reason and not a plan-time one).
 cli_plan_reason_still_named: a place the plan already could not put back (its kept copy removed before the run) is still
   said with its plan-time reason when it is not as the preview said (b.txt: the preview said it would be put back; its
   copy went between the preview and the press).
CONTROL: tests/win-astried-reasons-control-20261122.txt (this check in a tree of the parent and on the branch)."""
import importlib.util, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, cw, mk, ev = ui.win, ui.cw, ui.mk, ui.ev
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
    v.pump(force=True)
    return plat, k, v, P, T0


def refuse(plat, path, words):
    """The fake's replace and in-place write refuse `path` from now on."""
    key = os.path.normcase(os.path.abspath(path))
    for meth in ('replace', 'overwrite'):
        orig = getattr(plat, meth)

        def f(src, dst, _orig=orig):
            if os.path.normcase(os.path.abspath(dst)) == key:
                return False, words
            return _orig(src, dst)
        setattr(plat, meth, f)


def run(name, before_press=None):
    plat, k, v, P, T0 = world(name)
    out = []
    win.Cli(k, say=out.append).back_to(T0, dry=True)
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
    if not tok:
        return None, None, 'no --as-tried line in the dry run: %s' % out[-2:]
    if before_press:
        before_press(plat, k, P)
    said = []
    cli = win.Cli(k, say=said.append)
    refuse(cli.plat, P['c.txt'], 'held open by the check, no sharing')     # the go-back writes through its InRoots
    rc = cli.back_to(T0, promise=tok)
    return said, P, 'rc=%s' % rc


said, P, why = run('astried-run-fail')
c_np = [s for s in said or [] if 'NOT AS PREVIEWED' in s and 'c.txt' in s]
check('cli_run_failure_reason_named: c.txt could not be written during the go-back; `--as-tried` says it with the run\'s '
      'reason, not "Why is not known"',
      bool(c_np) and 'It was not put back:' in c_np[0] and 'held open by the check' in c_np[0]
      and 'Why is not known' not in c_np[0], '%s %s' % (why, c_np))
check('cli_run_failure_counted: the go-back\'s own lines say c.txt was NOT PUT BACK (the failure was in the run)',
      any(s.startswith('NOT PUT BACK:') and 'c.txt' in s and 'held open by the check' in s for s in said or []),
      str([s for s in said or [] if 'NOT PUT BACK' in s]))


def drop_b_copy(plat, k, P):
    """b.txt's kept copy (a link in the store) is removed between the preview and the press: the plan then cannot put it
    back, a reason known before the run."""
    for x in k.diary.read():
        if x.get('op') == 'delete' and str(x.get('path', '')).endswith('b.txt'):
            ref = (x.get('kept') or {}).get('ref')
            if ref and os.path.exists(ref):
                os.remove(ref)


said, P, why = run('astried-plan-fail', drop_b_copy)
b_np = [s for s in said or [] if 'NOT AS PREVIEWED' in s and 'b.txt' in s]
check('cli_plan_reason_still_named: b.txt\'s kept copy went before the press; `--as-tried` says it with that reason',
      bool(b_np) and 'It was not put back:' in b_np[0] and 'Why is not known' not in b_np[0], '%s %s' % (why, b_np))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
