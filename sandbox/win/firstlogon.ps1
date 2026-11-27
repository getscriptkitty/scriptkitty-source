# Runs once at first logon of the local account 'bench' (from autounattend.xml). Log: C:\sk-firstlogon.log
$ErrorActionPreference = 'Continue'
Start-Transcript -Path C:\sk-firstlogon.log -Force | Out-Null
# public DNS only: the LAN resolver is behind the fence
Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { Set-DnsClientServerAddress -InterfaceIndex $_.ifIndex -ServerAddresses 1.1.1.1,9.9.9.9 }
# never sleep, never lock the screen
powercfg /change standby-timeout-ac 0; powercfg /change monitor-timeout-ac 0; powercfg /hibernate off
# virtio-win guest tools: serial driver + QEMU guest agent
$vt = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'virtio-win-guest-tools.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($vt) { Start-Process $vt -ArgumentList '/quiet','/norestart' -Wait; "guest tools: $vt" } else { 'virtio-win-guest-tools.exe NOT FOUND' }
Start-Service QEMU-GA -ErrorAction SilentlyContinue
# Python for all users, on PATH
$py = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'python-installer.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($py) { Start-Process $py -ArgumentList '/quiet','InstallAllUsers=1','PrependPath=1','Include_test=0' -Wait; "python: $py" } else { 'python-installer.exe NOT FOUND' }
# --- fin-vm: a second, RAW disk (SK_DISK2_GB) becomes NTFS D: labelled DATA. Does nothing when there is no RAW disk. ---
$raw = Get-Disk | Where-Object PartitionStyle -eq 'RAW' | Select-Object -First 1
if ($raw) {
  # the CD drives hold D/E/F: move them to the top of the alphabet so D: is free
  $z = [int][char]'Z'
  Get-CimInstance Win32_Volume -Filter 'DriveType=5' | Where-Object DriveLetter | ForEach-Object { Set-CimInstance -InputObject $_ -Property @{DriveLetter=([string][char]$z + ':')}; $z-- }
  try {
    $raw | Initialize-Disk -PartitionStyle GPT -PassThru | New-Partition -DriveLetter D -UseMaximumSize | Format-Volume -FileSystem NTFS -NewFileSystemLabel DATA -Confirm:$false | Out-Null
    'data disk: D: DATA ready'
  } catch { "data disk FAILED: $_" }
}
Stop-Transcript | Out-Null
Start-Sleep 5
shutdown /r /t 15 /c "sk-win provisioning done"
