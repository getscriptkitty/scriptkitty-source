#!/usr/bin/env python3
"""Windows service: a go-back never names a folder NOT PUT BACK when its files are put back (and make it again).

Break case 3 on VM 118 (11-26, from-pi/not-put-back-folders-20261126): 20,000 files in 200 folders, a bookmark,
rmdir /s /q, then `sk back mN`: "put back: 20002 file(s); not put back: 139", every file back exact (sha256 20001 of
20001), and the 139 named were folders (C:\\Users\\dev\\skb\\c3\\many\\d100 ...) that exist again with their files in them:
"no old version was kept: it was made while ScriptKitty was behind and deleted before ScriptKitty reached it".  Case 12b:
46 such folders, and one more named "could not write the old version next to it: that is not a plain file".
How: the files were seen (in the index, kept by links), but each folder's own ADDED was reached only after the wreck, so
_seen took the gone folder for a gone file and its REMOVED wrote that thing's create and delete (_gone_unseen), kept by
no link, or by the bookmark's shadow copy, where it is a folder.

REAL: skd/win.py Keeper (scan, handle, _seen, _gone, _gone_unseen), Cli.back_to (dry and real), _plan, _put_back, on
tests/win/check-win.py's fake platform.  STAND-IN: the late events are one handle() batch (the loop behind).
Checks:
 no_copy: no shadow copy after the files: every file back exact, exit 0, no folder named.
 with_copy: the bookmark's shadow copy holds the folders: the same, and no "not a plain file".
 dry_run: --dry-run names no folder either.
 real_loss_named: a file made in one of those folders while the service was behind, deleted before it reached it, with
   no copy: that file is still named NOT PUT BACK, exit 1, and its folder is not.
CONTROL: main before this branch names the folders in no_copy and with_copy ("[control fails]").
"""
import importlib.util, os, re, shutil, subprocess, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin_folders', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, need = cw.win, cw.mk, cw.wr, cw.rd, cw.need
MARK = 'def _folders_of('          # the fix; main before it is the CONTROL (SK_FOLDERS_BASE overrides)
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


def old_mk(m, case):
    plat, k, cli, root, out, vol = mk(case)
    Old = type('OldFake', (m.Platform,), {kk: vv for kk, vv in cw.Fake.__dict__.items() if kk not in ('__dict__', '__weakref__')})
    p2 = Old(plat.vol, plat._state, plat.shadir)
    k2 = m.Keeper(p2, m.Config(roots=k.cfg.roots, state=k.cfg.state))
    return p2, k2, m.Cli(k2, say=out.append), root, out, vol


def wrecked(mod, case, copy=False, lost=False):
    """Case 3's shape, small: 12 files in 4 folders under many, seen by the service; (a bookmark's copy); the time T;
    rmdir; then the folders' own ADDEDs reached only after the wreck, with every REMOVED.
    -> (k, T, files, folders, lost file or None)"""
    plat, k, cli, root, out, vol = mk(case) if mod is win else old_mk(mod, case)
    many = os.path.join(root, 'c3', 'many')
    dirs = [os.path.join(many, 'd%d' % i) for i in range(4)]
    fs = [os.path.join(dirs[i % 4], 'f%03d.txt' % i) for i in range(12)]
    t_add = plat.now()
    for i, f in enumerate(fs):
        wr(f, b'case 3 file %d\n' % i * 30)
    k.scan()                                # the files are seen: in the index, kept by links
    k.tick()
    plat.clock += 5
    lf, t_lost = None, None
    if lost:
        lf = os.path.join(dirs[1], 'made-while-behind.txt')
        wr(lf, b'never reached\n')
        t_lost = plat.now()
    plat.clock += 5
    if copy:
        k.make_copy(vol)                    # the bookmark's copy (Cli.mark makes one): it holds the folders
    plat.clock += 1
    T = plat.now()
    plat.clock += 5
    shutil.rmtree(many)
    t_del = plat.now()
    plat.clock += 30                        # the loop is behind: everything below is reached after the wreck
    evs = [(mod.ADDED, many, t_add)] + [(mod.ADDED, d, t_add) for d in dirs]
    if lf:
        evs.append((mod.ADDED, lf, t_lost))
    evs += [(mod.REMOVED, f, t_del) for f in fs + ([lf] if lf else [])]
    evs += [(mod.REMOVED, d, t_del) for d in dirs] + [(mod.REMOVED, many, t_del)]
    k.handle(evs)
    plat.clock += 5
    return mod, k, T, fs, dirs, lf


