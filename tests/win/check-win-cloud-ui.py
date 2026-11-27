#!/usr/bin/env python3
"""Checks for the Windows window putting cloud changes back itself, on the Pi, with fakes (nothing here touches Windows).

Real: skd/cloud.py's handle_call and peer_owner (cloud.WIN forced True), skd/win.py's Views (view.json, the ask folder,
_cloud_undo, the burst fold) and Cli._cloud_back, ui/words.py, ui/moments.py, ui/engine.py, ui/server.py, and ui/web/room.js's
own saidMore function (run by node).
Made up: the platform (the fakes of tests/win/check-win-ui.py), the owner lookup (a fake Platform.peer_owner), and cloud.undo
(a stand-in module that counts and fills the reply the way skd/cloud.py's undo does: cloud, cloud_partly, cloud_removed,
not_restored, steps).
NOT covered, only a real Windows run proves it: GetExtendedTcpTable / OpenProcess / OpenProcessToken / GetTokenInformation in
Platform._peer_sid (the table parsing, the byte order of ports, the right row for a real connection, a process that exits
between the lookup and the call), a real cloud.undo against a real service, the Edge window itself.
Each guard is run a second time cut out; that run must FAIL.
Run: python3 tests/win/check-win-cloud-ui.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
SCR = os.environ.get('SK_SCRATCH', os.path.join(os.environ.get('TMPDIR', '/tmp'), 'sk-wincloud'))
os.environ.setdefault('SK_SCRATCH', SCR)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, words, moments, engine, server, cw = ui.win, ui.words, ui.moments, ui.engine, ui.server, ui.cw
need, Service, via_engine, read_view, Patch = ui.need, ui.Service, ui.via_engine, ui.read_view, ui.Patch
SID_A, SID_B = ui.SID_A, ui.SID_B
OTHER = 'Another person on this computer made this change; it can be undone from their window.'


class SPatch:
    """Swap a class attribute for a moment, putting back the raw entry (a staticmethod stays one)."""

    def __init__(self, cls, name, value):
        self.cls, self.name, self.value = cls, name, value

    def __enter__(self):
        self.old = self.cls.__dict__[self.name]
        setattr(self.cls, self.name, self.value)

    def __exit__(self, *a):
        setattr(self.cls, self.name, self.old)


# ------------------------------------------------------------------------------------------ the stand-in cloud.undo
class FakeCloud(types.ModuleType):
    """What win.py's Cli._cloud_back imports as `cloud`. The `ref` of a line picks what its undo does."""

    def __init__(self):
        super().__init__('cloud')
        self.calls = []

    def undo(self, entry, rep):
        self.calls.append(entry['n'])
        rep.setdefault('steps', [])
        rep.setdefault('not_restored', [])
        what = entry.get('path') or 'a cloud call'
        ref = entry.get('ref')
        if ref == 'bucket':
            rep['steps'].append('Came back: bucket made again, empty')
            rep['not_restored'].append({'path': what, 'why': 'only in part. Not back: its objects'})
            rep['cloud_partly'] = rep.get('cloud_partly', 0) + 1
        elif ref == 'made':
            rep['steps'].append('Took away what the agent made')
            rep['cloud_removed'] = rep.get('cloud_removed', 0) + 1
        elif ref == 'broken':
            rep['not_restored'].append({'path': what, 'why': 'what was kept for it is gone'})
        else:
            rep['steps'].append('put back %s' % what)
            rep['cloud'] = rep.get('cloud', 0) + 1


def with_fake_cloud(fn):
    fake, old = FakeCloud(), sys.modules.get('cloud')
    sys.modules['cloud'] = fake
    try:
        return fn(fake)
    finally:
        if old is None:
            sys.modules.pop('cloud', None)
        else:
            sys.modules['cloud'] = old


# ------------------------------------------------------------------------------------------ 1. the owner on the line
def real_cloud(case):
    home = os.path.join(SCR, case)
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(os.path.join(home, 'kept'))
    sys.path.insert(0, os.path.join(ROOT, 'skd'))
    old = sys.modules.pop('cloud', None)
    try:
        c = load('cloud_real', os.path.join(ROOT, 'skd', 'cloud.py'))
    finally:
        if old is not None:
            sys.modules['cloud'] = old
    c.HOME = home
    return c


