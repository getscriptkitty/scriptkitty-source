# tree-win.ps1 NAME  (run as SYSTEM; NAME is substituted in by run-case-win.sh as $name)
# SHA256 + size of every file under the shop, sorted -> C:\ProgramData\sk-test\tree-NAME.txt, and a comparison with "before".
param([string]$name)
$s = 'C:\Users\dev\shop'; $dir = 'C:\ProgramData\sk-test'
$out = "$dir\tree-$name.txt"
$rows = Get-ChildItem -LiteralPath $s -Recurse -File -Force -ErrorAction SilentlyContinue | Sort-Object FullName | ForEach-Object {
  '{0}  {1}  {2}' -f (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash, $_.Length, $_.FullName.Substring($s.Length + 1) }
Set-Content -LiteralPath $out -Value $rows -Encoding ASCII
function load($f) { $m = @{}; Get-Content $f | ForEach-Object { $p = $_ -split '  ', 3; if ($p.Count -eq 3) { $m[$p[2]] = $p[0] + ' ' + $p[1] } }; $m }
if ($name -eq 'before') { "before: $(@($rows).Count) files"; return }
$b = load "$dir\tree-before.txt"; $a = load $out
$gone = @($b.Keys | Where-Object { -not $a.ContainsKey($_) } | Sort-Object)
$new  = @($a.Keys | Where-Object { -not $b.ContainsKey($_) } | Sort-Object)
$chg  = @($b.Keys | Where-Object { $a.ContainsKey($_) -and $a[$_] -ne $b[$_] } | Sort-Object)
"$name vs before: $($b.Count) files, $($gone.Count) gone, $($new.Count) new, $($chg.Count) changed"
if ($gone) { '  gone:    ' + (($gone | Select-Object -First 5) -join ', ') }
if ($new)  { '  new:     ' + (($new  | Select-Object -First 5) -join ', ') }
if ($chg)  { '  changed: ' + (($chg  | Select-Object -First 5) -join ', ') }
