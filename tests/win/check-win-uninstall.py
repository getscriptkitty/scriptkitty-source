#!/usr/bin/env python3
"""n16 (real run 9, README finding 95): the uninstall failed with exit 1 while the ScriptKitty window was open, because that
window (an Edge app window) held C:\\Program Files\\ScriptKitty\\ui. The fix, both ends:
  a) the window does not hold the install folder: ui/window.py starts Edge in a working folder outside it and with a profile
     folder of its own (--user-data-dir=<LOCALAPPDATA>\\ScriptKitty\\edge-window);
  b) uninstall.ps1 closes exactly that window first (the Edge processes whose command line names that profile folder, never
     another Edge window), then removes the files; if something still holds them it says so in plain words, not PowerShell's.
The uninstall's own PowerShell (the text between the markers in packaging/install-win.ps1) is run in pwsh on the Pi with
fakes for Get-CimInstance, Stop-Process, Remove-Item and Write-Host. Nothing here touches Windows.
Run: python3 tests/win/check-win-uninstall.py"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
PS1 = os.path.join(ROOT, 'packaging', 'install-win.ps1')
OLD_COMMIT = 'b9552a2'          # main before the fix (the build real run 9 used, 0.2.438, had the same uninstall)


def need(cond, msg):
    if not cond:
        raise AssertionError(msg)


def body_of(text):
    return text.split("$SK_UNINSTALL = @'", 1)[1].split("\n'@", 1)[0]


def new_parts():
    b = body_of(open(PS1, encoding='utf-8').read())
    win = b.split('# ---- the window', 1)[1].split('# ---- end the window', 1)[0]
    rm = 'if (Test-Path $dir) {' + b.split('\nif (Test-Path $dir) {', 1)[1].split("\nWrite-Host 'ScriptKitty is stopped", 1)[0]
    need('Remove-SkFolder' in rm, 'the removal block was not found in uninstall.ps1')
    return win, rm


def old_parts():
    try:
        t = subprocess.run(['git', '-C', ROOT, 'show', '%s:packaging/install-win.ps1' % OLD_COMMIT],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise AssertionError('CONTROL could not read the old uninstall from git (%s): a missing result, not a pass' % e)
    need(t.returncode == 0, 'CONTROL could not read the old uninstall from git: %s' % t.stderr.strip()[:200])
    b = body_of(t.stdout)
    rm = 'if (Test-Path $dir) {' + b.split('\nif (Test-Path $dir) {', 1)[1].split("\nWrite-Host 'ScriptKitty is stopped", 1)[0]
    return '', rm


OURS = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --user-data-dir=C:\Users\anna\AppData\Local\ScriptKitty\edge-window --no-first-run --app=http://127.0.0.1:50123/s/abc'
OURS_CHILD = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --type=renderer --user-data-dir=C:\Users\anna\AppData\Local\ScriptKitty\edge-window --lang=en-US'
PERSON = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --profile-directory=Default'
PERSON_CHILD = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --type=renderer --user-data-dir=C:\Users\anna\AppData\Local\Microsoft\Edge\User Data'
PERSON_APP = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --app=https://outlook.office.com/mail'
PERSON_SK_NAME = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" https://example.com/ScriptKitty/edge-window-review'
OLD_STYLE = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --app=http://127.0.0.1:50123/s/abc'

FAKES = r'''
$ErrorActionPreference = 'Stop'
$dir = 'C:\Program Files\ScriptKitty'
$KeepCmd = $false
$global:procs = @(%(procs)s)
$global:holders = @(%(holders)s)        # pids that hold the ui folder; 'other' = something that never goes
function Say($t) { [Console]::Out.WriteLine($t) }
function Get-CimInstance {
    [CmdletBinding()] param([Parameter(Position=0)]$ClassName, $Filter)
    $n = $Filter -replace "^Name='(.*)'$", '$1'
    $global:procs | Where-Object { $_.Name -eq $n }
}
function Stop-Process {
    [CmdletBinding()] param($Id, [switch]$Force)
    Say ("STOP " + $Id)
    $global:procs = @($global:procs | Where-Object { $_.ProcessId -ne $Id })
    $global:holders = @($global:holders | Where-Object { $_ -ne [string]$Id })
}
function Start-Sleep { [CmdletBinding()] param($Seconds, $Milliseconds) }
function Test-Path { [CmdletBinding()] param($LiteralPath, [Parameter(Position=0)]$P) $true }
function Get-ChildItem { [CmdletBinding()] param($LiteralPath, [switch]$Force) [pscustomobject]@{ Name = 'ui' } }
function Remove-Item {
    [CmdletBinding()] param([Parameter(ValueFromPipeline=$true)]$InputObject, $LiteralPath, [switch]$Recurse, [switch]$Force)
    process {
        Say "REMOVE"
        if ($global:holders.Count) {
            throw ("Cannot remove item $dir\ui: The process cannot access the file because it is being used by another process.")
        }
        Say "REMOVED"
    }
}
function Write-Host { [CmdletBinding()] param([Parameter(Position=0)]$Object) Say ("SAY " + $Object) }
$PSStyle.OutputRendering = 'PlainText'
'''


def proc(pid, cmd):
    return "[pscustomobject]@{ ProcessId = %d; Name = 'msedge.exe'; CommandLine = '%s' }" % (pid, cmd.replace("'", "''"))


def run(parts, procs, holders, mutate=None):
    """Run the uninstall's window and removal parts under the fakes. -> (rc, [lines])"""
    pw = shutil.which('pwsh')
    need(pw, 'pwsh is not installed on this machine: the check cannot run (a missing result, not a pass)')
    win, rm = parts
    code = FAKES % {'procs': ', '.join(proc(p, c) for p, c in procs),
                    'holders': ', '.join("'%s'" % h for h in holders)} + '#' + win + '\n' + rm + '\nexit 0\n'
    if mutate:
        code = mutate(code)
    d = tempfile.mkdtemp(prefix='sk-unin-')
    try:
        f = os.path.join(d, 'u.ps1')
        with open(f, 'w', encoding='utf-8') as fh:
            fh.write(code)
        p = subprocess.run([pw, '-NoProfile', '-NonInteractive', '-File', f], capture_output=True, text=True, timeout=120,
                           env=dict(os.environ, NO_COLOR='1', TERM='dumb'))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return p.returncode, (p.stdout + p.stderr).splitlines()


