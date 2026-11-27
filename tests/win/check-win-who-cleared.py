#!/usr/bin/env python3
"""n28's tail (real run 18, 22 Nov, 0.2.557, sandbox/winrec/README.md finding 144): who removed a shadow copy.

Seen on VM 118: a restore point (a copy that is not ScriptKitty's) deleted BY HAND with `vssadmin delete shadows /shadow={id}`;
the notebook then said "Windows cleared one of its own restore copies on C: (restore points, or another program's copies).",
crediting Windows with a person's delete. Windows writes its own record when IT deletes copies to make room (System log,
Volsnap 33 one per copy, real run 6 finding 63; 25/35/36 for every copy of a volume); a person's or a program's delete writes
none (finding 144), nor does Windows' 64-copy limit (finding 142).

c_hand_deleted_names_nobody: run 18's scenario in the fakes: a restore point under ours deleted with no Volsnap event: the
  notebook says plainly that a copy that isn't ScriptKitty's is gone and names nobody; the same for a copy of ours (and the
  room's standing line for ours stays). No room line for theirs, no "watch", no backslash.
c_windows_named_with_its_event: the same removals WITH Windows' event (33 per copy, 25 for all): Windows is named, as before.
c_evidence_must_match: an event on another drive, a Volsnap 95, an event from before the look that last listed the copy, a
  log that cannot be read: nobody named. One 33 for two copies: only one is Windows', the other is said as gone. An event
  given to one copy is not given again (windows_took's `used`).
c_old_record_names_nobody: a cleared.json written before this fix (0.2.557: `others`/`n` with no *_win) names nobody.
c_volsnap_reader: Platform.volsnap_cleared's PowerShell asks the System log for volsnap 25,33,35,36 from a time and treats
  "no events" as an empty answer, any other failure as unreadable (None); its lines parse to drive, time, record.
CONTROL (in file): with windows_took giving every gone copy to Windows (the code before this fix) c_hand_deleted_names_nobody
  fails. CONTROL (outside): this file run in a tree at the parent commit fails (tests/win/who-cleared-control.txt).
NOT covered here: real Windows (run 19). Last line: "N ok, M FAIL"."""
import importlib.util
import json
import os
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


def _log(plat):
    """The fake's System log (kept here too, so this file runs against the parent's fake for the control)."""
    if not isinstance(getattr(plat, 'volsnap', None), list):
        plat.volsnap = []
    if not getattr(plat, '_log_here', False):
        plat.volsnap_cleared = lambda since: [e for e in plat.volsnap if e['t'] >= since]
        plat._log_here = True
    return plat.volsnap


def by_hand(plat, sid):
    """A person (vssadmin delete shadows /shadow={id}, as in run 18) or a program removes copy sid: no Volsnap event."""
    _log(plat)
    plat.live.pop(sid)


def by_windows(plat, sid, eid=33, vol=None, t=None):
    """Windows removes copy sid to make room and writes its Volsnap event (eid) for vol at time t."""
    ev = _log(plat)
    plat.live.pop(sid)
    ev.append({'rec': len(ev) + 101, 'id': eid, 't': plat.clock if t is None else t, 'vol': plat.vol if vol is None else vol})


def lines(case, act, before=True):
    """rig (3 of ours, 2 restore points under them with before=True), one look, act(plat, ours, restore), two looks.
    -> (notebook lines about it, room headline, status 'cleared')"""
    plat, k, v, folder, vol, ours, restore = cc.rig(case, before=before)
    _log(plat)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    cc.look(k, v, plat, vol)
    act(plat, ours, restore)
    cc.look(k, v, plat, vol)
    notes, head = cc.window(folder, app)
    return notes, head, u.read_view(folder)['status'].get('cleared')


def plain(t):
    return 'watch' not in t.lower() and '\\' not in t


def c_hand_deleted_names_nobody():
    notes, head, st = lines('who-hand-rp', lambda p, o, r: by_hand(p, r[0]))
    need(len(notes) == 1, 'notebook lines: %r (status %r)' % (notes, st))
    n = notes[0]
    need('Windows' not in n, 'a restore point deleted by hand is credited to Windows: %r' % n)
    need("isn't mine" in n and 'gone' in n and plain(n), 'the line does not say plainly that a copy not ScriptKitty\'s is gone: %r' % n)
    need(not head, 'the room carries a line for a copy that is not ScriptKitty\'s: %r' % head)
    # a copy of ours deleted by hand: nobody named, and the room's line about what can't be put back stays
    notes, head, st = lines('who-hand-ours', lambda p, o, r: by_hand(p, o[0]))
    need(len(notes) == 1 and 'Windows' not in notes[0] and "can't be put back now." in notes[0] and plain(notes[0]),
         'a copy of ours deleted by hand: %r' % notes)
    need(head and "can't be put back now." in (head.get('short') or '') and 'Windows' not in (head.get('short') or ''),
         'room line for ours: %r' % head)
    # both at once, by hand
    notes, head, st = lines('who-hand-both', lambda p, o, r: (by_hand(p, o[0]), by_hand(p, r[0]), by_hand(p, r[1])))
    need(len(notes) == 1 and 'Windows' not in notes[0] and "2 restore copies that aren't mine are gone" in notes[0],
         'ours and two restore points by hand: %r' % notes)


