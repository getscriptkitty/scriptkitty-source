#!/usr/bin/env python3
"""Windows: a clock-time go-back does not call a file it never owed NOT PUT BACK (found in testing
28 Nov on 8bf9b8b).

The gate deleted files while the service was stopped, BEFORE the clock time T (no line).  On VM 118 (real VSS) and on the
fakes, 8bf9b8b named every one "NOT PUT BACK ... so the go-back did not put it back" and ended exit 1 (the window: ok
false); main named none, exit 0.  They were already gone at T, so they were not owed.  The fix: the service writes a
start line (Keeper.up_note) that says from when to when it heard nothing (its last progress.json time before it, to its
start); a go-back to a clock time names such a file as owed only when it could have gone after T.

  before       stopped, d3's 6 files deleted, started again, then T: exit 0, each said "already gone at that time; left
               as it is", no NOT PUT BACK, "not put back: 0"; the file heard after T is put back.
  before-dry   the same as a preview: exit 0, each "already gone at that time; would be left as it is".
  window       the window's go-back and its preview, same scene: ok true, nothing in not_restored, a `left` entry of
               kind gone counting 6.
  after        T, then stopped, d4's files deleted, started again: exit 1, each NOT PUT BACK (owed, as on 8bf9b8b).
  span         stopped, d3's files deleted, T while it was stopped, started again: exit 1, each NOT PUT BACK, and the
               line says ScriptKitty cannot tell whether it went before that time or after it.
  later-copy   the before scene's start lines, but d4's file was held by a copy of ours made after T and then lost with no
               line while the service ran: owed (exit 1, NOT PUT BACK), never "already gone".
  old-diary    the before scene with no start line at all (an older build's diary): exit 1, NOT PUT BACK, as 8bf9b8b.
  start-line   Keeper.up_note: down_from is the last progress time, the line's time is not before the call.

CONTROL: 8bf9b8b's skd/win.py (SK_CN2_BASE) fails before, before-dry and window, and passes after, span, later-copy and
old-diary (the shapes it already got right), with up_note given to it by the check.
REAL: skd/win.py Keeper, Cli.mark, Cli.back_to, _plan, _loss_scope, _name_losses, _made_since, Views.back_ask on
tests/win/check-win.py's fake platform.  STAND-IN: the service stopped and started again is up_note with the progress time
before the deletes; serve itself is not run here.  Not covered: real VSS (a VM gate follows).
"""
import importlib.util, os, re, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cn2_win_nl', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
win, need, rd = nl.win, nl.need, nl.rd
BASE = os.environ.get('SK_CN2_BASE') or '8bf9b8b'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def up(mod, k, was):
    """The service started again.  On the CONTROL tree (no up_note) the same line, written by hand."""
    if hasattr(k, 'up_note'):
        return k.up_note(was)
    ln = {'t': (int(k.plat.now() * 1000) + 1) / 1000.0, 'op': 'note', 'path': '', 'size': 0, 'kept': {'how': 'none'},
          'up': True, 'text': 'the service started'}
    if was:
        ln['down_from'] = was['at']
    return k.diary.append(ln)


def stop_lose(w, files):
    """The service stops (its last progress time), files are deleted (no line), it starts again (its start line)."""
    plat, k = w['plat'], w['k']
    was = {'at': plat.now()}
    plat.clock += 2
    for f in files:
        os.remove(f)
    plat.clock += 2
    if w.get('starts', True):                   # old-diary: an older build wrote no start line at all
        up(w['mod'], k, was)
    plat.clock += 2


def folder(w, i):
    return [f for f in w['fs'] if os.path.dirname(f) == w['dirs'][i]]


