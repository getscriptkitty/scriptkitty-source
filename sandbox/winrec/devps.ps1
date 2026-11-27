param($script,$visible)
$out = 'C:\ProgramData\sk-test\devps.out'; Remove-Item $out -ea 0
$arg = if ($visible) { "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$script`"" } else { "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"& '$script' *> '$out'`"" }
$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg
$p = New-ScheduledTaskPrincipal -UserId 'dev' -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName skdevps -Action $a -Principal $p -Force | Out-Null
Start-ScheduledTask -TaskName skdevps
if (-not $visible) { for ($i=0; $i -lt 100; $i++) { Start-Sleep 1; if ((Get-ScheduledTask skdevps).State -ne 'Running') { break } }; Get-Content $out -ea 0 }
Unregister-ScheduledTask -TaskName skdevps -Confirm:$false