def c_windows_named_with_its_event():
    notes, head, st = lines('who-win-rp', lambda p, o, r: by_windows(p, r[0]))
    need(len(notes) == 1 and notes[0].startswith('Windows cleared a restore copy on ') and "its own" not in notes[0]
         and 'none of mine were cleared' in notes[0], 'restore point with Volsnap 33: %r' % notes)
    need(not head, 'room line: %r' % head)
    notes, head, st = lines('who-win-ours', lambda p, o, r: by_windows(p, o[0]))
    need(len(notes) == 1 and notes[0].startswith('Windows cleared some of my older copies on ') and 'gone' not in notes[0],
         'ours with Volsnap 33: %r' % notes)
    # Volsnap 25 (every copy of the volume deleted for lack of space): one event, all of them Windows'
    def all25(p, o, r):
        ev = _log(p)
        for i in list(o) + list(r):
            p.live.pop(i)
        ev.append({'rec': 900, 'id': 25, 't': p.clock, 'vol': p.vol})
    notes, head, st = lines('who-win-25', all25)
    d = words._vol_label(st[0]['vol']) if st else '?'
    need(len(notes) == 1 and notes[0].startswith('Windows cleared my older copies on ') and 'gone' not in notes[0]
         and notes[0].endswith('Windows also cleared 2 restore copies on %s that aren\'t mine to make room.' % d),
         'Volsnap 25: %r' % notes)


def c_evidence_must_match():
    cases = [
        ('who-other-drive', lambda p, o, r: by_windows(p, r[0], vol='Q:\\')),
        ('who-95', lambda p, o, r: by_windows(p, r[0], eid=95)),
        ('who-too-early', lambda p, o, r: by_windows(p, r[0], t=p.clock - 3600)),
    ]
    for case, act in cases:
        notes, head, st = lines(case, act)
        need(len(notes) == 1 and 'Windows' not in notes[0] and "isn't mine" in notes[0], '%s: %r' % (case, notes))

    def unreadable(p, o, r):
        by_windows(p, r[0])
        p.volsnap_cleared = lambda since: None
    notes, head, st = lines('who-unreadable', unreadable)
    need(len(notes) == 1 and 'Windows' not in notes[0], 'log unreadable: %r' % notes)

    def one_for_two(p, o, r):
        by_windows(p, r[0])
        by_hand(p, r[1])
    notes, head, st = lines('who-one-for-two', one_for_two)
    need(len(notes) == 1 and notes[0].startswith('Windows cleared a restore copy on ') and "its own" not in notes[0]
         and "and 1 more that isn't mine is gone" in notes[0], 'one Volsnap 33, two restore points gone: %r' % notes)
    # windows_took itself: oldest first; an event given once is not given again
    used = set()
    ev = [{'rec': 1, 'id': 33, 't': 1000.0, 'vol': 'C:\\'}]
    gone = [{'id': 'b', 't': 20.0, 'since': 990.0}, {'id': 'a', 't': 10.0, 'since': 990.0}]
    need(win.windows_took('C:\\', gone, ev, used, 1010.0) == {'a'}, 'oldest first')
    need(win.windows_took('C:\\', [{'id': 'c', 't': 30.0, 'since': 990.0}], ev, used, 1010.0) == set(), 'an event used twice')
    need(win.windows_took('C:\\', [{'id': 'd', 't': None, 'since': 990.0}, {'id': 'e', 't': 5.0, 'since': 990.0}],
                          [{'rec': 2, 'id': 33, 't': 1000.0, 'vol': 'C:\\'}], set(), 1010.0) == set(),
         'one event, two copies, one of unknown age: someone was credited')
    need(win.windows_took('C:\\', gone, None, set(), 1010.0) == set(), 'no log: someone was credited')
    # an event that names a copy's device (real run 19) credits that copy and no other, whatever the count or age
    dv = lambda n: '\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy%d' % n      # noqa: E731
    gone = [{'id': 'old', 't': 10.0, 'since': 990.0, 'dev': dv(2)}, {'id': 'new', 't': 20.0, 'since': 990.0, 'dev': dv(5)}]
    need(win.windows_took('C:\\', gone, [{'rec': 7, 'id': 33, 't': 1000.0, 'vol': 'C:\\', 'dev': 'harddiskvolumeshadowcopy5'}],
                          set(), 1010.0) == {'new'}, 'the event named copy 5: the oldest was credited instead')
    need(win.windows_took('C:\\', gone, [{'rec': 8, 'id': 33, 't': 1000.0, 'vol': 'C:\\', 'dev': 'harddiskvolumeshadowcopy9'}],
                          set(), 1010.0) == set(), 'an event naming another copy credited one of these')


