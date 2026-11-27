#!/usr/bin/env python3
"""Item 11's race on the Pi, replayed with check-win.py's fakes (real run 4, findings 48 and 49).

The shape: a file is made and kept in a shadow copy; later it is overwritten in place and deleted within ms, and the
overwrite's event is read after the file is gone (so it writes no line). The keeper's hard link IS the file, so it holds
the overwrite. Before the fix a put-back of the delete wrote the overwrite back and said it was all back.
Checks: overwrite_then_delete_gives_original, overwrite_then_replace_gives_original, go_back_alone_gives_original, putback_verifies_what_it_wrote,
race_diary_counts_after_t0; each with a control that fails without the fix."""
import importlib.util
import json
import os
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
cw, win, words = ui.cw, ui.win, ui.words
rd, wr, need = cw.rd, cw.wr, cw.need
racediary = load('race_diary', os.path.join(HERE, 'race-diary.py'))

ORIG = b'the original, line by line\n' * 37          # 1036 bytes
JUNK = b'junk, 32 bytes, the overwrite.\n'          # what race-existing.ps1 writes over it


def lines(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def world(case, how='changed', same_size=False, shadow='kept', twice=False):
    """how: 'changed' (create + the creating write's change line, as on the real run), 'created' (a create line only),
    'scanned' (known from the first walk only, no last-write time). shadow: 'kept', 'gone-before' (Windows removed the
    copy before the delete; still in our registry), 'none-after' (no copy made after the file was written).
    -> (plat, k, v, cli, folder, path, T0, the delete line, out)"""
    plat, k, v, _cli, pa, pb, folder = ui.mk(case)
    out = []
    cli = win.Cli(k, say=out.append)
    f = os.path.join(pa, 'race2', 'd003_07.txt')
    wr(f, ORIG)
    if how == 'scanned':
        k.scan()
    else:
        ui.ev(plat, k, (win.ADDED, f))
        if how == 'changed':
            ui.ev(plat, k, (win.MODIFIED, f))
    if twice:                     # a second write within the coalesce time: no line, but seen
        plat.clock += 0.1
        with open(f, 'ab') as fh:
            fh.write(b'+')
        ui.ev(plat, k, (win.MODIFIED, f))
    want = rd(f)
    plat.clock += 60
    if shadow != 'none-after':
        sh, why = k.make_copy(plat.vol)
        need(sh, 'no fake shadow copy: %s' % why)
        if shadow == 'gone-before':
            plat.delete_shadow(sh['id'])
    plat.clock += 60
    T0 = plat.now()
    time.sleep(0.003)             # the overwrite's last-write time is later than the original's
    with open(f, 'r+b') as fh:
        fh.truncate(0)
        fh.write(ORIG.upper() if same_size else JUNK)
    os.remove(f)
    plat.clock += 0.003
    ui.ev(plat, k, (win.MODIFIED, f), (win.REMOVED, f))       # read after the fact: the file is already gone
    dl = [x for x in lines(plat) if x['op'] == 'delete' and x['path'] == f]
    need(len(dl) == 1, 'delete lines: %s' % dl)
    v.pump(force=True)            # the service knows the people (Views.users): the window's calls take the profile folder
    return plat, k, v, cli, pa, f, T0, dl[0], out, want


def unfixed():
    """The keeper as it was: the delete keeps the link and writes no late line."""
    return ui.Patch(win.Keeper, '_late_check', lambda self, path, t, kept, size: (size, kept, {}))


def must_fail(fn, patch, what):
    with patch:
        try:
            fn()
        except AssertionError:
            return
    raise AssertionError('CONTROL did not fail (%s): the check proves nothing' % what)


VARIANTS = [('changed', False), ('changed', True), ('created', False), ('scanned', False), ('scanned', True)]


def c_overwrite_then_delete_gives_original():
    for how, same in VARIANTS:
        tag = '%s%s' % (how, '-same-size' if same else '')
        plat, k, v, cli, folder, f, T0, dl, out, want = world('otd-' + tag, how, same)
        late = [x for x in lines(plat) if x['op'] == 'change' and x.get('late')]
        need(len(late) == 1 and late[0]['n'] == dl['n'] - 1 and late[0].get('when') == 'unknown',
             '%s: no late change line before the delete: %s' % (tag, lines(plat)[-3:]))
        need(dl['kept'].get('how') == 'shadow' and dl['kept'].get('newer', {}).get('how') == 'link',
             '%s: the delete is not kept from the shadow: %s' % (tag, dl['kept']))
        need(dl['size'] == (len(ORIG) if same else len(JUNK)), '%s: the delete line size is not the link\'s: %s' % (tag, dl['size']))
        rc = cli.undo(dl['n'])                      # the line undo (sk undo N)
        need(rc == 0 and rd(f) == want, '%s: line undo exit %s, file %r: %s' % (tag, rc, (rd(f) or b'')[:20], out))
        # the window's undo of the same line, on its own, in a fresh world
        plat, k, v, cli, folder, f, T0, dl, out, want = world('otdw-' + tag, how, same)
        r = v.undo(folder, dl['n'])
        need(r.get('ok') is True and r.get('restored') == 1 and rd(f) == want, '%s: window undo %s, file %r' % (tag, r, (rd(f) or b'')[:20]))
        need(words.report(r, 'undo')['outcome'] == 'all_back', '%s: words %s' % (tag, words.report(r, 'undo')['outcome']))
    # no false late line: a plain delete, a file written twice within the coalesce time (one line) then deleted, and a
    # file a go-back of ours removes (its back line has size 0 and keeps nothing) whose delete the watcher then sees
    for case, twice in (('plain', False), ('twice', True), ('removed-by-go-back', False)):
        plat, k, v, _c, pa, pb, folder = ui.mk('otd-' + case)
        f = os.path.join(pa, 'p.txt')
        wr(f, ORIG)
        ui.ev(plat, k, (win.ADDED, f), (win.MODIFIED, f))
        if twice:
            plat.clock += 0.1
            with open(f, 'ab') as fh:
                fh.write(b'+')
            ui.ev(plat, k, (win.MODIFIED, f))
        plat.clock += 60
        k.make_copy(plat.vol)
        if case == 'removed-by-go-back':
            k._log('back', f, plat.now(), 0, {'how': 'none', 'why': 'a file this go-back removes: put back by an earlier go-back'},
                   undid=1)
        os.remove(f)
        ui.ev(plat, k, (win.REMOVED, f))
        ls = lines(plat)
        need(not any(x.get('late') for x in ls) and ls[-1]['kept'].get('how') == 'link',
             '%s: a delete with no late change was taken for one: %s' % (case, ls[-2:]))


def c_overwrite_then_delete_control():
    must_fail(c_overwrite_then_delete_gives_original, unfixed(), 'the delete keeps the link as before')


def c_go_back_alone_gives_original():
    for how, same in VARIANTS:
        tag = '%s%s' % (how, '-same-size' if same else '')
        plat, k, v, cli, folder, f, T0, dl, out, want = world('gb-' + tag, how, same)
        rc = cli.back_to(T0)                        # sk back, on its own (no line undo before it)
        need(rc == 0 and rd(f) == want, '%s: go-back exit %s, file %r: %s' % (tag, rc, (rd(f) or b'')[:20], out))
        plat, k, v, cli, folder, f, T0, dl, out, want = world('gbw-' + tag, how, same)
        r = v.back_ask(folder, {'t': T0})
        need(r.get('ok') is True and r.get('restored') == 1 and rd(f) == want, '%s: window go-back %s' % (tag, r))
    # the matching shadow copy gone after the delete: named, not claimed
    plat, k, v, cli, folder, f, T0, dl, out, want = world('gb-gone-after')
    k.reg.update(lambda cur: [])
    r = v.back_ask(folder, {'t': T0})
    need(r.get('ok') is False and any('shadow copy that held it is gone' in x['why'] for x in r['not_restored']),
         'a gone shadow copy: %s' % r)


def c_go_back_alone_control():
    must_fail(c_go_back_alone_gives_original, unfixed(), 'the delete keeps the link as before')


REPL = b'the replacement, written beside it\n' * 9


def world_replace(case, mode='replace', how='changed', same_size=False, shadow='kept', order='modified-first', overwrite=True):
    """The delete world with a rename-over (mode 'replace': race-existing.ps1 -Mode replace) or a plain rename (mode 'rename')
    in place of the delete. The original is overwritten in place, then the file is moved over by a replacement made long before
    (replace) or moved away to another name (rename). order: 'modified-first' = the overwrite's MODIFIED event is read first,
    when the name already holds the replacement (a replace line from Keeper._seen_file, the real order); 'rename-only' = only the
    rename's events are read (Keeper._renamed_file). overwrite=False: no overwrite, a plain replace (nothing late).
    -> (plat, k, v, cli, folder, path, T0, the replace or rename line, out, the original, the late lines)"""
    plat, k, v, _cli, pa, pb, folder = ui.mk(case)
    out = []
    cli = win.Cli(k, say=out.append)
    f = os.path.join(pa, 'race2r', 'd003_07.txt')
    new = f + '.new' if mode == 'replace' else os.path.join(pa, 'race2r', 'moved_07.txt')
    wr(f, ORIG)
    if mode == 'replace':
        wr(new, REPL)
    if how == 'scanned':
        k.scan()
    else:
        for x in ((f, new) if mode == 'replace' else (f,)):
            ui.ev(plat, k, (win.ADDED, x))
            if how == 'changed':
                ui.ev(plat, k, (win.MODIFIED, x))
    want = rd(f)
    plat.clock += 60
    if shadow != 'none-after':
        sh, why = k.make_copy(plat.vol)
        need(sh, 'no fake shadow copy: %s' % why)
        if shadow == 'gone-before':
            plat.delete_shadow(sh['id'])
    plat.clock += 60
    T0 = plat.now()
    time.sleep(0.003)
    if overwrite:
        with open(f, 'r+b') as fh:
            fh.truncate(0)
            fh.write(ORIG.upper() if same_size else JUNK)
    if mode == 'replace':
        os.replace(new, f)
    else:
        os.rename(f, new)
    plat.clock += 0.003
    mv = [(win.RENAMED_OLD, new if mode == 'replace' else f), (win.RENAMED_NEW, f if mode == 'replace' else new)]
    # 'removed-first': the order real Windows reports a rename-over (run 7 case 4, c4-events.txt): a REMOVED of the
    # target just before the RENAMED pair (finding 74; Keeper folds it into the one replace line)
    pre = [(win.MODIFIED, f)] if order in ('modified-first', 'removed-first') and overwrite else []
    if order == 'removed-first' and mode == 'replace':
        pre.append((win.REMOVED, f))
    ui.ev(plat, k, *(pre + mv))
    ls = lines(plat)
    op = 'replace' if mode == 'replace' else 'rename'
    rl = [x for x in ls if x['op'] == 'replace' and x['path'] == f] if mode == 'replace' else [
        x for x in ls if x['op'] == 'rename' and x['path'] == new]
    need(len(rl) == 1, '%s lines: %s' % (op, ls[-4:]))
    need(order != 'removed-first' or not [x for x in ls if x['op'] == 'delete' and x['path'] == f],
         'the REMOVED of a rename-over was written as a delete: %s' % [(x['n'], x['op']) for x in ls[-4:]])
    v.pump(force=True)
    return plat, k, v, cli, pa, f, T0, rl[0], out, want, [x for x in ls if x['op'] == 'change' and x.get('late')]


RVARIANTS = [('replace', 'changed', False, 'modified-first'), ('replace', 'changed', True, 'modified-first'),
             ('replace', 'created', False, 'modified-first'), ('replace', 'scanned', False, 'modified-first'),
             ('replace', 'scanned', True, 'modified-first'), ('replace', 'changed', False, 'rename-only'),
             ('replace', 'scanned', False, 'rename-only'), ('rename', 'changed', False, 'modified-first'),
             ('rename', 'scanned', False, 'modified-first'),
             ('replace', 'changed', False, 'removed-first'), ('replace', 'scanned', True, 'removed-first'),
             ('replace', 'created', False, 'removed-first')]


def c_overwrite_then_replace_gives_original(variants=None, parts=('undo', 'window', 'back')):
    """parts: 'undo' = the diary's late line and the line undo (sk undo N); 'window' = the window's undo of the line; 'back' = sk back
    and the window's go-back to T0 with no line undo first."""
    left_only = lambda r: all('leaves new files as they are' in x['why'] for x in r.get('not_restored', []))    # noqa: E731
    for mode, how, same, order in (variants or RVARIANTS):
        tag = '%s-%s%s-%s' % (mode, how, '-same-size' if same else '', order)
        w = lambda c: world_replace(c + tag, mode, how, same, order=order)      # noqa: E731
        if 'undo' in parts:
            plat, k, v, cli, folder, f, T0, rl, out, want, late = w('otr-')
            need(len(late) == 1 and late[0]['n'] == rl['n'] - 1 and late[0].get('when') == 'unknown' and late[0]['path'] == f,
                 '%s: no late change line just before the %s line: %s' % (tag, rl['op'], lines(plat)[-4:]))
            need(rl['kept'].get('how') == 'shadow' and rl['kept'].get('newer', {}).get('how') == 'link',
                 '%s: the %s is not kept from the shadow, with the link as newer: %s' % (tag, rl['op'], rl['kept']))
            rc = cli.undo(rl['n'])
            need(rc == 0 and rd(f) == want, '%s: line undo exit %s, file %r: %s' % (tag, rc, (rd(f) or b'')[:20], out))
        if 'window' in parts:
            plat, k, v, cli, folder, f, T0, rl, out, want, late = w('otrw-')
            r = v.undo(folder, rl['n'])
            need((r.get('ok') is True or (mode == 'rename' and left_only(r))) and r.get('restored') == 1 and rd(f) == want,
                 '%s: window undo %s, file %r' % (tag, r, (rd(f) or b'')[:20]))      # a moved file is left where it went: not a loss
            need(mode == 'rename' or words.report(r, 'undo')['outcome'] == 'all_back', '%s: words %s' % (tag, words.report(r, 'undo')['outcome']))
        if 'back' in parts:
            plat, k, v, cli, folder, f, T0, rl, out, want, late = w('otrg-')
            rc = cli.back_to(T0)
            need(rc == 0 and rd(f) == want, '%s: go-back exit %s, file %r: %s' % (tag, rc, (rd(f) or b'')[:20], out))
            plat, k, v, cli, folder, f, T0, rl, out, want, late = w('otrb-')
            r = v.back_ask(folder, {'t': T0})
            need((r.get('ok') is True or (mode == 'rename' and left_only(r))) and rd(f) == want,
                 '%s: window go-back %s, file %r' % (tag, r, (rd(f) or b'')[:20]))
    # no shadow copy holds the version: the line keeps the link and says what it wanted, and the put-back says what came back
    plat, k, v, cli, folder, f, T0, rl, out, want, late = world_replace('otr-noshadow', shadow='gone-before')
    need(late and late[0]['kept']['how'] == 'none' and 'no shadow copy holds the version from' in late[0]['kept']['why'],
         'the late line does not say no shadow holds it: %s' % late)
    need(rl['kept'].get('how') == 'link' and rl['kept'].get('wanted', {}).get('size') == len(ORIG), 'replace kept: %s' % rl['kept'])
    r = v.undo(folder, rl['n'])
    need(r['ok'] is False and any('it came back as a newer version, not the one from' in x['why'] for x in r['not_restored']),
         'no shadow: %s' % r)
    # no false late line: nothing overwritten, or the overwrite had its line (the file seen after it)
    for mode in ('replace', 'rename'):
        plat, k, v, cli, folder, f, T0, rl, out, want, late = world_replace('otr-plain-' + mode, mode, overwrite=False)
        need(not late and rl['kept'].get('how') == 'link' and 'newer' not in rl['kept'],
             '%s: a plain %s was taken for a late change: %s' % (mode, mode, lines(plat)[-3:]))
    plat, k, v, cli, folder, f, T0, rl, out, want, late = world_replace('otr-seen', 'replace')      # overwrite, MODIFIED read in time
    plat2, k2, v2, _c, pa2, pb2, folder2 = ui.mk('otr-seen2')
    g = os.path.join(pa2, 'q.txt')
    gn = g + '.new'
    wr(g, ORIG)
    wr(gn, REPL)
    ui.ev(plat2, k2, (win.ADDED, g), (win.MODIFIED, g), (win.ADDED, gn), (win.MODIFIED, gn))
    plat2.clock += 60
    k2.make_copy(plat2.vol)
    plat2.clock += 60
    time.sleep(0.003)
    with open(g, 'r+b') as fh:
        fh.truncate(0)
        fh.write(JUNK)
    ui.ev(plat2, k2, (win.MODIFIED, g))                     # read in time: its own change line
    os.replace(gn, g)
    plat2.clock += 0.01
    ui.ev(plat2, k2, (win.RENAMED_OLD, gn), (win.RENAMED_NEW, g))
    ls = lines(plat2)
    need(not any(x.get('late') for x in ls), 'late line for a seen overwrite: %s' % ls[-4:])


def c_overwrite_then_replace_control():
    # every line kind that keeps by link and every way of undoing it has its own control: that part alone fails with the old
    # keeper, and the same part passes with the fix
    for mode in ('replace', 'rename'):
        only = [v for v in RVARIANTS if v[0] == mode]
        for part in ('undo', 'window', 'back'):
            must_fail(lambda only=only, part=part: c_overwrite_then_replace_gives_original(only, (part,)), unfixed(),
                      'the %s kept by the link as before, part %s' % (mode, part))
            c_overwrite_then_replace_gives_original(only, (part,))


def c_putback_verifies_what_it_wrote():
    # (a) the diary as run 4 wrote it (no late check): the link holds the overwrite
    with unfixed():
        plat, k, v, cli, folder, f, T0, dl, out, want = world('ver-old')
        rc = cli.undo(dl['n'])
        need(rc == 1 and rd(f) == JUNK, 'old diary line undo exit %s file %r' % (rc, rd(f)))
        need(any('came back as another version, not the one ScriptKitty kept (%d bytes)' % len(ORIG) in x for x in out),
             'no plain words: %s' % out)
        need(any(x.startswith('put back: 0 file(s); not put back: 1') for x in out), 'the count: %s' % out)
        plat, k, v, cli, folder, f, T0, dl, out, want = world('ver-oldw')
        r = v.undo(folder, dl['n'])
        need(r['ok'] is False and r['restored'] == 0 and len(r['not_restored']) == 1 and
             r['not_restored'][0]['path'] == f and 'came back as' in r['not_restored'][0]['why'], 'window undo: %s' % r)
        need(words.report(r, 'undo')['outcome'] != 'all_back', 'the words call it all back')
        # run 4's phase 2: the go-back after the line undo had put the junk back
        r2 = v.back_ask(folder, {'t': T0})
        need(r2['ok'] is False and any('came back as' in x['why'] for x in r2['not_restored']), 'go-back after it: %s' % r2)
    # (b) with the fix, no shadow copy holds the version: the delete keeps the link, and its put-back says so
    plat, k, v, cli, folder, f, T0, dl, out, want = world('ver-noshadow', shadow='gone-before')
    late = [x for x in lines(plat) if x.get('late')]
    need(late and late[0]['kept']['how'] == 'none' and 'no shadow copy holds the version from' in late[0]['kept']['why'],
         'the late line does not say no shadow holds it: %s' % late)
    need(dl['kept'].get('how') == 'link' and dl['kept'].get('wanted', {}).get('size') == len(ORIG), 'delete kept: %s' % dl['kept'])
    r = v.undo(folder, dl['n'])
    hm = win.when_words(dl['kept']['wanted']['mt'] / 1e9)
    need(r['ok'] is False and any(x['why'] == 'it came back as a newer version, not the one from %s' % hm for x in r['not_restored']),
         'no shadow: %s' % r)
    need(words.report(r, 'undo')['outcome'] != 'all_back', 'the words call it all back (no shadow)')
    # (c) a version written in place by the overwrite fallback is checked byte for byte
    plat, k, v, cli, folder, f, T0, dl, out, want = world('ver-inplace')
    seen = {}

    def no_rename(self, src, dst):
        seen['rename'] = True
        return False, 'it is open in another program'
    wr(f, b'made again since, and held open')         # the fallback writes in place, so there is a file to write into
    with ui.Patch(win.InProfile, 'replace', no_rename):
        rc = cli.undo(dl['n'])
    need(seen and rc == 0 and rd(f) == want, 'in-place put-back exit %s: %s' % (rc, out))


def c_putback_verifies_control():
    must_fail(c_putback_verifies_what_it_wrote, ui.Patch(win.Cli, '_verify', lambda *a: None),
              'no check of what was written')


def c_race_diary_counts_after_t0():
    t0 = 1794813200.613
    ls = []
    for d in racediary.DS:
        for i in range(10):
            p = 'C:\\Users\\dev\\race2\\d%03d_%02d.txt' % (d, i)
            ls += [{'t': t0 - 200, 'op': 'create', 'path': p, 'kept': {'how': 'new'}},
                   {'t': t0 - 199.9, 'op': 'change', 'path': p, 'kept': {'how': 'shadow'}, 'mt': 1},
                   {'t': t0 + 60 + i, 'op': 'delete', 'path': p, 'kept': {'how': 'link'}}]
    p = 'C:\\Users\\dev\\race2\\d100_08.txt'          # the one overwrite run 4 saw (23:14:36)
    ls.append({'t': t0 + 76, 'op': 'change', 'path': p, 'kept': {'how': 'shadow'}})
    seen, allf, mt = racediary.count(ls, 'race2', t0)
    after = sum(len(seen[('C:', d)]['change after T0']) for d in racediary.DS)
    anyt = sum(len(seen[('C:', d)]['change any time']) for d in racediary.DS)
    need(after == 1 and anyt == 50, 'change after T0 %d (want 1), any time %d (want 50)' % (after, anyt))
    row = [x for x in racediary.table(seen, allf, mt, t0) if x.startswith('C:') and x.split()[1] == '100'][0]
    need(row.split()[3] == '1', 'the table row for C: 100 ms: %s' % row)


def c_race_diary_control():
    real = racediary.count
    must_fail(c_race_diary_counts_after_t0, ui.Patch(racediary, 'count', lambda lines, tag, t0: real(lines, tag, None)),
              'no time filter (finding 49)')


def c_control_removed_first_without_fold():
    """CONTROL (run 7 finding 74): with no hold for a REMOVED before a rename-over, the removed-first race writes a stray
    delete and the check above fails."""
    try:
        with ui.Patch(win.Keeper, '_hold_removed', lambda self, path, t: False):
            c_overwrite_then_replace_gives_original([x for x in RVARIANTS if x[3] == 'removed-first'], parts=('undo',))
    except AssertionError:
        return
    raise AssertionError('CONTROL: the removed-first race passed with no fold')


CHECKS = [('overwrite_then_delete_gives_original: run 4 shape, line undo and window undo give the original (5 variants: '
           'new size, same size new mt, created only, first walk only, first walk same size); no late line for a plain '
           'delete or a coalesced second write', c_overwrite_then_delete_gives_original),
          ('CONTROL: with the delete kept by the link as before, the same check fails', c_overwrite_then_delete_control),
          ('go_back_alone_gives_original: sk back and the window go-back to T0, with no line undo first; a gone shadow is named',
           c_go_back_alone_gives_original),
          ('CONTROL: with the delete kept by the link as before, the go-back check fails', c_go_back_alone_control),
          ('overwrite_then_replace_gives_original: a file overwritten in place then moved over (rename-over) or moved away within ms: '
           'line undo, window undo, go-back alone and window go-back all give the original (12 variants, 3 in the real Windows REMOVED-first order; the late line, the shadow '
           'with the link as newer); no late line for a plain replace or rename or an overwrite that had its line',
           c_overwrite_then_replace_gives_original),
          ('CONTROL: the removed-first race (Windows\' real order, run 7 finding 74) fails with no fold of the REMOVED', c_control_removed_first_without_fold),
          ('CONTROL: with the replace and the rename kept by the link as before, each of line undo, window undo and go-back alone fails on its own (and passes with the fix)', c_overwrite_then_replace_control),
          ('putback_verifies_what_it_wrote: a run-4 diary line puts back the overwrite and says so (ok false, not counted); '
           'no matching shadow: "came back as a newer version, not the one from HH:MM"; in-place fallback checked',
           c_putback_verifies_what_it_wrote),
          ('CONTROL: with no check of what was written, the put-back claims it is back', c_putback_verifies_control),
          ('race_diary_counts_after_t0: the creating writes are not counted as overwrites (finding 49)', c_race_diary_counts_after_t0),
          ('CONTROL: with no time filter the count says every overwrite was seen', c_race_diary_control)]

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
