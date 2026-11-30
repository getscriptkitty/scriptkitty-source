#!/usr/bin/env python3
"""Two tests/pi-suites.sh runs at once each get their own scratch folder, and nothing is left after.

A fake repo holds the real pi-suites.sh and one stub check (tests/win/check-win.py) that writes down the SK_SCRATCH and
TMPDIR it got, puts a case file there and waits, so the two runs overlap. The other rows fail fast (no files); only the
folders are judged. Then the default base (no SK_SUITE_TMP) is TMPDIR, else /tmp, and it passes the Mac checks'
scratch rule (tests/mac/scratch_ok.py), with a control that a group-writable (775) base is refused by that rule.
Run: python3 tests/suite/check-suite-scratch.py [REPO]   (writes under one mkdtemp folder, and one run folder in /tmp
that the suite removes on exit)
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
R = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
SUITE = os.path.join(R, 'tests', 'pi-suites.sh')
sys.path.insert(0, os.path.join(R, 'tests', 'mac'))
from scratch_ok import folder_others_may_change  # noqa: E402
STUB = r'''import os, time
d = os.environ.get('SK_SCRATCH', '')
t = os.environ.get('TMPDIR', '')
mode = lambda p: '%o' % (os.stat(p).st_mode & 0o777) if os.path.isdir(p) else '-'
with open(os.path.join(os.environ['SK_LOG'], str(os.getpid())), 'w') as f:
    f.write('%s\n%s\n%d\n%s\n%s\n' % (d, t, os.path.isdir(d), mode(d), mode(t)))
if os.path.isdir(d):
    open(os.path.join(d, 'case'), 'w').write('x')
time.sleep(3)
print('stub done')
'''
MAC_STUB = r'''import os, sys, tempfile
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scratch_ok import stop_if_scratch_unsafe
scr = os.environ.get('SK_SCRATCH') or tempfile.mkdtemp(prefix='sk-macstub-')
stop_if_scratch_unsafe(scr)
print('1 ok, 0 FAIL')
'''
ok = fail = 0


def check(name, good, why=''):
    global ok, fail
    if good:
        ok += 1
        print('ok    ' + name)
    else:
        fail += 1
        print('FAIL  %s: %s' % (name, why))


def runs(n, env):
    ps = [subprocess.Popen(['bash', os.path.join(repo, 'tests', 'pi-suites.sh'), repo], env=env, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for _ in range(n)]
    return [p.communicate(timeout=1200)[0] for p in ps]


def logs():
    out = []
    for name in sorted(os.listdir(log)):
        with open(os.path.join(log, name)) as f:
            scr, tmp, there, smode, tmode = (f.read().split('\n') + ['', ''])[:5]
        out.append((scr, tmp, there == '1', smode, tmode))
        os.unlink(os.path.join(log, name))
    return out


def under(p, d):
    return os.path.realpath(p).startswith(os.path.realpath(d) + os.sep)


top = os.path.realpath(tempfile.mkdtemp(prefix='sk-suitecheck-'))
try:
    repo = os.path.join(top, 'repo')
    os.makedirs(os.path.join(repo, 'tests', 'win'))
    shutil.copy(SUITE, os.path.join(repo, 'tests', 'pi-suites.sh'))
    with open(os.path.join(repo, 'tests', 'win', 'check-win.py'), 'w') as f:
        f.write(STUB)
    base, log = os.path.join(top, 'base'), os.path.join(top, 'log')
    os.makedirs(log)
    env = {k: v for k, v in os.environ.items() if k not in ('SK_SCRATCH', 'SK_KEEP_SCRATCH', 'TMPDIR')}
    keepout = os.path.join(top, 'keepout')
    env.update(SK_SUITE_TMP=base, SK_LOG=log, SK_SUITE_OUT=keepout)

    outs = runs(2, env)
    got = logs()
    check('both stub rows ran', len(got) == 2 and all('ok    win: stub done' in o for o in outs),
          '%d records; outputs %r' % (len(got), [o[-300:] for o in outs]))
    if len(got) == 2:
        (s1, t1, e1, sm1, tm1), (s2, t2, e2, sm2, tm2) = got
        check('two runs at once get different SK_SCRATCH', s1 and s2 and s1 != s2, '%r and %r' % (s1, s2))
        check('two runs at once get different TMPDIR', t1 and t2 and t1 != t2, '%r and %r' % (t1, t2))
        check('each SK_SCRATCH existed and sat in its own run folder under SK_SUITE_TMP',
              e1 and e2 and under(s1, t1) and under(s2, t2) and under(t1, base) and under(t2, base),
              '%r %r %r %r' % (s1, t1, s2, t2))
        # A 700 run folder shuts out checks that act as another user, and a long path runs past socket-path limits.
        check('the run folder (TMPDIR) and each SK_SCRATCH are mode 755',
              (sm1, tm1, sm2, tm2) == ('755',) * 4, 'modes %r' % ((sm1, tm1, sm2, tm2),))
        extra = max(len(s1) - len(base), len(s2) - len(base))
        check('SK_SCRATCH adds at most 16 characters to SK_SUITE_TMP', extra <= 16, '%d more: %r' % (extra, s1))
    left = os.listdir(base) if os.path.isdir(base) else []
    check('nothing left under SK_SUITE_TMP after both runs', left == [], 'left: %r' % left)

    outs = runs(1, dict(env, SK_KEEP_SCRATCH='1'))
    got = logs()
    kept = os.listdir(base) if os.path.isdir(base) else []
    check('SK_KEEP_SCRATCH=1 keeps the run folder with its case file and names it',
          len(kept) == 1 and kept[0].startswith('sk.') and len(got) == 1 and os.path.isfile(
              os.path.join(got[0][0], 'case')) and ('kept  scratch: ' + os.path.join(base, kept[0])) in outs[0],
          'kept %r, records %r, tail %r' % (kept, got, outs[0][-200:]))
    for k in kept:
        shutil.rmtree(os.path.join(base, k), ignore_errors=True)

    given = os.path.join(top, 'given')
    os.makedirs(given)
    runs(1, dict(env, SK_SCRATCH=given))
    got = logs()
    left = os.listdir(base) if os.path.isdir(base) else []
    check('a caller SK_SCRATCH is passed on as is, with no run folder made',
          len(got) == 1 and got[0][0] == given and left == [] and os.path.isdir(given),
          'records %r, left %r' % (got, left))

    plain = {k: v for k, v in env.items() if k != 'SK_SUITE_TMP'}
    tmpd = os.path.join(top, 'tmpd')
    os.makedirs(tmpd)
    runs(1, dict(plain, TMPDIR=tmpd))
    got = logs()
    check('with no SK_SUITE_TMP the run folder goes under TMPDIR, and is removed',
          len(got) == 1 and got[0][2] and os.path.dirname(got[0][1]) == tmpd and os.listdir(tmpd) == [],
          'records %r, left %r' % (got, os.listdir(tmpd)))

    runs(1, plain)
    got = logs()
    run_dir = got[0][1] if len(got) == 1 else ''
    dflt = os.path.dirname(run_dir)
    check('with no SK_SUITE_TMP and no TMPDIR the run folder goes under /tmp, and is removed',
          len(got) == 1 and got[0][2] and os.path.realpath(dflt) == os.path.realpath('/tmp')
          and not os.path.exists(run_dir), 'records %r' % (got,))
    bad = folder_others_may_change(dflt) if dflt else ('?', 'no run folder')
    check('the default base passes the Mac checks\' scratch rule (scratch_ok)', bad is None, 'refused: %r' % (bad,))

    loose = os.path.join(top, 'base775')
    os.makedirs(loose)
    os.chmod(loose, 0o775)
    if os.getgid() in (0, 80):  # group 0 or 80 may write by the rule, so give the control a group that may not
        try:
            os.chown(loose, -1, 1000)
        except OSError:
            os.chmod(loose, 0o777)
    bad = folder_others_may_change(loose)
    check('control: a group-writable (775) base is refused by scratch_ok', bad is not None and bad[0] == loose,
          'got %r for %s' % (bad, loose))

    # The -extra checks may set TMPDIR on purpose: check-mac-scratch-extra.sh judges a group-writable TMPDIR, and a Mac
    # check takes SK_SCRATCH over TMPDIR, so the per-check SK_SCRATCH that run() hands out must not reach its cases.
    # A fake repo holds the real extra and scratch_ok.py, with stub Mac checks that pick their folder the real way.
    mrepo = os.path.join(top, 'mrepo')
    os.makedirs(os.path.join(mrepo, 'tests', 'mac'))
    for c in ('check-mac-scratch-extra.sh', 'scratch_ok.py'):
        shutil.copy(os.path.join(R, 'tests', 'mac', c), os.path.join(mrepo, 'tests', 'mac', c))
    for c in ('check-mac.py', 'check-mac-ui.py', 'check-mac-safety.py'):
        with open(os.path.join(mrepo, 'tests', 'mac', c), 'w') as f:
            f.write(MAC_STUB)
    safe = os.path.join(top, 'safe-scratch')
    os.makedirs(safe)
    os.chmod(safe, 0o755)
    p = subprocess.run(['bash', os.path.join(mrepo, 'tests', 'mac', 'check-mac-scratch-extra.sh')],
                       env=dict(env, SK_SCRATCH=safe), text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=600)
    check('check-mac-scratch-extra.sh with a suite SK_SCRATCH set still judges its own TMPDIR (4 ok, 0 FAIL)',
          p.returncode == 0 and '4 ok, 0 FAIL' in p.stdout, 'rc %d, tail %r' % (p.returncode, p.stdout[-400:]))
    openf = os.path.join(top, 'open777')
    os.makedirs(openf)
    os.chmod(openf, 0o777)
    p = subprocess.run([sys.executable, os.path.join(mrepo, 'tests', 'mac', 'check-mac.py')],
                       env=dict(env, SK_SCRATCH=safe, TMPDIR=openf), text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=60)
    check('control: a stub Mac check given SK_SCRATCH and an open TMPDIR goes by SK_SCRATCH, as the real ones do',
          p.returncode == 0, 'rc %d, out %r' % (p.returncode, p.stdout[-300:]))

    # A check that FAILs has its whole output kept in a file named on its FAIL line (11-30: a "21 ok, 1 FAIL" could not be
    # traced to its row because only the last line was shown). The stub prints a FAIL row, then a summary, and exits 1.
    FAILSTUB = r'''import sys
print('ok   row_good: fine')
print('FAIL row_planted: it broke here')
print('1 ok, 1 FAIL')
sys.exit(1)
'''
    PASSSTUB = "print('ok   row_good: fine')\nprint('1 ok, 0 FAIL')\n"
    krepo = os.path.join(top, 'krepo')
    os.makedirs(os.path.join(krepo, 'tests', 'win'))
    shutil.copy(SUITE, os.path.join(krepo, 'tests', 'pi-suites.sh'))
    kout = os.path.join(top, 'kout')
    kenv = dict(env, SK_SUITE_OUT=kout)
    with open(os.path.join(krepo, 'tests', 'win', 'check-win.py'), 'w') as f:
        f.write(PASSSTUB)
    p = subprocess.run(['bash', os.path.join(krepo, 'tests', 'pi-suites.sh'), krepo], env=kenv, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    rows = [ln for ln in p.stdout.splitlines() if ln.startswith('ok    win:') or ln.startswith('FAIL  win:')]
    kfiles = [os.path.join(d, f) for d, _, fs in os.walk(kout) for f in fs] if os.path.isdir(kout) else []
    check('control: a passing check keeps no file (the other stub rows fail on missing files and do), and its line has no "kept" note',
          rows == ['ok    win: 1 ok, 0 FAIL'] and not any(os.path.basename(f) == 'win.txt' for f in kfiles),
          'rows %r, kept %r' % (rows, kfiles))
    shutil.rmtree(kout, ignore_errors=True)   # the passing run's other rows left files too; judge the failing run alone
    with open(os.path.join(krepo, 'tests', 'win', 'check-win.py'), 'w') as f:
        f.write(FAILSTUB)
    p = subprocess.run(['bash', os.path.join(krepo, 'tests', 'pi-suites.sh'), krepo], env=kenv, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    rows = [ln for ln in p.stdout.splitlines() if ln.startswith('FAIL  win:')]
    named = rows[0].split('[full output kept: ', 1)[1].rstrip(']') if rows and '[full output kept: ' in rows[0] else ''
    body = open(named).read() if named and os.path.isfile(named) else ''
    check('a failing check: the suite line names a kept file, under SK_SUITE_OUT, holding every row incl. the FAIL one',
          p.returncode == 1 and bool(named) and under(named, kout) and 'FAIL row_planted: it broke here' in body
          and 'ok   row_good: fine' in body and '1 ok, 1 FAIL' in body,
          'rc %d, line %r, file %r' % (p.returncode, rows, body[-200:]))
    allfail = [ln for ln in p.stdout.splitlines() if ln.startswith('FAIL  ')]
    kept_n = len(os.listdir(os.path.dirname(named))) if named else -1
    run_dirs = os.listdir(kout) if os.path.isdir(kout) else []
    check('one run folder with one kept file per FAIL line, and every FAIL line names its file',
          kept_n == len(allfail) and len(run_dirs) == 1 and all('[full output kept: ' in ln for ln in allfail) and len(allfail) >= 1,
          'files %d, FAIL lines %d, run folders %r' % (kept_n, len(allfail), run_dirs))
    # check-redteam-winmac.py names each FAIL row in the line the suite shows
    import importlib.util
    spec = importlib.util.spec_from_file_location('rtwm', os.path.join(R, 'tests', 'dblines', 'check-redteam-winmac.py'))
    rt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rt)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        rt.check('row_good', lambda: (True, ''))
        clean = rt.summary()
        rt.check('row_planted', lambda: (False, 'boom'))
    check('control: check-redteam-winmac.py with no FAIL row ends "N ok, 0 FAIL" with no names', clean == '1 ok, 0 FAIL', clean)
    check('check-redteam-winmac.py names its FAIL row in the last line', rt.summary() == '1 ok, 1 FAIL (failed: row_planted)',
          rt.summary())
finally:
    shutil.rmtree(top, ignore_errors=True)
print('%d ok, %d FAIL' % (ok, fail))
sys.exit(1 if fail else 0)