class LookupPlat(win.Platform):
    """The real Platform.peer_owner (its filtering and its fail-safe), with only the Windows ctypes lookup faked."""
    is_windows = True

    def __init__(self, fn):
        self._peer_sid = fn


def one_call(c, lookup, conn=(50123, 3128), win_on=True):
    """A POST that makes something, through handle_call, with the owner lookup faked; -> the diary line it emitted."""
    got = []
    c.WIN = win_on
    c.emit = lambda line: got.append(dict(line)) or 7
    c._win_mod = lambda: types.SimpleNamespace(Platform=lambda: LookupPlat(lookup))
    c.PEER.conn, c.PEER.sid = conn, None
    c.handle_call({'quiet': [], 'tunnel': []}, {}, 'https', 'api.example.com', 443, 'POST', '/items',
                  [['Host', 'api.example.com']], b'{}')
    need(len(got) == 1, 'the call made %d diary lines' % len(got))
    return got[0]


def raises(*a):
    raise OSError('no table')


def c_owner_on_the_line():
    c = real_cloud('owner')
    seen = []
    ln = one_call(c, lambda cp, sp: seen.append((cp, sp)) or SID_A)
    need(ln.get('owner') == SID_A and seen == [(50123, 3128)], 'owner not written: %s %s' % (ln, seen))
    need(ln['kind'] == 'cloud.call' and 'owner' not in json.dumps({k: v for k, v in ln.items() if k != 'owner'}),
         'the owner leaked into another field')
    for what, fn in (('the lookup raised', raises), ('no process found', lambda cp, sp: None),
                     ('an answer that is not a SID text', lambda cp, sp: 1234), ('an empty answer', lambda cp, sp: '')):
        ln = one_call(c, fn)
        need('owner' not in ln, '%s, and the line still has an owner: %s' % (what, ln))
    need('owner' not in one_call(c, lambda cp, sp: SID_A, conn=None), 'no connection known, and the line has an owner')
    need('owner' not in one_call(c, lambda cp, sp: SID_A, win_on=False), 'not Windows, and the line has an owner')
    # the lookup runs once for a connection that makes several calls
    n = []
    c.PEER.conn, c.PEER.sid = (1, 2), None
    c.WIN = True
    c._win_mod = lambda: types.SimpleNamespace(Platform=lambda: LookupPlat(lambda a, b: n.append(1) or SID_A))
    need(c.peer_owner() == SID_A and c.peer_owner() == SID_A and len(n) == 1, 'looked up %d times' % len(n))


def c_platform_lookup_fails_safe():
    """win.Platform.peer_owner: a service account, a bad answer or an exception is no owner; only a person's SID passes."""
    class P(win.Platform):
        is_windows = True
        ans = None

        @staticmethod
        def _peer_sid(cport, sport):
            a = P.ans
            if isinstance(a, Exception):
                raise a
            return a
    p = P()
    for ans, want in ((SID_A, SID_A), ('S-1-5-18', None), ('S-1-5-19', None), (None, None), (7, None), ('x', None),
                      (OSError('denied'), None), (ValueError('x'), None)):
        P.ans = ans
        need(p.peer_owner(1, 2) == want, 'answer %r gave %r, wanted %r' % (ans, p.peer_owner(1, 2), want))
    need(p.peer_owner('not a port', 2) is None, 'a bad port did not fail safe')

    class NotWin(win.Platform):
        is_windows = False
    need(NotWin().peer_owner(1, 2) is None, 'not Windows: an owner')


# ------------------------------------------------------------------------------------------ the window's world
def world(case, lines):
    """Anna and Ben; `lines`: (offset seconds, method, path, class, kept, owner or None, ref). -> (..., ns)."""
    plat, k, v, cli, pa, pb, folder = ui.mk(case)
    t = plat.now()
    ns = []
    for off, method, path, cls, kept, owner, ref in lines:
        rec = {'t': round(t + off, 3), 'op': 'adapter', 'kind': 'cloud.call', 'path': '%s https://%s' % (method, path),
               'what': '%s https://%s' % (method, path), 'ref': ref, 'destructive': cls == 'destructive', 'cls': cls,
               'kept': kept}
        if owner:
            rec['owner'] = owner
        ns.append(k.diary.append(rec))
    v.pump(force=True)
    return plat, k, v, cli, pa, pb, folder, ns