def scene(mod, case, shape, starts=True):
    """nl.world (5 folders of 6 files, `sk mark`, its copy), its first start line before the copy, then shape:
    before / after / span / later-copy.  -> (w, lost files)"""
    w = nl.world(mod, case)
    w['starts'] = starts
    plat, k = w['plat'], w['k']
    w['want'] = {f: nl.body(i) for i, f in enumerate(w['fs'])}
    if starts:
        c = plat.clock
        plat.clock -= 8                         # the service started before the bookmark's copy was made
        up(mod, k, None)
        plat.clock = c
    lost = []
    if shape in ('before', 'later-copy'):
        lost = folder(w, 3)
        stop_lose(w, lost)
        plat.clock += 5
        w['T'] = plat.now()
        plat.clock += 5
    elif shape == 'after':
        plat.clock += 5
        w['T'] = plat.now()
        plat.clock += 5
        lost = folder(w, 4)
        stop_lose(w, lost)
    elif shape == 'span':
        was = {'at': plat.now()}
        plat.clock += 2
        lost = folder(w, 3)
        for f in lost:
            os.remove(f)
        plat.clock += 2
        w['T'] = plat.now()                     # while the service was stopped
        plat.clock += 2
        up(mod, k, was)
        plat.clock += 2
    # a change heard after T, put back by the go-back
    f0 = w['fs'][0]
    os.remove(f0)
    t = plat.now()
    plat.clock += 1
    k.handle([(mod.REMOVED, f0, t)])
    plat.clock += 2
    if shape == 'later-copy':
        mod.Cli(k, say=lambda *a: None).mark()  # a copy of ours after T that holds d4's file
        plat.clock += 2
        f4 = folder(w, 4)[0]
        os.remove(f4)                           # then lost with no line while the service ran
        w['gone'] = lost                        # d3's, gone before T: said already gone, as in before
        lost = [f4]
        plat.clock += 2
    return w, lost


def gone_lines(said):
    return [x for x in said if x.startswith('already gone at that time;')]


def npb(said):
    return [x for x in said if 'NOT PUT BACK' in x]


def c_before(mod, case='cn2-before', dry=False):
    w, lost = scene(mod, case, 'before')
    rc, said = nl.back(w, dry=dry)
    txt = '\n'.join(said)
    named = [f for f in lost if any(f in x for x in gone_lines(said))]
    need(rc == 0, 'before%s: exit %s: %s' % (' dry' if dry else '', rc, txt[-400:]))
    need(not npb(said) and not any('would NOT be put back' in x for x in said),
         'before: a NOT PUT BACK line: %s' % (npb(said) or [x for x in said if 'would NOT' in x])[:2])
    need(len(named) == len(lost), 'before: %d of %d said already gone: %s' % (len(named), len(lost), txt[-400:]))
    tail = 'would be left as it is' if dry else 'left as it is'
    need(all(tail in x for x in gone_lines(said)), 'before: wording: %s' % gone_lines(said)[:1])
    need(all('was not running from ' in x for x in gone_lines(said)), 'before: no time span: %s' % gone_lines(said)[:1])
    if not dry:
        need(nl.not_put_back(said) == 0, 'before: "not put back: %s"' % nl.not_put_back(said))
        need(rd(w['fs'][0]) == w['want'][w['fs'][0]], 'before: the file heard after T was not put back')
        need(all(not os.path.exists(f) for f in lost), 'before: a file gone before T was put back')


def c_window(mod, case='cn2-window'):
    w, lost = scene(mod, case, 'before')
    pv = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T'], 'dry': True})
    r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T']})
    for what, x in (('preview', pv), ('go-back', r)):
        rows = ' '.join(str(q.get('path')) for q in x.get('not_restored') or [] if isinstance(q, dict))
        need(not any(f in rows for f in lost), 'window %s: not_restored names a file gone before T: %s' % (what, rows[:200]))
        gone = [q for q in x.get('left') or [] if isinstance(q, dict) and q.get('kind') == 'gone']
        need(gone and gone[0].get('count') == len(lost) and 'already gone at that time' in gone[0].get('say', ''),
             'window %s: no left entry of kind gone for %d: %s' % (what, len(lost), str(x.get('left'))[:240]))
    need(r.get('ok') is True, 'window: ok %s: %s' % (r.get('ok'), str(r)[:300]))


