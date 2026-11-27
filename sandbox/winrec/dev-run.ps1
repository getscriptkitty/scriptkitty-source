param($exe,$args2)
Stop-Process -Name msedge -Force -ea 0
Start-Sleep 2
$a = New-ScheduledTaskAction -Execute $exe -Argument $args2
$p = New-ScheduledTaskPrincipal -UserId 'dev' -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName skdevrun -Action $a -Principal $p -Force | Out-Null
Start-ScheduledTask -TaskName skdevrun
Start-Sleep 3
Unregister-ScheduledTask -TaskName skdevrun -Confirm:$false
