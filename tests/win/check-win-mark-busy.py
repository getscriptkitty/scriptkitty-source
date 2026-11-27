#!/usr/bin/env python3
"""n21 (examiner finding 11, 16 Nov): `sk mark` on C: said "return value 9" (Win32_ShadowCopy.Create: another shadow copy
operation is already in progress) and did not retry. Now Keeper.make_copy waits a few seconds and asks once more; if Windows is
still busy, Cli.mark says it in plain words, never the number.
Real: skd/win.py Keeper.make_copy and Cli.mark. Made up: the platform (fakes of check-win-ui.py), whose create_shadow is made to
answer 9 the way the PowerShell wrapper reports it. NOT covered: a real Windows returning 9.
Run: python3 tests/win/check-win-mark-busy.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwu', os.path.join(HERE, 'check-win-ui.py'))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
win, need = u.win, u.need
OLD_COMMIT = '02f1274'
BUSY_WORDS = 'Windows was busy making another copy, so this bookmark is only exact for files changed in place from now on.'
BUSY_WHY = 'Windows would not make a copy: return value 9'


def old_win():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/win.py: %s' % t.stderr[:200])
    d = tempfile.mkdtemp(prefix='sk-oldwin-')
    p = os.path.join(d, 'win_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def attempt(mod, case, answers):
    """`sk mark` where Create answers `answers` in turn (9 = busy, 0 = made). -> (what was said, how many times Create was asked)."""
    plat, k0, v0, cli0, pa, pb, folder = u.mk(case)
    k = mod.Keeper(plat, mod.Config(roots=k0.cfg.roots, state=k0.cfg.state))
    said = []
    cli = mod.Cli(k, say=said.append)
    real, asked, seq = plat.create_shadow, [0], list(answers)

    def create(vol):
        asked[0] += 1
        r = seq.pop(0) if seq else 0
        return real(vol) if r == 0 else (None, BUSY_WHY)
    plat.create_shadow = create
    for m in (mod, win):
        if hasattr(m, 'BUSY_RETRY_WAIT'):
            m.BUSY_RETRY_WAIT = 0.0
    cli.mark()
    return said, asked[0]


def c_mark_retries_once_when_windows_busy():
    said, asked = attempt(win, 'markbusy1', [9, 0])
    print('      9 then 0: Create asked %d times, said %r' % (asked, said))
    need(asked == 2 and len(said) == 1 and said[0].startswith('m') and 'return value' not in said[0],
         'busy once then fine: asked %d, said %r' % (asked, said))
    said, asked = attempt(win, 'markbusy2', [9, 9])
    print('      9 then 9: Create asked %d times, said %r' % (asked, said))
    need(asked == 2, 'must retry exactly once, asked %d' % asked)
    need(said[0] == BUSY_WORDS and 'return value' not in ' '.join(said) and '9' not in said[0], 'words: %r' % said)
    need(said[-1].startswith('m'), 'the bookmark is still made: %r' % said)


def c_control_old_code_shows_the_number_and_does_not_retry():
    old = old_win()
    said, asked = attempt(old, 'markbusyold', [9, 0])
    print('      old code, 9 then 0: Create asked %d times, said %r' % (asked, said))
    need(asked == 1 and any('return value 9' in x for x in said), 'CONTROL: old code asked %d, said %r' % (asked, said))


CHECKS = [('n21: sk mark retries once when Windows is busy, then says it in plain words (mark_retries_once_when_windows_busy)',
           c_mark_retries_once_when_windows_busy),
          ('CONTROL: the old code shows the raw number and never retries', c_control_old_code_shows_the_number_and_does_not_retry)]


# ---- real Windows, run 18 (VM 118, 22 Nov, build 0.2.557; sandbox/winrec/README.md finding 142): Windows made busy on purpose.
RUN18 = os.path.join(ROOT, 'sandbox', 'winrec', 'run-18')
VOLUMES = 2     # the VM's C: and D:; with no retry `sk mark` asks Windows once per drive


def secs(hms):
    h, m, s = hms.split(':')
    return int(h) * 3600 + int(m) * 60 + float(s)


def read_try(text):
    """One n21try output -> dict(said, started, took, asks), asks = seconds-of-day each powershell that `win.py mark` started
    for Win32_ShadowCopy was first seen (the service's own asks, parent `win.py serve`, are left out)."""
    import re
    m = re.search(r'mark started (\d\d:\d\d:\d\d\.\d+) took ([\d.]+)s said: (.*)', text)
    need(m, 'no "mark started ... said:" line')
    asks = [secs(t) for t in re.findall(r'WATCH Create asked by \[python\.exe win\.py mark\] pid \d+ first seen (\d\d:\d\d:\d\d\.\d+)', text)]
    return {'started': secs(m.group(1)), 'took': float(m.group(2)), 'said': m.group(3).strip(), 'asks': asks}


def judge_try(tag, t, copies):
    """What a try must show for the retry to be REAL on this PC: `sk mark` asks once per drive when Windows is free, and once more
    for each drive that answered busy. A try that says the busy words had a busy drive that was asked again (>= VOLUMES + 1 asks);
    the raw number is never said; when the words are said no copy of C: appeared while the mark ran; when a copy of C: appeared
    after the second ask and the mark said only its bookmark, that is the retry that worked. -> 'busy twice' | 'busy once' | 'free'."""
    said_busy = BUSY_WORDS in t['said']
    need('return value' not in t['said'] and '9' not in t['said'].replace(BUSY_WORDS, ''), '%s: raw number said: %r' % (tag, t['said']))
    n = len(t['asks'])
    end = t['started'] + t['took']
    c_copies = [x for x in copies if t['asks'][0] <= x <= end] if t['asks'] else []
    if said_busy:
        need(n >= VOLUMES + 1, '%s: said busy but asked Windows only %d times (no retry): %r' % (tag, n, t['asks']))
        need(t['asks'][1] - t['asks'][0] >= 5.0, '%s: second ask %.1f s after the first, the retry waits 5 s' % (tag, t['asks'][1] - t['asks'][0]))
        need(not [x for x in c_copies if x < t['asks'][1] + 1.0], '%s: said busy but a copy of C: was made in between' % tag)
        return 'busy twice'
    if n >= VOLUMES + 1:
        need(t['asks'][1] - t['asks'][0] >= 5.0, '%s: second ask %.1f s after the first' % (tag, t['asks'][1] - t['asks'][0]))
        need([x for x in copies if t['asks'][1] <= x <= t['asks'][1] + 10.0], '%s: asked again but no copy of C: followed the second ask' % tag)
        return 'busy once'
    need(n == VOLUMES, '%s: %d asks with Windows free: %r' % (tag, n, t['asks']))
    return 'free'


def real_run18():
    tries, copies = {}, []
    for tag in ('A2', 'A3', 'A4', 'A5', 'A6', 'B2'):
        tries[tag] = read_try(open(os.path.join(RUN18, 'n21-%s.txt' % tag), encoding='utf-8').read())
    import re
    for ln in open(os.path.join(RUN18, 'n21-c-copies-after-marks.txt'), encoding='utf-8'):
        m = re.match(r'(\d\d:\d\d:\d\d\.\d+) ours C:', ln)
        if m:
            copies.append(secs(m.group(1)))
    return tries, copies


def c_real_windows_busy_retry_seen_on_a_real_pc():
    tries, copies = real_run18()
    got = {tag: judge_try(tag, t, copies) for tag, t in tries.items()}
    print('      run 18 on a real Windows 11: %s' % got)
    need(list(got.values()).count('busy twice') >= 2 and 'busy once' in got.values() and 'free' in got.values(),
         'the run must show busy twice, busy once then fine, and free (no needless retry): %s' % got)
    d = open(os.path.join(RUN18, 'n21d-d1.txt'), encoding='utf-8').read()
    need("(False, 'Windows would not make a copy: return value 9')" in d and win.BUSY_CODE in 'Windows would not make a copy: return value 9',
         'the reason create_shadow gave on a real busy Windows is not the text BUSY_CODE looks for')


def c_control_real_run_without_the_retry_fails():
    tries, copies = real_run18()
    t = dict(tries['A2'])
    t['asks'] = t['asks'][:1] + t['asks'][2:]            # the second ask taken out: said busy, but never asked again
    try:
        judge_try('A2-no-retry', t, copies)
    except AssertionError as e:
        print('      control: %s' % e)
    else:
        raise AssertionError('CONTROL: a busy try with no second ask was accepted')
    t = dict(tries['A5'])
    t['said'] = 'Windows would not make a copy: return value 9 | m7'
    try:
        judge_try('A5-number', t, copies)
    except AssertionError as e:
        print('      control: %s' % e)
    else:
        raise AssertionError('CONTROL: the raw number in what was said was accepted')
    t = dict(tries['A5'])
    t['asks'] = t['asks'][:1] + t['asks'][2:]
    try:
        judge_try('A5-one-ask', t, copies)
    except AssertionError:
        raise AssertionError('CONTROL: two asks with Windows free should read as free, not fail')


CHECKS += [('n21: on a real Windows 11 made busy on purpose the retry was asked, the words were plain, and a copy followed a retry that worked '
            '(real_windows_busy_retry_seen_on_a_real_pc, run 18)', c_real_windows_busy_retry_seen_on_a_real_pc),
           ('CONTROL: the same run read with a second ask taken out, or the raw number said, is refused',
            c_control_real_run_without_the_retry_fails)]


if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e))
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
