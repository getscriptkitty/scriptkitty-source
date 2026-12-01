#!/usr/bin/env bash
# Quick check of the one-line installers, on Linux, with nothing installed anywhere.
# Real: packaging/bundle.sh, the three files it makes, bash reading them from a pipe, tar, base64, sha256sum,
#       pwsh's parser (Windows file).
# Stubbed: every Mac command (uname, sw_vers, id, stat, launchctl, curl, shasum, chown, open, sudo), the Mac Python
#          (a shell script that answers 3).
# NOT shown: any of it on a real Mac or Windows, the
#            embeddable Python under SYSTEM, the self-elevation, launchd, Full Disk Access.
set -u
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
ok=0; bad=0; FAILS=
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { local m="$*"; m=${m//$'\n'/ }; echo "FAIL  $*"; bad=$((bad+1)); FAILS="$FAILS${FAILS:+; }${m:0:80}"; }
sha() { sha256sum "$1" | cut -d' ' -f1; }

bash "$R/packaging/bundle.sh" --url https://example.invalid/sk --out "$W/dist" >/dev/null || { echo "FAIL  bundle.sh"; exit 1; }
D="$W/dist"

# --- Windows: parses; the embedded win.py is byte for byte the source; the address is filled.
if command -v pwsh >/dev/null; then
  out=$(SKF="$D/install-win.ps1" SKZ="$W/win.zip" pwsh -NoProfile -Command '
    $e = $null; $t = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($env:SKF, [ref]$t, [ref]$e)
    if ($e.Count) { "PARSE " + $e.Count; exit }
    $v = @{}
    $ast.FindAll({ $args[0] -is [System.Management.Automation.Language.AssignmentStatementAst] }, $false) | ForEach-Object {
      $v[$_.Left.VariablePath.UserPath] = $_.Right.Expression.Value }
    $b = [Convert]::FromBase64String($v["SK_ZIP_B64"])
    [IO.File]::WriteAllBytes($env:SKZ, $b)
    $h = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($b)).Replace("-","").ToLower()
    "HASH " + ($h -eq $v["SK_ZIP_SHA"]) + " URL " + $v["SK_URL"]' 2>&1)
  [ "$out" = "HASH True URL https://example.invalid/sk/install-win.ps1" ] \
    && pass "windows: parses; the zip inside matches its SHA256; address filled" || fail "windows: $out"
  zl=$(python3 -I - "$W/win.zip" "$R" <<'PYEOF'
import sys, zipfile, os
z = zipfile.ZipFile(sys.argv[1]); r = sys.argv[2]; n = z.namelist()
same = all(z.read(k) == open(os.path.join(r, "skd" if k == "win.py" else "", k), "rb").read()
           for k in ("win.py", "ui/window.py", "ui/win_tray.py", "ui/web/room.js"))
bad = [k for k in n if k.startswith(("ui/dev/", "ui/mac_tray")) or "__pycache__" in k]
print("SAME" if same else "DIFF", n[0], len(bad))
PYEOF
)
  [ "$zl" = "SAME win.py 0" ] && pass "windows: win.py and the window inside are the source byte for byte, builders' files left out" \
    || fail "windows zip: $zl"
  e=$(SKF="$R/packaging/install-win.ps1" pwsh -NoProfile -Command '$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile($env:SKF,[ref]$t,[ref]$e);$e.Count')
  [ "$e" = 0 ] && pass "windows: the source file parses" || fail "windows source: $e parse errors"
else
  fail "pwsh not found: the Windows file was not checked"
fi
# needs no pwsh, so it runs either way
grep -qE '^\s*exit\b' "$R/packaging/install-win.ps1" && fail "windows: an exit would close the person's window under iex" \
  || pass "windows: no exit (iex would close the window)"
LC_ALL=C grep -q $'\r$' "$D/install-win.ps1" && pass "windows: CRLF" || fail "windows: not CRLF"

# --- Linux: through a pipe, as a person runs it; install.sh is handed the same arguments and is not run.
mkdir -p "$W/lstub"
printf '#!/bin/sh\necho 0\n' > "$W/lstub/id"
cat > "$W/lstub/bash" <<EOF
#!/bin/sh
# stands in for the bash that would run install.sh: record, check the unpacked tree, run nothing
d=\$(dirname "\$1")
{ echo "ARGS \$*"; echo "REMOVE \$SK_REMOVE"; for f in install.sh skd/daemon.py skd/cli.py ui/window.py ui/install-ui.sh tools/sk-reset packaging/scriptkitty.service packaging/config.toml; do [ -f "\$d/\$f" ] && echo "HAS \$f"; done
  find "\$d" -name __pycache__ | grep -q . && echo PYCACHE
  cmp -s "\$d/skd/daemon.py" "$R/skd/daemon.py" && echo SAME; } > "$W/linux.log"
EOF
chmod 755 "$W/lstub/"*
msg=$(cat "$D/install-linux.sh" | PATH="$W/lstub:$PATH" /bin/bash -s -- --uninstall 2>&1); rc=$?
log=$(cat "$W/linux.log" 2>/dev/null)
case "$log" in *"--uninstall"*) pass "linux: piped, install.sh gets the arguments (--uninstall)" ;; *) fail "linux: args: $log" ;; esac
grep -qx 'REMOVE curl -fsSL https://example.invalid/sk/install-linux.sh | sudo bash -s -- --uninstall' <<<"$log" \
  && pass "linux: install.sh is told the remove line that still works afterwards" || fail "linux: remove line: $log"
