#!/usr/bin/env python3
"""Windows engine: the window's go-back preview is the service's dry run of that go-back, and it equals what the go-back
then does, file by file (row 13, 22 Nov).

Before this the window's confirm counted the diary's lines after the time (ui/words.py back_preview, "not a promise of what
the go-back will do: the engine has no dry run"). Now ui/server.py App.preview asks the service `back` with `dry` (only when
its status says `dry_back`), skd/win.py Views.back_ask runs the go-back's own selection and plan (Cli._plan) and writes
nothing; ui/words.py back_plan says the plan. `sk back TIME --dry-run` (Cli.back_to dry) prints the same plan.

REAL: skd/win.py (Keeper, Views, Cli, InProfile), ui/server.py, ui/engine.py (the ask files), ui/words.py.
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake: a folder for a volume, folders for shadow copies, the watcher's
events handed in by the check).
The world: Anna's docs\\a.txt and docs\\b.txt deleted (kept files), docs\\c.txt edited in place after a shadow copy, docs\\gone.txt
deleted and its kept copy removed since, new1.txt made after the time; Ben's file deleted (not hers).
Checks: preview_writes_nothing (every file of the volume has the same SHA-256 and the diary no new line), preview_is_a_plan,
cli_dry_run_names_every_place, plan_equals_result_* (every place the go-back changed is in the preview, every planned place
holds the planned SHA-256 after it, the not-put-back paths are the same).
CONTROL: the tree before the fix (the preview counts diary lines; no `dry`) fails preview_is_a_plan and the plan checks.
NOT covered: real Windows (VM 117/118 runs), a file open in another program at the go-back (the dry run cannot foresee it)."""
import hashlib, importlib.util, json, os, sys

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


plat, k, v, cli, pa, pb, folder = mk('dryrun')
docs = os.path.join(pa, 'docs')
A, B, C, G = (os.path.join(docs, n) for n in ('a.txt', 'b.txt', 'c.txt', 'gone.txt'))
NEW, BEN = os.path.join(pa, 'new1.txt'), os.path.join(pb, 'ben.txt')
for p, data in ((A, b'A0' * 50), (B, b'B0' * 70), (C, b'C0' * 30), (G, b'G0'), (BEN, b'BEN0')):
    cw.wr(p, data)
k.scan()
k.tick()                                    # a shadow copy: c.txt's old version is in it
plat.clock += 120
T0 = plat.now()
plat.clock += 60
for p in (A, B, G, BEN):
    os.remove(p)
ev(plat, k, *[(win.REMOVED, p) for p in (A, B, G, BEN)])
with open(C, 'r+b') as f:
    f.write(b'C1-agent')
ev(plat, k, (win.MODIFIED, C))
cw.wr(NEW, b'new by the agent')
ev(plat, k, (win.ADDED, NEW))
gl = [x for x in k.diary.read() if x.get('path') == G and x.get('op') == 'delete'][-1]
if isinstance(gl.get('kept'), dict) and gl['kept'].get('ref') and os.path.exists(gl['kept']['ref']):
    os.remove(gl['kept']['ref'])            # its kept copy removed since
v.pump(force=True)
vol = os.path.dirname(os.path.dirname(pa))


def snap():
    out = {}
    for root, dirs, files in os.walk(vol):
        for n in files:
            p = os.path.join(root, n)
            with open(p, 'rb') as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
    return out


def norm(p):
    return os.path.normcase(os.path.normpath(p))


before, dlen = snap(), len(k.diary.read())
app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
with Service(v):
    pv = via_engine(folder, lambda: app.preview(T0))
pre = pv.get('preview') or {}
mid = snap()
diff = sorted(p for p in set(before) | set(mid) if before.get(p) != mid.get(p))
check('preview_writes_nothing: every file of the volume holds the same SHA-256, the diary has no new line',
      not diff and len(k.diary.read()) == dlen, '%d files differ, %d new diary lines' % (len(diff), len(k.diary.read()) - dlen))
plan = pre.get('plan') if isinstance(pre.get('plan'), list) else None
check('preview_is_a_plan: the window\'s preview is the service\'s dry run (dry, plan rows with SHA-256)',
      pre.get('dry') is True and bool(plan), 'dry=%s, plan=%s; words: %s' % (
          pre.get('dry'), len(plan) if plan is not None else None, [s.get('text') for s in pre.get('sentences') or []][:2]))
