#!/usr/bin/env python3
"""Windows: a go-back never says less than it lost (lane name-loss-1127).

Break cases on VM 118, 11-26 (the folder-lines-gate notes, kept private), main b8326b4 under load: case 12b (5,000 files, the
service and the first go-back killed 2 s in, then a second go-back) put back 3,954, named 3, rc 1, and left 1,048 files
missing that no line named; case 3's retry left 1,506 missing, 37 of them named.  The files were in the bookmark's shadow
copy, but the service lost their changes when it was killed (or never reached them), so the diary had no line for them and
no go-back knew of them.  branch folder-lines (e07e592) took away the folder lines that were the only pointer to them, so a
go-back could then end "not put back: 0" with exit 0 over missing files.

REAL: skd/win.py Keeper (scan, handle, make_copy), Cli.mark, Cli.back_to (dry and real), _plan, _do, _name_losses, _run,
Views.back_ask (the window's go-back), on tests/win/check-win.py's fake platform (fake shadow copies are copies of the
fake volume).
STAND-IN: the service killed with changes still queued is a handle() batch that leaves those REMOVEDs out (they are never
written down); the real case's load and timing are not here.
PASS rule (the VM gate's rule): when a go-back ends, every file the bookmark held that is missing is named by a line of its
own or counted in a line "N files under <folder> could not be put back and have no line of their own"; "not put back: N"
counts every one of them; the exit is not 0 when any is missing; a file the diary says was deleted before the go-back time
is not named; a go-back that puts everything back still ends with exit 0 and no NOT PUT BACK line.
CONTROL: main before this branch fails the rule (the lost files are not named; came_back_only ends "not put back: 0" with
exit 0); branch folder-lines alone (this branch's first commit, def _folders_of) ends with exit 0 over missing files in
held_folder_lines.  SK_NAMELOSS_BASE overrides main's tree.
"""
import atexit, importlib.util, os, re, shutil, subprocess, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin_nameloss', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, need = cw.win, cw.mk, cw.wr, cw.rd, cw.need
MARK = 'def _name_losses('          # this branch; the tree before it is main (the CONTROL)
FL_MARK = 'def _folders_of('         # branch folder-lines (e07e592), cherry-picked as this branch's first commit
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def body(i):
    return b'case 12 file %d\n' % i * 40


def old_mk(m, case):
    plat, k, cli, root, out, vol = mk(case)
    Old = type('OldFake', (m.Platform,), {kk: vv for kk, vv in cw.Fake.__dict__.items() if kk not in ('__dict__', '__weakref__')})
    p2 = Old(plat.vol, plat._state, plat.shadir)
    k2 = m.Keeper(p2, m.Config(roots=k.cfg.roots, state=k.cfg.state))
    return p2, k2, root


def world(mod, case, nd=5, per=6, extra=()):
    """nd folders of per files under skb\\c12, seen by the service (in the index, kept by links), then `sk mark` (its
    shadow copy).  -> dict"""
    if mod is win:
        plat, k, _cli, root, _out, _vol = mk(case)
    else:
        plat, k, root = old_mk(mod, case)
    base = os.path.join(root, 'skb', 'c12')
    dirs = [os.path.join(base, 'd%d' % i) for i in range(nd)]
    fs = [os.path.join(dirs[i % nd], 'f%03d.bin' % i) for i in range(nd * per)] + [os.path.join(base, x) for x in extra]
    for i, f in enumerate(fs):
        wr(f, body(i))
    k.scan()
    k.tick()
    plat.clock += 5
    said = []
    mod.Cli(k, say=said.append).mark()
    marks = k.reg.marks()
    need(marks and k.reg.ours(), 'the bookmark or its shadow copy was not made: %s' % said)
    plat.clock += 5
    return {'mod': mod, 'plat': plat, 'k': k, 'root': root, 'base': base, 'dirs': dirs, 'fs': fs, 'T': marks[max(marks)]}


