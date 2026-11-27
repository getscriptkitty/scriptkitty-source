# rename-over.ps1 (sk-renameover, 2026-11-24): the agent's rename-over, many times, with ScriptKitty watching. Run as dev (not elevated).
#  Phase 1 (-Make): makes N existing files (known content, SHA-256 of each original in <Tag>-manifest.csv) and the
#    replacement beside each (<file>.new), split over C:\Users\dev\<Tag> and D:\<Tag>.
#  Phase 2 (-Run): for each file: overwrite it IN PLACE with junk (WriteAllBytes), wait D ms (spin, D cycles through
#    -Delays), then MoveFileEx(<file>.new, <file>, MOVEFILE_REPLACE_EXISTING). Records per file: wanted D, measured gap,
#    ok or the Win32 error, how long MoveFileEx took (ms). Never retries: one call per file, as an agent's save makes it.
param([string]$Tag = 'ro1', [int]$N = 300, [int[]]$Delays = @(0, 1, 3, 10, 30), [int]$PauseMs = 120,
      [string]$Work = 'C:\ProgramData\sk-test', [switch]$Make, [switch]$Run, [int]$Burst = 0, [int]$BurstPauseMs = 0)
$ErrorActionPreference = 'Stop'
$roots = @("C:\Users\dev\$Tag", "D:\$Tag")
$enc = New-Object System.Text.UTF8Encoding($false)
$sha = [System.Security.Cryptography.SHA256]::Create()
function Hex($b) { ([BitConverter]::ToString($sha.ComputeHash($b))).Replace('-', '').ToLower() }
Add-Type -Namespace SK -Name Ro -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Unicode)] public static extern bool MoveFileEx(string a, string b, int flags);'
$man = Join-Path $Work "$Tag-manifest.csv"
# -Burst K: an editor saving ONE file K times as fast as it can (write <file>.tmp, rename it over <file>), the case where every
#  event of ours about the file lands between two saves. Per save: ok or the error, and how long MoveFileEx took.
if ($Burst -gt 0) {
  $d = "C:\Users\dev\$Tag-burst"; New-Item -ItemType Directory -Force $d | Out-Null
  $p = Join-Path $d 'notes.md'; [IO.File]::WriteAllBytes($p, $enc.GetBytes("first`r`n"))
  Start-Sleep 70
  $sw = [Diagnostics.Stopwatch]::StartNew(); $f = [Diagnostics.Stopwatch]::Frequency; $fail = @{}; $ms = New-Object System.Collections.ArrayList; $nf = 0
  "[burst] start " + (Get-Date -Format o)
  for ($i = 0; $i -lt $Burst; $i++) {
    [IO.File]::WriteAllBytes("$p.tmp", $enc.GetBytes("save $i $([guid]::NewGuid())`r`n"))
    $t1 = $sw.ElapsedTicks; $ok = [SK.Ro]::MoveFileEx("$p.tmp", $p, 1); $err = if ($ok) { 0 } else { [Runtime.InteropServices.Marshal]::GetLastWin32Error() }
    [void]$ms.Add(($sw.ElapsedTicks - $t1) * 1000.0 / $f)
    if (-not $ok) { $nf++; $fail[$err] = 1 + [int]$fail[$err]; Remove-Item -LiteralPath "$p.tmp" -Force -ea 0 }
    if ($BurstPauseMs -gt 0) { Start-Sleep -Milliseconds $BurstPauseMs }
  }
  $s2 = @($ms | Sort-Object)
  $fl = ($fail.GetEnumerator() | % { "error $($_.Key) x$($_.Value)" }) -join ', '
  $st = ("MoveFileEx ms median {0:0.000}, 99th {1:0.000}, max {2:0.000}" -f $s2[[math]::Floor($s2.Count / 2)], $s2[[math]::Floor($s2.Count * 0.99)], $s2[-1])
  "[burst] end " + (Get-Date -Format o) + ": $Burst saves of one file, $nf failed ($fl); $st"
}
if ($Make) {
  foreach ($r in $roots) { if (Test-Path -LiteralPath $r) { throw "$r exists: use another -Tag" } ; New-Item -ItemType Directory -Force $r | Out-Null }
  $rows = New-Object System.Collections.ArrayList
  for ($i = 0; $i -lt $N; $i++) {
    $r = $roots[$i % 2]; $d = $Delays[[math]::Floor($i / 2) % $Delays.Count]
    $p = Join-Path $r ('f{0:000}_d{1:000}.txt' -f $i, $d)
    $orig = $enc.GetBytes(((1..(15 + $i % 20) | % { "orig $Tag $i $([guid]::NewGuid())" }) -join "`r`n") + "`r`n")
    $repl = $enc.GetBytes("replacement $Tag $i $([guid]::NewGuid())`r`n")
    [IO.File]::WriteAllBytes($p, $orig); [IO.File]::WriteAllBytes("$p.new", $repl)
    [void]$rows.Add([pscustomobject]@{ i = $i; path = $p; d = $d; orig = (Hex $orig); repl = (Hex $repl) })
  }
  $rows | Export-Csv -NoTypeInformation -Path $man
  "[make] $N files, manifest $man, " + (Get-Date -Format o)
}
if ($Run) {
  $rows = Import-Csv $man
  $sw = [Diagnostics.Stopwatch]::StartNew(); $f = [Diagnostics.Stopwatch]::Frequency
  $res = New-Object System.Collections.ArrayList
  "[run] start " + (Get-Date -Format o)
  foreach ($row in $rows) {
    $junk = $enc.GetBytes("junk $Tag $($row.i) " + ('x' * (20 + [int]$row.i % 50)) + "`r`n")
    [IO.File]::WriteAllBytes($row.path, $junk)
    $t0 = $sw.ElapsedTicks; $want = [int]$row.d * $f / 1000
    while ($sw.ElapsedTicks - $t0 -lt $want) { }
    $t1 = $sw.ElapsedTicks
    $ok = [SK.Ro]::MoveFileEx("$($row.path).new", $row.path, 1)
    $err = if ($ok) { 0 } else { [Runtime.InteropServices.Marshal]::GetLastWin32Error() }
    $t2 = $sw.ElapsedTicks
    [void]$res.Add([pscustomobject]@{ i = $row.i; path = $row.path; d = $row.d; gap_ms = [math]::Round(($t1 - $t0) * 1000.0 / $f, 3);
      ok = $ok; err = $err; move_ms = [math]::Round(($t2 - $t1) * 1000.0 / $f, 3); at = (Get-Date -Format o) })
    Start-Sleep -Milliseconds $PauseMs
  }
  $res | Export-Csv -NoTypeInformation -Path (Join-Path $Work "$Tag-result.csv")
  $bad = @($res | ? { -not $_.ok })
  "[run] end " + (Get-Date -Format o) + ": $($res.Count) rename-overs, $($bad.Count) failed"
  $res | Group-Object d | Sort-Object { [int]$_.Name } | % {
    $m = @($_.Group | % { [double]$_.move_ms } | Sort-Object)
    "  D {0,3} ms: {1} done, {2} failed (errors: {3}); MoveFileEx ms median {4} max {5}" -f $_.Name, $_.Count, @($_.Group | ? { -not $_.ok }).Count,
      ((@($_.Group | ? { -not $_.ok } | % { $_.err }) | Sort-Object -Unique) -join ','), $m[[math]::Floor($m.Count / 2)], $m[-1] }
  $all = @($res | % { [double]$_.move_ms } | Sort-Object)
  "  all: MoveFileEx ms median {0}, 99th {1}, max {2}" -f $all[[math]::Floor($all.Count / 2)], $all[[math]::Floor($all.Count * 0.99)], $all[-1]
}
