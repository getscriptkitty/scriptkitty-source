#!/usr/bin/env bash
# Pi check of the Windows Setup program (packaging/win-installer): builds the .exe with build.sh and looks inside it.
# Real: build.sh and makensis, the .exe it makes, 7z's reading of the NSIS archive and of the PE, the Python zip's SHA256
#       against the one pinned in packaging/install-win.ps1, pwsh's parser on the install script inside.
# NOT shown: that it installs, starts or uninstalls on Windows (the orchestrator runs it on a Windows VM), the UAC prompt,
#            the Start menu shortcut, the Apps & Features entry, the uninstaller's behaviour (the Pi can only see that it was built).
# Needs the pinned Python zip in $SK_BUILD_CACHE (default ~/.cache/scriptkitty-build); build.sh fetches it the first time.
set -u
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
sha() { sha256sum "$1" | cut -d' ' -f1; }
fin() { echo "$ok ok, $bad FAIL"; [ $bad = 0 ]; exit; }

command -v makensis >/dev/null || { fail "makensis is not installed (sudo apt-get install -y nsis): the .exe was not built"; fin; }
command -v 7z >/dev/null || { fail "7z is not installed: the .exe cannot be looked into"; fin; }

PYVER=$(sed -n "s/^[[:space:]]*\$PYVER = '\([0-9.]*\)'.*/\1/p" "$R/packaging/install-win.ps1" | head -1)
PYSHA=$(sed -n "s/^[[:space:]]*\$PYSHA = '\([0-9A-Fa-f]\{64\}\)'.*/\1/p" "$R/packaging/install-win.ps1" | head -1 | tr 'A-F' 'a-f')
PYNAME="python-$PYVER-embed-amd64.zip"
[ -n "$PYVER" ] && [ -n "$PYSHA" ] || { fail "could not read the pinned Python version and hash from install-win.ps1"; fin; }

VER=9.8.7
SK_BUILD_LOG="$W/makensis.log" bash "$R/packaging/win-installer/build.sh" --out "$W/out" --version "$VER" > "$W/build.out" 2>&1 \
  || { fail "build.sh: $(tail -3 "$W/build.out" | tr '\n' ' ')"; fin; }
X="$W/out/ScriptKitty-Setup-$VER.exe"
[ -s "$X" ] && pass "build.sh made ScriptKitty-Setup-$VER.exe ($(stat -c %s "$X") bytes)" || { fail "no .exe was made"; fin; }

