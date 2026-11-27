#!/usr/bin/env python3
"""Mac engine: the window's go-back preview is the service's dry run of that go-back, and it equals what the go-back then does,
file by file (row 13, 22 Nov).

Before this the window's confirm counted the diary's lines after the time (ui/words.py back_preview: "not a promise ... the
engine has no dry run"). Now ui/server.py App.preview asks the window socket `back` with `dry` (only when status says
`dry_back`); skd/mac.py Control._dry_back runs _do_undo's selection and plan_back (the very plan _back_core carries out) and
writes nothing; ui/words.py back_plan says it. `sudo sk back TIME --dry-run` (run_back dry) prints the same plan.

REAL: skd/mac.py (Engine, Control and its socket, collect, plan_back, dry_back, back_core), ui/server.py, ui/engine.py, ui/words.py.
STAND-IN: macOS (tests/mac/check-mac-ui.py's FakePlatform: no FSEvents, no snapshots, no copy-on-write; the check tells the
engine what changed with reconcile_paths, as its other checks do).
The world: alice's a1.txt and a2.txt deleted, a3.txt written over in place, n1.txt made after the time; bob's b1.txt deleted.
Checks: preview_writes_nothing, preview_is_a_plan, cli_dry_run_names_every_place, plan_equals_result_* (every place the
go-back changed is in the preview, every planned place holds the planned SHA-256 after it, the not-put-back paths are the same).
CONTROL: the tree before the fix fails preview_is_a_plan and the plan checks (the preview counts diary lines).
NOT covered: a real Mac (GitHub's Mac runner did not run this), a go-back from a snapshot (no SHA-256 is promised for those)."""
import contextlib, hashlib, importlib.util, io, json, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_mac_ui', os.path.join(HERE, 'check-mac-ui.py'))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, words, engine, World, ALICE = ui.mac, ui.words, ui.engine, ui.World, ui.ALICE
sys.path.insert(0, os.path.join(ui.ROOT, 'ui'))
import server  # noqa: E402

ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


w = World()
A1, A2, A3, N1 = (os.path.join(w.alice, n) for n in ('a1.txt', 'a2.txt', 'a3.txt', 'n1.txt'))
B1 = os.path.join(w.bob, 'b1.txt')
for p, t in ((A1, 'alice one ' * 20), (A2, 'alice two ' * 30), (A3, 'alice three ' * 10), (B1, 'bob one')):
    w.write(p, t)
w.walk()
w.p.clock += 120
T0 = w.p.now()
for p in (A1, A2, B1):
    w.gone(p)
w.p.clock += 60
with open(A3, 'r+') as f:
    f.write('AGENT WROTE HERE')
w.eng.reconcile_paths([A3])
w.p.clock += 60
w.write(N1, 'new by the agent')
w.eng.reconcile_paths([N1])
w.p.clock += 600
w.up()
os.environ['SK_SOCK'] = w.sock                         # the window's client, at this world's socket (cwd is w.root)
w.p.uid = ALICE


def snap():
    out = {}
    for root, dirs, files in os.walk(w.vol):
        for n in files:
            p = os.path.join(root, n)
            with open(p, 'rb') as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
    return out


before, dlen = snap(), len(w.eng.diary.read())
app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
pre = app.preview(T0).get('preview') or {}
mid = snap()
diff = sorted(p for p in set(before) | set(mid) if before.get(p) != mid.get(p))
check('preview_writes_nothing: every file holds the same SHA-256, the diary has no new line',
      not diff and len(w.eng.diary.read()) == dlen, '%d files differ, %d new diary lines' % (len(diff), len(w.eng.diary.read()) - dlen))
plan = pre.get('plan') if isinstance(pre.get('plan'), list) else None
check('preview_is_a_plan: the window\'s preview is the service\'s dry run (dry, plan rows)', pre.get('dry') is True and bool(plan),
      'dry=%s, plan=%s; words: %s' % (pre.get('dry'), len(plan) if plan is not None else None,
                                      [s.get('text') for s in pre.get('sentences') or []][:2]))
plan = plan or []
buf = io.StringIO()
try:
    eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
    todo, by_path = mac.collect(eng.diary.read(), lambda r: r['t'] > T0)
    todo = {k_: v_ for k_, v_ in todo.items() if k_.startswith(w.alice + '/')}
    rc = mac.say_dry(*mac.dry_core(eng, todo, by_path), buf)
    eng.close_stores()
except AttributeError as ex:
    rc = 'AttributeError: %s' % ex
after_cli = snap()
txt = buf.getvalue()
miss = [x['path'] for x in plan if x['path'] not in txt]
check('cli_dry_run_names_every_place: `sudo sk back TIME --dry-run`\'s words name each planned place, nothing written',
      bool(plan) and not miss and after_cli == mid and rc == 0, 'rc=%s, %d missing, %d files changed' % (
          rc, len(miss), sum(1 for p in set(mid) | set(after_cli) if mid.get(p) != after_cli.get(p))))
res = app.back(t=T0, raw=True)
raw = (res.get('raw') or {}).get('back') or res.get('raw') or {}
after = snap()
changed = sorted(p for p in set(after_cli) | set(after) if after_cli.get(p) != after.get(p) and p.startswith(w.alice + '/'))
byp = {x['path']: x for x in plan}
unplanned = [p for p in changed if p not in byp]
check('plan_equals_result_every_change_planned: every file of hers the go-back changed is in the preview',
      bool(plan) and not unplanned, '%d changed, %d not in the preview: %s' % (len(changed), len(unplanned), unplanned[:4]))
wrong = []
for p, x in byp.items():
    want = x.get('sha256')
    if want is None or after.get(p) != want:
        wrong.append('%s: preview %s, after %s' % (os.path.basename(p), (want or '-')[:12], (after.get(p) or 'nothing')[:12]))
check('plan_equals_result_every_planned_place_holds: each planned file has the planned SHA-256 after the go-back',
      bool(plan) and not wrong, '%d planned, %d differ %s' % (len(plan), len(wrong), wrong[:3]))
nr_pre = sorted(x['path'] for x in pre.get('not_put_back') or [])
nr_real = sorted(x['path'] for x in raw.get('not_restored') or [])
check('plan_equals_result_not_put_back: what it says it cannot put back is what the go-back did not',
      bool(plan) and nr_pre == nr_real, 'preview %s / go-back %s' % ([os.path.basename(p) for p in nr_pre], [os.path.basename(p) for p in nr_real]))
kinds = {os.path.basename(x['path']): x.get('after') for x in plan}
check('plan_covers_the_cases: a1, a2 (and a3 when a copy of it was kept) planned; n1 and bob\'s file not in it',
      kinds.get('a1.txt') == 'file' and kinds.get('a2.txt') == 'file' and 'n1.txt' not in kinds and 'b1.txt' not in kinds,
      'plan %s, not put back %s' % (kinds, [os.path.basename(p) for p in nr_pre]))
check('plan_matches_origin: a1.txt and a2.txt come back with the SHA-256 of their bytes before the agent',
      after.get(A1) == hashlib.sha256(b'alice one ' * 20).hexdigest() and after.get(A2) == hashlib.sha256(b'alice two ' * 30).hexdigest(),
      'a1=%s a2=%s' % ((after.get(A1) or '-')[:12], (after.get(A2) or '-')[:12]))
try:
    w.srv.close()                                      # the socket thread is a daemon thread: it ends with this process
except Exception:
    pass
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
