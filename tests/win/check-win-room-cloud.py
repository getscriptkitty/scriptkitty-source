#!/usr/bin/env python3
"""n25: the room and a cloud line (real Windows run 13, README findings 120 to 122), on the Pi, in a real headless browser.

Real: ui/web/room.js (the page itself, run by Chromium), ui/moments.py, ui/words.py, ui/server.py and ui/engine.py, with a stand-in
engine (ui/dev/fake_engine.py) that answers `list` and `undo` from canned groups shaped like run 13's cloud lines (ids 5214, 5232
and 5236, 105, 28 and 24 seconds old) and a file change that tips the plant.
Made up: the engine's answers (they are canned), the mouse (Chromium's own, real clicks on the canvas at room pixels).
NOT covered: a real Windows, Edge's window (this is Chromium), the real cloud engine putting a thing back (the stand-in marks the
line undone and answers "cloud: 1"), a phone-sized touch (clicks are the mouse).

Three checks, each with a control. The control is the room as it was before this change (git archive of OLD, run by this same file
with --root): all three must FAIL there; the lines it prints begin "OLD-FAIL" on purpose so a suite reading "FAIL" is not tripped.
  c_room_cloud_line_has_its_own_undo        a cloud moment shows "Undo this"; one click asks the engine to undo that line's id (the
                                            notebook line's own id, same `undo` request) and nothing else, never a go-back
  c_room_close_moments_can_be_picked        moments seconds apart sit on their own knots, at least a knot apart, each one picked by a
                                            click on it, none hidden
  c_room_cloud_line_is_said                 with the plant down from an earlier file change, the cat says the cloud line, not
                                            "Tap the plant to see what fell."
Run: python3 tests/win/check-win-room-cloud.py       (last line: "N ok, M FAIL")"""
import argparse
import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OLD = '5a87009'                      # the room before n25 (ui/ as of that commit): the control
NAMES = ('c_room_cloud_line_has_its_own_undo', 'c_room_close_moments_can_be_picked', 'c_room_cloud_line_is_said')
T6, T4, T3 = 'An agent made 6 new things on play.min.io.', 'An agent deleted or overwrote 4 things on play.min.io.', 'An agent made 3 new things on play.min.io.'

ap = argparse.ArgumentParser()
ap.add_argument('--root', default=REPO)
ap.add_argument('--old', action='store_true', help='internal: this is the control run, failures are printed as OLD-FAIL')
A = ap.parse_args()
OLD_TIMEOUT = float(os.environ.get('SK_ROOMCLOUD_OLD_TIMEOUT') or 300)   # the control run's limit in seconds (the leftovers test forces it short)
if A.old and os.getpgrp() == os.getpid():
    # The control run is started in a process group of its own (main() below). Its tree is the OLD ui/, which has no leash, so the
    # stand-in engine (and Chromium) it starts would outlive it. On SIGTERM / SIGINT / SIGHUP (main() timing it out or being stopped,
    # or Linux telling it that main() was killed outright) it ends its whole group, itself included.
    def _end_group(sig, frame):
        os.killpg(0, signal.SIGKILL)
    for _s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(_s, _end_group)
ROOT = os.path.abspath(A.root)
UI = os.path.join(ROOT, 'ui')
sys.path.insert(0, UI)
sys.path.insert(0, os.path.join(UI, 'dev'))
import cdp           # noqa: E402
try:
    import leash   # noqa: E402  (the stand-in engine dies with this check on every way out; an older --root tree may not have it)
except ImportError:
    leash = None
import fake_engine   # noqa: E402
import moments       # noqa: E402
import words         # noqa: E402

SAID = "document.getElementById('said').textContent"


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def cgroup(i, ago, n, verb, host='play.min.io'):
    items = [{'verb': ('deleted', 'changed')[k % 2] if verb == 'mixed' else verb, 'host': host, 'path': '/skfin/obj%d' % k, 'kept': True} for k in range(n)]
    return {'id': i, 't0': -ago - 1, 't1': -ago, 'who': {}, 'by': [], 'counts': {}, 'bytes': 0, 'where': '', 'paths': [], 'n': n,
            'destructive': verb != 'made', 'lost': 0, 'undone': False, 'by_sk': False, 'kinds': ['cloud'], 'cloud': items,
            'cloud_who': 'mine'}


