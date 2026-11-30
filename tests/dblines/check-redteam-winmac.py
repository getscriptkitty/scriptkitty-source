#!/usr/bin/env python3
"""Red-team finding 3 on Windows and the Mac, and R2's socket limits on the Mac (the Linux fixes of skd/daemon.py, main
19faca6, ported; the red-team report of 27 Nov).

Finding 3: the window's go-back promise was unsigned base64 of zlib JSON.  Anyone could write one naming a file in
another person's folder, and the service (SYSTEM on Windows, root on the Mac), measuring each place after the go-back,
said whether it was there and the first 12 hex digits of its SHA-256.  Now the service signs the promise it hands its
own window with a key that lives only in its process, for that one person, and reads no other.  An administrator's own
`sk back T --dry-run` / `--as-tried` runs in a process of its own and keeps the unsigned p1 (it can read every file).
R2 on the Mac: each socket read waited 10 seconds for its next bytes with no limit on the whole request, and one user
could hold every one of the 64 connections; now a request must come in whole within REQ_SECS and one user may hold
CONN_PER_UID at once (root is not counted).

REAL: skd/win.py (promise_token, promise_read, Views.back_ask), skd/mac.py (promise_token, promise_read,
promise_measure, Control.back, Control._one and its socket), ui/server.py and ui/engine.py for the window's own path.
STAND-IN: Windows and macOS themselves (tests/win/check-win-ui.py's fakes, tests/mac/check-mac-ui.py's World).
Checks, Windows (w_) and Mac (m_):
 *_forged_unsigned_not_read: a hand-made p1 is not read by the service's reader.
 *_forged_signature_not_read: a p2 whose signature is not this process's is not read.
 *_someone_elses_not_read: a p2 signed for another person is not read for this one.
 *_own_read: the service's own p2, for this person, is read.
 *_admin_p1_still_read / *_admin_takes_no_p2: the administrator's own --as-tried reads p1 and only p1.
 w_window_forged_names_nothing: Views.back_ask pressed with a hand-made p1 naming a file in another person's profile:
   no differs line names it, and the reply says the preview was not checked (promise_unchecked).
 m_service_forged_names_nothing: Control.back as alice with a hand-made p1 naming a file in bob's home: the same.
 w_window_own_still_checked / m_window_own_still_checked: the window's preview, a change, then its go-back: differs
   still names the changed file (the signed promise works end to end).
 m_measure_never_waits: a fifo is 'o' at once.
 m_one_user_capped: a user already holding CONN_PER_UID requests is answered "as many requests from you".
 m_others_not_capped: then root and another user are still answered as usual.
 m_slow_request_answered: a request that never ends is answered "did not arrive whole in time" within REQ_SECS
   (here 1 second), not dropped after 10 seconds with no answer.
 m_ordinary_request_works: a whole status request is answered.
CONTROL: the same checks run against skd and ui as they were just before PROMISE_KEY came into skd/mac.py (git log -S,
then git archive of that commit's parent) must FAIL
w_window_forged_names_nothing, m_service_forged_names_nothing, m_one_user_capped and m_slow_request_answered; it prints
"skip CONTROL" where git or the parent is not there (the sandboxed Pi suite copies no .git).
Run: python3 tests/dblines/check-redteam-winmac.py"""
import importlib.util, json, os, shutil, socket, subprocess, sys, tempfile, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
ok_n, fail_n = [0], [0]
failed_names = []
MUST_FAIL_ON_PARENT = ('w_window_forged_names_nothing', 'm_service_forged_names_nothing', 'm_one_user_capped',
                       'm_slow_request_answered')


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as ex:
        ok, detail = False, '%s: %s' % (ex.__class__.__name__, ex)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + str(detail)[:400]) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1
    if not ok:
        failed_names.append(name)


def summary():
    # The suite shows only a check's last line, so this names every FAIL row (a one-off FAIL must be traceable).
    return '%d ok, %d FAIL' % (ok_n[0], fail_n[0]) + ((' (failed: %s)' % ', '.join(failed_names)) if failed_names else '')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def forge(mod, path, t):
    """a p1 as anyone can write it: base64 of zlib JSON, saying `path` will hold a file with SHA-256 0000..."""
    import base64, zlib
    raw = json.dumps({'v': 1, 't': float(t), 'only': None, 'u': 0, 'p': {path: 'f:' + '0' * 16}},
                     separators=(',', ':'), sort_keys=True)
    return 'p1.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')


