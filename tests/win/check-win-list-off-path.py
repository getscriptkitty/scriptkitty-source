#!/usr/bin/env python3
"""Windows service: a slow look at Windows' list of copies does not hold make_copy or tick (W41: the list off the hot path).

Real Windows runs 26 to 28 (sandbox/winrec/README.md (209), (213); finding 202): the service's loop waited on the look
(Platform.list_shadows), 0.3 s to 29 s and once 300 s, and while it waited no change was written down and no ask of the
window was read. make_copy looked first, every time, and tick looked for every disk. LOOK_TIMEOUT (40 s) bounds one look,
but the loop still stood still for all of it. Now the look runs on a thread of its own (Keeper._look_start), the loop waits
for it at most LIST_WAIT a tick (under LIST_STALL), a look that answers later is judged at a later tick, once, and make_copy
takes the last list that answered (LIST_TTL), else waits for a new one within that bound, else goes on with the last list
that answered. What that can get wrong, and how each is held, is in Keeper.make_copy's docstring.

REAL: skd/win.py Keeper (make_copy, tick, _reconcile, the look's thread), copies_safe_to_delete.
STAND-IN: Windows (tests/win/check-win.py's Fake), whose list_shadows sleeps SLOW s (past LIST_STALL) when slowed.
Checks:
 make_copy_within_budget: with the list slow, make_copy returns within LIST_STALL and makes the copy (main: it waits SLOW).
 tick_within_budget: with the list slow, a look due and a copy due, tick returns within LIST_STALL and the copy is made
   (main: it waits for tick's look and make_copy's, 2 * SLOW).
 stale_prune_takes_no_restore_point: at the cap with the list slow, our oldest is deleted by the last list that answered;
   a restore point made after that list stays (deleting a copy takes only OLDER copies with it), and so does our newer copy.
 stale_gone_copy_fails_closed: our oldest, deleted by hand after the last list that answered, is still in that list; at the
   cap its delete fails and no look answers in time: no copy is made ("could not make room"), and the copy is not taken
   out of our list as room made; once looks answer again, two of them take it out (finding 92) and a copy is made.
 late_look_judged_once: a slow look that answers after the loop stopped waiting is judged at the next tick, once: the copy
   it missed stays in our list until a SECOND look, CLEARED_CONFIRM_SECS later, misses it too; it is counted cleared once.
CONTROL: on main (make_copy and tick wait for the look) the three *_within_budget / stale_* timing parts FAIL (SLOW s and
more each); late_look_judged_once fails there too (each tick waits for its own look, so the second look comes a tick early).
Last line: "N ok, M FAIL".
"""
import importlib.util, os, shutil, sys, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_win_list_off_path_cw', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win = cw.win
ok_n, fail_n = [0], [0]
BUDGET = getattr(win, 'LIST_STALL', 3.0)     # the most the loop may stand still for one look (main has no such bound)
SLOW = BUDGET + 3.0                          # a look that answers well past it


