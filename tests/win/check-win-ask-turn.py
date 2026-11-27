#!/usr/bin/env python3
"""Windows service: the window's asks get a turn between the long steps of a tick (run 22).

Real Windows run 21 (sandbox/winrec/README.md finding 162): the window's go-back answered in 178 s, of which the put-back was
13.1 s. Run 22 (finding 166 on) traced the service: its loop reads the window's asks only in Views.pump, after a whole tick,
and a tick is PowerShell calls (Windows' list of copies, once per disk; a copy when one is due: another list and a create),
0.3 s to 29 s each on the VM; 31 of 35 stack samples in a go-back's wait sat in Platform._ps. Now serve() sets
Keeper.between to Views.asks_now, and tick calls it before each of those calls.

REAL: skd/win.py serve() (the loop, as the service runs it), Keeper.tick / make_copy, Views (asks, answers).
STAND-IN: Windows (tests/win/check-win-ui.py's UiFake), with each list of copies and each create taking 0.4 s, and a
watcher that sees nothing.
Checks (an ask is left while a list of copies is running, as when the go-back is pressed mid-tick, and a copy is due):
 mark_waits_for_one_call_only: the window's bookmark ask is answered before any other PowerShell-like call starts (it
   waits only for the one running when it came).
 preview_waits_for_one_call_only: the same for the preview (a dry `back`).
 back_waits_for_one_call_only: the same for the go-back itself, which then put its file back.
 copies_still_made: the copy that was due is still made in the same tick (the asks do not take its turn away).
 room_recheck_waits_for_one_call_only (finding 173): make_copy deletes our oldest to make room, the delete fails, and an
   ask left while it ran is answered before the look that checks whether the copy is still there starts.
 keep_prune_waits_for_one_delete_only (finding 173): with 3 or more of our copies past the keep time, an ask left while
   tick's first prune delete runs is answered before the next delete (or any other call) starts.
CONTROL: tests/win-ask-turn-control-20261122.txt: the parent (no turn) fails the three *_waits_* checks. The two finding
173 checks: tests/win-ask-turn-prune-control-20261122.txt (the tree of the parent, adb9e20, fails both)."""
import importlib.util, json, os, sys, threading, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, cw = ui.win, ui.cw
ok_n, fail_n = [0], [0]
SLOW = 0.4


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


class SlowFake(ui.UiFake):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calls, self.drop, self._clk = [], None, threading.Lock()
        self.drop_del, self.fail_del = None, 0

    def list_shadows(self, vol):
        with self._clk:
            self.calls.append(('list', time.time()))
            d, self.drop = self.drop, None
        if d:
            d()             # the window leaves its ask while this look runs
        time.sleep(SLOW)
        return super().list_shadows(vol)

    def create_shadow(self, vol):
        with self._clk:
            self.calls.append(('create', time.time()))
        time.sleep(SLOW)
        return super().create_shadow(vol)

    def delete_shadow(self, sid):
        with self._clk:
            self.calls.append(('delete', time.time()))
            d, self.drop_del = self.drop_del, None
            fail, self.fail_del = self.fail_del, max(0, self.fail_del - 1)
        if d:
            d()             # the window leaves its ask while this delete runs
        time.sleep(SLOW)
        if fail:
            return False, 'refused by the stand-in'
        return super().delete_shadow(sid)

    def watch(self, root, put, stop):
        stop.wait()


KS = []


class Keeper(win.Keeper):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        KS.append(self)


plat, k0, v0, cli0, pa, pb, folder = ui.mk('ask-turn')
plat.__class__ = SlowFake
SlowFake.__init__(plat, plat.vol, plat._state, plat.shadir, users=plat.users)
plat.clock = time.time() - 600
cw.wr(os.path.join(pa, 'docs', 'a.txt'), b'A0' * 50)
cfg = win.Config(roots=[os.path.join(plat.vol, 'Users')], state=plat._state, interval=0.0)
win.Keeper = Keeper
threading.Thread(target=win.serve, args=(plat, cfg), daemon=True).start()
end = time.time() + 60
while time.time() < end and not (KS and os.path.exists(os.path.join(folder, 'view.json'))):
    time.sleep(0.05)
if not KS:
    print('FAIL the service did not start')
    sys.exit(1)
K = KS[0]
time.sleep(2 * SLOW + 1.5)          # past the first tick