def plant_group():
    C = ['C:\\Users\\dev\\proj\\n%d.txt' % i for i in range(6)]
    return {'id': 5100, 't0': -3001, 't1': -3000, 'who': {}, 'by': [], 'counts': {'delete': 6}, 'bytes': 0, 'where': 'C:\\Users\\dev\\proj',
            'paths': C, 'n': 6, 'destructive': True, 'lost': 0, 'undone': False, 'by_sk': False}


def cloud_groups():
    # run 13's three lines (n20-room-lines.txt moments 9, 10, 11): made 6, deleted or overwrote 4, made 3, 105 s, 28 s and 24 s old
    return [cgroup(5214, 105, 6, 'made'), cgroup(5232, 28, 4, 'mixed'), cgroup(5236, 24, 3, 'made')]


def scenario(dst, groups):
    shutil.copytree(os.path.join(UI, 'dev', 'scenarios', 'appdata'), dst)
    json.dump({'ok': True, 'groups': groups}, open(os.path.join(dst, 'list.json'), 'w'))
    for gid in (5214, 5232, 5236):
        json.dump({'ok': True, 'cloud': 1, 'not_restored': [], 'steps': [], 'seconds': 0.1}, open(os.path.join(dst, 'undo-%d.json' % gid), 'w'))
    return dst


