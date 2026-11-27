<#
Item 11 race, the REAL case. A STANDING CASE: it runs on every real Windows run from run 5 on, both modes, and its count is shown
(tests\win\real-next.md "Standing cases, every real run"). Not run on Windows when the replace mode was written. Run as dev, an ordinary
PowerShell (no administrator), after ScriptKitty is installed and the service answers:
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\ProgramData\sk-test\race-existing.ps1 -Mode both
  -Mode delete  (default, as before): overwrite in place, then DELETE the file. Tag race2.
  -Mode replace: overwrite in place, then RENAME A REPLACEMENT OVER it (MoveFileEx with MOVEFILE_REPLACE_EXISTING, the replacement
                 <file>.new made with the originals, so its own events are long past). Tag race2r, another 100 rounds. The file that
                 should come back is the ORIGINAL (SHA-256 in the manifest); the replacement's SHA-256 is recorded too.
  -Mode both: one set of each with ONE wait and ONE T0 (so one go-back to T0 is right for both), delete rounds first, replace after.

What it does (the finding-44 miss was NEW files made and deleted fast, which have no old version to lose; this is the case that
can lose data: a file that EXISTED, was kept, is overwritten and then deleted within D ms):
  1. Makes 50 EXISTING files in C:\Users\dev\<Tag> and 50 in D:\<Tag> (Tag = race2): 10 for each D in 0, 3, 10, 30, 100 ms, named
     d<DDD>_<NN>.txt, each with its own known content (random GUID lines, 0.5 to 1 KB). SHA-256 of every ORIGINAL is recorded in
     <Work>\<Tag>-manifest.csv BEFORE anything is overwritten, with the SHA-256 of the junk that will replace it.
  2. Waits until ScriptKitty has kept them: if this PowerShell is elevated and sk is found it runs `sk mark` (a bookmark makes a
     shadow copy of C: and D: now, and prints m<N>); otherwise it waits -WaitSeconds (150, more than two of the service's 60 s
     copy intervals, so a shadow copy made after the files were written exists). The mark number or the time T0 is in <Tag>-meta.json.
  3. For each file in turn (a pause of -PauseMs between files, so each is its own event): overwrite it IN PLACE
     (WriteAllBytes: same file, new junk content, different size), wait until D ms have passed since the write returned (a spin on a
     Stopwatch, so 0 and 3 ms are real; D = 0 does not wait at all), then delete it. The gap really measured, write returned to
     delete called, is in <Tag>-result.csv beside the wanted D.
  4. Prints and writes the result. It deletes nothing else and never touches anything outside C:\Users\dev\<Tag> and D:\<Tag>
     (a warm-up of the same calls uses C:\ProgramData\sk-test\warm.tmp, which ScriptKitty does not keep).
