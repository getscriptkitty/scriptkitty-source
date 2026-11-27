#!/usr/bin/env python3
"""Checks born from the REAL Windows run of 2026-11-15 (VM 118, build 0.2.334; sandbox/winrec/README.md findings 23, 25, 27).

Real data: tests/win/fixtures/real-118/ holds the run's own files, pulled from the stopped VM with the guest agent: diary.jsonl
(every change line of the run, 2,320 of them, with the agent's cloud calls), cloud-diary.jsonl (the cloud proxy's own copy),
view.json (what the service had written for the person `dev` at the end of the run), marks.jsonl, shadows.json. Nothing in them is
a secret (file names, times, sizes and shadow ids; no key, token or password; checked by grep). The Pi cannot make C:\\ or D:\\
paths, so the checks move C:\\Users\\dev under a fake profile and D:\\ under a fake disk (as check-win-ui.py's recorded run does) and
shift every time so the last line is a moment ago; the SIDs are swapped for the fake person's.

Each defect of the run has a check here that runs on the real lines (or, where the real run's files cannot be replayed, on a
fake world made to the same shape), and each check is run a second time with its fix cut out: that run must FAIL.

  two_lines_one_write            r1: one write, two change lines 18 s apart from one shadow: the window's Undo of the later group
  refused_undo_keeps_lines       r2: a refused undo leaves the line (and its Undo) in the notebook, with the refusal beside it
  second_wreck_shows             r3: a second wreck after churn is in the notebook and tips the room
  plant_calm_before_agent        r4: making files on D: (nothing could be saved yet) does not tip the plant
  person_undo_leaves_system_files  r4: a person's undo and go-back leave the system's own files alone and never offer them
  cloud_burst_real_pace          r5: the agent's four cloud deletes, 13 s, 1 s, 1 s apart, are one line

NOT covered (only a real Windows proves it): the real shadow copies, the real UI in Edge, the real service clock.
Run: python3 tests/win/check-win-real-diary.py
"""
import importlib.util
import json
import os
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
SCR = os.environ.get('SK_SCRATCH', '/tmp/sk-winreal-scratch')
os.environ.setdefault('SK_SCRATCH', SCR)
REAL = os.path.join(HERE, 'fixtures', 'real-118')
SID_DEV = 'S-1-5-21-1058359373-2028807748-4039867851-1001'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, words, moments, engine, server, cw = ui.win, ui.words, ui.moments, ui.engine, ui.server, ui.cw
need, Service, via_engine, read_view, Patch, mk, ev = ui.need, ui.Service, ui.via_engine, ui.read_view, ui.Patch, ui.mk, ui.ev
SID_A = ui.SID_A


def real_lines():
    out = [json.loads(x) for x in open(os.path.join(REAL, 'diary.jsonl'), encoding='utf-8')]
    need(len(out) == 2320 and out[0]['n'] == 1 and out[-1]['n'] == 2320, 'the real diary fixture is not whole')
    return out


def n_of(lines, op, tail):
    return [x['n'] for x in lines if x.get('op') == op and x.get('path', '').endswith(tail)]


