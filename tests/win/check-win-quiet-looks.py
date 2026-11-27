#!/usr/bin/env python3
"""Windows service: it looks at Windows' list of copies only when something can have changed (finding 170 fix).

Real Windows run 22 (sandbox/winrec/README.md findings 166-170, run-22/trace-service.jsonl): 795 of the service's 815 PowerShell
calls were the copy-list look (Platform.list_shadows, '$m = @{}; Get-CimInstance Win32_ShadowCopy...'), taken on every pass of
the loop once per disk, 0.56 calls a second, 79% of the service's time, while the PC sat quiet. Now Keeper.tick looks at the
first tick, LOOK_EVERY (60 s) after the last look, LOOK_SOON (5 s) after ScriptKitty made or deleted a copy of that disk or
after a look that missed a copy (the second look of finding 92), and make_copy still looks before each copy.

BOUND STATED: over a quiet period (no file changed, no copy made or deleted by anyone), at most 2 looks per disk per minute.
The parent looked about once a second per disk.

REAL: skd/win.py serve() and Keeper (tick, _reconcile, make_copy, the cleared-copy logic, windows_took).
STAND-IN: Windows (tests/win/check-win.py's Fake / check-win-ui.py's UiFake): copies, the list, the System log's Volsnap events.
Checks:
 slow_standin_quiet_minute: the real serve() loop on the slow stand-in (each list and create takes 0.4 s, the clock is the
   wall clock), one disk, nothing happening: the copy-list looks started in 60 s of wall time, after the first copy settled,
   are at most 2.
 quiet_ten_minutes_of_ticks: tick() once a (fake) second for 600 s with nothing happening: at most 2 looks a minute (20).
 hand_delete_still_seen: a copy of ours deleted by hand in the quiet (no Volsnap event) leaves ScriptKitty's list only after
   two looks that both missed it, at least CLEARED_CONFIRM_SECS apart, within LOOK_EVERY + LOOK_SOON + 2 s; counted as gone
   with nobody named (cleared n 1, n_win 0; gone_why not 'windows': the go-back says "what removed it is not known").
 windows_clear_after_our_copy_seen_soon: Windows clears our oldest copy as our new one goes in (with its Volsnap 33): it is
   credited to Windows within 2 * LOOK_SOON + 3 s of the create, not after the slow LOOK_EVERY.
 past_keep_still_pruned: copies past the keep time are still let go in the quiet, within LOOK_EVERY + 2 s.
 two_disks_quiet: two disks (C: and D:, as on VM 118): tick runs without error and within the bound for each disk, and
   after a copy of one disk the two are still looked at together (at most 11 looks in 600 s: c426ef6 took one look a minute
   for each disk on VM 118, run 23, 20 in 10 minutes; it fails this part on the stand-in). Run 23's
   first try of fe720de on the VM died here (TypeError in tick at the second disk, the service exited 1): this case fails
   at fe720de and passes after (tests/win-quiet-looks-control-20261122.txt, its third part).
CONTROL: tests/win-quiet-looks-control-20261122.txt: this file in a tree of the parent d7b88bf fails the three quiet checks
(600 looks in 600 s; 1200 on two disks; 42 in a quiet minute on the slow stand-in); in trees of fe720de and c426ef6 it fails
two_disks_quiet (TypeError; 20 looks after a copy of one disk).
NOT covered: real Windows (run 23 measures PowerShell calls a second and the service's CPU there). Last line: "N ok, M FAIL"."""
import importlib.util, os, shutil, sys, threading, time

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
BOUND = 2                   # looks per disk per minute in a quiet period
LOOK_EVERY = getattr(win, 'LOOK_EVERY', 60.0)
LOOK_SOON = getattr(win, 'LOOK_SOON', win.CLEARED_CONFIRM_SECS)


