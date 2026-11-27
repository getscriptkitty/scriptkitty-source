<#
rename-over-regress.ps1: the regression gate for the rename-over access-denied bug.
Run f9ccfd on 0.2.724 (VM 118, 11-24): 33 of 100 agent rename-overs failed with access denied (MoveFileEx error 5), all 0-30 ms after
the write. This replays exactly those 100: race-existing.ps1 -Mode replace with its defaults (50 files on C:, 50 on D:, 10 per delay
of 0, 3, 10, 30, 100 ms, each overwritten in place, then the replacement renamed over it with MoveFileEx REPLACE_EXISTING, one call,
never retried), as many rounds as -Rounds, each round its own tag.

PASS only if, in every round: 100 of 100 MoveFileEx calls succeeded, no write failed, and every file now holds exactly its
replacement (SHA-256 from the manifest; no .new left behind). Anything else is FAIL. Exit 0 on PASS, 1 on FAIL, 2 if it could not run.
Run as dev (no administrator), with ScriptKitty installed and its service running (the bug needs the service watching):
    powershell -NoProfile -ExecutionPolicy Bypass -File rename-over-regress.ps1 [-Rounds 1] [-Race <path to race-existing.ps1>]
#>
param([int]$Rounds = 1, [string]$Race = '', [string]$Work = 'C:\ProgramData\sk-test', [string]$TagBase = 'rog',
      [int]$WaitSeconds = 150)
$ErrorActionPreference = 'Stop'
if (-not $Race) {
    foreach ($c in @((Join-Path $PSScriptRoot 'race-existing.ps1'), (Join-Path $PSScriptRoot '..\..\sandbox\winrec\race-existing.ps1'))) {
        if (Test-Path -LiteralPath $c) { $Race = $c; break } }
}
if (-not $Race -or -not (Test-Path -LiteralPath $Race)) { Write-Host 'GATE ERROR: race-existing.ps1 not found (-Race)'; exit 2 }
# ScriptKitty runs as the scheduled task ScriptKitty (SYSTEM). A person who cannot read the task's state is told so; a state
#  that reads anything but Running stops the gate, since with nothing watching it would pass without testing anything.
$task = $null; try { $task = Get-ScheduledTask -TaskName ScriptKitty -ErrorAction Stop } catch { }
if ($task -and $task.State -ne 'Running') { Write-Host "GATE ERROR: the ScriptKitty task is $($task.State), not Running, so this would not test anything"; exit 2 }
if (-not $task) { Write-Host '[gate] note: could not read the ScriptKitty task state from here; make sure it is running' }
$sha = [System.Security.Cryptography.SHA256]::Create()
$stamp = Get-Date -Format 'MMddHHmmss'
$total = 0; $okMoves = 0; $badAll = New-Object System.Collections.ArrayList
for ($r = 1; $r -le $Rounds; $r++) {
    $tag = "$TagBase$stamp" + "r$r"
    & $Race -Mode replace -ReplaceTag $tag -Work $Work -WaitSeconds $WaitSeconds | Out-Host
    $man = Import-Csv -LiteralPath (Join-Path $Work "$tag-manifest.csv")
    $res = Import-Csv -LiteralPath (Join-Path $Work "$tag-result.csv")
    if ($res.Count -ne 100 -or $man.Count -ne 100) { Write-Host "GATE ERROR: round $r made $($man.Count) files / $($res.Count) results, not 100"; exit 2 }
    $denied = 0; $other = 0; $wrong = 0
    foreach ($x in $res) {
        $total++
        $m = $man | Where-Object { $_.Path -eq $x.Path }
        $why = @()
        if ($x.WriteError) { $why += "write: $($x.WriteError)" }
        if ($x.DeleteError) { $why += $x.DeleteError; if ($x.DeleteError -match 'error 5$') { $denied++ } else { $other++ } } else { $okMoves++ }
        if (Test-Path -LiteralPath ($x.Path + '.new')) { $why += '.new left behind' }
        $now = if (Test-Path -LiteralPath $x.Path) { ([BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($x.Path)))).Replace('-', '').ToLower() } else { 'missing' }
        if ($now -ne $m.Sha256Repl) { $why += "content is not the replacement ($now)"; $wrong++ }
        if ($why.Count) { [void]$badAll.Add(("round {0} {1} D{2} #{3}: {4}" -f $r, $x.Vol, $x.DelayMs, $x.Index, ($why -join '; '))) }
    }
    Write-Host ("[gate] round {0} ({1}): {2} of 100 rename-overs ok, {3} access denied, {4} other errors, {5} with the wrong content" -f $r, $tag, (100 - $denied - $other), $denied, $other, $wrong)
}
$badAll | Select-Object -First 40 | ForEach-Object { Write-Host "[gate] bad: $_" }
if ($badAll.Count -eq 0) { Write-Host ("GATE PASS: {0} of {1} rename-overs ok, every file holds its replacement" -f $okMoves, $total); exit 0 }
Write-Host ("GATE FAIL: {0} of {1} rename-overs ok; {2} files bad" -f $okMoves, $total, $badAll.Count); exit 1
