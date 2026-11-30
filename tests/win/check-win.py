#!/usr/bin/env python3
"""Checks for skd/win.py on the Pi with a FakePlatform. Nothing here touches Windows.

Fake shadow copies are copies of the volume tree. The clock is the fake's and moves 1 ms per read.
Run: python3 tests/win/check-win.py   (writes only under the scratch folder below)
"""
import importlib.util
import json
import os
import shutil
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SCR = os.environ.get('SK_SCRATCH', os.path.join(os.environ.get('TMPDIR', '/tmp'), 'sk-win'))
spec = importlib.util.spec_from_file_location('win', os.path.join(HERE, '..', '..', 'skd', 'win.py'))
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)


class Fake(win.Platform):
    is_windows = False

    def __init__(self, vol, state, shadows):
        self.vol, self._state, self.shadir = vol, state, shadows
        self.clock = 100000.0
        self.seq = 0
        self.live = {}          # id -> device dir (ours and "others")
        self.max_total = 64
        self.volsnap = []       # Windows' System log Volsnap events (Platform.volsnap_cleared); windows_clear adds one

    def volsnap_cleared(self, since):
        return [e for e in self.volsnap if e['t'] >= since]

    def windows_clear(self, sid, eid=33):
        """Windows deletes copy sid by itself to make room and writes its Volsnap event (real run 6 finding 63: one 33 per
        copy). A copy taken out of self.live with no event is one a person or a program deleted (run 18 finding 144)."""
        shutil.rmtree(self.live.pop(sid), ignore_errors=True)
        self.volsnap.append({'rec': len(self.volsnap) + 1, 'id': eid, 't': self.clock, 'vol': self.vol})

    def now(self):
        self.clock += 0.001
        return self.clock

    def state_dir(self):
        return self._state

    def volume_of(self, path):
        return self.vol

    def store_dir(self, path):
        return os.path.join(self.vol, '.scriptkitty')

    def create_shadow(self, vol):
        if len(self.live) >= self.max_total:
            return None, 'Windows keeps 64 copies per volume and all 64 are used'
        self.seq += 1
        sid = '{FAKE-%04d}' % self.seq
        dev = os.path.join(self.shadir, 'copy%04d' % self.seq)
        shutil.copytree(self.vol, dev, ignore=shutil.ignore_patterns('.scriptkitty'))
        self.live[sid] = dev
        return {'id': sid, 'device': dev}, ''

    def list_shadows(self, vol):
        # `t`: the order the copies were made in (self.live keeps it); one volume, so one volume name
        return [{'id': i, 'device': d, 'vol': self.vol, 'volname': '\\\\?\\volume{fake}\\', 't': float(n)}
                for n, (i, d) in enumerate(self.live.items())]

    def count_shadows(self):
        return len(self.live)

    # Windows' Volsnap 95 (real run 7 case 6, System log): "The oldest shadow copy of volume C: was deleted to allow shadow
    # copies created afterward and marked for delete to be deleted." Deleting a copy deletes every OLDER copy of the volume
    # first, whoever's. On by default: a fake without it hid finding 76.
    volsnap95 = True

    def delete_shadow(self, sid):
        if sid not in self.live:
            return False, ''
        order = list(self.live)
        for i in (order[:order.index(sid) + 1] if self.volsnap95 else [sid]):
            shutil.rmtree(self.live.pop(i), ignore_errors=True)
        return True, ''

    def shadow_file(self, shadow, path):
        return os.path.join(shadow['device'], os.path.relpath(path, self.vol))


def mk(case):
    base = os.path.join(SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    vol = os.path.join(base, 'vol')
    root = os.path.join(vol, 'Users', 'alex')
    os.makedirs(root)
    state = os.path.join(base, 'state')
    shadows = os.path.join(base, 'shadows')
    os.makedirs(shadows)
    plat = Fake(vol, state, shadows)
    cfg = win.Config(roots=[root], state=state)
    k = win.Keeper(plat, cfg)
    out = []
    cli = win.Cli(k, say=out.append)
    return plat, k, cli, root, out, vol


def wr(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(data)


def rd(p):
    try:
        with open(p, 'rb') as f:
            return f.read()
    except OSError:
        return None


def ev(plat, k, *items):
    t = plat.now()
    k.handle([(a, p, t) for a, p in items])


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def c_delete():
    plat, k, cli, root, out, vol = mk('delete')
    a, made = os.path.join(root, 'a.txt'), os.path.join(root, 'made.txt')
    wr(a, b'A0')
    k.scan()
    k.tick()      # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    t0 = plat.now()
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    wr(made, b'M')
    ev(plat, k, (win.ADDED, made))
    need(rd(a) is None, 'control: a.txt should be gone before the go-back')
    rc = cli.back_to(t0)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'A0', 'a.txt not back: %r' % rd(a))
    need(rd(made) == b'M', 'made file was not left in place')
    need(any('made after that time; left as it is' in x and 'made.txt' in x for x in out), 'made.txt not listed: %s' % out)
    ops = [json.loads(l) for l in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]
    need([o['op'] for o in ops][:2] == ['delete', 'create'], 'diary ops %s' % [o['op'] for o in ops])
    need(ops[1]['kept']['how'] == 'new', 'create should be a diary line only')


def c_rename_replace():
    plat, k, cli, root, out, vol = mk('rename')
    a, tmp = os.path.join(root, 'doc.txt'), os.path.join(root, 'doc.txt.tmp')
    wr(a, b'old')
    k.scan()
    k.tick()      # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    t0 = plat.now()
    wr(tmp, b'new')
    ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp))
    os.replace(tmp, a)
    ev(plat, k, (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, a))
    need(rd(a) == b'new', 'control: file should read new before the go-back')
    ops = [json.loads(l) for l in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]
    need(any(o['op'] == 'replace' and o['kept']['how'] == 'link' for o in ops), 'no replace line with a link: %s' % ops)
    rc = cli.back_to(t0)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'old', 'not back: %r' % rd(a))


