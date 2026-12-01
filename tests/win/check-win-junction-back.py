#!/usr/bin/env python3
"""Windows: a go-back names a junction it does not put back, and a folder that is a junction now (limits.html line 88).

Before this: a junction (or link) the bookmark's shadow copy held and that was deleted since was neither put back nor
named, and the go-back ended exit 0; a folder swapped for a junction whose target held files of the same names hid the
lost files (they were looked for through the junction and found there), so nothing was named and the go-back ended
exit 0 with them missing.  Now a go-back (and its preview) names a junction or link that is gone (ScriptKitty does not
make one), and names a folder that is a junction or link now with the count of the files the copy holds in it that no
line names, never looking through it.

Rows:
  j1  a junction in the copy, deleted after the bookmark: named, exit not 0; the preview names it too.
  j2  a folder swapped for a junction to files of the same names, with no lines: the folder named with its count,
      exit not 0, "not put back" counts every missing file (tests/win/check-win-name-every-loss.py's rule).
  j3  the same with an empty target: the same rule.
  j4  the same with every file's delete written down: each file named by its own line, the folder named too.
  g1  guard: a junction still there, and one made after the bookmark: nothing named, exit 0.
  u1  Platform.is_link: a symlink yes, a folder and a file no; shadow_list lists a symlink as 'link', never entered.
REAL: skd/win.py Keeper, Cli.mark, Cli.back_to (dry and real), _name_losses, Platform.is_link, Platform.shadow_list,
on tests/win/check-win.py's fake platform.
SUBSTITUTED: a junction is a POSIX symlink to a folder (as in check-win.py's junction rows); the fake's shadow copy is
made with the links kept (copytree symlinks=True), as a Windows shadow copy holds a junction as a reparse point.  The
name-surrogate reparse tag read on Windows (st_reparse_tag) is not measured here.
CONTROL: main (SK_JUNCTION_BASE, default c104351) fails j1 and j2.
Hard-linked names coming back as two files (the rest of line 88) is not changed here.
"""
import importlib.util, os, shutil, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('nl_junction', os.path.join(HERE, 'check-win-name-every-loss.py'))
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)
cw, win, need, wr = nl.cw, nl.win, nl.need, nl.wr
BASE = os.environ.get('SK_JUNCTION_BASE') or 'c104351'
ok_n, fail_n = [0], [0]


def keep_links(self, vol):
    """The fake's create_shadow with links kept in the copy (a Windows shadow copy holds a junction as one)."""
    if len(self.live) >= self.max_total:
        return None, 'Windows keeps 64 copies per volume and all 64 are used'
    self.seq += 1
    sid = '{FAKE-%04d}' % self.seq
    dev = os.path.join(self.shadir, 'copy%04d' % self.seq)
    shutil.copytree(self.vol, dev, symlinks=True, ignore=shutil.ignore_patterns('.scriptkitty'))
    self.live[sid] = dev
    return {'id': sid, 'device': dev}, ''


cw.Fake.create_shadow = keep_links


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def remark(w):
    """A new bookmark (its shadow copy) after the junctions were made."""
    plat, k, mod = w['plat'], w['k'], w['mod']
    plat.clock += 5
    mod.Cli(k, say=[].append).mark()
    m = k.reg.marks()
    w['T'] = m[max(m)]
    plat.clock += 5


def j1_deleted(mod=win, case='jb-j1'):
    w = nl.world(mod, case, nd=2, per=2)
    plat, k = w['plat'], w['k']
    tgt = os.path.join(plat.vol, 'Data', 'proj')
    wr(os.path.join(tgt, 'x.txt'), b'x')
    jx = os.path.join(w['base'], 'jx')
    os.symlink(tgt, jx)
    k.handle([(mod.ADDED, jx, plat.now())])
    remark(w)
    os.remove(jx)
    k.handle([(mod.REMOVED, jx, plat.now())])
    plat.clock += 5
    rc, said = nl.back(w, dry=True)
    need(any(jx in x and 'junction' in x for x in said), 'j1 preview: the deleted junction is not named: %s' % said[-3:])
    rc, said = nl.back(w)
    named = [x for x in said if 'NOT PUT BACK' in x and jx in x and 'junction' in x]
    need(named and rc not in (0, None), 'j1: exit %s, the deleted junction named: %s: %s' % (rc, named, said[-3:]))
    need(not os.path.lexists(jx), 'j1: a junction was made')
    need(os.path.exists(os.path.join(tgt, 'x.txt')), 'j1: the junction\'s target was touched')


