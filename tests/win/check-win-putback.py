#!/usr/bin/env python3
"""Our own put-back is not written up again as a change of the person's (the stray b.txt line, defect 5).

What the Windows watcher sees of a go-back of ours: the old version written to `.sk-back-<name>-<mark>` beside the
file, then renamed onto it. Before the fix that rename was diaried as a 'replace' of the person's, so right after an
undo the window listed an unexplained change of the file just put back. Fakes only (check-win.py's Fake platform)."""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, ev, need = cw.win, cw.mk, cw.wr, cw.rd, cw.ev, cw.need


def lines(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def undo_inplace(case):
    """b.txt edited in place after a shadow copy, then undone: returns the world and the back line."""
    plat, k, cli, root, out, vol = mk(case)
    b = os.path.join(root, 'b.txt')
    wr(b, b'B-ORIGINAL')
    k.scan()
    k.tick()
    plat.clock += 120
    with open(b, 'r+b') as f:
        f.write(b'B-CHANGED!')
    ev(plat, k, (win.MODIFIED, b))
    n = [x for x in lines(plat) if x['op'] == 'change' and x['path'] == b][-1]['n']
    plat.clock += 5
    rc = cli.undo(n)
    need(rc == 0, 'undo exit %s: %s' % (rc, out))
    need(rd(b) == b'B-ORIGINAL', 'b.txt not back: %r' % rd(b))
    back = [x for x in lines(plat) if x['op'] == 'back' and x['path'] == b]
    need(back, 'no back line for b.txt')
    return plat, k, cli, root, b, back[-1]


def deliver_restore_events(plat, k, path, mark, existed=True, split=False):
    """The events the real watcher gets for our restore: the temporary name made, then renamed onto the file. When the
    file was there at put-back time, Windows reports the rename-over as a REMOVED of it just before the rename pair (real
    run 6, n5-diary.txt n=2964..2967: a delete line 0.0 s after the back line for exactly the 4 paths that existed; the
    2 deleted files got none). split=True: the REMOVED comes in one batch and the rename pair in the next."""
    tmp = os.path.join(os.path.dirname(path), '.sk-back-%s-%d' % (os.path.basename(path), mark))
    plat.clock += 1
    first = [(win.ADDED, tmp), (win.MODIFIED, tmp)] + ([(win.REMOVED, path)] if existed else [])
    pair = [(win.RENAMED_OLD, tmp), (win.RENAMED_NEW, path)]
    if split:
        ev(plat, k, *first)
        plat.clock += 0.5
        k.tick()
        ev(plat, k, *pair)
    else:
        ev(plat, k, *(first + pair))


def c_no_stray_line():
    plat, k, cli, root, b, back = undo_inplace('putback-echo')
    need(back.get('mark'), 'the back line carries no mark: %s' % back)
    deliver_restore_events(plat, k, b, back['mark'])
    after = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
    need(not after, 'our own put-back was diaried again as: %s' % [(x['op'], x['n']) for x in after])
    # the file is still known: a real delete of it afterwards keeps it, as for any file
    plat.clock += 30
    os.remove(b)
    ev(plat, k, (win.REMOVED, b))
    dl = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b and x['op'] == 'delete']
    need(dl, 'a delete after the put-back was not diaried')
    need(dl[-1]['kept'].get('how') not in (None, 'none'), 'the delete after the put-back kept nothing: %s' % dl[-1]['kept'])


def c_control_unfixed():
    """CONTROL: with the recognition turned off, the same events do write the stray line (the check can fail)."""
    plat, k, cli, root, b, back = undo_inplace('putback-control')
    k._our_putback = lambda *a: False
    deliver_restore_events(plat, k, b, back['mark'])
    after = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
    need(after, 'control: without the fix no stray line appeared, so this check proves nothing')


def c_foreign_sk_back_name():
    """A `.sk-back-` name with no go-back of ours behind it (wrong mark, or another file's name) is still diaried."""
    plat, k, cli, root, b, back = undo_inplace('putback-foreign')
    deliver_restore_events(plat, k, b, back['mark'] + 7)
    after = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
    need(after, 'a rename from a .sk-back- name with no matching go-back went unrecorded')
    c = os.path.join(root, 'c.txt')
    wr(c, b'C')
    tmp = os.path.join(root, '.sk-back-b.txt-%d' % back['mark'])
    wr(tmp, b'X')
    os.replace(tmp, c)
    n0 = lines(plat)[-1]['n']
    ev(plat, k, (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, c))
    need([x for x in lines(plat) if x['n'] > n0 and x['path'] == c], "b.txt's go-back name renamed onto c.txt went unrecorded")


def c_old_putback_is_not_ours():
    """The same name and mark long after the go-back (past the time limit) is diaried as usual."""
    plat, k, cli, root, b, back = undo_inplace('putback-late')
    plat.clock += k.PUTBACK_SECS + 60
    deliver_restore_events(plat, k, b, back['mark'])
    after = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
    need(after, 'a rename long after the go-back was taken for ours')