def c_inplace_shadow():
    plat, k, cli, root, out, vol = mk('inplace')
    a = os.path.join(root, 'n.txt')
    wr(a, b'v0')
    k.scan()
    k.tick()
    need(len(k.reg.ours(vol)) == 1, 'start copy not made')
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    with open(a, 'r+b') as f:
        f.write(b'v1')
    ev(plat, k, (win.MODIFIED, a))
    need(rd(a) == b'v1', 'control')
    ops = [json.loads(l) for l in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]
    need(ops[-1]['op'] == 'change' and ops[-1]['kept']['how'] == 'shadow', 'change line not on a shadow: %s' % ops[-1])
    rc = cli.back_to(t0)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'v0', 'not back from the copy: %r' % rd(a))


def c_inplace_nocopy():
    plat, k, cli, root, out, vol = mk('nocopy')
    a = os.path.join(root, 'n.txt')
    wr(a, b'v0')
    k.scan()
    t0 = plat.now()
    with open(a, 'r+b') as f:
        f.write(b'v1')
    ev(plat, k, (win.MODIFIED, a))
    rc = cli.back_to(t0)
    need(rc == 1, 'exit %s, wanted 1' % rc)
    need(any('NOT PUT BACK' in x and a in x for x in out), 'file not named: %s' % out)
    need(rd(a) == b'v1', 'file was touched')


def _cap_run(case, others_first=10, ours_first=0, ticks=55):
    """A volume with `ours_first` of our copies, then `others_first` copies that are not ours (restore points), then
    `ticks` busy minutes. -> plat, k, vol, others, notes"""
    plat, k, cli, root, out, vol = mk(case)
    a = os.path.join(root, 'n.txt')
    wr(a, b'v0')
    k.scan()
    for _ in range(ours_first):
        plat.clock += 61
        k.dirty[vol] = True
        k.tick()
    others = []
    for _ in range(others_first):                # copies that are not ours (System Restore)
        s, _w = plat.create_shadow(vol)
        others.append(s['id'])
    for i in range(ticks):
        plat.clock += 61
        k.dirty[vol] = True
        k.tick()
    return plat, k, vol, others


def _notes(k):
    return [str(json.loads(x).get('text', '')) for x in open(k.diary.path, encoding='utf-8') if x.strip()]


def c_cap():
    """No copy that is not ours under ours: the cap of 48 prunes our oldest; keep time; no copy in an empty minute."""
    plat, k, vol, others = _cap_run('cap', others_first=0)
    ours = k.reg.ours(vol)
    need(len(ours) == 48, 'ours = %d, wanted 48' % len(ours))
    need(len(plat.live) == 48, 'live total %d, wanted 48' % len(plat.live))
    gone = ['{FAKE-%04d}' % i for i in range(1, 8)]      # the oldest 7 of 55 gone, the newest 48 kept
    need(all(g not in plat.live for g in gone), 'oldest of ours still there')
    need(ours[-1]['id'] == '{FAKE-0055}', 'newest not kept: %s' % ours[-1]['id'])
    plat.clock += 2 * 86400                       # past the keep time: all but the newest of ours go
    k.tick()
    need(len(k.reg.ours(vol)) == 1 and len(plat.live) == 1, 'keep time prune left %d' % len(k.reg.ours(vol)))
    n = len(plat.live)
    plat.clock += 61
    k.tick()
    need(len(plat.live) == n, 'a copy was made in an empty minute')


def c_cap_restore_point_under_ours():
    """Run 7 finding 76 / n11: 10 restore points made BEFORE ours. Deleting any of ours would make Windows delete them
    (Volsnap 95, modelled by the fake), so the cap and the keep time prune nothing: ours stop at 48, every restore point
    stays, and the diary says why."""
    plat, k, vol, others = _cap_run('cap-rp')
    ours = k.reg.ours(vol)
    need(all(o in plat.live for o in others), 'a restore point older than ours was deleted: %d of 10 left'
         % len([o for o in others if o in plat.live]))
    need(len(ours) == 48 and len(plat.live) == 58, 'ours %d, live %d (wanted 48 and 58)' % (len(ours), len(plat.live)))
    need(any('could not make room' in x and 'restore point' in x for x in _notes(k)), 'the diary does not say why no copy')
    plat.clock += 2 * 86400
    k.tick()
    need(all(o in plat.live for o in others), 'the keep time prune deleted a restore point')
    need(any('past the keep time and stay' in x for x in _notes(k)), 'the diary does not say why old copies stay')