# a PE file: "MZ", e_lfanew, then "PE\0\0"; and an NSIS archive that 7z can open
pe() { python3 -I -c '
import struct, sys
b = open(sys.argv[1], "rb").read()
ok = b[:2] == b"MZ" and len(b) > 0x40
if ok:
    o = struct.unpack_from("<I", b, 0x3C)[0]
    ok = b[o:o+4] == b"PE\0\0"
sys.exit(0 if ok else 1)' "$1"; }
pe "$X" && pass "the file is a PE executable (MZ + PE signature)" || fail "the file is not a PE executable"
head -c 3000 "$X" > "$W/trunc.exe"
if pe "$W/trunc.exe" && 7z l "$W/trunc.exe" 2>/dev/null | grep -q 'install-win.ps1'; then
  fail "CONTROL: a truncated copy still passes as the installer"
else
  pass "CONTROL: a truncated copy fails the PE-and-listing check"
fi

LST=$(7z l "$X" 2>&1)
grep -q 'Type = Nsis' <<<"$LST" && pass "7z reads it as an NSIS installer" || fail "7z does not read it as NSIS"
for f in 'payload/install-win.ps1' "payload/$PYNAME" 'scriptkitty.ico'; do
  grep -q -F "$f" <<<"$LST" && pass "the installer holds $f" || fail "the installer does not hold $f"
done
grep -q -F 'python-3.12' <<<"$LST" && fail "CONTROL: the listing shows a Python that was never packed" || pass "CONTROL: the listing does not show a name that was never packed"

mkdir "$W/x"; 7z x -y -o"$W/x" "$X" >/dev/null 2>&1
P="$W/x/\$PLUGINSDIR/payload"
[ "$(sha "$P/$PYNAME" 2>/dev/null)" = "$PYSHA" ] && pass "the embedded $PYNAME has the SHA256 install-win.ps1 pins" \
  || fail "the embedded Python zip does not have the pinned SHA256"
cp "$P/$PYNAME" "$W/bad.zip" && printf 'x' | dd of="$W/bad.zip" bs=1 seek=100 conv=notrunc 2>/dev/null
[ "$(sha "$W/bad.zip")" != "$PYSHA" ] && pass "CONTROL: one changed byte in the zip no longer matches the pinned SHA256" || fail "CONTROL: a damaged zip still matches"

# the install script inside is the one the one-line install serves (bundle.sh), and it knows -BundleDir
bash "$R/packaging/bundle.sh" --out "$W/bundle" >/dev/null 2>&1
[ "$(sha "$P/install-win.ps1" 2>/dev/null)" = "$(sha "$W/bundle/install-win.ps1")" ] \
  && pass "the install-win.ps1 inside is byte for byte what bundle.sh makes (win.py and ui\\ in it)" || fail "the install-win.ps1 inside differs from bundle.sh's"
grep -a -q -e '-BundleDir' "$P/install-win.ps1" && pass "it has the -BundleDir (offline Python) parameter" || fail "no -BundleDir in the install script inside"
grep -a -q "SK_ZIP_B64 = '[A-Za-z0-9+/=]\{100,\}'" "$P/install-win.ps1" && pass "it carries the program (SK_ZIP_B64 filled)" || fail "SK_ZIP_B64 is empty"
if command -v pwsh >/dev/null; then
  e=$(SKF="$P/install-win.ps1" pwsh -NoProfile -Command '$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile($env:SKF,[ref]$t,[ref]$e);$e.Count')
  [ "$e" = 0 ] && pass "pwsh parses the install script inside" || fail "the install script inside has $e parse errors"
else
  fail "pwsh not found: the install script inside was not parsed"
fi

# the icon: an ICO holding two PNG pictures
python3 -I -c '
import struct, sys
b = open(sys.argv[1], "rb").read()
res, typ, n = struct.unpack_from("<HHH", b, 0)
ok = (res, typ, n) == (0, 1, 2) and b.count(b"\x89PNG\r\n\x1a\n") == 2
sys.exit(0 if ok else 1)' "$W/x/scriptkitty.ico" && pass "scriptkitty.ico is an ICO of the cat (two PNG pictures)" || fail "scriptkitty.ico is not the expected ICO"

# one UAC prompt: the manifest asks for an administrator, and the version resource carries the version
mkdir "$W/pe"; 7z x -y -tPE -o"$W/pe" "$X" >/dev/null 2>&1
grep -a -r -q 'requireAdministrator' "$W/pe/.rsrc/MANIFEST" 2>/dev/null && pass "the manifest asks for administrator rights (requireAdministrator)" || fail "no requireAdministrator in the manifest"
python3 -I -c '
import sys
t = open(sys.argv[1], "rb").read().decode("utf-16-le", "ignore")
sys.exit(0 if ("ProductVersion" in t and sys.argv[2] in t and "ScriptKitty" in t) else 1)' "$W/pe/.rsrc/version.txt" "$VER" \
  && pass "the version resource says ScriptKitty $VER" || fail "the version resource does not carry ScriptKitty $VER"

# the uninstaller is inside (WriteUninstaller; the NSIS archive does not list it as a file): makensis reports its pages and section
grep -q '^Uninstall: 2 pages.*1 section' "$W/makensis.log" && pass "makensis built an uninstaller (Uninstall: 2 pages, 1 section)" || fail "no uninstaller in makensis's report"
grep -q '^Install: 3 pages.*1 section' "$W/makensis.log" && pass "and the installer: 3 pages, 1 section" || fail "unexpected installer shape in makensis's report"
printf 'Section "Install"\nSectionEnd\n' > "$W/bare.nsi"
if makensis -V3 -DOUTFILE="$W/bare.exe" "$W/bare.nsi" 2>&1 | grep -q '^Uninstall:'; then
  fail "CONTROL: a script with no uninstaller still reports one"
else
  pass "CONTROL: a script with no uninstaller reports none"
fi

# the hash gate can fail: a cache holding a damaged zip stops the build and no .exe appears
mkdir "$W/cache"; cp "$W/bad.zip" "$W/cache/$PYNAME"
SK_BUILD_CACHE="$W/cache" bash "$R/packaging/win-installer/build.sh" --out "$W/out2" --version "$VER" > "$W/b2.out" 2>&1; rc=$?
[ $rc -ne 0 ] && [ ! -e "$W/out2/ScriptKitty-Setup-$VER.exe" ] && grep -q 'does not match the SHA256' "$W/b2.out" \
  && pass "CONTROL: a damaged Python zip in the cache stops build.sh, no .exe made" || fail "damaged cache: rc=$rc $(tail -2 "$W/b2.out" | tr '\n' ' ')"

# neither the zip nor the .exe can go into git
git -C "$R" check-ignore -q "dist/ScriptKitty-Setup-$VER.exe" && git -C "$R" check-ignore -q "$PYNAME" \
  && pass ".gitignore holds the .exe and the Python zip" || fail ".gitignore does not hold the .exe or the Python zip"
# the Welcome and Finish pages show the cat, not NSIS's blue computer: the picture inside is a 164 x 314 24-bit .bmp that holds the
# cat's pink ears and its lilac body (the room's night colours around it); the default picture holds none of them
catbmp() { python3 -I -c '
import struct, sys
b = open(sys.argv[1], "rb").read()
if b[:2] != b"BM":
    sys.exit(1)
off, = struct.unpack_from("<I", b, 10)
w, h, planes, bpp = struct.unpack_from("<iiHH", b, 18)
if (w, abs(h), bpp) != (164, 314, 24):
    sys.exit(1)
px = {tuple(b[i:i + 3]) for i in range(off, len(b) - 2, 3)}
sys.exit(0 if (0xD8, 0x4F, 0xFF) in px and (0xFF, 0xA2, 0xC9) in px else 1)' "$1"; }
WB="$W/x/\$PLUGINSDIR/modern-wizard.bmp"
catbmp "$WB" && pass "the Welcome/Finish picture inside is the cat (164x314, 24-bit, its pink and lilac in it)" || fail "the Welcome/Finish picture is not the cat"
printf '!include "MUI2.nsh"\nOutFile "%s/mui.exe"\n!insertmacro MUI_PAGE_WELCOME\n!insertmacro MUI_LANGUAGE "English"\nSection\nSectionEnd\n' "$W" > "$W/mui.nsi"
if makensis -V1 "$W/mui.nsi" >/dev/null 2>&1; then
  mkdir "$W/mui"; 7z x -y -o"$W/mui" "$W/mui.exe" >/dev/null 2>&1
  if catbmp "$W/mui/\$PLUGINSDIR/modern-wizard.bmp"; then fail "CONTROL: NSIS's own default picture passes as the cat"; else pass "CONTROL: NSIS's default picture does not pass the cat check"; fi
else
  fail "CONTROL: the default-picture installer could not be built"
fi
fin