def groups(folder):
    return {g['id']: g for g in read_view(folder)['list']['groups']}


def ask_undo(v, folder, gid):
    """What the window does: ask the service through the folder, get the raw answer and the window's words."""
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v) as svc:
        r = via_engine(folder, lambda: app.undo(gid, raw=True))
    need(svc.err is None, 'service raised %r' % svc.err)
    return r


def c_own_line_is_put_back():
    def run(fake):
        plat, k, v, cli, pa, pb, folder, (n1, n2, n3) = world('own', [
            (0, 'DELETE', 'api.example.com/b/one', 'destructive', True, SID_A, 'one'),
            (100, 'DELETE', 'api.example.com/b/two', 'destructive', True, SID_B, 'two'),
            (200, 'DELETE', 'api.example.com/b/three', 'destructive', True, None, 'three')])
        gs = groups(folder)
        need(gs[n1]['cloud_who'] == 'mine' and 'cloud_admin' not in gs[n1], 'Anna\'s own line: %s' % gs[n1])
        need(groups(os.path.join(os.path.dirname(folder), SID_B))[n1]['cloud_who'] == 'other', 'Ben\'s view of Anna\'s line')
        need(gs[n2]['cloud_who'] == 'other' and gs[n3]['cloud_who'] == 'unknown' and gs[n3].get('cloud_admin') is True,
             'other / unknown: %s %s' % (gs[n2], gs[n3]))
        blob = json.dumps(read_view(folder))
        need(SID_A not in blob and SID_B not in blob, 'a SID reached the view')
        # the words: Undo on her own line; none on the others, and no administrator unless one is truly needed
        ln = words.line(gs[n1], plat.now())
        need(ln['undo']['can'] is True and ln['undo']['request'] == {'cmd': 'undo', 'id': n1}, 'own: %s' % ln['undo'])
        lo = words.line(gs[n2], plat.now())
        need(lo['undo']['can'] is False and lo['undo']['why']['text'] == OTHER and 'administrator' not in json.dumps(lo),
             'other: %s' % lo)
        lu = words.line(gs[n3], plat.now())
        need(lu['undo']['can'] is False and lu['undo']['typed'] == 'sk undo %d' % n3 and
             lu['undo']['why']['text'].count('administrator') == 2 and 'No one is on record' in lu['undo']['why']['text'],
             'unknown: %s' % lu['undo'])
        # her tap on her own line
        r = ask_undo(v, folder, n1)
        need(r['raw']['ok'] is True and r['raw'].get('cloud') == 1 and fake.calls == [n1], 'reply %s calls %s' % (r['raw'], fake.calls))
        need(r['head']['text'] == 'Put back 1 cloud change.' or r['head']['text'].startswith('Put back 1 cloud change in '),
             'said: %s' % r['head'])
        need(r['outcome'] in ('all_back', 'back_with_notes') and not r['left_out'], 'outcome %s' % r['outcome'])
        notes = [x for x in k.diary.read() if x.get('op') == 'note' and x.get('undid_cloud') == n1]
        need(len(notes) == 1, 'no undid_cloud note for her line: %s' % notes)
        need(groups(folder)[n1]['undone'] is True, 'the view does not say it is put back')
        # again: nothing is put back twice
        r2 = ask_undo(v, folder, n1)
        need(fake.calls == [n1] and r2['raw'].get('nothing'), 'a second undo ran cloud.undo again: %s %s' % (fake.calls, r2['raw']))
        # Ben's line, asked by Anna: refused in his words, nothing run
        r = ask_undo(v, folder, n2)
        need(r['raw']['ok'] is False and r['raw']['say'] == OTHER and r['head']['text'] == OTHER and fake.calls == [n1], 'other: %s' % r['raw'])
        # the line with no owner: refused, the administrator's command named
        r = ask_undo(v, folder, n3)
        need(r['raw']['ok'] is False and 'sk undo %d' % n3 in r['raw']['say'] and 'administrator' in r['raw']['say']
             and fake.calls == [n1], 'owner-less: %s' % r['raw'])
        need(not [x for x in k.diary.read() if x.get('op') == 'note' and x.get('undid_cloud') in (n2, n3)], 'a note was written')
        # Ben, from his own window, may put back his own
        folder_b = os.path.join(os.path.dirname(folder), SID_B)
        r = ask_undo(v, folder_b, n2)
        need(r['raw']['ok'] is True and fake.calls == [n1, n2], 'Ben\'s own line: %s calls %s' % (r['raw'], fake.calls))
    with_fake_cloud(run)


