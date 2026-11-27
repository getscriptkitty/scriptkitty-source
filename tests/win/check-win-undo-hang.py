#!/usr/bin/env python3
"""n17 (real run 9, README finding 90; run 8 finding 84; run 7 finding 75's timed-out undos): one `api/undo` call did not answer
for 600 s although its put-back was done; at that same second the service noted "the window's view could not be updated
(PermissionError: [WinError 5] Access is denied ... users\\<SID>\\.view.tmp -> ...)".

The mechanism, read in skd/win.py before the fix: Views._asks runs the undo, then writes the view (so the list already says
"back" when the answer lands), then writes the answer. The view write is os.replace(.view.tmp, view.json); on Windows that
fails with WinError 5 while the window (or the antivirus) has view.json open. The error left _asks before _answer, the ask
file was already deleted, and the window waited for an answer that was never written, until its own 600 s timeout.

The fix: the answer is written whatever happens to the view (the view write is noted and done again on the next pass), and
the view write has a temp file of its own per write and is tried again while Windows says the file is in use.
Run: python3 tests/win/check-win-undo-hang.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwu', os.path.join(HERE, 'check-win-ui.py'))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
win, cw, engine = u.win, u.cw, u.engine
need = u.need
OLD_COMMIT = 'b9552a2'          # main before the fix (the same Views._asks as the 0.2.438 build real run 9 used)
REAL_REPLACE = os.replace


class ViewLocked:
    """Windows while the window has view.json open: os.replace onto it fails with PermissionError, WinError 5. `times`: how
    many tries fail (None: every try while this is on)."""

    def __init__(self, times=None):
        self.times, self.tries, self.on = times, 0, True

    def __call__(self, src, dst, *a, **kw):
        if self.on and os.path.basename(str(dst)) == 'view.json' and (self.times is None or self.tries < self.times):
            self.tries += 1
            e = PermissionError(13, 'Access is denied', str(src), None, str(dst))
            e.winerror = 5
            raise e
        return REAL_REPLACE(src, dst, *a, **kw)

    def __enter__(self):
        os.replace = self
        return self

    def __exit__(self, *a):
        os.replace = REAL_REPLACE


def old_win():
    """skd/win.py as it was before the fix, from git (a missing result if git cannot give it, never a pass)."""
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/win.py from git: %s' % t.stderr.strip()[:200])
    d = tempfile.mkdtemp(prefix='sk-oldwin-')
    p = os.path.join(d, 'win_old.py')
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def rig(case, mod):
    """check-win-ui's seeded rig (Anna's thesis.txt deleted), built with the module given (the new win.py or the old one)."""
    import shutil
    base = os.path.join(u.SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    vol = os.path.join(base, 'vol')
    pa, pb = os.path.join(vol, 'Users', 'anna'), os.path.join(vol, 'Users', 'ben')
    os.makedirs(pa)
    os.makedirs(pb)
    state, shadows = os.path.join(base, 'state'), os.path.join(base, 'shadows')
    os.makedirs(shadows)
    plat = u.UiFake(vol, state, shadows, users=[(u.SID_A, pa), (u.SID_B, pb)])
    plat.clock = time.time() - 600
    k = mod.Keeper(plat, mod.Config(roots=[os.path.join(vol, 'Users')], state=state))
    v = mod.Views(k)
    fa = os.path.join(pa, 'thesis.txt')
    cw.wr(fa, b'A0')
    k.scan()
    os.remove(fa)
    t = plat.now()
    k.handle([(mod.REMOVED, fa, t)])
    v.pump(force=True)
    folder = os.path.join(state, 'users', u.SID_A)
    gid = [g for g in u.read_view(folder)['list']['groups'] if 'delete' in g['counts']][0]['id']
    return plat, k, v, folder, fa, gid


def notes(k):
    return [x.get('text', '') for x in k.diary.read() if x.get('op') == 'note']


def undo_while_locked(mod, case, timeout):
    """The window asks an undo while every replace onto view.json fails. -> (reply or the Unreachable, seconds, rig)"""
    plat, k, v, folder, fa, gid = rig(case, mod)
    t0 = time.time()
    with ViewLocked() as lock, u.Service(v) as svc:
        try:
            r = u.via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': gid}, timeout))
        except engine.Unreachable as e:
            r = e
    return r, time.time() - t0, lock, svc, (plat, k, v, folder, fa, gid)


def c_undo_answers_after_view_write_fails():
    """The view cannot be written (WinError 5, the whole time): the undo still answers, at once, with the file back; the failed
    write is noted; once the file is free the view is written and says the change is undone. No temp file is left behind."""
    r, secs, lock, svc, (plat, k, v, folder, fa, gid) = undo_while_locked(win, 'undo-hang-new', 20)
    need(not isinstance(r, Exception), 'the undo did not answer: %s (after %.1f s)' % (r, secs))
    need(secs < 10, 'the answer took %.1f s' % secs)
    need(svc.err is None, 'the service raised %r' % svc.err)
    need(lock.tries >= 2, 'the fake never refused a view write (%d tries): the check proves nothing' % lock.tries)
    need(r.get('ok') is True and r.get('restored') == 1, 'reply %r' % r)
    need(cw.rd(fa) == b'A0', 'the file is not back')
    need(any("the window's view could not be updated" in n and 'written again' in n for n in notes(k)), 'not noted: %r' % notes(k))
    # the view is written again once the file is free
    v.pump(force=True)
    g = [g for g in u.read_view(folder)['list']['groups'] if g['id'] == gid]
    need(g and g[0]['undone'] is True, 'the view was not written again after the failure: %r' % g)
    left = [n for n in os.listdir(folder) if n.endswith('.tmp')]
    need(not left, 'temp files left in the person\'s folder: %r' % left)


def c_view_write_retries_a_busy_file():
    """A view.json held for a moment (three refused tries, as Windows gives while a reader has it open): written on the same
    pass, nothing noted."""
    plat, k, v, folder, fa, gid = rig('undo-hang-retry', win)
    before = len(notes(k))
    with ViewLocked(times=3) as lock:
        v.written.clear()
        v.pump(force=True)
    need(lock.tries == 3, 'tries %d' % lock.tries)
    need(abs(u.read_view(folder)['t'] - time.time()) < 5 and len(notes(k)) == before, 'not written, or noted: %r' % notes(k)[before:])
    need(not [n for n in os.listdir(folder) if n.endswith('.tmp')], 'a temp file was left')


def c_control_old_code_hangs():
    """CONTROL: the code before the fix, under the same fake: the put-back is done but the undo never answers (here the window's
    6 s wait runs out; on the real PC it was 600 s), and the same note is in the diary."""
    try:
        old = old_win()
    except Exception as e:
        raise AssertionError('CONTROL could not load the old code (%s: %s): a missing result, not a pass' % (e.__class__.__name__, e))
    r, secs, lock, svc, (plat, k, v, folder, fa, gid) = undo_while_locked(old, 'undo-hang-old', 6)
    need(isinstance(r, engine.Unreachable) and 'did not answer in time' in str(r),
         'CONTROL: the old code answered (%r after %.1f s): this check could not tell the fix apart' % (r, secs))
    need(cw.rd(fa) == b'A0', 'CONTROL: the put-back did not happen (it did on the real PC)')
    need(any("the window's view could not be updated (PermissionError" in n for n in notes(k)), 'CONTROL: no note %r' % notes(k))


CHECKS = [('n17 (run 9 finding 90): an Undo answers once its put-back is done although the view write fails (WinError 5); '
           'the failure is noted and the view written again', c_undo_answers_after_view_write_fails),
          ('n17: a view.json held for a moment is written on the same pass (tried again), nothing noted', c_view_write_retries_a_busy_file),
          ('CONTROL: the old code under the same fake: the put-back done, the undo never answers', c_control_old_code_hangs)]


# ---- real Windows, run 18 (VM 118, 22 Nov, build 0.2.557; sandbox/winrec/README.md finding 143): dev's own view.json held with sharing NONE
RUN18 = os.path.join(ROOT, 'sandbox', 'winrec', 'run-18')


def judge_real_hold(out, hashes, sysside):
    """What the real run must show: the window's own api/undo, called while view.json was held, answered in under a minute with
    the 6 files put back; the service noted that the view could not be updated (during the hold only); the window never said it
    could not reach the service; its list caught up after the release; all 10 files equal the SHA-256 taken before."""
    import re
    m = re.search(r'UNDO answered in ([\d.]+) s: ok=True restored=6 not_restored=0', out)
    need(m, 'no answered undo with 6 restored in the run output')
    need(float(m.group(1)) < 60.0, 'the undo took %s s (a hang is minutes)' % m.group(1))
    hs, he = (re.search(r'(\d\d:\d\d:\d\d\.\d+) hold %s' % w, out) for w in ('start', 'end'))
    need(hs and he, 'no hold start and end')
    sec = lambda t: sum(float(x) * k for x, k in zip(t.split(':'), (3600, 60, 1)))
    notes = [sec(t) for t in re.findall(r'^(\d\d:\d\d:\d\d\.\d+) n=\d+ note .*the window\'s view could not be updated', sysside, re.M)]
    need(len(notes) >= 3, 'fewer than 3 "view could not be updated" notes: %d (the hold never bit)' % len(notes))
    need(all(sec(hs.group(1)) <= t <= sec(he.group(1)) + 2.0 for t in notes), 'a note outside the hold')
    need("Can't reach ScriptKitty's service" not in out and 'could not be reached' not in out, 'the window said it could not reach the service')
    need(re.search(r'state after hold: tone=look', out), 'the state line did not come back to normal after the release')
    need(len(re.findall(r'before-equal=True', hashes)) == 10 and 'before-equal=False' not in hashes, 'not all 10 files equal the hashes taken before')
    return len(notes), float(m.group(1))


def c_real_view_hold_undo_answers_on_a_real_pc():
    read = lambda n: open(os.path.join(RUN18, n), encoding='utf-8').read()
    n, secs = judge_real_hold(read('n17s-out.txt'), read('n17s-hash-compare.txt'), read('n17s-system-side.txt'))
    print('      real Windows 11, view.json held NONE for 60 s: undo answered in %.2f s, %d notes, 10 of 10 files equal' % (secs, n))


def c_control_real_hold_judge_refuses_bad_runs():
    read = lambda n: open(os.path.join(RUN18, n), encoding='utf-8').read()
    out, hashes, sysside = read('n17s-out.txt'), read('n17s-hash-compare.txt'), read('n17s-system-side.txt')
    bad = {'a hung undo': (out.replace('UNDO answered in 3.87 s', 'UNDO answered in 612.00 s'), hashes, sysside),
           'the second try (older group, files differ from the list taken before)': (read('n17r-second-older-group-out.txt'), read('n17r-second-hash-compare.txt'), read('n17r-second-system-side.txt')),
           'no notes (the hold never bit)': (out, hashes, '\n'.join(l for l in sysside.splitlines() if 'could not be updated' not in l)),
           'the window lost the service': (out + "\n01:26:00.000 state during hold: tone=wait | Can't reach ScriptKitty's service right now; trying again.", hashes, sysside)}
    for what, args in bad.items():
        try:
            judge_real_hold(*args)
        except AssertionError as e:
            print('      control: %s -> %s' % (what, e))
        else:
            raise AssertionError('CONTROL: %s was accepted' % what)


CHECKS += [('n17: on a real Windows 11 an Undo called while the view file was held answered in seconds, the view write failure was noted and the list caught up after (real_view_hold_undo_answers_on_a_real_pc, run 18)',
            c_real_view_hold_undo_answers_on_a_real_pc),
           ('CONTROL: the real-run judge refuses a hung undo, the older-group try, a hold that never bit and a lost service', c_control_real_hold_judge_refuses_bad_runs)]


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