def wreck(w, handled):
    """rmdir /s of skb\\c12; the service writes down the REMOVEDs in `handled` only (the rest were in the queue it lost)."""
    plat, k, mod = w['plat'], w['k'], w['mod']
    shutil.rmtree(w['base'])
    t = plat.now()
    plat.clock += 2
    k.handle([(mod.REMOVED, f, t) for f in handled])
    plat.clock += 5


def back(w, dry=False, show_all=False):
    said = []
    rc = w['mod'].Cli(w['k'], say=said.append, show_all=show_all).back_to(w['T'], dry=dry)
    return rc, said


def missing(w):
    return [f for i, f in enumerate(w['fs']) if rd(f) != body(i)]


COUNT = re.compile(r'(\d+) files under (.+?) (?:could|would) not be put back and have no line of their own')


def account(said, miss):
    """-> (files named by a line of their own, {folder: count from its count line}, files neither covers)."""
    text = '\n'.join(said)
    own = [f for f in miss if re.search(re.escape(f) + r'(?![\w.])', text)]
    counts = {}
    for x in said:
        for m in COUNT.finditer(x):
            counts[m.group(2)] = counts.get(m.group(2), 0) + int(m.group(1))
    rest = [f for f in miss if f not in own]
    per = {}
    for f in rest:
        per.setdefault(os.path.dirname(f), []).append(f)
    uncovered = []
    for d, xs in per.items():
        if counts.get(d, 0) != len(xs):
            uncovered += xs
    return own, counts, uncovered


def not_put_back(said):
    m = [re.search(r'not put back: (\d+)', x) for x in said if x.startswith('put back: ')]
    m = [x for x in m if x]
    return int(m[-1].group(1)) if m else None


def rule(rc, said, miss, what):
    """The PASS rule over one go-back."""
    own, counts, uncovered = account(said, miss)
    need(not uncovered, '%s: %d of %d missing files named nowhere (e.g. %s): %s' % (
        what, len(uncovered), len(miss), uncovered[:2], [x for x in said if 'NOT PUT BACK' in x or 'put back:' in x][:4]))
    need(not miss or rc != 0, '%s: exit %s with %d files missing' % (what, rc, len(miss)))
    npb = not_put_back(said)
    need(npb is not None and npb >= len(miss), '%s: "not put back: %s" with %d missing' % (what, npb, len(miss)))
    return own, counts


def handled_some(w, every=3):
    """Some REMOVEDs written down in every folder but the last; the last folder's all lost."""
    last = w['dirs'][-1]
    return [f for i, f in enumerate(w['fs']) if i % every == 0 and os.path.dirname(f) != last]


def c_killed(mod=win, case='nameloss-killed'):
    w = world(mod, case)
    wreck(w, handled_some(w))
    rc, said = back(w)
    miss = missing(w)
    need(miss, 'nothing is missing: the case does not stand for 12b')
    rule(rc, said, miss, 'killed')
    need(not any('NOT CHECKED' in x for x in said), 'NOT CHECKED said: %s' % [x for x in said if 'NOT CHECKED' in x])


def c_came_back_only(mod=win, case='nameloss-cameback'):
    w = world(mod, case)
    wreck(w, [f for i, f in enumerate(w['fs']) if i < len(w['dirs'])])        # one file per folder written down
    rc, said = back(w)
    miss = missing(w)
    need(all(os.path.isdir(d) for d in w['dirs']), 'a folder did not come back: the case is not "only under folders that came back"')
    need(miss and all(os.path.dirname(f) in w['dirs'] for f in miss), 'nothing missing')
    rule(rc, said, miss, 'came_back_only')
    need(not any(re.search(re.escape(d) + r'(?![/\\\w.])', x) and not COUNT.search(x) for d in w['dirs'] for x in said),
         'a folder that came back is named as a place of its own: %s' % [x for x in said if 'NOT PUT BACK' in x][:3])


