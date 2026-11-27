#!/usr/bin/env python3
"""Windows: a go-back never ends exit 0, or "not put back: N" with nothing else said, while files it should have put back
are missing (lane nl2-1127; the gate on branch name-every-loss, the name-every-loss-gate notes, kept private, R1-R4).

Cases (the gate's fake cases A, A2, B, C, D, E, F, kept as branch checks):
  A   Windows deleted the bookmark's shadow copy (diff area full) and the registry still lists it (R1): the go-back must
      not take "not found" for "folder made after the copy": NOT CHECKED, exit not 0.
  A2  no shadow copy of ours at or before the time at all (R2): NOT CHECKED, exit not 0 (on main it was said for a folder
      gone whole only, and exit 0).
  B   a folder inside the scope that the copy cannot read (R3): NOT CHECKED naming it, exit not 0; every other missing
      file named.
  C   a folder still there whose files were all lost with no line, beside one with a line (R4): named.
  D   every line lost (rmdir /s with the whole queue lost) (R4): every file named; from the window too.
  E/F a folder deleted or renamed on purpose before the go-back time is never named as lost (false-loss probes); and
      the same with the bookmark taken later than its copy (a window bookmark has no copy of its own), where the look
      reads every root whole from an older copy.
Also: the 500,000-name budget on the whole-tree look (set small here) ends NOT CHECKED, exit not 0; a second watched
disk is read by an administrator's go-back and said NOT CHECKED (not read) by the window's.

PASS rule for A, A2, B (files that cannot be looked for cannot be named): exit not 0, a NOT CHECKED line that names the
place, and the count line says not every place was checked.  For C, D: tests/win/check-win-name-every-loss.py's rule
(every missing file named or counted, exit not 0, "not put back" >= missing).
REAL: skd/win.py Keeper, Cli.mark, Cli.back_to, _plan, _do, _loss_scope, _name_losses, _run, Views.back_ask, on
tests/win/check-win.py's fake platform.  SUBSTITUTED: a shadow copy is a copy of the fake volume; Windows deleting it is
the fake's windows_clear (rmtree of its folder, so its read raises FileNotFoundError: the real error class of a deleted
HarddiskVolumeShadowCopyN is not measured here, and the fix treats every error there alike); an unreadable folder is
shadow_list raising PermissionError.
CONTROL: the same cases on main e8023f2 (SK_NAMELOSS2_BASE overrides): A, A2, B, C, D must fail there.  E and F pass on
main too (they are guards against naming too much); their own control is this tree with Cli._gone_by switched off,
where they must fail.
"""
import importlib.util, os, re, shutil, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('nl_win_1', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
win, need, wr = nl.win, nl.need, nl.wr
BASE = os.environ.get('SK_NAMELOSS2_BASE') or 'e8023f2'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def count_line(said):
    return [x for x in said if x.startswith('put back: ')][-1:] or ['']


def not_checked(rc, said, what, words, place):
    """The rule for a look that could not be done: exit not 0, NOT CHECKED naming the place, said in the count line."""
    notes = [x for x in said if x.startswith('NOT CHECKED') and words in x and place in x]
    need(rc not in (0, None), '%s: exit %s' % (what, rc))
    need(notes, '%s: no NOT CHECKED line with %r naming %s: %s' % (what, words, place,
                                                                 [x[:160] for x in said if 'NOT CHECKED' in x][:3]))
    need('not every place was checked' in count_line(said)[0], '%s: the count line does not say not every place was '
                                                              'checked: %s' % (what, count_line(said)[0][:160]))


# ---- the cases; each takes the module under test (this tree's skd/win.py, or main's for the CONTROL)
def a_evicted_stale(mod, case='nl2-evict-stale'):
    w = nl.world(mod, case)
    sid = w['k'].reg.ours()[-1]['id']
    nl.wreck(w, nl.handled_some(w))
    w['plat'].windows_clear(sid)
    need(w['k'].reg.ours() and w['k'].reg.ours()[-1]['id'] == sid, 'the case: the registry still lists the copy')
    rc, said = nl.back(w)
    need(nl.missing(w), 'the case: nothing missing')
    not_checked(rc, said, 'A', 'could not be read', w['plat'].vol)


def a2_no_copy(mod, case='nl2-nocopy'):
    w = nl.world(mod, case)
    nl.wreck(w, nl.handled_some(w))
    for i in list(w['plat'].live):
        w['plat'].windows_clear(i)
    w['k'].reg.update(lambda cur: [])          # the registry after the service looked: no copy of ours left
    need(not w['k'].reg.ours(), 'the case: a copy is still listed')
    rc, said = nl.back(w)
    need(nl.missing(w), 'the case: nothing missing')
    not_checked(rc, said, 'A2', 'no shadow copy of ours', w['plat'].vol)


def b_unreadable_sub(mod, case='nl2-unread'):
    w = nl.world(mod, case)
    nl.wreck(w, nl.handled_some(w))
    bad = w['dirs'][-1]
    plat = w['plat']
    orig = plat.shadow_list

    def sl(folder):
        if os.path.basename(folder.rstrip(os.sep)) == os.path.basename(bad):
            raise PermissionError(13, 'Access is denied', folder)
        return orig(folder)
    plat.shadow_list = sl
    rc, said = nl.back(w)
    miss = nl.missing(w)
    not_checked(rc, said, 'B', 'could not be read', bad)
    rest = [f for f in miss if os.path.dirname(f) != bad]
    need(rest, 'the case: nothing missing outside %s' % bad)
    own, counts, unc = nl.account(said, rest)
    need(not unc, 'B: %d missing files outside the unreadable folder named nowhere: %s' % (len(unc), unc[:2]))


def c_sibling(mod, case='nl2-sibling'):
    w = nl.world(mod, case, nd=2, per=6)
    plat, k = w['plat'], w['k']
    d0, d1 = w['dirs']
    f0 = [f for f in w['fs'] if os.path.dirname(f) == d0][0]
    for f in w['fs']:
        if os.path.dirname(f) == d1:
            os.remove(f)                        # rm d1\* while the queue was lost: no line in d1, d1 still there
    os.remove(f0)
    t = plat.now()
    plat.clock += 2
    k.handle([(mod.REMOVED, f0, t)])
    plat.clock += 5
    rc, said = nl.back(w)
    miss = nl.missing(w)
    need(os.path.isdir(d1) and len(miss) == 6, 'the case: d1 there, 6 missing: %d' % len(miss))
    nl.rule(rc, said, miss, 'C')


def d_no_line(mod, case='nl2-noline'):
    w = nl.world(mod, case)
    nl.wreck(w, [])
    rc, said = nl.back(w)
    miss = nl.missing(w)
    need(len(miss) == len(w['fs']), 'the case: every file missing')
    nl.rule(rc, said, miss, 'D')


def d_window(mod, case='nl2-noline-win'):
    w = nl.world(mod, case)
    nl.wreck(w, [])
    m = max(w['k'].reg.marks())
    dry = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 'mark': m, 'dry': True})
    dn = [x for x in dry.get('not_restored') or [] if isinstance(x, dict)]
    lost = nl.missing(w)
    got = sum(1 for f in lost if any(x.get('path') == f for x in dn)) + sum(int(x.get('count') or 0) for x in dn)
    need(got == len(lost), 'D window preview: names or counts %d of %d: %s' % (got, len(lost), str(dry)[:200]))
    r = mod.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 'mark': m})
    miss = nl.missing(w)
    nr = [x for x in r.get('not_restored') or [] if isinstance(x, dict)]
    own = [f for f in miss if any(x.get('path') == f for x in nr)]
    counted = sum(int(x.get('count') or 0) for x in nr)
    need(miss and r.get('ok') is False and len(own) + counted == len(miss),
         'D window: %d missing, %d named, %d counted, ok %s: %s' % (len(miss), len(own), counted, r.get('ok'), str(r)[:200]))


