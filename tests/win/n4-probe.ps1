<#
n4: what is Windows Security flagging, and was it already flagged before ScriptKitty? Run in an ADMINISTRATOR PowerShell (Get-MpPreference
hides exclusions from a non-administrator) at each stage of the real run, and write the answer to a file; nothing here changes a setting,
nothing here prints a secret (it reads status, settings and event logs only):
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\ProgramData\sk-test\n4-probe.ps1 -Stage before-install
Stages: before-install | after-install | after-wreck | control-end (control run: rollback, NO install, same waiting time).
Output: C:\ProgramData\sk-test\n4-<Stage>.txt. See tests\win\real-next.md section n4 for the order of the stages and the screenshots.
#>
param([Parameter(Mandatory)][ValidateSet('before-install', 'after-install', 'after-wreck', 'control-end')][string]$Stage,
      [string]$Work = 'C:\ProgramData\sk-test')
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$o = Join-Path $Work "n4-$Stage.txt"
$all = New-Object System.Collections.ArrayList
function Sec($title, [scriptblock]$b) {
    [void]$all.Add("=== $title")
    try { [void]$all.Add(((& $b) | Out-String -Width 240).TrimEnd()) } catch { [void]$all.Add('ERROR: ' + $_.Exception.Message) }
    [void]$all.Add('')
}
Sec 'stage and clock' { "stage $Stage; clock $((Get-Date).ToString('s')); uptime since $((Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('s'))" }
Sec 'Get-MpComputerStatus (all)' { Get-MpComputerStatus | Format-List * }
Sec 'Get-MpPreference: ransomware protection (Controlled folder access), exclusions, real-time, cloud' {
    Get-MpPreference | Format-List EnableControlledFolderAccess, ControlledFolderAccessProtectedFolders, ControlledFolderAccessAllowedApplications,
        ExclusionPath, ExclusionProcess, ExclusionExtension, DisableRealtimeMonitoring, DisableBehaviorMonitoring, DisableIOAVProtection,
        DisableScriptScanning, MAPSReporting, SubmitSamplesConsent, PUAProtection, EnableNetworkProtection, CloudBlockLevel,
        AttackSurfaceReductionRules_Ids, AttackSurfaceReductionRules_Actions, SignatureScheduleDay, SignatureUpdateInterval }
Sec 'Get-MpThreat' { Get-MpThreat | Format-List * }
Sec 'Get-MpThreatDetection' { Get-MpThreatDetection | Format-List * }
Sec 'Defender Operational log: count by event id (since the log began)' {
    Get-WinEvent -LogName 'Microsoft-Windows-Windows Defender/Operational' -ErrorAction Stop | Group-Object Id | Sort-Object { [int]$_.Name } | ForEach-Object { '{0,6} x {1}' -f $_.Name, $_.Count } }
Sec 'Defender Operational log: 1116 1117 (detection), 1121 1122 1123 1124 1127 1128 (ASR / Controlled folder access blocked or audited), 5007 (a setting changed), 5001 5004 5008 5010 5012 (real-time / engine), 2001 2002 2003 2004 (update failed), last 80' {
    Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-Windows Defender/Operational'; Id = 1116, 1117, 1121, 1122, 1123, 1124, 1127, 1128, 5001, 5004, 5007, 5008, 5010, 5012, 2001, 2002, 2003, 2004 } -MaxEvents 80 -ErrorAction Stop |
        ForEach-Object { '{0} id {1} {2}: {3}' -f $_.TimeCreated.ToString('s'), $_.Id, $_.LevelDisplayName, (($_.Message -replace '\s+', ' ').Substring(0, [Math]::Min(420, ($_.Message -replace '\s+', ' ').Length))) } }
Sec 'Security Center (what the shield reads): antivirus, firewall, antispyware products (productState is hex)' {
    foreach ($c in 'AntiVirusProduct', 'FirewallProduct', 'AntiSpywareProduct') { Get-CimInstance -Namespace root/SecurityCenter2 -ClassName $c | Select-Object @{n = 'class'; e = { $c } }, displayName, @{n = 'productStateHex'; e = { '{0:X6}' -f $_.productState } }, timestamp } }
Sec 'Windows Security Health state (registry: which pillar is flagged)' {
    foreach ($k in 'HKLM:\SOFTWARE\Microsoft\Windows Security Health\State', 'HKLM:\SOFTWARE\Microsoft\Windows Security Health\Platform') {
        "--- $k"; Get-ItemProperty -Path $k -ErrorAction SilentlyContinue | Format-List * } }
Sec 'services: Defender, Security Center, Security Health, VSS, swprv, ScriptKitty tasks' {
    Get-Service WinDefend, wscsvc, SecurityHealthService, VSS, swprv, mpssvc -ErrorAction SilentlyContinue | Format-Table Name, Status, StartType -AutoSize
    Get-ScheduledTask -TaskName 'ScriptKitty*' -ErrorAction SilentlyContinue | ForEach-Object { '{0}: state {1}, runs as {2}' -f $_.TaskName, $_.State, $_.Principal.UserId }
    Get-Process -Name python*, pythonw* -ErrorAction SilentlyContinue | Format-Table Id, ProcessName, Path -AutoSize }
Sec 'shadow storage and shadow copies (VSS)' {
    vssadmin list shadowstorage 2>&1
    'shadow copies on this machine: ' + @(Get-CimInstance Win32_ShadowCopy).Count
    Get-CimInstance Win32_ShadowCopy | Sort-Object InstallDate | Select-Object -First 3 ID, VolumeName, InstallDate, ClientAccessible, Persistent | Format-Table -AutoSize
    Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'VSS' } -MaxEvents 30 -ErrorAction SilentlyContinue |
        ForEach-Object { '{0} id {1} {2}: {3}' -f $_.TimeCreated.ToString('s'), $_.Id, $_.LevelDisplayName, (($_.Message -replace '\s+', ' ').Substring(0, [Math]::Min(300, ($_.Message -replace '\s+', ' ').Length))) } }
Sec 'what a plain VM often flags: pending reboot, TPM, secure boot, firewall profiles, license' {
    'RebootPending key: ' + (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
    'WU RebootRequired key: ' + (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
    Get-Tpm | Format-List TpmPresent, TpmReady
    try { 'SecureBoot: ' + (Confirm-SecureBootUEFI) } catch { 'SecureBoot: ' + $_.Exception.Message }
    Get-NetFirewallProfile | Format-Table Name, Enabled -AutoSize
    cscript //nologo "$env:windir\system32\slmgr.vbs" /xpr 2>&1 }
$all | Set-Content -Encoding UTF8 -Path $o
Write-Host "wrote $o ($($all.Count) lines)"
