#!/usr/bin/env python3
"""ScriptKitty's shadow copies and Windows' own (examiner finding 7, 2026-11-16), with the window's fakes (check-win-ui.py).

a) Uninstall (`win.py remove-copies`, run by uninstall.ps1) deletes only the copies ScriptKitty's list names, by their
   ids; a restore point or another program's copy stays. No list, or a damaged one: nothing deleted, and it says so.
b) When a copy that is NOT ours disappears from a volume ScriptKitty keeps (a restore point pushed out by Windows' space
   cap, which ours share), the person is told in plain words; with ours cleared too, the n11 words stay and gain one more."""
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cwu', os.path.join(HERE, 'check-win-ui.py'))
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
win, cw, words, server = u.win, u.cw, u.words, u.server
need = cw.need
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def guid():
    return '{%s}' % str(uuid.uuid4()).upper()


def rig(case, before=False):
    """A person's folder, three copies of ours (real-looking ids) and two restore points of Windows' own on the same volume,
    made after ours (before=True: made before ours, so ours sit above them)."""
    plat, k, v, cli, pa, pb, folder, fa, fb = u.seeded(case)
    plat.create_shadow = (lambda orig: lambda vol: (lambda r: (dict(r[0], id=guid()), r[1]) if r[0] else r)(orig(vol)))(plat.create_shadow)
    real_create = plat.create_shadow

    def create(vol):                 # the fake keys its copies by id; keep the GUID it was given
        ent, why = real_create(vol)
        if ent:
            plat.live[ent['id']] = plat.live.pop('{FAKE-%04d}' % plat.seq)
        return ent, why
    plat.create_shadow = create
    vol = k.volumes()[0]
    restore = [guid(), guid()]

    def points():
        for r in restore:
            d = os.path.join(plat.shadir, r.strip('{}'))
            os.makedirs(d)
            plat.live[r] = d
    if before:
        points()
    for _ in range(3):
        plat.clock += 100
        ent, why = k.make_copy(vol)
        need(ent, 'setup: no copy made: %s' % why)
    if not before:
        points()
    ours = [s['id'] for s in k.reg.ours(vol)]
    need(len(ours) == 3 and all(win.SHADOW_ID.fullmatch(i) for i in ours), 'setup: ours %s' % ours)
    return plat, k, v, folder, vol, ours, restore


def said(plat, cfg):
    out = []
    rc = win.remove_own_copies(plat, cfg, say=out.append)
    return rc, ' '.join(out)


def c_uninstall_removes_only_ours():
    plat, k, v, folder, vol, ours, restore = rig('copies-uninstall')
    rc, text = said(plat, k.cfg)
    left = set(plat.live)
    need(rc == 0 and not (set(ours) & left), 'ours not all removed (rc %s): left %s; said %r' % (rc, left & set(ours), text))
    need(set(restore) <= left, "a copy that is not ScriptKitty's was removed: %s" % (set(restore) - left))
    need('Removed 3 of ScriptKitty' in text and "restore points" in text and 'watch' not in text.lower(), 'said: %r' % text)
    need(k.reg.load() == [], 'the list still names removed copies: %s' % k.reg.load())
    rc, text = said(plat, k.cfg)          # a second run removes nothing more
    need(set(restore) <= set(plat.live) and 'no copies of your drives left' in text, 'second run: %r' % text)


def c_uninstall_without_a_list_removes_nothing():
    for how in ('missing', 'damaged', 'not a list'):
        plat, k, v, folder, vol, ours, restore = rig('copies-nolist-%s' % how.replace(' ', ''))
        before = set(plat.live)
        if how == 'missing':
            os.remove(k.reg.f)
        else:
            with open(k.reg.f, 'w') as f:
                f.write('{"id": ' if how == 'damaged' else json.dumps({'id': ours[0]}))
        rc, text = said(plat, k.cfg)
        need(set(plat.live) == before, '%s list: copies were removed: %s' % (how, before - set(plat.live)))
        need('no copy was removed' in text, '%s list: not said: %r' % (how, text))