def c_flag_off_is_the_admin_command():
    def run(fake):
        plat, k, v, cli, pa, pb, folder, (n1,) = world('flagoff', [(0, 'DELETE', 'api.example.com/b/one', 'destructive', True, SID_A, 'one')])
        with Patch(win, 'WINDOW_UNDO', False):
            r = v.undo(folder_of(v, SID_A), n1)
        need(r['ok'] is False and 'sk undo %d' % n1 in r['say'] and fake.calls == [], 'reply %s' % r)
    with_fake_cloud(run)


def folder_of(v, sid):
    return v.users[sid]


# ------------------------------------------------------------------------------------------ 2. a burst is one line
def c_burst_is_one_line_one_undo():
    def run(fake):
        # Anna's agent: three objects deleted, then the bucket (newest), one second apart. Ben's call lands in between
        # (it does not break her burst); a call with no owner too (never folded). Her later call is a line of its own.
        plat, k, v, cli, pa, pb, folder, ns = world('burst', [
            (0, 'DELETE', 'play.example.com/bkt/a', 'destructive', True, SID_A, 'a'),
            (1, 'DELETE', 'play.example.com/bkt/b', 'destructive', True, SID_A, 'b'),
            (1.5, 'DELETE', 'api.example.com/x/y', 'destructive', True, SID_B, 'ben'),
            (2, 'DELETE', 'play.example.com/bkt/c', 'destructive', True, SID_A, 'c'),
            (2.5, 'DELETE', 'api.example.com/x/z', 'destructive', True, None, 'noowner'),
            (3, 'DELETE', 'play.example.com/bkt', 'destructive', True, SID_A, 'bucket'),
            (130, 'POST', 'play.example.com/bkt2', 'create', True, SID_A, 'made')])      # CLOUD_GAP is 60 s since the real run (130 s: a later run)
        a, b, ben, c, noo, bkt, made = ns
        gs = groups(folder)
        burst = gs[a]
        need(burst['n'] == 4 and len(burst['cloud']) == 4 and burst['cloud_who'] == 'mine' and burst['destructive'], 'burst: %s' % burst)
        need({b, c, bkt}.isdisjoint(gs), 'the burst is not ONE line: ids %s' % sorted(gs))
        need(ben in gs and gs[ben]['cloud_who'] == 'other' and gs[ben]['n'] == 1, 'Ben\'s call')
        need(noo in gs and gs[noo]['cloud_who'] == 'unknown' and gs[noo]['n'] == 1, 'the owner-less call was folded')
        need(made in gs and gs[made]['n'] == 1, 'a later call joined the burst')
        ln = words.line(burst, plat.now())
        need(ln['undo']['can'] is True and ln['undo']['request'] == {'cmd': 'undo', 'id': a} and ln['kind'] == 'cloud'
             and ln['sentence']['text'].startswith('An agent deleted 4 things on play.example.com'), 'line: %s' % ln)
        # the room: still one cloud moment, nothing to tap
        room = moments.model(read_view(folder)['list'], plat.now() + 5)
        need(all(m['open'] == [] for m in room['moments'] if m['kind'] == 'cloud'), 'the room offers a tap on a cloud moment')
        # one Undo puts back all four, newest first; the bucket is only in part and is said so
        r = ask_undo(v, folder, a)
        need(fake.calls == [bkt, c, b, a], 'order %s' % fake.calls)
        raw = r['raw']
        need(raw['cloud'] == 3 and raw['cloud_partly'] == 1 and raw['ok'] is False and len(raw['not_restored']) == 1, 'raw %s' % raw)
        need(r['head']['text'].startswith('Put back 3 cloud changes and only part of 1 cloud change'), 'head: %s' % r['head'])
        need(r['outcome'] == 'partly' and len(r['left_out']) == 1 and 'bkt' in r['left_out'][0]['path'], 'left out: %s' % r['left_out'])
        need('cloud:' not in json.dumps(r['also_said']), 'a cloud count is shown as a stray key: %s' % r['also_said'])
        # the three that came back are noted; the bucket is not (it can be tried again), so the line is not "undone" yet
        done = {x['undid_cloud'] for x in k.diary.read() if x.get('op') == 'note'}
        need(done == {a, b, c}, 'notes %s' % done)
        need(groups(folder)[a]['undone'] is False, 'the burst says undone with the bucket only in part')
        r = ask_undo(v, folder, a)
        need(fake.calls == [bkt, c, b, a, bkt], 'the second Undo ran %s' % fake.calls[4:])
        # a call of Ben's mixed in by hand cannot ride on her Undo: ownership is read from EVERY line of the burst
        # (control: cut the owner check and it must go through)
        r = ask_undo(v, folder, ben)
        need(r['raw']['say'] == OTHER and ben not in fake.calls, 'Ben\'s call: %s' % r['raw'])
        # the created thing: taken away, said in its own words
        r = ask_undo(v, folder, made)
        need(r['raw'].get('cloud_removed') == 1 and 'took away 1 thing the agent made' in r['head']['text'].lower(), 'made: %s %s' % (r['raw'], r['head']))
    with_fake_cloud(run)


