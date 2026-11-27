#!/usr/bin/env bash
# Makes the three one-file installers (Linux, Mac, Windows), each carrying the program inside it, so one line installs ScriptKitty:
#   Linux:    curl -fsSL BASE/install-linux.sh | sudo bash
#   Mac:      curl -fsSL BASE/install-mac.sh | sudo bash
#   Windows:  irm BASE/install-win.ps1 | iex          (in PowerShell; Windows asks for administrator rights)
# Usage: packaging/bundle.sh [--url BASE] [--out DIR]     (default DIR: dist/; BASE: where the files will be served)
# Publishing them anywhere is a separate step and is not done here.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE=""
OUT="$HERE/dist"
while [ $# -gt 0 ]; do
  case "$1" in
    --url) BASE="${2%/}"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    *) echo "usage: packaging/bundle.sh [--url BASE] [--out DIR]" >&2; exit 2 ;;
  esac
done
mkdir -p "$OUT"
sha() { sha256sum "$1" | cut -d' ' -f1; }
b64() { base64 -w0 "$1"; }

# Fill one line of the form  NAME=''  (or  $NAME = '' ) in a script with a value.  Base64 and SHA256 text
# and an https address carry no quote, so single quotes are safe; anything else is refused.
FILL_PY='
import re, sys
p, name = sys.argv[1], sys.argv[2]
val = sys.stdin.read()
if "\x27" in val or "\n" in val:
    sys.exit("bundle: the value for %s holds a quote or a line break" % name)
s = open(p, encoding="ascii").read()
pat = re.compile(r"^(\$?%s\s*=\s*)\x27\x27" % re.escape(name), re.M)
s, n = pat.subn(lambda m: m.group(1) + "\x27" + val + "\x27", s, count=1)
if n != 1:
    sys.exit("bundle: %s has no empty %s line" % (p, name))
open(p, "w", encoding="ascii", newline="").write(s)
'
fill() {  # file name value   (the value goes through stdin: an environment variable is capped at 128 KB)
  printf '%s' "$3" | python3 -I -c "$FILL_PY" "$1" "$2"
}

# The window and the cat travel with each installer; what only the people who build it need stays behind.
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
UI_EXCL=(--exclude=__pycache__ --exclude='*.pyc' --exclude=ui/dev --exclude=ui/room --exclude=ui/check_offline.py
         --exclude=ui/install-ui.sh --exclude=ui/uninstall-ui.sh --exclude=ui/README.md)