def c_uninstall_never_hands_a_non_id_to_windows():
    plat, k, v, folder, vol, ours, restore = rig('copies-oddid')
    asked = []
    orig = plat.delete_shadow
    plat.delete_shadow = lambda sid: (asked.append(sid), orig(sid))[1]
    k.reg.update(lambda cur: cur + [{'id': '/all', 'vol': vol, 't': 1}, {'id': restore[0] + ' /for=C:', 'vol': vol, 't': 1}])
    rc, text = said(plat, k.cfg)
    need(sorted(asked) == sorted(ours), 'handed to the delete: %s (ours %s)' % (asked, ours))
    need(set(restore) <= set(plat.live) and '2 entries' in text, 'restore points left %s; said %r' % (set(restore) & set(plat.live), text))
    # the uninstall script asks for exactly this step and has no wide delete of its own
    ps = open(os.path.join(ROOT, 'packaging', 'install-win.ps1'), encoding='utf-8').read()
    need('remove-copies' in ps, 'install-win.ps1: the uninstall does not run remove-copies')
    low = ps.lower()
    need('delete shadows /all' not in low and '/for=' not in low and 'resize shadowstorage' not in low, 'install-win.ps1 has a wide shadow delete')


def c_control_wide_delete_is_caught():
    """CONTROL: a remove step that deletes every copy Windows lists fails the check above (it can fail)."""
    plat, k, v, folder, vol, ours, restore = rig('copies-control')
    orig = win.remove_own_copies

    def wide(plat, cfg, say=print):
        for s in plat.list_shadows(None):
            plat.delete_shadow(s['id'])
        say('Removed everything')
        return 0
    win.remove_own_copies = wide
    try:
        c_uninstall_removes_only_ours()
    except AssertionError:
        return
    finally:
        win.remove_own_copies = orig
    raise AssertionError('CONTROL: deleting every copy passed the check')


def window(folder, app):
    out = u._window_says(folder, app)
    return [n['text'] for n in out['notices'] if n['from'] == ['cleared']], u.via_engine(folder, app.room).get('headline')


def look(k, v, plat, vol):
    """The service looks twice, some seconds apart, as it does tick after tick: a copy counts as cleared only when both
    looks miss it (run 9 finding 92, CLEARED_CONFIRM_SECS)."""
    plat.clock += 10
    k._reconcile(vol)
    plat.clock += win.CLEARED_CONFIRM_SECS + 1
    k._reconcile(vol)
    v.written.clear()
    v.pump(force=True)


def c_restore_point_gone_is_told():
    """A restore point Windows removed (ours all still there): one plain line in the notebook, no room line."""
    plat, k, v, folder, vol, ours, restore = rig('copies-others')
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    look(k, v, plat, vol)
    plat.windows_clear(restore[0])       # with Windows' own Volsnap 33 (n28: without it Windows is not named)
    look(k, v, plat, vol)
    st = u.read_view(folder)['status']
    need(st.get('cleared') and st['cleared'][0].get('others') == 1 and st['cleared'][0]['n'] == 0, 'status: %r' % st.get('cleared'))
    notes, head = window(folder, app)
    need(len(notes) == 1 and notes[0].startswith('Windows cleared a restore copy on ') and "its own" not in notes[0]
         and 'none of mine were cleared' in notes[0], 'notebook: %r' % notes)
    need('watch' not in notes[0].lower() and '\\' not in notes[0], 'a word a person should not read: %r' % notes[0])
    need(not head, 'the room carries a standing line for it: %r' % head)
    need(k.reg.cleared()[vol]['others'] == 1, 'a second look counts it again: %r' % k.reg.cleared())
    look(k, v, plat, vol)
    need(k.reg.cleared()[vol]['others'] == 1, 'a second look counted it again: %r' % k.reg.cleared())


def c_ours_and_theirs_gone_keep_n11_words():
    """Windows' cap took our oldest copy and a restore point: the n11 sentence as before, then the one about Windows' own."""
    plat, k, v, folder, vol, ours, restore = rig('copies-both')
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    look(k, v, plat, vol)
    plat.windows_clear(ours[0])          # each with Windows' own Volsnap 33 (n28)
    plat.windows_clear(restore[0])
    plat.windows_clear(restore[1])
    look(k, v, plat, vol)
    notes, head = window(folder, app)
    edge = words.clock(k.reg.ours(vol)[0]['t'])
    need(len(notes) == 1 and notes[0].startswith('Windows cleared some of my older copies on ')
         and ("from before %s can't be put back now." % edge) in notes[0]
         and notes[0].endswith('Windows also cleared 2 restore copies on %s that aren\'t mine to make room.' % words._vol_label(vol)),
         'notebook: %r' % notes)
    need(head and "can't be put back now." in head.get('short', ''), 'the room lost its n11 line: %r' % head)


