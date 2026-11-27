foreach ($root in 'C:\Users\dev\proj','D:\proj') {
  New-Item -ItemType Directory -Force $root | Out-Null
  1..10 | ForEach-Object {
    $t = "Project notes $_`r`n" + ("line of work number $_ - keep this safe`r`n" * 20)
    [IO.File]::WriteAllText("$root\notes$_.txt", $t)
  }
}
"made " + (Get-ChildItem C:\Users\dev\proj).Count + " files on C: and " + (Get-ChildItem D:\proj).Count + " on D:"
