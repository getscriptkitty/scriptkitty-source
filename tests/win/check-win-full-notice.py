#!/usr/bin/env python3
"""n28 (real run 16, sandbox/winrec/README.md findings 137-138): the "no copy made" notice after an uninstall and a new install.

Seen on VM 118: right after 0.2.490 replaced 0.2.487 the room said "C: is full: edits inside files there can't be undone for
now." with 41.96 GB free on C:. What was true (run-17/n28-look-before.txt): ScriptKitty held 48 of its own copies of C:
(its CAP, a COUNT), kept through the uninstall because copies that are not ScriptKitty's sat under them, so deleting its
oldest would have made Windows delete those too. "Full" read as a full disk.

c_fresh_install_no_full_notice: a "no copy made" record left by the install before is not told by the next one (the
  uninstall clears it; the notice re-checks the count), and comes back only when the new service itself refuses a copy.
  CONTROL: with main's behaviour patched back in (no clearing, the old flag trusted) the same steps tell it.
c_full_notice_says_copies_not_disk: the notebook and room lines say it is ScriptKitty's limit of copies and why, never
  "full", fit the room at both widths (the room's own code in node), no "watch", no path backslash.
  CONTROL: main's two sentences fail the same judge.
NOT covered: real Windows (that is run 17), Mac/Linux (they have no shadow copies). Last line: "N ok, M FAIL"."""
import importlib.util
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.dont_write_bytecode = True


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


cc = _load('cwc', os.path.join(HERE, 'check-win-copies.py'))
u, win, words, server, need = cc.u, cc.win, cc.words, cc.server, cc.need

# main's words before n28, kept only as the control's input
MAIN_SHORT = "%s is full: edits inside files there can't be undone for now."
MAIN_NOTE = ("%s is full of saved copies, and making another would make Windows delete one of your restore points, so I'm not "
             "making one. Until space frees up, edits made inside files on %s can't be put back; deleted and replaced files "
             "still can.")


def limit_lines(folder, app):
    """The notebook's "no copy made" lines and the room's standing line, as the window shows them."""
    notes, head = cc.window(folder, app)
    mine = [n for n in notes if 'as I keep' in n or 'is full' in n]
    short = head.get('short') if isinstance(head, dict) else None
    return mine, short if short and ('copy limit' in short or 'is full' in short) else None


def refused(k, vol):
    ent, why = k.make_copy(vol)
    need(not ent and 'restore point' in why, 'setup: a copy was made or no reason: %r %r' % (ent, why))


