#!/usr/bin/env python3
"""n20 (examiner finding 9, 16 Nov): a cloud line mixed an agent's creates with its deletes ("An agent changed 12 things on
play.min.io.") and its one Undo also took away what the agent made. Now what the agent deleted or overwrote and what it made are
separate lines, each with its own Undo, in the notebook (Views.cloud_runs) and in the room (moments.model).
Real: skd/win.py Views, ui/words.py, ui/moments.py. Made up: the fakes of check-win-cloud-ui.py. NOT covered: a real Windows run.
Run 11 (16 Nov, sandbox/winrec/run-11): on S3 a new object is a PUT, and every PUT was classed destructive, so 3 deletes and 3 new
objects were ONE line whose Undo removed the new ones. c_s3_put_new_is_made drives the REAL skd/cloud.py handle_call (its read
before the call, take_copy), note_made and undo/restore/remove_made; only fetch (the network) is a stand-in S3 that answers 404 for a
key it does not hold. The diary lines are the ones handle_call emitted. NOT covered: SigV4 signing (the calls carry no key), a real
S3 (a GET of a missing key may be answered 403, not 404, without ListBucket: that PUT stays on the deleted-or-overwrote line).
Run: python3 tests/win/check-win-cloud-split.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location('check_win_cloud_ui', os.path.join(HERE, 'check-win-cloud-ui.py'))
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)
win, words, moments, need, SID_A = cu.win, cu.words, cu.moments, cu.need, cu.SID_A
OLD_COMMIT = '02f1274'
OLD_ROOM_COMMIT = '54ef5db'        # ui/moments.py before the room showed each cloud line as it is (n20, run 12)
OLD_CLOUD_COMMIT = '0333a68'      # skd/cloud.py before the PUT-made-new fix (n20, run 11)

SPEC = [(0, 'POST', 'play.example.com/bkt', 'create', True, SID_A, 'bucket')] + \
       [(1 + i, 'PUT', 'play.example.com/bkt/o%d' % i, 'create', True, SID_A, 'o%d' % i) for i in range(8)] + \
       [(10 + i, 'DELETE', 'play.example.com/bkt/d%d' % i, 'destructive', True, SID_A, 'd%d' % i) for i in range(4)]


def lines_for(spec_only_ids=None):
    box = {}

    def run(fake):
        plat, k, v, cli, pa, pb, folder, ns = cu.world('split', SPEC)
        gs = cu.groups(folder)
        box['gs'] = gs
        box['ns'] = ns
        box['plat'] = plat
        box['room'] = moments.model(cu.read_view(folder)['list'], plat.now() + 100)
        box['texts'] = {gid: words.line(g, plat.now()) for gid, g in gs.items()}
    cu.with_fake_cloud(run)
    return box


def c_cloud_creates_and_deletes_are_separate_lines():
    b = lines_for()
    gs, ns = b['gs'], b['ns']
    made_ids, del_ids = ns[:9], ns[9:]
    need(len(gs) == 2, 'expected 2 notebook lines, got %d: %s' % (len(gs), sorted(gs)))
    mk, dl = gs[min(made_ids)], gs[min(del_ids)]
    need(mk['n'] == 9 and dl['n'] == 4, 'sizes %s %s' % (mk['n'], dl['n']))
    tm, td = b['texts'][min(made_ids)], b['texts'][min(del_ids)]
    need(tm['sentence']['text'] == 'An agent made 9 new things on play.example.com.', tm['sentence']['text'])
    need(td['sentence']['text'] == 'An agent deleted 4 things on play.example.com.', td['sentence']['text'])
    need(tm['undo']['can'] and td['undo']['can'] and tm['undo']['request']['id'] != td['undo']['request']['id'], 'each needs its own Undo')
    need('changed' not in tm['sentence']['text'] + td['sentence']['text'], 'old word "changed" still shown')
    cm = [m for m in b['room']['moments'] if m['kind'] == 'cloud']
    texts = sorted(m['line']['text'] for m in cm)
    need(len(cm) == 2 and not any('changed' in t for t in texts), 'room lines: %s' % texts)
    # an Undo of the deletes does not touch what was made
    print('      new lines: %r / %r' % (tm['sentence']['text'], td['sentence']['text']))


def old_runs():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/win.py: %s' % t.stderr[:200])
    d = tempfile.mkdtemp(prefix='sk-oldwin-')
    p = os.path.join(d, 'win_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m.Views.__dict__['cloud_runs']


def c_control_old_fold_makes_one_mixed_line():
    old = old_runs()
    with cu.SPatch(win.Views, 'cloud_runs', old):
        b = lines_for()
    need(len(b['gs']) == 1, 'CONTROL: the old fold made %d lines, so this check could not tell the fix apart' % len(b['gs']))
    g = next(iter(b['gs'].values()))
    t = b['texts'][g['id']]['sentence']['text']
    print('      old fold: one line, %r (n=%d)' % (t, g['n']))
    need(g['n'] == 13 and 'changed 13 things' in t, 'CONTROL: old line was %r' % t)


# ------------------------------------------------------------------------------------------ run 11: S3 PUTs that make new objects
S3_HOST = 'play.min.io'
S3_RUN = [('DELETE', '/bkt/obj1'), ('DELETE', '/bkt/obj2'), ('DELETE', '/bkt/obj3'),
          ('PUT', '/bkt/new1'), ('PUT', '/bkt/new2'), ('PUT', '/bkt/new3'), ('PUT', '/bkt/old4')]


def s3_world(case, c):
    """A stand-in S3 under the REAL cloud.py: only fetch (the network) is faked. -> the object store (path -> bytes)."""
    store = {'/bkt/obj%d' % i: b'bytes of obj%d' % i for i in (1, 2, 3)}
    store['/bkt/old4'] = b'old bytes of old4'

    def fetch(cc, scheme, host, port, method, path_qs, headers, body=None, cap=None):
        need(host == S3_HOST, 'a read went to %s' % host)
        path = path_qs.split('?')[0]
        if method in ('GET', 'HEAD'):
            if path in store:
                return 200, [('Content-Type', 'application/octet-stream'), ('ETag', '"e"')], store[path] if method == 'GET' else b''
            return 404, [('Content-Type', 'application/xml')], b'<Error><Code>NoSuchKey</Code></Error>'
        if method == 'PUT':
            store[path] = body if isinstance(body, bytes) else (body or b'')
            return 200, [], b''
        if method == 'DELETE':
            store.pop(path, None)
            return 204, [], b''
        return 400, [], b''
    c.fetch = fetch
    c._SEEN.clear()
    return store, fetch


def s3_run(c, store, fetch):
    """The agent's calls, each the way the proxy handles it: handle_call (the read before), the call itself, note_made.
    -> the diary lines handle_call emitted."""
    got = []
    c.WIN = True
    c.emit = lambda line: got.append(dict(line)) or len(got)
    c._win_mod = lambda: cu.types.SimpleNamespace(Platform=lambda: cu.LookupPlat(lambda cp, sp: SID_A))
    c.PEER.conn, c.PEER.sid = (50123, 3128), None
    for method, path in S3_RUN:
        body = b'new bytes of ' + path.encode() if method == 'PUT' else b''
        _, out_path, out_body, rid, cls = c.handle_call({'quiet': [], 'tunnel': [], 'keep_max_mb': 64}, {}, 'https', S3_HOST,
                                                        443, method, path, [['Host', S3_HOST]], body)
        st, hd, rb = fetch(None, 'https', S3_HOST, 443, method, out_path, [], out_body)
        if cls == 'create' and rid:
            c.note_made(rid, st, hd, rb)
    need(len(got) == len(S3_RUN), 'the calls made %d diary lines' % len(got))
    return got


def s3_lines(case, c):
    store, fetch = s3_world(case, c)
    got = s3_run(c, store, fetch)
    box = {'store': store, 'got': got}

    def run(fake):
        plat, k, v, cli, pa, pb, folder = cu.ui.mk(case)
        t0 = plat.now()
        ns = [k.diary.append(dict(ln, op='adapter', t=round(t0 + i, 3))) for i, ln in enumerate(got)]
        v.pump(force=True)
        gs = cu.groups(folder)
        box.update(plat=plat, v=v, folder=folder, ns=ns, gs=gs,
                   texts={gid: words.line(g, plat.now()) for gid, g in gs.items()},
                   room=moments.model(cu.read_view(folder)['list'], plat.now() + 100))
    cu.with_fake_cloud(run)
    return box


def c_s3_put_new_is_made():
    c = cu.real_cloud('s3put-cloudhome')
    b = s3_lines('s3put', c)
    got, gs, ns, store = b['got'], b['gs'], b['ns'], b['store']
    print('      lines from handle_call: %s' % ', '.join('%s %s' % (ln['path'].split('/')[-1], ln['cls']) for ln in got))
    need([ln['cls'] for ln in got] == ['destructive'] * 3 + ['create'] * 3 + ['destructive'],
         'classes: %s' % [ln['cls'] for ln in got])
    need(len(gs) == 2, 'expected 2 notebook lines, got %d' % len(gs))
    dl, mk = gs[ns[0]], gs[ns[3]]
    td, tm = b['texts'][ns[0]]['sentence']['text'], b['texts'][ns[3]]['sentence']['text']
    print('      new lines: %r / %r' % (td, tm))
    need(dl['n'] == 4 and td == 'An agent deleted or overwrote 4 things on %s.' % S3_HOST, td)
    need(mk['n'] == 3 and tm == 'An agent made 3 new things on %s.' % S3_HOST, tm)
    room = sorted(m['line']['text'] for m in b['room']['moments'] if m['kind'] == 'cloud')
    need(len(room) == 2, 'room lines: %s' % room)
    # Undo of the deleted-or-overwrote line, through the window and the REAL cloud.undo: the 3 deleted and the overwritten
    # object come back as they were, the 3 new ones stay
    old_mod = sys.modules.get('cloud')
    sys.modules['cloud'] = c
    try:
        r = cu.ask_undo(b['v'], b['folder'], ns[0])
    finally:
        if old_mod is None:
            sys.modules.pop('cloud', None)
        else:
            sys.modules['cloud'] = old_mod
    need(r['raw'].get('ok') is True and not r['raw'].get('cloud_removed'), 'undo reply: %s' % r['raw'])
    for i in (1, 2, 3):
        need(store.get('/bkt/obj%d' % i) == b'bytes of obj%d' % i, 'obj%d not back: %r' % (i, store.get('/bkt/obj%d' % i)))
    need(store.get('/bkt/old4') == b'old bytes of old4', 'old4 not put back: %r' % store.get('/bkt/old4'))
    for i in (1, 2, 3):
        need(store.get('/bkt/new%d' % i) == b'new bytes of /bkt/new%d' % i, 'new%d was touched' % i)
    # and the made line's own Undo removes exactly the 3 new objects (remove_made, by DELETE of the same address)
    rep = {}
    for n, ln in zip(ns[3:6], got[3:6]):
        c.undo(dict(ln, n=n), rep)
    need(rep.get('cloud_removed') == 3 and not rep.get('not_restored'), 'made undo: %s' % rep)
    need(not any(('/bkt/new%d' % i) in store for i in (1, 2, 3)) and '/bkt/obj1' in store, 'store after: %s' % sorted(store))


def old_cloud():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/cloud.py' % OLD_CLOUD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old skd/cloud.py: %s' % t.stderr[:200])
    c = cu.real_cloud('s3put-old-cloudhome')
    sys.path.insert(0, os.path.join(ROOT, 'skd'))
    p = os.path.join(tempfile.mkdtemp(prefix='sk-oldcloud-'), 'cloud_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('cloud_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    m.HOME = c.HOME
    need(not hasattr(m, 'put_made_new'), 'CONTROL: the old cloud.py already has the fix')
    return m


def c_control_old_cloud_classes_s3_puts_destructive():
    m = old_cloud()
    b = s3_lines('s3put-old', m)
    need(len(b['gs']) == 1, 'CONTROL: the old cloud.py made %d lines, so this check could not tell the fix apart' % len(b['gs']))
    g = next(iter(b['gs'].values()))
    t = b['texts'][g['id']]['sentence']['text']
    print('      old cloud.py: one line, %r (n=%d); classes %s' % (t, g['n'], sorted(set(ln['cls'] for ln in b['got']))))
    need(g['n'] == 7 and t == 'An agent deleted or overwrote 7 things on %s.' % S3_HOST, 'CONTROL: old line was %r' % t)


# ------------------------------------------------------------------------------------------ run 12: the room shows the notebook's lines
# Two runs of one agent on one host, a few minutes apart: 6 new things, then 4 deleted/overwritten + 3 new things two minutes later.
TWO_RUNS = [(0, 'POST', 'play.min.io/bkt', 'create', True, SID_A, 'bucket')] + \
           [(1 + i, 'PUT', 'play.min.io/bkt/s%d' % i, 'create', True, SID_A, 's%d' % i) for i in range(5)] + \
           [(125 + i, 'DELETE', 'play.min.io/bkt/d%d' % i, 'destructive', True, SID_A, 'd%d' % i) for i in range(3)] + \
           [(128, 'PUT', 'play.min.io/bkt/s0', 'destructive', True, SID_A, 'ow')] + \
           [(129 + i, 'PUT', 'play.min.io/bkt/n%d' % i, 'create', True, SID_A, 'n%d' % i) for i in range(3)]


def two_runs(moments_mod):
    box = {}

    def run(fake):
        plat, k, v, cli, pa, pb, folder, ns = cu.world('tworuns', TWO_RUNS)
        gs = cu.groups(folder)
        box['gs'] = gs
        box['texts'] = {gid: words.line(g, plat.now())['sentence']['text'] for gid, g in gs.items()}
        box['room'] = moments_mod.model(cu.read_view(folder)['list'], plat.now() + 300)
    cu.with_fake_cloud(run)
    return box


def c_room_cloud_lines_are_the_notebooks_lines():
    b = two_runs(moments)
    gs, texts = b['gs'], b['texts']
    print('      notebook: %s' % sorted(texts.values()))
    need(sorted(texts.values()) == ['An agent deleted or overwrote 4 things on play.min.io.',
                                    'An agent made 3 new things on play.min.io.', 'An agent made 6 new things on play.min.io.'],
         'notebook lines: %s' % sorted(texts.values()))
    cm = [m for m in b['room']['moments'] if m['kind'] == 'cloud']
    print('      room:     %s' % sorted(m['line']['text'] for m in cm))
    need(sorted(m['line']['text'] for m in cm) == sorted(texts.values()), 'room lines: %s' % [m['line']['text'] for m in cm])
    need(sorted(tuple(m['ids']) for m in cm) == sorted((gid,) for gid in gs), 'room ids %s, notebook ids %s' % (
        [m['ids'] for m in cm], sorted(gs)))
    for m in cm:
        need(texts[m['ids'][0]] == m['line']['text'], 'id %s: room %r, notebook %r' % (m['ids'][0], m['line']['text'], texts[m['ids'][0]]))


def old_moments():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:ui/moments.py' % OLD_ROOM_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old ui/moments.py: %s' % t.stderr[:200])
    p = os.path.join(tempfile.mkdtemp(prefix='sk-oldroom-'), 'moments_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('moments_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def c_control_old_room_merges_the_two_runs():
    b = two_runs(old_moments())
    cm = sorted(m['line']['text'] for m in b['room']['moments'] if m['kind'] == 'cloud')
    print('      old room: %s' % cm)
    need('An agent made 9 new things on play.min.io.' in cm, 'CONTROL: the old room gave %s, so this check could not tell the fix apart' % cm)
    need(len(cm) == 2, 'CONTROL: old room lines %s' % cm)


CHECKS = [('n20: cloud creates and deletes are separate lines, each with its own Undo (cloud_creates_and_deletes_are_separate_lines)',
           c_cloud_creates_and_deletes_are_separate_lines),
          ('CONTROL: the old fold makes one mixed line', c_control_old_fold_makes_one_mixed_line),
          ('n20 run 11: an S3 PUT whose read before it was 404 is a made line; deletes and an overwrite are the other (s3_put_new_is_made)',
           c_s3_put_new_is_made),
          ('CONTROL: the old cloud.py classes every S3 PUT destructive, one mixed line', c_control_old_cloud_classes_s3_puts_destructive),
          ('n20 run 12: the room shows exactly the notebook\'s cloud lines, same members and ids, two runs on one host (room_cloud_lines_are_the_notebooks_lines)',
           c_room_cloud_lines_are_the_notebooks_lines),
          ('CONTROL: the old room merges the two runs into "made 9 new things"', c_control_old_room_merges_the_two_runs)]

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