def at_bookmark(k, plat):
    """A bookmark with no copy of its own (the window's Views.mark): -> its time."""
    m = k.reg.add_mark(plat.now())
    return k.reg.marks()[m]


def _false(said, paths, folder):
    txt = '\n'.join(said)
    return [f for f in paths if f in txt] + [x for x in said if folder in x and 'files under' in x]


def e_deleted_before(mod, case='nl2-delbefore', bookmark=False):
    """A folder deleted on purpose (its files indexed, lines written) after the copy and before the go-back's time;
    then the rest wrecked with some lines lost.  bookmark: the time is a bookmark taken after that delete with no copy
    of its own (the window's), so the look reads every root whole from the older copy."""
    w = nl.world(mod, case)
    plat, k = w['plat'], w['k']
    d4 = w['dirs'][-1]
    gone = [f for f in w['fs'] if os.path.dirname(f) == d4]
    shutil.rmtree(d4)
    t = plat.now()
    plat.clock += 1
    k.handle([(mod.REMOVED, d4, t)])
    plat.clock += 5
    w['T'] = at_bookmark(k, plat) if bookmark else plat.now()
    plat.clock += 5
    rest = [f for f in w['fs'] if f not in gone]
    shutil.rmtree(w['base'])
    t = plat.now()
    plat.clock += 2
    k.handle([(mod.REMOVED, f, t) for i, f in enumerate(rest) if i % 3 == 0])
    plat.clock += 5
    rc, said = nl.back(w)
    false = _false(said, gone, d4)
    need(not false, 'E%s: named a folder deleted on purpose before that time: %s' % ('-bookmark' if bookmark else '', false[:2]))
    miss = [f for f in nl.missing(w) if f not in gone]
    nl.rule(rc, said, miss, 'E')


