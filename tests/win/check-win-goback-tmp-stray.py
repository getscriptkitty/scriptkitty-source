#!/usr/bin/env python3
"""Windows: a go-back stopped part way leaves its own `.sk-back-<name>-<mark>` file in the person's folder (the Windows
twin of the hosted Mac's f027786.txt.sk-tmp-22533, mac-worst-1204, 4 Dec). Cli._restore writes the old version beside
the file and renames it over the file; a stop between the two (the process killed) leaves the temporary file, and only a
later go-back to the SAME bookmark that reaches the SAME file used to drop it.

What this measures, through skd/win.py's own go-back (Cli.undo, Cli._do, Cli._restore) and sweep_at_start:
  stopped   a go-back in a child process is killed (SIGKILL) at its rename, so the real _restore leaves its real
            `.sk-back-` file; then an undo of a DIFFERENT change (so a different bookmark) in a fresh Keeper: the leftover
            is removed and the reply says how many.
  start     the same stop, then the service's start (sweep_at_start, the first thing serve() does).
Look-alikes the person made, planted before the second go-back, which must stay byte-for-byte:
  pattern   `.sk-back-c.txt` (no mark), `.sk-back-c.txt-07`, `sk-back-c.txt-3`, `.sk-back-c.txt-3.bak`
  link      `.sk-back-d.txt-3`, a symbolic link to the person's own d.txt (the link and d.txt stay)
  live      a `.sk-back-c.txt-5` while another go-back that wrote down this folder is running (its record names a
            running `sleep`): nothing is removed then, since the name holds no PID.
FAKES: check-win.py's Fake platform on Linux (a symbolic link stands in for a Windows reparse point; pid_running's
POSIX branch, not OpenProcess). SUBSTITUTED: the stop is a SIGKILL placed by patching the rename in the child."""
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, ev, need = cw.win, cw.mk, cw.wr, cw.rd, cw.ev, cw.need