def c_putback_removed_writes_nothing():
    """Finding 1 (exam 2026-11-16): the REMOVED Windows reports for our rename-over writes no 'change' and no 'delete'
    line, in one batch or split over two; the file stays known, so the person's later delete of it is kept as usual."""
    for split in (False, True):
        plat, k, cli, root, b, back = undo_inplace('putback-removed-%s' % split)
        deliver_restore_events(plat, k, b, back['mark'], existed=True, split=split)
        plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
        k.tick()
        after = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
        need(not after, 'split=%s: the REMOVED of our own rename-over was diaried as: %s' % (
            split, [(x['op'], (x.get('kept') or {}).get('how')) for x in after]))
        need(not getattr(k, 'held_rm', None), 'split=%s: a REMOVED is still held after the put-back: %s' % (split, k.held_rm))
        need(rd(b) == b'B-ORIGINAL', 'split=%s: b.txt is %r' % (split, rd(b)))
        plat.clock += 30
        os.remove(b)
        ev(plat, k, (win.REMOVED, b))
        dl = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b and x['op'] == 'delete']
        need(dl, 'split=%s: the person\'s delete after the put-back was not diaried at once' % split)


def c_putback_removed_no_junk_undo():
    """Finding 2: after `sk undo` put B-ORIGINAL back, no new line for the file exists whose Undo could write the wreck
    (B-CHANGED!) back; every line after the back line is tried, and the file stays B-ORIGINAL."""
    plat, k, cli, root, b, back = undo_inplace('putback-removed-junk')
    deliver_restore_events(plat, k, b, back['mark'], existed=True)
    plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
    k.tick()
    later = [x for x in lines(plat) if x['n'] > back['n'] and x['op'] not in ('back', 'note')]
    for x in later:                 # none when the fix holds; without it, this says what that line's Undo does
        plat.clock += 60
        cli.undo(x['n'])
    need(rd(b) == b'B-ORIGINAL' and not later, 'new lines after the put-back: %s; b.txt after their Undo: %r' % (
        [(x['n'], x['op'], os.path.basename(x['path'])) for x in later], rd(b)))


def c_held_removed_is_the_persons_delete():
    """CONTROL for the hold: a REMOVED of a just-put-back file with no put-back rename behind it (the person deleted it,
    something put another file there) is still written as the person's delete, with its own time, once HOLD_SECS pass;
    and at once when another event about the file comes first."""
    plat, k, cli, root, b, back = undo_inplace('putback-held-flush')
    deliver_restore_events(plat, k, b, back['mark'], existed=False)      # the put-back lands; nothing held
    t_rm = plat.now()
    k.handle([(win.REMOVED, b, t_rm)])        # b.txt is there again (not ours), so the REMOVED is held for a moment
    need(b in k.held_rm, 'the REMOVED of a just-put-back path that exists was not held: %s' % k.held_rm)
    plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
    k.tick()
    dl = [x for x in lines(plat) if x['n'] > back['n'] and x['path'] == b and x['op'] == 'delete']
    need(dl and abs(dl[-1]['t'] - t_rm) < 0.01, 'the held REMOVED was not written as a delete with its own time: %s' % dl)
    need(not k.held_rm, 'still held: %s' % k.held_rm)
    # a second one, resolved by the next event about the file rather than by the clock
    plat2, k2, cli2, root2, b2, back2 = undo_inplace('putback-held-flush2')
    deliver_restore_events(plat2, k2, b2, back2['mark'], existed=False)
    ev(plat2, k2, (win.REMOVED, b2))
    need(b2 in k2.held_rm, 'not held: %s' % k2.held_rm)
    ev(plat2, k2, (win.MODIFIED, b2))
    ops = [x['op'] for x in lines(plat2) if x['n'] > back2['n'] and x['path'] == b2]
    need(ops[:1] == ['delete'], 'the held REMOVED was not written before the next event about the file: %s' % ops)


def c_control_removed_unfixed():
    """CONTROL: with the hold turned off, the REMOVED before our rename writes the 'delete' (the check can fail)."""
    plat, k, cli, root, b, back = undo_inplace('putback-removed-control')
    k._hold_removed = lambda *a: False
    deliver_restore_events(plat, k, b, back['mark'], existed=True)
    ops = [x['op'] for x in lines(plat) if x['n'] > back['n'] and x['path'] == b]
    need('delete' in ops, 'control: without the hold no delete line appeared, so the check proves nothing: %s' % ops)


CHECKS = [('finding 1: the REMOVED of our own rename-over writes no change or delete line (one batch or two)',
           c_putback_removed_writes_nothing),
          ('finding 2: after sk undo, no new line whose Undo could write the wreck back',
           c_putback_removed_no_junk_undo),
          ('a held REMOVED with no put-back rename behind it is the person\'s delete (by time, or by the next event)',
           c_held_removed_is_the_persons_delete),
          ('CONTROL: with the hold off, the REMOVED before our rename writes a delete line', c_control_removed_unfixed),
          ('our own put-back (temporary name renamed onto the file) writes no change line; the file stays known',
           c_no_stray_line),
          ('CONTROL: with the recognition off the same events write the stray line', c_control_unfixed),
          ('a .sk-back- name with the wrong mark, or onto another file, is still diaried', c_foreign_sk_back_name),
          ('the same rename long after the go-back is diaried', c_old_putback_is_not_ours)]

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