def c_counted():
    w = world(win, 'nameloss-counted', nd=3, per=40)
    wreck(w, [f for i, f in enumerate(w['fs']) if i < 3])
    rc, said = back(w)
    miss = missing(w)
    own, counts = rule(rc, said, miss, 'counted')
    need(len(miss) > win.Cli.LOSS_NAME_MAX and sum(counts.values()) == len(miss) and not own,
         'past %d not counted per folder: %d missing, counts %s, own %d' % (win.Cli.LOSS_NAME_MAX, len(miss), counts, len(own)))
    need(not_put_back(said) == len(miss), '"not put back: %s", %d missing' % (not_put_back(said), len(miss)))
    w2 = world(win, 'nameloss-counted-all', nd=3, per=40)
    wreck(w2, [f for i, f in enumerate(w2['fs']) if i < 3])
    rc2, said2 = back(w2, show_all=True)
    own2, counts2 = rule(rc2, said2, missing(w2), 'counted --all')
    need(len(own2) == len(missing(w2)) and not counts2, '--all does not name each: own %d counts %s' % (len(own2), counts2))


def c_clean():
    w = world(win, 'nameloss-clean')
    wreck(w, w['fs'])
    rc, said = back(w)
    need(not missing(w), 'files not back: %s' % missing(w)[:3])
    need(rc == 0 and not any('NOT PUT BACK' in x or 'NOT CHECKED' in x for x in said) and not_put_back(said) == 0,
         'a clean go-back: exit %s: %s' % (rc, said[:6]))


def c_deleted_before_time():
    w = world(win, 'nameloss-before')
    gone = w['fs'][1]
    os.remove(gone)
    w['k'].handle([(win.REMOVED, gone, w['plat'].now())])
    w['plat'].clock += 5
    w['T'] = w['plat'].now()                 # a time after that delete: the go-back leaves it deleted
    w['plat'].clock += 5
    wreck(w, [f for f in w['fs'] if f != gone])
    rc, said = back(w)
    need(rd(gone) is None, 'the file deleted before that time came back')
    need(rc == 0 and not any(gone in x for x in said), 'named a file deleted before that time: exit %s: %s' % (
        rc, [x for x in said if gone in x or 'NOT PUT' in x][:3]))
    need(not [f for f in missing(w) if f != gone], 'files not back: %s' % missing(w)[:3])


def c_dry_run():
    w = world(win, 'nameloss-dry')
    wreck(w, handled_some(w))
    before = missing(w)
    rc, said = back(w, dry=True)
    own, counts, uncovered = account(said, [f for f in before if f not in w['fs'][::3]])
    need(not uncovered, 'the preview does not name %d files it would not put back: %s' % (len(uncovered), uncovered[:2]))
    need(any(x.startswith('would NOT be put back: ') for x in said), 'no "would NOT be put back" line: %s' % said[:5])
    need(missing(w) == before, 'the preview wrote something')


def c_window():
    for nd, per, case in ((5, 6, 'nameloss-win-few'), (3, 40, 'nameloss-win-many')):
        w = world(win, case, nd=nd, per=per)
        handled = handled_some(w) if per == 6 else [f for i, f in enumerate(w['fs']) if i < 3]
        wreck(w, handled)
        lost = [f for f in missing(w) if f not in handled]
        dry = win.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T'], 'dry': True})
        dn = [x for x in dry.get('not_restored') or [] if isinstance(x, dict)]
        down = [f for f in lost if any(x.get('path') == f for x in dn)]
        need(len(down) + sum(int(x.get('count') or 0) for x in dn) == len(lost),
             '%s: the window preview names or counts %d of the %d it cannot put back: %s' % (
                 case, len(down) + sum(int(x.get('count') or 0) for x in dn), len(lost), dn[:2]))
        r = win.Views(w['k']).back_ask(w['root'], {'cmd': 'back', 't': w['T']})
        miss = missing(w)
        nr = [x for x in r.get('not_restored') or [] if isinstance(x, dict)]
        own = [f for f in miss if any(x.get('path') == f for x in nr)]
        counted = sum(int(x.get('count') or 0) for x in nr)
        need(miss and r.get('ok') is False and len(own) + counted == len(miss),
             '%s: %d missing, %d named, %d counted, ok %s: %s' % (case, len(miss), len(own), counted, r.get('ok'), nr[:2]))