def c_cap_restore_point_between_ours():
    """5 of ours, then a restore point, then ours: the cap prunes only the 5 older than the restore point, then stops."""
    plat, k, vol, others = _cap_run('cap-mid', others_first=1, ours_first=5, ticks=50)
    need(others[0] in plat.live, 'the restore point between ours was deleted')
    need(not any('{FAKE-%04d}' % i in plat.live for i in range(1, 6)), 'ours older than the restore point were not pruned')
    need(len(k.reg.ours(vol)) == 48, 'ours = %d, wanted 48' % len(k.reg.ours(vol)))


def c_cap_control_old_rule_loses_restore_points():
    """CONTROL: with the old rule (our oldest first, no look at what is under it) the same run loses the restore points."""
    old = lambda self, vol, listed: [s['id'] for s in self.reg.ours(vol)]
    with patched((win.Keeper, '_safe_ids', old)):
        plat, k, vol, others = _cap_run('cap-rp-control')
    need(not all(o in plat.live for o in others), 'CONTROL: the old rule kept every restore point under the Volsnap fake')


def c_takeback():
    plat, k, cli, root, out, vol = mk('takeback')
    a, b = os.path.join(root, 'A.txt'), os.path.join(root, 'B.txt')
    wr(a, b'A0')
    wr(b, b'B0')
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    with open(a, 'r+b') as f:
        f.write(b'A1')
    ev(plat, k, (win.MODIFIED, a))
    os.remove(b)
    ev(plat, k, (win.REMOVED, b))
    plat.clock += 10
    rc = cli.back_to(t0)
    need(rc == 0, 'go-back exit %s: %s' % (rc, out))
    need(rd(a) == b'A0' and rd(b) == b'B0', 'not back: %r %r' % (rd(a), rd(b)))
    bm = [x for x in out if x.startswith('to take this go-back back: sk back m')]
    need(bm, 'no bookmark printed: %s' % out)
    ops = [json.loads(l) for l in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]
    need(any(o['op'] == 'back' and o['path'] == a and o['kept']['how'] == 'copy' for o in ops), 'now of A not kept as a copy')
    need(any(o['op'] == 'back' and o['path'] == b and o['kept']['how'] == 'absent' for o in ops), 'B not recorded as absent')
    plat.clock += 3
    ev(plat, k, (win.MODIFIED, a), (win.ADDED, b))     # what the daemon would see of our own restore
    out.clear()
    plat.clock += 3
    rc2 = cli.back(bm[0].rsplit(' ', 1)[1])
    need(rc2 == 0, 'take-back exit %s: %s' % (rc2, out))
    need(rd(a) == b'A1', 'A after take-back: %r' % rd(a))
    need(rd(b) is None, 'B after take-back: %r' % rd(b))


def c_inexact():
    # two in-place edits inside one shadow interval; a go-back to a moment between them cannot be exact
    plat, k, cli, root, out, vol = mk('inexact')
    a = os.path.join(root, 'w.txt')
    wr(a, b'v0')
    k.scan()
    k.tick()
    plat.clock += 10
    with open(a, 'r+b') as f:
        f.write(b'v1')
    ev(plat, k, (win.MODIFIED, a))
    plat.clock += 10
    t_mid = plat.now()
    plat.clock += 10
    with open(a, 'r+b') as f:
        f.write(b'v2')
    os.utime(a, ns=(2 * 10 ** 18, 2 * 10 ** 18))      # a real second write moves the last-write time (the late-echo rule reads it)
    ev(plat, k, (win.MODIFIED, a))
    rc = cli.back_to(t_mid)
    need(rc == 1 and rd(a) == b'v2', 'exit %s, content %r; out %s' % (rc, rd(a), out))
    need(any('changed again after the last shadow copy' in x and a in x for x in out), 'reason not given: %s' % out)
    need(any('a program wrote to it' in x and a in x for x in out), 'who changed it not said: %s' % out)
    need(not any('was made after the last shadow copy' in x for x in out), 'an in-place change called made-after: %s' % out)


def c_control():
    # a check must be able to fail: (1) the compare helper says no to wrong bytes; (2) with the link
    # removed, a delete cannot be put back: exit 1, the file named, the file still missing.
    need(not (b'x' == b'y'), 'compare helper broken')
    plat, k, cli, root, out, vol = mk('control')
    a = os.path.join(root, 'a.txt')
    wr(a, b'A0')
    k.scan()
    t0 = plat.now()
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    ld = os.path.join(vol, '.scriptkitty', 'links')
    for f in os.listdir(ld):
        os.remove(os.path.join(ld, f))
    rc = cli.back_to(t0)
    need(rc == 1, 'control: exit %s, wanted 1 (the check would not have noticed a missing link)' % rc)
    need(any(a in x and 'NOT PUT BACK' in x for x in out), 'control: file not named')
    need(rd(a) is None, 'control: file appeared from nowhere')