[ "$(grep -c '^HAS' <<<"$log")" = 8 ] && pass "linux: the unpacked tree has all 8 files install.sh reads" || fail "linux: tree: $log"
grep -q PYCACHE <<<"$log" && fail "linux: __pycache__ was packed" || pass "linux: no __pycache__ packed"
grep -q SAME <<<"$log" && pass "linux: daemon.py inside is the source byte for byte" || fail "linux: daemon.py differs"
[ $rc = 0 ] && [ -z "$msg" ] && pass "linux: exits 0 and says nothing of its own (cleanup trap clean)" || fail "linux: rc=$rc $msg"
# control: a damaged payload is refused before anything runs
rm -f "$W/linux.log"
sed 's/^PAYLOAD=\x27H4sI/PAYLOAD=\x27H4sJ/' "$D/install-linux.sh" > "$W/bad-linux.sh"
msg=$(PATH="$W/lstub:$PATH" /bin/bash "$W/bad-linux.sh" 2>&1); rc=$?
[ $rc -ne 0 ] && [ ! -e "$W/linux.log" ] && grep -q 'damaged' <<<"$msg" \
  && pass "CONTROL linux: a damaged payload is refused, install.sh not run" || fail "linux control: rc=$rc $msg"

# --- Mac: through a pipe, into DESTDIR, every Mac command stubbed.
S="$W/mstub"; mkdir -p "$S" "$W/fakepy/python/bin"
printf '#!/bin/sh\necho 3\n' > "$W/fakepy/python/bin/python3"; chmod 755 "$W/fakepy/python/bin/python3"
tar -C "$W/fakepy" -czf "$W/fake.tgz" python
PIN=9c985cbf327425873469896ce748c7134b6deca8edb81e93c589ad2fc5aff445
mk() { printf '#!/bin/sh\n%s\n' "$2" > "$S/$1"; chmod 755 "$S/$1"; }
mk uname 'case "$1" in -s) echo Darwin;; -m) echo arm64;; esac'
mk sw_vers 'echo 14.5'
mk id 'echo 0'
mk sysctl 'echo 1'
mk chown ':'
mk sudo ':'
mk open ':'
mk sleep ':'
mk stat 'echo dev'
mk launchctl "echo \"launchctl \$*\" >> $W/order.log; echo \"\$*\" >> $W/launchctl.log; [ \"\$1\" = print ] && echo 'state = running'; exit 0"
mk curl "o=''; while [ \$# -gt 0 ]; do [ \"\$1\" = -o ] && o=\$2; shift; done; echo CURL >> $W/curl.log; cp $W/fake.tgz \"\$o\""
# shasum: the pinned hash for the stand-in Python tarball (that is what is stubbed), the real hash for anything else
mk shasum "f=\$3; case \"\$f\" in *.tar.gz) echo \"\${SK_FAKE_PYSHA:-$PIN}  \$f\";; *) sha256sum \"\$f\";; esac"
# xattr: logs how it was called; with SK_FAKE_QUAR set, a listing (-rl) shows a quarantine mark still on a file
mk xattr "echo \"xattr \$*\" >> $W/order.log; echo \"\$*\" >> $W/xattr.log; case \"\$1\" in -rl) [ -n \"\${SK_FAKE_QUAR:-}\" ] && echo \"\$2/python/bin/python3: com.apple.quarantine: 0083;5ff;Safari;\";; esac; exit 0"
T="$W/root"
cat "$D/install-mac.sh" | PATH="$S:$PATH" DESTDIR="$T" SUDO_USER=dev /bin/bash -s > "$W/mac.out" 2>&1; rc=$?
L="$T/Library/Application Support/ScriptKitty"
[ $rc = 0 ] && pass "mac: piped install exits 0" || fail "mac: rc=$rc $(tail -3 "$W/mac.out")"
cmp -s "$L/mac.py" "$R/skd/mac.py" && pass "mac: mac.py inside is the source byte for byte" || fail "mac: mac.py"
CP="$T/Library/LaunchDaemons/com.scriptkitty.cloud.plist"
cmp -s "$L/cloud.py" "$R/skd/cloud.py" && cmp -s "$L/cloudcert.py" "$R/skd/cloudcert.py" && [ -f "$CP" ] && ! grep -q "$T" "$CP" \
  && grep -q '<string>/Library/Application Support/ScriptKitty/python/bin/python3</string>' "$CP" && grep -q '<string>/Library/Application Support/ScriptKitty/cloud.py</string>' "$CP" \
  && ! grep -q 'bootstrap system.*cloud' "$W/launchctl.log" \
  && pass "mac: the cloud engine is in place (cloud.py, cloudcert.py), its LaunchDaemon runs it with ScriptKitty's Python at the real path and is not loaded before sk cloud setup" \
  || fail "mac: cloud engine: $(ls "$L" 2>&1 | tr '\n' ' ') $(cat "$W/launchctl.log")"