def f_renamed_before(mod, case='nl2-renbefore', bookmark=False):
    w = nl.world(mod, case)
    plat, k = w['plat'], w['k']
    d4 = w['dirs'][-1]
    nd = d4 + 'x'
    moved = [f for f in w['fs'] if os.path.dirname(f) == d4]
    os.rename(d4, nd)
    t = plat.now()
    plat.clock += 1
    k.handle([(mod.RENAMED_OLD, d4, t), (mod.RENAMED_NEW, nd, t)])
    plat.clock += 5
    w['T'] = at_bookmark(k, plat) if bookmark else plat.now()
    plat.clock += 5
    rest = [f for f in w['fs'] if f not in moved]
    for d in w['dirs'][:-1]:
        shutil.rmtree(d)
    t = plat.now()
    plat.clock += 2
    k.handle([(mod.REMOVED, f, t) for i, f in enumerate(rest) if i % 3 == 0])
    plat.clock += 5
    rc, said = nl.back(w)
    false = _false(said, moved, d4 + ' ')
    need(not false, 'F%s: named a folder renamed on purpose before that time: %s' % ('-bookmark' if bookmark else '', false[:2]))
    need(all(os.path.exists(os.path.join(nd, os.path.basename(f))) for f in moved), 'F: the renamed folder was touched')
    miss = [f for f in nl.missing(w) if f not in moved]
    nl.rule(rc, said, miss, 'F')


def budget():
    w = nl.world(win, 'nl2-budget')
    nl.wreck(w, [])
    old = win.Cli.LOSS_WALK_MAX
    win.Cli.LOSS_WALK_MAX = 5
    try:
        rc, said = nl.back(w)
    finally:
        win.Cli.LOSS_WALK_MAX = old
    not_checked(rc, said, 'budget', 'past 5 names', w['root'])


def other_disk():
    """A second watched disk (another root, as D:\\ watched whole): an administrator's go-back to the bookmark reads it
    and names what was lost there with no line; the window's go-back reads it too but names nothing there that no line
    says is this person's (other people's files), and says NOT CHECKED for it, ok false (since name-every-loss-3: only
    when something there is missing; tests/win/check-win-name-every-loss-3.py D1)."""
    plat, k, _cli, root, _out, vol = nl.mk('nl2-otherdisk')
    other = os.path.join(vol, 'Data')
    os.makedirs(other)
    k.cfg.roots.append(other)
    mine = [os.path.join(root, 'skb', 'p', 'f%d.bin' % i) for i in range(4)]
    theirs = [os.path.join(other, 'games', 'g%d.bin' % i) for i in range(5)]
    for i, f in enumerate(mine + theirs):
        wr(f, nl.body(i))
    k.scan()
    k.tick()
    plat.clock += 5
    said = []
    win.Cli(k, say=said.append).mark()
    m = max(k.reg.marks())
    plat.clock += 5
    os.remove(mine[0])
    shutil.rmtree(os.path.join(other, 'games'))        # all lost with the queue: no line
    t = plat.now()
    plat.clock += 2
    k.handle([(win.REMOVED, mine[0], t)])
    plat.clock += 5
    r = win.Views(k).back_ask(root, {'cmd': 'back', 'mark': m})
    steps = [x for x in r.get('steps') or [] if 'NOT CHECKED' in x and other in x]
    nr = ' '.join(str(x.get('path')) for x in r.get('not_restored') or [] if isinstance(x, dict))
    need(r.get('ok') is False and steps, 'window: ok %s, no NOT CHECKED step for %s: %s' % (r.get('ok'), other, r.get('steps')))
    need(not any(f in nr for f in theirs), 'window: named files on the other disk: %s' % nr[:200])
    w = {'mod': win, 'k': k, 'T': k.reg.marks()[m], 'fs': mine + theirs}
    rc, said = nl.back(w)
    miss = [f for f in theirs if not os.path.exists(f)]
    need(len(miss) == len(theirs), 'the case: the other disk files are missing: %d' % len(miss))
    nl.rule(rc, said, miss, 'other_disk admin')