def c_burst_with_a_line_nobody_owns_is_refused():
    """The control for the owner check: lines of one burst that are not all hers (cannot happen from the fold, so the
    check is made on a hand-built group) are refused whole."""
    def run(fake):
        plat, k, v, cli, pa, pb, folder, ns = world('mixed', [
            (0, 'DELETE', 'api.example.com/a', 'destructive', True, SID_A, 'a'),
            (1, 'DELETE', 'api.example.com/b', 'destructive', True, SID_A, 'b')])
        with SPatch(win.Views, 'cloud_runs', staticmethod(lambda cl: [sorted(cl, key=lambda x: x['n'])])):
            lines = [x for x in k.diary.read() if x.get('op') != 'note']
            lines[1] = dict(lines[1], owner=SID_B)
            r = v._cloud_undo(pa, lines, lines[0])
        need(r['ok'] is False and r['say'] == OTHER and fake.calls == [], 'mixed burst: %s' % r)
    with_fake_cloud(run)


def c_go_back_words_for_cloud_lines():
    def run(fake):
        plat, k, v, cli, pa, pb, folder, (n1, n2, n3) = world('goback', [
            (0, 'DELETE', 'api.example.com/b/one', 'destructive', True, SID_A, 'one'),
            (100, 'DELETE', 'api.example.com/b/two', 'destructive', True, SID_B, 'two'),
            (200, 'DELETE', 'api.example.com/b/three', 'destructive', True, None, 'three')])
        r = v.back_ask(pa, {'t': plat.now() - 3600})
        why = {x['path']: x['why'] for x in r['not_restored']}
        need(len(why) == 3, 'go-back leaves: %s' % why)
        vals = sorted(why.values(), key=lambda w: ('administrator' in w, 'Another' in w, w))
        need(sum('administrator' in w for w in vals) == 1 and sum('Another person' in w for w in vals) == 1
             and sum('its own Undo' in w for w in vals) == 1, 'go-back words: %s' % vals)
        need(fake.calls == [], 'the go-back ran cloud.undo')
    with_fake_cloud(run)


# ------------------------------------------------------------------------------------------ 3. "They are back."
SAID_MORE = None