def reader_checks(pre, mod, me, other):
    def rd(tok, who):
        return mod.promise_read(tok, who=who)

    def tok(who):
        return mod.promise_token(1000.0, None, 5, [{'path': '/x/a.txt', 'after': 'file', 'sha256': 'a' * 64}], [], [],
                                 who=who)
    check(pre + '_forged_unsigned_not_read', lambda: (rd(forge(mod, '/x/a.txt', 1000.0), me) is None, ''))

    def bad_sig():
        t = tok(me)
        body = t.rsplit('.', 1)[0]
        return rd(body + '.' + '0' * 32, me) is None and rd(body, me) is None, t[:12]
    check(pre + '_forged_signature_not_read', bad_sig)
    check(pre + '_someone_elses_not_read', lambda: (rd(tok(other), me) is None, ''))
    check(pre + '_own_read', lambda: ((rd(tok(me), me) or {}).get('p') == {'/x/a.txt': 'f:' + 'a' * 16}, ''))
    check(pre + '_admin_p1_still_read', lambda: (mod.promise_read(tok(None)) is not None
                                                 and mod.promise_read(forge(mod, '/x/a.txt', 1)) is not None, ''))
    check(pre + '_admin_takes_no_p2', lambda: (mod.promise_read(tok(me)) is None, ''))


# ---------------------------------------------------------------------------------------------------------------- Windows
def part_win():
    ui = load('check_win_ui', os.path.join(ROOT, 'tests', 'win', 'check-win-ui.py'))
    win, server, cw, mk, ev, Service, via_engine = ui.win, ui.server, ui.cw, ui.mk, ui.ev, ui.Service, ui.via_engine
    reader_checks('w', win, win._norm('C:\\Users\\dev'), win._norm('C:\\Users\\eve'))

    def world(name):
        plat, k, v, cli, pa, pb, folder = mk(name)
        docs = os.path.join(pa, 'docs')
        P = {n: os.path.join(docs, n) for n in ('a.txt', 'c.txt')}
        P['secret'] = os.path.join(pb, 'secret-of-the-other.txt')
        for n, data in (('a.txt', b'A0' * 50), ('c.txt', b'C0' * 30), ('secret', b'not yours ' * 7)):
            cw.wr(P[n], data)
        k.scan()
        k.tick()
        plat.clock += 120
        T0 = plat.now()
        plat.clock += 60
        os.remove(P['a.txt'])
        ev(plat, k, (win.REMOVED, P['a.txt']))
        with open(P['c.txt'], 'r+b') as f:
            f.write(b'C1-agent')
        ev(plat, k, (win.MODIFIED, P['c.txt']))
        v.pump(force=True)
        return plat, k, v, P, T0, folder

    def forged_window():
        plat, k, v, P, T0, folder = world('rt-forged')
        r = v.back_ask(folder, {'t': T0, 'promise': forge(win, P['secret'], T0)})
        named = [x for x in r.get('differs') or [] if 'secret-of-the-other' in json.dumps(x)]
        return not named and bool(r.get('promise_unchecked')), 'differs=%s unchecked=%s' % (
            r.get('differs'), r.get('promise_unchecked'))
    check('w_window_forged_names_nothing', forged_window)

    def own_window():
        plat, k, v, P, T0, folder = world('rt-own')
        app = server.App(os.path.join(ROOT, 'ui', 'web'))
        with Service(v):
            via_engine(folder, lambda: app.preview(T0))
        plat.clock += 20
        with open(P['c.txt'], 'r+b') as f:
            f.write(b'C2-later')
        ev(plat, k, (win.MODIFIED, P['c.txt']))
        plat.clock += 20
        v.pump(force=True)
        with Service(v):
            res = via_engine(folder, lambda: app.back(t=T0, raw=True))
        raw = (res.get('raw') or {}).get('back') or {}
        dif = raw.get('differs') or []
        return (any(str(x.get('path', '')).endswith('c.txt') for x in dif) and not raw.get('promise_unchecked'),
                'differs=%s unchecked=%s' % (dif, raw.get('promise_unchecked')))
    check('w_window_own_still_checked', own_window)


