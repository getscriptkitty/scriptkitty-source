#!/usr/bin/env python3
"""The window's Undo of a save that renames `<name>.tmp` over the person's file (examiner finding 4, 2026-11-16), and the
window's view after a put-back that Windows reports with a REMOVED of the file (findings 1 and 2), with the window's
fakes (check-win-ui.py). Before the fix, Views.undo tested every path of the line for a system file, `from` included, so
the Undo of essay.txt.tmp -> essay.txt said "That is one of the system's own files" and left the agent's version."""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cwu', os.path.join(HERE, 'check-win-ui.py'))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
win, cw, words = u.win, u.cw, u.words
need = cw.need


def diary(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def save_by_rename(case, made_in_burst):
    plat, k, v, cli, pa, pb, folder = u.mk(case)
    f, tmp = os.path.join(pa, 'essay.txt'), os.path.join(pa, 'essay.txt.tmp')
    if not made_in_burst:
        cw.wr(f, b'MY ESSAY')
        k.scan()
        k.tick()
        plat.clock += 120
    else:
        k.scan()
        k.tick()
        plat.clock += 120
        cw.wr(f, b'MY ESSAY')
        u.ev(plat, k, (win.ADDED, f))
        plat.clock += 1
    cw.wr(tmp, b'agent rewrite')
    os.replace(tmp, f)
    u.ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp), (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, f))
    v.pump(force=True)
    return plat, k, v, pa, f


def c_saverename_undo_from_window():
    """The window's Undo (no administrator) of the one 'replace' line puts the person's essay back, both for a file that
    was there before and for one made in the same burst (race run 6's shape)."""
    for burst in (False, True):
        plat, k, v, pa, f = save_by_rename('saverename-%s' % burst, burst)
        ln = [x for x in diary(plat) if x['op'] in ('replace', 'rename')][-1]
        need(str(ln.get('from', '')).endswith('.tmp'), 'burst=%s: the line has no .tmp from: %s' % (burst, ln))
        r = v.undo(pa, ln['n'])
        need(r.get('ok') and cw.rd(f) == b'MY ESSAY', 'burst=%s: Undo of the save-by-rename: %s; essay.txt is %r' % (
            burst, {kk: r.get(kk) for kk in ('ok', 'restored', 'say')}, cw.rd(f)))
        need("system's own" not in json.dumps(r), 'burst=%s: the reply still calls it a system file: %s' % (burst, r.get('say')))


def c_system_file_still_refused():
    """CONTROL: a line whose own path is a helper file (*.tmp) is still refused from the window."""
    plat, k, v, cli, pa, pb, folder = u.mk('saverename-system')
    f = os.path.join(pa, 'draft.tmp')
    cw.wr(f, b'OLD')
    k.scan()
    k.tick()
    plat.clock += 120
    os.remove(f)
    u.ev(plat, k, (win.REMOVED, f))
    ln = [x for x in diary(plat) if x['op'] == 'delete' and x['path'] == f]
    need(ln, 'no delete line for the temp file')
    r = v.undo(pa, ln[-1]['n'])
    need(not r.get('ok') and "system's own" in (r.get('say') or ''), 'a system file was not refused: %s' % r)


def c_window_after_putback_removed():
    """Findings 1 and 2 through the window: `sk undo` puts GOOD-ORIGINAL back, Windows reports the rename-over with a
    REMOVED first; the window lists no new destructive change, and no Undo the window offers writes the wreck back."""
    plat, k, v, cli, pa, pb, folder = u.mk('saverename-putback-removed')
    f = os.path.join(pa, 'notes.txt')
    cw.wr(f, b'GOOD-ORIGINAL')
    k.scan()
    k.tick()
    plat.clock += 120
    with open(f, 'r+b') as h:
        h.write(b'JUNK-JUNK-JUNK')
    u.ev(plat, k, (win.MODIFIED, f))
    v.pump(force=True)
    n = [x for x in diary(plat) if x['op'] == 'change' and x['path'] == f][-1]['n']
    plat.clock += 5
    need(cli.undo(n) == 0 and cw.rd(f) == b'GOOD-ORIGINAL', 'sk undo did not put GOOD-ORIGINAL back: %r' % cw.rd(f))
    back = [x for x in diary(plat) if x['op'] == 'back' and x['path'] == f][-1]
    tmp = os.path.join(pa, '.sk-back-notes.txt-%d' % back['mark'])
    plat.clock += 0.01
    u.ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp), (win.REMOVED, f), (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, f))
    plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
    k.tick()
    v.pump(force=True)
    later = [x for x in diary(plat) if x['n'] > back['n'] and x['op'] not in ('back', 'note')]
    for x in later:
        plat.clock += 60
        v.undo(pa, x['n'])
    groups = u.read_view(folder)['list']['groups']
    lost = [g for g in groups if g.get('lost') and not g.get('undone')]
    need(not later and not lost and cw.rd(f) == b'GOOD-ORIGINAL',
         'after the put-back: new lines %s, groups claiming a loss %s, notes.txt %r' % (
             [(x['n'], x['op']) for x in later], [g['id'] for g in lost], cw.rd(f)))


