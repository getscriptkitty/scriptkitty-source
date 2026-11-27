#!/usr/bin/env python3
"""Windows service: a go-back never says "put back: 0, not put back: 0" with exit 0 over a diary that does not hold the wreck.

Break case 9 on VM 118 (11-26, inbox 054b88 and 8581f4, from-pi/vm118-case9-loggrep.txt): 20,100 files made, a bookmark,
rmdir /s /q, then `sk back mN`: "put back: 0 file(s); not put back: 0", rc 0, 20,100 missing. The diary was minutes behind
its own queue (the deletes of a cleanup from 15:47 were still being written at 15:55), so the go-back read a diary that had
no line for the wreck yet (Mythos W1), and files made and deleted before the loop reached them got no line at all (W2).

REAL: skd/win.py Keeper (handle, _seen, _gone, the new Lag / write_progress / caught), Cli.back_to / mark / status,
Views.back_ask, on tests/win/check-win.py's fake platform (a fake volume, fake shadow copies as copies of it).
STAND-IN: the service's queue is a queue.Queue filled by the check (the watcher thread's job); the service's heartbeat
thread is a thread here that writes progress.json the way heartbeat_loop does.
Checks:
 back_refuses_behind: the service is behind (the wreck's REMOVED events are queued, not handled): sk back refuses, exit 3,
   says how far behind, puts nothing back, leaves the files as they are.
 back_after_catch_up: the same go-back once the service has handled its queue: every file back, exit 0.
 as_written: --as-written while behind: it goes back with what is written down, says NOT CHECKED, exit 3 (never 0).
 silent_service: progress.json older than PROGRESS_STALE: refuses, exit 3, says the service has not reported.
 status_says_behind: sk status says how far behind the service is.
 window_refuses_behind: the window's go-back runs inside the service: from the loop's own pass it first writes down what
   is queued from before the press and then puts the file back; asked between a tick's steps it refuses and says why.
 unseen_from_mark_copy (case 9 shape): files made, the bookmark's shadow copy, then rmdir; the loop reaches the files'
   ADDED only after they are gone: each gets a create and a delete line kept by that copy, and the go-back puts every one
   back with its bytes, exit 0.
 unseen_no_copy: the same with no shadow copy after the files were made: each one named NOT PUT BACK, exit 1.
 unseen_made_after: files made after the time and deleted before the loop reached them: left alone, not named, exit 0.
 unseen_changed_after_copy: a file written again after the copy and before the delete: named, not put back from the
   older copy.
 short_lived_quiet: a file made and deleted in a blink and reached at once (no lag) still gets no line, as before.
CONTROL: main before this branch (BASE) puts back 0 with exit 0 in back_refuses_behind and unseen_from_mark_copy.
"""
import importlib.util, json, os, queue, subprocess, sys, tempfile, threading, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin_gap', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, need = cw.win, cw.mk, cw.wr, cw.rd, cw.need
BASE = os.environ.get('SK_GAP_BASE', 'c7a3384')   # main before this branch
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok    ' + name, flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e), flush=True)
        fail_n[0] += 1


class Heart:
    """The service's heartbeat thread, as heartbeat_loop: progress.json every 0.1 s, the fake clock moving on."""
    def __init__(self, plat, svc):
        self.plat, self.svc, self.stop = plat, svc, threading.Event()

    def __enter__(self):
        def run():
            while not self.stop.is_set():
                self.plat.clock += 0.5
                self.svc.write_progress()
                time.sleep(0.05)
        self.svc.write_progress()
        self.th = threading.Thread(target=run, daemon=True)
        self.th.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.th.join()


