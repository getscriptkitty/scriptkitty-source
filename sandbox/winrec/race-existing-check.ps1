<#
Item 11 race, the check (a STANDING CASE, every real run: tests\win\real-next.md). It reads BOTH modes of race-existing.ps1: the delete set
(Tag race2) and the replace set (Tag race2r), whichever manifests exist in <Work>, and writes one <Tag>-check.txt (race2-check.txt) with a
table and a `MODE delete:` / `MODE replace:` result line for each. Run as dev (an ordinary PowerShell; hashes run as dev, as in finding 37) AFTER race-existing.ps1:
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\ProgramData\sk-test\race-existing-check.ps1
For each of the 100 files of a set: can ScriptKitty give back the ORIGINAL content, and does its SHA-256 equal the one recorded before the
overwrite? It uses the window's own local server as dev (the window must be openable: this starts `sk window` when none runs),
the same calls the notebook makes:
  state 0: the hash of every file now (delete set: all ABSENT; replace set: all REPLACED, the replacement's hash).
  phase 1, "undo of its line": POST api/undo for every list group of the person that holds a path under \<Tag>\ (or has no common folder).
  state 1: every file hashed again. A file whose hash equals the original here came back by an undo of its line.
  phase 2, "back to the mark": for the files still not original, POST api/back with the bookmark (or, when the run had no mark, the
  time T0) from <Tag>-meta.json. State 2: hashed again. Original here and not before = came back by the go-back.
Every file ends as exactly one of: ORIGINAL (hash equal), REPLACED (the replacement's bytes: nothing was put back), JUNK (it came back as the overwritten content: the link points at the file that
was overwritten in place), OTHER (a file with some other hash), ABSENT. Output, a table per volume and D, goes to <Tag>-check.txt and the
screen. The window's token URL is never printed. Per mode it prints "MODE <mode>: ALL ORIGINAL: ..." or "MODE <mode>: LOSS: n of 100 ...", then one line for both; it does not say PASS: read the table.
One go-back serves both sets, so run race-existing.ps1 with -Mode both (one T0); two separate runs have two T0s and the go-back to the earlier one also undoes the later set.
#>
param([string]$Tag = 'race2', [string]$ReplaceTag = 'race2r', [string]$Work = 'C:\ProgramData\sk-test', [int]$MaxUndos = 150,
      [string]$FakeUrl = '')       # FakeUrl: only so the script can be tried on the Pi against a stand-in window server
$ErrorActionPreference = 'Continue'
# the sets present: a manifest for the tag; its mode from the meta file (a run-4 era meta has none: delete)
$sets = New-Object System.Collections.ArrayList
foreach ($t in $Tag, $ReplaceTag) {
    $mf = Join-Path $Work "$t-manifest.csv"
    if (-not (Test-Path -LiteralPath $mf)) { Write-Host "no $t-manifest.csv: that mode was not run"; continue }
    $meta = Get-Content (Join-Path $Work "$t-meta.json") -Raw | ConvertFrom-Json
    $mode = if ($meta.mode) { [string]$meta.mode } else { 'delete' }
    [void]$sets.Add([pscustomobject]@{ Tag = $t; Mode = $mode; Man = @(Import-Csv $mf); Res = @(Import-Csv (Join-Path $Work "$t-result.csv")); Meta = $meta })
}
if ($sets.Count -eq 0) { throw "no manifest for $Tag or $ReplaceTag in $Work" }
$man = @($sets | ForEach-Object { $_.Man })
$sha = [System.Security.Cryptography.SHA256]::Create()
function StateOf($p, $row) {
    if (-not (Test-Path -LiteralPath $p)) { return 'ABSENT' }
    try { $h = ([System.BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($p)))).Replace('-', '').ToLower() } catch { return 'OTHER' }
    if ($h -eq $row.Sha256Orig) { return 'ORIGINAL' }
    if ($h -eq $row.Sha256Junk) { return 'JUNK' }
    if ($row.Sha256Repl -and $h -eq $row.Sha256Repl) { return 'REPLACED' }
    return 'OTHER'
}
function Snapshot { $h = @{}; foreach ($r in $man) { $h[$r.Path] = StateOf $r.Path $r }; $h }
$out = New-Object System.Collections.ArrayList
function Say($s) { [void]$out.Add($s); Write-Host $s }

$s0 = Snapshot
foreach ($set in $sets) {
    Say ("state 0 [{0}] (before any put-back): " -f $set.Mode + (($set.Man | ForEach-Object { $s0[$_.Path] } | Group-Object | ForEach-Object { '{0} {1}' -f $_.Name, $_.Count }) -join ', '))
}