def fresh_install_tells(case):
    """The steps of run 16 in the fakes: a refusal recorded, then the uninstall (ours left above the copies that are not
    ours, as on VM 118), then the new install's window. -> (told after the reinstall?, told after a new refusal?), and a
    second shape: Windows cleared some of ours since the record, so the count is under the cap."""
    plat, k, v, folder, vol, ours, restore = cc.rig(case, before=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    k.cfg.cap = 3
    plat.clock += 100
    refused(k, vol)
    cc.look(k, v, plat, vol)
    need(limit_lines(folder, app)[0], 'setup: the refusal was not told before the uninstall: %r' % (cc.window(folder, app),))
    out = []
    win.remove_own_copies(plat, k.cfg, say=out.append)
    need(len(k.reg.ours(vol)) == 3 and set(restore) <= set(plat.live), 'setup: the uninstall removed copies here: %r' % out)
    app2 = server.App(os.path.join(ROOT, 'ui', 'web'))          # the new install's window, same state folder
    cc.look(k, v, plat, vol)
    after_reinstall = any(limit_lines(folder, app2))
    plat.clock += 100
    refused(k, vol)                                               # the new service refuses a copy itself
    cc.look(k, v, plat, vol)
    after_refusal = any(limit_lines(folder, app2))
    # second shape: the record stands, but Windows has since removed one of ours (two looks), so ours is under the cap
    plat, k, v, folder, vol, ours, restore = cc.rig(case + '-b', before=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    k.cfg.cap = 3
    plat.clock += 100
    refused(k, vol)
    plat.live.pop(ours[-1])
    cc.look(k, v, plat, vol)
    need(len(k.reg.ours(vol)) == 2, 'setup: ours %d' % len(k.reg.ours(vol)))
    under_cap = any(limit_lines(folder, app))
    return after_reinstall, after_refusal, under_cap


def c_fresh_install_no_full_notice():
    told, back, under = fresh_install_tells('fn-fresh')
    need(not told, 'the new install told the old install\'s "no copy made" record')
    need(back, 'after the new service refused a copy itself, nothing was told (the notice was silenced, not fixed)')
    need(not under, 'told while ScriptKitty holds fewer copies than its cap')
    # CONTROL: main's behaviour (the uninstall leaves the record, the notice trusts it) tells it: the check can fail
    with u.Patch(win.Registry, 'clear_all_skipped', lambda self: None), \
            u.Patch(win.Views, '_skip_holds', lambda self, vol: len(self.k.reg.ours(vol))):
        told, back, under = fresh_install_tells('fn-fresh-ctl')
    need(told and under, 'CONTROL: with main\'s behaviour patched in the notice was not told (%r, %r): the check cannot fail'
         % (told, under))


def judge(note, short, vol):
    """What is wrong with a "no copy made" notebook line and room line for drive vol. -> [problems]"""
    bad = []
    for name, t in (('notebook', note), ('room', short)):
        lo = t.lower()
        if 'full' in lo:
            bad.append('%s says "full": %r' % (name, t))
        if 'cop' not in lo:
            bad.append('%s does not say copies: %r' % (name, t))
        if 'watch' in lo or '\\' in t:
            bad.append('%s has a word a person should not read: %r' % (name, t))
        if vol not in t:
            bad.append('%s does not name the drive: %r' % (name, t))
    if 'limit' not in short.lower():
        bad.append('room line does not say it is a limit: %r' % short)
    if not re.search(r'as many .*as i keep', note.lower()):
        bad.append('notebook does not say it is the number of copies kept: %r' % note)
    if "isn't mine" not in note or "another program's" not in note:
        bad.append('notebook does not say the older copy is not ScriptKitty\'s (VM 118 had no restore point): %r' % note)
    if 'space frees up' in note.lower():
        bad.append('notebook says space is what ends it: %r' % note)
    return bad


def fits(short):
    """The room's own wrap in node at both widths: -> [problems]. No node: a missing result, said as a problem."""
    fit = _load('crf', os.path.join(ROOT, 'tests', 'words', 'check-room-fit.py'))
    import subprocess
    if subprocess.run(['which', 'node'], capture_output=True).returncode:
        return ['node is not installed: the room fit was not checked']
    return ['room line cut at %d px: %r' % (w, fit.say([short], w)) for w in (240, 135) if ' '.join(fit.say([short], w)) != short]


def c_full_notice_says_copies_not_disk():
    now = time.time()
    for vol, have in (('C:\\', 48), ('D:\\', 48), ('C:\\', None)):
        x = {'vol': vol, 'n': 0, 't': now - 60, 'oldest': None, 'skipped': now - 60}
        if have:
            x['ours'] = have
        got = [c for c in words.cleared_notices({'cleared': [x]}, now) if c.get('kind') == 'skipped']
        need(len(got) == 1, 'no single "no copy made" notice for %r: %r' % (x, got))
        d = words._vol_label(vol)
        bad = judge(got[0]['text'], got[0]['short'], d) + fits(got[0]['short'])
        need(not bad, '; '.join(bad))
        need(('I have 48 saved copies of %s' % d in got[0]['text']) == bool(have), 'the count: %r' % got[0]['text'])
    # through the service and the window, as on VM 118: 3 of ours at a cap of 3, copies that are not ours under them
    plat, k, v, folder, vol, ours, restore = cc.rig('fn-words', before=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    k.cfg.cap = 3
    plat.clock += 100
    refused(k, vol)
    cc.look(k, v, plat, vol)
    notes, short = limit_lines(folder, app)
    d = words._vol_label(vol)
    need(len(notes) == 1 and short, 'window: %r %r' % (notes, short))
    need(not judge(notes[0], short, d) and notes[0].startswith('I have 3 saved copies of %s' % d), 'window: %r %r' % (notes, short))
    # CONTROL: main's two sentences fail the same judge (so the judge can fail)
    for d in ('C:', 'D:'):
        need(judge(MAIN_NOTE % (d, d), MAIN_SHORT % d, d), 'CONTROL: main\'s sentences passed the judge for %s' % d)


CHECKS = [('n28 c_fresh_install_no_full_notice: an old install\'s "no copy made" record is not told after an uninstall and a new '
           'install, nor under the cap; it comes back when the new service refuses a copy; CONTROL: main\'s behaviour tells it',
           c_fresh_install_no_full_notice),
          ('n28 c_full_notice_says_copies_not_disk: notebook and room say the copy limit and why, never "full", fit the room; '
           'CONTROL: main\'s sentences fail', c_full_notice_says_copies_not_disk)]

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
