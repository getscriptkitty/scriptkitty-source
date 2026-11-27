#!/usr/bin/env python3
"""Examiner findings 3 and 6 (2026-11-16, exam/VERDICT-windows-milestone), on the Pi with the repo's fakes
(tests/win/check-win-ui.py): the Windows go-back leaves new files and says so without "Not everything is back", and one
put-back is one card in the notebook. Nothing here touches Windows. Each check is run a second time with the fix cut
out and must FAIL there (CONTROLS).
Run: python3 tests/win/check-win-exam2.py"""
import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cwu', os.path.join(HERE, 'check-win-ui.py'))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
win, cw, words, need = u.win, u.cw, u.words, u.need


def goback_world(case):
    plat, k, v, cli, pa, pb, folder = u.mk(case)
    old, new = os.path.join(pa, 'essay.docx'), os.path.join(pa, 'agent-notes.md')
    cw.wr(old, b'MY ESSAY')
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 30
    os.remove(old)
    u.ev(plat, k, (win.REMOVED, old))
    plat.clock += 1
    cw.wr(new, b'agent')
    u.ev(plat, k, (win.ADDED, new))
    v.pump(force=True)
    return plat, k, v, pa, folder, old, new, t0


def c_goback_leaves_new_file_and_says_so():
    plat, k, v, pa, folder, old, new, t0 = goback_world('exam2-goback-new')
    r = v.back_ask(pa, {'t': t0})
    need(r.get('ok') is True and not r.get('not_restored'), 'reply %s' % {x: r.get(x) for x in ('ok', 'restored', 'not_restored')})
    need(cw.rd(old) == b'MY ESSAY', 'essay.docx is %r, not byte for byte' % cw.rd(old))
    need(cw.rd(new) == b'agent', 'agent-notes.md is not left as it is: %r' % cw.rd(new))
    rep = words.report(r, 'back')
    text = json.dumps(rep, ensure_ascii=False)
    need(rep['outcome'] == 'back_with_notes', 'outcome %s' % rep['outcome'])
    need('Not everything is back' not in text and 'could not be put back' not in text, 'says not everything is back: %s' % text[:300])
    need(not rep['left_out'], 'left_out %s' % rep['left_out'])
    said = ' '.join(x['sentence']['text'] for x in rep['left_alone'])
    need('agent-notes.md' in said and 'left as it is' in said, 'left alone words: %r' % said)
    need(rep['head']['text'].startswith('Put back 1 file'), 'head %r' % rep['head']['text'])


def c_card_says_left_as_they_are_on_windows_only():
    g = [{'id': 1, 't0': 100.0, 't1': 100.0, 'counts': {'delete': 1}, 'destructive': True, 'paths': ['x']}]
    win_txt = ' '.join(s['text'] for s in words.back_preview(g, 50.0, now=200.0, leave_system=True)['sentences'])
    lin_txt = ' '.join(s['text'] for s in words.back_preview(g, 50.0, now=200.0)['sentences'])
    need('are left as they are.' in win_txt and 'taken away' not in win_txt, 'windows card: %r' % win_txt)
    need('taken away and kept' in lin_txt and 'left as they are' not in lin_txt, 'linux card: %r' % lin_txt)


def world_many(case, n):
    plat, k, v, cli, pa, pb, folder = u.mk(case)
    d = os.path.join(pa, 'demo')
    paths = [os.path.join(d, 'f%04d.txt' % i) for i in range(n)]
    for p in paths:
        cw.wr(p, b'DATA%d' % len(p))
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 30
    for p in paths:
        os.remove(p)
    u.ev(plat, k, *[(win.REMOVED, p) for p in paths])
    plat.clock += 60
    v.pump(force=True)
    return plat, k, v, pa, folder, d, paths, t0


def cards_after_goback(case, n):
    plat, k, v, pa, folder, d, paths, t0 = world_many(case, n)
    r = v.back_ask(pa, {'t': t0})
    need(r.get('ok') is True and r.get('restored') == n, 'restored %s of %d: %s' % (r.get('restored'), n, r.get('not_restored')))
    plat.clock += 2
    # the events Windows sends for the put-back itself are ours (as in the other checks), so the card is the diary's own `back` lines
    v.pump(force=True)
    groups = u.read_view(folder)['list']['groups']
    sk = [g for g in groups if g.get('by_sk')]
    tl = [x for x in words.timeline(groups, now=plat.now()) if x.get('row') == 'line' and x.get('kind') == 'putback']
    backs = [x for x in k.diary.read() if x.get('op') == 'back']
    return sk, tl, backs, d, plat, groups


