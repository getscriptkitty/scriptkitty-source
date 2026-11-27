#!/usr/bin/env python3
"""n19 (real runs 8 and 10, README findings 80-87 and 98-104; run 7 finding 72): the notebook header kept saying "Taking a snapshot;
one moment." for minutes after the snapshot was done, while the notebook below already listed the put-backs and the full-drive
sentence (run 10: C: was at the cap, so no snapshot was being made at all).

Where the line comes from (read in the code): skd/win.py Beat is "what the loop is doing"; Views.heartbeat (its own thread) writes
status.busy = {what} into view.json every few seconds while a step runs; ui/words.py busy_sentence turns "snapshot" into the line.
What was wrong, CONFIRMED in the code:
  1. Keeper._reconcile, which the loop runs on EVERY pass for every drive (it only lists Windows' copies), ran inside step
     'snapshot': a list was said as "Taking a snapshot" and, on a slow PC, the loop was inside it most of the time (this is the
     cap path of run 10: no copy is made there, only the list).
  2. After a step ended, the loop wrote the plain view only when 10 s had passed since ITS OWN last write (the heartbeat's writes
     do not count), so the busy view stood on disk up to HEARTBEAT seconds after the step, longer if the write failed.
  3. The heartbeat decided "a step is running" and wrote afterwards; a loop pass that ended the step and wrote the plain view in
     between was overwritten with the busy one.
  4. Nothing on the window's side ever dropped an old busy line.
Not a cause (read, and the control below passes for it): an exception between set and clear. Beat.step is a `with`; _pop always runs.

The fix: the list is its own quiet step (QUIET_STEPS, never said to the person); the loop writes the plain view on the very next
pass once no step runs (and again each pass while the write fails); the heartbeat's vouch and write are one step under the write
lock; busy carries `at`, and the window drops a line the service has not said for 120 s (words.BUSY_MAX_AGE).
Run: python3 tests/win/check-win-busy-line.py"""
import importlib.util
import json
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
win, cw, engine, need = u.win, u.cw, u.engine, u.need
OLD_COMMIT = 'aceeda2'          # main before the fix
REAL_REPLACE = os.replace


class ViewLocked:
    """Windows while the window has view.json open: every os.replace onto view.json fails with WinError 5 while this is on."""

    def __init__(self):
        self.tries, self.on = 0, True

    def __call__(self, src, dst, *a, **kw):
        if self.on and os.path.basename(str(dst)) == 'view.json':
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
    cw.wr(os.path.join(pa, 'thesis.txt'), b'A0')
    k.scan()
    v.pump(force=True)
    folder = os.path.join(state, 'users', u.SID_A)
    return plat, k, v, folder, vol


def says_busy(folder, app):
    """-> the header sentence the window shows now (read the way the window reads), and whether it is a busy line."""
    out = u._window_says(folder, app)
    text = out['sentence']['text']
    return text, 'one moment' in text.lower()


def attempt(mod, path, case):
    """One snapshot attempt of the service loop, then the loop's next passes. The heartbeat thread fires while the attempt runs
    (it is called from inside the platform calls, as the real thread would be). `path`: made | cap | failed | raised | viewfail.
    -> [(seconds after the attempt, header text, busy?)] for 1, 2, 3 and 4 s after, and what the attempt returned."""
    plat, k, v, folder, vol = rig(case, mod)
    clk = u._Clock(time.time())
    app = u.server.App(os.path.join(ROOT, 'ui', 'web'))
    olds = (mod.time, engine.time)
    mod.time = engine.time = clk
    vol = k.volumes()[0]
    real_list, real_create = plat.list_shadows, plat.create_shadow

    def beat_inside(fn, fails=None):
        def f(*a, **kw):
            clk.t += 3                          # a step that takes a while: the heartbeat thread fires inside it
            k.beat.stamp()
            v.heartbeat(clk.t)
            if fails == 'raise':
                raise OSError('vssadmin did not start')
            if fails == 'return':
                return None, 'the copy could not be made'
            return fn(*a, **kw)
        return f

    try:
        if path == 'cap':                       # one copy of ours already; the cap is 1; removing it is not allowed (a restore point
            k.make_copy(vol)                    # older than ours): no copy is made, only the list is read
            k.cfg.cap = 1
            k._safe_ids = lambda *a, **kw: []
        plat.list_shadows = beat_inside(real_list)
        if path in ('made', 'viewfail'):
            plat.create_shadow = beat_inside(real_create)
        elif path == 'failed':
            plat.create_shadow = beat_inside(real_create, 'return')
        elif path == 'raised':
            plat.create_shadow = beat_inside(real_create, 'raise')
        v.pump(force=True)
        ret = None
        try:
            ret = k.make_copy(vol)
        except OSError as e:
            ret = ('raised', str(e))
        if path == 'cap':
            need(ret[0] is None and 'could not make room' in ret[1], 'the cap path did not refuse: %r' % (ret,))
        elif path == 'made':
            need(ret[0] is not None, 'the copy was not made: %r' % (ret,))
        elif path == 'failed':
            need(ret[0] is None and 'could not be made' in ret[1], 'the failed path did not fail: %r' % (ret,))
        elif path == 'raised':
            need(ret[0] == 'raised', 'the raised path did not raise: %r' % (ret,))
        if path in ('made', 'failed', 'raised'):     # the check must really have had a busy view on disk when the attempt ended
            b = u.read_view(folder)['status'].get('busy')
            need(b and b.get('what') == 'snapshot', '%s: the heartbeat never wrote a busy view during the attempt (%r): the check proves nothing' % (path, b))
        # the loop's passes after the attempt, one second apart (serve: tick, then views.pump())
        seen = []
        lock = ViewLocked() if path == 'viewfail' else None
        if lock:
            os.replace = lock
        try:
            for sec in range(1, 5):
                clk.t += 1
                if lock and sec == 3:           # the window lets go of view.json after two passes
                    lock.on = False
                v.pump()
                seen.append((sec,) + says_busy(folder, app))
        finally:
            if lock:
                os.replace = REAL_REPLACE
        need(lock is None or lock.tries >= 2, 'the fake never refused a view write: the check proves nothing')
        need(not k.beat.current(), 'a step is still open on the loop after the attempt')
        return seen, ret
    finally:
        mod.time, engine.time = olds