def held_world(mod, case, lost=True):
    """Case 3's shape with lost changes: 4 folders of files the service saw; with `lost`, 2 more files in each that it
    never heard of (their ADDEDs lost with the killed service's queue: in no index, in no line); the bookmark's shadow
    copy holds all of them; rmdir; then the loop reaches the folders' own ADDEDs only after the wreck (their unseen lines:
    the false folder lines e07e592 drops) and every REMOVED it was told of."""
    if mod is win:
        plat, k, _cli, root, _out, _vol = mk(case)
    else:
        plat, k, root = old_mk(mod, case)
    base = os.path.join(root, 'skb', 'c3')
    dirs = [os.path.join(base, 'd%d' % i) for i in range(4)]
    seen = [os.path.join(dirs[i % 4], 'f%03d.bin' % i) for i in range(8)]
    more = [os.path.join(dirs[i % 4], 'f%03d.bin' % i) for i in range(8, 16)] if lost else []
    fs = seen + more
    t_add = plat.now()
    for i, f in enumerate(seen):
        wr(f, body(i))
    k.scan()
    k.tick()
    for i, f in enumerate(more):
        wr(f, body(8 + i))
    plat.clock += 5
    said = []
    mod.Cli(k, say=said.append).mark()
    marks = k.reg.marks()
    need(marks and k.reg.ours(), 'no bookmark copy: %s' % said)
    plat.clock += 5
    shutil.rmtree(base)
    t_del = plat.now()
    plat.clock += 30
    evs = [(mod.ADDED, base, t_add)] + [(mod.ADDED, d, t_add) for d in dirs]
    evs += [(mod.REMOVED, f, t_del) for f in seen]
    evs += [(mod.REMOVED, d, t_del) for d in dirs] + [(mod.REMOVED, base, t_del)]
    k.handle(evs)
    plat.clock += 5
    return {'mod': mod, 'plat': plat, 'k': k, 'root': root, 'base': base, 'dirs': dirs, 'fs': fs, 'T': marks[max(marks)]}


def c_held_folder_lines(mod=win, case='nameloss-held'):
    w = held_world(mod, case)
    rc, said = back(w)
    miss = missing(w)
    need(miss, 'nothing missing')
    rule(rc, said, miss, 'held_folder_lines')
    need(not any(re.search(re.escape(d) + r'(?![/\\\w.])', x) and not COUNT.search(x) for d in w['dirs'] for x in said),
         'a folder that came back is named: %s' % [x for x in said if 'NOT PUT BACK' in x][:3])
    w2 = held_world(mod, case + '-whole', lost=False)
    rc2, said2 = back(w2)
    need(not missing(w2) and rc2 == 0 and not any('NOT PUT BACK' in x for x in said2),
         'everything back yet: exit %s: %s' % (rc2, [x for x in said2 if 'NOT PUT BACK' in x][:3]))