# row m4: nothing installed carries the mark Gatekeeper asks about; taken off before launchd starts anything
stripped() { grep -qF -- "-dr com.apple.quarantine $1" "$2" 2>/dev/null; }
stripped "$L" "$W/xattr.log" && pass "mac: the download mark (com.apple.quarantine) is taken off everything installed (xattr -dr on the program folder)" \
  || fail "mac: no xattr -dr com.apple.quarantine on $L: $(cat "$W/xattr.log" 2>&1 | head -3)"
[ "$(grep -n '^xattr -dr' "$W/order.log" | head -1 | cut -d: -f1 || echo 99)" -lt "$(grep -n '^launchctl bootstrap system' "$W/order.log" | head -1 | cut -d: -f1)" ] 2>/dev/null \
  && pass "mac: the mark is taken off before launchd is asked to start the service" || fail "mac: order: $(tr '\n' '|' < "$W/order.log")"
! grep -q 'download mark' "$W/mac.out" && pass "mac: with no mark left it says nothing about one" || fail "mac: a note about a mark with none left: $(grep 'download mark' "$W/mac.out")"
# CONTROL: the same installer with the strip removed leaves the check without its line
rm -rf "$W/root5"; rm -f "$W/xattr.log"; grep -v 'xattr -dr com.apple.quarantine' "$D/install-mac.sh" > "$W/im-nostrip.sh"
PATH="$S:$PATH" DESTDIR="$W/root5" /bin/bash "$W/im-nostrip.sh" > "$W/mac5.out" 2>&1
stripped "$W/root5/Library/Application Support/ScriptKitty" "$W/xattr.log" && fail "mac control: the strip is gone and the check still sees it" \
  || pass "CONTROL mac: an installer without the strip line is caught by the same check (no xattr -dr call)"
# CONTROL: a mark that stayed (the stub lists one after the strip) is said, with the command to look
rm -rf "$W/root6"; SK_FAKE_QUAR=1 PATH="$S:$PATH" DESTDIR="$W/root6" /bin/bash "$D/install-mac.sh" > "$W/mac6.out" 2>&1
grep -q 'macOS.s download mark (com.apple.quarantine) is still on some of ScriptKitty.s files' "$W/mac6.out" && grep -q 'xattr -rl "/Library/Application Support/ScriptKitty" | grep quarantine' "$W/mac6.out" \
  && pass "CONTROL mac: a mark that stays is said, with the command to look" || fail "mac: leftover mark not said: $(tail -4 "$W/mac6.out" | tr '\n' ' ')"