def c_others_controls():
    """CONTROLS: a restore point that stays, or one first seen and then kept, says nothing; a copy of ours first listed before
    it was in our list (sk mark in another process) and later pruned by us is not called Windows' own; with the recording
    cut out, the removal of a restore point is not said (so the check above can fail)."""
    plat, k, v, folder, vol, ours, restore = rig('copies-others-none')
    look(k, v, plat, vol)
    look(k, v, plat, vol)
    need('cleared' not in u.read_view(folder)['status'], 'said with nothing removed: %r' % u.read_view(folder)['status'].get('cleared'))
    # ours, listed before it was registered, then pruned by us
    early = guid()
    d = os.path.join(plat.shadir, early.strip('{}'))
    os.makedirs(d)
    plat.live[early] = d
    look(k, v, plat, vol)                                   # seen as not ours: not yet in our list
    k.reg.update(lambda cur: cur + [{'id': early, 'vol': vol, 't': plat.now(), 'device': d}])
    look(k, v, plat, vol)
    plat.volsnap95 = False       # this control is about naming, not order: the newest copy goes alone here
    plat.delete_shadow(early)
    plat.volsnap95 = True
    k.reg.update(lambda cur: [s for s in cur if s['id'] != early])
    look(k, v, plat, vol)
    need('cleared' not in u.read_view(folder)['status'], 'our own pruned copy was told as Windows\' own: %r' % u.read_view(folder)['status'].get('cleared'))
    with u.Patch(win.Registry, 'note_others_cleared', lambda self, *a: None):
        plat, k, v, folder, vol, ours, restore = rig('copies-others-cut')
        look(k, v, plat, vol)
        plat.live.pop(restore[0])
        look(k, v, plat, vol)
        need('cleared' not in u.read_view(folder)['status'], 'CONTROL: still said with the recording cut out')