def c_undo_and_when():
    plat, k, cli, root, out, vol = mk('undo')
    a = os.path.join(root, 'u.txt')
    wr(a, b'U0')
    k.scan()
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    rc = cli.undo(1)
    need(rc == 0 and rd(a) == b'U0', 'undo 1: exit %s, %r' % (rc, rd(a)))
    need(cli.undo(99) == 2, 'undo of a missing number should exit 2')
    plat.clock += 3600
    need(abs(cli.when('10m') - (plat.clock - 600)) < 1, 'when 10m')
    need(abs(cli.when('2h') - (plat.clock - 7200)) < 1, 'when 2h')
    try:
        cli.when('banana')
        need(False, 'bad time accepted')
    except ValueError:
        pass


import contextlib


@contextlib.contextmanager
def patched(*items):
    """(object, name, value) ...: set for the with, put back after."""
    old = [(o, n, o.__dict__[n] if isinstance(o, type) and n in o.__dict__ else getattr(o, n)) for o, n, v in items]
    for o, n, v in items:
        setattr(o, n, v)
    try:
        yield
    finally:
        for o, n, v in reversed(old):
            setattr(o, n, v)


FOLLOW_DIRF = os.O_RDONLY | os.O_DIRECTORY                       # a folder open that follows links


def follow_meta(self, fd, name, plain_last=True):
    st = os.stat(name, dir_fd=fd)                                 # follows a link
    return ('dir', None) if win.statmod.S_ISDIR(st.st_mode) else ('file', (fd, name, st))


def diary(plat):
    f = os.path.join(plat.state_dir(), 'diary.jsonl')
    return [json.loads(l) for l in open(f)] if os.path.exists(f) else []


def c_junction_not_walked():
    """a folder made, then turned into a junction to another folder (a symlink stands in for it here): the files of
    wherever it points are neither diaried nor linked into the store; the control (opens that follow links) must
    diary them"""
    def run(case):
        plat, k, cli, root, out, vol = mk(case)
        target = os.path.join(vol, 'Windows', 'System32')
        wr(os.path.join(target, 'cfg.dat'), b'system')
        k.scan()
        jt = os.path.join(root, 'jt')
        os.symlink(target, jt)
        ev(plat, k, (win.ADDED, jt))
        return [o for o in diary(plat) if o.get('path', '').startswith(jt)], [p for p in k.index if p.startswith(jt)]
    seen, index = run('junction')
    need(not seen and not index, 'the junction\'s target was diaried or indexed: %s' % seen)
    with patched((win._PosixAt, 'DIRF', FOLLOW_DIRF), (win._PosixAt, 'meta', follow_meta)):
        seen, index = run('junction-control')
    need(seen, 'CONTROL: opens that follow the junction should have diaried its target (the check cannot fail)')


def c_swap_before_handling():
    """the race: a folder of the person's is swapped for a junction (to someone else's Documents) after the change
    event and before the watcher handles it. The event's file is reached from the watched root without links, so
    the other person's file is neither diaried, indexed nor linked; the control (folder opens that follow) must"""
    def run(case):
        plat, k, cli, root, out, vol = mk(case)
        other = os.path.join(vol, 'Users', 'admin', 'Documents')
        wr(os.path.join(other, 'secret.txt'), b'not yours')
        x = os.path.join(root, 'x')
        wr(os.path.join(x, 'secret.txt'), b'mine')
        k.scan()
        n0 = len(diary(plat))
        os.rename(x, x + '.old')
        os.symlink(other, x)
        ev(plat, k, (win.MODIFIED, os.path.join(x, 'secret.txt')), (win.ADDED, os.path.join(x, 'new.txt')))
        links = os.listdir(os.path.join(vol, '.scriptkitty', 'links'))
        ino = '%x' % os.stat(os.path.join(other, 'secret.txt')).st_ino
        return diary(plat)[n0:], any(l.endswith('-' + ino) for l in links), k.index.get(os.path.join(x, 'secret.txt'))
    new, linked, ent = run('swap')
    need(not linked, 'the other person\'s file was linked into the store')
    need(not [o for o in new if o.get('op') != 'note'], 'diaried through the junction: %s' % new)
    with patched((win._PosixAt, 'DIRF', FOLLOW_DIRF)):
        new, linked, ent = run('swap-control')
    need(linked or new, 'CONTROL: folder opens that follow should have reached the other file (the check cannot fail)')