def c_owed(mod, shape, case, starts=True, words=None):
    w, lost = scene(mod, case, shape, starts)
    rc, said = nl.back(w)
    named = [f for f in lost if any(f in x for x in npb(said))]
    need(rc == 1 and len(named) == len(lost), '%s: exit %s, %d of %d named NOT PUT BACK: %s'
         % (shape, rc, len(named), len(lost), '\n'.join(said)[-400:]))
    need(not any(f in x for f in lost for x in gone_lines(said)), '%s: an owed file said already gone: %s'
         % (shape, gone_lines(said)[:1]))
    if w.get('gone'):
        need(all(any(f in x for x in gone_lines(said)) for f in w['gone']) or not hasattr(w['k'], 'up_note'),
             '%s: the files gone before T are not said already gone: %s' % (shape, gone_lines(said)[:1]))
    if words:
        need(all(words in x for x in npb(said) if any(f in x for f in lost)), '%s: the line does not say %r: %s'
             % (shape, words, npb(said)[:1]))


def c_start_line(mod=win):
    plat, k, _cli, _root, _out, _vol = nl.mk('cn2-up')
    t0 = plat.now()
    plat.clock += 3
    t1 = plat.now()                             # just before the call (the fake clock moves on every now())
    n = k.up_note({'at': t0})
    ln = [x for x in k.diary.read() if x.get('n') == n]
    need(ln and ln[0].get('up') is True and ln[0].get('down_from') <= t0 and ln[0]['t'] >= t1, 'line: %s' % ln)
    n2 = k.up_note(None)
    ln2 = [x for x in k.diary.read() if x.get('n') == n2]
    need(ln2 and 'down_from' not in ln2[0], 'first start: %s' % ln2)
    sp = win.unheard_spans(k.diary.read())
    need(sp[0][0] == -win.UNHEARD_INF and sp[1] == (ln[0]['t'], ln2[0]['t']), 'spans: %s' % sp)


CASES = [('before', lambda m: c_before(m, 'cn2-ctl-before')),
         ('before-dry', lambda m: c_before(m, 'cn2-ctl-bdry', dry=True)),
         ('window', lambda m: c_window(m, 'cn2-ctl-win')),
         ('after', lambda m: c_owed(m, 'after', 'cn2-ctl-after')),
         ('span', lambda m: c_owed(m, 'span', 'cn2-ctl-span')),
         ('later-copy', lambda m: c_owed(m, 'later-copy', 'cn2-ctl-later')),
         ('old-diary', lambda m: c_owed(m, 'before', 'cn2-ctl-old', starts=False))]
FIXED = ('before', 'before-dry', 'window')


def control():
    m, src = nl.tree_at(BASE, 'win_cn2_base')
    need('def unheard_spans(' not in src, 'CONTROL: %s already has this fix' % BASE)
    res = {n: nl.fails(fn, m) for n, fn in CASES}
    for n, v in res.items():
        print('      control %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    bad = [n for n in FIXED if res[n] is None] + [n for n, v in res.items() if n not in FIXED and v is not None]
    need(not bad, 'CONTROL: %s did not fail the fixed cases or did not pass the others: %s' % (BASE, bad))


CHECKS = [('before: deleted while stopped, before T: exit 0, each "already gone at that time; left as it is", no NOT PUT '
           'BACK', lambda: c_before(win)),
          ('before-dry: the preview: exit 0, each "would be left as it is"', lambda: c_before(win, 'cn2-bdry', True)),
          ('window: the window\'s go-back and preview: ok true, not in not_restored, left kind gone counts 6',
           lambda: c_window(win)),
          ('after: deleted while stopped, after T: exit 1, each NOT PUT BACK', lambda: c_owed(win, 'after', 'cn2-after')),
          ('span: T while the service was stopped: exit 1, NOT PUT BACK, "cannot tell"',
           lambda: c_owed(win, 'span', 'cn2-span', words='cannot tell whether the file went before that time')),
          ('later-copy: a copy after T holds it: owed, never "already gone"',
           lambda: c_owed(win, 'later-copy', 'cn2-later')),
          ('old-diary: no start line at all: exit 1, NOT PUT BACK (as before)',
           lambda: c_owed(win, 'before', 'cn2-old', starts=False)),
          ('start-line: Keeper.up_note writes down_from and a time not before the call', c_start_line),
          ('CONTROL: %s fails before, before-dry and window, passes the others [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