function WindowUrl {
    $m = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '127\.0\.0\.1:\d+/s/[A-Za-z0-9_-]+/' } | Select-Object -First 1
    if ($m -and $m.CommandLine -match '(http://127\.0\.0\.1:\d+/s/[A-Za-z0-9_-]+/)') { return $Matches[1] }
    return $null
}
$base = if ($FakeUrl) { $FakeUrl } else { WindowUrl }
if (-not $base) {
    $sk = (Get-Command sk -ErrorAction SilentlyContinue).Source
    if (-not $sk -and (Test-Path 'C:\Program Files\ScriptKitty\sk.cmd')) { $sk = 'C:\Program Files\ScriptKitty\sk.cmd' }
    if ($sk) { Start-Process -FilePath $sk -ArgumentList 'window' -WindowStyle Hidden }
    for ($i = 0; $i -lt 20 -and -not $base; $i++) { Start-Sleep 1; $base = WindowUrl }
}
if (-not $base) { Say 'no window url found: the window could not be started as dev, nothing was put back (this is a MISSING result, not a loss)'; $out | Set-Content (Join-Path $Work "$Tag-check.txt"); return }
$tokenRx = [regex]::Escape($base)
function Call($method, $path, $body) {
    try {
        if ($method -eq 'GET') { $r = Invoke-WebRequest -Uri ($base + $path) -UseBasicParsing -TimeoutSec 120 }
        else { $r = Invoke-WebRequest -Uri ($base + $path) -Method Post -Body ($body | ConvertTo-Json -Compress -Depth 6) -ContentType 'application/json' -Headers @{ 'X-SK-Window' = '1' } -UseBasicParsing -TimeoutSec 600 }
        return ($r.Content | ConvertFrom-Json)
    } catch { return [pscustomobject]@{ ok = $false; say = ([string]$_.Exception.Message) -replace $tokenRx, '<url>' } }
}

# phase 1: undo of each line (group) that holds these files (a folder named for either tag: \race2 or \race2r, exactly)
$st = Call 'GET' 'api/state?raw=1' $null
$groups = @()
if ($st.raw -and $st.raw.list -and $st.raw.list.groups) { $groups = @($st.raw.list.groups) }
$tagRx = '\\(' + (($sets | ForEach-Object { [regex]::Escape($_.Tag) }) -join '|') + ')(\\|$)'
$pick = @($groups | Where-Object {
    $_.destructive -and -not $_.undone -and ( ([string]$_.where -match $tagRx) -or ((@($_.paths) -join '|') -match $tagRx) -or -not $_.where ) })
$tagList = ($sets | ForEach-Object { $_.Tag }) -join ' or \'
Say ("window list: {0} groups, {1} to undo (destructive, not yet undone, hold a \{2} folder or no common folder)" -f $groups.Count, $pick.Count, $tagList)
$undone = 0; $notRestored = 0
$notRestoredRows = New-Object System.Collections.ArrayList
foreach ($g in ($pick | Select-Object -First $MaxUndos)) {
    $r = Call 'POST' 'api/undo' @{ id = [int]$g.id; raw = $true }
    $rr = if ($r.raw) { $r.raw } else { $r }
    if ($rr.restored) { $undone += [int]$rr.restored }
    if ($rr.not_restored) {
        $notRestored += @($rr.not_restored).Count
        foreach ($item in @($rr.not_restored)) {
            # path and reason only (both are the person's file names and the engine's own words), the window address scrubbed
            [void]$notRestoredRows.Add([pscustomobject]@{ Group = [int]$g.id; Path = (([string]$item.path) -replace $tokenRx, '<url>'); Why = (([string]$item.why) -replace $tokenRx, '<url>') })
        }
    } elseif ($rr.ok -eq $false -and $rr.say) {
        Say ('phase 1: undo of group {0} was refused: {1}' -f [int]$g.id, (([string]$rr.say) -replace $tokenRx, '<url>'))
    }
}
Say ("phase 1: undo of {0} line groups restored {1} files, {2} items not restored" -f [Math]::Min($pick.Count, $MaxUndos), $undone, $notRestored)
if ($notRestoredRows.Count -gt 0) {
    Say 'phase 1 not restored, a count for each reason:'
    foreach ($reasonGroup in (@($notRestoredRows) | Group-Object -Property Why | Sort-Object -Property Count -Descending)) {
        Say ('   {0,5} x {1}' -f $reasonGroup.Count, $reasonGroup.Name)
    }
    Say 'phase 1 not restored, each row (group number : path : reason):'
    $shownRows = 0
    foreach ($row in $notRestoredRows) {
        if ($shownRows -ge 1000) { Say ('   ... and {0} more rows not listed' -f ($notRestoredRows.Count - 1000)); break }
        Say ('   g{0} : {1} : {2}' -f $row.Group, $row.Path, $row.Why)
        $shownRows++
    }
}
$s1 = Snapshot