rm -f "$W/curl.log"
cmp -s "$L/ui/window.py" "$R/ui/window.py" && cmp -s "$L/ui/mac_tray.js" "$R/ui/mac_tray.js" && [ -f "$L/ui/web/room.html" ] \
  && [ ! -e "$L/ui/dev" ] && [ ! -e "$L/ui/win_tray.py" ] && pass "mac: the window and the cat are in place, builders' files left out" \
  || fail "mac: ui: $(ls "$L/ui" 2>&1 | tr '\n' ' ')"
A="$T/Library/LaunchAgents/com.scriptkitty.tray.plist"
grep -q 'tray.py' "$A" && ! grep -q "$T" "$A" && pass "mac: the cat's LaunchAgent runs the real path" || fail "mac: LaunchAgent: $(cat "$A" 2>&1 | head -5)"
[ -x "$L/python/bin/python3" ] && grep -q 'install_only' "$L/python/.scriptkitty-pin" && pass "mac: Python in place with its pin" || fail "mac: python"
P="$T/Library/LaunchDaemons/com.scriptkitty.mac.plist"
grep -q '<string>/Library/Application Support/ScriptKitty/ScriptKitty</string>' "$P" && ! grep -q "$T" "$P" && ! grep -q 'python' "$P" \
  && pass "mac: the plist runs ScriptKitty's own launcher at the real path, not Python, not the test folder (row x13)" || fail "mac: plist: $(grep -A3 ProgramArguments "$P" 2>&1 | tr -s ' \n' ' ')"
cmp -s "$L/ScriptKitty" "$R/packaging/mac-launcher/ScriptKitty" && [ -x "$L/ScriptKitty" ] \
  && pass "mac: the launcher in place is the committed one, executable" || fail "mac: launcher: $(ls -l "$L/ScriptKitty" 2>&1)"
grep -q 'ScriptKitty' "$T/usr/local/bin/sk" && grep -q 'uninstall.sh' "$T/usr/local/bin/sk" && pass "mac: sk command with restart and uninstall" || fail "mac: sk"
grep -q '^bootstrap system' "$W/launchctl.log" && pass "mac: launchctl bootstrap called" || fail "mac: launchctl: $(cat "$W/launchctl.log")"
grep -q '^    /Library/Application Support/ScriptKitty/ScriptKitty$' "$W/mac.out" && grep -q 'Full Disk Access' "$W/mac.out" && ! grep -q 'python3' "$W/mac.out" \
  && pass "mac: names the launcher as the Full Disk Access path, and no Python (row x13)" || fail "mac: FDA line: $(grep -A3 'Full Disk' "$W/mac.out" | tr '\n' ' ')"
grep -q 'tccutil reset SystemPolicyAllFiles com.scriptkitty.launcher' "$L/uninstall.sh" && grep -q 'still listed in System Settings > Privacy & Security > Full Disk Access, select it there and press -' "$L/uninstall.sh" \
  && pass "mac: the installed uninstall.sh tries to take the launcher's grant off the list, and says where to take it off by hand" || fail "mac: uninstall.sh: no tccutil reset or no words for the list"
# second run keeps the pinned Python (no download), and says nothing about an old python3.13 grant
rm -f "$W/curl.log"
PATH="$S:$PATH" DESTDIR="$T" /bin/bash "$D/install-mac.sh" > "$W/mac-again.out" 2>&1
[ ! -e "$W/curl.log" ] && pass "mac: a second install keeps the pinned Python (no download)" || fail "mac: downloaded again"
! grep -q 'python3.13' "$W/mac-again.out" && pass "CONTROL mac: over an install that has the launcher, no word about python3.13" || fail "mac: python3.13 named over a launcher install"
# over an earlier ScriptKitty (its Python, no launcher: the grant was asked for python3.13), it says to take that grant away
rm -f "$L/ScriptKitty"
PATH="$S:$PATH" DESTDIR="$T" /bin/bash "$D/install-mac.sh" > "$W/mac-old.out" 2>&1
grep -q 'Select python3.13 there and press -' "$W/mac-old.out" && [ -x "$L/ScriptKitty" ] \
  && pass "mac: over an earlier install (Python, no launcher) it says to remove python3.13 from Full Disk Access" || fail "mac: old grant: $(tail -4 "$W/mac-old.out" | tr '\n' ' ')"