def check(name, fn):
    try:
        detail = fn()
        print('ok   %s%s' % (name, (': ' + detail) if detail else ''))
        ok_n[0] += 1
    except AssertionError as e:
        print('FAIL %s: %s' % (name, e))
        fail_n[0] += 1


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def counted(plat):
    """Wraps the fake's list_shadows: plat.looks gets the fake time of each look."""
    plat.looks = []
    orig = plat.list_shadows

    def lst(vol):
        plat.looks.append(plat.clock)
        return orig(vol)
    plat.list_shadows = lst
    return plat


def rig(case):
    plat, k, cli, root, out, vol = cw.mk(case)
    plat.now = lambda: plat.clock          # the clock moves only when the check moves it
    counted(plat)
    cw.wr(os.path.join(root, 'a.txt'), b'A0')
    k.scan()
    k.tick()                               # the first copy
    return plat, k, root, k.volumes()[0]


def run_ticks(plat, k, secs, until=None):
    """tick() once a fake second for secs; -> the second `until()` first held, or None."""
    for n in range(int(secs)):
        plat.clock += 1.0
        k.tick()
        if until and until():
            return n + 1
    return None


def c_quiet_ticks():
    plat, k, root, vol = rig('quiet-ticks')
    run_ticks(plat, k, 20)                  # the first copy's own follow-up looks settle
    n0 = len(plat.looks)
    run_ticks(plat, k, 600)
    n = len(plat.looks) - n0
    need(n <= BOUND * 10, '%d looks at the list in 600 quiet seconds (bound %d)' % (n, BOUND * 10))
    return '%d looks in 600 quiet seconds, %.1f a minute (bound %d a minute)' % (n, n / 10.0, BOUND)


def c_hand_delete():
    plat, k, root, vol = rig('quiet-hand')
    plat.clock += 1.0
    cw.wr(os.path.join(root, 'a.txt'), b'A1')
    cw.ev(plat, k, (win.MODIFIED, os.path.join(root, 'a.txt')))
    plat.clock += 100
    k.tick()                                # a second copy, so the hand-deleted one is not the only one
    run_ticks(plat, k, 30)
    ours = k.reg.ours(vol)
    need(len(ours) >= 2, 'our copies: %r' % ours)
    victim = ours[0]['id']
    t_del = plat.clock
    shutil.rmtree(plat.live.pop(victim), ignore_errors=True)        # vssadmin delete shadows /shadow={id}: no Volsnap event
    n0 = len(plat.looks)
    took = run_ticks(plat, k, LOOK_EVERY + LOOK_SOON + 2,
                     until=lambda: victim not in {s['id'] for s in k.reg.ours(vol)})
    looks = [t for t in plat.looks[n0:]]
    need(took is not None, 'the copy deleted by hand was still in our list %d s later (looks %r)'
         % (LOOK_EVERY + LOOK_SOON + 2, [round(t - t_del) for t in looks]))
    need(len(looks) >= 2 and looks[-1] - looks[0] >= win.CLEARED_CONFIRM_SECS,
         'it left our list after looks at %r s (two looks %s s apart are needed)' % ([round(t - t_del, 1) for t in looks],
                                                                                    win.CLEARED_CONFIRM_SECS))
    cl = k.reg.cleared().get(vol) or {}
    need(cl.get('n') == 1 and not cl.get('n_win'), 'cleared record %r' % cl)
    need(k.reg.gone_why(victim) != 'windows', 'gone_why %r' % k.reg.gone_why(victim))
    words = win.shadow_gone_why(k.reg.gone_why(victim))
    need('not known' in words, words)
    return 'left our list %d s after the delete, looks at %s s; cleared %r; "%s"' % (
        took, [round(t - t_del, 1) for t in looks], {x: cl.get(x) for x in ('n', 'n_win')}, words)


