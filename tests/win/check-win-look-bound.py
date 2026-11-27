#!/usr/bin/env python3
"""Windows service: a look at Windows' list of copies gives up instead of holding the loop for minutes (round 9,
finding 202 of real Windows run 26, its cause found in run 27).

Run 26: after `sk undo`, the diary was not written for about 3.5 minutes; the lines then came with their own event times.
Run 27 on VM 118 (0.2.690 from 4142534, the trace on: trace.on in the state folder; sandbox/winrec/README.md (209),
run-27/h-trace*.txt, h-procs.txt): the loop's `list` step began at 03:42:33.849 and every one-second stack sample after it
sat in Platform.list_shadows -> _ps -> subprocess.run; the look's PowerShell (started 03:42:33, the script
'$m = @{}; Get-CimInstance Win32_Volume ... Get-CimInstance Win32_ShadowCopy ...') had used 2.9 s of CPU at 03:46:19 and
had not answered; two copies over C:\\Users\\dev\\r27\\x\\x.txt at 03:42:52 and 03:43:01 had no line all that time. The
loop waits for each look, and every PowerShell call was allowed 300 s; Get-CimInstance itself has no time limit.
Now (skd/win.py): each of the look's two CIM queries is asked with -OperationTimeoutSec LOOK_CIM_SECS and -ErrorAction Stop,
and the look's PowerShell is stopped at LOOK_TIMEOUT (40 s); one that gave up reads as a list that could not be read (None),
which every caller already takes as "judge nothing gone, delete nothing".

REAL: skd/win.py Platform.list_shadows and Platform._ps (the PowerShell itself replaced, see STAND-IN).
STAND-IN: powershell.exe: subprocess.run is wrapped so that a PowerShell call runs `sleep 20` (a look that does not answer)
with the timeout the code gave; the script and the timeout are recorded. LOOK_TIMEOUT is set to 2 s for the timing check
(its own value is checked apart).
Checks:
 look_timeout_bounded: the look is given a timeout of at most 60 s (this tree: LOOK_TIMEOUT 40; before: 300).
 look_gives_up: a look whose PowerShell does not answer returns None within LOOK_TIMEOUT + 3 s (before: it waited the
   whole 20 s of the stand-in, and on the VM 300 s, then returned an empty list).
 cim_queries_bounded: both Get-CimInstance queries in the look carry -OperationTimeoutSec and -ErrorAction Stop.
 other_calls_unchanged: a copy's create (Invoke-CimMethod) still gets the 300 s it had.
CONTROL: tests/win-look-bound-control-20261123.txt (this file in a tree of the parent 786502d, whose skd/win.py is the blob of 4142534: 1 ok 3 FAIL)."""
import importlib.util, os, re, subprocess, sys, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('skwin_lookbound', os.path.join(ROOT, 'skd', 'win.py'))
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


calls = []
REAL_POPEN = subprocess.Popen
real_ps = win.Platform._ps


class FakePopen(REAL_POPEN):     # run 28: _ps uses Popen (its own bounded kill), not subprocess.run
    def __init__(self, cmd, *a, **kw):
        if isinstance(cmd, list) and cmd and cmd[0] == 'powershell.exe':
            kw.pop('env', None)
            cmd = ['sleep', '20']
        super().__init__(cmd, *a, **kw)


def rec_ps(script, vol=None, timeout=300):
    calls.append({'script': script, 'timeout': timeout})
    return real_ps(script, vol, timeout=timeout)


def fake_run(cmd, *a, **kw):     # the parent's _ps (subprocess.run), recorded the same way
    if isinstance(cmd, list) and cmd and cmd[0] == 'powershell.exe':
        calls.append({'script': cmd[-1], 'timeout': kw.get('timeout')})
        kw.pop('env', None)
        return subprocess.run(['sleep', '20'], *a, **kw)
    return subprocess.run(cmd, *a, **kw)


win.subprocess = type(sys)('subprocess_standin')
win.subprocess.__dict__.update({k: getattr(subprocess, k) for k in dir(subprocess) if not k.startswith('__')})
win.subprocess.Popen = FakePopen
if 'subprocess.Popen(' in open(os.path.join(ROOT, 'skd', 'win.py'), encoding='utf-8').read().split('def _ps(', 1)[1].split('def create_shadow', 1)[0]:
    win.Platform._ps = staticmethod(rec_ps)
else:
    win.subprocess.run = fake_run
own = getattr(win, 'LOOK_TIMEOUT', None)
if own is not None:
    win.LOOK_TIMEOUT = 2.0
P = win.Platform()
t0 = time.time()
got = P.list_shadows('C:\\')
secs = time.time() - t0
look = calls[-1] if calls else {}
check('look_timeout_bounded: the look\'s PowerShell is given at most 60 s (LOOK_TIMEOUT %s; timeout given %s with it set to 2)'
      % (own, look.get('timeout')), own is not None and own <= 60 and look.get('timeout') == 2.0)
check('look_gives_up: a look whose PowerShell does not answer returns None within LOOK_TIMEOUT + 3 s (took %.1f s, gave %r)'
      % (secs, got if got is None else 'a list of %d' % len(got)), got is None and secs <= 5.0)
qs = re.findall(r'Get-CimInstance [^|]*', look.get('script', ''))
check('cim_queries_bounded: both Get-CimInstance queries carry -OperationTimeoutSec and -ErrorAction Stop (%s)' % qs,
      len(qs) == 2 and all('-OperationTimeoutSec' in q and '-ErrorAction Stop' in q for q in qs))
calls.clear()
win.Platform._ps = staticmethod(lambda script, vol=None, timeout=300: (calls.append({'script': script, 'timeout': timeout})
                                                                        or subprocess.CompletedProcess([], 0, '', '')))
P.create_shadow('C:\\')
check('other_calls_unchanged: a copy\'s create still gets 300 s (%s)' % [c['timeout'] for c in calls],
      [c['timeout'] for c in calls] == [300])
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
