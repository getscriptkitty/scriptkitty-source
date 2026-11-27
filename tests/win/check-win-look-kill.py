#!/usr/bin/env python3
"""Windows service: a look that is stopped at LOOK_TIMEOUT holds the loop no longer than LOOK_TIMEOUT + KILL_GRACE, even when
something the PowerShell started still holds its output pipe (round 11, real Windows run 28 on VM 118).

Run 27 (sandbox/winrec/README.md (209)): with LOOK_TIMEOUT 40 s (62dc113) one look took 46.227 s, and before it a look ran to
317.953 s with a 300 s limit. Python's subprocess.run, on a timeout, kills the process it started and then waits, with NO
limit, for the output pipes to close. Whatever else holds those pipes (a program the PowerShell started, which inherited
them) keeps the loop waiting after the kill. Run 28 measured this on Windows (run-28/b-lookkill*.txt).
Now (skd/win.py Platform._ps): on a timeout the PowerShell and what it started are stopped (taskkill /T /F, on Windows), the
pipes are waited for at most KILL_GRACE seconds, and then left (the reader threads are daemon threads); TimeoutExpired is
raised as before, so list_shadows still gives None (a look that could not be read).

REAL: skd/win.py Platform.list_shadows and Platform._ps (subprocess.Popen itself is the Pi's).
STAND-IN: powershell.exe: a PowerShell call runs `sh -c 'sleep 20 & wait'` on the Pi: the shell is what is killed, its
child `sleep 20` keeps the output pipe open for 20 s (as a program started by the PowerShell would on Windows). taskkill does
not exist on the Pi: the tree kill falls back to killing the shell only, so the pipe stays held and the bound must come from
not waiting on it. subprocess.run: its Windows branch (kill, then communicate() with no limit), because on POSIX run only
waits for the killed process and would not show the wait. LOOK_TIMEOUT is set to 2 s.
Checks:
 look_bounded_with_held_pipe: list_shadows returns None within LOOK_TIMEOUT + KILL_GRACE + 1 s (before: it waited the
   20 s the child held the pipe).
 kill_grace_small: KILL_GRACE is set and at most 10 s.
 normal_answer_kept: a PowerShell call that answers in time still gives its stdout, stderr and exit code (a look's lines).
CONTROL: tests/win-look-kill-control-20261123.txt (this file in a tree of the parent: FAIL)."""
import importlib.util, os, subprocess, sys, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('skwin_lookkill', os.path.join(ROOT, 'skd', 'win.py'))
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


REAL_POPEN = subprocess.Popen
STAND_IN = ["sh", "-c", "sleep 20 & wait"]


class FakePopen(REAL_POPEN):
    def __init__(self, cmd, *a, **kw):
        if isinstance(cmd, list) and cmd and cmd[0] == 'powershell.exe':
            kw.pop('env', None)
            cmd = STAND_IN
        super().__init__(cmd, *a, **kw)


def run_as_on_windows(*popenargs, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    # CPython's subprocess.run with its Windows branch taken (Lib/subprocess.py, 3.8 to 3.13): on a timeout, kill() and then
    # communicate() with no timeout, which waits for the pipes to close; on POSIX run only waits for the process.
    if capture_output:
        kwargs['stdout'] = subprocess.PIPE
        kwargs['stderr'] = subprocess.PIPE
    with FakePopen(*popenargs, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            exc.stdout, exc.stderr = process.communicate()
            raise
        retcode = process.poll()
    return subprocess.CompletedProcess(process.args, retcode, stdout, stderr)


win.subprocess.Popen = FakePopen
win.subprocess.run = run_as_on_windows
win.LOOK_TIMEOUT = 2.0
grace = getattr(win, 'KILL_GRACE', None)
P = win.Platform()
t0 = time.time()
got = P.list_shadows('C:\\')
secs = time.time() - t0
limit = 2.0 + (grace if isinstance(grace, (int, float)) else 0) + 1.0
check('look_bounded_with_held_pipe: a look stopped at LOOK_TIMEOUT (2 s) whose output pipe a child still holds returns None '
      'within LOOK_TIMEOUT + KILL_GRACE + 1 s = %.1f s (took %.1f s, gave %r)'
      % (limit, secs, got if got is None else 'a list of %d' % len(got)), got is None and secs <= limit and secs < 15)
check('kill_grace_small: KILL_GRACE is set and at most 10 s (%r)' % (grace,),
      isinstance(grace, (int, float)) and 0 < grace <= 10)
STAND_IN[:] = ['sh', '-c', "echo 'id1|dev1|\\\\?\\Volume{a}\\|C:|133000000000000000'; echo warn >&2; exit 0"]
p = P._ps('anything', timeout=10)
check('normal_answer_kept: an answer in time keeps stdout, stderr and the exit code (%r, %r, %r)'
      % (p.stdout, p.stderr, p.returncode),
      p.returncode == 0 and p.stdout.startswith('id1|dev1|') and p.stderr.strip() == 'warn')
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
