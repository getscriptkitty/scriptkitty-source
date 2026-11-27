#!/usr/bin/env python3
"""Run 24's second wreck (README findings 183 and 184): the same wreck again, after the tap and the notebook's
Undo had put the first one back. The room's tap said "They are back." and left c.txt and e.bin wrecked, and D:\\r24
not put back at all. Two causes, both measured on the VM (sandbox/winrec/run-24/e-diary-tail.jsonl, e-judge-tap.txt):
 183: one write written down twice. c.txt was written once at 21:18:53.95 (line 179, kept from the copy of 21:18:51);
   ScriptKitty made a copy at 21:18:56.06 and wrote c.txt down again (line 183: the same last-write time and size, kept
   from that NEW copy, which holds the wrecked c.txt). The tap put back 174's line, then 183's, oldest first, and 183's
   copy wrote the wreck back. Fixed twice over: the tap goes newest first (ui/moments.py `ids`), and the engine counts
   two lines of one write as one change (skd/win.py Views.same_write, in same_change_undone and _oldest_same_change;
   Views.undo does not put back a line already counted as put back).
 184: put back as SYSTEM. The first Undo of D:\\r24 wrote da.txt and db.bin as the service, so they were SYSTEM's (Get-Acl
   on the VM), and on a disk watched whole the owner is whose a file is: the second wreck's D: lines carried owner
   S-1-5-18, were not in dev's list, and the tap could not take them. Fixed: a put-back gives the file back to the
   owner its line names (Platform.set_owner, by handle; Cli._restore).
 186: no copy after a put-back. D:\\r24\\db.bin was put back at 21:47:13; the next copy of D: was made at 21:59:06, after the
   next wreck had edited db.bin in place, so no copy held how it was and its Undo was refused ("changed again after the
   last shadow copy"). Fixed: a put-back marks its disk's next copy due (Cli._restore, Keeper.dirty).

REAL: skd/win.py (Keeper, Views, Cli: the diary, the list, the window's undo), ui/moments.py; the real diary lines of the
second wreck for the first check.
STAND-IN: Windows itself (tests/win/check-win.py's Disks fake and person_world). The fake writes the duplicate line the way
the VM did: one write, a new copy, the same file seen again. Owners on the fake: a file the put-back writes is the
service's (S-1-5-18), as on Windows, unless set_owner gives it back. Platform.set_owner's Windows half (CreateFileW,
GetFinalPathNameByHandleW, SetSecurityInfo) is NOT run here: run 24 measures it on the VM (Get-Acl after the tap).
Each id is sent to the window's undo in the order the room's `ids` gives, skipping one the list already counts as put
back, as room.js undo() does.
CONTROL: tests/win-tap-again-control-20261122.txt (this check in a tree of the parent and on the branch)."""
import hashlib, importlib.util, json, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, cw, moments, read_view = ui.win, ui.cw, ui.moments, ui.read_view
SYSTEM = 'S-1-5-18'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:                       # the parent has no Views.same_write: that is a FAIL, not a crash
        ok, detail = False, '%s: %s' % (type(e).__name__, e)
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    try:
        with open(p, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


class OwnDisks(cw.Disks):
    """Owners per file as Windows keeps them, by the file itself (a hard link shares its owner): a file the person wrote is
    hers (by folder, as Disks says); any other file, such as one a put-back copied in, is the service's (S-1-5-18), until
    set_owner gives it to someone."""

    def set_owner(self, path, sid):
        self.ino_owner[os.stat(path).st_ino] = sid
        self.given.append((path, sid))
        return True, ''

    def owner_of(self, path, also=None):
        for x in (path, also):
            if x and os.path.exists(x):
                ino = os.stat(x).st_ino
                if ino in self.ino_owner:
                    return self.ino_owner[ino]
                if ino not in self.person_ino:
                    return SYSTEM
                break
        return super().owner_of(path, also)


def world(case):
    plat, k, v, pa, pb, dd, folder = cw.person_world(case)
    plat.__class__ = OwnDisks
    plat.ino_owner, plat.given, plat.person_ino = {}, [], set()
    return plat, k, v, pa, dd, folder


def tap(plat, v, pa, folder):
    """The room's tap: the open moment's ids, in the room's order, one undo each; an id the list already counts as
    put back is skipped (room.js undo())."""
    v.pump(force=True)
    m = moments.model(read_view(folder)['list'], plat.now() + 5)
    ids = [i for mm in m['moments'] for o in mm['open'][:1] for i in o['ids']]
    sent = []
    for i in ids:
        v.pump(force=True)
        if sent and any(g['id'] == i and g['undone'] for g in read_view(folder)['list']['groups']):
            continue
        v.undo(pa, i)
        sent.append(i)
    v.pump(force=True)
    return ids, sent


def dup_world(case):
    """Five files deleted and c written over once (a big line), then a new copy and c seen again: the duplicate line."""
    plat, k, v, pa, dd, folder = world(case)
    C = os.path.join(pa, 'r24')
    P = {n: os.path.join(C, n) for n in ('a.txt', 'b.bin', 's1.txt', 's2.bin', 'g.txt', 'c.txt')}
    for n, p in P.items():
        cw.wr(p, (n * 50).encode())
    k.scan()
    k.tick()
    before = {n: sha(p) for n, p in P.items()}
    plat.clock += 60
    for n in ('a.txt', 'b.bin', 's1.txt', 's2.bin', 'g.txt'):
        os.remove(P[n])
    with open(P['c.txt'], 'wb') as f:
        f.write(b'c overwritten by the wreck')
    cw.ev(plat, k, *[(win.REMOVED, P[n]) for n in ('a.txt', 'b.bin', 's1.txt', 's2.bin', 'g.txt')], (win.MODIFIED, P['c.txt']))
    plat.clock += 2.3
    k.tick()                                     # ScriptKitty's copy after the burst: it holds the wrecked c.txt
    cw.ev(plat, k, (win.MODIFIED, P['c.txt']))  # the same write seen again
    v.pump(force=True)
    lines = [x for x in cw.diary(plat) if x['path'] == P['c.txt'] and x['op'] == 'change']
    return plat, k, v, pa, folder, P, before, lines


# ---- 1. the real lines of run 24's second wreck
def c_real():
    lines = [json.loads(ln) for ln in open(os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', 'e-diary-tail.jsonl'),
                                           encoding='utf-8-sig') if ln.strip().startswith('{')]
    by = {x['n']: x for x in lines}
    same = win.Views.same_write(by[179], by[183]) and win.Views.same_write(by[180], by[184])
    wreck = [x for x in lines if 174 <= x['n'] <= 185 and 'AppData' not in x['path']]
    gs = [win.Views.group_of_lines(run, False) for run in win.Views.fold(wreck)]
    m = moments.model({'ok': True, 'groups': gs}, max(g['t1'] for g in gs) + 20)
    ids = [i for mm in m['moments'] for o in mm['open'][:1] for i in o['ids']]
    t1 = {g['id']: g['t1'] for g in gs}
    newest_first = len(ids) >= 2 and all(t1[a] >= t1[b] for a, b in zip(ids, ids[1:]))
    return same and newest_first, 'lines 179/183 and 180/184 one write each: %s; the tap\'s ids %s (t1 %s)' % (
        same, ids, [round(t1[i] % 100, 2) for i in ids])


check('real_one_write_two_lines: on the VM\'s own lines, 179/183 and 180/184 are one write each, and the tap goes newest first', c_real)


# ---- 2. the tap over the duplicate
def c_tap_dup():
    plat, k, v, pa, folder, P, before, lines = dup_world('again-tap')
    ids, sent = tap(plat, v, pa, folder)
    wrong = [n for n in P if sha(P[n]) != before[n]]
    return len(lines) == 2 and not wrong, 'c.txt change lines %d; ids %s sent %s; not as before: %s' % (len(lines), ids, sent, wrong)


check('tap_puts_back_the_oldest: the tap over a wreck whose c.txt was written down twice: every file as before', c_tap_dup)


# ---- 3. the notebook's Undo on the duplicate line alone
def c_dup_alone():
    plat, k, v, pa, folder, P, before, lines = dup_world('again-alone')
    r = v.undo(pa, lines[1]['n'])
    return sha(P['c.txt']) == before['c.txt'], 'undo %d: %s; c.txt %s' % (lines[1]['n'], r.get('ok'), open(P['c.txt'], 'rb').read()[:30])


check('dup_line_alone_puts_back_before: the Undo of the later line alone writes c.txt as it was before the wreck', c_dup_alone)


# ---- 4. the notebook's Undo of the big line, then the later line's
def c_big_then_dup():
    plat, k, v, pa, folder, P, before, lines = dup_world('again-then')
    big = min(x['n'] for x in cw.diary(plat) if x['path'].startswith(os.path.join(pa, 'r24')) and x['op'] == 'delete')
    v.undo(pa, big)
    v.pump(force=True)
    counted = [g['undone'] for g in read_view(folder)['list']['groups'] if g['id'] == lines[1]['n']]
    r = v.undo(pa, lines[1]['n'])
    return counted == [True] and sha(P['c.txt']) == before['c.txt'], 'after the big line\'s Undo the later line counts as put back: %s; its own Undo then: %s; c.txt %s' % (
        counted, {x: r.get(x) for x in ('ok', 'nothing')}, open(P['c.txt'], 'rb').read()[:30])


check('big_then_dup_stays_back: after the big line\'s Undo the later line counts as put back, and its Undo writes nothing back', c_big_then_dup)


# ---- 5. a D: file put back is hers again, and her next wreck there is hers
def c_owner():
    plat, k, v, pa, dd, folder = world('again-owner')
    D = os.path.join(dd, 'proj', 'r24')
    P = {n: os.path.join(D, n) for n in ('da.txt', 'db.bin', 'dc.txt')}
    for n, p in P.items():
        cw.wr(p, (n * 40).encode())
    plat.person_ino = {os.stat(p).st_ino for p in P.values()}      # hers: she wrote them
    k.scan()
    k.tick()
    before = {n: sha(p) for n, p in P.items()}
    plat.clock += 60
    os.remove(P['da.txt'])
    with open(P['db.bin'], 'r+b') as f:
        f.write(b'WRECKED')
    cw.ev(plat, k, (win.REMOVED, P['da.txt']), (win.MODIFIED, P['db.bin']))
    v.pump(force=True)
    first = min(x['n'] for x in cw.diary(plat) if x['path'] == P['da.txt'])
    v.undo(pa, first)
    owners = {n: plat.owner_of(P[n]) for n in ('da.txt', 'db.bin')}
    cw.ev(plat, k, (win.ADDED, P['da.txt']), (win.MODIFIED, P['db.bin']))    # the put-back's own writes, as Windows tells them
    last = max(x['n'] for x in cw.diary(plat))
    plat.clock += 120
    k.tick()
    plat.clock += 60
    os.remove(P['da.txt'])
    with open(P['db.bin'], 'r+b') as f:
        f.write(b'AGAIN')
    cw.ev(plat, k, (win.REMOVED, P['da.txt']), (win.MODIFIED, P['db.bin']))
    v.pump(force=True)
    seen = json.dumps(read_view(folder)['list'])
    again = [x for x in cw.diary(plat) if x['n'] > last and x['path'] in (P['da.txt'], P['db.bin'])]
    r = v.undo(pa, min(x['n'] for x in again))
    wrong = [n for n in P if sha(P[n]) != before[n]]
    mine = all(o == cw.SID_A for o in owners.values())
    return mine and all(x.get('owner') == cw.SID_A for x in again) and not wrong, (
        'owners after the first Undo %s; the second wreck\'s lines owned by %s; her Undo %s; not as before: %s' % (
            owners, [x.get('owner') for x in again], {x: r.get(x) for x in ('ok', 'say')}, wrong))


check('put_back_is_hers_again: a D: file put back is owned by her again; her next wreck there is hers and her Undo takes it', c_owner)


# ---- 6. a copy after a put-back: the version put back can itself be put back after the next edit in place
def c_copy_after_back():
    plat, k, v, pa, dd, folder = world('again-copy')
    f = os.path.join(dd, 'proj', 'r24', 'db.bin')
    cw.wr(f, b'D' * 4000)
    plat.person_ino = {os.stat(f).st_ino}
    k.scan()
    k.tick()
    before = sha(f)

    def edit(what):
        with open(f, 'r+b') as h:
            h.seek(100)
            h.write(what)
        cw.ev(plat, k, (win.MODIFIED, f))
        v.pump(force=True)
        return max(x['n'] for x in cw.diary(plat) if x['path'] == f)

    plat.clock += 60
    n1 = edit(b'FIRST WRECK')
    plat.clock += k.cfg.interval + 1
    k.tick()                                   # the copy after the first wreck (it holds the wrecked db.bin)
    v.undo(pa, n1)
    cw.ev(plat, k, (win.MODIFIED, f))         # the put-back's own write, as Windows tells it
    back1 = sha(f) == before
    copies_then = len(k.reg.ours(plat.volume_of(f)))
    plat.clock += k.cfg.interval + 1
    k.tick()                                   # quiet: no change of the person's; a copy is due after the put-back
    made = len(k.reg.ours(plat.volume_of(f))) - copies_then
    plat.clock += 60
    n2 = edit(b'SECOND WRECK')
    r = v.undo(pa, n2)
    return back1 and sha(f) == before, 'first Undo back: %s; copies made in the quiet minute after it: %d; second Undo %s; db.bin as before: %s' % (
        back1, made, {x: r.get(x) for x in ('ok', 'say')} if r.get('ok') else [y.get('why') for y in r.get('not_restored') or []], sha(f) == before)


check('copy_after_put_back: a D: file put back, then edited in place again: its Undo puts back the version put back', c_copy_after_back)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
