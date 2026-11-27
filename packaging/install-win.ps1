# ScriptKitty for Windows: install, or remove with -Uninstall.  NOT TESTED as a one-line install on Windows.
#   One line, in PowerShell (Windows asks for administrator rights itself):
#       irm <where it is published>/install-win.ps1 | iex
#   From a checkout, in an administrator PowerShell:  .\packaging\install-win.ps1
#   To remove:  sk uninstall     (or: .\install-win.ps1 -Uninstall)
# Needs nothing installed first: a clean Windows has no Python for all users (LTSC has no Store or winget either),
# and the Store stub or a per-user Python cannot be run by SYSTEM. ScriptKitty then brings its own private copy:
# python.org's embeddable package, pinned, checked against the SHA256 python.org publishes for it (read 13 Nov 2026),
# unpacked under its own folder. Nothing else on the machine is changed by it. Offline: put the zip next to this script.
# Written to run through Invoke-Expression too: everything is inside one function, nothing calls exit (that would
# close the person's window), and a failure is a thrown sentence.
param([switch]$Uninstall, [string]$BundleDir = '')

# Filled by packaging/bundle.sh for the one-line install; empty: win.py and ui\ are taken from this checkout.
# $SK_ZIP_B64 is a .zip holding win.py at its top and the ui\ folder; $SK_ZIP_SHA is its SHA256.
$SK_URL     = ''
$SK_ZIP_B64 = ''
$SK_ZIP_SHA = ''

$SK_UNINSTALL = @'
param([switch]$KeepCmd)    # sk.cmd passes this: it is the file cmd is still running, so it deletes itself last
$ErrorActionPreference = 'Stop'
$task = 'ScriptKitty'
$dir  = Join-Path $env:ProgramFiles 'ScriptKitty'
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $self = Join-Path $dir 'uninstall.ps1'
    Start-Process powershell -Verb RunAs -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', $self)
    return
}
Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Remove-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'ScriptKitty' -ErrorAction SilentlyContinue
# ---- cloud engine (sk cloud ...): its task and the CA copy the agent reads. Held keys and kept copies stay (below).
Stop-ScheduledTask -TaskName 'ScriptKittyCloud' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'ScriptKittyCloud' -Confirm:$false -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path $env:ProgramData 'ScriptKitty-ca') -Recurse -Force -ErrorAction SilentlyContinue
# ---- end cloud engine
# the cat and the window of every signed-in user: they run from the folder that is about to go
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like ('*' + $dir + '\ui\*') } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# ---- the window (run 9 finding 95): ScriptKitty's window is an Edge app window with a profile folder of its own
# (ui\window.py: --user-data-dir=<LOCALAPPDATA>\ScriptKitty\edge-window). Only the Edge processes whose command line
# names that folder are closed; the person's own Edge windows are never touched. An Edge window of an older ScriptKitty
# (no profile of its own) is only named if the folder stays in use, never closed.
function Get-SkWindow {
    @(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*--user-data-dir=*\ScriptKitty\edge-window*' })
}
function Close-SkWindow {
    $w = Get-SkWindow
    foreach ($p in $w) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    if ($w.Count) { Start-Sleep -Seconds 1 }
    $w.Count
}
function Remove-SkFolder {
    param([string]$Path, [switch]$KeepCmd)
    for ($try = 1; $try -le 5; $try++) {
        try {
            if ($KeepCmd) {
                Get-ChildItem -LiteralPath $Path -Force | Where-Object { $_.Name -ne 'sk.cmd' } |
                    Remove-Item -Recurse -Force -ErrorAction Stop
            } else { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop }
            return $true
        } catch {
            [void](Close-SkWindow)
            Start-Sleep -Seconds 2
        }
    }
    $false
}
$closed = Close-SkWindow
if ($closed) { Write-Host 'The ScriptKitty window was closed first.' }
# ---- end the window
# ScriptKitty's own copies of the drives (examiner finding 7): only the ones its own list names, one by one by id, never a
# restore point or another program's copy; no list, or a list it cannot read: nothing is removed and that is said.
# The service is stopped above, so it makes no new copy meanwhile; this runs before the folder with win.py goes.
$skc = Join-Path $dir 'sk.cmd'
if (Test-Path -LiteralPath $skc) {
    try { & $skc remove-copies | ForEach-Object { Write-Host $_ } }
    catch {
        Write-Host "ScriptKitty's own copies of your drives were not removed:"
        Write-Host $_.Exception.Message
    }
    $global:LASTEXITCODE = 0
} else {
    Write-Host "ScriptKitty's own copies of your drives were not removed:"
    Write-Host "its program files are already gone."
}
$mp = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$np = (($mp -split ';') | Where-Object { $_ -and ($_ -ne $dir) }) -join ';'
if ($np -ne $mp) { [Environment]::SetEnvironmentVariable('Path', $np, 'Machine') }
if (Test-Path $dir) {
    if (-not (Remove-SkFolder -Path $dir -KeepCmd:$KeepCmd)) {
        $old = @(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like '*--app=http://127.0.0.1:*' })
        Write-Host 'Some of ScriptKitty''s program files could not be removed:'
        Write-Host 'another program still has them open.'
        if ($old.Count) {
            Write-Host 'A ScriptKitty window is still open in Microsoft Edge.'
            Write-Host 'Close it and every other Edge window, then run this'
            Write-Host 'uninstall again.'
        } else {
            Write-Host 'Close any ScriptKitty window, and any program showing'
            Write-Host 'a file from that folder, then run this uninstall again.'
        }
        Write-Host 'The folder is:'
        Write-Host $dir
        # exit code 1 for the uninstaller (and sk.cmd) that ran this file; never an exit under iex (the one-line
        # uninstall runs this text with no file), which would close the person's PowerShell window
        if ($PSCommandPath) { exit 1 } else { return }
    }
}
Write-Host 'ScriptKitty is stopped and removed.'
Write-Host 'Left in place on purpose: the diary and state in'
Write-Host 'C:\ProgramData\ScriptKitty and the kept old versions in'
Write-Host '<drive>:\.scriptkitty. They hold deleted data; remove them'
Write-Host 'by hand when sure.'
Write-Host 'The cloud engine left its held keys and kept copies in'
Write-Host 'C:\ProgramData\ScriptKitty\cloud (same reason).'
'@