def c_windows_clear_after_create():
    plat, k, root, vol = rig('quiet-wclear')
    run_ticks(plat, k, 30)
    oldest = k.reg.ours(vol)[0]['id']
    real_create = plat.create_shadow
    box = {}

    def create(v):
        r = real_create(v)
        if r[0] and oldest in plat.live:
            plat.windows_clear(oldest)          # Windows makes room for the new copy: Volsnap 33 for the oldest
            box['t'] = plat.clock
        return r
    plat.create_shadow = create
    cw.wr(os.path.join(root, 'a.txt'), b'A2')
    cw.ev(plat, k, (win.MODIFIED, os.path.join(root, 'a.txt')))
    plat.clock += 100
    k.tick()                                    # the copy is due: make_copy looks, creates; Windows clears the oldest
    need('t' in box, 'no copy was made')
    took = run_ticks(plat, k, 2 * LOOK_SOON + 3, until=lambda: oldest not in {s['id'] for s in k.reg.ours(vol)})
    need(took is not None, 'the copy Windows cleared was still in our list %d s after our create' % (2 * LOOK_SOON + 3))
    cl = k.reg.cleared().get(vol) or {}
    need(cl.get('n') == 1 and cl.get('n_win') == 1 and k.reg.gone_why(oldest) == 'windows',
         'cleared %r, gone_why %r' % (cl, k.reg.gone_why(oldest)))
    return 'credited to Windows %d s after our create; cleared %r' % (took, {x: cl.get(x) for x in ('n', 'n_win')})


def c_past_keep():
    plat, k, root, vol = rig('quiet-keep')
    for i in range(3):
        plat.clock += 1.0
        cw.wr(os.path.join(root, 'a.txt'), b'K%d' % i)
        cw.ev(plat, k, (win.MODIFIED, os.path.join(root, 'a.txt')))
        plat.clock += 100
        k.tick()
    run_ticks(plat, k, 30)
    n_before = len(k.reg.ours(vol))
    need(n_before >= 3, 'our copies %d' % n_before)
    k.cfg.keep = 50.0                            # every copy but the newest is now past the keep time
    took = run_ticks(plat, k, LOOK_EVERY + 2, until=lambda: len(k.reg.ours(vol)) == 1)
    need(took is not None, 'copies past the keep time still kept after %d s: %d' % (LOOK_EVERY + 2, len(k.reg.ours(vol))))
    return '%d copies -> 1, %d s into the quiet' % (n_before, took)


def c_two_disks():
    """Two disks (C:\\Users and D:\\, as on VM 118): run 23's first try died at the second disk (fe720de: `due`, the list of
    disks to look at, was overwritten by the copy-is-due flag of the first disk: TypeError, the service exited with 1)."""
    plat, k, cli, root, out, vol = cw.mk('quiet-two')
    base = os.path.dirname(vol)
    vold = os.path.join(base, 'vold')
    os.makedirs(os.path.join(vold, 'data'))
    plat.volume_of = lambda path: vold if os.path.abspath(path).startswith(vold) else vol
    k.cfg.roots = [root, os.path.join(vold, 'data')]
    plat.now = lambda: plat.clock
    counted(plat)
    cw.wr(os.path.join(root, 'a.txt'), b'A0')
    cw.wr(os.path.join(vold, 'data', 'd.txt'), b'D0')
    k.scan()
    disks = k.volumes()
    need(len(disks) == 2, 'disks %r' % disks)
    try:
        k.tick()                               # the first copy of each disk
        run_ticks(plat, k, 20)
        n0 = len(plat.looks)
        run_ticks(plat, k, 600)
    except Exception as e:
        raise AssertionError('tick raised %s: %s' % (e.__class__.__name__, e))
    n = len(plat.looks) - n0
    made = {d: len(k.reg.ours(d)) for d in disks}
    need(all(made.values()), 'copies of each disk: %r' % made)
    need(n <= BOUND * 10 * len(disks), '%d looks in 600 quiet seconds on 2 disks (bound %d)' % (n, BOUND * 10 * len(disks)))
    # one look serves both disks: a copy of one disk (its own look in make_copy) must not set the two apart (run 23: 20 looks
    # in a quiet 10 minutes on VM 118's C: and D: with c426ef6, one a minute for each)
    plat.clock += 1.0
    cw.wr(os.path.join(root, 'a.txt'), b'A1')
    cw.ev(plat, k, (win.MODIFIED, os.path.join(root, 'a.txt')))
    plat.clock += 100
    k.tick()                                    # a copy of the first disk only
    run_ticks(plat, k, 20)
    n1 = len(plat.looks)
    run_ticks(plat, k, 600)
    n2 = len(plat.looks) - n1
    need(n2 <= 11, 'after a copy of one disk: %d looks in 600 quiet seconds on 2 disks (one look a minute serves both: 11 '
         'at most)' % n2)
    return ('%d looks in 600 quiet seconds on 2 disks, and %d in the 600 after a copy of one disk (one look serves both), '
            'copies %r' % (n, n2, sorted(made.values())))