PEOPLE = [(21, PERSON), (22, PERSON_CHILD), (23, PERSON_APP), (24, PERSON_SK_NAME)]


def stopped(lines):
    return [int(x.split()[1]) for x in lines if x.startswith('STOP ')]


def c_uninstall_closes_the_window_first():
    """The ScriptKitty window (its Edge browser and child process, named by its own profile folder) holds ui\\: it is closed
    before the files are removed, the removal passes, and none of the person's own Edge processes is stopped (a normal
    window, its child, an Outlook app window, a page whose address merely contains the profile folder's name)."""
    rc, out = run(new_parts(), [(11, OURS), (12, OURS_CHILD)] + PEOPLE, ['11'])
    st = stopped(out)
    need(rc == 0, 'the uninstall failed: rc %s %r' % (rc, out))
    need(sorted(st) == [11, 12], 'stopped %r (want only 11 and 12, ScriptKitty\'s window)' % st)
    first_rm = next((i for i, x in enumerate(out) if x == 'REMOVE'), None)
    need(first_rm is not None and all(out.index('STOP %d' % p) < first_rm for p in (11, 12)), 'not closed first: %r' % out)
    need('REMOVED' in out and 'SAY The ScriptKitty window was closed first.' in out, 'said: %r' % out)
    # no window open: nothing stopped, nothing said about a window, the files go
    rc, out = run(new_parts(), PEOPLE, [])
    need(rc == 0 and stopped(out) == [] and 'REMOVED' in out and not any('window' in x for x in out), 'no window: %r' % out)
    # something else holds the folder (an older ScriptKitty's window with no profile of its own, here): never closed; the
    # uninstall stops with exit 1 and says in plain words what to do, not PowerShell's own error
    rc, out = run(new_parts(), [(31, OLD_STYLE)] + PEOPLE, ['other'])
    said = [x[4:] for x in out if x.startswith('SAY ')]
    need(rc == 1, 'held folder: rc %s %r' % (rc, out))
    need(stopped(out) == [], 'an Edge process that is not ScriptKitty\'s own window was stopped: %r' % stopped(out))
    need('A ScriptKitty window is still open in Microsoft Edge.' in said and any('run this uninstall again' in x or x == 'uninstall again.' for x in said),
         'the words: %r' % said)
    need(not any('Remove-Item' in x or 'being used by another process' in x for x in out), 'PowerShell\'s own error shown: %r' % out)
    need(all(len(x) <= 70 for x in said if x != r'C:\Program Files\ScriptKitty'), 'a line over 70: %r' % said)
    rc, out = run(new_parts(), PEOPLE, ['other'])
    said = [x[4:] for x in out if x.startswith('SAY ')]
    need(rc == 1 and stopped(out) == [] and any('Close any ScriptKitty window' in x for x in said), 'held, no old window: %r' % out)
    # the window's own side: Edge gets its own profile folder and a working folder outside the install folder
    w = open(os.path.join(ROOT, 'ui', 'window.py'), encoding='utf-8').read()
    need('"--user-data-dir=" + (profile or edge_profile())' in w and 'EDGE_PROFILE = "edge-window"' in w, 'window.py: no own profile')
    need('cwd=here' in w and 'os.chdir(here)' in w, 'window.py: Edge is still started in the install folder')
    need('cwd=os.path.expanduser("~")' in open(os.path.join(ROOT, 'ui', 'win_tray.py'), encoding='utf-8').read(),
         'win_tray.py: the window is still started in the install folder')
    sys.path.insert(0, os.path.join(ROOT, 'ui'))
    import window
    cmd = window.app_window_command('http://127.0.0.1:1/s/x', 'win32', edge='C:\\E\\msedge.exe', profile='C:\\U\\ScriptKitty\\edge-window')
    need(re.fullmatch(r'\*--user-data-dir=\*(.*)\*', "*--user-data-dir=*\\ScriptKitty\\edge-window*") and
         any(a.startswith('--user-data-dir=') and a.endswith('\\ScriptKitty\\edge-window') for a in cmd),
         'the profile folder the window gets is not the one uninstall.ps1 looks for: %r' % cmd)