plan = plan or []
# run 20 (real Windows, VM 118): the preview said "2 files were made after that time, so they were left as they are"
# before anything was done. The preview says what WILL be; the report after the go-back keeps "was/were left".
pw = [str(s.get('text')) for s in pre.get('sentences') or [] if isinstance(s, dict)]
newsay = [s for s in pw if 'new1.txt' in s]
check('preview_says_new_files_will_be_left: the preview names new1.txt as a file that will be left as it is, and no '
      'sentence of the preview says something was already done',
      bool(newsay) and all('will be left as' in s for s in newsay)
      and not any(w in s for s in pw for w in (' was left as', ' were left as', 'so it was left', 'so they were left')),
      'new-file words: %s' % newsay)
said = []
try:
    rc = win.Cli(k, say=said.append).back_to(T0, dry=True)
except TypeError as ex:
    rc = 'TypeError: %s' % ex
after_cli = snap()
txt = '\n'.join(said)
miss = [x['path'] for x in plan if x['path'] not in txt]
check('cli_dry_run_names_every_place: `sk back TIME --dry-run` (an administrator) names each planned place and writes nothing',
      bool(plan) and not miss and after_cli == mid and rc == 0, 'rc=%s, %d missing, %d files changed' % (
          rc, len(miss), sum(1 for p in set(mid) | set(after_cli) if mid.get(p) != after_cli.get(p))))
with Service(v):
    res = via_engine(folder, lambda: app.back(t=T0, raw=True))
raw = (res.get('raw') or {}).get('back') or {}      # the window's go-back: {mark, back}
after = snap()
changed = sorted(p for p in set(after_cli) | set(after) if after_cli.get(p) != after.get(p) and win.under(p, pa)
                 and '.sk' not in p)
byp = {norm(x['path']): x for x in plan}
unplanned = [p for p in changed if norm(p) not in byp]
check('plan_equals_result_every_change_planned: every file of hers the go-back changed is in the preview',
      bool(plan) and not unplanned, '%d changed, %d not in the preview: %s' % (len(changed), len(unplanned), unplanned[:4]))
wrong = []
for p, x in byp.items():
    got = next((h for q, h in after.items() if norm(q) == p), None)
    want = x.get('sha256') if x.get('after') == 'file' else None
    if got != want:
        wrong.append('%s: preview %s, after %s' % (os.path.basename(p), (want or 'nothing')[:12], (got or 'nothing')[:12]))
check('plan_equals_result_every_planned_place_holds: each planned file has the planned SHA-256 after the go-back',
      bool(plan) and not wrong, '%d planned, %d differ %s' % (len(plan), len(wrong), wrong[:3]))
nr_pre = sorted(norm(x['path']) for x in pre.get('not_put_back') or [])
nr_real = sorted(norm(x['path']) for x in raw.get('not_restored') or [])
check('plan_equals_result_not_put_back: the places it says it cannot put back are the ones the go-back did not',
      bool(plan) and nr_pre == nr_real, 'preview %s / go-back %s' % ([os.path.basename(p) for p in nr_pre], [os.path.basename(p) for p in nr_real]))
kinds = {os.path.basename(x['path']): x.get('after') for x in plan}
check('plan_covers_the_cases: a.txt, b.txt, c.txt planned as files; gone.txt not put back; new1.txt and Ben\'s file not in it',
      all(kinds.get(n) == 'file' for n in ('a.txt', 'b.txt', 'c.txt')) and 'new1.txt' not in kinds and 'ben.txt' not in kinds
      and any(p.endswith('gone.txt') for p in nr_pre), 'plan %s, not put back %s' % (kinds, [os.path.basename(p) for p in nr_pre]))
check('plan_matches_origin: c.txt and a.txt come back with the SHA-256 of their bytes before the agent',
      after.get(C) == hashlib.sha256(b'C0' * 30).hexdigest() and after.get(A) == hashlib.sha256(b'A0' * 50).hexdigest(),
      'c=%s a=%s' % ((after.get(C) or '-')[:12], (after.get(A) or '-')[:12]))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