def files_world(mod, case, n=10):
    plat, k, cli, root, out, vol = mk(case) if mod is win else old_mk(mod, case)
    fs = [os.path.join(root, 'c9', 'd%02d' % (i // 5), 'f%03d.txt' % i) for i in range(n)]
    for i, f in enumerate(fs):
        wr(f, b'file %d\n' % i * 20)
    return plat, k, cli, root, out, vol, fs


def wreck(fs):
    import shutil
    shutil.rmtree(os.path.dirname(os.path.dirname(fs[0])))


def c_back_refuses_behind():
    plat, svc, _, root, out, vol, fs = files_world(win, 'gap-behind')
    svc.scan()
    svc.tick()
    plat.clock += 60
    T = plat.now()
    plat.clock += 5
    wreck(fs)
    t = plat.now()
    q = queue.Queue()
    for f in fs:
        q.put((win.REMOVED, f, t))
    svc.lag.q = q
    said = []
    cli = win.Cli(win.Keeper(plat, svc.cfg), say=said.append)
    old = win.BACK_WAIT
    win.BACK_WAIT = 1.5
    try:
        with Heart(plat, svc):
            rc = cli.back_to(T)
    finally:
        win.BACK_WAIT = old
    text = '\n'.join(said)
    need(rc == 3, 'exit %s, wanted 3: %s' % (rc, text))
    need('Nothing was put back' in text and 'behind' in text and 'the %d it has not written down' % len(fs) in text, text)
    need(all(rd(f) is None for f in fs), 'something was put back while it refused')
    need(not any(x.startswith('put back: ') for x in said), 'a counts line was said: %s' % text)
    # then the service catches up: the same go-back puts every file back
    batch = []
    while not q.empty():
        batch.append(q.get())
    svc.lag.start(batch)
    svc.handle(batch)
    svc.lag.done()
    said.clear()
    cli = win.Cli(win.Keeper(plat, svc.cfg), say=said.append)
    with Heart(plat, svc):
        rc = cli.back_to(T)
    need(rc == 0 and all(rd(f) == b'file %d\n' % i * 20 for i, f in enumerate(fs)), 'after catch-up: exit %s, %s' % (rc, said))


def c_as_written():
    plat, svc, _, root, out, vol, fs = files_world(win, 'gap-aswritten')
    svc.scan()
    svc.tick()        # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    plat.clock += 60
    T = plat.now()
    plat.clock += 5
    os.remove(fs[0])
    svc.handle([(win.REMOVED, fs[0], plat.now())])     # written down
    os.remove(fs[1])
    q = queue.Queue()
    q.put((win.REMOVED, fs[1], plat.now()))           # not yet
    svc.lag.q = q
    said = []
    cli = win.Cli(win.Keeper(plat, svc.cfg), say=said.append)
    old = win.BACK_WAIT
    win.BACK_WAIT = 1.0
    try:
        with Heart(plat, svc):
            rc = cli.back_to(T, as_written=True)
    finally:
        win.BACK_WAIT = old
    text = '\n'.join(said)
    # with the service's first copy there, the look for files lost with no line (name every loss) finds fs[1], the
    # delete not written down yet, and names it: a NOT PUT BACK, so exit 1 (a problem outranks exit 3, as on main)
    need(rc == 1 and 'NOT CHECKED' in text and '--as-written' in text and rd(fs[0]) is not None
         and any(x.startswith('NOT PUT BACK: ' + fs[1]) for x in said), 'exit %s: %s' % (rc, text))


def c_silent_service():
    plat, svc, _, root, out, vol, fs = files_world(win, 'gap-silent')
    svc.scan()
    T = plat.now()
    svc.write_progress()
    p = svc.progress_file()
    j = json.load(open(p))
    j['wall'] = time.time() - 600
    json.dump(j, open(p, 'w'))
    said = []
    old = win.BACK_WAIT
    win.BACK_WAIT = 0.5
    try:
        rc = win.Cli(win.Keeper(plat, svc.cfg), say=said.append).back_to(T)
    finally:
        win.BACK_WAIT = old
    need(rc == 3 and 'has not reported' in '\n'.join(said), 'exit %s: %s' % (rc, said))


def c_status_says_behind():
    plat, svc, _, root, out, vol, fs = files_world(win, 'gap-status')
    svc.scan()
    plat.clock += 100
    q = queue.Queue()
    q.put((win.REMOVED, fs[0], plat.now() - 90))
    svc.lag.q = q
    svc.write_progress()
    said = []
    win.Cli(win.Keeper(plat, svc.cfg), say=said.append).status()
    line = [x for x in said if x.startswith('Writing down changes:')]
    need(line and 'behind' in line[0] and '1 not written down' in line[0], 'status: %s' % said)


def c_window_refuses_behind():
    plat, svc, _, root, out, vol, fs = files_world(win, 'gap-window')
    svc.scan()
    svc.tick()        # the service's first copy (gate R2, 11-27: with no copy of ours a go-back ends NOT CHECKED, 1)
    plat.clock += 60
    T = plat.now()
    plat.clock += 10
    os.remove(fs[0])
    q = queue.Queue()
    q.put((win.REMOVED, fs[0], plat.now() - 8))
    svc.lag.q = q
    with svc.beat.step('snapshot'), svc.beat.step('goback'):        # asked between a tick's steps: it cannot catch up here
        r = win.Views(svc).back_ask(root, {'cmd': 'back', 't': T})
    need(r.get('ok') is False and 'Nothing was put back' in r.get('say', '') and 'behind' in r.get('say', ''), 'reply: %s' % r)
    need(rd(fs[0]) is None and q.qsize() == 1, 'it put back or handled the queue between a tick\'s steps')
    with svc.beat.step('goback'):                                     # asked from the loop's own pass: it catches up first
        r = win.Views(svc).back_ask(root, {'cmd': 'back', 't': T})
    need(r.get('ok') is not False and rd(fs[0]) is not None and q.qsize() == 0, 'after catching up: %s %r' % (r, rd(fs[0])))


def unseen(mod, case, copy=True, made_after=False, write_after=False):
    """Files made, the service behind (it has not reached their ADDED yet), a bookmark with its shadow copy, then the wreck;
    the loop reaches the ADDEDs and REMOVEDs only after the files are gone. -> (rc, said, files, plat)"""
    plat, k, cli, root, out, vol, fs = files_world(mod, case + ('-old' if mod is not win else ''), n=0)
    k.scan()
    k.tick()
    plat.clock += 60
    if made_after:
        T = plat.now()
        plat.clock += 5
    fs = [os.path.join(root, 'c9', 'd%02d' % (i // 5), 'f%03d.txt' % i) for i in range(10)]
    t_add = plat.now()
    for i, f in enumerate(fs):
        wr(f, b'file %d\n' % i * 20)
    plat.clock += 5
    if copy:
        k.make_copy(vol)                    # the bookmark's copy (Cli.mark makes one of each volume)
    plat.clock += 1
    if not made_after:
        T = plat.now()
    plat.clock += 5
    t_w = None
    if write_after:
        wr(fs[0], b'written again after the copy\n')
        t_w = plat.now()
    plat.clock += 5
    wreck(fs)
    t_del = plat.now()
    evs = [(win.ADDED, os.path.dirname(os.path.dirname(fs[0])), t_add)]
    evs += [(win.ADDED, os.path.dirname(f), t_add) for f in fs[::5]]
    evs += [(win.ADDED, f, t_add) for f in fs] + [(win.MODIFIED, f, t_add) for f in fs]
    if t_w:
        evs.append((win.MODIFIED, fs[0], t_w))
    evs += [(win.REMOVED, f, t_del) for f in fs] + [(win.REMOVED, os.path.dirname(f), t_del) for f in fs[::5]]
    evs.append((win.REMOVED, os.path.dirname(os.path.dirname(fs[0])), t_del))
    plat.clock += 30
    k.handle(evs)                           # handled late: every file is already gone
    plat.clock += 5
    said = []
    rc = mod.Cli(k, say=said.append).back_to(T)
    return rc, said, fs, k


def c_unseen_from_mark_copy():
    rc, said, fs, k = unseen(win, 'gap-unseen')
    back = [i for i, f in enumerate(fs) if rd(f) == b'file %d\n' % i * 20]
    need(rc == 0 and len(back) == len(fs), 'exit %s, back %d of %d: %s' % (rc, len(back), len(fs), said))
    lines = [x for x in k.diary.read() if x.get('unseen')]
    need(len([x for x in lines if x['op'] == 'delete' and x['kept'].get('how') == 'shadow']) == len(fs),
         'not one delete line kept by the copy per file: %s' % lines[:3])


def c_unseen_no_copy():
    rc, said, fs, k = unseen(win, 'gap-nocopy', copy=False)
    text = '\n'.join(said)
    named = [f for f in fs if any(('NOT PUT BACK' in x and f in x) for x in said)]
    need(rc == 1 and len(named) == len(fs) and 'behind' in text, 'exit %s, named %d: %s' % (rc, len(named), text[:600]))


def c_unseen_made_after():
    rc, said, fs, k = unseen(win, 'gap-madeafter', made_after=True)
    text = '\n'.join(said)
    need(rc == 0 and not any(f in text for f in fs) and all(rd(f) is None for f in fs), 'exit %s: %s' % (rc, text[:600]))


def c_unseen_changed_after_copy():
    rc, said, fs, k = unseen(win, 'gap-wrote', write_after=True)
    need(rc == 1 and any('NOT PUT BACK' in x and fs[0] in x for x in said) and rd(fs[0]) is None,
         'exit %s, %r: %s' % (rc, rd(fs[0]), said))
    need(all(rd(f) is not None for f in fs[1:]), 'the others did not come back: %s' % said)


def c_short_lived_quiet():
    plat, k, cli, root, out, vol, fs = files_world(win, 'gap-blink', n=0)
    k.scan()
    n0 = len(k.diary.read())
    f = os.path.join(root, 'blink.tmp')
    k.handle([(win.ADDED, f, plat.now()), (win.REMOVED, f, plat.now())])     # reached at once, already gone
    need(len(k.diary.read()) == n0 and not k.unseen, 'a file made and deleted in a blink got lines: %s' % k.diary.read()[n0:])


def c_made_after_words():
    """The other half of check-win.py's c_inexact (late-wording, head 3be4f8): a file MADE after the last shadow copy, then
    changed in place after the time, gets the neutral words, never 'a program wrote to it'."""
    plat, k, cli, root, out, vol, fs = files_world(win, 'gap-madewords', n=0)
    k.scan()
    k.tick()
    plat.clock += 10
    f = os.path.join(root, 'made.txt')
    wr(f, b'v0')
    k.handle([(win.ADDED, f, plat.now())])
    plat.clock += 10
    T = plat.now()
    plat.clock += 10
    with open(f, 'r+b') as h:
        h.write(b'v1')
    os.utime(f, ns=(2 * 10 ** 18, 2 * 10 ** 18))
    k.handle([(win.MODIFIED, f, plat.now())])
    rc = cli.back_to(T)
    need(rc == 1 and rd(f) == b'v1', 'exit %s, %r: %s' % (rc, rd(f), out))
    need(any('was made after the last shadow copy' in x and f in x for x in out), 'made-after words not said: %s' % out)
    need(not any('a program wrote to it' in x for x in out), 'a made file called written by a program: %s' % out)


def old_win():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % BASE], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read %s:skd/win.py: %s' % (BASE, t.stderr[:200]))
    d = tempfile.mkdtemp(prefix='sk-oldwin-gap-')
    p = os.path.join(d, 'win_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old_gap', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def old_mk(m, case):
    plat, k, cli, root, out, vol = mk(case)
    # the old module on the same fake: check-win.py's Fake, with the old Platform under it
    Old = type('OldFake', (m.Platform,), {kk: vv for kk, vv in cw.Fake.__dict__.items() if kk not in ('__dict__', '__weakref__')})
    p2 = Old(plat.vol, plat._state, plat.shadir)
    k2 = m.Keeper(p2, m.Config(roots=k.cfg.roots, state=k.cfg.state))
    return p2, k2, m.Cli(k2, say=out.append), root, out, vol


def c_control_old():
    m = old_win()
    plat, k, _, root, out, vol, fs = files_world(m, 'gap-behind-old')
    k.scan()
    k.tick()
    plat.clock += 60
    T = plat.now()
    plat.clock += 5
    wreck(fs)
    said = []
    rc = m.Cli(m.Keeper(plat, k.cfg), say=said.append).back_to(T)
    need(rc == 0 and said and said[0].startswith('put back: 0 file(s); not put back: 0'),
         'CONTROL W1: the old go-back did not say 0 and 0 with exit 0: %s %s' % (rc, said))
    rc, said, fs, k = unseen(m, 'gap-unseen')
    need(rc == 0 and all(rd(f) is None for f in fs) and not any('NOT PUT BACK' in x for x in said),
         'CONTROL W2: the old go-back was not silent over the 10 missing files: %s %s' % (rc, said))


CHECKS = [('back_refuses_behind, then back_after_catch_up', c_back_refuses_behind),
          ('as_written: goes back with what is written, NOT CHECKED; the delete not written down yet is named (exit 1)', c_as_written),
          ('silent_service: an old progress.json refuses the go-back', c_silent_service),
          ('status_says_behind', c_status_says_behind),
          ('window_refuses_behind', c_window_refuses_behind),
          ('unseen_from_mark_copy (case 9 shape): every file back from the bookmark\'s copy', c_unseen_from_mark_copy),
          ('unseen_no_copy: each file named, exit 1', c_unseen_no_copy),
          ('unseen_made_after: left alone, not named', c_unseen_made_after),
          ('unseen_changed_after_copy: named, not put back from the older copy', c_unseen_changed_after_copy),
          ('short_lived_quiet: a file made and deleted in a blink, reached at once, still gets no line', c_short_lived_quiet),
          ('made_after_words: a file made after the last copy gets the neutral words (c_inexact\'s other half)', c_made_after_words),
          ('CONTROL: %s says 0 and 0 with exit 0 in both shapes' % BASE, c_control_old)]

if __name__ == '__main__':
    for name, fn in CHECKS:
        check(name, fn)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)