function Install-ScriptKitty {
    param([switch]$Uninstall)
    $ErrorActionPreference = 'Stop'
    $task = 'ScriptKitty'
    $dir  = Join-Path $env:ProgramFiles 'ScriptKitty'
    $here = $PSScriptRoot
    # BEGIN offline setup (packaging/win-installer): the .exe unpacks the pinned Python zip next to this script and passes
    # that folder as -BundleDir, so the Python step below takes it from there instead of downloading. Nothing else differs.
    if ($BundleDir) { $here = $BundleDir }
    # END offline setup

    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        if ($PSCommandPath) {
            $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', $PSCommandPath)
            if ($Uninstall) { $a += '-Uninstall' }
        } elseif ($SK_URL) {
            $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', "irm '$SK_URL' | iex")
        } else {
            throw 'Run this from an administrator PowerShell. Nothing was changed.'
        }
        Write-Host 'ScriptKitty needs administrator rights; Windows will ask, and it goes on in a new window.'
        Start-Process powershell -Verb RunAs -ArgumentList $a
        return
    }

    if ($Uninstall) {
        & ([scriptblock]::Create($SK_UNINSTALL))
        return
    }

    # 1. win.py and ui\, before anything is changed.
    $tmp = Join-Path $env:TEMP ('scriptkitty-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    try {
        $srcpy = Join-Path $tmp 'win.py'
        $srcui = $null
        if ($SK_ZIP_B64) {
            $skzip = Join-Path $tmp 'sk.zip'
            [IO.File]::WriteAllBytes($skzip, [Convert]::FromBase64String($SK_ZIP_B64))
            if ((Get-FileHash -Algorithm SHA256 -LiteralPath $skzip).Hash -ne $SK_ZIP_SHA.ToUpper()) {
                throw 'The program inside this installer is damaged (its SHA256 does not match). Download it again. Nothing was changed.'
            }
            $pkg = Join-Path $tmp 'pkg'
            Expand-Archive -LiteralPath $skzip -DestinationPath $pkg -Force
            if (-not (Test-Path -LiteralPath (Join-Path $pkg 'win.py'))) { throw 'The installer holds no win.py. Nothing was changed.' }
            Copy-Item -LiteralPath (Join-Path $pkg 'win.py') -Destination $srcpy -Force
            if (Test-Path -LiteralPath (Join-Path $pkg 'ui')) { $srcui = Join-Path $pkg 'ui' }
        } else {
            $found = $null
            if ($here) {
                foreach ($cand in (Join-Path $here 'win.py'), (Join-Path $here '..\skd\win.py')) {
                    if (Test-Path -LiteralPath $cand) { $found = $cand; break }
                }
                foreach ($cand in (Join-Path $here '..\ui'), (Join-Path $here 'ui')) {
                    if (Test-Path -LiteralPath (Join-Path $cand 'tray.py')) { $srcui = $cand; break }
                }
            }
            if (-not $found) { throw 'win.py was not found inside this installer or next to it. Nothing was changed.' }
            Copy-Item -LiteralPath $found -Destination $srcpy -Force
        }

        # 2. Python: one for all users if there is one, else ScriptKitty's own.
        $PYVER = '3.13.17'
        $PYZIP = "python-$PYVER-embed-amd64.zip"
        $PYSHA = '9E35319BFFEDAB8B36AD44D8F377CB4F1733BCEC257A0B6D04D94F01486DDB38'
        $py = $null
        foreach ($name in 'python.exe', 'py.exe') {
            $c = Get-Command $name -ErrorAction SilentlyContinue
            if ($c -and $c.Source -notlike '*\WindowsApps\*' -and $c.Source -notlike "$env:SystemDrive\Users\*") { $py = $c.Source; break }
        }
        if ($py) {
            # A py.exe left behind by a removed Python says "Unable to create process"; quietly use our own then.
            $ver = $null
            try { $ver = & $py -c 'import sys; print(sys.version_info[0])' 2>$null } catch { $ver = $null }
            if ($ver -ne '3') { $py = $null }
        }
        $own = Join-Path $dir 'python\python.exe'
        if (-not $py -and (Test-Path -LiteralPath $own)) { $py = $own }
        if (-not $py) {
            $zip = $null
            if ($here -and (Test-Path -LiteralPath (Join-Path $here $PYZIP))) { $zip = Join-Path $here $PYZIP }
            if (-not $zip) {
                $zip = Join-Path $tmp $PYZIP
                Write-Host "Getting Python $PYVER (embeddable, 11 MB) from python.org for ScriptKitty's own use..."
                $ProgressPreference = 'SilentlyContinue'
                [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri "https://www.python.org/ftp/python/$PYVER/$PYZIP" -OutFile $zip
                } catch {
                    throw "Could not download Python from python.org ($($_.Exception.Message)). Put $PYZIP next to this script and run it again. Nothing was changed."
                }
            }
            if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -ne $PYSHA) {
                throw "$zip is not the Python package it should be (its SHA256 does not match). Nothing was changed."
            }
            New-Item -ItemType Directory -Force -Path (Join-Path $dir 'python') | Out-Null
            Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $dir 'python') -Force
            $py = $own
        }
        $ver = & $py -c 'import sys, ctypes, json, queue, msvcrt; print(sys.version_info[0])'
        if ($ver -ne '3') { throw "$py does not run as Python 3 with ctypes. Nothing else was changed." }
        # pythonw.exe (no console window) sits next to the python.exe that is really used; py.exe is only a launcher
        $real = ((& $py -c 'import sys; print(sys.executable)') | Out-String).Trim()
        $pyw = Join-Path (Split-Path -Parent $real) 'pythonw.exe'
        if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $real }

        # 3. Put it in place.
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Copy-Item -LiteralPath $srcpy -Destination (Join-Path $dir 'win.py') -Force
        # ---- cloud engine (sk cloud ...): its two files go beside win.py. A missing one only means no cloud engine.
        Stop-ScheduledTask -TaskName 'ScriptKittyCloud' -ErrorAction SilentlyContinue
        foreach ($f in 'cloud.py', 'cloudcert.py') {
            $cs = $null
            foreach ($cand in @($(if ($pkg) { Join-Path $pkg $f }), $(if ($here) { Join-Path $here $f }), $(if ($here) { Join-Path $here "..\skd\$f" }))) {
                if ($cand -and (Test-Path -LiteralPath $cand)) { $cs = $cand; break }
            }
            if ($cs) { Copy-Item -LiteralPath $cs -Destination (Join-Path $dir $f) -Force }
        }
        if (Get-ScheduledTask -TaskName 'ScriptKittyCloud' -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName 'ScriptKittyCloud' }
        # ---- end cloud engine
        Set-Content -LiteralPath (Join-Path $dir 'uninstall.ps1') -Encoding UTF8 -Value $SK_UNINSTALL
        # The window and the cat. An old cat still running is stopped first: it runs from this folder.
        Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like ('*' + $dir + '\ui\*') } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        # and ScriptKitty's own window (its own Edge profile, ui\window.py), which may hold ui\ open: never another Edge
        Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like '*--user-data-dir=*\ScriptKitty\edge-window*' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        $uidir = Join-Path $dir 'ui'
        if ($srcui) {
            if (Test-Path -LiteralPath $uidir) { Remove-Item -LiteralPath $uidir -Recurse -Force }
            Copy-Item -LiteralPath $srcui -Destination $uidir -Recurse -Force
            Get-ChildItem -LiteralPath $uidir -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        }
        # cmd reads a batch file line by line as it runs it, so a sk.cmd deleted while it runs ends with "sk.cmd: The
        # system cannot find the path specified". For `sk uninstall`: uninstall.ps1 -KeepCmd removes everything else,
        # then `(goto) 2>nul` ends this batch context (cmd reads no more of the file) and the rest of that line, now run
        # by cmd itself, deletes sk.cmd and the empty folder. The %~f0 and %~dp0 are expanded when the line is parsed.
        # When the .ps1 could not remove the folder (exit 1: a file still in use, run 9 finding 95), sk.cmd stays, so
        # `sk uninstall` can be run again.
        Set-Content -LiteralPath (Join-Path $dir 'sk.cmd') -Encoding ASCII -Value @(
            '@if /i "%~1"=="uninstall" goto sk_uninstall',
            ('@"{0}" "%~dp0win.py" %*' -f $py),
            '@exit /b %errorlevel%',
            ':sk_uninstall',
            '@powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" -KeepCmd',
            '@if errorlevel 1 exit /b 1',
            '@(goto) 2>nul & del /q "%~f0" & rmdir "%~dp0" 2>nul')
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }

    $mp = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    if (-not (($mp -split ';') -contains $dir)) {
        [Environment]::SetEnvironmentVariable('Path', ($mp.TrimEnd(';') + ';' + $dir), 'Machine')
    }

    # 4. Start it.
    $action    = New-ScheduledTaskAction -Execute $py -Argument ('"{0}" serve' -f (Join-Path $dir 'win.py'))
    $trigger   = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue      # an older copy may be running: the new win.py must be
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description 'ScriptKitty: diary of file changes, keeps old versions' -Force | Out-Null
    Start-ScheduledTask -TaskName $task

    # 5. The cat, for everyone who signs in. (pythonw.exe: no console window.)
    $trayPy = Join-Path $dir 'ui\tray.py'
    $cat = $false
    if (Test-Path -LiteralPath $trayPy) {
        $runKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
        New-ItemProperty -Path $runKey -Name 'ScriptKitty' -PropertyType String -Force `
            -Value ('"{0}" "{1}"' -f $pyw, $trayPy) | Out-Null
        # Start it now for whoever is sitting at the machine, WITHOUT our administrator rights: a one-time task
        # that runs as that person, limited, then goes away. Any trouble here only means the cat waits for sign-in.
        try {
            $who = (Get-CimInstance Win32_ComputerSystem).UserName
            if ($who) {
                $once = 'ScriptKitty-cat-once'
                $oa = New-ScheduledTaskAction -Execute $pyw -Argument ('"{0}"' -f $trayPy)
                $op = New-ScheduledTaskPrincipal -UserId $who -LogonType Interactive -RunLevel Limited
                Register-ScheduledTask -TaskName $once -Action $oa -Principal $op -Force | Out-Null
                Start-ScheduledTask -TaskName $once
                Start-Sleep -Seconds 3
                Unregister-ScheduledTask -TaskName $once -Confirm:$false -ErrorAction SilentlyContinue
                $cat = $true
            }
        } catch {
            Unregister-ScheduledTask -TaskName 'ScriptKitty-cat-once' -Confirm:$false -ErrorAction SilentlyContinue
        }
    }

    Write-Host "Installed to $dir and started as SYSTEM. Use: sk status | list | mark | undo N | back 10m"
    if (Test-Path -LiteralPath $trayPy) {
        if ($cat) { Write-Host 'The cat is in the notification area (click the ^ if it is hidden). Double-click it for the window, or: sk window' }
        else { Write-Host 'The cat appears at the next sign-in. For the window now: sk window' }
    } else {
        Write-Host 'The window was not installed (no ui folder came with this installer); sk works.'
    }
    Write-Host '(open a new terminal so the PATH change shows up; sk uninstall removes it)'
    Write-Host 'This is a prototype. Do not install it on a machine you care about.'
}

Install-ScriptKitty -Uninstall:$Uninstall
