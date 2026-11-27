#!/usr/bin/env python3
"""Checks for the Windows window's two halves on the Pi, with fakes: the per-person view and the asks that
skd/win.py's Views keeps, and the folder transport in ui/engine.py. Nothing here touches Windows.

What this does NOT cover (needs a real Windows): icacls and the ACLs it sets, winreg's ProfileList, a junction
or symlink made by a real person without the rights, SYSTEM vs a standard user, Edge, and ui/win_tray.py's ctypes
calls, window class, message loop and menu (its drawing, .ico bytes and message handling ARE checked here, against a fake API).
The fakes use POSIX paths and a symlink for the reparse point.

Each check that guards something is run a second time with the guard cut out; that run must FAIL.
Run: python3 tests/win/check-win-ui.py   (writes only under the scratch folder below)
"""
import importlib.util
import json
import os
import shutil
import socket
import re
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
SCR = os.environ.get('SK_SCRATCH', os.path.join(os.environ.get('TMPDIR', '/tmp'), 'sk-winui'))
sys.path.insert(0, os.path.join(ROOT, 'ui'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


cw = load('check_win', os.path.join(HERE, 'check-win.py'))
win = cw.win
import engine      # noqa: E402
import words       # noqa: E402
import moments     # noqa: E402
import server      # noqa: E402
import window      # noqa: E402
import win_tray    # noqa: E402
import cat         # noqa: E402

SID_A = 'S-1-5-21-1111111111-2222222222-3333333333-1001'
SID_B = 'S-1-5-21-1111111111-2222222222-3333333333-1002'


class UiFake(cw.Fake):
    def __init__(self, *a, users=()):
        super().__init__(*a)
        self.users = list(users)

    def profiles(self):
        return list(self.users)


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def mk(case):
    base = os.path.join(SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    vol = os.path.join(base, 'vol')
    pa, pb = os.path.join(vol, 'Users', 'anna'), os.path.join(vol, 'Users', 'ben')
    os.makedirs(pa)
    os.makedirs(pb)
    state, shadows = os.path.join(base, 'state'), os.path.join(base, 'shadows')
    os.makedirs(shadows)
    plat = UiFake(vol, state, shadows, users=[(SID_A, pa), (SID_B, pb)])
    plat.clock = time.time() - 600           # the diary's clock is near the real one, so the 24 hour window and
    cfg = win.Config(roots=[os.path.join(vol, 'Users')], state=state)   # the window's own clock agree
    k = win.Keeper(plat, cfg)
    v = win.Views(k)
    cli = win.Cli(k, say=lambda *a: None)
    folder = os.path.join(state, 'users', SID_A)
    return plat, k, v, cli, pa, pb, folder


def ev(plat, k, *items):
    t = plat.now()
    k.handle([(a, p, t) for a, p in items])


def read_view(folder):
    with open(os.path.join(folder, 'view.json'), encoding='utf-8') as f:
        return json.load(f)


def seeded(case):
    """Anna and Ben each have a file that is then deleted, and a small new file."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    fa, fb = os.path.join(pa, 'thesis.txt'), os.path.join(pb, 'secret-plans.txt')
    cw.wr(fa, b'A0')
    cw.wr(fb, b'B0')
    k.scan()
    os.remove(fa)
    os.remove(fb)
    ev(plat, k, (win.REMOVED, fa), (win.REMOVED, fb))
    na = os.path.join(pa, 'new.txt')
    cw.wr(na, b'x')
    ev(plat, k, (win.ADDED, na))
    v.pump(force=True)
    return plat, k, v, cli, pa, pb, folder, fa, fb


class Service(threading.Thread):
    """Runs the service's pump in the background while the window side waits for an answer."""

    def __init__(self, v):
        super().__init__(daemon=True)
        self.v, self.stop = v, threading.Event()
        self.err = None

    def run(self):
        while not self.stop.is_set():
            try:
                self.v.pump(force=True)
            except Exception as e:
                self.err = e
            time.sleep(0.05)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.join(5)


class Patch:
    """Swap an attribute for a moment (the mutations of the controls)."""

    def __init__(self, obj, name, value):
        self.obj, self.name, self.value = obj, name, value

    def __enter__(self):
        self.old = getattr(self.obj, self.name)
        setattr(self.obj, self.name, self.value)

    def __exit__(self, *a):
        setattr(self.obj, self.name, self.old)


def via_engine(folder, fn):
    old = (engine.PLATFORM, os.environ.get('SK_WIN_DIR'))
    engine.PLATFORM = 'win32'
    os.environ['SK_WIN_DIR'] = folder
    try:
        return fn()
    finally:
        engine.PLATFORM = old[0]
        if old[1] is None:
            os.environ.pop('SK_WIN_DIR', None)
        else:
            os.environ['SK_WIN_DIR'] = old[1]


# --------------------------------------------------------------------------------------------- checks

def c_view_only_mine():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('view')
    view = read_view(folder)
    need(view['v'] == 1 and abs(view['t'] - time.time()) < 5, 'view carries a real time')
    groups = view['list']['groups']
    blob = json.dumps(view)
    need(groups, 'no groups in the view')
    need('secret-plans' not in blob and 'ben' not in blob, 'Ben\'s change is in Anna\'s view')
    need(all(win.under(p, pa) for g in groups for p in g['paths']), 'a path outside the profile')
    tot = {}
    for g in groups:                       # a delete and a new file a moment apart are ONE burst (win.Views.fold)
        for op, c in g['counts'].items():
            tot[op] = tot.get(op, 0) + c
    need(tot == {'create': 1, 'delete': 1}, 'counts: %s' % [g['counts'] for g in groups])
    other = read_view(os.path.join(os.path.dirname(folder), SID_B))
    need('thesis' not in json.dumps(other) and 'secret-plans' in json.dumps(other), 'Ben\'s view is wrong')
    d = [g for g in groups if 'delete' in g['counts']][0]
    for key in ('id', 't0', 't1', 'who', 'counts', 'where', 'paths', 'n', 'destructive', 'lost', 'undone', 'by_sk'):
        need(key in d, 'group lacks %s' % key)
    need(d['destructive'] and not d['undone'] and not d['by_sk'] and d['lost'] == 0 and d['who'] == {},
         'delete group fields: %s' % d)
    need(view['status']['ok'] and view['status']['watching'] and view['status']['held'] == [], 'status fields')


def c_shapes_read_by_words():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('shapes')

    def go():
        st = engine.call({'cmd': 'status'})
        lst = engine.call({'cmd': 'list', 'all': True, 'limit': 200})
        return st, lst
    st, lst = via_engine(folder, go)
    out = words.window(st, lst, None, time.time(), reach=True)
    sentence = out['sentence']['text']
    need('recorded' in sentence and 'big change' in sentence, 'headline: %r' % sentence)
    need(out['cat']['look'] in ('watching', 'asleep'), 'cat look %r' % out['cat']['look'])
    need(any(r.get('row') == 'line' for r in out['timeline']), 'no timeline line')
    m = moments.model(lst, time.time(), reach=True)
    need(m['moments'] and m['changes'], 'moments empty')
    # the room's own path through server.py
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    room = via_engine(folder, app.room)
    need(room['reach'] is True and room['moments'], 'room: %s' % {k_: room[k_] for k_ in ('reach',)})
    state = via_engine(folder, app.state)
    need(state['reach'] is True and state['timeline'], 'state has no timeline')
    # list filters done in the transport
    def filt():
        small = engine.call({'cmd': 'list'})                         # not all: destructive only
        one = engine.call({'cmd': 'list', 'all': True, 'limit': 1})
        late = engine.call({'cmd': 'list', 'all': True, 'since': time.time() + 100})
        return small, one, late
    small, one, late = via_engine(folder, filt)
    need(all(g['destructive'] for g in small['groups']) and len(small['groups']) == 1, 'destructive-only filter')
    need(len(one['groups']) == 1 and late['groups'] == [], 'limit/since filters')


def c_undo_roundtrip():
    """the put-back path itself, WINDOW_UNDO on as shipped"""
    need(win.WINDOW_UNDO is True, 'WINDOW_UNDO is not on by default')
    _undo_roundtrip()


def _undo_roundtrip():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('undo')
    gid = [g for g in read_view(folder)['list']['groups'] if 'delete' in g['counts']][0]['id']
    need(cw.rd(fa) is None, 'control: file should be gone')
    with Service(v) as svc:
        r = via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': gid}, 20))
        time.sleep(0.4)
    need(svc.err is None, 'service raised %r' % svc.err)
    need(r.get('ok') is True and r.get('restored') == 1 and r.get('not_restored') == [], 'reply %s' % r)
    need(cw.rd(fa) == b'A0', 'file not put back')
    need(os.listdir(os.path.join(folder, 'ask')) == [], 'ask file not deleted')
    need(any(n.endswith('.json') for n in os.listdir(os.path.join(folder, 'answers'))), 'no answer file')
    rep = words.report(r, 'undo')
    need(rep['outcome'] == 'all_back', 'words say %s' % rep.get('outcome'))
    g = [g for g in read_view(folder)['list']['groups'] if g['id'] == gid][0]
    need(g['undone'] is True, 'the change is not marked undone')


def c_flag_off_answers_with_the_admin_command():
    """WINDOW_UNDO switched off by hand: undo, mark and back answer with the administrator command, nothing moves"""
    with Patch(win, 'WINDOW_UNDO', False):
        plat, k, v, cli, pa, pb, folder, fa, fb = seeded('undo-off')
        gid = [g for g in read_view(folder)['list']['groups'] if 'delete' in g['counts']][0]['id']
        with Service(v) as svc:
            r = via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': gid}, 20))
            m = via_engine(folder, lambda: engine.call({'cmd': 'mark'}, 20))
            b = via_engine(folder, lambda: engine.call({'cmd': 'back', 't': 1.0}, 20))
            time.sleep(0.2)
    need(svc.err is None, 'service raised %r' % svc.err)
    need(r.get('ok') is False and ('sk undo %d' % gid) in r.get('say', ''), 'reply %s' % r)
    need(m.get('ok') is False and 'sk back' in m.get('say', '') and b.get('ok') is False and 'sk back' in b.get('say', ''),
         'mark %s back %s' % (m, b))
    need(cw.rd(fa) is None, 'the file was put back by SYSTEM from the window')
    need(os.listdir(os.path.join(folder, 'ask')) == [], 'ask file not deleted')
    need(words.report(r, 'undo')['outcome'] == 'refused', 'words')


# ---- a link put in the way inside the profile (the hole InProfile closes). The POSIX backend runs here; a symlink
# stands in for a junction. vol/Windows/System32 stands for the place SYSTEM must never write into.

def link_world(case):
    """Anna's docs\\thesis.txt kept, then deleted. Returns (..., the deleted file, the change's number, target)."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    docs = os.path.join(pa, 'docs')
    f = os.path.join(docs, 'thesis.txt')
    cw.wr(f, b'A0')
    k.scan()
    os.remove(f)
    ev(plat, k, (win.REMOVED, f))
    v.pump(force=True)
    gid = [x for x in k.diary.read() if x.get('op') == 'delete' and x.get('path') == f][0]['n']
    target = os.path.join(os.path.dirname(os.path.dirname(pa)), 'Windows', 'System32')
    os.makedirs(target)
    return plat, k, v, pa, docs, f, gid, target


def c_folder_swapped_before_the_undo():
    plat, k, v, pa, docs, f, gid, target = link_world('swap-before')
    os.rmdir(docs)
    os.symlink(target, docs)                       # the person turns docs into a link to System32
    r = v._reply(pa, {'cmd': 'undo', 'id': gid})
    need(os.listdir(target) == [], 'written into the link\'s target: %s' % os.listdir(target))
    need(r.get('ok') is False and r.get('restored') == 0, 'reply %s' % r)
    need(any(win.LINK_WORDS in x['why'] for x in r['not_restored']), 'not said in plain words: %s' % r)
    need(words.report(r, 'undo')['outcome'] != 'all_back', 'words call it complete')


def c_whose_folder_in_the_words():
    """the refusal names whose folder it is: 'your own folder' for the person, 'Anna's folder' for an administrator's
    go-back in her profile under Users, 'D:\\...' on another whole disk; the check on the words is by prefix"""
    plat, k, v, pa, docs, f, gid, target = link_world('whose')
    os.rmdir(docs)
    os.symlink(target, docs)
    src = os.path.join(pa, 'src.txt')
    cw.wr(src, b'old')
    me = win.InProfile(plat, pa).replace(src, f)
    need(me[0] is False and 'inside your own folder' in me[1] and win.is_refusal(me[1]), 'person: %s' % (me,))
    users = os.path.dirname(pa)                    # .../Users, the profile is .../Users/<name>
    adm = win.InRoots(plat, [users]).replace(src, f)
    name = os.path.basename(pa)
    need(adm[0] is False and ("inside %s's folder" % name) in adm[1] and 'your own' not in adm[1] and win.is_refusal(adm[1]),
         'administrator, Users: %s' % (adm,))
    drive = os.path.join(os.path.dirname(users), 'diskD')
    os.makedirs(os.path.join(drive, 'x'))
    os.symlink(target, os.path.join(drive, 'x', 'y'))
    cw.wr(os.path.join(drive, 'x', 'z'), b'z')
    src2 = os.path.join(drive, 'src.txt')
    cw.wr(src2, b'old')
    d = win.InProfile(plat, drive, admin=True).replace(src2, os.path.join(drive, 'x', 'y', 'z'))
    need(d[0] is False and "inside %s's folder" % os.path.basename(drive) in d[1] and win.is_refusal(d[1]), 'other disk: %s' % (d,))
    need(win.is_refusal(win.NOT_FILE_WORDS) and win.is_refusal(win.LINK_WORDS) and win.is_refusal(win.NOT_FOLDER_WORDS)
         and not win.is_refusal('access was denied'), 'is_refusal')
    # a drive root is named D:\\... ; the profile name comes from Users
    need(win.InProfile(plat, 'D:\\', admin=True)._whose() == 'D:\\...', win.InProfile(plat, 'D:\\', admin=True)._whose())


def c_folder_swapped_after_it_was_opened():
    """the race: docs is swapped for a link right after the put-back opened it, between two steps"""
    plat, k, v, pa, docs, f, gid, target = link_world('swap-after')
    real = win.InProfile._parent
    calls, swapped = [], []

    def racing(self, path, make=False):
        got = real(self, path, make)
        if os.path.dirname(path) == docs:
            calls.append(path)
            if len(calls) == 2 and not swapped:    # the rename step has opened docs: the person wins the race
                os.rename(docs, docs + '_real')
                os.symlink(target, docs)
                swapped.append(1)
        return got
    with Patch(win.InProfile, '_parent', racing):
        r = v._reply(pa, {'cmd': 'undo', 'id': gid})
    need(swapped, 'the race never happened (calls %s)' % calls)
    need(os.listdir(target) == [], 'written into the link\'s target after the swap: %s' % os.listdir(target))
    need(r.get('ok') is False and any(win.LINK_WORDS in x['why'] for x in r['not_restored']), 'reply %s' % r)
    left = os.listdir(docs + '_real')
    need(all(n.startswith('.sk-back-') for n in left), 'the real folder: %s' % left)


def c_link_as_the_file_is_not_written_or_read():
    plat, k, v, pa, docs, f, gid, target = link_world('link-file')
    victim = os.path.join(target, 'SAM')
    cw.wr(victim, b'secret')
    os.symlink(victim, f)                          # the deleted file's name now points at the SAM hive
    r = v._reply(pa, {'cmd': 'undo', 'id': gid})
    store = plat.store_dir(pa)

    def store_has_secret():
        for d, _, names in os.walk(store):
            for n in names:
                if cw.rd(os.path.join(d, n)) == b'secret':
                    return os.path.join(d, n)
        return None
    need(cw.rd(victim) == b'secret', 'the link\'s target was written')
    need(store_has_secret() is None, 'the target was read into the store: %s' % store_has_secret())
    need(not os.path.islink(f) and cw.rd(f) == b'A0', 'the link was not replaced by the old file')
    need(r.get('ok') is True and r.get('restored') == 1 and r['steps'], 'reply %s' % r)
    # each write step on its own, through the wrapper
    gp = win.InProfile(plat, pa)
    src = os.path.join(store, 'plain-src')
    cw.wr(src, b'old')
    lk = os.path.join(docs, 'l.txt')
    os.symlink(victim, lk)
    need(gp.overwrite(src, lk)[0] is False and cw.rd(victim) == b'secret', 'overwrite went through the link')
    need(gp.copy(lk, os.path.join(store, 'copied'))[0] is False and not os.path.exists(os.path.join(store, 'copied')),
         'copy read through the link into the store')
    need(gp.copy(src, lk) == (True, '') and not os.path.islink(lk) and cw.rd(lk) == b'old' and cw.rd(victim) == b'secret',
         'copy onto a link: the link should go and a plain file take its place')
    os.symlink(victim, lk + '2')
    need(gp.remove(lk + '2') == (True, '') and cw.rd(victim) == b'secret' and not os.path.lexists(lk + '2'), 'remove')
    os.symlink(victim, lk + '3')
    need(gp.replace(lk + '3', os.path.join(docs, 'moved'))[0] is False and cw.rd(victim) == b'secret', 'replace of a link')
    need(store_has_secret() is None, 'the target ended up in the store')


def back_world(case):
    plat, k, v, cli, pa, pb, folder = mk(case)
    a, b, c = os.path.join(pa, 'docs', 'a.txt'), os.path.join(pa, 'pics', 'b.txt'), os.path.join(pb, 'c.txt')
    for p, data in ((a, b'A'), (b, b'B'), (c, b'C')):
        cw.wr(p, data)
    k.scan()
    k.tick()          # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    T0 = plat.now()
    for p in (a, b, c):
        os.remove(p)
    ev(plat, k, (win.REMOVED, a), (win.REMOVED, b), (win.REMOVED, c))
    new = os.path.join(pa, 'new.txt')
    cw.wr(new, b'n')
    ev(plat, k, (win.ADDED, new))
    v.pump(force=True)
    return plat, k, v, pa, pb, folder, a, b, c, new, T0


def c_window_go_back():
    """mark + back from the window (server.py's back), to a time and in one folder only; only Anna's files"""
    plat, k, v, pa, pb, folder, a, b, c, new, T0 = back_world('goback')
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v) as svc:
        one = via_engine(folder, lambda: app.back(t=T0, only=os.path.join(pa, 'docs'), raw=True))
        need(cw.rd(a) == b'A' and cw.rd(b) is None and cw.rd(c) is None, 'only docs: a %r b %r c %r'
             % (cw.rd(a), cw.rd(b), cw.rd(c)))
        allb = via_engine(folder, lambda: app.back(t=T0, raw=True))
        need(cw.rd(a) == b'A' and cw.rd(b) == b'B' and cw.rd(c) is None and cw.rd(new) == b'n',
             'all: a %r b %r c %r new %r' % (cw.rd(a), cw.rd(b), cw.rd(c), cw.rd(new)))
        before = allb['raw']['mark']['mark']
        take = via_engine(folder, lambda: app.back(mark=before, raw=True))   # the window's "take it back"
        time.sleep(0.2)
    need(svc.err is None, 'service raised %r' % svc.err)
    r1, r2, r3 = one['raw']['back'], allb['raw']['back'], take['raw']['back']
    need(one['raw']['mark']['ok'] is True and isinstance(before, int) and before > 0, 'mark replies %s' % one['raw']['mark'])
    need(r1['ok'] is True and r1['restored'] == 1 and one['outcome'] == 'all_back', 'only reply %s / %s' % (r1, one.get('outcome')))
    # a.txt is already back from the first go-back: it holds its bytes and is counted apart (`held`, round 8)
    need(r2['restored'] == 1 and r2.get('held') == 1 and r2['not_restored'] == [] and r2['ok'] is True and [n for x in r2['left'] for n in x['names']] == ['new.txt'], 'all reply %s' % r2)    # the new file is left on purpose: a note, not a loss
    need('c.txt' not in json.dumps([r1, r2, r3]) and 'ben' not in json.dumps([r1, r2, r3]), 'Ben\'s file named to Anna')
    need(r3.get('removed') == 1 and cw.rd(b) is None and cw.rd(a) == b'A', 'take-back %s; b %r' % (r3, cw.rd(b)))
    for rep in (one, allb, take):
        need(rep.get('outcome') and rep.get('before', {}).get('mark'), 'words: %s' % rep.get('outcome'))
    need(os.listdir(os.path.join(folder, 'ask')) == [], 'ask files left')


def c_back_fields_checked():
    plat, k, v, pa, pb, folder, a, b, c, new, T0 = back_world('backfields')
    bad = [{'cmd': 'back'}, {'cmd': 'back', 't': T0, 'mark': 1}, {'cmd': 'back', 't': True}, {'cmd': 'back', 't': -5},
           {'cmd': 'back', 't': 'yesterday'}, {'cmd': 'back', 't': float('inf')}, {'cmd': 'back', 'mark': 0},
           {'cmd': 'back', 'mark': True}, {'cmd': 'back', 'mark': 1.5}, {'cmd': 'back', 'mark': 999},
           {'cmd': 'back', 't': T0, 'only': 'docs'}, {'cmd': 'back', 't': T0, 'only': pa + '/a\0b'},
           {'cmd': 'back', 't': T0, 'only': '/' + 'x' * 5000}, {'cmd': 'back', 't': T0, 'only': 7},
           {'cmd': 'undo', 'id': True}, {'cmd': 'undo', 'id': '3'}, {'cmd': 'undo'}, {'cmd': 'frob'}]
    for j in bad:
        r = v._reply(pa, j)
        need(r.get('ok') is False and isinstance(r.get('say'), str) and len(r['say']) > 15
             and not any(key in r for key in ('restored', 'not_restored')), '%s -> %s' % (j, r))
        need(words.report(r, 'back')['outcome'] == 'refused', 'words for %s' % j)
    need(cw.rd(a) is None and cw.rd(b) is None, 'a refused ask put something back')
    m = v._reply(pa, {'cmd': 'mark'})
    need(m.get('ok') is True and isinstance(m.get('mark'), int) and not isinstance(m['mark'], bool), 'mark %s' % m)
    need(k.reg.marks().get(m['mark']) is not None, 'the bookmark was not kept')


def c_undo_refused_outside():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('refuse')
    other = read_view(os.path.join(os.path.dirname(folder), SID_B))
    bid = [g for g in other['list']['groups'] if 'delete' in g['counts']][0]['id']
    with Service(v):
        r = via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': bid}, 20))
        time.sleep(0.2)
    need(r.get('ok') is False and 'not in your own folders' in r.get('say', ''), 'reply %s' % r)
    need(cw.rd(fb) is None, 'Ben\'s file was put back by Anna\'s ask')
    rep = words.report(r, 'undo')
    need(rep['outcome'] == 'refused', 'words: %s' % rep.get('outcome'))


def put_ask(folder, name, data=b'', ask='abcdef0123456789'):
    p = os.path.join(folder, 'ask', name)
    with open(p, 'wb') as f:
        f.write(data or json.dumps({'cmd': 'undo', 'id': 999, 'ask': ask}).encode())
    return p


def c_bad_asks_skipped():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('badask')
    outside = os.path.join(os.path.dirname(folder), 'outside.json')
    with open(outside, 'w') as f:
        f.write(json.dumps({'cmd': 'undo', 'id': 1, 'ask': 'linkedask0123456'}))
    link = os.path.join(folder, 'ask', 'link.json')
    os.symlink(outside, link)                                            # a reparse point (a symlink here)
    big = put_ask(folder, 'big.json', json.dumps({'cmd': 'undo', 'id': 1, 'ask': 'bigask0123456789', 'pad': 'x' * 70000}).encode())
    junk = put_ask(folder, 'junk.json', b'this is not json {{{')
    sub = os.path.join(folder, 'ask', 'adir')
    os.mkdir(sub)
    keep = put_ask(folder, '.tmp-partial', b'{"cmd":')                   # a window's file still being written
    good = put_ask(folder, 'good.json', ask='goodask012345678')
    v.pump(force=True)
    left = sorted(os.listdir(os.path.join(folder, 'ask')))
    need(left == ['.tmp-partial'], 'ask folder after the pass: %s' % left)
    need(os.path.exists(outside), 'the symlink\'s target was touched (it must never be followed or removed)')
    answers = sorted(os.listdir(os.path.join(folder, 'answers')))
    need(answers == ['goodask012345678.json'], 'answers: %s (only the good ask is answered)' % answers)
    with open(os.path.join(folder, 'answers', answers[0])) as f:
        a = json.load(f)
    need(a['ok'] is False and 'no change' in a['say'].lower(), 'answer to an unknown number: %s' % a)


def c_old_answers_swept():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('sweep')
    old, new = os.path.join(folder, 'answers', 'old.json'), os.path.join(folder, 'answers', 'new.json')
    for p in (old, new):
        with open(p, 'w') as f:
            f.write('{}')
    os.utime(old, (time.time() - 700, time.time() - 700))
    v.pump(force=True)
    need(not os.path.exists(old) and os.path.exists(new), 'answers after sweep: %s' % os.listdir(os.path.join(folder, 'answers')))


def c_state_not_diaried():
    plat, k, v, cli, pa, pb, folder = mk('stateskip')
    need(win.skipped(os.path.join(plat.state_dir(), 'users', SID_A, 'view.json')), 'own state folder is diaried')
    need(win.skipped('C:\\ProgramData\\ScriptKitty\\diary.jsonl'), 'ProgramData\\ScriptKitty is diaried')
    need(win.skipped('C:\\Users\\anna\\AppData\\Local\\ScriptKitty\\icons\\cat-asleep-dark.ico'), 'the cat\'s own icons are diaried')
    need(not win.skipped(os.path.join(pa, 'thesis.txt')), 'a normal file is skipped')


def c_engine_unreachable():
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('unreach')
    nothing = os.path.join(SCR, 'unreach', 'no-such-folder')
    need(via_engine(nothing, lambda: engine.ask({'cmd': 'status'})) is None, 'a missing folder is not unreachable')
    # stale view, and the service is not running (no alive.json: a running service writes it with every attempt, n23)
    view = read_view(folder)
    os.remove(os.path.join(folder, 'alive.json'))
    view['t'] = time.time() - 60
    with open(os.path.join(folder, 'view.json'), 'w') as f:
        json.dump(view, f)
    need(via_engine(folder, lambda: engine.ask({'cmd': 'status'})) is None, 'a 60 s old view is taken as current')
    v.pump(force=True)
    for p in ('view.json',):
        pass
    # a service that was never started: folder, no view
    os.remove(os.path.join(folder, 'view.json'))
    need(via_engine(folder, lambda: engine.ask({'cmd': 'list'})) is None, 'no view file is not unreachable')
    # commands that do not exist there
    v.written.clear()               # the heartbeat is due: the view is written again
    v.pump(force=True)
    for cmd in ('free', 'release'):
        try:
            via_engine(folder, lambda c=cmd: engine.call({'cmd': c}))
            need(False, '%s should be unreachable' % cmd)
        except engine.Unreachable as e:
            need(len(str(e)) > 20, 'plain sentence for %s' % cmd)
    need(via_engine(folder, lambda: engine.call({'cmd': 'held'})) == {'ok': True, 'held': []}, 'held')
    gs = read_view(folder)['list']['groups']
    r = via_engine(folder, lambda: engine.call({'cmd': 'show', 'id': gs[0]['id']}))
    need(r.get('ok') and r['entries'][0]['path'] == gs[0]['where'] and words.show_words(r)['ok'], 'show: %s' % r)
    need(via_engine(folder, lambda: engine.call({'cmd': 'show', 'id': -5}))['ok'] is False, 'show unknown id')
    # undo with no service answering: gives up, takes its ask back
    try:
        via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': 1}, 1.0))
        need(False, 'undo without a service should be unreachable')
    except engine.Unreachable:
        pass
    need(os.listdir(os.path.join(folder, 'ask')) == [], 'an unanswered ask was left behind')
    for req in ({'cmd': 'mark'}, {'cmd': 'back', 't': 5.0, 'only': '/x'}):    # mark and back: the same folder transport
        try:
            via_engine(folder, lambda r=req: engine.call(r, 1.0))
            need(False, '%s without a service should be unreachable' % req['cmd'])
        except engine.Unreachable:
            pass
        need(os.listdir(os.path.join(folder, 'ask')) == [], 'an unanswered %s ask was left behind' % req['cmd'])


def c_linux_unchanged():
    sockp = os.path.join(SCR, 'sock')
    os.makedirs(SCR, exist_ok=True)
    try:
        os.remove(sockp)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sockp)
    srv.listen(1)
    seen = []

    def serve_once(reply):
        c, _ = srv.accept()
        buf = b''
        while not buf.endswith(b'\n'):
            buf += c.recv(4096)
        seen.append(buf)
        c.sendall(reply)
        c.close()
    try:
        t = threading.Thread(target=serve_once, args=(b'{"ok": true, "watching": true}\n',), daemon=True)
        t.start()
        old = engine.PLATFORM
        engine.PLATFORM = 'linux'
        try:
            os.environ['SK_SOCK'] = sockp
            try:
                r = engine.call({'cmd': 'status'})            # the path comes from SK_SOCK
            finally:
                del os.environ['SK_SOCK']
            t.join(5)
            need(r == {'ok': True, 'watching': True} and seen == [b'{"cmd": "status"}\n'], 'linux call: %s %s' % (r, seen))
            t = threading.Thread(target=serve_once, args=(b'not json\n',), daemon=True)
            t.start()
            try:
                engine.call({'cmd': 'status'}, path=sockp)
                need(False, 'not-JSON accepted')
            except engine.Unreachable:
                pass
            t.join(5)
            try:
                engine.call({'cmd': 'status'}, path=os.path.join(SCR, 'nope.sock'))
                need(False, 'missing socket accepted')
            except engine.Unreachable:
                pass
        finally:
            engine.PLATFORM = old
    finally:
        srv.close()
    # default socket per platform, SK_SOCK still wins
    for plat_name, want in (('linux', '/run/scriptkitty.sock'), ('darwin', '/var/run/scriptkitty.sock')):
        old = sys.platform
        sys.platform = plat_name
        try:
            m = load('engine_' + plat_name, os.path.join(ROOT, 'ui', 'engine.py'))
        finally:
            sys.platform = old
        need(m.DEFAULT_SOCK == want, '%s default socket %s' % (plat_name, m.DEFAULT_SOCK))
    os.environ['SK_SOCK'] = '/tmp/x.sock'
    try:
        need(engine.sock_path() == '/tmp/x.sock', 'SK_SOCK does not win')
    finally:
        del os.environ['SK_SOCK']


def c_server_platform():
    old_plat, old_env = sys.platform, {k_: os.environ.get(k_) for k_ in ('LOCALAPPDATA', 'HOME')}
    la = os.path.join(SCR, 'localappdata')
    shutil.rmtree(la, ignore_errors=True)
    try:
        sys.platform = 'win32'
        os.environ['LOCALAPPDATA'] = la
        rd = server.run_dir()
        need(rd.startswith(os.path.join(la, 'ScriptKitty')), 'windows run_dir %s' % rd)
        need(server.first_open() is False, 'first minute on Windows')
        need('not part of ScriptKitty for Windows' in server.App(os.path.join(ROOT, 'ui', 'web')).admin({'do': 'release', 'id': 1})['sentence']['text'],
             'admin on Windows')
        sys.platform = 'darwin'
        os.environ['HOME'] = os.path.join(SCR, 'home')
        rd = server.run_dir()
        need(rd == os.path.join(os.path.expanduser('~'), 'Library', 'Application Support', 'ScriptKitty', 'window'), 'mac run_dir %s' % rd)
    finally:
        sys.platform = old_plat
        for k_, v_ in old_env.items():
            if v_ is None:
                os.environ.pop(k_, None)
            else:
                os.environ[k_] = v_
    for plat_name, want in (('darwin', 'sudo launchctl kickstart -k system/com.scriptkitty.mac'), ('win32', 'Start-ScheduledTask -TaskName ScriptKitty'), ('linux', 'sudo systemctl start scriptkitty')):
        old = sys.platform
        sys.platform = plat_name
        try:
            out = {'fix': {'why': {'text': 'x', 'from': []}, 'command': 'sudo systemctl start scriptkitty'}}
            server._fix_for_platform(out)
        finally:
            sys.platform = old
        need(out['fix']['command'] == want, '%s fix command %r' % (plat_name, out['fix']['command']))
    # no os.geteuid on Windows: main() must get past the root check
    class H:
        def serve_forever(self):
            raise KeyboardInterrupt
    real_serve, real_geteuid = server.serve, getattr(os, 'geteuid', None)
    server.serve = lambda port=0, web=None: (H(), None, 'http://127.0.0.1:1/s/x/')
    del os.geteuid
    old_xdg = os.environ.get('XDG_RUNTIME_DIR')
    os.environ['XDG_RUNTIME_DIR'] = os.path.join(SCR, 'xdg')        # server.main removes the url file at the end
    os.makedirs(os.environ['XDG_RUNTIME_DIR'], exist_ok=True)
    try:
        rc = server.main(['--port', '0'])
    finally:
        server.serve = real_serve
        os.geteuid = real_geteuid
        if old_xdg is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = old_xdg
    need(rc == 0, 'server.main without geteuid returned %r' % rc)


def c_window_commands():
    u = 'http://127.0.0.1:5/s/x/'
    need(window.app_window_command(u, 'win32', edge='C:\\E\\msedge.exe', profile='C:\\P\\edge-window')
         == ['C:\\E\\msedge.exe', '--user-data-dir=C:\\P\\edge-window', '--no-first-run', '--app=' + u], 'edge command')
    need(window.app_window_command(u, 'win32', edge='') is None, 'no edge falls back to the default browser')
    need(window.app_window_command(u, 'darwin', chrome=True) == ['open', '-na', 'Google Chrome', '--args', '--no-first-run', '--no-default-browser-check', '--app=' + u], 'chrome command')
    need(window.app_window_command(u, 'darwin', chrome=False) == ['open', u], 'mac default browser')
    need(window.app_window_command(u, 'linux') is None, 'linux gets no command')
    # `win.py window`
    said = []
    need(win.launch_window(win.Platform(), ui_dir=os.path.join(SCR, 'no-ui'), say=said.append) == 1 and 'not installed' in said[0], 'no ui folder')
    ui = os.path.join(SCR, 'ui')
    os.makedirs(ui, exist_ok=True)
    open(os.path.join(ui, 'window.py'), 'w').close()
    got = []
    rc = win.launch_window(win.Platform(), ui_dir=ui, spawn=lambda argv, **kw: got.append((argv, kw)), say=said.append)
    need(rc == 0 and got and got[0][0][1] == os.path.join(ui, 'window.py'), 'launch argv %s' % got)


# --------------------------------------------------------------------------------------------- the controls

def shadow_world(case, plant):
    """Anna's docs\\n.txt edited in place after a shadow copy; plant: in that copy, docs is a link to a folder on the
    live disk holding a secret n.txt (a junction made before the copy was taken). Returns (reply, file, store, secret)."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    docs = os.path.join(pa, 'docs')
    f = os.path.join(docs, 'n.txt')
    cw.wr(f, b'v0')
    k.scan()
    k.tick()
    vol = plat.volume_of(f)
    need(len(k.reg.ours(vol)) == 1, 'control: the start copy was not made')
    plat.clock += 120
    with open(f, 'r+b') as fh:
        fh.write(b'v1')
    ev(plat, k, (win.MODIFIED, f))
    v.pump(force=True)
    line = [x for x in k.diary.read() if x.get('op') == 'change' and x.get('path') == f][-1]
    need(line['kept']['how'] == 'shadow', 'control: the change is not on a shadow copy: %s' % line)
    secret = os.path.join(os.path.dirname(os.path.dirname(pa)), 'Windows', 'System32', 'n.txt')
    cw.wr(secret, b'secret')
    if plant:
        sd = plat.shadow_file(k.reg.ours(vol)[0], docs)
        shutil.rmtree(sd)
        os.symlink(os.path.dirname(secret), sd)
    r = v._reply(pa, {'cmd': 'undo', 'id': line['n']})
    return r, f, plat.store_dir(pa), secret


def c_shadow_copy_read_without_links():
    """the old version comes out of a shadow copy: a clean copy puts it back; a junction kept in the copy is not
    followed onto the live disk (that would hand Anna any file SYSTEM can read)"""
    r, f, store, secret = shadow_world('shadow-clean', False)
    need(r.get('ok') is True and r.get('restored') == 1 and cw.rd(f) == b'v0', 'clean copy not put back: %s %r'
         % (r, cw.rd(f)))
    r, f, store, secret = shadow_world('shadow-link', True)
    leaked = [os.path.join(d, n) for d, _, ns in os.walk(store) for n in ns if cw.rd(os.path.join(d, n)) == b'secret']
    need(cw.rd(f) != b'secret' and not leaked, 'the live file behind the link was read: %r, store %s' % (cw.rd(f), leaked))
    need(r.get('ok') is False and any(win.LINK_WORDS in x['why'] for x in r.get('not_restored', [])), 'reply %s' % r)
    need(cw.rd(secret) == b'secret', 'the live file was changed')


def cloud_world(case):
    """Anna and Ben, and the cloud engine's lines in the diary as cloud.py writes them (op adapter, kind cloud.*)."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    t = plat.now()
    mkline = lambda method, path, cls, kept, off: k.diary.append({
        't': round(t + off, 3), 'op': 'adapter', 'kind': 'cloud.call', 'path': '%s https://%s' % (method, path),
        'what': '%s https://%s' % (method, path), 'ref': 'c1', 'destructive': cls == 'destructive', 'cls': cls,
        'kept': kept})
    n1 = mkline('DELETE', 'api.example.com/bucket/item-7?token=SECRETKEY', 'destructive', True, 0)
    n2 = mkline('PUT', 'api.example.com/bucket/item-8', 'destructive', False, 1)
    n3 = mkline('POST', 'api.example.com/bucket/item-9', 'create', True, 2)
    v.pump(force=True)
    return plat, k, v, cli, pa, pb, folder, (n1, n2, n3)


def _cloud_lines():
    plat, k, v, cli, pa, pb, folder, (n1, n2, n3) = cloud_world('cloud')
    blob = ''
    for f in (folder, os.path.join(os.path.dirname(folder), SID_B)):      # EVERY person's view (the choice in win.py)
        view = read_view(f)
        blob += json.dumps(view)
        gs = {g['id']: g for g in view['list']['groups']}
        need(set(gs) == {n1, n2, n3}, 'cloud groups in the view: %s' % sorted(gs))
        need(gs[n1]['cloud'] == [{'verb': 'deleted', 'host': 'api.example.com', 'path': '/bucket/item-7', 'kept': True}],
             'cloud field %s' % gs[n1]['cloud'])
        need(gs[n2]['cloud'][0]['verb'] == 'changed' and gs[n3]['cloud'][0]['verb'] == 'made', 'verbs')
    need('SECRETKEY' not in blob and 'token' not in blob, 'a query (a key) reached the view')
    g1 = [g for g in read_view(folder)['list']['groups'] if g['id'] == n1][0]
    # the notes page's words
    ln = words.line(g1, plat.now())
    need(ln['sentence']['text'] == 'An agent deleted something on api.example.com: /bucket/item-7.', ln['sentence']['text'])
    need(ln['kind'] == 'cloud' and ln['level'] == 'major' and ln['undo']['can'] is False
         and 'administrator' in ln['undo']['why']['text'], 'notes line: %s' % ln)
    g3 = [g for g in read_view(folder)['list']['groups'] if g['id'] == n3][0]
    need(words.line(g3, plat.now())['sentence']['text'] == 'An agent made something on api.example.com: /bucket/item-9.'
         and words.line(g3, plat.now())['level'] == 'minor', 'a create is a minor line')
    need(any(n['tone'] == 'warn' for n in words.line([g for g in read_view(folder)['list']['groups']
                                                      if g['id'] == n2][0], plat.now())['notes']),
         'an overwrite with no copy kept is not warned about')
    # the room: its own kind of moment, host and no path
    room = moments.model(read_view(folder)['list'], plat.now() + 5)
    # n20 (examiner finding 9, real run 12): the room shows each cloud line of the list as it is, one moment per line, same id
    # as the notebook's line (before, it merged lines ten minutes apart, so one Undo could reach into another run)
    need([m['kind'] for m in room['moments']] == ['cloud'] * 3 and all(m['open'] == [] for m in room['moments']),
         'moments: %s' % room['moments'])
    need([m['line']['text'] for m in room['moments']] == ['An agent deleted something on api.example.com.',
                                                         'An agent changed something on api.example.com. Nothing was kept of it.',
                                                         'An agent made something on api.example.com.'],
         [m['line']['text'] for m in room['moments']])
    need([m['ids'] for m in room['moments']] == [[n1], [n2], [n3]], 'moment ids')
    need(all('/' not in m['line']['text'] for m in room['moments']), 'a path in the room\'s line')
    # the window cannot put one back, and says so; a go-back says what it leaves
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v) as svc:
        one = via_engine(folder, lambda: app.undo(n1, raw=True))
        back = via_engine(folder, lambda: app.back(t=plat.now() - 3600, raw=True))
    need(svc.err is None, 'service raised %r' % svc.err)
    need('administrator' in json.dumps(one) and one['raw']['ok'] is False, 'undo of a cloud line: %s' % one['raw'])
    nr = [x for x in back['raw']['back']['not_restored']]
    need(len(nr) == 3 and all('api.example.com' in x['path'] and 'administrator' in x['why'] for x in nr)
         and 'SECRETKEY' not in json.dumps(back['raw']), 'go-back leaves: %s' % nr)
    # a put-back note (written by Cli._cloud_back) marks the line undone, in the view and in the room
    k.diary.append({'t': round(plat.now(), 3), 'op': 'note', 'path': '', 'size': 0, 'kept': {'how': 'none'},
                    'undid_cloud': n1, 'text': 'put back the cloud call'})
    v.pump(force=True)
    gs = {g['id']: g for g in read_view(folder)['list']['groups']}
    need(gs[n1]['undone'] and not gs[n2]['undone'], 'undone flag: %s' % {i: g['undone'] for i, g in gs.items()})
    room = moments.model(read_view(folder)['list'], plat.now() + 5)
    need([c['undone'] for c in room['changes']] == [True, False, False], 'room changes %s' % room['changes'])


def c_cloud_lines_shown():
    _cloud_lines()


def c_cloud_same_on_three_engines():
    """win.py, mac.py and daemon.py each read a cloud line into the same {verb, host, path, kept}."""
    sys.path.insert(0, os.path.join(ROOT, 'skd'))
    import daemon
    import mac
    cases = [({'kind': 'cloud.call', 'path': 'DELETE https://u:pw@Api.Example.com:8443/b/i?x=SECRET#f', 'cls': 'destructive',
               'kept': True}, ('deleted', 'Api.Example.com:8443', '/b/i', True)),
             ({'kind': 'cloud.call', 'path': 'PATCH https://h.io/a b', 'cls': 'destructive', 'kept': False}, ('changed', 'h.io', '/a', False)),
             ({'kind': 'cloud.call', 'path': 'POST http://h.io/new\x07x', 'cls': 'create'}, ('made', 'h.io', '/newx', None)),
             ({'kind': 'cloud.call', 'path': 'garbage'}, ('changed', 'an unknown host', '', None))]
    for line, want in cases:
        line = dict(line, op='adapter')
        for name, fn in (('win', win.cloud_view), ('mac', mac.cloud_view), ('daemon', daemon.cloud_view)):
            got = fn(line)
            need(got and (got['verb'], got['host'], got['path'], got['kept']) == want, '%s read %s as %s' % (name, line['path'], got))
            need('SECRET' not in json.dumps(got) and 'pw' not in json.dumps(got), '%s kept a secret' % name)
    need(win.cloud_view({'op': 'adapter', 'kind': 'docker.container', 'path': 'container x'}) is None, 'a container is not cloud')


# ------------------------------------------------- the window got no answer from the service (open-list n6)

def _status_fake(answering):
    """engine.ask for the room's server: `answering` is a list the test edits; empty-handed asks return None."""
    st = {'ok': True, 'watching': True, 'scanning': False, 'held': [], 'keep_hours': 24.0}

    def ask(req, timeout=None):
        if not answering[0]:
            return None
        return dict(st) if req.get('cmd') == 'status' else ({'ok': True, 'groups': []} if req.get('cmd') == 'list' else {'ok': True, 'held': []})
    return ask


def _on(plat, fn):
    old = sys.platform
    sys.platform = plat
    try:
        return fn()
    finally:
        sys.platform = old


def c_no_reach_is_not_an_alarm_at_once():
    """One ask with no answer is a pause the window says truly ("trying again", tone wait, nothing to type); only a
    silence of cat.DOWN_ESCALATE seconds over cat.DOWN_TRIES asks is an alarm, and it is still true: what was kept is safe."""
    answering = [False]
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Patch(engine, 'ask', _status_fake(answering)):
        out = app.state()
        text = out['sentence']['text']
        need(out['reach'] is False and out['tone'] == 'wait' and out['fix'] is None, 'first miss: %s %s %s' % (out['reach'], out['tone'], out['fix']))
        need('trying again' in text and "can't reach" in text.lower(), 'first miss said: %r' % text)
        need('not keeping' not in text.lower() and 'may not be saved' not in text.lower(), 'first miss is a false alarm: %r' % text)
        need('may not be saved' not in out['cat']['sentence']['text'], 'the cat says the alarm on one miss: %r' % out['cat']['sentence']['text'])
        room = app.room()
        need(room['headline']['text'] == text or 'trying again' in room['headline']['text'], 'room headline: %r' % room.get('headline'))
        # a long silence over too few asks is still a pause; many asks over too short a time too
        app.down_since, app.down_tries = time.time() - 600, 0
        need(app.state()['tone'] == 'wait', 'a long gap over a single ask is an alarm')
        app.down_since, app.down_tries = time.time() - 5, 50
        need(app.state()['tone'] == 'wait', 'many asks in five seconds is an alarm')
        app.down_since, app.down_tries = time.time() - 120, 10
        out = app.state()
        text = out['sentence']['text']
        need(out['tone'] == 'alarm' and out['fix'] and out['fix']['command'], 'after two minutes: %s %s' % (out['tone'], out['fix']))
        need("hasn't answered for a minute" in text and 'kept before now are safe' in text and 'until it\'s back' in text, 'long silence said: %r' % text)
        need('right now. Changes made now may not be saved' not in text, 'the old false sentence is back: %r' % text)
        need('hasn\'t answered' in out['cat']['sentence']['text'], 'the cat\'s own line stays calm after a minute: %r' % out['cat']['sentence']['text'])


def c_no_reach_fix_fits_platform():
    """The line to type fits the machine, and names what the installers make: the scheduled task `ScriptKitty` on
    Windows, the launchd job `com.scriptkitty.mac` on macOS, the unit `scriptkitty` on Linux."""
    inst = open(os.path.join(ROOT, 'packaging', 'install-win.ps1'), encoding='utf-8').read()
    need(re.search(r"\$task\s*=\s*'ScriptKitty'", inst), 'the Windows installer no longer names its task ScriptKitty')
    need('<string>com.scriptkitty.mac</string>' in open(os.path.join(ROOT, 'packaging', 'com.scriptkitty.mac.plist'), encoding='utf-8').read(),
         'the launchd label changed')
    answering = [False]
    for plat, want, never in (('win32', 'Start-ScheduledTask -TaskName ScriptKitty', ('systemctl', 'sudo', 'launchctl')),
                              ('darwin', 'sudo launchctl kickstart -k system/com.scriptkitty.mac', ('systemctl', 'Start-ScheduledTask')),
                              ('linux', 'sudo systemctl start scriptkitty', ('Start-ScheduledTask', 'launchctl'))):
        app = server.App(os.path.join(ROOT, 'ui', 'web'))
        with Patch(engine, 'ask', _status_fake(answering)):
            app.down_since, app.down_tries = time.time() - 120, 10
            out = _on(plat, app.state)
        fix = out['fix']
        need(out['tone'] == 'alarm' and fix and fix['command'] == want, '%s: command %r' % (plat, fix and fix['command']))
        said = fix['why']['text'] + ' ' + fix['command']
        need(not any(n in said for n in never), '%s: %r names another system\'s way' % (plat, said))
        if plat == 'win32':
            need('PowerShell' in fix['why']['text'] and 'computer' in fix['why']['text'], 'win32 gives no plain way: %r' % fix['why']['text'])
        # one miss gives nothing to type, whatever the platform
        app = server.App(os.path.join(ROOT, 'ui', 'web'))
        with Patch(engine, 'ask', _status_fake(answering)):
            need(_on(plat, app.state)['fix'] is None, '%s: a first miss hands out a command' % plat)


def c_no_reach_recovers():
    """When the service answers again the room is normal by itself: no alarm, nothing to type, the clock cleared, and a
    later miss starts a new pause instead of picking the old silence up."""
    answering = [False]
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Patch(engine, 'ask', _status_fake(answering)):
        app.state()
        app.down_since, app.down_tries = time.time() - 120, 10
        need(app.state()['tone'] == 'alarm', 'setup: the silence did not become an alarm')
        answering[0] = True
        out = app.state()
        need(out['reach'] is True and out['tone'] != 'alarm' and out['fix'] is None, 'answering again: %s %s %s' % (out['reach'], out['tone'], out['fix']))
        need('hasn\'t answered' not in out['sentence']['text'] and "can't reach" not in out['sentence']['text'].lower(),
             'the room still says the silence: %r' % out['sentence']['text'])
        need(app.down_since is None and app.down_tries == 0, 'the silence clock was not cleared')
        need(app.room()['reach'] is True and 'headline' not in app.room(), 'the room page still carries the silence')
        answering[0] = False
        out = app.state()
        need(out['tone'] == 'wait' and out['fix'] is None, 'a new miss after recovery started as an alarm: %s' % out['tone'])


# ---- the service says it is alive while busy (skd/win.py Beat + Views.heartbeat) -------------------------------

GOBACK_LIMIT = win.BEAT_LIMITS['goback']      # read once, before any control swaps the table


class _Clock:
    """A simulated clock: replaces the `time` module inside skd/win.py and ui/engine.py (time, sleep, monotonic), so a
    45 second step runs in no time and the window's staleness test sees the same seconds the service does."""

    def __init__(self, t):
        self.t = t

    def __getattr__(self, name):
        if name == 'time':
            return lambda: self.t
        if name == 'monotonic':
            return lambda: self.t
        if name == 'sleep':
            return lambda s: None
        return getattr(time, name)


def _window_says(folder, app):
    """What the window says right now, read the way it reads: engine on the person's folder, then server.App.state."""
    return via_engine(folder, app.state)


def _loop(v, k, folder, clk, secs, what, app, every=1.0, stamp=False, beat_every=2.0, look_every=1):
    """A simulated service loop, one simulated second at a time: it is inside step `what`, the heartbeat thread
    wakes every `beat_every` seconds, and the window asks every `look_every` seconds. -> [(second, state)]. `stamp` makes the loop
    stamp its progress each second (a step that is moving); False is a loop that has stopped moving."""
    seen = []
    with k.beat.step(what):
        for i in range(int(secs)):
            clk.t += every
            if stamp:
                k.beat.stamp()
            if i % int(beat_every) == 0:
                v.heartbeat()
            if (i + 1) % look_every == 0:
                seen.append((i + 1, _window_says(folder, app)))
    return seen


def _busy_rig(case):
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded(case)
    clk = _Clock(time.time())
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    return plat, k, v, folder, clk, app


def c_busy_service_is_not_down():
    """A service busy for 45 simulated seconds in a long step (a snapshot, then a go-back) never makes the window say
    it cannot reach it: every second the window gets an answer, the sentence is the plain 'one moment' line, tone wait,
    nothing to type, never the word that is not used. Afterwards the plain view comes back with no busy field."""
    for what, want in (('snapshot', 'Taking a snapshot; one moment.'), ('goback', "I'm busy putting things back; one moment.")):
        plat, k, v, folder, clk, app = _busy_rig('busy-' + what)
        olds = (win.time, engine.time)
        win.time = engine.time = clk
        try:
            seen = _loop(v, k, folder, clk, 45, what, app)
            for sec, out in seen:
                text = out['sentence']['text']
                need(out['reach'] is True, '%s: second %d, the window cannot reach a busy service: %r' % (what, sec, text))
                need("can't reach" not in text.lower() and 'not running' not in text.lower(), '%s: second %d said %r' % (what, sec, text))
                need(out['tone'] == 'wait' and out['fix'] is None, '%s: second %d: tone %s fix %s' % (what, sec, out['tone'], out['fix']))
                need(text == want and 'watch' not in text.lower(), '%s: second %d said %r, wanted %r' % (what, sec, text, want))
                need(out['cat']['sentence']['text'] == want or out['cat']['said_above'], '%s: the cat says %r' % (what, out['cat']['sentence']['text']))
            # the step is over: the loop writes its own view again, and the window is back to normal words
            v.pump(force=True)
            out = _window_says(folder, app)
            need(out['reach'] and 'one moment' not in out['sentence']['text'], 'after the step: %r' % out['sentence']['text'])
            need('busy' not in read_view(folder)['status'], 'the busy field stayed after the step')
        finally:
            win.time, engine.time = olds


def c_stuck_service_still_shows_down():
    """A loop that goes into a step and stops stamping is vouched for only until the step's limit (win.BEAT_LIMITS):
    until then the window says 'one moment'; after it the heartbeat goes quiet, the view ages past the window's 30 s
    and the window DOES say it cannot reach the service (a pause first, an alarm after a minute and asks, as n6 built).
    A loop that hangs outside any step (nothing writes the view) ages out the same way, with no heartbeat at all."""
    plat, k, v, folder, clk, app = _busy_rig('stuck')
    olds = (win.time, engine.time)
    win.time = engine.time = clk
    try:
        limit = GOBACK_LIMIT
        seen = _loop(v, k, folder, clk, limit + 120, 'goback', app, stamp=False, look_every=5)
        before = [o for sec, o in seen if sec < limit - 5]
        need(before and all(o['reach'] and 'one moment' in o['sentence']['text'] for o in before),
             'inside its limit the stuck step was already said down: %r' % before[-1]['sentence']['text'])
        after = [(sec, o) for sec, o in seen if sec > limit + 35]
        need(after, 'no time left after the limit')
        for sec, o in after:
            need(o['reach'] is False and "can't reach" in o['sentence']['text'].lower(),
                 'second %d past a hung step the window still said %r (reach %s)' % (sec, o['sentence']['text'], o['reach']))
        need(not v.heartbeat(clk.t), 'the heartbeat still wrote after the limit')
        # hung outside any step: the loop writes nothing and no step is open, so nothing vouches
        t0 = clk.t
        for i in range(60):
            clk.t += 1
            v.heartbeat()
        need(_window_says(folder, app)['reach'] is False, 'a loop that stopped writing was still reached after 60 s (t0 %.0f)' % t0)
        # and the control of the other side: the same hang with a loop that keeps stamping stays reachable (not a blanket "down")
        plat, k, v, folder, clk2, app2 = _busy_rig('stuck-moving')
        win.time = engine.time = clk2
        seen = _loop(v, k, folder, clk2, limit + 120, 'goback', app2, stamp=True, look_every=10)
        need(all(o['reach'] for sec, o in seen), 'a step that keeps stamping its progress was said down')
    finally:
        win.time, engine.time = olds


def c_view_json_never_torn():
    """The loop's pump and the heartbeat thread write view.json at the same time, hard, while a window thread reads it
    over and over: every read parses and has the fields of a view. All writes go through Views._put (one lock, a temp
    file, then a replace)."""
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded('torn')
    stop = threading.Event()
    errs, reads, writes = [], [0], [0, 0]
    big = ['x' * 200] * 400                      # make each write more than one buffer long

    def pumper():
        while not stop.is_set():
            try:
                v.pump(force=True)
                v.cache[SID_A][1]['pad'] = big
                writes[0] += 1
            except Exception as e:
                errs.append('pump: %r' % e)

    def beater():
        with k.beat.step('snapshot'):
            while not stop.is_set():
                v.last_put = 0.0                 # always due: write as hard as it will go
                try:
                    writes[1] += v.heartbeat(time.time())
                except Exception as e:
                    errs.append('heartbeat: %r' % e)

    def reader():
        p = os.path.join(folder, 'view.json')
        while not stop.is_set():
            try:
                with open(p, 'rb') as f:
                    j = json.loads(f.read().decode('utf-8'))
                reads[0] += 1
                if not (isinstance(j, dict) and j.get('v') == 1 and isinstance(j.get('t'), float) and 'status' in j and 'list' in j):
                    errs.append('a read that is not a view: %r' % (str(j)[:80],))
            except (ValueError, OSError) as e:
                errs.append('torn read: %r' % e)

    ts = [threading.Thread(target=f, daemon=True) for f in (pumper, beater, reader, reader)]
    for t in ts:
        t.start()
    time.sleep(2.0)
    stop.set()
    for t in ts:
        t.join(5)
    need(reads[0] > 100 and writes[0] > 5 and writes[1] > 5, 'the threads did not run: reads %d writes %s' % (reads[0], writes))
    need(not errs, '%d bad reads, first: %s' % (len(errs), errs[:1]))


def must_fail(fn, patches, what):
    """Run fn with the guard cut out: it has to fail, or the check was not guarding anything."""
    for p in patches:
        p.__enter__()
    try:
        fn()
    except AssertionError:
        return
    finally:
        for p in reversed(patches):
            p.__exit__()
    raise AssertionError('CONTROL did not fail: %s' % what)


def c_controls():
    must_fail(c_cloud_lines_shown, [Patch(win, 'cloud_view', lambda ln: None)], 'cloud lines not read, they still show')
    must_fail(c_cloud_lines_shown, [Patch(win.Views, 'undo', lambda self, folder, n: {'ok': True, 'nothing': True,
                                                                                       'not_restored': [], 'steps': []})],
              'the window\'s undo of a cloud line lets it through, the check still passes')
    must_fail(c_view_only_mine, [Patch(win, 'under', lambda p, f: True)], 'profile filter removed, view still passes')
    one_each = Patch(win.Views, 'fold', classmethod(lambda cls, lines: [[x] for x in lines]))    # the old view: a line is a group
    must_fail(c_recorded_wreck_tips_the_plant, [one_each], 'one line per group (the calm-room bug), the recorded wreck still tips the plant')
    must_fail(c_burst_is_one_change_and_one_undo, [one_each], 'one line per group, a burst is still one change')
    must_fail(c_overwrites_tip_the_plant, [Patch(moments, 'COUNT_OVERWRITES', False)], 'overwrites not counted, the overwrite burst still tips the plant')
    must_fail(c_linux_overwrites_tip_the_plant, [Patch(moments, 'COUNT_OVERWRITES', False)], 'overwrites not counted, the overwrite burst still tips the plant')
    must_fail(c_undo_refused_outside, [Patch(win.Views, 'owns', lambda self, ln, folder: ln.get('op') != 'note'),
                                       Patch(win, 'WINDOW_UNDO', True)],
              'ownership test removed, outside undo still refused')
    plain = Patch(win.InProfile, '_mine', lambda self, p: False)          # the wrapper hands everything to the plain platform
    follow = Patch(win._PosixAt, 'DIRF', os.O_RDONLY | os.O_DIRECTORY)     # the walk follows links
    must_fail(c_folder_swapped_before_the_undo, [plain], 'wrapper passes through, link before the undo still refused')
    must_fail(c_folder_swapped_before_the_undo, [follow], 'walk without O_NOFOLLOW, link before the undo still refused')
    must_fail(c_folder_swapped_after_it_was_opened, [plain], 'wrapper passes through, the race still lands nothing')
    must_fail(c_folder_swapped_after_it_was_opened, [follow], 'walk without O_NOFOLLOW, the race still lands nothing')
    must_fail(c_link_as_the_file_is_not_written_or_read, [plain], 'wrapper passes through, a link as the file still safe')
    must_fail(c_shadow_copy_read_without_links, [Patch(win.InProfile, 'shadow_file',
                                                       lambda self, sh, p: self._p.shadow_file(sh, p))],
              'shadow copy read by path, a junction in the copy still not followed')
    must_fail(c_shadow_copy_read_without_links, [follow], 'walk without O_NOFOLLOW, a junction in the copy still not followed')
    def loose_open(self, fd, name, how):           # the file itself opened by name, following a link
        return os.open(name, {'read': os.O_RDONLY, 'write': os.O_WRONLY,
                              'create': os.O_WRONLY | os.O_CREAT | os.O_EXCL}[how], 0o644, dir_fd=fd)
    must_fail(c_link_as_the_file_is_not_written_or_read, [Patch(win._PosixAt, 'open_file', loose_open)],
              'file opens follow links, a link as the file still safe')
    must_fail(c_window_go_back, [Patch(win, 'under', lambda p, f: True)], 'profile test removed, go-back still only Anna\'s')
    must_fail(c_back_fields_checked, [Patch(win.Views, '_back_fields', staticmethod(lambda j: (j.get('t') or 1.0, None, None, None)))],
              'field checks removed, bad asks still refused')
    import types
    loose = types.SimpleNamespace(**{n: getattr(win.statmod, n) for n in dir(win.statmod) if not n.startswith('__')})
    real = win.statmod
    loose.S_ISREG = lambda m: real.S_ISREG(m) or real.S_ISLNK(m)     # a link looks like a plain file
    blind = types.SimpleNamespace(st_ino=0, st_dev=0, st_file_attributes=0)         # fstat that says nothing
    blindos = types.SimpleNamespace(**{n: getattr(os, n) for n in dir(os) if not n.startswith('__')})
    blindos.fstat = lambda fd: blind if real.S_ISREG(os.fstat(fd).st_mode) else os.fstat(fd)   # files only
    #                                                         (only inside skd/win.py; folders as they are, so it starts)
    must_fail(c_bad_asks_skipped, [Patch(win, 'is_reparse', lambda st: False), Patch(win, 'statmod', loose),
                                   Patch(win, 'os', blindos)],
              'reparse, plain-file and swapped-file tests all removed, symlink ask still skipped')
    must_fail(c_bad_asks_skipped, [Patch(win, 'ASK_MAX', 10 ** 9)], 'size cap removed, big ask still skipped')
    must_fail(c_engine_unreachable, [Patch(engine, 'WIN_STALE', 10 ** 9)], 'staleness removed, old view still refused')
    # the Linux check can fail too: cut the socket lookup and the check must break
    must_fail(c_no_reach_is_not_an_alarm_at_once, [Patch(cat, 'DOWN_ESCALATE', 0.0), Patch(cat, 'DOWN_TRIES', 0)],
              'the first miss is said as an alarm, the check still passes')
    real_fix = words.restart_fix
    must_fail(c_no_reach_fix_fits_platform, [Patch(words, 'restart_fix', lambda platform=None: real_fix('linux'))],
              'every platform gets the Linux line, the check still passes')

    def never_clears(self, reach, now):
        if self.down_since is None and not reach:
            self.down_since = now
        self.down_tries += 0 if reach else 1
        return (now - self.down_since, self.down_tries) if self.down_since is not None else (None, 0)
    must_fail(c_no_reach_recovers, [Patch(server.App, 'reach_clock', never_clears)],
              'the silence clock is never cleared, the check still passes')
    # the service says it is alive while busy: each guard cut out must make its check fail
    must_fail(c_busy_service_is_not_down, [Patch(win.Views, 'heartbeat', lambda self, wall=None: 0)],
              'no heartbeat thread, the busy service still looks stopped')
    must_fail(c_stuck_service_still_shows_down, [Patch(win, 'BEAT_LIMITS', {k_: 10 ** 9 for k_ in win.BEAT_LIMITS}),
                                                 Patch(win, 'BEAT_DEFAULT', 10 ** 9)],
              'the heartbeat vouches forever, a hung step still shows as alive')

    def torn_put(self, base, view):               # no lock, no temp file, no replace: written in place in pieces
        data = json.dumps(view, separators=(',', ':'))
        with open(os.path.join(base, 'view.json'), 'w', encoding='utf-8') as f:
            for i in range(0, len(data), 4096):
                f.write(data[i:i + 4096])
                f.flush()
        self.last_put = view['t']
    must_fail(c_view_json_never_torn, [Patch(win.Views, '_put', torn_put)], 'view.json written in place, a read still never torn')
    failed = False
    try:
        with Patch(engine, 'sock_path', lambda: '/nonexistent'):
            c_linux_unchanged()
    except (AssertionError, engine.Unreachable):
        failed = True
    need(failed, 'CONTROL did not fail: socket lookup changed, linux check still passes')


# --------------------------------------------------------------------------------------------- the tray

def naive_raster(svg, w, h):
    """An independent drawing of the cat's SVGs: every path in them is `M x y h w v h h -w z` rectangles."""
    import re
    grid = [[(0, 0, 0, 0)] * w for _ in range(h)]
    for fill, d in re.findall(r'<path fill="#([0-9A-Fa-f]{6})" d="([^"]*)"', svg):
        rects = re.findall(r'M(\d+) (\d+)h(-?\d+)v(-?\d+)h(-?\d+)z', d)
        need(len(rects) == d.count('M'), 'a path that is not plain rectangles: %s' % d[:60])
        rgb = tuple(int(fill[i:i + 2], 16) for i in (0, 2, 4))
        for x, y, dx, dy, _ in rects:
            for j in range(int(y), int(y) + int(dy)):
                for i in range(int(x), int(x) + int(dx)):
                    grid[j][i] = rgb + (255,)
    return grid


def c_tray_icons():
    import io
    import struct
    from PIL import Image
    out = os.path.join(SCR, 'icons')
    shutil.rmtree(out, ignore_errors=True)
    n = 0
    for look in cat.LOOKS:
        for kind in ('dark', 'light'):
            ico = win_tray.build_ico(look, kind)
            res, typ, count = struct.unpack('<HHH', ico[:6])
            need((res, typ, count) == (0, 1, 2), 'ICO header %s' % ((res, typ, count),))
            for i, size in enumerate(win_tray.SIZES):
                w, h, _, _, planes, bpp, length, off = struct.unpack('<BBBBHHII', ico[6 + 16 * i:22 + 16 * i])
                need((w, h, planes, bpp) == (size, size, 1, 32), 'ICO entry %s' % ((w, h, planes, bpp),))
                png = ico[off:off + length]
                need(png[:8] == b'\x89PNG\r\n\x1a\n' and off + length <= len(ico), 'entry %d is not a PNG inside the file' % i)
                got = Image.open(io.BytesIO(png)).convert('RGBA')
                svg = open(os.path.join(win_tray.CAT_DIR, 'cat-%s-%d-%s.svg' % (look.replace('_', '-'), size, kind))).read()
                want = naive_raster(svg, size, size)
                have = [[got.getpixel((x, y)) for x in range(size)] for y in range(size)]
                bad = [(x, y) for y in range(size) for x in range(size)
                       if (have[y][x] if have[y][x][3] else (0, 0, 0, 0)) != want[y][x]]
                need(not bad, '%s %s %d: %d pixels differ, first %s' % (look, kind, size, len(bad), bad[:1]))
                need(any(p[3] for row in have for p in row), 'an empty picture')
                n += 1
    need(n == 16, 'looked at %d pictures' % n)
    p1 = win_tray.icon_file('asleep', 'dark', out_dir=out)
    t1 = os.path.getmtime(p1)
    time.sleep(0.02)
    need(win_tray.icon_file('asleep', 'dark', out_dir=out) == p1 and os.path.getmtime(p1) == t1, 'the icon was drawn again with nothing new')
    need(win_tray.bar_kind(lambda: 0) == 'dark' and win_tray.bar_kind(lambda: 1) == 'light', 'bar kind')

    def gone():
        raise OSError
    need(win_tray.bar_kind(gone) == 'dark', 'bar kind when unreadable')
    long = cat.look(None, [], [], reach=False)
    long['sentence']['text'] = 'word ' * 100
    need(len(win_tray.tooltip(long)) <= 127 and '\n' not in win_tray.tooltip(long), 'tooltip length')


class FakeApi:
    taskbar_created = 0xC123

    def __init__(self, choose=None):
        self.calls, self.choose = [], choose

    def load_icon(self, path):
        return 'icon:' + os.path.basename(path)

    def notify(self, op, hwnd, icon, tip):
        self.calls.append(('notify', op, hwnd, icon, tip))

    def popup(self, hwnd, items):
        self.calls.append(('popup', hwnd, items))
        return self.choose

    def post(self, hwnd, msg):
        self.calls.append(('post', hwnd, msg))

    def destroy(self, hwnd):
        self.calls.append(('destroy', hwnd))

    def quit(self):
        self.calls.append(('quit',))


def c_tray_messages():
    old = os.environ.get('LOCALAPPDATA')
    os.environ['LOCALAPPDATA'] = os.path.join(SCR, 'tray-appdata')
    try:
        opened = []
        api = FakeApi(choose=win_tray.ID_QUIT)
        t = win_tray.Tray(api, 'dark', opener=lambda: opened.append(1))
        t.hwnd = 7
        t.add()
        c = api.calls[-1]
        need(c[:3] == ('notify', win_tray.NIM_ADD, 7) and c[3] == 'icon:cat-not-protecting-dark.ico' and 'Asking ScriptKitty' in c[4], 'add: %s' % (c,))
        need(t.on_message(win_tray.WM_TRAY, 1, win_tray.WM_LBUTTONDBLCLK) == (True, 0) and opened == [1], 'a double-click did not open the window')
        t.on_message(win_tray.WM_TRAY, 1, win_tray.WM_RBUTTONUP)
        pop = [x for x in api.calls if x[0] == 'popup'][-1]
        labels = [i[1] for i in pop[2] if i]
        need(labels[0] == 'Open ScriptKitty' and labels[-1] == 'Quit' and len(labels) == 3 and None in pop[2], 'menu %s' % labels)
        need(pop[2][1][2] is False and pop[2][0][2] and pop[2][3][2], 'the status line is not greyed')
        need(('destroy', 7) in api.calls, 'Quit did not close the window')
        api.choose = win_tray.ID_OPEN
        t.on_message(win_tray.WM_TRAY, 1, win_tray.WM_CONTEXTMENU)
        need(opened == [1, 1], 'menu Open did not open the window')
        new = cat.look({'ok': True, 'watching': True, 'held': []}, [], [], time.time(), reach=True)
        t.set_state(new)
        need(api.calls[-1] == ('post', 7, win_tray.WM_POLLED), 'poll thread did not wake the window thread')
        t.on_message(win_tray.WM_POLLED, 0, 0)
        c = api.calls[-1]
        need(c[1] == win_tray.NIM_MODIFY and c[3] == 'icon:cat-asleep-dark.ico' and 'All quiet' in c[4], 'modify: %s' % (c,))
        need(t.on_message(api.taskbar_created, 0, 0) == (True, 0) and api.calls[-1][1] == win_tray.NIM_ADD, 'explorer restart')
        need(t.on_message(0x9999, 0, 0) == (False, 0), 'an unknown message was taken')
        t.on_message(win_tray.WM_DESTROY, 0, 0)
        need(api.calls[-2][1] == win_tray.NIM_DELETE and api.calls[-1] == ('quit',), 'destroy: %s' % api.calls[-2:])
    finally:
        if old is None:
            os.environ.pop('LOCALAPPDATA', None)
        else:
            os.environ['LOCALAPPDATA'] = old


def c_tray_dispatch():
    import tray as tray_mod
    fakes = {}
    for name in ('win_tray', 'mac_tray'):
        fakes[name] = (sys.modules.get(name), type(sys)(name))
        fakes[name][1].main = lambda argv=None, n=name: {'win_tray': 11, 'mac_tray': 12}[n]
    old = sys.platform
    try:
        sys.modules['win_tray'], sys.modules['mac_tray'] = fakes['win_tray'][1], fakes['mac_tray'][1]
        sys.platform = 'win32'
        r1 = tray_mod.main([])
        sys.platform = 'darwin'
        r2 = tray_mod.main([])
    finally:
        sys.platform = old
        for name, (o, _) in fakes.items():
            if o is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = o
    need((r1, r2) == (11, 12), 'tray.py handed over to %s' % ((r1, r2),))


def c_tray_controls():
    real = win_tray.rasterise
    win_tray.rasterise = lambda w, h, paths: real(w, h, paths)[::-1]            # drawn upside down
    failed = False
    try:
        c_tray_icons()
    except AssertionError:
        failed = True
    finally:
        win_tray.rasterise = real
    need(failed, 'CONTROL did not fail: a flipped picture still passes')
    must_fail(c_tray_messages, [Patch(win_tray.Tray, 'command', lambda self, cmd: None)], 'menu commands removed, tray check still passes')


def c_appdata_churn_is_quiet():
    """Windows' own AppData churn, in the shape the Windows engine really writes (win.Views.group_of: one line is one
    group, `paths` holds that one path): never a moment, never big, one collapsed line in the notebook. CONTROL: the
    same lines for files under Documents ARE a big moment, so the check can fail."""
    now = time.time()
    root = 'C:\\Users\\sam\\'
    def lines(prefix):
        out = []
        for i in range(214):
            ln = {'n': 100 + i, 't': now - 300 + i * 0.1, 'op': 'delete' if i < 8 else 'replace', 'path': root + prefix + 'f%d.dat' % i,
                  'size': 10, 'kept': {'how': 'none' if i == 0 else 'copy'}}
            out.append(win.Views.group_of(ln, False))
        return out
    quiet = lines('AppData\\Local\\Microsoft\\Windows\\INetCache\\')
    m = moments.model({'ok': True, 'groups': quiet}, now)
    need(m['moments'] == [] and m['changes'] == [], 'AppData churn made %d moments' % len(m['moments']))
    need(m['quiet']['text'] == 'Windows tidied 214 of its own files in AppData', 'quiet line %r' % m['quiet']['text'])
    tl = words.timeline(quiet, now)
    need([r['row'] for r in tl] == ['quiet'] and len(tl[0]['lines']) == 214, 'notebook rows %s' % [r['row'] for r in tl])
    need(words.lost_notice(quiet) is None, 'a lost AppData file raised a notice')
    cdp = lines('AppData\\Local\\ConnectedDevicesPlatform\\L.sam\\')
    need(moments.model({'ok': True, 'groups': cdp}, now)['moments'] == [], 'Windows ConnectedDevicesPlatform churn made a moment')
    need(win.churn_kind(root + 'AppData\\Local\\ConnectedDevicesPlatform\\L.sam\\x.db') == 'appdata', 'win.py does not call ConnectedDevicesPlatform churn')
    nq = words.notices({'unprotected': [{'t': now, 'path': root + 'AppData\\Local\\Microsoft\\Edge\\User Data\\a.hyb', 'why': 'no shadow copy had been made before this change'}]}, now)
    need(not any('could not be protected' in str(n) for n in nq), 'an unprotected Edge profile file raised an alarm')
    nd = words.notices({'unprotected': [{'t': now, 'path': root + 'Documents\\a.docx', 'why': 'no shadow copy had been made before this change'}]}, now)
    need(any('could not be protected' in str(n) for n in nd), 'CONTROL: an unprotected Documents file raised no alarm')
    need(moments.model({'ok': True, 'groups': lines('AppData\\Local\\D3DSCache\\b5a3\\')}, now)['moments'] == [], 'D3DSCache churn made a moment')
    own = lines('Documents\\')
    m2 = moments.model({'ok': True, 'groups': own}, now)
    need(m2['moments'] and m2['moments'][0]['size'] == 'big' and 'quiet' not in m2, 'CONTROL: the same lines under Documents are not a big moment')
    need(words.lost_notice(own) is not None, 'CONTROL: no notice for a lost file under Documents')
    # an ordinary delete of the person's own file keeps its Undo and its Go back
    one = words.line(own[0], now)
    need(one['undo']['can'] and one['go_back']['can'], 'ordinary line: undo %s go_back %s' % (one['undo'], one['go_back']))


def _burst_model(ops, n, t0=None, root='C:\\Users\\sam\\Documents\\'):
    """Diary lines in the shape the Windows engine writes, folded by the real Views.fold, made into groups by
    the real Views.group_of, read by moments.model. -> the moments."""
    now = time.time()
    lines, k = [], 0
    for op, cnt in ops:
        for i in range(cnt):
            k += 1
            lines.append({'n': 1000 + k, 't': now - 100 + k * 0.05, 'op': op, 'path': root + '%s%d.docx' % (op, i), 'size': 10,
                          'kept': {'how': 'new' if op == 'create' else 'shadow'}})
    groups = [win.Views.group_of_lines(g, False) for g in win.Views.fold(lines)]
    return groups, moments.model({'ok': True, 'groups': groups}, now), now


def c_overwrites_tip_the_plant():
    """The owner's rule (2026-11-15): a burst of files written over in place tips the plant at the same threshold as
    deletes. 50 in-place writes are ONE group (Views.fold), not 50. Creates never count, our own put-backs never
    count, a mix of deletes and overwrites over the threshold does, under it does not."""
    N = moments.BIG_REMOVED
    for op in ('change', 'replace'):
        groups, m, now = _burst_model([(op, 50)], 50)
        need(len(groups) == 1 and groups[0]['overwritten'] == 50, '50 %s lines made %d groups' % (op, len(groups)))
        need(m['moments'][0]['size'] == 'big' and m['moments'][0]['open'][0]['thing'] == 'plant', '50 %s: plant stands: %s' % (op, m['moments']))
        need(m['moments'][0]['line']['text'] == '50 files were changed.', 'words %r' % m['moments'][0]['line']['text'])
        _, m, _ = _burst_model([(op, N)], N)
        need(m['moments'][0]['size'] == 'big', 'exactly %d %s lines did not tip' % (N, op))
        _, m, _ = _burst_model([(op, N - 1)], N - 1)
        need(m['moments'][0]['size'] == 'small', '%d %s lines tipped the plant' % (N - 1, op))
    _, m, _ = _burst_model([('delete', 3), ('change', 3)], 6)
    need(m['moments'][0]['size'] == 'big' and m['moments'][0]['open'][0]['line']['text'] == '3 files were deleted and 3 changed.',
         'mix: %s' % m['moments'])
    _, m, _ = _burst_model([('delete', 6), ('change', 8)], 14)
    need(m['moments'][0]['open'][0]['line']['text'] == '6 files were deleted and 8 changed.', 'mix words %s' % m['moments'][0]['open'])
    _, m, _ = _burst_model([('delete', 2), ('change', 2)], 4)
    need(m['moments'][0]['size'] == 'small', 'a mix under the threshold tipped')
    _, m, _ = _burst_model([('create', 60)], 60)
    need(m['moments'][0]['size'] == 'small', 'creates alone tipped the plant')
    _, m, _ = _burst_model([('create', 30), ('change', 3)], 33)       # files made in the burst and written again: not wrecked
    need(m['moments'][0]['size'] == 'small', 'files made and written in one burst counted as overwritten')
    back = [win.Views.group_of({'n': 5000 + i, 't': time.time() - 50 + i, 'op': 'back', 'path': 'C:\\Users\\sam\\Documents\\b%d.docx' % i,
                                'size': 1, 'kept': {'how': 'copy'}}, False) for i in range(60)]
    need(moments.model({'ok': True, 'groups': back}, time.time())['moments'] == [], 'our own put-backs made a moment')
    # quiet platform churn overwritten in bulk stays quiet
    _, m, _ = _burst_model([('replace', 80)], 80, root='C:\\Users\\sam\\AppData\\Local\\Microsoft\\Windows\\INetCache\\')
    need(m['moments'] == [], 'AppData overwrites made a moment')
    # a burst on Windows that is a CONTROL for fold: one line per group never tips
    real = win.Views.fold
    win.Views.fold = classmethod(lambda cls, lines: [[x] for x in lines])
    try:
        _, m, _ = _burst_model([('change', 50)], 50)
        need(m['moments'][0]['size'] == 'small', 'control: one group per line still tips')
    finally:
        win.Views.fold = real


def c_linux_overwrites_tip_the_plant():
    """The same rule on the Linux engine's shape: counts.change and `overwritten` as daemon.summarize writes them."""
    daemon = load('skd_daemon_for_ui', os.path.join(ROOT, 'skd', 'daemon.py'))
    N, now = moments.BIG_REMOVED, time.time()
    def g(i, counts, over=None, **kw):
        d = {'id': i, 't0': now - 60, 't1': now - 59, 'counts': counts, 'bytes': 0, 'lost': 0, 'undone': False, 'by_sk': False,
             'destructive': True, 'n': sum(counts.values()), 'paths': [], 'where': '/home/a', 'who': {}, 'by': []}
        if over is not None:
            d['overwritten'] = over
        d.update(kw)
        return d
    def big(gs):
        return [x for x in moments.model({'ok': True, 'groups': gs}, now)['moments'] if x['size'] == 'big']
    need(big([g(1, {'change': 12}, 12)]) and big([g(1, {'change': 12}, 12)])[0]['line']['text'] == '12 files were changed.', 'N overwrites no plant')
    need(not big([g(1, {'change': N - 1}, N - 1)]), 'under threshold tipped')
    need(big([g(1, {'delete': 2, 'change': 3}, 3)]), 'mix over threshold did not tip')
    need(not big([g(1, {'create': 99})]), 'creates tipped')
    need(not big([g(1, {'change': 99}, 99, by_sk=True)]), 'our own put-back tipped')
    need(not big([g(1, {'create': 20, 'change': 20}, 0)]), 'files made and written in one stretch tipped')
    # the engine's own counting, with the real daemon.summarize
    ents = [{'n': i, 'op': 'change', 'path': '/home/a/f%d' % i, 'h': 'h%d' % i, 'fs': 1, 'bs': 10, 'before': True, 't': now} for i in range(7)]
    ents += [{'n': 20 + i, 'op': 'create', 'path': '/home/a/n%d' % i, 'h': 'n%d' % i, 'fs': 1, 't': now} for i in range(9)]
    ents += [{'n': 40 + i, 'op': 'change', 'path': '/home/a/n%d' % i, 'h': 'n%d' % i, 'fs': 1, 'bs': 10, 'before': True, 't': now} for i in range(9)]
    class _S:
        undone = set()
    daemon.S = _S
    out = daemon.summarize({'id': 1, 't0': now - 5, 't1': now - 4, 'e': ents, 'ws': [], 'key': None})
    need(out['counts'].get('change') == 16 and out['overwritten'] == 7, 'daemon.summarize: %s %s' % (out['counts'], out.get('overwritten')))
    need(big([out]) and big([out])[0]['line']['text'] == '7 files were changed.', 'summarize output does not tip: %s' % out['counts'])


RECORDED = os.path.join(HERE, 'fixtures', 'recorded-wreck-diary.jsonl')


def _recorded_view():
    """The REAL diary lines of the recorded Windows run (VM 118, 2026-11-14: a script running as the user `dev`
    deleted 6 files in C:\\Users\\dev\\proj in one burst, overwrote 5 in D:\\proj, and deleted a MinIO bucket), pushed
    through the real Views code into dev's view.json and then through moments.model, as the room does. The only
    change: the paths are moved under the fake volume (the Pi cannot make C:\\ paths) and dev's SID is Anna's."""
    plat, k, v, cli, pa, pb, folder = mk('recorded')
    sid_dev = 'S-1-5-21-1058359373-2028807748-4039867851-1001'
    lines = [json.loads(x) for x in open(RECORDED, encoding='utf-8')]
    need(len(lines) == 175 and sum(1 for x in lines if x['op'] == 'delete' and 'proj' in x['path']) == 6, 'fixture is not the recorded diary')
    t_end = max(x['t'] for x in lines)
    def tr(p):
        if p.lower().startswith('c:\\users\\dev'):
            return pa + p[len('C:\\Users\\dev'):].replace('\\', '/')
        if p.lower().startswith('d:\\'):
            return os.path.join(os.path.dirname(os.path.dirname(pa)), 'D', p[3:].replace('\\', '/'))
        return p
    with open(k.diary.path, 'w', encoding='utf-8') as f:
        for x in lines:
            x = dict(x)
            for key in ('path', 'from'):
                if isinstance(x.get(key), str) and x['op'] != 'adapter':
                    x[key] = tr(x[key])
            if x.get('owner') == sid_dev:
                x['owner'] = SID_A
            f.write(json.dumps(x, separators=(',', ':')) + '\n')
    plat.clock = t_end + 20
    v.pump(force=True)
    view = read_view(folder)
    return view, moments.model(view['list'], t_end + 20), lines


def c_recorded_wreck_tips_the_plant():
    """THE CALM-ROOM BUG (found 2026-11-15 from VM 118's diary): the wreck was in dev's view the whole time, but as
    six separate one-file groups (counts.delete 1 each), and the plant needs a group that removed 5 or more. Now a
    burst is one group, so the room sees one big delete. CONTROL: with the old one-line-per-group view the same
    diary gives no big moment."""
    view, m, lines = _recorded_view()
    big = [x for x in m['moments'] if x['size'] == 'big']
    need(len(big) == 1, 'big moments: %s' % [(x['size'], x['line']['text']) for x in m['moments']])
    need(big[0]['open'][0]['thing'] == 'plant', 'nothing fell: %s' % big[0]['open'])
    # 2026-11-15 (owner's rule): the same run also wrote over 5 files in place in proj, and 5 on D:. 2026-11-16: that is ONE
    # moment, so ONE thing falls (the plant) and one tap puts back every line of it; the words add the counts up
    need(len(big[0]['open']) == 1, 'one moment, one thing: %s' % big[0]['open'])
    need(big[0]['open'][0]['line']['text'] == '6 files were deleted and 10 changed.', 'the plant says %r' % big[0]['open'][0]['line']['text'])
    need(len(big[0]['open'][0]['ids']) >= 2 and big[0]['open'][0]['id'] in big[0]['open'][0]['ids'], 'the plant holds %s' % big[0]['open'][0].get('ids'))
    need(big[0]['line']['text'] == '6 files were deleted and 10 changed.', 'the room says %r' % big[0]['line']['text'])
    first_delete = min(x['n'] for x in lines if x['op'] == 'delete' and 'proj' in x['path'])
    need(big[0]['open'][0]['id'] == first_delete, 'the group is not the delete burst: %s' % big[0]['open'])
    need(any(x.get('kind') == 'cloud' for x in m['moments']), 'the cloud delete is not a moment')
    need(not any(x['size'] == 'big' for x in m['moments'] if len(x['ids']) > 400), 'churn made a big moment')
    # the churn of the same diary stays quiet: no group of it is bigger than one line
    need(all(g['n'] == 1 for g in view['list']['groups'] if 'AppData' in g['where']), 'AppData lines were folded')


def c_burst_is_one_change_and_one_undo():
    """Six files deleted at once are ONE change in the list, and undoing it puts all six back."""
    plat, k, v, cli, pa, pb, folder = mk('burst')
    fs = [os.path.join(pa, 'proj%d.txt' % i) for i in range(6)]
    for i, f in enumerate(fs):
        cw.wr(f, b'v%d' % i)
    k.scan()
    for f in fs:
        os.remove(f)
    ev(plat, k, *[(win.REMOVED, f) for f in fs])
    v.pump(force=True)
    groups = [g for g in read_view(folder)['list']['groups'] if 'delete' in g['counts']]
    need(len(groups) == 1 and groups[0]['counts']['delete'] == 6 and groups[0]['n'] == 6, 'groups: %s' % groups)
    gid = groups[0]['id']
    m = moments.model({'ok': True, 'groups': groups}, plat.now() + 1)
    need(m['moments'][0]['size'] == 'big' and m['moments'][0]['open'][0]['id'] == gid, 'not a big moment: %s' % m['moments'])
    with Service(v) as svc:
        r = via_engine(folder, lambda: engine.call({'cmd': 'undo', 'id': gid}, 20))
        time.sleep(0.4)
    need(svc.err is None, 'service raised %r' % svc.err)
    need(r.get('ok') is True and r.get('restored') == 6 and r.get('not_restored') == [], 'reply %s' % r)
    need(all(cw.rd(f) == b'v%d' % i for i, f in enumerate(fs)), 'not every file is back')
    g = [g for g in read_view(folder)['list']['groups'] if g['id'] == gid][0]
    need(g['undone'] is True, 'the burst is not marked undone')



def _ask_once(v, folder, cmd):
    """What the window does, with the service's passes counted: drop one ask file, run ONE pass, and return
    (the answer, the view as it stands the moment the answer exists)."""
    name = 'ask-%08d' % int(time.time() * 1000 % 10 ** 8)
    with open(os.path.join(folder, 'ask', name + '.json'), 'w', encoding='utf-8') as f:
        json.dump(dict(cmd, ask=name), f)
    v.pump(force=True)
    with open(os.path.join(folder, 'answers', name + '.json'), encoding='utf-8') as f:
        ans = json.load(f)
    return ans, read_view(folder)


def _old_order(v):
    """The control for the stale view: the service as it was, reading the diary only at the start of a pass."""
    flag = {'in': False}
    asks, ingest = v._asks, v._ingest

    def a(*x):
        flag['in'] = True
        try:
            return asks(*x)
        finally:
            flag['in'] = False

    def i(now):
        if not flag['in']:
            ingest(now)
    v._asks, v._ingest = a, i


def _burst_world(case, n=6):
    plat, k, v, cli, pa, pb, folder = mk(case)
    fs = [os.path.join(pa, 'proj', 'n%d.txt' % i) for i in range(n)]
    for i, f in enumerate(fs):
        cw.wr(f, b'v%d' % i)
    k.scan()
    for f in fs:
        os.remove(f)
    ev(plat, k, *[(win.REMOVED, f) for f in fs])
    v.pump(force=True)
    gid = [g for g in read_view(folder)['list']['groups'] if 'delete' in g['counts']][0]['id']
    os.makedirs(os.path.join(folder, 'ask'), exist_ok=True)
    return plat, k, v, folder, fs, gid


def c_answer_lands_on_a_view_that_already_says_back():
    """THE CAT SAID "Nothing came back" OVER FILES THAT WERE BACK (recorded run 2026-11-15, the tipped plant): the
    window says "back" only when the list says the change is undone, and it reads the list the moment the answer
    exists. The service answered an undo and wrote the view in the same pass, but had not yet read the `back` lines
    its own undo had just written, so that view still said "not undone". Now the view is made current before the
    answer is. CONTROL: with the old order the same pass leaves the list saying not undone."""
    plat, k, v, folder, fs, gid = _burst_world('answer-fresh')
    ans, view = _ask_once(v, folder, {'cmd': 'undo', 'id': gid})
    need(ans.get('ok') is True and ans.get('restored') == 6, 'reply %s' % ans)
    need(all(cw.rd(f) == b'v%d' % i for i, f in enumerate(fs)), 'not every file is back')
    g = [g for g in view['list']['groups'] if g['id'] == gid][0]
    need(g['undone'] is True, 'the answer exists but the list still says the change is not undone')
    room = moments.model(view['list'], plat.now() + 5)
    need([c['undone'] for c in room['changes'] if c['id'] == gid] == [True], 'the room list: %s' % room['changes'])
    plat, k, v, folder, fs, gid = _burst_world('answer-stale')
    _old_order(v)
    ans, view = _ask_once(v, folder, {'cmd': 'undo', 'id': gid})
    need(ans.get('restored') == 6, 'control: reply %s' % ans)
    g = [g for g in view['list']['groups'] if g['id'] == gid][0]
    need(g['undone'] is False, 'CONTROL did not fail: the old order also gave a fresh list')


def _overwrite_world(case):
    """Five files in a folder, each written twice in one burst after a shadow copy (the recorded run's D:\\proj: two
    diary lines per file, both kept from the same shadow copy)."""
    plat, k, v, cli, pa, pb, folder = mk(case)
    fs = [os.path.join(pa, 'proj', 'notes%d.txt' % i) for i in range(5)]
    for i, f in enumerate(fs):
        cw.wr(f, b'orig%d' % i)
    k.scan()
    k.tick()
    plat.clock += 120
    for rnd in (1, 2):
        for f in fs:
            with open(f, 'wb') as fh:
                fh.write(b'junk%d' % rnd)
        with Patch(win, 'LATE_ECHO', 0.0):      # a diary written before the late echo was dropped (the recorded run's)
            ev(plat, k, *[(win.MODIFIED, f) for f in fs])
        plat.clock += 1.5
    v.pump(force=True)
    need(len([x for x in k.diary.read() if x['op'] == 'change']) == 10, 'control: two lines per file expected')
    return plat, k, v, folder, fs


def c_file_written_twice_in_a_burst_is_one_file_and_one_put_back():
    """THE NOTEBOOK SAID "10 files" FOR 5, AND "Put nothing back" OVER 5 RESTORED FILES (recorded run, D:\\proj): a file
    written twice has two lines kept from one shadow copy. Undoing both made the second refuse ("changed again after
    the copy"), and the refused path blanked the first one's success. Now a group counts one file per path and an undo
    puts back the earliest line of each. CONTROL: handing the engine both lines per file, as before, fails the same way."""
    plat, k, v, folder, fs = _overwrite_world('twice')
    g = [g for g in read_view(folder)['list']['groups'] if g['destructive']]
    need(len(g) == 1 and g[0]['counts'] == {'change': 5} and g[0]['n'] == 5 and len(g[0]['paths']) == 5, 'group: %s' % g)
    need(words.line(g[0], plat.now())['sentence']['text'].startswith('Changed 5 files'),
         'notebook says %r' % words.line(g[0], plat.now())['sentence']['text'])
    r = v._reply(os.path.dirname(os.path.dirname(fs[0])), {'cmd': 'undo', 'id': g[0]['id']})
    need(r.get('ok') is True and r.get('restored') == 5 and r.get('not_restored') == [], 'reply %s' % r)
    need([cw.rd(f) for f in fs] == [b'orig%d' % i for i in range(5)], 'not every file is back')
    rep = words.report(r, 'undo')
    need(rep['outcome'] == 'all_back' and rep['head']['text'].startswith('Put back 5 files'), 'words: %s %s' % (rep['outcome'], rep['head']))
    plat, k, v, folder, fs = _overwrite_world('twice-control')
    gid = [g for g in read_view(folder)['list']['groups'] if g['destructive']][0]['id']
    with Patch(win.Views, '_group_members', lambda self, fo, lines, n: {x['n'] for x in lines if x.get('op') == 'change'}):
        r = v._reply(os.path.dirname(os.path.dirname(fs[0])), {'cmd': 'undo', 'id': gid})
    need(r.get('ok') is False and r.get('restored') == 0 and len(r.get('not_restored') or []) == 5
         and [cw.rd(f) for f in fs] == [b'orig%d' % i for i in range(5)],
         'CONTROL did not fail the old way: %s' % r)


def _cleared_rig(case, remove):
    """Three copies of ours on the volume, 100 s apart; with `remove`, Windows deletes the OLDEST behind the keeper's back (the
    fake's list_shadows no longer lists it, as vssadmin stopped listing it in real run 5, VolSnap 33). Then the service looks again
    (Keeper._reconcile, as tick does) and writes its view. -> (plat, k, v, folder, ids, app)."""
    plat, k, v, cli, pa, pb, folder, fa, fb = seeded(case)
    vol = k.volumes()[0]
    for _ in range(3):
        plat.clock += 100
        ent, why = k.make_copy(vol)
        need(ent, 'setup: no copy made: %s' % why)
    ids = [s['id'] for s in k.reg.ours(vol)]
    need(len(ids) >= 3, 'setup: %d copies' % len(ids))
    if remove:
        plat.windows_clear(ids[0])        # with its Volsnap 33, as in real run 6 (n28: Windows is named only then)
        plat.clock += 10
    k._reconcile(vol)
    plat.clock += win.CLEARED_CONFIRM_SECS + 1       # a second look some seconds later: both miss it (run 9 finding 92)
    k._reconcile(vol)
    v.written.clear()                    # the view is rewritten now, not at the next heartbeat
    v.pump(force=True)
    return plat, k, v, folder, ids, server.App(os.path.join(ROOT, 'ui', 'web')), vol


def c_windows_clearing_copies_is_told():
    """n11. Windows deletes ScriptKitty's old copies on its own to stay under its shadow-storage cap (README finding 54). The person
    is told in plain words, with the real time of the oldest copy that is left: in the status the service writes, in the notebook's
    notices, and as the room's standing line (and its short form). CONTROL: nothing removed, no such words anywhere. CONTROL 2:
    the service's recording of it cut out, the same removal is not said (this check fails)."""
    plat, k, v, folder, ids, app, vol = _cleared_rig('cleared', True)
    left = k.reg.ours(vol)
    need(len(left) == 2 and ids[0] not in [s['id'] for s in left], 'setup: the removed copy is still in our registry')
    edge = words.clock(left[0]['t'])
    st = read_view(folder)['status']
    need(st.get('cleared') and st['cleared'][0]['n'] == 1 and abs(st['cleared'][0]['oldest'] - left[0]['t']) < 0.01,
         'the view does not say Windows removed a copy: %r' % st.get('cleared'))
    out = _window_says(folder, app)
    notes = [n['text'] for n in out['notices'] if n['from'] == ['cleared']]
    need(len(notes) == 1, 'the notebook has %d lines about it: %r' % (len(notes), [n['text'] for n in out['notices']]))
    need(notes[0].startswith('Windows cleared some of my older copies on ') and ('from before %s can\'t be put back now.' % edge) in notes[0],
         'the notebook line is wrong (want the oldest kept copy %s): %r' % (edge, notes[0]))
    need('watch' not in notes[0].lower() and '\\' not in notes[0], 'the line carries a word or a path a person should not read: %r' % notes[0])
    room = via_engine(folder, app.room)
    h = room.get('headline') or {}
    need(h.get('text') == notes[0] and ('before %s can\'t be put back now.' % edge) in h.get('short', ''),
         'the room has no standing line, or not this one: %r' % h)
    # the notice survives a restart of the service (its record is on disk), and a second look does not double it
    k2 = win.Keeper(plat, k.cfg)
    k2._reconcile(vol)
    need(k2.reg.cleared()[vol]['n'] == 1, 'a second look counted the same removal again: %r' % k2.reg.cleared())
    # it ends with the keep time: a day on, the old copies would be gone anyway and the line is not kept forever
    plat.clock += k.cfg.keep + 10
    v.written.clear()
    v.pump(force=True)
    need('cleared' not in read_view(folder)['status'], 'the line stayed past the keep time')

    # CONTROL: Windows removed nothing: no field, no words, no room line
    plat, k, v, folder, ids, app, vol = _cleared_rig('cleared-none', False)
    need('cleared' not in read_view(folder)['status'], 'CONTROL: a removal was said when none happened')
    out = _window_says(folder, app)
    need(not [n for n in out['notices'] if 'cleared' in n['from'] or 'Windows cleared' in n['text']], 'CONTROL: the notebook said it')
    need('headline' not in via_engine(folder, app.room), 'CONTROL: the room said it: %r' % via_engine(folder, app.room).get('headline'))

    # CONTROL 2: the guard cut out (the service stops recording what it found): the same removal is not said, so the check above would fail
    with Patch(win.Registry, 'note_cleared', lambda self, *a: None):
        plat, k, v, folder, ids, app, vol = _cleared_rig('cleared-cut', True)
        need('cleared' not in read_view(folder)['status'], 'CONTROL 2 setup: still said with the recording cut out')


CHECKS = [('the view holds only that person\'s changes, in the ENGINE-API shapes', c_view_only_mine),
          ('the recorded wreck (real diary of the VM run: 6 deletes in one burst) is one big delete in the room: the plant tips (control: the old one-line groups do not)', c_recorded_wreck_tips_the_plant),
          ('a burst of deletes is one change in the list and one undo puts every file back', c_burst_is_one_change_and_one_undo),
          ('the answer to an undo lands on a list that already says back (control: the old order leaves it stale)', c_answer_lands_on_a_view_that_already_says_back),
          ('a file written twice in a burst: counted once, one put-back, no false "not back" (control: both lines as before fail)', c_file_written_twice_in_a_burst_is_one_file_and_one_put_back),
          ('AppData churn from the Windows engine is quiet background (control: the same files in Documents are a big moment)', c_appdata_churn_is_quiet),
          ('words.py, moments.py and the room read the view and say a headline', c_shapes_read_by_words),
          ('undo through the folder: asked, put back, answered, marked undone', c_undo_roundtrip),
          ('an ask for a change outside the profile is refused in plain words', c_undo_refused_outside),
          ('WINDOW_UNDO switched off: undo, mark and back answer with the administrator command',
           c_flag_off_answers_with_the_admin_command),
          ('a folder turned into a link before the undo: refused, nothing lands in the target',
           c_folder_swapped_before_the_undo),
          ("the refusal names whose folder it is: her own, or the profile's name for an administrator; matched by prefix",
           c_whose_folder_in_the_words),
          ('a folder swapped for a link after it was opened: nothing lands in the target',
           c_folder_swapped_after_it_was_opened),
          ('a link as the file itself: neither written through nor read into the store',
           c_link_as_the_file_is_not_written_or_read),
          ('the old version out of a shadow copy: put back; a junction kept in the copy is not followed',
           c_shadow_copy_read_without_links),
          ('go-back from the window: mark, back to a time, one folder only, take-back; only the person\'s files',
           c_window_go_back),
          ('overwrites tip the plant like deletes (Windows: a burst of in-place writes is one group; creates, put-backs and quiet churn never do)', c_overwrites_tip_the_plant),
          ('the same rule on the Linux engine shape (daemon.summarize): overwrites + deletes over the threshold tip the plant', c_linux_overwrites_tip_the_plant),
          ('mark and back fields checked and bad ones answered in plain words', c_back_fields_checked),
          ('asks that are links, too big, not JSON or folders are skipped and deleted', c_bad_asks_skipped),
          ('answers older than ten minutes are removed', c_old_answers_swept),
          ('our own state folder is never diaried', c_state_not_diaried),
          ('engine.py: missing folder, stale view, other commands, unanswered undo', c_engine_unreachable),
          ('engine.py on Linux: same framing, same errors; default sockets', c_linux_unchanged),
          ('server.py: Windows and macOS folders, no geteuid, no first minute, no admin step', c_server_platform),
          ('window.py and `win.py window`: the commands', c_window_commands),
          ('cloud lines: shown in every view as their own kind (host and path in the notes, host only in the room), '
           'no query or key, read only from the window, undone by the put-back note', c_cloud_lines_shown),
          ('cloud lines read the same by win.py, mac.py and daemon.py; no password, query or control character', c_cloud_same_on_three_engines),
          ('no answer from the service is a pause first, an alarm after a minute and several asks (no_reach_is_not_an_alarm_at_once)',
           c_no_reach_is_not_an_alarm_at_once),
          ('the line to type fits Windows, macOS and Linux (no_reach_fix_fits_platform)', c_no_reach_fix_fits_platform),
          ('the room goes back to normal by itself when the service answers (no_reach_recovers)', c_no_reach_recovers),
          ('a service busy in a long step is never said to be down; the window says "one moment" (busy_service_is_not_down)',
           c_busy_service_is_not_down),
          ('a hung step stops being vouched for and the window does say it cannot reach the service (stuck_service_still_shows_down)',
           c_stuck_service_still_shows_down),
          ('the loop and the heartbeat write view.json at the same time; every read parses (view_json_never_torn)',
           c_view_json_never_torn),
          ('Windows removing our old copies by itself is told in plain words with the oldest kept time: notebook, room, status; controls: nothing removed says nothing, recording cut out says nothing (windows_clearing_copies_is_told, n11)',
           c_windows_clearing_copies_is_told),
          ('CONTROLS: each guard cut out makes its check fail', c_controls),
          ('tray: the four looks drawn from the SVGs into a PNG-in-ICO, pixel for pixel, 16 and 32', c_tray_icons),
          ('tray: double-click, menu, redraw on a new look, explorer restart, quit (fake API)', c_tray_messages),
          ('tray.py hands over to win_tray / mac_tray on those platforms', c_tray_dispatch),
          ('CONTROLS: a flipped picture and a dead menu make the tray checks fail', c_tray_controls)]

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