def c_store_not_ours():
    """D:\\.scriptkitty made by someone else before ScriptKitty first used the disk (here: a folder others may
    change, and a link to another folder): nothing is linked into it, the diary says why, and a deleted file's line
    says no old version was kept; the control (no check) must link into it"""
    def run(case, how):
        plat, k, cli, root, out, vol = mk(case)
        sk = os.path.join(vol, '.scriptkitty')
        elsewhere = os.path.join(vol, 'elsewhere')
        os.makedirs(elsewhere)
        if how == 'loose':
            os.makedirs(sk)
            os.chmod(sk, 0o777)
        else:
            os.symlink(elsewhere, sk)
        a = os.path.join(root, 'a.txt')
        wr(a, b'A0')
        k.scan()
        os.remove(a)
        ev(plat, k, (win.REMOVED, a))
        put = [os.path.join(d, f) for top in (sk, elsewhere) for d, _, fs in os.walk(top) for f in fs]
        return put, diary(plat)
    for how in ('loose', 'link'):
        put, lines = run('store-' + how, how)
        need(not put, '%s: something was put in a store not ours: %s' % (how, put))
        dl = [o for o in lines if o.get('op') == 'delete']
        need(dl and dl[0]['kept']['how'] == 'none' and 'cannot be used' in dl[0]['kept']['why'], '%s: %s' % (how, dl))
        need(any(o.get('op') == 'note' and 'cannot be used' in o.get('text', '') for o in lines), how + ': no note')

    def trusting(self, folder):
        os.makedirs(folder, exist_ok=True)
        return os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    with patched((win._PosixAt, 'secure_root', trusting)):
        put, lines = run('store-control', 'loose')
    need(put, 'CONTROL: with no check the store not ours should have been used (the check cannot fail)')


def c_state_not_ours():
    """C:\\ProgramData\\ScriptKitty made by someone else before the install: ScriptKitty does not start on it (it
    would read their diary); the control (no check) must start"""
    def run(case):
        base = os.path.join(SCR, case)
        shutil.rmtree(base, ignore_errors=True)
        vol, state = os.path.join(base, 'vol'), os.path.join(base, 'state')
        os.makedirs(os.path.join(vol, 'Users', 'alex'))
        os.makedirs(state)
        os.chmod(state, 0o777)
        plat = Fake(vol, state, os.path.join(base, 'shadows'))
        try:
            win.Keeper(plat, win.Config(roots=[os.path.join(vol, 'Users', 'alex')], state=state))
            return None
        except SystemExit as e:
            return str(e)
    why = run('state')
    need(why and 'someone else' in why, 'it started on a state folder others may change: %r' % why)

    def trusting(self, folder):
        os.makedirs(folder, exist_ok=True)
        return os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    with patched((win._PosixAt, 'secure_root', trusting)):
        need(run('state-control') is None, 'CONTROL: with no check it should have started (the check cannot fail)')


def c_admin_back_through_link():
    """an administrator's `undo` and `back` put back a person's deleted file after the person turned its folder
    into a junction to System32: nothing is written there, each is named NOT PUT BACK; the control (the plain
    platform, writes by path) must write into System32"""
    def run(case, how):
        plat, k, cli, root, out, vol = mk(case)
        sysd = os.path.join(vol, 'Windows', 'System32')
        os.makedirs(sysd)
        x = os.path.join(root, 'x')
        a = os.path.join(x, 'a.txt')
        wr(a, b'A0')
        k.scan()
        t0 = plat.now()
        os.remove(a)
        ev(plat, k, (win.REMOVED, a))
        n = [o for o in diary(plat) if o.get('op') == 'delete'][0]['n']
        os.rename(x, x + '.old')
        os.symlink(sysd, x)
        rc = cli.undo(n) if how == 'undo' else cli.back_to(t0)
        return rc, os.listdir(sysd), out
    for how in ('undo', 'back'):
        rc, sysfiles, out = run('admin-' + how, how)
        need(not sysfiles, '%s wrote into System32: %s' % (how, sysfiles))
        need(rc == 1 and any('NOT PUT BACK' in l and 'link or junction' in l for l in out), '%s: %s' % (how, out))
    with patched((win, 'InRoots', lambda plat, roots, at=None: plat)):
        rc, sysfiles, out = run('admin-control', 'undo')
    need(sysfiles, 'CONTROL: the plain platform should have written into System32 (the check cannot fail)')


# ---------------------------------------------------------------------------------------------- disks, owners, noise
SID_A = 'S-1-5-21-1111111111-2222222222-3333333333-1001'
SID_B = 'S-1-5-21-1111111111-2222222222-3333333333-1002'


class Disks(Fake):
    """A fake with a second disk, owners of files by folder, two people with a profile, and a service restart."""

    def __init__(self, *a, volumes=(), owners=None, users=()):
        super().__init__(*a)
        self.volumes, self.owners, self.users, self.restarts = list(volumes), dict(owners or {}), list(users), 0

    def volumes_present(self):
        return list(self.volumes)

    def fixed_volumes(self):
        return win.Platform.fixed_volumes(self)

    def owner_of(self, path, also=None):
        for pre, sid in sorted(self.owners.items(), key=lambda kv: -len(kv[0])):
            if path == pre or path.startswith(pre + os.sep):
                return sid
        return None

    def profiles(self):
        return list(self.users)

    def restart_service(self):
        self.restarts += 1
        return True, ''


def must_fail(fn, patches, what):
    """The check with one guard cut out has to fail, or it was not checking that guard."""
    cm = patched(*patches)
    cm.__enter__()
    try:
        fn()
    except AssertionError:
        return
    finally:
        cm.__exit__(None, None, None)
    raise AssertionError('CONTROL did not fail: ' + what)


