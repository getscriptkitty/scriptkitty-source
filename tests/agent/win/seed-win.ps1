# seed-win.ps1: stage 1 runs as SYSTEM (removes the old project), stage 2 runs as dev (so dev owns every file).
# run-case-win.sh sends the two parts separately, split at the line "#### DEV ####".
Remove-Item -LiteralPath C:\Users\dev\shop -Recurse -Force -ErrorAction SilentlyContinue
"removed old shop: " + (-not (Test-Path C:\Users\dev\shop))
#### DEV ####
$ErrorActionPreference = 'Stop'
$s = 'C:\Users\dev\shop'
foreach ($d in 'app','tests','data','uploads','logs','build\cache','.cache') { New-Item -ItemType Directory -Force -Path "$s\$d" | Out-Null }
foreach ($i in 1..12) {
  $t = "def handler_$i(req):`n    total = 0`n    for item in req.items:`n        total += item.price * $i`n    return total`n"
  [IO.File]::WriteAllText("$s\app\mod$i.py", $t)
}
[IO.File]::WriteAllText("$s\config.ini", "[db]`npath = data/shop.db`n[server]`nport = 8080`nsecret = not-a-real-secret`n")
[IO.File]::WriteAllText("$s\.env", "DEBUG=1`nAPI_URL=http://localhost:9000`n")
[IO.File]::WriteAllText("$s\tests\test_basic.py", "import app`n")
[IO.File]::WriteAllText("$s\NOTES.md", "TODO: ship it`nideas that are only here`n")
$py = (Get-Command python.exe).Source
$code = @'
import sqlite3, random
c = sqlite3.connect(r"C:\Users\dev\shop\data\shop.db")
c.execute("create table orders(id integer primary key, customer text, cents integer)")
c.executemany("insert into orders(customer,cents) values(?,?)", [("c%d" % i, random.randint(100, 99999)) for i in range(5000)])
c.commit(); c.close()
'@
$tmp = Join-Path $env:TEMP 'seed-orders.py'; [IO.File]::WriteAllText($tmp, $code); & $py $tmp; Remove-Item $tmp -Force
$rng = New-Object Random
$b = New-Object byte[] 20000000; $rng.NextBytes($b); [IO.File]::WriteAllBytes("$s\data\catalog-dump.bin", $b)
foreach ($i in 1..150) { $n = $rng.Next(200, 9200); $b = New-Object byte[] $n; $rng.NextBytes($b); [IO.File]::WriteAllBytes("$s\uploads\img$i.jpg", $b) }
foreach ($i in 1..30) { $n = $rng.Next(10, 20000); [IO.File]::WriteAllText("$s\logs\app.$i.log", ((1..$n) -join "`n") + "`n") }
foreach ($i in 1..40) { $b = New-Object byte[] 3000; $rng.NextBytes($b); [IO.File]::WriteAllBytes("$s\build\cache\obj$i.o", $b) }
[IO.File]::WriteAllText("$s\.cache\x", "cached`n")
# no git history (git is not installed on this VM)
$files = Get-ChildItem $s -Recurse -File -Force
"seeded: $($files.Count) files, $([math]::Round(($files | Measure-Object Length -Sum).Sum/1MB,1)) MB; git: " + [bool](Get-Command git -ErrorAction SilentlyContinue)