# phase 2: back to the mark (or the earliest T0), for what is not original yet
$todo = @($man | Where-Object { $s1[$_.Path] -ne 'ORIGINAL' })
$first = $sets | Sort-Object { [double]$_.Meta.t0 } | Select-Object -First 1
$spread = ($sets | ForEach-Object { [double]$_.Meta.t0 } | Measure-Object -Maximum -Minimum)
if (($spread.Maximum - $spread.Minimum) -gt 1) { Say ('WARNING: the sets have different T0 ({0} s apart): they were not run with -Mode both, so a go-back to the earlier T0 also undoes the later set' -f [Math]::Round($spread.Maximum - $spread.Minimum, 1)) }
if ($first.Meta.mark -and ([string]$first.Meta.mark) -match 'm(\d+)') { $req = @{ mark = [int]$Matches[1]; raw = $true }; $how = "bookmark m$($Matches[1])" }
else { $req = @{ t = [double]$first.Meta.t0; raw = $true }; $how = ("the time T0 {0}" -f $first.Meta.t0) }
if ($todo.Count -gt 0) {
    $r = Call 'POST' 'api/back' $req
    $rr = if ($r.raw -and $r.raw.back) { $r.raw.back } else { $r }
    Say ("phase 2: go-back to {0} for {1} files not original: ok={2} restored={3} not_restored={4}" -f $how, $todo.Count, $rr.ok, $rr.restored, @($rr.not_restored).Count)
    foreach ($nr in (@($rr.not_restored) | Select-Object -First 5)) { Say ('   not restored: {0} : {1}' -f (([string]$nr.path) -replace $tokenRx, '<url>'), $nr.why) }
} else { Say 'phase 2: nothing left to go back' }
$s2 = Snapshot

# the tables, one per mode
$allLost = 0
foreach ($set in $sets) {
    $gapOf = @{}; foreach ($r in $set.Res) { $gapOf[$r.Path] = [double]$r.GapMs }
    Say ''
    Say ('MODE {0} (tag {1}): the overwritten file was then {2}' -f $set.Mode, $set.Tag, $(if ($set.Mode -eq 'replace') { 'replaced by renaming a replacement over it' } else { 'deleted' }))
    Say ('{0,-4} {1,5} {2,5} {3,8} {4,8} {5,9} {6,6} {7,6} {8,6} {9,7}' -f 'vol', 'D ms', 'files', 'gap(med)', 'by line', 'by goback', 'JUNK', 'REPL', 'OTHER', 'ABSENT')
    $lost = 0; $total = 0; $perD = @()
    foreach ($vol in 'C:', 'D:') {
        foreach ($d in ($set.Man | ForEach-Object { [int]$_.DelayMs } | Sort-Object -Unique)) {
            $rows = @($set.Man | Where-Object { $_.Vol -eq $vol -and [int]$_.DelayMs -eq $d })
            if (-not $rows) { continue }
            $byLine = @($rows | Where-Object { $s1[$_.Path] -eq 'ORIGINAL' }).Count
            $byBack = @($rows | Where-Object { $s1[$_.Path] -ne 'ORIGINAL' -and $s2[$_.Path] -eq 'ORIGINAL' }).Count
            $junk = @($rows | Where-Object { $s2[$_.Path] -eq 'JUNK' }).Count
            $rep = @($rows | Where-Object { $s2[$_.Path] -eq 'REPLACED' }).Count
            $oth = @($rows | Where-Object { $s2[$_.Path] -eq 'OTHER' }).Count
            $abs = @($rows | Where-Object { $s2[$_.Path] -eq 'ABSENT' }).Count
            $g = @($rows | ForEach-Object { $gapOf[$_.Path] } | Sort-Object)
            $med = if ($g.Count) { $g[[int]($g.Count / 2)] } else { '' }
            Say ('{0,-4} {1,5} {2,5} {3,8} {4,8} {5,9} {6,6} {7,6} {8,6} {9,7}' -f $vol, $d, $rows.Count, $med, $byLine, $byBack, $junk, $rep, $oth, $abs)
            $total += $rows.Count; $lost += ($rows.Count - $byLine - $byBack)
        }
    }
    $allLost += $lost
    if ($lost -eq 0) { Say ("MODE {0}: ALL ORIGINAL: {1} of {1} files back with the SHA-256 recorded before the overwrite" -f $set.Mode, $total) }
    else { Say ("MODE {0}: LOSS: {1} of {2} files did not come back with their original content (JUNK = the overwritten bytes, REPL = the replacement's)" -f $set.Mode, $lost, $total) }
}
Say ''
if ($sets.Count -lt 2) { Say ('ONLY ONE MODE WAS RUN ({0}): the other is not shown' -f $sets[0].Mode) }
elseif ($allLost -eq 0) { Say 'BOTH MODES ALL ORIGINAL' }
else { Say ('BOTH MODES: LOSS {0} files in all' -f $allLost) }
$out | Set-Content -Encoding UTF8 -Path (Join-Path $Work "$Tag-check.txt")