def c_old_record_names_nobody():
    plat, k, v, folder, vol, ours, restore = cc.rig('who-old-record', before=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    now = plat.now()
    with open(k.reg.cf, 'w', encoding='utf-8') as f:     # what 0.2.557 wrote after run 18's hand delete
        json.dump({vol: {'others': 1, 'others_t': now}}, f)
    v.written.clear()
    v.pump(force=True)
    notes, head = cc.window(folder, app)
    need(len(notes) == 1 and 'Windows' not in notes[0] and "isn't mine" in notes[0], 'old record, theirs: %r' % notes)
    with open(k.reg.cf, 'w', encoding='utf-8') as f:
        json.dump({vol: {'n': 1, 't': now, 'others': 2, 'others_t': now}}, f)
    v.written.clear()
    v.pump(force=True)
    notes, head = cc.window(folder, app)
    need(len(notes) == 1 and 'Windows' not in notes[0] and "can't be put back now." in notes[0], 'old record, ours: %r' % notes)


def c_volsnap_reader():
    need(hasattr(win, 'parse_volsnap_lines') and hasattr(win.Platform, 'volsnap_cleared'), 'no Volsnap reader')
    ft = int((1795000000.5 + 11644473600.0) * 1e7)
    got = win.parse_volsnap_lines('33|4711|%d|C:|HarddiskVolumeShadowCopy5\r\n25|4712|%d|\njunk line\n36|x|1|D:\n' % (ft, ft))
    need(len(got) == 2 and got[0]['vol'] == 'C:\\' and got[0]['rec'] == 4711 and got[0]['id'] == 33
         and abs(got[0]['t'] - 1795000000.5) < 0.01 and got[1]['vol'] is None
         and got[0]['dev'] == 'harddiskvolumeshadowcopy5' and got[1]['dev'] is None, 'parsed: %r' % got)
    # run 19: the event's Properties[0] is \Device\HarddiskVolumeShadowCopy5, the copy's DeviceObject
    # \\?\GLOBALROOT\Device\HarddiskVolumeShadowCopy5: the same copy
    need(win.shadow_dev('\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy5') == win.shadow_dev('\\Device\\HarddiskVolumeShadowCopy5')
         == 'harddiskvolumeshadowcopy5' and win.shadow_dev('C:') is None, 'device names do not match')
    asked = []

    class R:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ''
    p = win.Platform()
    with u.Patch(win.Platform, '_ps', staticmethod(lambda script, vol=None: (asked.append(script), R(0, '33|9|%d|C:\n' % ft))[1])):
        got = p.volsnap_cleared(1795000000.0)
    s = asked[0]
    # StartTime as a LOCAL DateTime: with FromFileTimeUtc Get-WinEvent found none of the three Volsnap 33 on real run 19
    # (sandbox/winrec/run-19/r19-query-forms.txt: "ids + utc time: 0", "ids + local time: 3")
    need("ProviderName='volsnap'" in s and 'Id=25,33,35,36' in s and 'StartTime=$s' in s and 'NoMatchingEventsFound' in s
         and '[DateTime]::FromFileTime(%d)' % int((1795000000.0 + 11644473600.0) * 1e7) in s and 'FromFileTimeUtc' not in s,
         'the script: %s' % s)
    need('HarddiskVolumeShadowCopy' in s, 'the script does not read the device the event names: %s' % s)
    need(got and got[0]['vol'] == 'C:\\', 'answer: %r' % got)
    with u.Patch(win.Platform, '_ps', staticmethod(lambda script, vol=None: R(2, ''))):
        need(p.volsnap_cleared(1.0) is None, 'a failed read is not None')
    with u.Patch(win.Platform, '_ps', staticmethod(lambda script, vol=None: R(0, ''))):
        need(p.volsnap_cleared(1.0) == [], 'no events is not an empty list')


def c_control_old_rule_credits_windows():
    """CONTROL: every gone copy given to Windows (the rule before this fix): c_hand_deleted_names_nobody fails."""
    with u.Patch(win, 'windows_took', lambda vol, gone, events, used, now: {g['id'] for g in gone}):
        try:
            c_hand_deleted_names_nobody()
        except AssertionError as e:
            print('      control failed as it should: %s' % str(e)[:160])
            return
    raise AssertionError('CONTROL: with every copy credited to Windows the check still passed')


CHECKS = [('n28 tail c_hand_deleted_names_nobody: run 18\'s hand-deleted restore point (and a copy of ours) name nobody', c_hand_deleted_names_nobody),
          ('n28 tail c_windows_named_with_its_event: Volsnap 33 per copy / 25 for all: Windows named', c_windows_named_with_its_event),
          ('n28 tail c_evidence_must_match: other drive, 95, too early, unreadable log: nobody; one 33 for two: one', c_evidence_must_match),
          ('n28 tail c_old_record_names_nobody: a 0.2.557 cleared.json names nobody', c_old_record_names_nobody),
          ('n28 tail c_volsnap_reader: the System log query and its parse', c_volsnap_reader),
          ('n28 tail CONTROL: the old rule (all credited to Windows) fails the hand-delete check', c_control_old_rule_credits_windows)]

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
