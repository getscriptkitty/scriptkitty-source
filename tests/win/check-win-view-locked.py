#!/usr/bin/env python3
"""n23 (real Windows run 12, README finding 117): while another program held the window's view file (view.json) open with no
sharing for 60 s, the window said "Can't reach ScriptKitty's service right now; trying again." for 34 s, though the service was
fine (it answered the Undo). Cause: the window took "view.json cannot be read, or has not been rewritten for 30 s" to mean "the
service is not running", but the service cannot rewrite a file that is held, so a held file looks exactly like a dead service.
Now the service also writes alive.json (only the time, a file of its own) every time it tries to write the view; the window keeps
showing the last good view while that is fresh, says "The window's copy of the list is a little behind; it catches up by itself."
after 20 s, and says "Can't reach" only when the service itself is silent.
Real: skd/win.py Views (pump, _put, view.json, alive.json), ui/engine.py (win_view, win_call), ui/server.py App.state and App.room,
ui/words.py. Made up: the lock (a PermissionError for view.json on the service's replace and on the window's read, the way
Windows answers a file open with no sharing) and the clock (time.time moved on). NOT covered: a real Windows file lock, a real
Edge window.
Run: python3 tests/win/check-win-view-locked.py"""
import builtins
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('check_win_cloud_ui', os.path.join(HERE, 'check-win-cloud-ui.py'))
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)
win, words, engine, server, need, via_engine = cu.win, cu.words, cu.engine, cu.server, cu.need, cu.via_engine
OLD_COMMIT = '54ef5db'          # ui/engine.py before alive.json (the window called a held view file a dead service)
CANT = "Can't reach ScriptKitty's service right now; trying again."
BEHIND = "The window's copy of the list is a little behind; it catches up by itself."
SAMPLES = (0, 10, 19, 25, 40, 60)       # seconds into the hold


class Clock:
    def __init__(self):
        self.real, self.off = time.time, 0.0

    def __enter__(self):
        time.time = lambda: self.real() + self.off
        return self

    def __exit__(self, *a):
        time.time = self.real


def lock_world(case, read_locked, engine_mod=None):
    """The real service writing view.json for Anna, the real window reading it. -> [(seconds, header sentence, room line)]."""
    plat, k, v, cli, pa, pb, folder = cu.ui.mk(case)
    f = os.path.join(pa, 'thesis.txt')
    cu.cw.wr(f, b'A0')
    k.scan()
    os.remove(f)
    cu.ui.ev(plat, k, (win.REMOVED, f))
    engine._LAST_GOOD.clear()
    out = []
    real_replace, real_open = win.replace_retry, builtins.open

    def replace(src, dst, *a, **kw):
        if str(dst).endswith('view.json') and locked[0]:
            raise PermissionError(13, 'Access is denied', str(dst))
        return real_replace(src, dst, *a, **kw)

    def opener(path, *a, **kw):
        if read_locked and locked[0] and str(path).endswith('view.json'):
            raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(path))
        return real_open(path, *a, **kw)
    locked = [False]
    app = server.App(os.path.join(cu.ROOT, 'ui', 'web'))
    old_win_view = engine.win_view
    with Clock() as clk:
        win.replace_retry = replace
        engine.open = opener
        if engine_mod is not None:
            engine.win_view = engine_mod.win_view
            engine_mod.open = opener
        try:
            v.pump(force=True)
            for s in SAMPLES:
                clk.off = float(s)
                if s:
                    locked[0] = True              # from the first sample after 0 the other program holds the file
                v.pump(force=True)                # the service keeps running: it tries to write the view again
                st = via_engine(folder, lambda: app.state())
                rm = via_engine(folder, lambda: app.room())
                head = rm.get('headline')
                room_text = (head.get('text') if isinstance(head, dict) else head) if head else None
                out.append((s, st['sentence']['text'], room_text, st))
        finally:
            win.replace_retry = real_replace
            del engine.open
            engine.win_view = old_win_view
    return out, (plat, k, v, folder, clk)


def c_window_calm_while_view_locked():
    for read_locked in (True, False):         # the file cannot be read and written / only written (finding 112)
        rows, _ = lock_world('locked%d' % read_locked, read_locked)
        print('      %s: %s' % ('read+write held' if read_locked else 'write held', [(s, t[:28]) for s, t, _, _ in rows]))
        for s, t, rt, st in rows:
            need(t != CANT and "Can't reach" not in t, 'at %d s the window said %r' % (s, t))
            need(rt is None or "Can't reach" not in str(rt), 'at %d s the room said %r' % (s, rt))
            need(st['reach'] is True, 'at %d s: reach %s' % (s, st['reach']))
            if s >= 25:
                need(t == BEHIND, 'at %d s: %r' % (s, t))
        need(rows[0][1] != BEHIND and rows[1][1] != BEHIND, 'the behind line came too early: %r' % [r[1] for r in rows[:2]])


def old_engine():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:ui/engine.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old ui/engine.py: %s' % t.stderr[:200])
    p = os.path.join(tempfile.mkdtemp(prefix='sk-oldeng-'), 'engine_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('engine_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    need(not hasattr(m, '_alive'), 'CONTROL: the old engine already has the fix')
    m.Unreachable = engine.Unreachable        # the window's ask() catches the real class
    return m


def c_control_old_window_says_cant_reach_under_the_same_lock():
    m = old_engine()
    for read_locked in (True, False):
        rows, _ = lock_world('oldlocked%d' % read_locked, read_locked, engine_mod=m)
        says = [(s, t) for s, t, _, _ in rows if t == CANT]
        print('      old window, %s: "Can\'t reach" at %s s' % ('read+write held' if read_locked else 'write held', [s for s, _ in says]))
        need(says, 'CONTROL: the old window never said "Can\'t reach", so this check could not tell the fix apart: %s' % [(s, t[:30]) for s, t, _, _ in rows])


def c_window_says_cant_reach_when_the_service_is_silent():
    """The other half: the service itself stops (no view written, no alive.json): after 30 s the window says so."""
    plat, k, v, cli, pa, pb, folder = cu.ui.mk('silent')
    engine._LAST_GOOD.clear()
    app = server.App(os.path.join(cu.ROOT, 'ui', 'web'))
    with Clock() as clk:
        v.pump(force=True)
        a = via_engine(folder, lambda: app.state())
        need(a['reach'] is True, 'a running service was not reached: %r' % a['sentence']['text'])
        clk.off = 45.0                           # nothing writes any more
        b = via_engine(folder, lambda: app.state())
    print('      silent service: %r' % b['sentence']['text'])
    need(b['reach'] is False and b['sentence']['text'] == CANT, 'a silent service read as %r (reach %s)' % (b['sentence']['text'], b['reach']))


CHECKS = [('n23: the window stays calm while another program holds the view file (window_calm_while_view_locked)', c_window_calm_while_view_locked),
          ('CONTROL: the old window says "Can\'t reach" under the same lock', c_control_old_window_says_cant_reach_under_the_same_lock),
          ('n23: "Can\'t reach" is still said when the service itself is silent', c_window_says_cant_reach_when_the_service_is_silent)]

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