def check_one_card(case, n):
    sk, tl, backs, d, plat, groups = cards_after_goback(case, n)
    need(len(backs) >= n, 'the diary keeps a line per file: %d' % len(backs))
    need(len(sk) == 1 and len(tl) == 1, '%d put-back cards in the view, %d in the notebook (want 1)' % (len(sk), len(tl)))
    text = tl[0]['sentence']['text']
    need(text == 'I put back %s files in %s.' % (words.num(n), d.replace('/', '\\')), 'card says %r' % text)
    need('changed' not in text, text)
    need(tl[0]['undo']['can'] is False, 'a put-back card has no Undo of its own here')


def c_one_goback_is_one_card_10_files():
    check_one_card('exam2-cards10', 10)


def c_one_goback_is_one_card_2000_files():
    check_one_card('exam2-cards2000', 2000)


def c_card_has_plain_count_when_no_shared_folder():
    g = {'id': 5, 't0': 1.0, 't1': 2.0, 'counts': {'change': 3}, 'by_sk': True, 'put_back': 3, 'where': '', 'n': 3, 'paths': []}
    ln = words.line(g, now=10.0)
    need(ln['sentence']['text'] == 'I put back 3 files.', ln['sentence']['text'])
    g.update(put_back=1, where='D:\\demo\\todo.txt', counts={'change': 1})
    need(words.line(g, now=10.0)['sentence']['text'] == 'I put back 1 file: D:\\demo\\todo.txt.', 'one file')


def c_headline_counts_only_real_undos():
    def big(i, **kw):
        g = {'id': i, 't0': 100.0, 't1': 100.0, 'counts': {'delete': 1}, 'destructive': True, 'undone': False, 'paths': ['x']}
        g.update(kw)
        return g
    st = {'watching': True}
    allu = words.headline(st, [big(1), big(2)], [], now=200.0)['sentence']['text']
    need(allu.endswith('each one has an Undo.'), allu)
    cl = big(3, cloud=[{'host': 'h', 'path': '/p', 'verb': 'deleted'}], cloud_who='other', kinds=['cloud'], counts={})
    mixed = words.headline(st, [big(1), cl], [], now=200.0)['sentence']['text']
    need('each one has' not in mixed and '1 of them has an Undo' in mixed, 'a line with no Undo is counted: %r' % mixed)


CHECKS = [('go-back to a time before an agent made a file: essay.docx back byte for byte, agent-notes.md left and said so, never "Not everything is back" (finding 3)',
           c_goback_leaves_new_file_and_says_so),
          ('the go-back card says new files are "left as they are" on Windows and keeps "taken away and kept" for the engines that do it (finding 3)',
           c_card_says_left_as_they_are_on_windows_only),
          ('one go-back of 10 files is ONE card: "I put back 10 files in <folder>.", no "changed" (finding 6)', c_one_goback_is_one_card_10_files),
          ('one go-back of 2000 files is ONE card (finding 6)', c_one_goback_is_one_card_2000_files),
          ('a put-back card names the folder when the files share one, a plain count otherwise (finding 6)', c_card_has_plain_count_when_no_shared_folder),
          ('the headline says "each one has an Undo" only for lines that have one (finding 6)', c_headline_counts_only_real_undos)]


def controls():
    """Each fix cut out must make its check fail."""
    outs = []
    # fix 3 (engine): new files back in not_restored, as before
    orig = win.Views._left_new
    win.Views._left_new = staticmethod(lambda paths: None)
    try:
        c_goback_leaves_new_file_and_says_so()
        outs.append('finding 3 engine control did NOT fail')
    except AssertionError:
        pass
    finally:
        win.Views._left_new = orig
    # fix 6: fold cut out (every back line its own group)
    orig_gap = win.BACK_GAP
    win.BACK_GAP = -1.0
    try:
        c_one_goback_is_one_card_10_files()
        outs.append('finding 6 fold control did NOT fail')
    except AssertionError:
        pass
    finally:
        win.BACK_GAP = orig_gap
    return outs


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
    left = controls()
    for m in left:
        print('FAIL  CONTROL: ' + m)
        bad += 1
    if not left:
        print('ok    CONTROLS: each fix cut out makes its check fail')
        ok += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