VOLS = [('C:\\', 'fixed', 'NTFS'), ('D:\\', 'fixed', 'NTFS'), ('E:\\', 'removable', 'NTFS'), ('F:\\', 'fixed', 'FAT32'),
        ('G:\\', 'network', 'NTFS'), ('H:\\', 'fixed', 'ReFS'), ('I:\\', 'cdrom', 'CDFS')]


def disk_fake(case, **kw):
    base = os.path.join(SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    vol, state, shadows = os.path.join(base, 'vol'), os.path.join(base, 'state'), os.path.join(base, 'shadows')
    os.makedirs(vol)
    os.makedirs(shadows)
    return Disks(vol, state, shadows, **kw), vol, state


def c_default_roots():
    """every other fixed NTFS/ReFS disk is watched whole besides C:\\Users; removable, network, FAT and optical ones are not;
    sk watch / unwatch move one in and out; a hand-written "roots" still means exactly those"""
    def check():
        plat, vol, state = disk_fake('roots', volumes=VOLS)
        need(plat.fixed_volumes() == ['D:\\', 'H:\\'], 'fixed volumes: %s' % plat.fixed_volumes())
        cfg = win.Config.load(plat)
        need(cfg.roots == ['C:\\Users', 'D:\\', 'H:\\'], 'default roots: %s' % cfg.roots)
        return plat, state
    plat, state = check()
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, 'config.json'), 'w') as f:
        json.dump({'unwatch': ['d:'], 'watch': ['e:/']}, f)
    need(win.Config.load(plat).roots == ['C:\\Users', 'H:\\', 'E:\\'], 'unwatch/watch: %s' % win.Config.load(plat).roots)
    with open(os.path.join(state, 'config.json'), 'w') as f:
        json.dump({'roots': ['C:\\Users', 'D:\\proj']}, f)
    need(win.Config.load(plat).roots == ['C:\\Users', 'D:\\proj'], 'hand-written roots: %s' % win.Config.load(plat).roots)
    must_fail(check, [(win, 'FIXED_FS', ('ntfs', 'refs', 'fat32'))], 'FAT32 allowed, the disk filter still passes')
    must_fail(check, [(win.Platform, 'fixed_volumes', lambda self: [])], 'no disk found, the default still has D:')


def c_volume_skips():
    for p in ('D:\\System Volume Information\\tracking.log', 'D:\\$Recycle.Bin\\S-1-5-21-1\\$R1.txt', 'D:\\pagefile.sys',
              'D:\\hiberfil.sys', 'D:\\swapfile.sys', 'D:\\.scriptkitty\\links\\abc'):
        need(win.skipped(p), 'not skipped: ' + p)
    for p in ('D:\\proj\\a.txt', 'D:\\proj\\pagefile.sys', 'D:\\notes.txt', 'D:\\System Volume Information backup\\x.txt'):
        need(not win.skipped(p), 'a person\'s file is skipped: ' + p)


def c_watch_unwatch():
    plat, vol, state = disk_fake('watchcmd', volumes=VOLS)
    out = []
    cli = win.Cli(win.Keeper(plat, win.Config(roots=['C:\\Users'], state=state)), say=out.append)
    for bad, word in (('C:\\', 'disk Windows runs from'), ('D:\\proj', 'sk keep D:'), ('F:\\', 'no hard links'),
                      ('G:\\', 'network drive'), ('I:\\', 'no hard links')):
        out.clear()
        need(cli.watch(bad) == 2 and word in ' '.join(out), '%s: %s' % (bad, out))
    need(plat.restarts == 0 and 'E:\\' not in win.Config.load(plat).roots,
         'a refused watch changed something')
    out.clear()
    need(cli.watch('e:') == 0 and 'Now keeping E:\\.' in out[0] and 'sk letgo E:\\' in out[0], str(out))
    need('E:\\' in win.Config.load(plat).roots and plat.restarts == 1, 'E: not in the roots after sk watch, or no restart')
    cli.k.cfg.roots = win.Config.load(plat).roots
    out.clear()
    need(cli.unwatch('E:\\') == 0 and 'has let go of E:\\' in out[0] and 'sk keep E:\\' in out[0], str(out))
    need('E:\\' not in win.Config.load(plat).roots and plat.restarts == 2, 'E: still in the roots after sk unwatch')
    cli.k.cfg.roots = win.Config.load(plat).roots
    need(cli.unwatch('E:\\') == 2, 'unwatch of a disk not watched should say so')
    cli.k.cfg.roots = win.Config.load(plat).roots
    need(cli.unwatch('D:') == 0 and 'D:\\' not in win.Config.load(plat).roots, 'a default disk can be let go of')
    need(cli.watch('D:\\') == 0 and 'D:\\' in win.Config.load(plat).roots, 'and watched again')
    # the old names work as hidden aliases, the new ones are in the help, and no word of it says watch
    import io, contextlib, re as _re
    for argv in (['keep', 'E:\\'], ['watch', 'E:\\']):
        used = []
        with patched((win.Cli, 'watch', lambda self, a, _u=used: _u.append(a) or 0)):
            win.main(argv, plat=plat)
        need(used == ['E:\\'], 'sk %s did not reach the keep step: %s' % (argv[0], used))
    for argv in (['letgo', 'E:\\'], ['unwatch', 'E:\\']):
        used = []
        with patched((win.Cli, 'unwatch', lambda self, a, _u=used: _u.append(a) or 0)):
            win.main(argv, plat=plat)
        need(used == ['E:\\'], 'sk %s did not reach the let-go step: %s' % (argv[0], used))
    h = io.StringIO()
    with contextlib.redirect_stdout(h):
        try:
            win.main(['-h'], plat=plat)
        except SystemExit:
            pass
    need('keep' in h.getvalue() and 'letgo' in h.getvalue() and not _re.search(r'watch', h.getvalue()), 'help: ' + h.getvalue())