def back(w, dry=False):
    mod, k, T = w[0], w[1], w[2]
    said = []
    rc = mod.Cli(k, say=said.append).back_to(T, dry=dry)
    return rc, said


def named(said, dirs):
    """-> the folders a line names as a place of its own (a file in one is followed by a path separator)."""
    out = []
    for d in dirs:
        r = re.compile(re.escape(d) + r'(?![/\\\w.])')
        if any(r.search(x) for x in said):
            out.append(d)
    return out


def all_back(fs):
    return [f for i, f in enumerate(fs) if rd(f) != b'case 3 file %d\n' % i * 30]


def c_no_copy(mod=win, case='folders-nocopy'):
    w = wrecked(mod, case)
    rc, said = back(w)
    fs, dirs = w[3], w[4]
    need(not all_back(fs), 'files not back: %s: %s' % (all_back(fs), said[:6]))
    need(all(os.path.isdir(d) for d in dirs), 'a folder was not made again')
    need(not named(said, dirs), 'folders named: %s: %s' % (named(said, dirs), [x for x in said if 'NOT PUT BACK' in x][:4]))
    need(rc == 0, 'exit %s: %s' % (rc, said[:6]))
    need(not any('NOT PUT BACK' in x for x in said), 'a NOT PUT BACK line: %s' % said[:6])


def c_with_copy(mod=win, case='folders-copy'):
    w = wrecked(mod, case, copy=True)
    rc, said = back(w)
    fs, dirs = w[3], w[4]
    need(not all_back(fs), 'files not back: %s: %s' % (all_back(fs), said[:6]))
    need(not named(said, dirs), 'folders named: %s: %s' % (named(said, dirs), [x for x in said if 'NOT PUT BACK' in x][:4]))
    need(not any('not a plain file' in x for x in said), '"not a plain file" said: %s' % said[:6])
    need(rc == 0, 'exit %s: %s' % (rc, said[:6]))


def c_dry_run():
    for copy in (False, True):
        w = wrecked(win, 'folders-dry-%d' % copy, copy=copy)
        rc, said = back(w, dry=True)
        need(not named(said, w[4]), 'copy=%s: the preview names folders: %s' % (copy, [x for x in said if 'NOT' in x][:4]))
        need(all(any(f in x for x in said) for f in w[3]), 'copy=%s: the preview does not list every file: %s' % (copy, said[:4]))
        need(all(rd(f) is None for f in w[3]), 'copy=%s: the preview wrote something' % copy)


def c_real_loss_named():
    w = wrecked(win, 'folders-lost', lost=True)
    rc, said = back(w)
    fs, dirs, lf = w[3], w[4], w[5]
    need(not all_back(fs), 'files not back: %s' % all_back(fs))
    need(any('NOT PUT BACK' in x and lf in x for x in said), 'the file made while behind is not named: %s' % said[:6])
    need(rc == 1, 'exit %s, wanted 1: %s' % (rc, said[:6]))
    need(not named(said, dirs), 'folders named: %s' % named(said, dirs))


def old_win():
    base = os.environ.get('SK_FOLDERS_BASE')
    if not base:
        t = subprocess.run(['git', '-C', ROOT, 'log', '--format=%H', '--reverse', '-S', MARK, '--', 'skd/win.py'],
                           capture_output=True, text=True, timeout=60)
        intro = t.stdout.split()
        need(t.returncode == 0 and intro, 'CONTROL could not find the fix in the history: %s' % t.stderr[:200])
        base = intro[0] + '~1'
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % base], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read %s:skd/win.py: %s' % (base, t.stderr[:200]))
    need(MARK not in t.stdout, 'CONTROL: %s already has the fix' % base)
    d = tempfile.mkdtemp(prefix='sk-oldwin-folders-')
    p = os.path.join(d, 'win_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old_folders', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def c_control():
    m = old_win()
    for copy in (False, True):
        w = wrecked(m, 'folders-old-%d' % copy, copy=copy)
        rc, said = back(w)
        need(rc != 0 and (named(said, w[4]) or any('not a plain file' in x for x in said)),
             'CONTROL copy=%s: main before this branch did not name the folders, so the check does not show the bug: '
             'exit %s: %s' % (copy, rc, said[:6]))


CHECKS = [('no_copy: every file back, exit 0, no folder named', c_no_copy),
          ('with_copy: the same with the bookmark\'s copy, no "not a plain file"', c_with_copy),
          ('dry_run: the preview names no folder', c_dry_run),
          ('real_loss_named: a file made while behind is still named, exit 1, its folder is not', c_real_loss_named),
          ('CONTROL: main before this branch names the folders [control fails]', c_control)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