def no_gone_by(fn, case):
    """E/F's own control: this tree with Cli._gone_by switched off must name the folder (so E/F can fail).  F's time
    go-back never reads the renamed folder at all (its parent is no scope), so F's control is F-bookmark, whose
    whole-tree look reads it."""
    old = win.Cli._gone_by
    win.Cli._gone_by = lambda self, t0, t1: set()
    try:
        fn(win, case)
    except AssertionError as e:
        return str(e)
    finally:
        win.Cli._gone_by = old
    return None


def control():
    m, src = nl.tree_at(BASE, 'win_main_nl2')
    need('def _name_losses(' in src and "'roots': []" not in src,
         'CONTROL: %s is not main before this branch (no loss look, or this branch already)' % BASE)
    res = {}
    for name, fn in (('A', a_evicted_stale), ('A2', a2_no_copy), ('B', b_unreadable_sub), ('C', c_sibling),
                     ('D', d_no_line), ('D-window', d_window)):
        try:
            fn(m, 'nl2-ctl-' + name.lower())
            res[name] = None
        except AssertionError as e:
            res[name] = str(e)
    passed = [n for n, v in res.items() if v is None]
    for n, v in res.items():
        print('      control main %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    need(not passed, 'CONTROL: main %s passed %s, so these checks do not show the bug there' % (BASE, passed))
    fe = no_gone_by(e_deleted_before, 'nl2-ctl-e')
    ff = no_gone_by(lambda mod, case: f_renamed_before(mod, case, True), 'nl2-ctl-f')
    print('      control E/F with _gone_by off: E %s; F %s' % ((fe or 'PASSED')[:120], (ff or 'PASSED')[:120]), flush=True)
    need(fe and 'named a folder' in fe and ff and 'named a folder' in ff,
         'CONTROL: E/F did not catch the false lines with _gone_by off: %s / %s' % (fe, ff))


CHECKS = [('A: the bookmark\'s copy deleted by Windows, still listed: NOT CHECKED, exit 1', lambda: a_evicted_stale(win)),
          ('A2: no copy of ours at or before that time: NOT CHECKED, exit 1', lambda: a2_no_copy(win)),
          ('B: a folder in the copy that cannot be read: NOT CHECKED names it, exit 1; the rest named', lambda: b_unreadable_sub(win)),
          ('C: a folder still there, its files lost with no line: named', lambda: c_sibling(win)),
          ('D: every line lost: every file named', lambda: d_no_line(win)),
          ('D-window: the same from the window and its preview: named or counted, ok false', lambda: d_window(win)),
          ('E: a folder deleted on purpose before that time is not named', lambda: e_deleted_before(win)),
          ('F: a folder renamed on purpose before that time is not named', lambda: f_renamed_before(win)),
          ('E-bookmark: the same, bookmark later than its copy (whole-tree look)',
           lambda: e_deleted_before(win, 'nl2-delbefore-bm', True)),
          ('F-bookmark: the same for a rename', lambda: f_renamed_before(win, 'nl2-renbefore-bm', True)),
          ('budget: the whole-tree look past its name budget: NOT CHECKED, exit 1', budget),
          ('other_disk: admin go-back names what a second disk lost; the window says NOT CHECKED for it', other_disk),
          ('CONTROL: main %s fails A, A2, B, C, D, D-window; E/F fail with _gone_by off [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