def tree_at(rev, name):
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % rev], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read %s:skd/win.py: %s' % (rev, t.stderr[:200]))
    d = tempfile.mkdtemp(prefix='sk-nameloss-ctl-')
    atexit.register(shutil.rmtree, d, True)     # gate name-every-loss-5 (11-27): one was left in /tmp per run
    p = os.path.join(d, name + '.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m, t.stdout


def intro(mark):
    t = subprocess.run(['git', '-C', ROOT, 'log', '--format=%H', '--reverse', '-S', mark, '--', 'skd/win.py'],
                       capture_output=True, text=True, timeout=60)
    ids = t.stdout.split()
    need(t.returncode == 0 and ids, 'CONTROL could not find %r in the history: %s' % (mark, t.stderr[:200]))
    return ids[0]


def fails(fn, *a):
    try:
        fn(*a)
    except AssertionError as e:
        return str(e)
    return None


def c_control_main():
    base = os.environ.get('SK_NAMELOSS_BASE') or intro(FL_MARK) + '~1'      # main before this branch's first commit
    m, src = tree_at(base, 'win_main_nameloss')
    need(MARK not in src and FL_MARK not in src, 'CONTROL: %s already has this branch' % base)
    why = [fails(c_killed, m, 'nameloss-ctl-killed'), fails(c_came_back_only, m, 'nameloss-ctl-cameback')]
    need(all(why), 'CONTROL: main before this branch passed a case, so the check does not show the bug: %s' % why)
    w = world(m, 'nameloss-ctl-cameback2')
    wreck(w, [f for i, f in enumerate(w['fs']) if i < len(w['dirs'])])
    rc, said = back(w)
    need(rc == 0 and not_put_back(said) == 0 and missing(w),
         'CONTROL: main did not end "not put back: 0" with exit 0 over missing files: exit %s: %s' % (rc, said[:3]))
    sha = subprocess.run(['git', '-C', ROOT, 'rev-parse', '--short=12', base], capture_output=True, text=True).stdout.strip()
    print('      control main %s (%s): killed: %s' % (sha or base, base, why[0][:150]), flush=True)


def c_control_folder_lines():
    rev = intro(FL_MARK)
    m, src = tree_at(rev, 'win_fl_nameloss')
    need(FL_MARK in src and MARK not in src, 'CONTROL: %s is not branch folder-lines alone' % rev[:12])
    w = held_world(m, 'nameloss-ctl-fl')
    rc, said = back(w)
    miss = missing(w)
    need(miss and rc == 0 and not_put_back(said) == 0,
         'CONTROL: branch folder-lines alone did not end exit 0 "not put back: 0" over %d missing: exit %s: %s' % (
             len(miss), rc, [x for x in said if 'put back' in x][:3]))
    print('      control branch folder-lines %s: exit 0, "not put back: 0", %d missing' % (rev[:12], len(miss)), flush=True)


def c_lost_subfolders():
    """The go-back handles one file of skb\\c12 (its line was written down), and c12 is still there; two folders in it
    went with rmdir /s while the queue was lost, so nothing under them has a line: they are read from the shadow copy
    in full, and every file named."""
    w = world(win, 'nameloss-subfolders', nd=2, per=6, extra=('top.bin',))
    top = w['fs'][-1]
    plat, k = w['plat'], w['k']
    os.unlink(top)
    for d in w['dirs']:
        shutil.rmtree(d)
    t = plat.now()
    plat.clock += 2
    k.handle([(win.REMOVED, top, t)])
    plat.clock += 5
    rc, said = back(w)
    miss = missing(w)
    need(os.path.isdir(w['base']) and len(miss) == 12, 'the case: c12 there, 12 missing: %d' % len(miss))
    rule(rc, said, miss, 'lost_subfolders')


CHECKS = [('killed: files whose changes the killed service lost are named, exit 1 (12b)', c_killed),
          ('came_back_only: the only missing files are under folders that came back: named, exit 1', c_came_back_only),
          ('counted: past LOSS_NAME_MAX counted per folder, "not put back" counts files; --all names each', c_counted),
          ('clean: everything back: exit 0, no NOT PUT BACK, no NOT CHECKED', c_clean),
          ('deleted_before_time: a file deleted (with its line) before the go-back time is not named', c_deleted_before_time),
          ('dry_run: the preview names them too and writes nothing', c_dry_run),
          ('window: Views.back_ask names or counts every one, ok false; its preview too', c_window),
          ('lost_subfolders: folders gone whole under a folder still there, with no line in them: named', c_lost_subfolders),
          ('held_folder_lines: false folder lines stay out, the lost files are named; all back: exit 0', c_held_folder_lines),
          ('CONTROL: main before this branch leaves them unnamed, and ends exit 0 "not put back: 0" [control fails]',
           c_control_main),
          ('CONTROL: branch folder-lines alone ends exit 0 "not put back: 0" over missing files [control fails]',
           c_control_folder_lines)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