def lines(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def ours(root):
    return sorted(n for n in os.listdir(root) if n.startswith('.sk-back-') and n[-1:].isdigit())


def world(case):
    """a.txt and b.txt seen, then both changed: the world and the two change lines' n."""
    plat, k, cli, root, out, vol = mk(case)
    a, b = os.path.join(root, 'a.txt'), os.path.join(root, 'b.txt')
    wr(a, b'A-ORIGINAL')
    wr(b, b'B-ORIGINAL')
    k.scan()
    k.tick()
    plat.clock += 120
    for p, data in ((a, b'A-CHANGED!'), (b, b'B-CHANGED!')):
        with open(p, 'r+b') as f:
            f.write(data)
        ev(plat, k, (win.MODIFIED, p))
    ns = {p: [x for x in lines(plat) if x['op'] == 'change' and x['path'] == p][-1]['n'] for p in (a, b)}
    plat.clock += 5
    return plat, k, cli, root, a, b, ns


def stopped_goback(cli, n):
    """An undo in a child, killed at its rename over the file. -> (child pid, killed by SIGKILL)."""
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        def die(*x, **kw):
            os.kill(os.getpid(), signal.SIGKILL)
        cli.plat.replace = die
        try:
            cli.undo(n)
        finally:
            os._exit(3)
    _, st = os.waitpid(pid, 0)
    return pid, os.WIFSIGNALED(st) and os.WTERMSIG(st) == signal.SIGKILL


def fresh(k):
    out = []
    k2 = win.Keeper(k.plat, k.cfg)
    return k2, win.Cli(k2, say=out.append), out


def lookalikes(root):
    made = {}
    for n in ('.sk-back-c.txt', '.sk-back-c.txt-07', 'sk-back-c.txt-3', '.sk-back-c.txt-3.bak'):
        made[n] = os.path.join(root, n)
        wr(made[n], ('a person file named %s' % n).encode())
    d = os.path.join(root, 'd.txt')
    wr(d, b'the person own d.txt')
    made['d.txt'] = d
    made['.sk-back-d.txt-3'] = os.path.join(root, '.sk-back-d.txt-3')
    os.symlink(d, made['.sk-back-d.txt-3'])
    return made, {k: (os.readlink(v) if os.path.islink(v) else rd(v)) for k, v in made.items()}


def c_stopped():
    plat, k, cli, root, a, b, ns = world('tmp-stray-stopped')
    cpid, killed = stopped_goback(cli, ns[a])
    had = ours(root)
    need(killed and had, 'the stop did not leave a temporary file (killed %s; %s)' % (killed, had))
    made, before = lookalikes(root)
    k2, cli2, out = fresh(k)
    plat.clock += 30
    cli2.undo(ns[b])
    need(rd(b) == b'B-ORIGINAL', 'b.txt not put back: %r' % rd(b))
    still = [n for n in had if os.path.lexists(os.path.join(root, n))]
    need(not still, 'the stopped go-back left %s, still there after the next go-back: %s' % (had, still))
    need(any("removed 1 temporary file of ScriptKitty's own" in str(x) for x in out),
         'the reply does not say what was removed: %s' % [x for x in out if 'temporary' in str(x)])
    for n, p in made.items():
        now = os.readlink(p) if os.path.islink(p) else rd(p)
        need(os.path.lexists(p) and now == before[n], 'a person file %s was touched' % n)
    rec = [x for x in os.listdir(plat.state_dir()) if x.startswith('goback-places')]
    need(not rec, 'records left in the state folder: %s' % rec)


def c_start():
    plat, k, cli, root, a, b, ns = world('tmp-stray-start')
    cpid, killed = stopped_goback(cli, ns[a])
    had = ours(root)
    fn = getattr(win, 'sweep_at_start', None)
    n = fn(plat) if fn else 0
    need(killed and had and not ours(root), 'at the start: before %s, after %s, removed %s' % (had, ours(root), n))


def c_live_goback_blocks():
    plat, k, cli, root, a, b, ns = world('tmp-stray-live')
    sleeper = subprocess.Popen(['sleep', '120'])
    try:
        rec = os.path.join(plat.state_dir(), 'goback-places-%d.json' % sleeper.pid)
        with open(rec, 'w') as f:
            json.dump({'dirs': [root]}, f)
        p = os.path.join(root, '.sk-back-c.txt-5')
        wr(p, b'being written by the other go-back')
        out = []
        cli2 = win.Cli(k, say=out.append)
        cli2.undo(ns[b])
        fn = getattr(win, 'sweep_at_start', None)
        if fn:
            fn(plat)
        need(rd(p) == b'being written by the other go-back', 'a running go-back\'s file was removed')
        need(os.path.exists(rec), 'a running go-back\'s record was removed')
    finally:
        sleeper.kill()
        sleeper.wait()


def c_start_trace():
    """win-proofs 4 Dec (VM 118): with the trace on, no goback-leftovers-removed line at any start, because serve()
    swept before it opened the trace file.  The order in serve(), then the line itself once the trace is open."""
    import inspect
    src = inspect.getsource(win.serve)
    i, j = src.find('trace_start('), src.find('sweep_at_start(')
    need(0 <= i < j, 'serve() sweeps before it opens the trace, so the sweep\'s line is lost (trace_start at %d, sweep at %d)' % (i, j))
    plat, k, cli, root, a, b, ns = world('tmp-stray-trace')
    cpid, killed = stopped_goback(cli, ns[a])
    tp = os.path.join(plat.state_dir(), 'trace-row.jsonl')
    os.environ['SK_TRACE'] = tp
    try:
        win.trace_start(None)
        win.sweep_at_start(plat)
    finally:
        fh, win._TRACE['fh'] = win._TRACE['fh'], None
        if fh:
            fh.close()
        os.environ.pop('SK_TRACE', None)
    lines = [json.loads(l) for l in open(tp)] if os.path.exists(tp) else []
    need(killed and any(e.get('w') == 'goback-leftovers-removed' and e.get('n', 0) >= 1 for e in lines),
         'no goback-leftovers-removed line: %s' % [e.get('w') for e in lines][:8])


CHECKS = [('stopped go-back: its .sk-back- file is removed by the next go-back, said; look-alikes and a link stay', c_stopped),
          ('stopped go-back: its .sk-back- file is removed at the service start', c_start),
          ('another go-back running: its file and its record stay', c_live_goback_blocks),
          ('the start sweep\'s trace line is written (the trace is open first)', c_start_trace)]

if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, str(e)[:300]))
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