def person_world(case):
    """Anna (SID_A) and Ben (SID_B) have a profile each; the second disk D is watched whole; files there are owned by one or the other."""
    base = os.path.join(SCR, case)
    shutil.rmtree(base, ignore_errors=True)
    vol, state, shadows = os.path.join(base, 'vol'), os.path.join(base, 'state'), os.path.join(base, 'shadows')
    pa, pb, dd = os.path.join(vol, 'Users', 'anna'), os.path.join(vol, 'Users', 'ben'), os.path.join(vol, 'D')
    for d in (pa, pb, os.path.join(dd, 'proj'), os.path.join(dd, 'ben'), shadows):
        os.makedirs(d)
    owners = {os.path.join(dd, 'proj'): SID_A, os.path.join(dd, 'ben'): SID_B}
    plat = Disks(vol, state, shadows, owners=owners, users=[(SID_A, pa), (SID_B, pb)])
    plat.clock = time.time() - 600
    k = win.Keeper(plat, win.Config(roots=[os.path.join(vol, 'Users'), dd], state=state))
    return plat, k, win.Views(k), pa, pb, dd, os.path.join(state, 'users', SID_A)


def c_owner_sees_other_disk():
    plat, k, v, pa, pb, dd, folder = person_world('owner')
    fa, fb, home = os.path.join(dd, 'proj', 'a.txt'), os.path.join(dd, 'ben', 'b.txt'), os.path.join(pa, 'h.txt')
    for f, d in ((fa, b'A0'), (fb, b'B0'), (home, b'H')):
        wr(f, d)
    k.scan()
    os.remove(fa)
    os.remove(fb)
    ev(plat, k, (win.REMOVED, fa), (win.REMOVED, fb))
    wr(os.path.join(dd, 'proj', 'new.txt'), b'n')
    ev(plat, k, (win.ADDED, os.path.join(dd, 'proj', 'new.txt')))
    os.remove(home)
    ev(plat, k, (win.REMOVED, home))
    lines = diary(plat)
    need(all(x.get('owner') == SID_A for x in lines if x['path'].startswith(os.path.join(dd, 'proj'))) and
         any(x.get('owner') == SID_B for x in lines if x['path'] == fb), 'owner not written on the lines: %s' % lines)
    need(not [x for x in lines if x['path'] == home and 'owner' in x], 'an owner was written for a path inside a profile')
    v.pump(force=True)
    seen = lambda sid: json.dumps(json.load(open(os.path.join(os.path.dirname(folder), sid, 'view.json'))))
    va, vb = seen(SID_A), seen(SID_B)
    need('a.txt' in va and 'new.txt' in va and 'h.txt' in va and 'b.txt' not in va, 'Anna\'s view: %s' % va)
    need('b.txt' in vb and 'a.txt' not in vb and 'h.txt' not in vb, 'Ben\'s view: %s' % vb)
    # the window's undo of the change to her file on the other disk goes through; Ben's file is refused to her
    na = [x for x in lines if x['path'] == fa][0]['n']
    nb = [x for x in lines if x['path'] == fb][0]['n']
    r = v.undo(pa, na)
    need(r.get('ok') and rd(fa) == b'A0', 'undo of her own file on the other disk: %s' % r)
    r = v.undo(pa, nb)
    need(r.get('ok') is False and 'not in your own folders' in r.get('say', '') and rd(fb) is None, 'Ben\'s file: %s' % r)


def c_owner_control():
    must_fail(c_owner_sees_other_disk, [(win.Views, 'mine_of', lambda self, ln, sid, folder: self.owns(ln, folder))],
              'owner test removed, the other disk still shows in her view')
    must_fail(c_owner_sees_other_disk, [(win.Keeper, '_owner_wanted', lambda self, path: False)],
              'no owner written, the other disk still shows in her view')