def c_control_old_uninstall_fails_with_the_window_open():
    """CONTROL: the uninstall before the fix, under the same fakes with the window open, fails with PowerShell's raw error (as
    real run 9 did, twice), so the check above can tell the two apart."""
    rc, out = run(old_parts(), [(11, OURS), (12, OURS_CHILD)] + PEOPLE, ['11'])
    need(rc != 0 and any('being used by another process' in x for x in out) and 'REMOVED' not in out,
         'CONTROL: the old uninstall did not fail with the window open: rc %s %r' % (rc, out[-6:]))


def c_control_a_wide_match_is_caught():
    """CONTROL: an uninstall that closes every Edge process (as the run 9 tester had to by hand) fails the check."""
    rc, out = run(new_parts(), [(11, OURS), (12, OURS_CHILD)] + PEOPLE, ['11'],
                  mutate=lambda c: c.replace("'*--user-data-dir=*\\ScriptKitty\\edge-window*'", "'*'"))
    st = stopped(out)
    need(any(p in st for p in (21, 22, 23, 24)), 'CONTROL: the wide match stopped only %r: the check would not see it' % st)


CHECKS = [('n16 (run 9 finding 95): the uninstall closes ScriptKitty\'s own window first (by its profile folder), never the person\'s Edge; '
           'a folder still in use is said in plain words', c_uninstall_closes_the_window_first),
          ('CONTROL: the old uninstall fails with PowerShell\'s raw error under the same fakes', c_control_old_uninstall_fails_with_the_window_open),
          ('CONTROL: a match on every Edge process is caught', c_control_a_wide_match_is_caught)]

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
