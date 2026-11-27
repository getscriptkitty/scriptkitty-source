param($out)
$l = foreach ($p in 'C:\Users\dev\proj','D:\proj') { Get-ChildItem $p -File -ea 0 | Sort-Object FullName | ForEach-Object { '{0}  {1}' -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.FullName } }
. C:\ProgramData\sk-test\agent-env.ps1
$b = (Get-Content C:\ProgramData\sk-test\bucket.txt).Trim()
1..3 | ForEach-Object {
  $f = "C:\ProgramData\sk-test\dl$_.txt"; Remove-Item $f -ea 0
  $code = & 'C:\Program Files\ScriptKitty\python\python.exe' C:\ProgramData\sk-test\s3.py GET "$b/obj$_.txt" - $f
  if ((Test-Path $f) -and $code -eq '200') { $l += '{0}  cloud:{1}/obj{2}.txt' -f (Get-FileHash $f -Algorithm SHA256).Hash.ToLower(), $b, $_ } else { $l += "MISSING  cloud:$b/obj$_.txt (http $code)" }
}
$l | Set-Content $out
$l