# --- the real serve() loop on the slow stand-in
SLOW = 0.4


class SlowFake(ui.UiFake):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calls, self._clk = [], threading.Lock()

    def now(self):
        return time.time()

    def list_shadows(self, vol):
        with self._clk:
            self.calls.append(('list', time.time()))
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
        time.sleep(SLOW)
        return super().delete_shadow(sid)

    def watch(self, root, put, stop):
        stop.wait()


def c_slow_standin():
    plat, k0, v0, cli0, pa, pb, folder = ui.mk('quiet-slow')
    plat.__class__ = SlowFake
    SlowFake.__init__(plat, plat.vol, plat._state, plat.shadir, users=plat.users)
    cw.wr(os.path.join(pa, 'docs', 'a.txt'), b'A0' * 50)
    cfg = win.Config(roots=[os.path.join(plat.vol, 'Users')], state=plat._state)
    ks = []

    class Keeper(win.Keeper):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            ks.append(self)
    real_keeper = win.Keeper
    win.Keeper = Keeper
    try:
        threading.Thread(target=win.serve, args=(plat, cfg), daemon=True).start()
        end = time.time() + 60
        while time.time() < end and not (ks and plat.live and os.path.exists(os.path.join(folder, 'view.json'))):
            time.sleep(0.05)
        need(ks and plat.live, 'the service did not start or made no first copy')
        disks = len(ks[0].volumes())
        time.sleep(LOOK_SOON + 3 * SLOW + 2)     # the first copy's follow-up look settles
        t0 = time.time()
        time.sleep(60.0)
        with plat._clk:
            looks = [c for c in plat.calls if c[0] == 'list' and t0 <= c[1] < t0 + 60.0]
            other = [c[0] for c in plat.calls if c[0] != 'list' and t0 <= c[1] < t0 + 60.0]
    finally:
        win.Keeper = real_keeper
    need(len(looks) <= BOUND * disks, '%d copy-list looks started in a quiet minute on %d disk(s) (bound %d a disk); other '
         'calls %r' % (len(looks), disks, BOUND, other))
    return '%d copy-list looks in a quiet minute on %d disk(s) (bound %d a disk), other calls %r' % (len(looks), disks, BOUND, other)


check('quiet_ten_minutes_of_ticks: at most %d looks a minute while nothing happens' % BOUND, c_quiet_ticks)
check('hand_delete_still_seen: a copy deleted by hand in the quiet leaves our list after two looks, nobody named', c_hand_delete)
check('windows_clear_after_our_copy_seen_soon: Windows clearing our oldest as our copy goes in is seen within seconds',
      c_windows_clear_after_create)
check('past_keep_still_pruned: copies past the keep time still go in the quiet', c_past_keep)
check('two_disks_quiet: two disks tick without error, at most %d looks a disk a minute' % BOUND, c_two_disks)
check('slow_standin_quiet_minute: the real serve() loop on the slow stand-in looks at most %d times a disk in a quiet minute'
      % BOUND, c_slow_standin)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