It refuses to run if either folder already exists (a second run: -Tag race3). Then run race-existing-check.ps1 as dev, and in an
administrator PowerShell tests\win\race-diary.py (the diary's own lines for these files).
#>
param([string]$Tag = 'race2', [string]$ReplaceTag = 'race2r', [ValidateSet('delete', 'replace', 'both')][string]$Mode = 'delete',
      [string]$Work = 'C:\ProgramData\sk-test', [int]$WaitSeconds = 150, [int]$PauseMs = 500,
      [int[]]$Delays = @(0, 3, 10, 30, 100), [int]$PerDelay = 10,
      [string]$RootC = "C:\Users\dev\$Tag", [string]$RootD = "D:\$Tag",
      [string]$RootCR = "C:\Users\dev\$ReplaceTag", [string]$RootDR = "D:\$ReplaceTag")   # the Root* only so the script can be tried on another machine
$ErrorActionPreference = 'Stop'
# the sets this run makes: one per mode, each with its own tag, folders, manifest, meta and result
$sets = New-Object System.Collections.ArrayList
if ($Mode -in 'delete', 'both') { [void]$sets.Add([pscustomobject]@{ Mode = 'delete'; Tag = $Tag; Roots = [ordered]@{ 'C:' = $RootC; 'D:' = $RootD } }) }
if ($Mode -in 'replace', 'both') { [void]$sets.Add([pscustomobject]@{ Mode = 'replace'; Tag = $ReplaceTag; Roots = [ordered]@{ 'C:' = $RootCR; 'D:' = $RootDR } }) }
foreach ($set in $sets) { foreach ($r in $set.Roots.Values) { if (Test-Path -LiteralPath $r) { throw "$r already exists: use another -Tag / -ReplaceTag (nothing was changed)" } } }
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$sha = [System.Security.Cryptography.SHA256]::Create()
function Hex($bytes) { ([System.BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLower() }
$enc = New-Object System.Text.UTF8Encoding($false)
# rename-over: MoveFileEx(new, existing, MOVEFILE_REPLACE_EXISTING = 1), the call a program makes to save by "write a temporary file, rename it over"
$onLinux = ($PSVersionTable.PSEdition -eq 'Core') -and (-not $IsWindows)      # only so the script can be tried on the Pi (PowerShell 7); Windows PowerShell 5.1 has no $IsWindows
if (-not $onLinux) { Add-Type -Namespace SK -Name Native -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Unicode)] public static extern bool MoveFileEx(string a, string b, int flags);' }
function MoveOver($a, $b) { if ($onLinux) { try { [System.IO.File]::Move($a, $b, $true); return $true } catch { return $false } } else { return [SK.Native]::MoveFileEx($a, $b, 1) } }
function Junk($tag, $vol, $d, $i) { $enc.GetBytes(("junk $tag $vol d$d #$i " + ('x' * (10 + $i))) + "`r`n") }

# 1. the existing files, with their hashes (replace mode: and the replacement beside each, made now so its own events are long past)
foreach ($set in $sets) {
    $set | Add-Member -NotePropertyName Files -NotePropertyValue (New-Object System.Collections.ArrayList)
    foreach ($vol in $set.Roots.Keys) {
        New-Item -ItemType Directory -Force -Path $set.Roots[$vol] | Out-Null
        foreach ($d in $Delays) {
            for ($i = 0; $i -lt $PerDelay; $i++) {
                $p = Join-Path $set.Roots[$vol] ('d{0:000}_{1:00}.txt' -f $d, $i)
                $lines = 1..(18 + 2 * $i) | ForEach-Object { 'orig {0} {1} d{2} #{3} {4}' -f $set.Tag, $vol, $d, $i, ([guid]::NewGuid().ToString()) }
                $orig = $enc.GetBytes(($lines -join "`r`n") + "`r`n")
                $repl = $enc.GetBytes(("replacement {0} {1} d{2} #{3} {4}" -f $set.Tag, $vol, $d, $i, ([guid]::NewGuid().ToString())) + "`r`n")
                [System.IO.File]::WriteAllBytes($p, $orig)
                if ($set.Mode -eq 'replace') { [System.IO.File]::WriteAllBytes($p + '.new', $repl) }
                [void]$set.Files.Add([pscustomobject]@{ Tag = $set.Tag; Mode = $set.Mode; Vol = $vol; DelayMs = $d; Index = $i; Path = $p; Bytes = $orig.Length;
                                                     Sha256Orig = (Hex $orig); Sha256Junk = (Hex (Junk $set.Tag $vol $d $i)); Sha256Repl = $(if ($set.Mode -eq 'replace') { Hex $repl } else { '' }) })
            }
        }
    }
    $manifest = Join-Path $Work "$($set.Tag)-manifest.csv"
    $set.Files | Export-Csv -NoTypeInformation -Encoding UTF8 -Path $manifest
    Write-Host ("[{0}] made {1} files, manifest {2}" -f $set.Mode, $set.Files.Count, $manifest)
}

# 2. wait until ScriptKitty has kept them (once, for every set: one T0)
$mark = $null
$elevated = $false
try { $elevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { }
$sk = (Get-Command sk -ErrorAction SilentlyContinue).Source
if (-not $sk -and (Test-Path 'C:\Program Files\ScriptKitty\sk.cmd')) { $sk = 'C:\Program Files\ScriptKitty\sk.cmd' }
if ($elevated -and $sk) {
    Start-Sleep 5
    $mark = ((& $sk mark 2>&1) | Out-String).Trim()
    Write-Host "sk mark said: $mark"
    Start-Sleep 5
} else {
    Write-Host "not elevated (or no sk found): waiting $WaitSeconds s for a shadow copy made after the files"
    Start-Sleep $WaitSeconds
}
$t0 = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
foreach ($set in $sets) {
    @{ tag = $set.Tag; mode = $set.Mode; t0 = $t0; mark = $mark; elevated = $elevated; wait_seconds = $WaitSeconds; pause_ms = $PauseMs; started = (Get-Date).ToString('s') } |
        ConvertTo-Json | Set-Content -Encoding UTF8 -Path (Join-Path $Work "$($set.Tag)-meta.json")
}

# warm-up: the same .NET calls, once, outside every folder ScriptKitty keeps, so the first timed file is not slow
$w = Join-Path $Work 'warm.tmp'
1..5 | ForEach-Object {
    [System.IO.File]::WriteAllBytes($w, $enc.GetBytes('warm')); [System.IO.File]::WriteAllBytes($w + '.new', $enc.GetBytes('warm2'))
    [void](MoveOver ($w + '.new') $w); [System.IO.File]::Delete($w)
}

# 3. overwrite, wait D ms, then delete (mode delete) or rename a replacement over it (mode replace). The sets run one after the other.
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$tick = 1000.0 / [System.Diagnostics.Stopwatch]::Frequency
foreach ($set in $sets) {
    $res = New-Object System.Collections.ArrayList
    foreach ($d in $Delays) {
        for ($i = 0; $i -lt $PerDelay; $i++) {
            foreach ($vol in $set.Roots.Keys) {
                $f = $set.Files | Where-Object { $_.Vol -eq $vol -and $_.DelayMs -eq $d -and $_.Index -eq $i }
                $junk = Junk $set.Tag $vol $d $i
                $werr = ''; $derr = ''; $gap = -1.0
                try {
                    [System.IO.File]::WriteAllBytes($f.Path, $junk)          # in place: same file, new content
                    $a = $sw.ElapsedTicks
                    if ($d -gt 0) { while ((($sw.ElapsedTicks - $a) * $tick) -lt $d) { } }
                    $b = $sw.ElapsedTicks
                    if ($set.Mode -eq 'replace') {
                        if (-not (MoveOver ($f.Path + '.new') $f.Path)) { $derr = 'MoveFileEx failed, error ' + [System.Runtime.InteropServices.Marshal]::GetLastWin32Error() }
                    } else {
                        try { [System.IO.File]::Delete($f.Path) } catch { $derr = $_.Exception.Message }
                    }
                    $gap = ($b - $a) * $tick
                } catch { $werr = $_.Exception.Message }
                $done = if ($set.Mode -eq 'replace') { (Test-Path -LiteralPath $f.Path) -and -not (Test-Path -LiteralPath ($f.Path + '.new')) } else { -not (Test-Path -LiteralPath $f.Path) }
                [void]$res.Add([pscustomobject]@{ Mode = $set.Mode; Vol = $vol; DelayMs = $d; Index = $i; Path = $f.Path; GapMs = [math]::Round($gap, 3);
                                                   WriteError = $werr; DeleteError = $derr; GoneAfter = $done })
                Start-Sleep -Milliseconds $PauseMs
            }
        }
        Start-Sleep 5
    }
    $resf = Join-Path $Work "$($set.Tag)-result.csv"
    $res | Export-Csv -NoTypeInformation -Encoding UTF8 -Path $resf
    $bad = @($res | Where-Object { $_.WriteError -or $_.DeleteError -or -not $_.GoneAfter }).Count
    Write-Host ("[{0}] overwritten and {1} {2} files, {3} with an error; result {4}" -f $set.Mode, $(if ($set.Mode -eq 'replace') { 'replaced' } else { 'deleted' }), $res.Count, $bad, $resf)
    $res | Group-Object DelayMs | Sort-Object { [int]$_.Name } | ForEach-Object {
        $g = $_.Group | ForEach-Object { $_.GapMs } | Sort-Object
        Write-Host ("[{0}] D {1,3} ms: {2} files, gap measured min {3} median {4} max {5} ms" -f $set.Mode, $_.Name, $_.Count, $g[0], $g[[int]($g.Count / 2)], $g[-1])
    }
}
Write-Host "next: race-existing-check.ps1 as dev; tests\win\race-diary.py in an administrator PowerShell (it counts race2 and race2r)"