def real_world(case, until_n):
    """The real diary up to line `until_n`, through the real Views, into the fake person's view.json. Returns
    (plat, k, v, folder, lines, app) with every time shifted so the last line is 20 s old."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    lines = [x for x in real_lines() if x['n'] <= until_n]
    delta = time.time() - 20 - max(x['t'] for x in lines)
    vol = os.path.dirname(os.path.dirname(pa))

    def tr(p):
        if p.lower().startswith('c:\\users\\dev'):
            return pa + p[len('C:\\Users\\dev'):].replace('\\', '/')
        if p.lower().startswith('d:\\'):
            return os.path.join(vol, 'D', p[3:].replace('\\', '/'))
        return p
    with open(k.diary.path, 'w', encoding='utf-8') as f:
        for x in lines:
            x = json.loads(json.dumps(x))
            x['t'] += delta
            if isinstance(x.get('kept'), dict) and 'st' in x['kept']:
                x['kept']['st'] += delta
            for key in ('path', 'from'):
                if isinstance(x.get(key), str) and x.get('op') != 'adapter':
                    x[key] = tr(x[key])
            if x.get('owner') == SID_DEV:
                x['owner'] = SID_A
            f.write(json.dumps(x, separators=(',', ':')) + '\n')
    plat.clock = time.time()
    v.pump(force=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    return plat, k, v, folder, lines, app


def room_of(app, folder):
    return via_engine(folder, app.room)


# ------------------------------------------------------------------------------------------------ r4: the plant is calm
def c_plant_calm_before_agent():
    """THE PLANT WAS FALLEN BEFORE ANY AGENT RAN (finding 25, shot 08-a). The real diary up to the line just before the agent's
    first delete (n 707): mkproj made 10 files on D:\\proj and wrote each once more at the same second, before the first shadow
    copy of D:. Ten `change` lines were kept as "none: no shadow copy had been made before this change", so the group said
    lost 10, and moments.py calls a group with lost > 0 big. Nothing the person had was lost: the files were made a moment
    earlier. Now such a line is not lost. CONTROL: with the old counting the same lines tip the plant."""
    plat, k, v, folder, lines, app = real_world('r4calm', 707)
    need(lines[-1]['n'] == 707 and not any(x['n'] > 707 for x in lines), 'control: the slice is not the pre-agent diary')
    # (the fake paths of C: and D: share their first two characters, which Views.fold reads as one drive, so the two mkproj
    # bursts are one group of 20 creates and 20 writes here; on the real box they were two groups and D:'s said lost 10)
    d = [g for g in read_view(folder)['list']['groups'] if g['counts'].get('create', 0) >= 10]
    need(d and d[0]['counts'].get('change', 0) >= 10, 'control: the mkproj group is not in the view: %s' % d)
    need(d[0]['lost'] == 0, 'the made-then-written files of D: still count as lost: %s' % d[0])
    m = room_of(app, folder)
    big = [x for x in m['moments'] if x['size'] == 'big']
    need(not big and not any(x['open'] for x in m['moments']), 'the plant is down before any agent ran: %s'
         % [(x['line']['text'], [o['thing'] for o in x['open']]) for x in big])
    with Patch(win, 'NO_SHADOW_YET', 'never matches'):          # the old counting: every unkept line is lost
        plat, k, v, folder, lines, app = real_world('r4calm-control', 707)
        m = room_of(app, folder)
    need([x for x in m['moments'] if x['size'] == 'big'], 'CONTROL: with the old counting the plant still stays up, the check cannot fail')


# ------------------------------------------------------------------------------------------------ r5: the cloud burst
def c_cloud_burst_real_pace():
    """THE AGENT'S FOUR CLOUD DELETES WERE TWO LINES (finding 23): the calls went out at 20:17:52, 20:18:05, 20:18:06 and 20:18:07
    (each one starts a Python and goes through the proxy), and CLOUD_GAP was 4 s. Run on the real cloud lines (n 694, 695, 728,
    729, all dev's): one burst. The bucket setup two minutes before (n 125 to 128) is another."""
    cl = [x for x in real_lines() if win.cloud_view(x) is not None]
    need(len(cl) == 12 and all(x.get('owner') == SID_DEV for x in cl), 'control: the real cloud lines are not what was recorded')
    runs = win.Views.cloud_runs(cl)
    agent = [sorted(x['n'] for x in r) for r in runs if 694 in {x['n'] for x in r}]
    need(agent == [[694, 695, 728, 729]], 'the agent\'s deletes are not one line: %s' % [sorted(x['n'] for x in r) for r in runs])
    need(not any(125 in {x['n'] for x in r} and 694 in {x['n'] for x in r} for r in runs), 'the setup and the agent are one line')
    with Patch(win, 'CLOUD_GAP', 4.0):                           # the old gap: the control
        old = [sorted(x['n'] for x in r) for r in win.Views.cloud_runs(cl) if 694 in {x['n'] for x in r}]
    need(old == [[694]], 'CONTROL: with the 4 s gap the agent\'s deletes are still one line: %s' % old)


# ------------------------------------------------------------------------------------------------ r3: the second wreck
def c_second_wreck_shows():
    """THE SECOND WRECK NEVER SHOWED (finding 25): 6 deletes at 20:28:16 (n 1092 to 1097) and the notebook, reopened at 20:29:30,
    said one big change "since 20:29". Cause, from the real diary: Edge starting wrote 661 AppData groups in the 30 s after the
    wreck, and the notebook asks for the last 200 groups, so the wreck was no longer among them (at 20:29:00 it still was).
    The window's list now keeps the person's own changes first and the churn only in what is left. CONTROL: the plain last-200
    slice loses the wreck again."""
    t92 = [x['t'] for x in real_lines() if x['n'] == 1092][0]
    until = max(x['n'] for x in real_lines() if x['t'] <= t92 + 74)
    plat, k, v, folder, lines, app = real_world('r3', until)
    need(until > 1700, 'control: the reopen at 20:29:30 is a slice of %d lines' % until)
    wreck = 1092            # the first of the six deletes of the second wreck
    need(sorted(n_of(lines, 'delete', 'proj\\notes1.txt'))[-1] == wreck, 'control: n 1092 is the last delete of notes1')
    st = via_engine(folder, lambda: app.state(raw=True))
    listed = {g['id'] for g in st['raw']['list']['groups']}
    need(len(st['raw']['list']['groups']) <= 200 and wreck in listed, 'the wreck (%d) is not in the notebook\'s 200: %d groups' % (wreck, len(listed)))
    m = room_of(app, folder)
    opened = [o['id'] for x in m['moments'] for o in x['open']]
    need(wreck in opened, 'the room does not hold the second wreck open: open %s' % opened)
    # and the view itself keeps it however much churn follows: 2,500 AppData groups after a wreck an hour old
    from_view = read_view(folder)['list']['groups']
    own = [g for g in from_view if g['id'] == wreck]
    flood = [dict(g, id=100000 + i, t0=g['t1'] + i, t1=g['t1'] + i + 1) for i, g in enumerate([g for g in from_view if 'AppData' in g['where']][:50] * 50)]
    kept = win.Views.cap_groups(own + flood)
    need(any(g['id'] == wreck for g in kept) and len(kept) <= win.VIEW_LINES, 'the view cap lost the wreck among %d churn groups' % len(flood))
    need(len([g for g in kept if g['id'] >= 100000]) <= win.QUIET_LINES, 'the churn took more than its share of the view')
    # the control: the notebook's plain last-200 slice loses the same wreck
    with Patch(engine, '_newest_first_limit', lambda groups, limit: groups[-limit:]):
        st2 = via_engine(folder, lambda: app.state(raw=True))
    need(wreck not in {g['id'] for g in st2['raw']['list']['groups']}, 'CONTROL: the plain slice still lists the wreck, the check cannot fail')


# ------------------------------------------------------------------------------------------------ r1 / r2: the two lines
def two_line_world(case, gap=18.0, foreign=False):
    """The real run's D:\\proj in a fake world: five files, a shadow copy, then each file written ONCE by an agent, and the same
    five lines again `gap` seconds later, both kept from the same shadow (the two groups of n 714 and 738). `foreign`: another
    program's change of notes0 recorded after the shadow and BEFORE the agent's, from no shadow copy."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    fs = [os.path.join(pa, 'proj', 'notes%d.txt' % i) for i in range(5)]
    for i, f in enumerate(fs):
        cw.wr(f, b'orig%d' % i)
    k.scan()
    k.tick()
    plat.clock += 120
    if foreign:
        k.diary.append({'op': 'change', 'path': fs[0], 't': plat.now(), 'size': 1,
                        'kept': {'how': 'none', 'why': 'a test: another program'}})
        plat.clock += 1
    for rnd in (1, 2):
        for f in fs:
            with open(f, 'wb') as fh:
                fh.write(b'junk%d' % rnd)
        with Patch(win, 'LATE_ECHO', 0.0):          # the lines of the real run were written before the late echo was dropped
            ev(plat, k, *[(win.MODIFIED, f) for f in fs])
        plat.clock += gap
    v.pump(force=True)
    gs = sorted([g for g in read_view(folder)['list']['groups'] if g['destructive'] and g['counts'].get('change')], key=lambda g: g['id'])
    need(len(gs) == 2 and all(g['n'] == 5 for g in gs), 'control: two groups of five expected, got %s' % [(g['id'], g['n']) for g in gs])
    return plat, k, v, pa, folder, fs, gs


def c_two_lines_one_write():
    """THE WINDOW'S UNDO REFUSED EVERY FILE OF D: (finding 27): one write of each file came as two lines (n 714 to 718 at 20:17:48
    and 738 to 742 at 20:18:06), both kept from the shadow of 20:15:55. Undo on the LATER group asked the engine to put back
    738 and it refused ("changed again after the last shadow copy") because of line 714, the same change. Administrator `sk undo 714`
    worked. Now the later group is put back from the oldest line of each path that has the same shadow, and both groups say
    undone. SAFETY KEPT: a change of the file by something else (another source) after the shadow still refuses that file.
    CONTROL: the old selection (the group's own lines) refuses all five, as the real run did."""
    plat, k, v, pa, folder, fs, gs = two_line_world('r1')
    r = v._reply(pa, {'cmd': 'undo', 'id': gs[1]['id']})
    need(r.get('ok') is True and r.get('restored') == 5 and r.get('not_restored') == [], 'the later group: %s' % r)
    v.pump(force=True)
    need([cw.rd(f) for f in fs] == [b'orig%d' % i for i in range(5)], 'not every file has its old bytes: %s' % [cw.rd(f) for f in fs])
    after = {g['id']: g['undone'] for g in read_view(folder)['list']['groups'] if g['id'] in (gs[0]['id'], gs[1]['id'])}
    need(after == {gs[0]['id']: True, gs[1]['id']: True}, 'the two lines of one write are not both undone: %s' % after)
    # the control: the old way, the group's own lines only
    plat, k, v, pa, folder, fs, gs = two_line_world('r1-control')
    with Patch(win.Views, '_oldest_same_change', staticmethod(lambda lines, ns: set(ns))):
        r2 = v._reply(pa, {'cmd': 'undo', 'id': gs[1]['id']})
    need(r2.get('ok') is False and r2.get('restored') == 0 and len(r2.get('not_restored') or []) == 5, 'CONTROL did not refuse the old way: %s' % r2)
    # the safety: a change from outside the group, after the shadow, still refuses (that file only)
    plat, k, v, pa, folder, fs, gs = two_line_world('r1-safety', foreign=True)
    r3 = v._reply(pa, {'cmd': 'undo', 'id': gs[1]['id']})
    need(r3.get('ok') is False and r3.get('restored') == 4 and [x['path'] for x in r3['not_restored']] == [fs[0]], 'safety: %s' % r3)
    need(cw.rd(fs[0]) == b'junk2' and [cw.rd(f) for f in fs[1:]] == [b'orig%d' % i for i in range(1, 5)], 'safety: files %s' % [cw.rd(f) for f in fs])


def c_one_write_one_line():
    """ONE WRITE, ONE LINE (finding 32, n1): the agent wrote each of five D: files once, and the diary got a second `change` line
    for each 18 s later (n 714..718 at 20:17:48, n 738..742 at 20:18:06; today 626..630 and 644..648, 37 s apart). From the real
    lines: every field the line carries is the same (size 14, the same shadow copy of 20:15:55, the same owner), only the time
    differs. What makes Windows send the second event is NOT shown by the fixture (a guess: the file system's late update of the
    folder entry); so the line is dropped where it is written: a change of the same size kept from the same shadow copy within
    LATE_ECHO s of the last diaried change of that path is not written. Here: (a) the real pairs are what the rule drops;
    (b) the fake world, one write reported twice 18 s apart: ONE line per file, one group; (c) KEPT: a real second write of another
    size, and a write after a new shadow copy, each still get their line. CONTROL: with LATE_ECHO 0 the same events give two lines."""
    real = [x for x in real_lines() if x.get('op') == 'change' and x['path'].startswith('D:\\proj\\')]
    pairs = {}
    for x in real:
        if x['n'] < 700:
            continue                    # (n 113.. are mkproj's own lines)
        pairs.setdefault(x['path'], []).append(x)
    both = {p: l for p, l in pairs.items() if len(l) >= 2 and l[0]['n'] in range(714, 719)}
    need(len(both) == 5, 'control: the real run has not five D: files with two change lines: %s' % sorted(both))
    for p, l in both.items():
        a, b = l[0], l[1]
        need(a['size'] == b['size'] and a['kept'] == b['kept'] and a.get('owner') == b.get('owner') and 17 < b['t'] - a['t'] < 19,
             'the real pair of %s differs in more than its time: %s / %s' % (p, a, b))

    def world(case, gap=18.0, second=None, tick=False, bump=False):
        """Five files, written once and reported; then, `gap` s later, reported AGAIN: with no write (second=None, the echo),
        or after a real write of `second` (bump: its last-write time is moved on, as a real write does)."""
        plat, k, v, cli, pa, pb, folder = mk(case)
        fs = [os.path.join(pa, 'proj', 'notes%d.txt' % i) for i in range(5)]
        for i, f in enumerate(fs):
            cw.wr(f, b'orig%d' % i)
        k.scan()
        k.tick()
        plat.clock += 120
        for rnd, data in enumerate((b'junk1', second)):
            for f in fs:
                if data is not None:
                    with open(f, 'wb') as fh:
                        fh.write(data)
                    os.utime(f, ns=(10 ** 18 + rnd * 10 ** 10 * (1 if bump or rnd == 0 else 0),) * 2)
            ev(plat, k, *[(win.MODIFIED, f) for f in fs])
            plat.clock += gap
            if tick:
                k.tick()
        v.pump(force=True)
        ch = [x for x in k.diary.read() if x.get('op') == 'change' and x['path'] in fs]
        gs = [g for g in read_view(folder)['list']['groups'] if g['destructive'] and g['counts'].get('change')]
        return ch, gs

    ch, gs = world('n1')
    need(len(ch) == 5 and len({x['path'] for x in ch}) == 5, 'one write of five files is %d change lines' % len(ch))
    need(len(gs) == 1 and gs[0]['n'] == 5, 'the notebook has %d groups for one write: %s' % (len(gs), [(g['id'], g['n']) for g in gs]))
    ch2, gs2 = world('n1-size', second=b'junk-longer', bump=True)
    need(len(ch2) == 10, 'a real second write of another size lost its line: %d lines' % len(ch2))
    ch4, gs4 = world('n1-same-size', second=b'JUNK2', bump=True)
    need(len(ch4) == 10, 'a real second write of the SAME size (its last-write time moved) lost its line: %d lines' % len(ch4))
    ch3, gs3 = world('n1-shadow', gap=70.0, tick=True)
    need(len(ch3) == 10, 'a write after a new shadow copy lost its line: %d lines' % len(ch3))
    with Patch(win, 'LATE_ECHO', 0.0):
        chc, gsc = world('n1-control')
    need(len(chc) == 10 and len(gsc) == 2, 'CONTROL: without the rule the same events do not give two lines (%d lines, %d groups), the check cannot fail'
         % (len(chc), len(gsc)))


def c_change_line_carries_mtime():
    """EVERY `change` LINE CARRIES THE FILE'S LAST-WRITE TIME (n1, real run 3 finding 45): the diary line had no last-write time, so
    19 pairs of lines in Edge's and Windows search's folders could not be told apart as a late echo of one write or a real second
    write. Now `mt` (ns, the reading `Platform.mtime` gives, the one the echo test uses) is on the line. Here: (a) a write reported
    gives a line whose `mt` is the file's own last-write time; (b) the same write reported again (the echo) gives NO second line;
    (c) a second real write (its last-write time moved, same size) gives a second line with a DIFFERENT `mt`; (d) a file whose
    last-write time cannot be read gets its line without `mt` (the counter falls back to the old rule for it).
    CONTROL: with `Platform.mtime` answering None the same events give lines with no `mt`, so check (a) fails."""
    def world(case, mtime=None):
        plat, k, v, cli, pa, pb, folder = mk(case)
        f = os.path.join(pa, 'AppData', 'Local', 'Microsoft', 'Edge', 'User Data', 'Default', 'Preferences')
        cw.wr(f, b'orig')
        k.scan()
        k.tick()
        plat.clock += 120
        out = []
        ctx = Patch(plat, 'mtime', mtime) if mtime else Patch(plat, 'is_windows', plat.is_windows)
        with ctx:
            for rnd, (data, ns, rep) in enumerate(((b'one-1', 10 ** 18, 1), (None, None, 1), (b'two-2', 10 ** 18 + 7 * 10 ** 9, 1))):
                if data is not None:
                    with open(f, 'wb') as fh:
                        fh.write(data)
                    os.utime(f, ns=(ns, ns))
                ev(plat, k, (win.MODIFIED, f))
                plat.clock += 18
                out.append(os.stat(f).st_mtime_ns)
        ch = [x for x in k.diary.read() if x.get('op') == 'change' and x['path'] == f]
        return ch, out

    def has_mt(ch, st):
        need(len(ch) == 2, 'one write, its echo and a second write are %d change lines, not two' % len(ch))
        need(all(isinstance(x.get('mt'), int) for x in ch), 'a change line has no `mt`: %s' % [x.get('mt', '-') for x in ch])
        need(ch[0]['mt'] == st[0] and ch[1]['mt'] == st[2], '`mt` is not the file\'s last-write time: %s vs %s' % ([x['mt'] for x in ch], st))
        need(ch[0]['mt'] != ch[1]['mt'], 'two real writes carry the same `mt`')

    ch, st = world('mt')
    has_mt(ch, st)
    cu, su = world('mt-none', mtime=lambda p: None)
    need(len(cu) >= 2 and not any('mt' in x for x in cu), 'd: an unreadable last-write time still wrote an `mt`: %s' % [x.get('mt') for x in cu])
    try:
        has_mt(cu, su)
    except AssertionError:
        return
    raise AssertionError('CONTROL did not fail: with no last-write time readable the check still passes')


def c_dups_counter():
    """THE n1 PAIR COUNTER (tests/win/dups.py) KNOWS THE LAST-WRITE TIME: a pair is two consecutive `change` lines for one path within
    120 s with equal size and kept copy and, when both lines carry `mt`, an equal `mt`. Here, on made-up lines: equal `mt` is a pair;
    a different `mt` (a real second write) is not; a line with no `mt` falls back to the old rule (a pair); another size or a path
    two minutes apart is no pair. And the real run-2 diary, which has no `mt`, counts what the old counter counted (205).
    CONTROL: the same lines with `mt` stripped count the different-`mt` write as a pair, so the check can tell them apart."""
    dups = load('dups_counter', os.path.join(HERE, 'dups.py'))
    kept = {'how': 'shadow', 'id': '{X}', 'st': 1.0, 'vol': 'C:\\'}

    def ln(n, t, path, size=10, mt=None, **kw):
        o = {'n': n, 't': t, 'op': 'change', 'path': path, 'size': size, 'kept': kept}
        if mt is not None:
            o['mt'] = mt
        o.update(kw)
        return o
    rows = [ln(1, 100.0, 'C:\\a', mt=5), ln(2, 103.0, 'C:\\a', mt=5),            # an echo: equal mt
            ln(3, 100.0, 'C:\\b', mt=5), ln(4, 103.0, 'C:\\b', mt=9),            # a real second write: other mt
            ln(5, 100.0, 'C:\\c'), ln(6, 103.0, 'C:\\c', mt=9),                  # no mt on one line: old rule
            ln(7, 100.0, 'C:\\d', mt=5), ln(8, 103.0, 'C:\\d', size=11, mt=5),   # another size
            ln(9, 100.0, 'C:\\e', mt=5), ln(10, 400.0, 'C:\\e', mt=5)]           # too far apart
    r = dups.count(rows)
    got = sorted((a['path'], how) for a, b, how in r['pairs'])
    need(got == [('C:\\a', 'mt'), ('C:\\c', 'size+kept')], 'pairs: %s' % got)
    need([a['path'] for a, b in r['not_pairs']] == ['C:\\b'], 'real rewrites: %s' % [a['path'] for a, b in r['not_pairs']])
    need(r['change'] == 10 and r['with_mt'] == 9, 'counts: %s %s' % (r['change'], r['with_mt']))
    bare = [{k: v for k, v in o.items() if k != 'mt'} for o in rows]
    rb = dups.count(bare)
    need(sorted(a['path'] for a, b, how in rb['pairs']) == ['C:\\a', 'C:\\b', 'C:\\c'],
         'CONTROL: with mt stripped the real rewrite of C:\\b is not a pair, the counter cannot tell: %s' % [a['path'] for a, b, how in rb['pairs']])
    need(len(dups.count(real_lines())['pairs']) == 205, 'the real run-2 diary (no mt) does not count 205 pairs')


def c_refused_undo_keeps_lines():
    """AFTER A REFUSED UNDO THE NOTEBOOK HAD NOTHING LEFT TO TAP (finding 27): the D: line and both cloud lines vanished
    ("Only the system's own housekeeping has changed") while D: was still wrecked. Cause, from the real diary: at 20:22:38, 233 groups
    of Edge churn had come after the D: group, and the notebook asks for the last 200. Here: a real refusal (another program's change,
    see c_two_lines_one_write), then 400 churn lines, then the notebook's own list: the refused group is still there with its Undo
    (not marked undone), and the refusal is in plain words. CONTROL: the plain last-200 slice drops the line."""
    def run():
        plat, k, v, pa, folder, fs, gs = two_line_world('r2', foreign=True)
        gid = gs[1]['id']
        reply = v._reply(pa, {'cmd': 'undo', 'id': gid})
        need(reply.get('ok') is False and len(reply.get('not_restored') or []) == 1, 'control: no refusal: %s' % reply)
        for i in range(400):
            k.diary.append({'op': 'change', 'path': os.path.join(pa, 'AppData', 'Local', 'Microsoft', 'Edge', 'User Data', 'f%d.db' % i),
                            't': plat.now(), 'size': 1, 'kept': {'how': 'none', 'why': win.NO_SHADOW_YET}})
        v.pump(force=True)
        st = via_engine(folder, lambda: app.state(raw=True))
        g = [x for x in st['raw']['list']['groups'] if x['id'] == gid]
        need(g and g[0]['undone'] is False, 'the refused line is gone from the notebook (%d groups listed)' % len(st['raw']['list']['groups']))
        ln = words.line(g[0], plat.now())
        need(ln['undo']['can'] is True, 'the refused line has no Undo: %s' % ln['undo'])
        rep = words.report(reply, 'undo')
        said = json.dumps(rep)
        need(rep['outcome'] in ('partly', 'refused') and 'another' in said.lower() or 'changed it' in said or 'a program' in said,
             'the refusal is not said beside the line: %s' % rep.get('outcome'))
        need(not any(w in said.lower() for w in ('watch',)), 'a banned word in the refusal')
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    run()
    old = lambda groups, limit: groups[-limit:]      # noqa: E731
    try:
        with Patch(engine, '_newest_first_limit', old):
            run()
    except AssertionError:
        return
    raise AssertionError('CONTROL did not fail: with the plain last-200 slice the refused line is still in the notebook')


# ------------------------------------------------------------------------------------------------ r4: the system's own files
def system_world(case):
    """Anna's docs file and three of the system's own files in her profile (Edge's profile folder, a temp file, Windows' own
    cache), all deleted or overwritten after T0, plus Ben's file (outside her folders). Nothing here is hers but docs\\a.txt."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    a = os.path.join(pa, 'docs', 'a.txt')
    sysf = [os.path.join(pa, 'AppData', 'Local', 'Microsoft', 'Edge', 'User Data', 'Default', 'Preferences'),
            os.path.join(pa, 'AppData', 'Local', 'Temp', 'x.tmp'),
            os.path.join(pa, 'AppData', 'Local', 'Packages', 'MicrosoftWindows.Client.CBS_x', 'AC', 'state.db')]
    ben = os.path.join(pb, 'secret.txt')
    for p, data in [(a, b'A0'), (ben, b'B0')] + [(s, b'S0') for s in sysf]:
        cw.wr(p, data)
    k.scan()
    k.tick()          # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    T0 = plat.now()
    plat.clock += 1
    os.remove(a)
    for s in sysf:
        os.remove(s)
    os.remove(ben)
    ev(plat, k, (win.REMOVED, a), *[(win.REMOVED, s) for s in sysf], (win.REMOVED, ben))
    for s in sysf:
        cw.wr(s, b'S1-now')
    v.pump(force=True)
    return plat, k, v, pa, folder, a, sysf, ben, T0


def c_person_undo_leaves_system_files():
    """THE HARD RULE OF A PERSON'S UNDO (2026-11-15): a person's undo, from the plant, the notebook, a group Undo or a go-back to a time
    started in the window, leaves alone every file outside their own folders and the covered disks' person-owned places AND the
    system's own files in their profile ("It also puts back 168 of the system's own files" was offered on the real run). Only an
    administrator's own sk back / sk undo touch those. Here: a go-back from the window over a diary that holds system-file lines
    changes none of them, and its confirm text neither counts nor offers them; a single Undo on one of them is refused in plain
    words and writes nothing. CONTROL: with the rule cut out the same go-back puts the system's files back."""
    def run():
        plat, k, v, pa, folder, a, sysf, ben, T0 = system_world('r4sys')
        app = server.App(os.path.join(ROOT, 'ui', 'web'))
        with Service(v) as svc:
            pv = via_engine(folder, lambda: app.preview(T0))
            # the one counted line that says they are LEFT (run 24 finding 189: the preview now says it, as the
            # go-back's reply does) is the only place they may be named; it offers nothing
            leave = [x for x in pv['preview']['sentences'] if x.get('from') == ['system_left']]
            need(all(x['text'].startswith('I would leave ') and "of Windows' own files" in x['text'] for x in leave),
                 'the line for Windows\' own files does not say they are left: %s' % leave)
            text = json.dumps(dict(pv['preview'], sentences=[x for x in pv['preview']['sentences'] if x not in leave]))
            need('puts back' not in text and 'system' not in text.replace("system's own housekeeping, and I leave that alone", ''),
                 'the confirm text offers the system\'s files: %s' % text)
            need(pv['preview']['count'] == 1, 'the confirm counts %s, only docs\\a.txt is hers' % pv['preview']['count'])
            res = via_engine(folder, lambda: app.back(t=T0, raw=True))
            sys_line = [x for x in k.diary.read() if x.get('path') == sysf[0] and x.get('op') == 'delete'][0]
            single = via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': sys_line['n']}, 20))
            time.sleep(0.3)
        need(svc.err is None, 'service raised %r' % svc.err)
        need(cw.rd(a) == b'A0', 'her own file is not back: %r' % cw.rd(a))
        need([cw.rd(s) for s in sysf] == [b'S1-now'] * 3, 'a system file was put back or changed: %s' % [cw.rd(s) for s in sysf])
        need(cw.rd(ben) is None, 'Ben\'s file was put back')
        raw = res['raw']['back']
        seen = len({x['path'] for x in k.diary.read() if x.get('path') in sysf and x.get('op') == 'delete'})
        need(seen >= 2, 'control: the diary holds only %d system-file lines' % seen)
        need(raw.get('restored') == 1 and raw.get('system_left') == seen and not any(x['path'] in sysf for x in raw['not_restored']),
             'go-back reply: %s' % {k_: v_ for k_, v_ in raw.items() if k_ != 'steps'})
        need(single.get('ok') is False and "system's own files" in single.get('say', '') and 'administrator' in single['say'],
             'single undo of a system file: %s' % single)
        need(cw.rd(sysf[0]) == b'S1-now', 'the single undo wrote a system file')
    # the plant and the books are the wreck's own Undo (api/undo with the group's id), never the go-back sign's confirm
    src = open(os.path.join(ROOT, 'ui', 'web', 'room.js'), encoding='utf-8').read()
    need('if (m === ms[found]) { if (!st.cat.walking) { undo(o.ids || [o.id], thing, o.line.many); } return; }' in src and 'api/undo' in src,
         'room.js: the plant\'s tap is not an undo of the wreck\'s own lines')
    run()
    try:
        with Patch(win.Views, 'system_path', staticmethod(lambda p: False)), Patch(
                words, 'back_preview', lambda groups, t, now=None, only=None, full=True, leave_system=False:
                _orig_preview(groups, t, now, only, full, False)):
            run()
    except AssertionError:
        pass
    else:
        raise AssertionError('CONTROL did not fail: with the rule cut out the go-back still leaves the system\'s files alone')
    # the real diary too: the preview of a go-back to before the agent, over the real view, never offers the system's files
    plat, k, v, folder, lines, app = real_world('r4sys-real', 800)
    t_before = min(x['t0'] for x in read_view(folder)['list']['groups'] if x['counts'].get('delete', 0) >= 6) - 1
    # (since row 13, 22 Nov, the preview is the service's dry run of the go-back: the service has to be running to answer it)
    with Service(v):
        pv = via_engine(folder, lambda: app.preview(t_before))['preview']
    sys_rows = [x['path'] for x in (pv.get('plan') or []) + (pv.get('not_put_back') or []) if win.Views.system_path(x['path'])]
    need(not any("system's own files" in x['text'] and 'puts back' in x['text'] for x in pv['sentences']) and not sys_rows,
         'the real run\'s confirm still offers the system\'s files: %s %s' % ([x['text'] for x in pv['sentences']], sys_rows[:3]))
    keep_rule = win.Views.system_path
    with Patch(win.Views, 'system_path', staticmethod(lambda p: False)), Service(v):
        pv2 = via_engine(folder, lambda: app.preview(t_before))['preview']
    sys2 = [x['path'] for x in (pv2.get('plan') or []) + (pv2.get('not_put_back') or []) if keep_rule(x['path'])]
    need(sys2, 'CONTROL: with the rule cut out the dry run still plans none of the system\'s files, the real-diary check cannot fail: %s'
         % [x['text'] for x in pv2['sentences']])


_orig_preview = words.back_preview


CHECKS = [
    ('r4 plant_calm_before_agent: the real diary before the agent ran (10 files made on D: and saved once more, nothing to keep yet) does not tip the plant; '
     'control: counting them as lost does', c_plant_calm_before_agent),
    ('r5 cloud_burst_real_pace: the agent\'s four cloud deletes of the real run (13 s, 1 s, 1 s apart) are ONE line', c_cloud_burst_real_pace),
    ('r3 second_wreck_shows: the second real wreck, with Edge\'s churn after it, is in the notebook\'s list and open in the room; control: the plain last-200 slice loses it',
     c_second_wreck_shows),
    ('r1 two_lines_one_write: the window\'s Undo of the later of two lines of one write puts all five files back and marks both undone; '
     'a change from outside still refuses; control: the old selection refuses', c_two_lines_one_write),
    ('n1 one_write_one_line: one write of five files reported again 18 s later is five lines and one group (real pairs: only the time differs); '
     'another size, the same size written again, and a new shadow copy still get a line; control: LATE_ECHO 0 gives two lines', c_one_write_one_line),
    ('n1 change_line_carries_mtime: every change line carries the last-write time of the file `mt` (the echo gives no second line, a real second write gives a line with another `mt`, '
     'no readable time gives none); control: with the time unreadable the check fails', c_change_line_carries_mtime),
    ('n1 dups_counter: tests/win/dups.py counts a pair only when the last-write times are equal (when both lines have one); a different time is a real rewrite, no time falls back to size+kept; '
     'control: with the times stripped the rewrite counts', c_dups_counter),
    ('r2 refused_undo_keeps_lines: a refused undo leaves the line and its Undo in the notebook after 400 churn lines, with the refusal said; control: last-200 slice drops it',
     c_refused_undo_keeps_lines),
    ('r4 person_undo_leaves_system_files: a go-back from the window over system-file lines changes none, its confirm text neither counts nor offers them; '
     'a single Undo of one is refused; control: with the rule cut out they are put back and offered', c_person_undo_leaves_system_files),
]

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
