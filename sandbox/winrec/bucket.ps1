. C:\ProgramData\sk-test\agent-env.ps1
$b = 'skfin-' + ([guid]::NewGuid().ToString('N').Substring(0,8))
Set-Content C:\ProgramData\sk-test\bucket.txt $b
function S3($verb,$path,$file) { if ($file) { & 'C:\Program Files\ScriptKitty\python\python.exe' C:\ProgramData\sk-test\s3.py $verb $path $file } else { & 'C:\Program Files\ScriptKitty\python\python.exe' C:\ProgramData\sk-test\s3.py $verb $path } }
"make bucket $b -> " + (S3 PUT $b)
1..3 | ForEach-Object {
  $f = "C:\ProgramData\sk-test\obj$_.txt"
  [IO.File]::WriteAllText($f, "cloud object $_ of the demo bucket`r`n" + ("kept in the cloud $_`r`n" * 10))
  "put obj$_.txt -> " + (S3 PUT "$b/obj$_.txt" $f)
}