# -------------------------------------------------------------------------------------------------------------------- Mac
def part_mac():
    ui = load('check_mac_ui', os.path.join(ROOT, 'tests', 'mac', 'check-mac-ui.py'))
    mac, World, ALICE, BOB = ui.mac, ui.World, ui.ALICE, ui.BOB
    sys.path.insert(0, os.path.join(ROOT, 'ui'))
    import server  # noqa: E402
    reader_checks('m', mac, ALICE, BOB)

    def world():
        w = World()
        P = {'a1': os.path.join(w.alice, 'a1.txt'), 'a2': os.path.join(w.alice, 'a2.txt'),
             'secret': os.path.join(w.bob, 'secret-of-bob.txt')}
        w.write(P['a1'], 'alice one ' * 20)
        w.write(P['a2'], 'alice two ' * 30)
        w.write(P['secret'], 'bob only ' * 9)
        w.walk()
        w.p.clock += 120
        T0 = w.p.now()
        w.gone(P['a1'])
        w.p.clock += 600
        return w, P, T0

    def forged_service():
        w, P, T0 = world()
        r = w.ctl.back(ALICE, w.ctl.scope(ALICE), {'t': T0, 'promise': forge(mac, P['secret'], T0)})
        named = [x for x in r.get('differs') or [] if 'secret-of-bob' in json.dumps(x)]
        return not named and bool(r.get('promise_unchecked')), 'differs=%s unchecked=%s ok=%s' % (
            r.get('differs'), r.get('promise_unchecked'), r.get('ok'))
    check('m_service_forged_names_nothing', forged_service)

    def own_window():
        w, P, T0 = world()
        w.up()
        os.environ['SK_SOCK'] = w.sock
        w.p.uid = ALICE
        app = server.App(os.path.join(ROOT, 'ui', 'web'))
        app.preview(T0)
        w.p.clock += 30
        w.write(P['a1'], 'made again after the preview')
        w.eng.reconcile_paths([P['a1']])
        w.p.clock += 30
        res = app.back(t=T0, raw=True)
        with_close(w)
        raw = (res.get('raw') or {}).get('back') or {}
        dif = raw.get('differs') or []
        return (any(str(x.get('path', '')).endswith('a1.txt') for x in dif) and not raw.get('promise_unchecked'),
                'differs=%s unchecked=%s' % (dif, raw.get('promise_unchecked')))
    check('m_window_own_still_checked', own_window)

    def fifo():
        d = tempfile.mkdtemp(prefix='rt-fifo-')
        f = os.path.join(d, 'kmsg-like')
        os.mkfifo(f)
        t0 = time.monotonic()
        got = mac.promise_measure(f)
        return got == 'o' and time.monotonic() - t0 < 2, 'got %r' % got
    check('m_measure_never_waits', fifo)

    w, P, T0 = world()
    w.up()
    status = json.dumps({'cmd': 'status'}).encode() + b'\n'
    conns = getattr(mac, '_CONNS', None)
    if conns is None:
        conns = mac._CONNS = {}
    cap = getattr(mac, 'CONN_PER_UID', 8)

    def capped():
        conns[ALICE] = cap
        try:
            r = w.raw(ALICE, status)
        finally:
            conns.pop(ALICE, None)
        return 'as many requests from you' in str(r.get('say')), str(r)[:200]
    check('m_one_user_capped', capped)

    def others():
        conns[ALICE] = cap
        try:
            r0, rb = w.raw(0, status), w.raw(BOB, status)
        finally:
            conns.pop(ALICE, None)
        return ('as many requests' not in str(r0.get('say')) and 'as many requests' not in str(rb.get('say')),
                '%s / %s' % (str(r0)[:120], str(rb)[:120]))
    check('m_others_not_capped', others)

    def slow():
        old = getattr(mac, 'REQ_SECS', None)
        mac.REQ_SECS = 1.0
        w.p.uid = ALICE
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(15)
        t0 = time.monotonic()
        try:
            s.connect(w.sock)
            s.sendall(b'{"cmd"')
            buf = b''
            while b'\n' not in buf:
                c = s.recv(65536)
                if not c:
                    break
                buf += c
        except OSError as ex:
            buf = ('(%s)' % ex).encode()
        finally:
            s.close()
            if old is None:
                del mac.REQ_SECS
            else:
                mac.REQ_SECS = old
        secs = time.monotonic() - t0
        return b'in time' in buf and secs < 8, '%.1fs %r' % (secs, buf[:160])
    check('m_slow_request_answered', slow)

    def ordinary():
        r = w.raw(ALICE, status)
        return isinstance(r, dict) and 'as many requests' not in str(r.get('say')) and 'in time' not in str(r.get('say')), \
            str(r)[:200]
    check('m_ordinary_request_works', ordinary)
    with_close(w)