def c_busy_line_clears_when_snapshot_done():
    """However the snapshot attempt ends (copy made, refused at the cap, failed with a reason, failed with an error) the next pass
    of the loop writes the plain view and the window's header is no longer a 'one moment' line. With the view write refused for
    two passes it is still written on the pass after the window lets go, and meanwhile the window did not stay on the busy line
    for longer than the limit. A busy line the service stopped saying is dropped by the window after 120 s."""
    for path in ('made', 'cap', 'failed', 'raised', 'viewfail'):
        seen, ret = attempt(win, path, 'busy-line-' + path)
        first = seen[0]
        if path == 'viewfail':
            need(not seen[-1][2], '%s: after the window let go the header still said %r' % (path, seen[-1][1]))
        else:
            need(not first[2], '%s: one second after the attempt the header said %r' % (path, first[1]))
        need(all('watch' not in s[1].lower() for s in seen), '%s: the word that is not used' % path)
    # the window drops a busy line the service stopped saying (a leftover in a view that is otherwise fresh)
    plat, k, v, folder, vol = rig('busy-line-old', win)
    clk = u._Clock(time.time())
    app = u.server.App(os.path.join(ROOT, 'ui', 'web'))
    olds = (win.time, engine.time)
    win.time = engine.time = clk
    try:
        def view_with(at):
            p = os.path.join(folder, 'view.json')
            j = json.load(open(p, encoding='utf-8'))
            j['t'] = clk.t
            j['status']['busy'] = {'what': 'snapshot', 'since': clk.t - 400, 'at': at}
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(j, f)
        view_with(clk.t - 5)
        need(says_busy(folder, app)[1], 'CONTROL inside the check: a fresh busy line is not shown (the window never says it)')
        view_with(clk.t - 300)
        text, busy = says_busy(folder, app)
        need(not busy, 'a busy line the service stopped saying 300 s ago was still shown: %r' % text)
    finally:
        win.time, engine.time = olds


def c_control_old_code_leaves_busy_line():
    """CONTROL: skd/win.py from before the fix, the same attempts, the same window: the line is still set one second after the
    attempt on every path, the cap path (where no copy is made) included."""
    try:
        old = old_win()
    except Exception as e:
        raise AssertionError('CONTROL could not load the old code (%s: %s): a missing result, not a pass' % (e.__class__.__name__, e))
    left = {}
    for path in ('made', 'cap', 'failed', 'raised'):
        seen, ret = attempt(old, path, 'busy-line-old-' + path)
        left[path] = seen[0][2]
        print('      old code, %s: 1 s after the attempt the header says %r' % (path, seen[0][1]))
    need(all(left.values()), 'CONTROL: the old code cleared the line on a path (%r): this check could not tell the fix apart' % left)


CHECKS = [('n19 (real runs 8 and 10): the busy line clears when the snapshot attempt ends, by any path (made, refused at the cap, '
           'failed), and with a view write failing; the window drops an old busy line (busy_line_clears_when_snapshot_done)',
           c_busy_line_clears_when_snapshot_done),
          ('CONTROL: the old code under the same attempts leaves the line on', c_control_old_code_leaves_busy_line)]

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