def c_cap_skipped_copy_is_told():
    """The drive is at its cap with a restore point under ours: no copy is made, and the notebook and the room say so; it
    ends when a copy is made there again. Controls: no restore point (normal pruning) says nothing; with the notice code cut
    out the check fails."""
    plat, k, v, folder, vol, ours, restore = rig('copies-skip', before=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    k.cfg.cap = 3
    plat.clock += 100
    ent, why = k.make_copy(vol)
    need(not ent and 'restore point' in why, 'setup: a copy was made or no reason: %r %r' % (ent, why))
    look(k, v, plat, vol)
    notes, head = window(folder, app)
    d = words._vol_label(vol)
    want = ("I have 3 saved copies of %s, as many as I keep. A new one would mean deleting my oldest, and Windows would then "
            "also delete an older copy that isn't mine (a restore point or another program's), so I'm not making one. Until "
            "that older copy goes, or Windows clears some of mine, edits made inside files on %s can't be put back. Deleted "
            "and replaced files still can." % (d, d))     # n28: the count of copies, not disk space
    need(notes == [want], 'notebook: %r' % notes)
    need('watch' not in notes[0].lower() and '\\' not in notes[0], 'a word a person should not read: %r' % notes[0])
    need(head and head.get('short') == "I'm at my copy limit on %s, so edits inside files can't be undone for now." % d, 'room: %r' % head)
    # still said later (not tied to the keep time), then gone once a copy is made again (the restore points are gone)
    plat.clock += 100000
    look(k, v, plat, vol)
    need(window(folder, app)[0] == [want], 'the notice lapsed with time')
    for r in restore:
        plat.live.pop(r)
    plat.clock += 100
    ent, why = k.make_copy(vol)
    need(ent, 'no copy after the restore points went: %r' % why)
    look(k, v, plat, vol)
    need(not any('as many as I keep' in n for n in window(folder, app)[0]) and not window(folder, app)[1], 'the notice stayed after a new copy: %r' % (window(folder, app),))
    # CONTROL: no restore point under ours: normal pruning works, nothing is said
    plat, k, v, folder, vol, ours, restore = rig('copies-skip-none')
    for r in restore:
        plat.live.pop(r)
    k.cfg.cap = 3
    plat.clock += 100
    ent, why = k.make_copy(vol)
    need(ent, 'control: pruning did not make room: %r' % why)
    look(k, v, plat, vol)
    need('cleared' not in u.read_view(folder)['status'], 'control: said with no restore point: %r' % u.read_view(folder)['status'].get('cleared'))
    # CONTROL: the check can fail: with the recording cut out the notice is missing
    with u.Patch(win.Registry, 'note_skipped', lambda self, vol, t: None):
        plat, k, v, folder, vol, ours, restore = rig('copies-skip-cut', before=True)
        k.cfg.cap = 3
        plat.clock += 100
        k.make_copy(vol)
        look(k, v, plat, vol)
        need('cleared' not in u.read_view(folder)['status'], 'CONTROL: still said with the recording cut out')


class TwoDrives(cw.Fake):
    """Run 7 case 6's shape on two drives: `on` names each copy's drive; Windows' Volsnap 95 (deleting a copy deletes every
    older copy of the SAME drive first) per drive. volsnap95=False: the fake before run 7 (deletes only the id given)."""
    on = None

    def list_shadows(self, vol):
        return [{'id': i, 'device': d, 'vol': self.on[i], 'volname': '\\\\?\\volume{%s}\\' % self.on[i][0].lower(),
                 't': self.when[i]} for i, d in self.live.items()]

    def delete_shadow(self, sid):
        if sid not in self.live:
            return False, ''
        same = [i for i in self.live if self.on[i] == self.on[sid] and (self.volsnap95 and self.when[i] < self.when[sid] or i == sid)]
        for i in same:
            self.live.pop(i)
        return True, ''


def run7(case, volsnap95=True, times=True):
    """C: a restore point (before ScriptKitty), 3 of ours, a Windows Modules Installer restore point, 2 of ours; D: 5 of
    ours. -> plat, cfg, ours_c, ours_d, points"""
    base = os.path.join(cw.SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    state, sh = os.path.join(base, 'state'), os.path.join(base, 'sh')
    os.makedirs(state)
    os.makedirs(sh)
    plat = TwoDrives(base, state, sh)
    plat.volsnap95, plat.on, plat.when = volsnap95, {}, {}
    cfg = win.Config(roots=[base], state=state)
    points, ours_c, ours_d, reg = [], [], [], []
    t = 1794830000.0
    for kind in ['rp', 'c', 'c', 'c', 'rp', 'c', 'c', 'd', 'd', 'd', 'd', 'd']:
        i, t = guid(), t + 60
        plat.live[i], plat.on[i], plat.when[i] = sh, ('D:\\' if kind == 'd' else 'C:\\'), (t if times else None)
        {'rp': points, 'c': ours_c, 'd': ours_d}[kind].append(i)
        if kind != 'rp':
            reg.append({'id': i, 'vol': plat.on[i], 't': t, 'device': sh})
    with open(os.path.join(state, 'shadows.json'), 'w') as f:
        json.dump(reg, f)
    return plat, cfg, ours_c, ours_d, points


def c_uninstall_run7_restore_points_stay():
    """Run 7 finding 76: with Windows deleting older copies of a drive first, the uninstall removes D:'s 5, leaves C:'s 5
    (a restore point is under them), both restore points stay, and the words say how many were left on C:, why, and how."""
    plat, cfg, ours_c, ours_d, points = run7('copies-run7')
    out = []
    rc = win.remove_own_copies(plat, cfg, say=out.append)
    text = ' '.join(out)
    need(all(p in plat.live for p in points), 'a restore point was lost: %d of 2 left; said %r'
         % (len([p for p in points if p in plat.live]), text))
    need(not any(i in plat.live for i in ours_d), "D: copies of ours left: %r" % text)
    need(all(i in plat.live for i in ours_c), "C: copies of ours removed though a restore point is under them")
    need('Removed 5 of ScriptKitty' in text and '(D: 5)' in text, 'said: %r' % text)
    need("5 of ScriptKitty's copies on C: were left in place." in out, 'no left line: %r' % out)
    need('Create a restore point' in text and 'oldest first' in text and 'older than them' in text, 'no why or how: %r' % text)
    need("Windows' restore points and other programs' copies were not touched." in out, 'said: %r' % out)
    need('watch' not in text.lower() and max(len(x) for x in out) <= 220, 'a line too long or a forbidden word: %r' % out)
    reg = json.load(open(os.path.join(cfg.state, 'shadows.json')))
    need(sorted(x['id'] for x in reg) == sorted(ours_c), 'the list does not still name the ones left: %s' % reg)


def c_uninstall_no_time_or_lists_disagree_removes_nothing():
    """No creation time from Windows, or vssadmin counting a copy the list does not have: nothing removed there, said."""
    plat, cfg, ours_c, ours_d, points = run7('copies-run7-notime', times=False)
    out = []
    win.remove_own_copies(plat, cfg, say=out.append)
    need(all(i in plat.live for i in ours_c + ours_d + points), 'removed without times: %r' % out)
    need("Windows did not say when each copy on C: was made" in ' '.join(out) and "5 of ScriptKitty's copies on D: were left in place." in out, 'said: %r' % out)
    plat, cfg, ours_c, ours_d, points = run7('copies-run7-disagree')
    plat.count_shadows = lambda: len(plat.live) + 1
    out = []
    win.remove_own_copies(plat, cfg, say=out.append)
    need(all(i in plat.live for i in ours_c + ours_d + points) and 'did not agree' in ' '.join(out), 'said: %r' % out)


def c_control_run7_old_rule_loses_restore_points():
    """CONTROL: the remove step before this fix (every id of ours, in list order) loses both restore points under the
    Volsnap 95 fake, and under the old fake (no Volsnap) the loss does not show: the fake was why the Pi missed it."""
    old = win.copies_safe_to_delete
    win.copies_safe_to_delete = lambda listed, ours: {'all': {'safe': sorted(ours), 'left': [], 'why': None}}
    try:
        plat, cfg, ours_c, ours_d, points = run7('copies-run7-control')
        out = []
        win.remove_own_copies(plat, cfg, say=out.append)
        lost = [p for p in points if p not in plat.live]
        need(lost, 'CONTROL: the old rule kept the restore points under the Volsnap fake')
        plat, cfg, ours_c, ours_d, points = run7('copies-run7-control-oldfake', volsnap95=False)
        win.remove_own_copies(plat, cfg, say=[].append)
        need(all(p in plat.live for p in points), 'CONTROL: the old fake lost a restore point by itself')
    finally:
        win.copies_safe_to_delete = old


def c_uninstall_ours_above_restore_points_left():
    """The single-drive rig with the restore points made BEFORE ours: nothing of ours removed, the restore points stay."""
    plat, k, v, folder, vol, ours, restore = rig('copies-rp-under', before=True)
    rc, text = said(plat, k.cfg)
    need(set(restore) <= set(plat.live) and set(ours) <= set(plat.live), 'removed: %r' % text)
    need("3 of ScriptKitty's copies on" in text and 'were left in place' in text, 'said: %r' % text)


def c_uninstall_lines_fit_the_list_box():
    """Run 8 finding 88: the uninstall window's list box cut every line longer than about 85 characters. Every line the
    remove step says is at most win.UNINSTALL_LINE_MAX characters, no word is dropped (the lines joined with a space give
    back the same text as with no wrapping), and the lines the .ps1 and the .nsi print themselves fit too."""
    limit = win.UNINSTALL_LINE_MAX
    need(limit <= 70, 'the limit is %d' % limit)

    def both(make, tag):
        plat, cfg = make()[:2]
        wrapped, whole = [], []
        win.remove_own_copies(plat, cfg, say=wrapped.append)
        plat, cfg = make()[:2]
        win.UNINSTALL_LINE_MAX = 10 ** 6
        try:
            win.remove_own_copies(plat, cfg, say=whole.append)
        finally:
            win.UNINSTALL_LINE_MAX = limit
        need(whole and max(len(x) for x in whole) > limit, '%s: no long sentence to wrap: %r' % (tag, whole))
        need(max(len(x) for x in wrapped) <= limit, '%s: a line over %d: %r' % (tag, limit, [x for x in wrapped if len(x) > limit]))
        need(' '.join(wrapped) == ' '.join(whole), '%s: words dropped or changed:\n%r\n%r' % (tag, wrapped, whole))
        need(all(x.strip() for x in wrapped), '%s: an empty line' % tag)
        return wrapped
    a = both(lambda: run7('copies-fit-run7'), 'left above a restore point')
    need('A restore point or another copy' in ' '.join(a) and 'Create a restore point' in ' '.join(a), 'no left words: %r' % a)
    b = both(lambda: run7('copies-fit-notime', times=False), 'no creation times')
    need('Windows did not say when' in ' '.join(b), 'said: %r' % b)

    def disagree():
        r = run7('copies-fit-disagree')
        r[0].count_shadows = lambda: len(r[0].live) + 1
        return r
    c = both(disagree, 'lists disagree')
    need('did not agree' in ' '.join(c), 'said: %r' % c)
    # the lines the two scripts print themselves
    ps1 = open(os.path.join(ROOT, 'packaging', 'install-win.ps1'), encoding='utf-8').read()
    body = ps1.split("$SK_UNINSTALL = @'", 1)[1].split("\n'@", 1)[0]
    hosts = re.findall(r"Write-Host\s+(?:'([^']*)'|\"([^\"]*)\")", body)
    need(len(hosts) >= 6, 'did not find the uninstall script lines: %r' % hosts)
    for h in hosts:
        t = h[0] or h[1]
        need(len(t) <= limit, 'uninstall.ps1 line over %d: %r' % (limit, t))
    need('Write-Host ("' not in body and 'Message) }' not in body, 'a joined message line is back in uninstall.ps1')
    nsi = open(os.path.join(ROOT, 'packaging', 'win-installer', 'ScriptKitty.nsi'), encoding='utf-8').read()
    sect = nsi.split('Section "Uninstall"', 1)[1].split('SectionEnd', 1)[0]
    dp = re.findall(r'DetailPrint "([^"]*)"', sect)
    need(len(dp) >= 4, 'did not find the uninstall DetailPrint lines: %r' % dp)
    for t in dp:
        need(len(t) <= limit, 'ScriptKitty.nsi uninstall line over %d: %r' % (limit, t))


# ---- n18 (real run 9, README finding 92): during a fast `sk mark` loop the notebook said Windows cleared copies of ours that
# vssadmin still listed, and ScriptKitty's list lost copies it had made (the uninstall then left 4 on D: and blamed an older
# restore point). Mechanism, read in Keeper._reconcile before the fix: Windows' list was read FIRST and our list AFTER it, so a
# copy that `sk mark` (another process) made and put in our list while Windows' list was being read was in ours and not in
# that list: "Windows removed 1", the id taken out of our list, and cleared.json counted it. One look that misses a copy (a
# partial read) did the same.
OLD_COMMIT = 'b9552a2'


def _old_win():
    import subprocess
    import tempfile
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/win.py from git (a missing result, not a pass): %s' % t.stderr[:200])
    d = tempfile.mkdtemp(prefix='sk-oldwin-')
    p = os.path.join(d, 'win_old.py')
    with open(p, 'w', encoding='utf-8') as fh:
        fh.write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old_copies', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def _mark_rig(case, mod):
    """The service's Keeper and Views and, on the same state folder and the same (fake) Windows, a second Keeper for `sk mark`
    (another process on the real PC). Three copies of ours first. Every copy Windows makes is remembered in plat.made."""
    plat, k0, v0, cli0, pa, pb, folder = u.mk(case)
    k = mod.Keeper(plat, mod.Config(roots=k0.cfg.roots, state=k0.cfg.state))
    v = mod.Views(k)
    km = mod.Keeper(plat, mod.Config(roots=k0.cfg.roots, state=k0.cfg.state))
    said = []
    mark = mod.Cli(km, say=said.append)
    plat.made = []
    real_create = plat.create_shadow

    def create(vol):
        ent, why = real_create(vol)
        if ent:
            plat.made.append(ent['id'])
        return ent, why
    plat.create_shadow = create
    vol = k.volumes()[0]
    for _ in range(3):
        plat.clock += 100
        ent, why = k.make_copy(vol)
        need(ent, 'setup: no copy made: %s' % why)
    return plat, k, v, km, mark, said, folder, vol


def _race_marks(plat, k, mark, vol, rounds):
    """The service looks (Keeper._reconcile, as its tick does) while `sk mark` makes a copy during each look: Windows' list
    is read, then the mark's copy is made and put in our list, then the look goes on with the list it read."""
    real = plat.list_shadows
    busy = [False]

    def racing(v):
        got = real(v)
        if not busy[0]:
            busy[0] = True
            try:
                plat.clock += 1
                mark.mark()
            finally:
                busy[0] = False
        return got
    for _ in range(rounds):
        plat.list_shadows = racing
        plat.clock += 2                 # a copy every second or two, as c2marks.ps1 did
        k._reconcile(vol)
        plat.list_shadows = real


def _partial_once(plat, k, vol, drop):
    """One look at a list that misses some of the copies Windows has (a partial read), then normal looks some seconds apart."""
    real = plat.list_shadows
    plat.list_shadows = lambda v: [s for s in real(v) if s['id'] not in drop]
    plat.clock += 2
    k._reconcile(vol)
    plat.list_shadows = real
    for _ in range(3):
        plat.clock += 10
        k._reconcile(vol)


def c_no_cleared_notice_while_copies_still_listed():
    """n18. `sk mark` makes a copy while the service is looking, ten times; and one look misses two copies that are there. No
    notice that Windows cleared copies, none counted in cleared.json, and every copy ScriptKitty made (the service's and every
    `sk mark`'s) is in its list. Then a copy Windows really removed (gone at two looks some seconds apart) is still told."""
    plat, k, v, km, mark, said, folder, vol = _mark_rig('copies-n18', win)
    _race_marks(plat, k, mark, vol, 10)
    ours = {s['id'] for s in k.reg.ours(vol)}
    need(len(plat.made) == 13 and set(plat.made) <= set(plat.live), 'setup: made %d, live %d' % (len(plat.made), len(plat.live)))
    need(set(plat.made) <= ours, 'copies ScriptKitty made are missing from its list: %r' % sorted(set(plat.made) - ours))
    need(not said or all(x.startswith('m') for x in said), 'sk mark said: %r' % said)
    _partial_once(plat, k, vol, set(plat.made[3:5]))
    need(set(plat.made) <= {s['id'] for s in k.reg.ours(vol)}, 'a partial read took copies out of the list')
    need(not (k.reg.cleared().get(vol) or {}).get('n'), 'cleared.json counted copies that are still there: %r' % k.reg.cleared())
    v.written.clear()
    v.pump(force=True)
    need('cleared' not in u.read_view(folder)['status'], 'the notebook would say Windows cleared copies: %r'
         % u.read_view(folder)['status'].get('cleared'))
    need(not any('Windows removed' in (x.get('text') or '') for x in k.diary.read() if x.get('op') == 'note'), 'a note says Windows removed copies')
    # a copy Windows really removed: missing at two looks some seconds apart, told as before (n11)
    gone = plat.made[0]
    plat.live.pop(gone)
    plat.clock += 10
    k._reconcile(vol)
    need(not (k.reg.cleared().get(vol) or {}).get('n'), 'counted after one look')
    plat.clock += win.CLEARED_CONFIRM_SECS + 1
    k._reconcile(vol)
    need((k.reg.cleared().get(vol) or {}).get('n') == 1 and gone not in {s['id'] for s in k.reg.ours(vol)},
         'a copy Windows removed is not told after two looks: %r' % k.reg.cleared())


def c_marks_are_in_the_list():
    """n18. Every copy `sk mark` makes is in ScriptKitty's list, also while the list file is held open for a moment by another
    reader (Windows refuses the replace with WinError 5 for a few tries)."""
    plat, k, v, km, mark, said, folder, vol = _mark_rig('copies-n18-marks', win)
    real_replace = os.replace
    n = [0]

    def busy(src, dst, *a, **kw):
        if os.path.basename(str(dst)) == 'shadows.json' and n[0] % 4 < 3:
            n[0] += 1
            e = PermissionError(13, 'Access is denied', str(src), None, str(dst))
            e.winerror = 5
            raise e
        n[0] += 1
        return real_replace(src, dst, *a, **kw)
    os.replace = busy
    try:
        for _ in range(5):
            plat.clock += 2
            mark.mark()
    finally:
        os.replace = real_replace
    need(n[0] >= 15, 'setup: the fake refused nothing (%d)' % n[0])
    need(set(plat.made) <= {s['id'] for s in k.reg.ours(vol)}, 'a copy made by sk mark is not in the list: %r'
         % sorted(set(plat.made) - {s['id'] for s in k.reg.ours(vol)}))
    need(len([x for x in said if x.startswith('m')]) == 5, 'sk mark said: %r' % said)


def c_control_old_reconcile_gives_the_false_notice():
    """CONTROL: the code before the fix, under the same racing marks and the same partial read: the notice that Windows cleared
    copies, and copies ScriptKitty made missing from its list, though every one is still there (real run 9 case 2)."""
    old = _old_win()
    plat, k, v, km, mark, said, folder, vol = _mark_rig('copies-n18-old', old)
    _race_marks(plat, k, mark, vol, 10)
    lost = set(plat.made) - {s['id'] for s in k.reg.ours(vol)}
    need(lost and lost <= set(plat.live), 'CONTROL: the old code kept every copy in its list under racing marks (%d made)' % len(plat.made))
    need((k.reg.cleared().get(vol) or {}).get('n'), 'CONTROL: the old code counted nothing: %r' % k.reg.cleared())
    plat2, k2, v2, km2, mark2, said2, folder2, vol2 = _mark_rig('copies-n18-old2', old)
    _partial_once(plat2, k2, vol2, set(plat2.made[1:3]))
    need((k2.reg.cleared().get(vol2) or {}).get('n') == 2, 'CONTROL: one partial read did not give the notice with the old code: %r'
         % k2.reg.cleared())


CHECKS = [('finding 7a: uninstall removes only the copies ScriptKitty\'s list names, by id; restore points stay', c_uninstall_removes_only_ours),
          ('finding 7a: no list, a damaged list or a list of the wrong shape: nothing removed, and it says so', c_uninstall_without_a_list_removes_nothing),
          ('finding 7a: an entry that is not a copy id never reaches the delete; the uninstall script has no wide delete', c_uninstall_never_hands_a_non_id_to_windows),
          ('CONTROL: a remove step that deletes every listed copy fails the check', c_control_wide_delete_is_caught),
          ('run 7 finding 76: run 7 case 6 shape: D: removed, C: left above its restore point, both restore points stay, words say why and how', c_uninstall_run7_restore_points_stay),
          ('run 7 finding 76: no creation times, or two lists that disagree: nothing removed, and it says so', c_uninstall_no_time_or_lists_disagree_removes_nothing),
          ('CONTROL: the remove step before the fix loses both restore points under the Volsnap 95 fake (and not under the old fake)', c_control_run7_old_rule_loses_restore_points),
          ('run 7 finding 76: one drive, restore points older than ours: none of ours removed', c_uninstall_ours_above_restore_points_left),
          ('run 8 finding 88: every uninstall line fits the list box (<= 70 characters), nothing dropped, the .ps1 and .nsi lines too', c_uninstall_lines_fit_the_list_box),
          ('finding 7b: a restore point Windows removed is told in the notebook, not in the room', c_restore_point_gone_is_told),
          ('finding 7b: ours and Windows\' own cleared together: the n11 words, then "Windows also cleared 2 ..."', c_ours_and_theirs_gone_keep_n11_words),
          ('cap with a restore point under ours: no copy made, said in the notebook and the room, ends when a copy is made; controls: normal pruning silent, recording cut out fails', c_cap_skipped_copy_is_told),
          ('CONTROLS: nothing gone says nothing; our own pruned copy is not Windows\' own; recording cut out says nothing', c_others_controls),
          ('n18 (run 9 finding 92): copies made by sk mark during a look, or missed by one partial read, are not told as cleared and stay in the list; '
           'a copy really gone at two looks is still told', c_no_cleared_notice_while_copies_still_listed),
          ('n18: every copy sk mark makes is in the list, also while the list file is held for a moment', c_marks_are_in_the_list),
          ('CONTROL: the old _reconcile gives the false cleared notice and loses copies under the same racing marks and partial read',
           c_control_old_reconcile_gives_the_false_notice)]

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