def check(name, fn):
    try:
        detail = fn()
        print('ok   %s%s' % (name, (': ' + detail) if detail else ''), flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL %s: %s%s' % (name, '' if isinstance(e, AssertionError) else e.__class__.__name__ + ': ', e), flush=True)
        fail_n[0] += 1


need = cw.need


class SlowList(cw.Fake):
    delay = 0.0

    def list_shadows(self, vol):
        if self.delay:
            time.sleep(self.delay)
        return [{'id': i, 'device': d, 'vol': self.vol, 'volname': '\\\\?\\volume{fake}\\', 't': float(n)}
                for n, (i, d) in enumerate(list(self.live.items()))]


def drain(k):
    """Waits for a look still running on its own thread (none on main: there every look is waited for)."""
    th = getattr(k, '_look_thr', None)
    if th is not None:
        th.join(SLOW + 10)


def timed(fn):
    t0 = time.time()
    r = fn()
    return r, time.time() - t0


def rig(case, n=1):
    """n copies of ours on a quiet disk, then one fast look that lists them all (the last list that answered)."""
    plat, k, cli, root, out, vol = cw.mk(case)
    plat.__class__ = SlowList
    a = os.path.join(root, 'a.txt')
    cw.wr(a, b'A0')
    k.scan()
    k.tick()                                     # the first copy
    for i in range(1, n):
        plat.clock += 100
        cw.wr(a, b'A%d' % i)
        cw.ev(plat, k, (win.MODIFIED, a))
        ent, why = k.make_copy(vol)
        need(ent, 'setup: copy %d not made: %s' % (i + 1, why))
    plat.clock += getattr(win, 'LOOK_EVERY', 60.0) + 1
    k.tick()                                     # a look that lists every copy
    drain(k)
    k.tick()
    ours = [s['id'] for s in k.reg.ours(vol)]
    need(len(ours) == n and all(i in plat.live for i in ours), 'setup: ours %r, live %r' % (ours, list(plat.live)))
    return plat, k, root, vol, a, ours


def c_make_copy_budget():
    plat, k, root, vol, a, ours = rig('lo-make')
    plat.delay = SLOW
    plat.clock += 100
    (ent, why), secs = timed(lambda: k.make_copy(vol))
    drain(k)
    need(secs <= BUDGET, 'make_copy took %.1f s with the list %.0f s slow (budget %.1f s)' % (secs, SLOW, BUDGET))
    need(ent and ent['id'] in plat.live, 'no copy made: %r' % why)
    return 'returned in %.2f s (list %.0f s, budget %.1f s), copy made' % (secs, SLOW, BUDGET)


def c_tick_budget():
    plat, k, root, vol, a, ours = rig('lo-tick')
    plat.delay = SLOW
    cw.wr(a, b'A9')
    cw.ev(plat, k, (win.MODIFIED, a))           # a change since the newest copy: a copy is due
    plat.clock += max(getattr(win, 'LOOK_EVERY', 60.0), k.cfg.interval) + 1      # and a look
    _, secs = timed(k.tick)
    drain(k)
    made = [s['id'] for s in k.reg.ours(vol)]
    need(secs <= BUDGET, 'tick took %.1f s with the list %.0f s slow (budget %.1f s)' % (secs, SLOW, BUDGET))
    need(len(made) == 2 and made[-1] in plat.live, 'the copy due was not made: ours %r' % made)
    return 'returned in %.2f s (list %.0f s, budget %.1f s), copy made' % (secs, SLOW, BUDGET)


def c_stale_prune():
    plat, k, root, vol, a, ours = rig('lo-prune', n=2)
    rp = '{FAKE-RP01}'
    d = os.path.join(plat.shadir, 'rp01')
    os.makedirs(d)
    plat.live[rp] = d                            # a restore point made after the last list that answered: newer than ours
    k.cfg.cap = 2
    plat.delay = SLOW
    plat.clock += 100
    (ent, why), secs = timed(lambda: k.make_copy(vol))
    drain(k)
    need(secs <= BUDGET, 'make_copy took %.1f s with the list %.0f s slow (budget %.1f s)' % (secs, SLOW, BUDGET))
    need(ent, 'no copy made: %r' % why)
    need(rp in plat.live, 'the restore point went with our oldest: live %r' % list(plat.live))
    need(ours[0] not in plat.live and ours[1] in plat.live, 'not exactly our oldest deleted: ours %r, live %r' % (ours, list(plat.live)))
    now = [s['id'] for s in k.reg.ours(vol)]
    need(now == [ours[1], ent['id']], 'our list %r' % now)
    return 'in %.2f s: our oldest deleted, our newer copy and the restore point stay, the new copy made' % secs


def c_stale_gone():
    plat, k, root, vol, a, ours = rig('lo-gone', n=2)
    shutil.rmtree(plat.live.pop(ours[0]), ignore_errors=True)     # deleted by hand after the last list that answered
    k.cfg.cap = 2
    plat.delay = SLOW
    plat.clock += 100
    (ent, why), secs = timed(lambda: k.make_copy(vol))
    need(secs <= BUDGET, 'make_copy took %.1f s with the list %.0f s slow (budget %.1f s)' % (secs, SLOW, BUDGET))
    need(ent is None and 'could not make room' in why, 'a copy was made or no reason: %r %r' % (ent, why))
    need(list(plat.live) == [ours[1]], 'copies were made or deleted: live %r' % list(plat.live))
    need([s['id'] for s in k.reg.ours(vol)] == ours, 'our list changed on a look that did not answer: %r' % k.reg.ours(vol))
    drain(k)
    plat.delay = 0.0
    for _ in range(int(2 * win.CLEARED_CONFIRM_SECS) + 4):       # the looks answer again: two of them, apart, clear it
        plat.clock += 1.0
        k.tick()
        drain(k)
    now = [s['id'] for s in k.reg.ours(vol)]
    need(now == [ours[1]], 'the copy deleted by hand is still in our list after looks answered: %r' % now)
    plat.clock += 100
    ent2, why2 = k.make_copy(vol)
    need(ent2, 'no copy once the list answered: %r' % why2)
    return 'in %.2f s: refused (%s); the copy left our list after two looks; then a copy was made' % (secs, why[:40])


def c_late_once():
    plat, k, root, vol, a, ours = rig('lo-once', n=2)
    shutil.rmtree(plat.live.pop(ours[0]), ignore_errors=True)
    plat.delay = SLOW
    plat.clock += getattr(win, 'LOOK_EVERY', 60.0) + 1
    _, s1 = timed(k.tick)                          # look 1 starts, does not answer in time
    drain(k)                                       # look 1 answers (it misses ours[0])
    plat.delay = 0.0
    plat.clock += 1.0
    k.tick()                                       # look 1 judged now: missed once
    still1 = ours[0] in {s['id'] for s in k.reg.ours(vol)}
    plat.clock += win.CLEARED_CONFIRM_SECS + 1
    plat.delay = SLOW
    _, s2 = timed(k.tick)                          # look 2 starts, does not answer in time; look 1 must not count again
    still2 = ours[0] in {s['id'] for s in k.reg.ours(vol)}
    drain(k)
    plat.delay = 0.0
    plat.clock += 1.0
    k.tick()                                       # look 2 judged: missed twice, apart: cleared
    gone = ours[0] not in {s['id'] for s in k.reg.ours(vol)}
    cl = k.reg.cleared().get(vol) or {}
    need(s1 <= BUDGET and s2 <= BUDGET, 'ticks took %.1f s and %.1f s (budget %.1f s)' % (s1, s2, BUDGET))
    need(still1, 'one late look took the copy out of our list')
    need(still2, 'the late look was judged twice: the copy left our list with only one look missing it')
    need(gone, 'two looks missed the copy and it is still in our list')
    need(cl.get('n') == 1, 'cleared record %r (counted once: n 1)' % cl)
    return 'ticks %.2f s and %.2f s; kept after one look, cleared after the second, counted once' % (s1, s2)


check('make_copy_within_budget: a slow list does not hold make_copy past LIST_STALL', c_make_copy_budget)
check('tick_within_budget: a slow list does not hold tick past LIST_STALL, and the copy due is made', c_tick_budget)
check('stale_prune_takes_no_restore_point: pruning by the last list that answered takes only our oldest', c_stale_prune)
check('stale_gone_copy_fails_closed: a copy gone since the last list: its failed delete makes no room and no copy',
      c_stale_gone)
check('late_look_judged_once: a look that answers late is judged once, at the next tick', c_late_once)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.stdout.flush()
os._exit(1 if fail_n[0] else 0)