# Windows: win.py and ui\ as one zip inside the script (made with Python's zipfile: no zip tool needed)
mkdir -p "$T/win"
cp "$HERE/skd/win.py" "$T/win/win.py"
# ---- cloud engine (sk cloud ...): its two files travel beside win.py
cp "$HERE/skd/cloud.py" "$HERE/skd/cloudcert.py" "$T/win/"
( cd "$HERE" && tar "${UI_EXCL[@]}" --exclude=ui/mac_tray.py --exclude=ui/mac_tray.js -cf - ui ) | tar -xf - -C "$T/win"
python3 -I -c '
import os, sys, zipfile
top, out = sys.argv[1], sys.argv[2]
names = ["win.py", "cloud.py", "cloudcert.py"]
for d, subs, files in os.walk(os.path.join(top, "ui")):
    subs.sort()
    names += sorted(os.path.relpath(os.path.join(d, f), top) for f in files)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for n in names:
        zi = zipfile.ZipInfo(n.replace(os.sep, "/"), (2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        z.writestr(zi, open(os.path.join(top, n), "rb").read())
' "$T/win" "$T/win.zip"
W="$OUT/install-win.ps1"
cp "$HERE/packaging/install-win.ps1" "$W"
fill "$W" SK_ZIP_B64 "$(b64 "$T/win.zip")"
fill "$W" SK_ZIP_SHA "$(sha "$T/win.zip")"
[ -n "$BASE" ] && fill "$W" SK_URL "$BASE/install-win.ps1"
# Windows PowerShell reads a script fetched with irm by the server's charset, or Latin-1 without one; CRLF and
# plain ASCII read the same either way.
sed -i 's/\r*$/\r/' "$W"

# Mac: mac.py and ui/ as one tar.gz inside the script
mkdir -p "$T/mac"
cp "$HERE/skd/mac.py" "$T/mac/mac.py"
cp "$HERE/skd/cloud.py" "$HERE/skd/cloudcert.py" "$T/mac/"             # the cloud engine (sudo sk cloud setup starts it)
cp "$HERE/packaging/mac-launcher/ScriptKitty" "$T/mac/ScriptKitty"     # the launcher that holds Full Disk Access (row x13)
( cd "$HERE" && tar "${UI_EXCL[@]}" --exclude=ui/win_tray.py -cf - ui ) | tar -xf - -C "$T/mac"
tar -C "$T/mac" --owner=0 --group=0 --sort=name -czf "$T/mac.tgz" mac.py cloud.py cloudcert.py ScriptKitty ui
M="$OUT/install-mac.sh"
cp "$HERE/packaging/install-mac.sh" "$M"
fill "$M" SK_TGZ_B64 "$(b64 "$T/mac.tgz")"
fill "$M" SK_TGZ_SHA "$(sha "$T/mac.tgz")"
chmod 755 "$M"

# Linux: install.sh and what it reads, as one archive inside a shell script.
mkdir -p "$T/scriptkitty"
( cd "$HERE" && tar --exclude='__pycache__' --exclude='*.pyc' -cf - install.sh skd ui packaging tools ) | tar -xf - -C "$T/scriptkitty"
tar -C "$T" --owner=0 --group=0 --sort=name -czf "$T/sk.tgz" scriptkitty
L="$OUT/install-linux.sh"
{
  cat <<'EOF'
#!/bin/bash
# ScriptKitty for Linux in one file (made by packaging/bundle.sh). NOT TESTED as a one-line install.
#   curl -fsSL <where it is published>/install-linux.sh | sudo bash
#   to remove:  curl -fsSL <...>/install-linux.sh | sudo bash -s -- --uninstall
# It unpacks the program into a temporary folder and runs its install.sh with the same arguments.
set -u
EOF
  printf "SK_REMOVE='curl -fsSL %s/install-linux.sh | sudo bash -s -- --uninstall'\n" "${BASE:-<address>}"
  printf "PAYLOAD_SHA='%s'\n" "$(sha "$T/sk.tgz")"
  printf "PAYLOAD='%s'\n" "$(b64 "$T/sk.tgz")"
  cat <<'EOF'
# Everything runs from one function, so bash has read this whole file before any of it runs, even from a pipe.
main() {
  [ "$(id -u)" -eq 0 ] || { echo "Stopped: it needs to run as root (curl ... | sudo bash). Nothing was changed." >&2; return 1; }
  # a global, not local: the EXIT trap runs after main has returned
  SK_T=$(mktemp -d) || { echo "Stopped: could not make a temporary folder. Nothing was changed." >&2; return 1; }
  trap 'rm -rf "$SK_T"' EXIT
  printf '%s' "$PAYLOAD" | base64 -d > "$SK_T/sk.tgz" 2>/dev/null
  if [ "$(sha256sum "$SK_T/sk.tgz" | cut -d' ' -f1)" != "$PAYLOAD_SHA" ]; then
    echo "Stopped: the program inside this installer is damaged (its SHA256 does not match). Download it again. Nothing was changed." >&2
    return 1
  fi
  tar -xzf "$SK_T/sk.tgz" -C "$SK_T" || { echo "Stopped: the program could not be unpacked. Nothing was changed." >&2; return 1; }
  # the folder it runs from is gone once this ends: the line to remove it is this same one-liner
  SK_REMOVE="$SK_REMOVE" bash "$SK_T/scriptkitty/install.sh" "$@" </dev/null
}
main "$@"
EOF
} > "$L"
chmod 755 "$L"

for f in "$W" "$M" "$L"; do
  if LC_ALL=C grep -q -P '[^\x00-\x7F]' "$f"; then echo "bundle: $f is not plain ASCII" >&2; exit 1; fi
done

A="${BASE:-<address>}"
cat > "$OUT/ONE-LINE.txt" <<EOF
Linux (in a terminal):      curl -fsSL $A/install-linux.sh | sudo bash
Mac (in Terminal):          curl -fsSL $A/install-mac.sh | sudo bash
Windows (in PowerShell):    irm $A/install-win.ps1 | iex
EOF
echo "Made in $OUT:"
( cd "$OUT" && ls -l install-linux.sh install-mac.sh install-win.ps1 ONE-LINE.txt | awk '{print "  " $5 "  " $9}' )
[ -n "$BASE" ] || echo "No --url given: the lines in ONE-LINE.txt say <address>, and the Windows file cannot ask for administrator rights by itself."