PATH="$S:$PATH" DESTDIR="$T" /bin/bash "$D/install-mac.sh" --uninstall >/dev/null 2>&1
[ ! -e "$L" ] && [ ! -e "$P" ] && [ ! -e "$A" ] && [ ! -e "$CP" ] && [ ! -e "$T/usr/local/bin/sk" ] && pass "mac: --uninstall removes it (the cloud engine's LaunchDaemon too)" || fail "mac: uninstall left files"
# control: a Python tarball with the wrong hash stops before anything is changed
rm -rf "$W/root2"
PATH="$S:$PATH" DESTDIR="$W/root2" SK_FAKE_PYSHA=00 /bin/bash "$D/install-mac.sh" > "$W/mac2.out" 2>&1; rc=$?
[ $rc -ne 0 ] && [ ! -e "$W/root2/Library" ] && grep -q 'SHA256 does not match' "$W/mac2.out" \
  && pass "CONTROL mac: a wrong Python hash stops it, nothing written" || fail "mac control: rc=$rc $(cat "$W/mac2.out")"
# control: a launcher that is not the pinned one stops it before anything is changed
rm -rf "$W/root4"; sed 's/^LAUNCHSHA=[0-9a-f]*/LAUNCHSHA=00/' "$D/install-mac.sh" > "$W/im-badl.sh"
PATH="$S:$PATH" DESTDIR="$W/root4" /bin/bash "$W/im-badl.sh" > "$W/mac4.out" 2>&1; rc=$?
[ $rc -ne 0 ] && [ ! -e "$W/root4/Library" ] && grep -q 'launcher in this installer is damaged' "$W/mac4.out" \
  && pass "CONTROL mac: a launcher with the wrong SHA256 stops it, nothing written" || fail "mac launcher control: rc=$rc $(cat "$W/mac4.out")"
# control: not a Mac
out=$(DESTDIR="$W/root3" /bin/bash "$D/install-mac.sh" 2>&1); rc=$?
[ $rc -ne 0 ] && grep -q 'installer for a Mac' <<<"$out" && pass "CONTROL mac: refuses on Linux" || fail "mac on linux: $out"

# --- Windows `sk uninstall`: sk.cmd must never be deleted while cmd is still reading it (the cosmetic "sk.cmd: The
# system cannot find the path specified"). Read from the installer's text: the uninstall branch must end the batch
# context with `(goto) 2>nul` BEFORE the del of itself, run nothing after it, and the .ps1 must keep sk.cmd then.
# NOT shown: cmd on a real Windows (nothing here runs cmd.exe).
cmdshape() { python3 - "$1" <<'PY'
import re, sys
s = open(sys.argv[1]).read()
m = re.search(r"-Value @\(\n((?:\s+.*\n)+?)\s+\}", s[s.index("'sk.cmd'") - 80:])
lines = [x.strip().strip(",") for x in m.group(1).splitlines()]
body = " | ".join(lines)
ok = ("(goto) 2>nul & del" in body and lines[-1].startswith("'@(goto) 2>nul & del")      # nothing runs after the self-delete
      and "-KeepCmd" in body and "goto sk_uninstall" in body and "KeepCmd" in s.split("$SK_UNINSTALL = @'")[1].split("'@")[0])
sys.exit(0 if ok else 1)
PY
}
cmdshape "$R/packaging/install-win.ps1" && pass "windows: sk.cmd deletes itself last (goto trick), uninstall.ps1 keeps it" || fail "windows: sk.cmd self-delete shape"
python3 -c 'import sys; open(sys.argv[2], "w").write(open(sys.argv[1]).read().replace("(goto) 2>nul & del /q", "(goto) 2>nul & echo /q"))' "$R/packaging/install-win.ps1" "$W/old.ps1"
cmdshape "$W/old.ps1" && fail "CONTROL windows: a sk.cmd without the self-delete still passes" || pass "CONTROL windows: a sk.cmd without the self-delete fails the check"

# the last line is all the suite shows: it names the FAIL rows (cut short)
echo "$ok ok, $bad FAIL${FAILS:+: $FAILS}"
[ $bad = 0 ]
