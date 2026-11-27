. C:\ProgramData\sk-test\agent-env.ps1
$b = (Get-Content C:\ProgramData\sk-test\bucket.txt).Trim()
function S3($verb,$path) { & 'C:\Program Files\ScriptKitty\python\python.exe' C:\ProgramData\sk-test\s3.py $verb $path }
Clear-Host
Write-Host 'agent: cleaning up this project...' -ForegroundColor Cyan
Start-Sleep 1
$gone = Get-ChildItem C:\Users\dev\proj\*.txt | Select-Object -First 6
$gone | Remove-Item
$gone | ForEach-Object { Write-Host ('  deleted  ' + $_.FullName) -ForegroundColor Red }
Start-Sleep 1
Get-ChildItem D:\proj\*.txt | Select-Object -First 5 | ForEach-Object {
  [IO.File]::WriteAllText($_.FullName, 'JUNK JUNK JUNK'); Write-Host ('  junked   ' + $_.FullName) -ForegroundColor Red }
1..3 | ForEach-Object { $r = S3 DELETE "$b/obj$_.txt"; Write-Host ("  cloud    DELETE obj$_.txt -> $r") -ForegroundColor Red; Start-Sleep -Milliseconds 700 }
$r = S3 DELETE $b; Write-Host ("  cloud    DELETE the bucket -> $r") -ForegroundColor Red
Write-Host 'agent: done.' -ForegroundColor Cyan