class World:
    """The stand-in engine on a scenario folder (with a request log) and the real server in front of it."""

    def __init__(self, scn):
        self.dir, self.scn = tempfile.mkdtemp(prefix='sk-roomcloud-'), scn
        self.log = os.path.join(self.dir, 'requests.log')

    def start(self):
        sock = os.path.join(self.dir, 'sk.sock')
        os.environ.update({'SK_SOCK': sock, 'XDG_RUNTIME_DIR': self.dir, 'XDG_STATE_HOME': self.dir})
        os.makedirs(os.path.join(self.dir, 'scriptkitty'), exist_ok=True)
        open(os.path.join(self.dir, 'scriptkitty', 'first-minute-seen'), 'a').close()
        self.engine = (leash.popen if leash else subprocess.Popen)([sys.executable, os.path.join(UI, 'dev', 'fake_engine.py'), '--sock', sock, '--scenario', self.scn,
                                        '--delay', '0.05', '--log', self.log], stdin=subprocess.DEVNULL)
        end = time.time() + 10
        while not os.path.exists(sock):
            need(time.time() < end, 'the stand-in engine did not start')
            time.sleep(0.05)
        if A.old and os.environ.get('SK_ROOMCLOUD_OLD_HOLD'):    # the leftovers test: hold the control run here, its old engine up
            while True:
                time.sleep(3600)
        import server
        self.httpd, self.app, self.url = server.serve(0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def asked(self):
        try:
            return [json.loads(x) for x in open(self.log).read().splitlines() if x.strip()]
        except OSError:
            return []

    def close(self):
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        self.engine.terminate()
        try:
            self.engine.wait(5)
        except Exception:
            self.engine.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def click_at(b, rx, ry):
    box = b.evaluate("(()=>{const c=document.getElementById('room'),r=c.getBoundingClientRect(),d=c.getAttribute('data-room').split(',');"
                     "return [r.left,r.top,r.width/+d[0]]})()")
    x, y = box[0] + rx * box[2], box[1] + ry * box[2]
    for kind in ('mousePressed', 'mouseReleased'):
        b.send('Input.dispatchMouseEvent', {'type': kind, 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})


def attr(b, name):
    return b.evaluate("document.getElementById('room').getAttribute(%s)" % json.dumps(name)) or ''


def nums(s):
    return [float(x) for x in s.split(',')] if s else []


LAYOUT = json.load(open(os.path.join(UI, 'web', 'room', 'room.json')))['layouts']


class Room:
    """A room page in Chromium, over a scenario made from `groups`. `size` is the window: wide (960x540) or tall (405x720)."""

    def __init__(self, tmp, tag, groups, size='wide'):
        self.w = World(scenario(os.path.join(tmp, 'scn-' + tag), groups))
        self.size, self.tmp, self.tag = size, tmp, tag
        self.t0 = time.time()

    def __enter__(self):
        self.w.start()
        self.t0 = time.time()
        self.br = cdp.Browser(os.path.join(self.tmp, 'b-' + self.tag))
        self.b = self.br.__enter__()
        wh = (960, 540) if self.size == 'wide' else (405, 720)
        self.b.send('Emulation.setDeviceMetricsOverride', {'width': wh[0], 'height': wh[1], 'deviceScaleFactor': 1, 'mobile': False})
        self.b.navigate(self.w.url + 'room.html')
        need(self.b.wait_for("!!document.getElementById('room').getAttribute('data-room')", 15), 'the room did not open')
        self.b.pump(1.5)
        return self

    def __exit__(self, *a):
        self.br.__exit__(*a)
        self.w.close()

    def knots(self, ago_list):
        """The x of each knot on the thread, oldest first, in room pixels: what the page says it drew (data-knots), or, for a room
        that does not say, where the times fall on the 24-hour thread (the old room)."""
        got = nums(attr(self.b, 'data-knots'))
        if got:
            return got[-len(ago_list):]
        y = LAYOUT[self.size == 'wide' and 'wide' or 'tall']['yarn']
        now = self.t0
        return [y[0] + round((y[1] - y[0]) * ((now - a) - (now - 86400)) / 86400.0) for a in ago_list]

    def thread_y(self):
        return LAYOUT['wide' if self.size == 'wide' else 'tall']['yarn'][2] - 2

    def pick(self, x):
        """A real click on the thread at x; the said line once the ball has rolled there and the cat has spoken."""
        self.b.evaluate("(()=>{window.__before=%s})()" % SAID)
        click_at(self.b, x, self.thread_y())
        self.b.pump(2.5)
        return self.b.evaluate(SAID)


AGO = [105, 28, 24]


def c_room_cloud_line_has_its_own_undo(tmp):
    g = cloud_groups()
    # the notebook line's own Undo for the middle line: its id and its request
    lst = {'ok': True, 'groups': [dict(x, t0=time.time() + x['t0'], t1=time.time() + x['t1']) for x in g]}
    nb = [words.line(x, time.time()) for x in lst['groups'] if x['id'] == 5232][0]
    need(nb['undo']['can'] and nb['undo']['request'] == {'cmd': 'undo', 'id': 5232}, 'the notebook line has no Undo of id 5232: %s' % nb['undo'])
    with Room(tmp, 'undo', g) as r:
        xs = r.knots(AGO)
        said = r.pick(xs[1])
        print('      selected the middle cloud line; the cat says %r; undo button box %r' % (said, attr(r.b, 'data-undo')), flush=True)
        box = nums(attr(r.b, 'data-undo'))
        need(len(box) == 4, 'a cloud moment is selected and the room offers nothing to tap on it (no Undo button)')
        before = len(r.w.asked())
        click_at(r.b, box[0] + box[2] / 2, box[1] + box[3] / 2)
        need(r.b.wait_for("%s==='It is undone.'" % SAID, 12), 'after the click the cat says %r' % r.b.evaluate(SAID))
        sent = [x for x in r.w.asked()[before:] if x['cmd'] in ('undo', 'back')]
        print('      engine asked: %s' % sent, flush=True)
        need(sent == [{'cmd': 'undo', 'id': 5232}], 'the engine was asked %s, not the notebook line\'s undo of 5232 alone' % sent)
        r.b.pump(2.5)
        need(attr(r.b, 'data-undo') == '', 'the Undo button is still there after the line was put back')


def c_room_close_moments_can_be_picked(tmp):
    for size in ('wide', 'tall'):
        with Room(tmp, 'pick-' + size, cloud_groups(), size) as r:
            xs = r.knots(AGO)
            gaps = [round(b - a, 1) for a, b in zip(xs, xs[1:])]
            print('      %s room: knots at %s (gaps %s)' % (size, xs, gaps), flush=True)
            need(len(xs) == 3 and all(g >= 7 for g in gaps), '%s room: three moments seconds apart sit %s px apart on the thread, a click cannot choose one' % (size, gaps))
            if size == 'wide':
                seen = []
                for x in xs:
                    seen.append(r.pick(x))
                print('      one click on each knot said: %s' % seen, flush=True)
                need(seen == [T6, T4, T3], 'clicks on the three knots picked %s, not each its own line' % seen)


def c_room_cloud_line_is_said(tmp):
    g = [plant_group()] + cloud_groups()
    now = time.time()
    m = moments.model({'ok': True, 'groups': [dict(x, t0=now + x['t0'], t1=now + x['t1']) for x in g]}, now)
    need(any(x['size'] == 'big' and x['open'] for x in m['moments']), 'the premise: the plant is down from the file change')
    with Room(tmp, 'said', g) as r:
        xs = r.knots(AGO)
        newest = r.pick(xs[2])
        print('      plant down; newest cloud line selected, the cat says %r' % newest, flush=True)
        need(newest == T3, 'the cat says %r at the newest cloud line, not %r' % (newest, T3))
        first = r.pick(xs[0])
        print('      oldest cloud line selected, the cat says %r' % first, flush=True)
        need(first == T6, 'the cat says %r at a cloud line, not %r' % (first, T6))
        need('Tap the' not in newest + first, 'the cat sent the person to the plant at a cloud line')


def _hit(a, b, m=0):
    return a[0] < b[0] + b[2] + m and a[0] + a[2] > b[0] - m and a[1] < b[1] + b[3] + m and a[1] + a[3] > b[1] - m


def c_room_cloud_line_not_covered(tmp):
    """n26 (run 14, README findings 126 to 130): the Undo button sat on the end of the cat's line. At the normal and the narrow room,
    each of run 14's three cloud lines selected (with the plant down from a file change, so the cat is on the floor as in run 14's pictures): the line's box and the Undo button's box (and the go-back sign's) do not overlap, and
    the whole line is said. CONTROL: the line where the old layout put it (data-line0, before it keeps clear) overlaps the button."""
    full = {0: T6, 1: T4, 2: T3}
    old_overlaps = 0
    for size in ('wide', 'tall'):
        with Room(tmp, 'cov-' + size, [plant_group()] + cloud_groups(), size) as r:
            xs = r.knots(AGO)
            for i in range(3):
                said = r.pick(xs[i])
                ln, ln0, un, sg = (nums(attr(r.b, k)) for k in ('data-line', 'data-line0', 'data-undo', 'data-sign'))
                need(len(ln) == 4 and len(un) == 4, '%s room, line %d: no line box (%s) or Undo box (%s) reported' % (size, i, ln, un))
                gaps = [_hit(ln, b) for b in (un, sg) if len(b) == 4]
                if len(ln0) == 4 and any(_hit(ln0, b) for b in (un, sg) if len(b) == 4):
                    old_overlaps += 1
                print('      %s room, line %d: said %r; line box %s, undo %s, sign %s; overlap now %s, in the old layout %s' % (
                    size, i, said, ln, un, sg, any(gaps), len(ln0) == 4 and _hit(ln0, un)), flush=True)
                need(not any(gaps), '%s room, line %d: the line box %s overlaps a button (undo %s, sign %s)' % (size, i, ln, un, sg))
                need(said == full[i], '%s room, line %d: the cat says %r, not the whole line %r' % (size, i, said, full[i]))
                need(ln[0] >= 0 and ln[0] + ln[2] <= (240 if size == 'wide' else 135) and ln[1] >= 0, '%s room, line %d: the line is off the room: %s' % (size, i, ln))
    need(old_overlaps > 0, 'control: the old layout never overlapped, so this check cannot tell the fix apart')
    print('      control: the old layout overlapped the button in %d of 6 picks' % old_overlaps, flush=True)


CHECKS = [(NAMES[0], c_room_cloud_line_has_its_own_undo), (NAMES[1], c_room_close_moments_can_be_picked), (NAMES[2], c_room_cloud_line_is_said),
          ('c_room_cloud_line_not_covered', c_room_cloud_line_not_covered)]


def run_all():
    tmp = tempfile.mkdtemp(prefix='sk-roomcloud-run-')
    out = []
    try:
        for name, fn in CHECKS:
            try:
                fn(tmp)
                out.append((name, None))
                print('ok    %s' % name, flush=True)
            except Exception as x:
                msg = '%s: %s' % (type(x).__name__, x)
                out.append((name, msg))
                print(('OLD-FAIL ' if A.old else 'FAIL  ') + '%s: %s' % (name, msg), flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


_OLD_GROUP = []          # the control run's process group, stopped on every way out of this check
try:
    import ctypes
    _prctl = ctypes.CDLL(None, use_errno=True).prctl
except Exception:        # not Linux
    _prctl = None


def _told_when_parent_dies():        # runs in the control run before it starts: SIGTERM to it if this check is killed outright
    if _prctl:
        _prctl(1, signal.SIGTERM)    # PR_SET_PDEATHSIG; its handler then ends its whole group


def _stop_old_group():
    while _OLD_GROUP:
        try:
            os.killpg(_OLD_GROUP.pop(), signal.SIGKILL)
        except OSError:
            pass


def _guard_old_group():
    atexit.register(_stop_old_group)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        prev = signal.getsignal(s)
        if prev == signal.SIG_IGN:
            continue

        def on(sig, frame, prev=prev):
            _stop_old_group()
            if callable(prev):
                prev(sig, frame)
            else:
                signal.signal(sig, signal.SIG_DFL)
                os.kill(os.getpid(), sig)
        signal.signal(s, on)


def main():
    res = run_all()
    if A.old:
        return 0
    bad = [n for n, m in res if m]
    # CONTROL: the room as it was before n25 must fail all three (a check that cannot fail checks nothing)
    old = tempfile.mkdtemp(prefix='sk-oldroom-')
    try:
        tar = subprocess.run(['git', '-C', REPO, 'archive', OLD, 'ui'], capture_output=True)
        if tar.returncode:
            print('FAIL  control: git could not give ui/ of %s: %s' % (OLD, tar.stderr.decode()[:200]))
            bad.append('control')
        else:
            subprocess.run(['tar', '-x', '-C', old], input=tar.stdout, check=True)
            _guard_old_group()
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), '--root', old, '--old'], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                                 preexec_fn=_told_when_parent_dies)
            _OLD_GROUP.append(p.pid)
            timed_out = False
            try:
                out, _ = p.communicate(timeout=OLD_TIMEOUT)
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_old_group()
                try:
                    out, _ = p.communicate(timeout=30)
                except subprocess.TimeoutExpired:
                    out = ''
            _stop_old_group()          # whatever the old tree left in its group when it ended
            print('control (the room as it was at %s):' % OLD)
            for ln in out.splitlines():
                if ln.startswith('OLD-FAIL') or ln.startswith('ok '):
                    print('   ' + ln[:260])
            if timed_out:
                print('FAIL  control: the old room run did not end in %d s; its whole process group was stopped' % OLD_TIMEOUT)
                bad.append('control timeout')
            else:
                for n in NAMES:
                    if ('OLD-FAIL %s' % n) not in out:
                        print('FAIL  control: the old room did not fail %s, so the check cannot tell the fix apart' % n)
                        bad.append('control ' + n)
    finally:
        shutil.rmtree(old, ignore_errors=True)
    print('%d ok, %d FAIL' % (len(CHECKS) - len([n for n in bad if n in dict(CHECKS)]), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
