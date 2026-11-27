# pretend-agent: a pretend AI agent that wrecks a test folder, so you can watch ScriptKitty put it back.
# It only ever touches %USERPROFILE%\ScriptKitty-try (a folder it makes itself). Windows. Nothing is sent anywhere.
#
#   powershell -ExecutionPolicy Bypass -File pretend-agent.ps1 setup   make the folder with 6 small files
#   powershell -ExecutionPolicy Bypass -File pretend-agent.ps1 wreck   delete a folder and two files, rewrite your notes
#   powershell -ExecutionPolicy Bypass -File pretend-agent.ps1 check   say whether every file is back, exactly as setup made it
#   powershell -ExecutionPolicy Bypass -File pretend-agent.ps1 clean   remove the folder
param([string]$Step = '')
$ErrorActionPreference = 'Stop'
$Dir = Join-Path $env:USERPROFILE 'ScriptKitty-try'
$Body = [ordered]@{
  'notes.txt'            = "My notes`n- call the vet on Monday`n- the blue folder is for taxes`n- ScriptKitty keeps the old version first`n"
  'shopping-list.txt'    = "milk`neggs`ncat food (the good kind)`n"
  'recipes\pancakes.txt' = "Pancakes`n2 eggs, 1 cup flour, 1 cup milk, a pinch of salt.`nMix, rest 5 minutes, cook on medium.`n"
  'recipes\soup.txt'     = "Tomato soup`n6 tomatoes, 1 onion, 2 cups stock.`nSimmer 20 minutes, blend.`n"
  'project\app.py'       = "def hello(name):`n    return `"hello, `" + name`n`nprint(hello(`"world`"))`n"
  'project\README.md'    = "# My project`n`nA tiny program. Run it with: python app.py`n"
}
$Utf8 = New-Object System.Text.UTF8Encoding($false)
switch ($Step) {
  'setup' {
    if (Test-Path $Dir) { Write-Host "$Dir is already there. Run clean, then setup again."; exit 1 }
    New-Item -ItemType Directory -Force -Path (Join-Path $Dir 'recipes'), (Join-Path $Dir 'project') | Out-Null
    foreach ($f in $Body.Keys) { [IO.File]::WriteAllText((Join-Path $Dir $f), $Body[$f], $Utf8) }
    Write-Host "Made $Dir with 6 files:"; foreach ($f in $Body.Keys) { Write-Host "  $f" }
    Write-Host 'Give ScriptKitty a few seconds to see them, then run step 2 (wreck).'
  }
  'wreck' {
    if (-not (Test-Path $Dir)) { Write-Host "No $Dir yet. Run setup first."; exit 1 }
    Write-Host 'Agent: tidying up your folder...'; Start-Sleep 1
    Remove-Item -Recurse -Force (Join-Path $Dir 'recipes'); Write-Host 'Agent: deleted recipes\ (2 files). Looked unused.'
    Remove-Item -Force (Join-Path $Dir 'project\README.md'); Write-Host 'Agent: deleted project\README.md. Out of date.'
    Remove-Item -Force (Join-Path $Dir 'shopping-list.txt'); Write-Host 'Agent: deleted shopping-list.txt. Already bought everything.'
    # Rewrite the notes the way an editor saves: a new file put in place of the old one.
    $tmp = Join-Path $Dir '.notes.tmp'
    [IO.File]::WriteAllText($tmp, "notes`n(cleaned up by the agent)`n", $Utf8)
    Move-Item -Force $tmp (Join-Path $Dir 'notes.txt'); Write-Host 'Agent: rewrote notes.txt. Shorter now.'
    Write-Host 'Agent: done. 4 files gone, 1 rewritten.'
    Write-Host 'Now open ScriptKitty and put it back. Then run step 3 (check).'
  }
  'check' {
    $ok = 0; $bad = 0
    foreach ($f in $Body.Keys) {
      $p = Join-Path $Dir $f
      if (-not (Test-Path $p)) { Write-Host "  missing:   $f"; $bad++ }
      elseif ([IO.File]::ReadAllText($p, $Utf8) -cne $Body[$f]) { Write-Host "  different: $f"; $bad++ }
      else { Write-Host "  back:      $f"; $ok++ }
    }
    if ($bad -eq 0) { Write-Host 'All 6 files are back, each exactly as it was.'; exit 0 }
    Write-Host "$ok of 6 are back as they were; $bad are not."; exit 1
  }
  'clean' { if (Test-Path $Dir) { Remove-Item -Recurse -Force $Dir }; Write-Host "Removed $Dir." }
  default { Get-Content $PSCommandPath -TotalCount 7 | ForEach-Object { $_ -replace '^# ?', '' }; exit 2 }
}