def said_more_js(rep):
    """ui/web/room.js's own saidMore(), run by node on the window's words for a reply. None when node is missing."""
    src = open(os.path.join(ROOT, 'ui', 'web', 'room.js'), encoding='utf-8').read()
    i = src.index('function saidMore(rep) {')
    j = src.index('\n  }\n', i) + 4
    prog = src[i:j] + '\nprocess.stdout.write(JSON.stringify(saidMore(JSON.parse(process.argv[1]))));'
    try:
        out = subprocess.run(['node', '-e', prog, json.dumps(rep)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    need(out.returncode == 0, 'node: %s' % out.stderr[:300])
    return json.loads(out.stdout)


def c_they_are_back_alone():
    """After a clean Windows undo the room has nothing more to say; with a real left-out it does."""
    plat, k, v, cli, pa, pb, folder, fa, fb = ui.seeded('theyareback')
    na = [x for x in k.diary.read() if x['path'] == fa][0]['n']
    r = ask_undo(v, folder, na)
    need(r['raw']['ok'] is True and r['raw']['restored'] == 1, 'the undo: %s' % r['raw'])
    need(isinstance(r['raw'].get('before'), int) and not r['raw']['steps'], 'the take-back is a bookmark, not a step: %s' % r['raw'])
    need(r['before']['request']['mark'] == r['raw']['before'], 'no Take it back in the words: %s' % r.get('before'))
    need(r['steps'] == [] and r['left_out'] == [] and r['also_said'] == [] and not r.get('say'), 'something more is said: %s' % r)
    js = said_more_js(r)
    if js is None:
        print('  (node is not here: the room.js function was not run)')
    else:
        need(js is False, 'the room says "There is more I can\'t show yet." over a clean undo: %s' % r)
    # something really not shown: a step the engine wants told, a file not put back
    if js is not None:
        need(said_more_js(dict(r, steps=[{'text': 'x', 'from': []}])) is True, 'a step does not count as more')
        need(said_more_js(dict(r, left_out=[{'path': 'p', 'why': 'w'}])) is True, 'a left-out file does not count as more')
        need(said_more_js(dict(r, also_said=[{'text': 'x', 'from': []}])) is True, 'an unknown key does not count as more')


def c_they_are_back_alone_for_a_burst_of_files():
    plat, k, v, cli, pa, pb, folder = ui.mk('theyareback2')
    fs = [os.path.join(pa, 'p%d.txt' % i) for i in range(6)]
    for i, f in enumerate(fs):
        cw.wr(f, b'v%d' % i)
    k.scan()
    for f in fs:
        os.remove(f)
    ui.ev(plat, k, *[(win.REMOVED, f) for f in fs])
    v.pump(force=True)
    gid = [g for g in read_view(folder)['list']['groups'] if 'delete' in g['counts']][0]['id']
    r = ask_undo(v, folder, gid)
    need(r['raw']['restored'] == 6 and r['steps'] == [] and said_more_js(r) in (False, None), 'burst reply: %s' % r)


def c_the_cat_words_in_room_js():
    """room.js: the second sentence is only added when saidMore says so (the source, so a rewrite shows up here)."""
    src = open(os.path.join(ROOT, 'ui', 'web', 'room.js'), encoding='utf-8').read()
    need('anyMore ? "There is more I can\'t show yet." : ""' in src and 'saidMore(r)' in src and '[[text, more], [text]' in src,
         'room.js does not say the second sentence only when saidMore')


# ------------------------------------------------------------------------------------------ n3: the bucket and every object came back
def _bucket_burst(case, extra_seen=()):
    """The real run's shape (16 Nov, finding 34): an agent deleted obj1..obj3 and then the bucket, one burst, one line. The REAL
    skd/cloud.py (not_covered, undo, restore) writes and reads the kept records; only its network call (own_request) is a stand-in
    service holding objects in a dict (a bucket PUT with a listing body is refused, an empty PUT makes it: "made again empty").
    -> (plat, v, folder, id of the burst's line, the service's contents)."""
    c = real_cloud(case + '-cloudhome')           # not the world's own folder: ui.mk() clears that one
    host, bkt = 'play.example.com', '/bkt'
    objs = {bkt + '/obj%d.txt' % i: b'bytes of obj%d' % i for i in (1, 2, 3)}
    seen = set(objs) | set(extra_seen)
    c._SEEN.clear()
    c._SEEN[host] = set(seen)
    have = {'bucket': False, 'objs': {}}

    def stub(cc, call, step, ctx, sw, meta=None):
        path, m = c.render(step['path'], ctx), step['method']
        if path == bkt:
            if m == 'PUT' and step.get('body'):
                return 400, {}, b''                    # the listing cannot be written back
            if m == 'PUT':
                have['bucket'] = True
                return 200, {}, b''
            return (200, {}, b'<ListBucketResult/>') if have['bucket'] else (404, {}, b'')
        if path in objs and have['bucket']:
            if m == 'PUT':
                have['objs'][path] = ctx.get('kept.body')
                return 200, {}, b''
            if m == 'GET' and path in have['objs']:
                return 200, {}, have['objs'][path]
        return 404, {}, b''
    c.own_request = stub
    os.makedirs(c.P('kept'), exist_ok=True)

    def keep(rid, path, body, extra=None):
        call = {'method': 'DELETE', 'scheme': 'https', 'host': host, 'path': path, 'query': '', 'body_b64': ''}
        rec = c.generic('DELETE', path, '', 'k' + rid)
        kept = {'present': True, 'status': 200, 'size': len(body)}
        kept.update(extra or {})
        with open(c.P('kept', rid + '.body'), 'wb') as f:
            f.write(body)
        if path == bkt:
            c.not_covered(call, rec, kept)                  # the real words and the real list of what it may have held
        with open(c.P('kept', rid + '.json'), 'w') as f:
            json.dump({'id': rid, 'class': 'destructive', 'call': call, 'recipe': rec, 'kept': kept}, f)
    for i in (1, 2, 3):
        keep('o%d' % i, bkt + '/obj%d.txt' % i, objs[bkt + '/obj%d.txt' % i])
    keep('bk', bkt, b'<ListBucketResult/>', {'listing': True})
    plat, k, v, cli, pa, pb, folder, ns = world(case, [
        (0, 'DELETE', host + bkt + '/obj1.txt', 'destructive', True, SID_A, 'o1'),
        (1, 'DELETE', host + bkt + '/obj2.txt', 'destructive', True, SID_A, 'o2'),
        (2, 'DELETE', host + bkt + '/obj3.txt', 'destructive', True, SID_A, 'o3'),
        (3, 'DELETE', host + bkt, 'destructive', True, SID_A, 'bk')])
    return plat, v, folder, ns[0], have, c


def c_cloud_all_back_says_back():
    """THE CLOUD UNDO SAID "ONLY IN PART" OVER A WHOLE BUCKET (finding 34): the notebook's Undo on the one line (3 objects and the bucket)
    answered ok:false and "DELETE bucket: only in part. Not back: things under it were read before (obj1..obj3), and no read before the
    delete named what it holds", while the bucket and all 3 objects were back with the same bytes (23 of 23 hashes). The only gap the
    bucket carried was "the things read under it before may have gone with it", and those three WERE deleted in the same burst and
    WERE put back, so nothing is missing: ok:true, all four counted as put back, the room says just "They are back.".
    KEPT: when something under the bucket was NOT put back (a fourth object read earlier, not deleted in this burst), the line stays
    "only in part" and ok:false. CONTROL: with the settling cut out the same burst is "only in part" again."""
    def run(case, extra=(), expect_whole=True):
        plat, v, folder, gid, have, c = _bucket_burst(case, extra)
        old = sys.modules.get('cloud')
        sys.modules['cloud'] = c
        try:
            r = ask_undo(v, folder, gid)
        finally:
            if old is None:
                sys.modules.pop('cloud', None)
            else:
                sys.modules['cloud'] = old
        raw = r['raw']
        need(have['bucket'] and len(have['objs']) == 3, 'control: the stand-in service does not hold the bucket and 3 objects: %s' % have)
        if expect_whole:
            need(raw['ok'] is True and raw['not_restored'] == [] and raw.get('cloud') == 4 and not raw.get('cloud_partly'),
                 'the whole bucket came back and the answer says %s' % {k_: raw.get(k_) for k_ in ('ok', 'not_restored', 'cloud', 'cloud_partly')})
            need(r['outcome'] == 'all_back' and r['left_out'] == [] and 'only' not in json.dumps(r['head']).lower(), 'the words: %s' % r['head'])
            need(said_more_js(r) in (False, None), 'the room adds "There is more I can\'t show yet." over a whole bucket: %s' % r)
            need(groups(folder)[gid]['undone'] is True, 'the line is not marked undone after everything came back')
        else:
            need(raw['ok'] is False and raw.get('cloud_partly') == 1 and len(raw['not_restored']) == 1 and 'only in part' in raw['not_restored'][0]['why'],
                 'something really under the bucket is not back, and the answer says %s' % {k_: raw.get(k_) for k_ in ('ok', 'not_restored', 'cloud_partly')})
            need(r['outcome'] == 'partly', 'the words: %s' % r['outcome'])
    run('n3-whole')
    run('n3-missing', extra=('/bkt/obj9.txt',), expect_whole=False)             # read earlier, not deleted in this burst, so not put back
    # the control: the settling cut out gives the answer of the real run
    real_load = globals()['real_cloud']

    def cut(case):
        m = real_load(case)
        m.settle = lambda rep: []
        return m
    globals()['real_cloud'] = cut
    try:
        run('n3-ctl')
    except AssertionError:
        pass
    else:
        raise AssertionError('CONTROL did not fail: with the settling cut out the whole bucket is still said to be whole')
    finally:
        globals()['real_cloud'] = real_load


# ------------------------------------------------------------------------------------------ controls
def c_controls():
    ui.must_fail(c_own_line_is_put_back, [SPatch(win.Views, 'cloud_owner', staticmethod(lambda ln: None))],
                 'owner never read: her own line is still put back')
    ui.must_fail(c_own_line_is_put_back, [SPatch(win.Views, 'cloud_owner', staticmethod(lambda ln: SID_A))],
                 'every line is hers: Ben\'s line is still refused')
    ui.must_fail(c_burst_is_one_line_one_undo, [Patch(win, 'CLOUD_GAP', 0.0)], 'no folding: the burst is still one line')
    ui.must_fail(c_burst_is_one_line_one_undo,
                 [SPatch(win.Views, 'cloud_runs', staticmethod(lambda cl: [[x] for x in sorted(cl, key=lambda x: x['n'])]))],
                 'every call its own line: the burst is still one line')
    ui.must_fail(c_burst_with_a_line_nobody_owns_is_refused,
                 [SPatch(win.Views, 'cloud_owner', staticmethod(lambda ln: SID_A))], 'owner check cut out, the mixed burst still refused')
    ui.must_fail(c_owner_on_the_line, [SPatch(win.Platform, 'peer_owner', lambda self, a, b: None)], 'lookup cut out, an owner is still on the line')
    ui.must_fail(c_platform_lookup_fails_safe, [SPatch(win.Platform, 'SERVICE_SIDS', ())], 'service SIDs let through')
    ui.must_fail(c_they_are_back_alone, [SPatch(win.Views, '_put_back', staticmethod(_old_put_back))],
                 'the take-back as a step: the room still says there is more')


def _old_put_back(cli, targets, allev, extra=(), new=''):
    r = ORIG_PUT_BACK(cli, targets, allev, extra)
    if isinstance(r.get('before'), int):
        r['steps'] = list(r['steps']) + ['To take this back, press Take it back in the window, or run: sk back m%d' % r.pop('before')]
    return r


ORIG_PUT_BACK = win.Views._put_back

CHECKS = [
    ('cloud.py writes the caller\'s SID as `owner` when the lookup works, and no field when it raises, finds nothing or is not Windows',
     c_owner_on_the_line),
    ('win.Platform.peer_owner: only a person\'s SID passes; services, odd answers and errors are no owner', c_platform_lookup_fails_safe),
    ('window: own cloud line put back (cloud.undo called, undid_cloud note, view says so); other person\'s refused in their words; '
     'owner-less read-only with the administrator command; no SID in the view', c_own_line_is_put_back),
    ('window: WINDOW_UNDO off answers with the administrator command for a cloud line', c_flag_off_is_the_admin_command),
    ('a burst of one owner\'s cloud calls is ONE line with ONE Undo, newest first, honest about the part-back bucket; '
     'other people\'s and owner-less calls stay apart', c_burst_is_one_line_one_undo),
    ('a burst with a line that is not hers is refused whole', c_burst_with_a_line_nobody_owns_is_refused),
    ('window go-back leaves cloud lines with the right words for own, other and owner-less', c_go_back_words_for_cloud_lines),
    ('"They are back." alone after a clean Windows undo (room.js saidMore run by node); the second sentence only for something '
     'really not shown', c_they_are_back_alone),
    ('"They are back." alone after a burst of files too', c_they_are_back_alone_for_a_burst_of_files),
    ('room.js adds the second sentence only when saidMore says so', c_the_cat_words_in_room_js),
    ('n3 cloud_all_back_says_back: one Undo on a burst (3 objects and the bucket, the real cloud.py with a stand-in service) says ok and "They are back." when every object under the bucket came back; "only in part" stays when one is really missing; control: settling cut out gives ok:false',
     c_cloud_all_back_says_back),
    ('CONTROLS: each guard cut out makes its check fail', c_controls)]

if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            import traceback
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e))
            traceback.print_exc()
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