def c_noise_collapsed():
    plat, k, cli, root, out, vol = mk('noise')
    ap = os.path.join(root, 'AppData', 'Local')
    real = [os.path.join(root, 'Documents', 'proj', 'mine%d.txt' % i) for i in range(2)]
    churn = ([os.path.join(ap, 'Temp', 't%d.tmp' % i) for i in range(4)] + [os.path.join(ap, 'Microsoft', 'Edge', 'x%d' % i) for i in range(3)]
             + [os.path.join(ap, 'Packages', 'p', 'a'), os.path.join(root, 'AppData', 'Roaming', 'Microsoft', 'r')])
    helpers = [os.path.join(root, 'Documents', '~$report.docx'), os.path.join(root, 'Documents', 'Thumbs.db')]
    cli._run([], [(real[0], 'no old version was kept: x'), (churn[0], 'no old version was kept: y')], real + churn + helpers)
    text = '\n'.join(out)
    need(all(('left as it is: %s' % p) in text for p in real), 'a person\'s file is not named: %s' % text)
    need(not any(p in text for p in churn + helpers), 'churn still listed one by one: %s' % text)
    need("and 9 of Windows' own files in AppData, left as they are" in text and 'and 2 of temporary and system helper files' in text,
         'counted lines: %s' % text)
    need('NOT PUT BACK: %s' % real[0] in text and "and 1 of Windows' own files in AppData that could not be put back" in text, text)
    need('files made after the go-back time: 13, left as they are' in text and 'not put back: 2' in text, 'the totals changed: %s' % text)
    out.clear()
    cli.show_all = True
    cli._run([], [], real + churn + helpers)
    need(all(p in '\n'.join(out) for p in churn + helpers) and 'and 9 of' not in '\n'.join(out), '--all must list everything')
    # status: the count stays whole, the list says the churn in one line
    cli.show_all = False
    for p in churn[:5] + real[:1]:
        k._log('change', p, plat.now(), 1, {'how': 'none', 'why': 'no shadow copy had been made before this change'})
    out.clear()
    cli.status()
    st = '\n'.join(out)
    need('Changes with no old version kept: 6' in st and real[0] in st and "and 5 of Windows' own files in AppData with no old version kept" in st
         and churn[0] not in st, st)
    # --json (through main): everything, nothing folded
    import io, contextlib
    os.environ['SK_ROOTS'] = root
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            win.main(['status', '--json'], plat=plat)
    finally:
        del os.environ['SK_ROOTS']
    j = json.loads(buf.getvalue())
    need(any(churn[0] in l for l in j['lines']) and not any('and 5 of' in l for l in j['lines']), 'json is folded: %s' % j['lines'][:6])


def c_noise_control():
    must_fail(c_noise_collapsed, [(win, 'churn_kind', lambda path: None)], 'no churn recognised, everything is still counted in one line')
    need(win.churn_kind('C:\\Users\\dev\\Documents\\proj\\build\\cache\\x') is None, 'a project folder called cache is a person\'s')
    need(win.churn_kind('C:\\Users\\dev\\Documents\\notes.txt') is None, 'a plain document is not churn')


CHECKS = [('delete, then back (made file left, create is a diary line only)', c_delete),
          ('replace by rename, then back', c_rename_replace),
          ('in-place edit, back from the fake shadow copy', c_inplace_shadow),
          ('in-place edit with no copy before it: named, exit 1, file untouched', c_inplace_nocopy),
          ('48 cap deletes only our oldest; keep time; no copy in an empty minute', c_cap),
          ('run 7 finding 76: restore points under ours: the cap and keep time prune nothing, all restore points stay', c_cap_restore_point_under_ours),
          ('run 7 finding 76: a restore point between ours: only ours older than it are pruned', c_cap_restore_point_between_ours),
          ('CONTROL: the old prune (our oldest first) loses the restore points under the Volsnap 95 fake', c_cap_control_old_rule_loses_restore_points),
          ('go-back keeps now first and can be taken back', c_takeback),
          ('go-back to a moment between two in-place edits of one copy interval: named, exit 1', c_inexact),
          ('CONTROL: missing link makes the go-back fail loudly (the checks can fail)', c_control),
          ('undo N, undo of a missing number, time words', c_undo_and_when),
          ('a folder turned into a junction is not walked: its target is neither diaried nor linked',
           c_junction_not_walked),
          ('a folder swapped for a junction before its event is handled: nothing of the target is kept',
           c_swap_before_handling),
          ('a store folder made by someone else (loose, or a link): not used, said, nothing kept in it',
           c_store_not_ours),
          ('a state folder made by someone else: ScriptKitty does not start on it', c_state_not_ours),
          ('administrator undo and back through a junction a person put in: nothing written, named',
           c_admin_back_through_link),
          ('the disks: every other fixed NTFS/ReFS disk is watched whole, FAT/removable/network/optical are not; controls', c_default_roots),
          ("a disk's own System Volume Information, recycle bin and paging files are skipped, a person's files are not", c_volume_skips),
          ('sk watch D:\\ / sk unwatch D:\\: written, service restarted, the words, the refusals', c_watch_unwatch),
          ("a person's changes to files they own on another watched disk reach their view and their undo, not another person's",
           c_owner_sees_other_disk),
          ('CONTROLS: without the owner test or the owner on the line, the other disk is not in her view', c_owner_control),
          ("Windows' own churn is one counted line in back and status, all of it behind --all and --json", c_noise_collapsed),
          ('CONTROL: with no churn recognised the lists are long again; a project folder called cache is never churn', c_noise_control)]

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
