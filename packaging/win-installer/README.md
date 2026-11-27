# ScriptKitty Setup for Windows (.exe)

Build (on the Pi, needs `nsis`): `bash packaging/win-installer/build.sh` -> `dist/ScriptKitty-Setup-<version>.exe` (unsigned).
The pinned Python zip is cached outside git in `~/.cache/scriptkitty-build` and checked against the SHA256 in `install-win.ps1`.

Install: double-click (one UAC prompt), or `ScriptKitty-Setup-<version>.exe /S` for silent.
It unpacks `install-win.ps1` (the one-line install's script, with `win.py` and `ui\` inside) and the Python zip, runs
`install-win.ps1 -BundleDir <unpacked folder>` with 64-bit PowerShell, then adds the Apps & Features entry, the
Start menu shortcut "ScriptKitty" and `Uninstall.exe`.

Remove: Apps & Features, or `"%ProgramFiles%\ScriptKitty\Uninstall.exe" /S` (it hands over to a copy of itself and returns at
once: wait until `HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\ScriptKitty` is gone). Runs `uninstall.ps1`
(the same as `sk uninstall`), then removes the shortcut and the Apps entry. The diary and state in `C:\ProgramData\ScriptKitty`
and the kept old versions in `<drive>:\.scriptkitty` stay, on purpose, as `sk uninstall` leaves them.

Check on the Pi: `tests/install/check-exe-extra.sh`. Not run on Windows by its author.