def ask_mid_tick(body, name, on='list', arm=None):
    """Leaves `body` as an ask while a list of copies runs (a copy then due), or while a delete runs (on='delete');
    `arm` is called once the hook is set; -> (calls started while it waited, secs, the answer)."""
    aid = 'turn%s%d' % (name, int(time.time() * 1000) % 100000000)
    box = {}

    def drop():
        for vol in K.volumes():
            K.dirty[vol] = True          # a change since the last copy: a copy is due in this tick
        p = os.path.join(folder, 'ask', aid + '.json')
        with open(p + '.tmp', 'w') as f:
            json.dump(dict(body, ask=aid), f)
        os.replace(p + '.tmp', p)
        box['t'] = time.time()
    if on == 'delete':
        plat.drop_del = drop
    else:
        plat.drop = drop
    if arm:
        arm()
    # the service looks at the list only when one is due (skd/win.py LOOK_EVERY, finding 170 fix): make one due now, as
    # when the slow interval has run out, so the ask is left while a look runs (a tree without _next_look looks every tick);
    # again and again until the ask is left: a look already running when this began sets the next one late
    want = os.path.join(folder, 'answers', aid + '.json')
    end = time.time() + 60
    while time.time() < end and not os.path.exists(want):
        if 't' not in box:
            getattr(K, '_next_look', {}).clear()
        time.sleep(0.01)
    if not os.path.exists(want) or 't' not in box:
        return None, None, None
    t_ans = os.stat(want).st_mtime      # when the service wrote it (polling adds up to 10 ms)
    with plat._clk:
        during = [c for c in plat.calls if box['t'] < c[1] < t_ans]
    with open(want) as f:
        ans = json.load(f)
    return during, round(t_ans - box['t'], 2), ans


time.sleep(3 * SLOW)
during, secs, ans = ask_mid_tick({'cmd': 'mark'}, 'm')
check('mark_waits_for_one_call_only: the bookmark ask left during a look at the copies is answered before any other such '
      'call starts', during == [] and bool(ans and ans.get('ok')),
      'calls started while it waited: %s; %s s; answer %s' % ([c[0] for c in during or []], secs, ans))
n_copies = len(plat.live)
T = plat.now() - 300
during, secs, ans = ask_mid_tick({'cmd': 'back', 't': T, 'dry': True}, 'p')
check('preview_waits_for_one_call_only: the preview ask is answered before any other such call starts',
      during == [] and bool(ans and ans.get('dry')),
      'calls started while it waited: %s; %s s; answer ok=%s dry=%s' % ([c[0] for c in during or []], secs,
                                                                       (ans or {}).get('ok'), (ans or {}).get('dry')))
os.remove(os.path.join(pa, 'docs', 'a.txt'))
K.handle([(win.REMOVED, os.path.join(pa, 'docs', 'a.txt'), plat.now())])
time.sleep(3 * SLOW)
during, secs, ans = ask_mid_tick({'cmd': 'back', 't': T}, 'b')
check('back_waits_for_one_call_only: the go-back ask is answered before any other such call starts, and a.txt is back',
      during == [] and bool(ans and ans.get('restored') == 1) and os.path.exists(os.path.join(pa, 'docs', 'a.txt')),
      'calls started while it waited: %s; %s s; restored %s' % ([c[0] for c in during or []], secs, (ans or {}).get('restored')))
time.sleep(4 * SLOW + 1.5)
check('copies_still_made: the copies due in those ticks were made', len(plat.live) > n_copies,
      'copies %d before the preview, %d now' % (n_copies, len(plat.live)))


# finding 173: the deletes in tick (copies past the keep time) and the look after a failed delete in make_copy
def ours_n():
    return sum(len(K.reg.ours(v)) for v in K.volumes())


def set_dirty():
    for vol in K.volumes():
        K.dirty[vol] = True


# make_copy: our oldest is deleted to make room, the delete fails, then the look that checks it is still there
time.sleep(3 * SLOW)
n0 = ours_n()
K.cfg.cap = max(1, n0)


def arm_room():
    plat.fail_del = 1
    set_dirty()


during, secs, ans = ask_mid_tick({'cmd': 'mark'}, 'r', on='delete', arm=arm_room)
check("room_recheck_waits_for_one_call_only: an ask left while make_copy's failed delete runs is answered before the "
      "look after it starts", during == [] and bool(ans and ans.get('ok')),
      'our copies %d, cap %d; calls started while it waited: %s; %s s; answer ok=%s' % (
          n0, K.cfg.cap, [c[0] for c in during or []], secs, (ans or {}).get('ok')))
K.cfg.cap = win.CAP
plat.fail_del = 0
end = time.time() + 40
while time.time() < end and ours_n() < 4:      # copies to prune: the newest stays, so 3 or more past the keep time
    set_dirty()
    time.sleep(SLOW)
n1 = ours_n()
time.sleep(3 * SLOW)


def arm_keep():
    K.cfg.keep = 0.0             # every copy but the newest is now past the keep time


during, secs, ans = ask_mid_tick({'cmd': 'mark'}, 'k', on='delete', arm=arm_keep)
time.sleep(3 * SLOW + 1.5)
K.cfg.keep = win.KEEP_SECS
check("keep_prune_waits_for_one_delete_only: an ask left while tick's first prune delete runs is answered before the "
      "next delete or any other call starts", n1 >= 4 and during == [] and bool(ans and ans.get('ok')),
      'our copies %d before, %d after; calls started while it waited: %s; %s s; answer ok=%s' % (
          n1, ours_n(), [c[0] for c in during or []], secs, (ans or {}).get('ok')))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.stdout.flush()
os._exit(1 if fail_n[0] else 0)