def _save_real_order(case, content=b'MY ESSAY\r\nline two, the person\'s own\r\n'):
    """Real run 7 case 4's order for an editor's save (c4-events.txt): Created essay.txt.tmp, Changed it, Deleted
    essay.txt, Renamed essay.txt.tmp -> essay.txt, all in one batch. -> plat, k, v, pa, f, content"""
    plat, k, v, cli, pa, pb, folder = u.mk(case)
    f, tmp = os.path.join(pa, 'essay.txt'), os.path.join(pa, 'essay.txt.tmp')
    cw.wr(f, content)
    k.scan()
    k.tick()
    plat.clock += 120
    cw.wr(tmp, b'the agent rewrote it')
    os.replace(tmp, f)
    u.ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp), (win.REMOVED, f), (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, f))
    plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
    k.tick()
    v.pump(force=True)
    return plat, k, v, pa, f, content


def c_save_real_order_is_one_replace():
    """Run 7 finding 74: the save in Windows' real order is ONE 'replace' line from essay.txt.tmp (no 'delete' + 'rename'),
    and its window Undo, as the person (no administrator), puts their earlier essay back byte for byte."""
    plat, k, v, pa, f, mine = _save_real_order('saverename-real-order')
    lines = [x for x in diary(plat) if x.get('path') == f and x['op'] not in ('note',)]
    ops = [x['op'] for x in lines]
    need(ops == ['replace'] and str(lines[0].get('from', '')).endswith('essay.txt.tmp'),
         'the save is not one replace line from the .tmp: %s' % [(x['op'], x.get('from')) for x in lines])
    r = v.undo(pa, lines[0]['n'])
    need(r.get('ok') and cw.rd(f) == mine, 'window Undo of the save: %s; essay.txt is %r' % (
        {kk: r.get(kk) for kk in ('ok', 'restored', 'say')}, cw.rd(f)))


def c_real_delete_is_still_a_delete():
    """A real delete with no rename after it is still a 'delete': the file gone (written at once), and the file there
    again because a new one was made at that name (written when the ADDED comes, or when HOLD_SECS pass with nothing)."""
    plat, k, v, cli, pa, pb, folder = u.mk('saverename-real-delete')
    f, g, h = (os.path.join(pa, n) for n in ('gone.txt', 'again.txt', 'quiet.txt'))
    for p in (f, g, h):
        cw.wr(p, b'OLD ' + p.encode())
    k.scan()
    k.tick()
    plat.clock += 120
    os.remove(f)
    u.ev(plat, k, (win.REMOVED, f))
    need([x['op'] for x in diary(plat) if x.get('path') == f] == ['delete'], 'gone.txt: %s' % [x['op'] for x in diary(plat) if x.get('path') == f])
    os.remove(g)
    cw.wr(g, b'NEW')
    u.ev(plat, k, (win.REMOVED, g), (win.ADDED, g))
    need([x['op'] for x in diary(plat) if x.get('path') == g][:1] == ['delete'], 'again.txt: %s' % [x['op'] for x in diary(plat) if x.get('path') == g])
    os.remove(h)
    cw.wr(h, b'NEW')                          # made again with its ADDED lost: only the time ends the hold
    u.ev(plat, k, (win.REMOVED, h))
    plat.clock += getattr(k, 'HOLD_SECS', 5) + 1
    k.tick()
    need([x['op'] for x in diary(plat) if x.get('path') == h] == ['delete'], 'quiet.txt: %s' % [x['op'] for x in diary(plat) if x.get('path') == h])
    d = [x for x in diary(plat) if x.get('path') == g and x['op'] == 'delete'][0]
    plat.clock += 60
    os.remove(g)
    r = v.undo(pa, d['n'])
    need(r.get('ok') and cw.rd(g) == b'OLD ' + g.encode(), 'the delete\'s Undo: %s, %r' % (r.get('say'), cw.rd(g)))


def c_control_without_fold():
    """CONTROL: with the hold only for our own put-back (as before this fix) the real order gives 'delete' + 'rename'."""
    def old_hold(self, path, t):
        if not self.plat.exists(path) or self.plat.isdir(path):
            return False
        for ln in reversed(self._tail()):
            if ln.get('op') == 'back' and str(ln.get('path', '')).lower() == path.lower():
                if abs(t - float(ln.get('t') or 0)) < self.PUTBACK_SECS:
                    self.held_rm[path] = (t, self.plat.now())
                    return True
                return False
        return False
    with u.Patch(win.Keeper, '_hold_removed', old_hold):
        try:
            c_save_real_order_is_one_replace()
        except AssertionError as e:
            print('      control failed as it should: %s' % str(e)[:200])
            return
    raise AssertionError('CONTROL: without the fold the save was still one replace line')


CHECKS = [('finding 4: the window\'s Undo of a save that renames a .tmp over the person\'s file puts it back, no administrator',
           c_saverename_undo_from_window),
          ('CONTROL: a change whose own path is a system file is still refused from the window', c_system_file_still_refused),
          ('findings 1+2 in the window: after sk undo and a REMOVED-first rename-over, no new line, no loss, no Undo writes the wreck back',
           c_window_after_putback_removed),
          ('run 7 finding 74: an editor\'s save in Windows\' real order (REMOVED, then the .tmp renamed over) is one replace line; its window Undo puts the essay back byte for byte',
           c_save_real_order_is_one_replace),
          ('run 7 finding 74: a real delete with no rename after it is still a delete (gone, made again, or quiet past the hold)', c_real_delete_is_still_a_delete),
          ('CONTROL: without the fold the real-order save is a delete + rename pair and the check fails', c_control_without_fold)]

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