def swap(mod, case, same=True, lines=False):
    w = nl.world(mod, case, nd=2, per=3)
    plat, k = w['plat'], w['k']
    d0 = w['dirs'][0]
    tgt = os.path.join(plat.vol, 'Data', 'other')
    os.makedirs(tgt)
    if same:
        for f in w['fs']:
            if os.path.dirname(f) == d0:
                wr(os.path.join(tgt, os.path.basename(f)), b'not these')
    mine = [f for f in w['fs'] if os.path.dirname(f) == d0]
    theirs = {x: open(os.path.join(tgt, x), 'rb').read() for x in os.listdir(tgt)}
    shutil.rmtree(d0)
    os.symlink(tgt, d0)
    if lines:
        t = plat.now()
        plat.clock += 2
        k.handle([(mod.REMOVED, f, t) for f in mine])
    plat.clock += 5
    rc, said = nl.back(w)
    miss = nl.missing(w)
    need(sorted(miss) == sorted(mine), 'the case: missing %s' % miss)
    need({x: open(os.path.join(tgt, x), 'rb').read() for x in os.listdir(tgt)} == theirs,
         'the junction\'s target was changed')
    need(any(d0 in x and 'junction or link now' in x for x in said if 'NOT PUT BACK' in x),
         'the folder that is a junction now is not named: %s' % [x[:160] for x in said if 'NOT PUT BACK' in x][:4])
    nl.rule(rc, said, miss, case)
    return rc, said


def g1_kept(mod=win, case='jb-g1'):
    w = nl.world(mod, case, nd=2, per=2)
    plat, k = w['plat'], w['k']
    tgt = os.path.join(plat.vol, 'Data', 'keep')
    wr(os.path.join(tgt, 'k.txt'), b'k')
    j_old = os.path.join(w['base'], 'jold')
    os.symlink(tgt, j_old)
    k.handle([(mod.ADDED, j_old, plat.now())])
    remark(w)
    j_new = os.path.join(w['base'], 'jnew')
    os.symlink(tgt, j_new)
    k.handle([(mod.ADDED, j_new, plat.now())])
    plat.clock += 5
    rc, said = nl.back(w)
    need(rc == 0 and not any('NOT PUT BACK' in x for x in said),
         'g1: exit %s: %s' % (rc, [x[:160] for x in said if 'NOT PUT BACK' in x][:3]))
    need(os.path.islink(j_old) and os.path.islink(j_new), 'g1: a junction was touched')


def u1_unit():
    plat, _k, _cli, root, _out, vol = cw.mk('jb-u1')
    d, f, j = os.path.join(root, 'd'), os.path.join(root, 'f.txt'), os.path.join(root, 'j')
    os.makedirs(d)
    wr(f, b'f')
    wr(os.path.join(d, 'in.txt'), b'i')
    os.symlink(d, j)
    need(plat.is_link(j) and not plat.is_link(d) and not plat.is_link(f) and not plat.is_link(j + 'x'),
         'is_link: %s %s %s' % (plat.is_link(j), plat.is_link(d), plat.is_link(f)))
    got = sorted(win.Platform.shadow_list(root))
    need(got == [('d', 'dir'), ('f.txt', 'file'), ('j', 'link')], 'shadow_list: %s' % got)


def control():
    m, _src = nl.tree_at(BASE, 'win_main_junction')
    res = {}
    for name, fn in (('j1', lambda: j1_deleted(m, 'jb-ctl-j1')), ('j2', lambda: swap(m, 'jb-ctl-j2'))):
        try:
            fn()
            res[name] = None
        except AssertionError as e:
            res[name] = str(e)
    for n, v in res.items():
        print('      control main %s %s: %s' % (BASE, n, (v or 'PASSED')[:170]), flush=True)
    passed = [n for n, v in res.items() if v is None]
    need(not passed, 'CONTROL: main %s passed %s, so these rows do not show the bug there' % (BASE, passed))


CHECKS = [('j1: a deleted junction is named (and in the preview), exit 1', j1_deleted),
          ('j2: a folder swapped for a junction to files of the same names: named with its count, exit 1',
           lambda: swap(win, 'jb-j2')),
          ('j3: the same with an empty target', lambda: swap(win, 'jb-j3', same=False)),
          ('j4: the same with every delete written down: each file and the folder named', lambda: swap(win, 'jb-j4', lines=True)),
          ('g1: a junction still there, and one made after the bookmark: nothing named, exit 0', g1_kept),
          ('u1: is_link and shadow_list', u1_unit),
          ('CONTROL: main %s fails j1 and j2 [control fails]' % BASE, control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