def with_close(w):
    try:
        w.srv.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------------------------------------------- control
def control():
    tmp = tempfile.mkdtemp(prefix='rt-winmac-control-')
    try:
        intro = subprocess.run(['git', '-C', ROOT, 'log', '--format=%H', '--reverse', '-S', 'PROMISE_KEY', '--', 'skd/mac.py'],
                               capture_output=True, timeout=120).stdout.decode().split()
        if not intro:
            print('skip CONTROL: no git history here to find the commit before the fix in')
            return
        arch = subprocess.run(['git', '-C', ROOT, 'archive', intro[0] + '~1', 'skd', 'ui', 'tests'], capture_output=True,
                              timeout=120)
        if arch.returncode != 0 or not arch.stdout:
            print('skip CONTROL: no parent commit to compare with here (%s)' % arch.stderr.decode(errors='replace')[:120].strip())
            return
        subprocess.run(['tar', '-x', '-C', tmp], input=arch.stdout, check=True, timeout=120)
        dst = os.path.join(tmp, 'tests', 'dblines')
        os.makedirs(dst, exist_ok=True)
        shutil.copy(os.path.abspath(__file__), os.path.join(dst, os.path.basename(__file__)))
        out = ''
        for part in ('win', 'mac'):
            p = subprocess.run([sys.executable, os.path.join(dst, os.path.basename(__file__)), part], capture_output=True,
                               timeout=900, env=dict(os.environ, SK_SCRATCH=os.path.join(tmp, 'scratch-' + part)))
            out += p.stdout.decode(errors='replace')
        failed = {ln.split()[1].rstrip(':') for ln in out.splitlines() if ln.startswith('FAIL ')}
        miss = [n for n in MUST_FAIL_ON_PARENT if n not in failed]
        print(('ok   ' if not miss else 'FAIL ') + 'CONTROL: on the parent commit these fail as they must: %s%s' % (
            ', '.join(n for n in MUST_FAIL_ON_PARENT if n in failed), ('; did NOT fail: ' + ', '.join(miss)) if miss else ''))
        (ok_n if not miss else fail_n)[0] += 1
        if miss:
            failed_names.append('CONTROL')
    except (OSError, subprocess.SubprocessError) as ex:
        print('skip CONTROL: %s' % ex)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_part(part):
    scratch = tempfile.mkdtemp(prefix='rt-winmac-%s-' % part)   # the part ends with os._exit, past check-mac-ui's own cleanup
    try:
        p = subprocess.run([sys.executable, os.path.abspath(__file__), part], capture_output=True, timeout=900,
                           env=dict(os.environ, SK_SCRATCH=os.path.join(scratch, 'scratch')))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    sys.stdout.write(p.stdout.decode(errors='replace'))
    if p.returncode not in (0, 1):
        sys.stdout.write(p.stderr.decode(errors='replace')[-2000:])
        print('FAIL %s part ended with exit %d' % (part, p.returncode))
        fail_n[0] += 1
        failed_names.append('%s part exit %d' % (part, p.returncode))
    for ln in p.stdout.decode(errors='replace').splitlines():
        if ln.startswith('ok   '):
            ok_n[0] += 1
        elif ln.startswith('FAIL '):
            fail_n[0] += 1
            failed_names.append(ln.split()[1].rstrip(':') if len(ln.split()) > 1 else ln)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('win', 'mac'):
        (part_win if sys.argv[1] == 'win' else part_mac)()
        sys.stdout.flush()
        os._exit(1 if fail_n[0] else 0)
    run_part('win')
    run_part('mac')
    control()
    print(summary())
    sys.exit(1 if fail_n[0] else 0)
