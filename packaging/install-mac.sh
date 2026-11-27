#!/bin/bash
# ScriptKitty for macOS: install, or remove with --uninstall.  Run on GitHub's macOS 15, never on a person's own Mac.
#   One line, in Terminal:  curl -fsSL <where it is published>/install-mac.sh | sudo bash
#   This is the Mac's first way in (row m4): the .pkg is unsigned and Gatekeeper refuses a downloaded one ("Not Opened"),
#   but Gatekeeper judges only files carrying com.apple.quarantine, which a browser sets and curl in Terminal does not.
#   From a checkout:        sudo bash packaging/install-mac.sh
#   To remove:              sudo sk uninstall     (or: sudo bash install-mac.sh --uninstall)
# It brings its own Python (python-build-standalone, pinned, checked against its SHA256), because a Mac
# without Apple's developer tools has only a stub at /usr/bin/python3, which a background service cannot run.
# That Python lives in ScriptKitty's own folder; nothing else on the machine is changed by it.
# Offline: put the Python tarball next to this script.
# It also puts the window and the cat (the program's ui folder) next to mac.py, and a LaunchAgent that shows
# the cat in the menu bar of every user at login. `sk window` opens the window (without sudo).
# The program goes under /Library/Application Support, not /usr/local: on a Mac with Homebrew /usr/local
# belongs to the user, and a program running as the user must not be able to swap the code a root service runs.
set -u

D="${DESTDIR:-}"                       # only for the check on Linux (tests/mac/check-install-mac.sh)
LIB="$D/Library/Application Support/ScriptKitty"
BIN="$D/usr/local/bin/sk"
PLIST="$D/Library/LaunchDaemons/com.scriptkitty.mac.plist"
CLOUD_PLIST="$D/Library/LaunchDaemons/com.scriptkitty.cloud.plist"
CLOUD_LABEL=com.scriptkitty.cloud
CLOUD_STATE=/var/db/scriptkitty/cloud      # the engine's own folder (its CA and held keys): set up by `sudo sk cloud setup`
CLOUD_CA=/Library/ScriptKitty-ca           # the copy of its certificate the agent reads
CLOUD_LOG=/var/log/scriptkitty-cloud.log
LABEL=com.scriptkitty.mac
AGENT_LABEL=com.scriptkitty.tray
AGENT="$D/Library/LaunchAgents/$AGENT_LABEL.plist"
LOG=/var/log/scriptkitty-mac.log
REAL_LIB="/Library/Application Support/ScriptKitty"   # the path the service and the sk command use
PYTAG=20261021
PYVER=3.13.17
# Filled by packaging/bundle.sh for the one-line install: a .tar.gz holding mac.py at its top and the ui folder.
# Empty: mac.py and ui/ are taken from this checkout.
SK_TGZ_B64=''
SK_TGZ_SHA=''
# ScriptKitty's own launcher (packaging/mac-launcher, row x13): the one program that holds Full Disk Access. It only starts
# the service, as root from launchd. Built on GitHub's Mac, ad-hoc signed; the .pkg and the one-line install carry this file.
LAUNCHSHA=c216d21a7c32733d72ceff1f542e791c534d078baf1584521d5ee542ba36e1a9

say() { printf '%s\n' "$*"; }
die() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }

# The uid of the person sitting at this Mac (the console user), or nothing: nobody logged in, or only root.
console_uid() {
  u=$(stat -f %Su /dev/console 2>/dev/null) || u="${SUDO_USER:-}"
  case "$u" in ""|root|loginwindow) return 0 ;; esac
  cuid=$(id -u "$u" 2>/dev/null) || return 0
  case "$cuid" in ""|*[!0-9]*|0) return 0 ;; esac
  printf '%s' "$cuid"
}

[ "$(uname -s)" = Darwin ] || die "this is the installer for a Mac. On Linux use install.sh; on Windows, install-win.ps1. Nothing was changed."
[ "$(id -u)" -eq 0 ] || die "it needs to run as root: curl -fsSL <address>/install-mac.sh | sudo bash. Nothing was changed."

if [ "${1:-}" = "--uninstall" ]; then
  # the installed uninstall.sh stops every cat and names what is left with its size and the command (exam 21 Nov, finding 11)
  [ -z "$D" ] && [ -f "$REAL_LIB/uninstall.sh" ] && exec /bin/bash "$REAL_LIB/uninstall.sh"
  launchctl bootout "system/$LABEL" >/dev/null 2>&1 || true
  launchctl bootout "system/$CLOUD_LABEL" >/dev/null 2>&1 || true
  CUID=$(console_uid)
  [ -n "$CUID" ] && { launchctl bootout "gui/$CUID/$AGENT_LABEL" >/dev/null 2>&1 || true; }
  rm -f "$PLIST" "$CLOUD_PLIST" "$AGENT"
  rm -rf "$D$CLOUD_CA"
  [ -z "$D" ] && { tccutil reset SystemPolicyAllFiles com.scriptkitty.launcher >/dev/null 2>&1 || true; }
  [ -z "$D" ] && pkgutil --forget com.scriptkitty.mac.pkg >/dev/null 2>&1   # the receipt, if it was installed from the .pkg
  if [ -f "$BIN" ] && grep -q 'ScriptKitty' "$BIN"; then rm -f "$BIN"; fi
  rm -rf "$LIB"
  say "ScriptKitty is stopped and removed. A cat already showing in someone's menu bar goes at their next login."
  say "Left in place on purpose: the diary in /var/db/scriptkitty and the kept old versions in the .scriptkitty"
  say "folder at the top of each disk (/System/Volumes/Data/.scriptkitty). They hold deleted data; remove them by hand when sure."
  say "If ScriptKitty is still listed in System Settings > Privacy & Security > Full Disk Access, select it there and press -."
  exit 0
fi

MAJOR=$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)
[ "${MAJOR:-0}" -ge 11 ] 2>/dev/null || die "ScriptKitty needs macOS 11 or later (this is $(sw_vers -productVersion 2>/dev/null)). Nothing was changed."

case "$(uname -m)" in
  arm64) ARCH=aarch64 ;;
  x86_64) if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then ARCH=aarch64; else ARCH=x86_64; fi ;;
  *) die "this Mac's processor ($(uname -m)) is not one ScriptKitty has a Python for. Nothing was changed." ;;
esac
case "$ARCH" in
  aarch64) PYSHA=9c985cbf327425873469896ce748c7134b6deca8edb81e93c589ad2fc5aff445 ;;
  x86_64)  PYSHA=b7d7c2dd63545cabe996191b6f20f0b652c7de123d9ca451dda7e5f1ebbcbbbc ;;
esac
TAR="cpython-$PYVER+$PYTAG-$ARCH-apple-darwin-install_only.tar.gz"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PYTAG/cpython-$PYVER%2B$PYTAG-$ARCH-apple-darwin-install_only.tar.gz"

# Where this script sits, when it was run from a file (piped into bash it has no folder of its own).
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/scriptkitty.XXXXXX") || die "could not make a temporary folder. Nothing was changed."
trap 'rm -rf "$TMP"' EXIT

sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }
if base64 -D </dev/null >/dev/null 2>&1; then B64D="base64 -D"; else B64D="base64 -d"; fi

# 1. mac.py and the ui folder, before anything is changed.
MACPY=""; UI=""
if [ -n "$SK_TGZ_B64" ]; then
  printf '%s' "$SK_TGZ_B64" | $B64D > "$TMP/sk.tgz" || die "the program inside this installer could not be unpacked. Nothing was changed."
  [ "$(sha256 "$TMP/sk.tgz")" = "$SK_TGZ_SHA" ] || die "the program inside this installer is damaged (its SHA256 does not match). Download it again. Nothing was changed."
  mkdir -p "$TMP/sk" && tar -xzf "$TMP/sk.tgz" -C "$TMP/sk" || die "the program inside this installer could not be unpacked. Nothing was changed."
  [ -f "$TMP/sk/mac.py" ] || die "mac.py was not inside this installer. Nothing was changed."
  MACPY="$TMP/sk/mac.py"; UI="$TMP/sk/ui"; LAUNCHER="$TMP/sk/ScriptKitty"; CLOUDSRC="$TMP/sk"
elif [ -n "$HERE" ] && [ -f "$HERE/../skd/mac.py" ]; then
  MACPY="$HERE/../skd/mac.py"; UI="$HERE/../ui"; LAUNCHER="$HERE/mac-launcher/ScriptKitty"; CLOUDSRC="$HERE/../skd"
elif [ -n "$HERE" ] && [ -f "$HERE/mac.py" ]; then
  MACPY="$HERE/mac.py"; UI="$HERE/ui"; LAUNCHER="$HERE/ScriptKitty"; CLOUDSRC="$HERE"
else
  die "mac.py was not found inside this installer or next to it. Nothing was changed."
fi
[ -f "$LAUNCHER" ] || die "ScriptKitty's launcher was not found inside this installer or next to it. Nothing was changed."
[ "$(sha256 "$LAUNCHER")" = "$LAUNCHSHA" ] || die "ScriptKitty's launcher in this installer is damaged (its SHA256 does not match). Download it again. Nothing was changed."
# The cloud engine (cloud.py and its certificate maker) is optional too: without it only the files are kept, as before.
HAVE_CLOUD=""
if [ -f "$CLOUDSRC/cloud.py" ] && [ -f "$CLOUDSRC/cloudcert.py" ]; then
  HAVE_CLOUD=1
else
  say "The cloud engine was not found next to this installer, so it is left out. ScriptKitty keeps files as usual."
fi
# The window and the cat are optional: without them protection is installed as before.
HAVE_UI=""
if [ -f "$UI/window.py" ] && [ -f "$UI/tray.py" ] && [ -d "$UI/web" ]; then
  HAVE_UI=1
else
  say "The window and the cat were not found next to this installer, so they are left out. ScriptKitty protects as usual; use: sudo sk"
fi

# 2. Python: keep the one already installed if it is this pin, else get it.
PY="$LIB/python/bin/python3"
if [ -x "$PY" ] && [ "$(cat "$LIB/python/.scriptkitty-pin" 2>/dev/null)" = "$TAR" ]; then
  NEWPY=""
else
  SRC=""
  [ -n "$HERE" ] && [ -f "$HERE/$TAR" ] && SRC="$HERE/$TAR"
  if [ -z "$SRC" ]; then
    say "Getting Python $PYVER for ScriptKitty's own use (25 MB, from github.com/astral-sh/python-build-standalone)..."
    curl -fsSL --proto '=https' --tlsv1.2 -o "$TMP/$TAR" "$URL" \
      || die "could not download Python ($URL). Put $TAR next to this script and run it again. Nothing was changed."
    SRC="$TMP/$TAR"
  fi
  [ "$(sha256 "$SRC")" = "$PYSHA" ] || die "$SRC is not the Python package it should be (its SHA256 does not match). Nothing was changed."
  mkdir -p "$TMP/py" && tar -xzf "$SRC" -C "$TMP/py" || die "the Python package could not be unpacked. Nothing was changed."
  NEWPY="$TMP/py/python"
  [ "$("$NEWPY/bin/python3" -c 'import sys, ctypes, json, fcntl, queue, sqlite3; print(sys.version_info[0])' 2>/dev/null)" = 3 ] \
    || die "the downloaded Python does not run on this Mac. Nothing was changed."
  printf '%s\n' "$TAR" > "$NEWPY/.scriptkitty-pin"
fi

# 3. Put it in place. From here on, things change.
launchctl bootout "system/$LABEL" >/dev/null 2>&1 || true
CLOUD_WAS_ON=""
launchctl print "system/$CLOUD_LABEL" >/dev/null 2>&1 && CLOUD_WAS_ON=1     # set up before: it is started again below
launchctl bootout "system/$CLOUD_LABEL" >/dev/null 2>&1 || true
CUID=$(console_uid)
[ -n "$CUID" ] && { launchctl bootout "gui/$CUID/$AGENT_LABEL" >/dev/null 2>&1 || true; }
# an earlier ScriptKitty asked for Full Disk Access for its Python; that grant now belongs to the launcher (row x13)
OLDGRANT=""
[ -x "$LIB/python/bin/python3" ] && [ ! -e "$LIB/ScriptKitty" ] && OLDGRANT=1
mkdir -p "$LIB" "$(dirname "$BIN")" "$(dirname "$PLIST")"
if [ -n "$NEWPY" ]; then
  rm -rf "$LIB/python"
  mv "$NEWPY" "$LIB/python"
fi
cp "$MACPY" "$LIB/mac.py"
rm -f "$LIB/cloud.py" "$LIB/cloudcert.py"
if [ -n "$HAVE_CLOUD" ]; then
  cp "$CLOUDSRC/cloud.py" "$LIB/cloud.py" && cp "$CLOUDSRC/cloudcert.py" "$LIB/cloudcert.py" \
    || die "the cloud engine could not be put in place. The program is partly in place; run the installer again, or remove it with: sudo sk uninstall"
fi
# a new file, not written over the old one: macOS can kill a signed program whose file was changed in place
rm -f "$LIB/ScriptKitty" && cp "$LAUNCHER" "$LIB/ScriptKitty" \
  || die "the launcher could not be put in place. The program is partly in place; run the installer again, or remove it with: sudo sk uninstall"
rm -rf "$LIB/ui"
if [ -n "$HAVE_UI" ]; then
  mkdir -p "$LIB/ui" && cp -R "$UI"/. "$LIB/ui"/ || die "the window's files could not be copied. The program is partly in place; run the installer again, or remove it with: sudo sk uninstall"
  # what only the people who build it need
  rm -rf "$LIB/ui/dev" "$LIB/ui/check_offline.py" "$LIB/ui/install-ui.sh" "$LIB/ui/uninstall-ui.sh" "$LIB/ui/README.md"
  find "$LIB/ui" -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null
  mkdir -p "$(dirname "$AGENT")"
fi

cat > "$LIB/uninstall.sh" <<EOF
#!/bin/bash
# Written by install-mac.sh. Stops and removes ScriptKitty; the diary and the kept copies stay.
[ "\$(id -u)" -eq 0 ] || { echo "Run it with sudo: sudo sk uninstall" >&2; exit 1; }
launchctl bootout system/$LABEL >/dev/null 2>&1 || true
launchctl bootout system/$CLOUD_LABEL >/dev/null 2>&1 || true
# the cat of everyone who has one showing, not only the person at the screen (exam 21 Nov, finding 11)
for cuid in \$(ps -axo uid=,command= 2>/dev/null | awk '/mac_tray/ && \$1 != 0 {print \$1}' | sort -u) \$(stat -f %u /dev/console 2>/dev/null); do
  [ "\$cuid" = 0 ] || launchctl bootout "gui/\$cuid/$AGENT_LABEL" >/dev/null 2>&1 || true
  [ "\$cuid" = 0 ] || launchctl bootout "gui/\$cuid/com.scriptkitty.fda-pane" >/dev/null 2>&1 || true
done
pkill -f "$REAL_LIB/ui/mac_tray" >/dev/null 2>&1 || true
# the service's socket: the service ends at the bootout above and its socket file stays until the Mac starts again
# (real Mac run 27: /var/run/scriptkitty.sock was left after this uninstall)
rm -f /var/run/scriptkitty.sock
rm -f "/Library/LaunchDaemons/$LABEL.plist" "/Library/LaunchDaemons/$CLOUD_LABEL.plist" "/Library/LaunchAgents/$AGENT_LABEL.plist"
rm -rf "$CLOUD_CA"
# its Full Disk Access, off the list (the grant is held by the launcher, com.scriptkitty.launcher). Real Mac run 12: the
# rows stayed after this, so the person is also told where to take it off by hand
tccutil reset SystemPolicyAllFiles com.scriptkitty.launcher >/dev/null 2>&1 || true
pkgutil --forget com.scriptkitty.mac.pkg >/dev/null 2>&1 || true
if [ -f /usr/local/bin/sk ] && grep -q 'ScriptKitty' /usr/local/bin/sk; then rm -f /usr/local/bin/sk; fi
sleep 1
if pgrep -f "$REAL_LIB/ui/mac_tray" >/dev/null 2>&1; then
  echo "ScriptKitty is stopped and removed. A cat still showing in someone's menu bar goes at their next login."
else
  echo "ScriptKitty is stopped and removed, and its cat is gone from the menu bar."
fi
rm -rf "$REAL_LIB"
# the shelf (row m1) holds a copy of each file as it is now, made for its next edit inside: nothing deleted or old is in
# it, so it goes with the service (it would also be counted below at the full size of every file it copies)
rm -rf /System/Volumes/Data/.scriptkitty/shelf /Volumes/*/.scriptkitty/shelf
left=()
for d in /var/db/scriptkitty /System/Volumes/Data/.scriptkitty /Volumes/*/.scriptkitty; do [ -e "\$d" ] && left+=("\$d"); done
# what removing them would free: only files nothing else links to (a kept link of a file still in someone's folder takes
# no room of its own; real Mac run 11: du said 3.5G for the store, most of it such links). "At most": a kept old version
# made as a copy-on-write copy shares the blocks the file did not change since, and those are not freed
freed() { find "\$@" -type f -links 1 -print0 2>/dev/null | xargs -0 stat -f %z 2>/dev/null | awk '{s+=\$1} END {s/=1048576; if (s < 0.1) print "under 0.1 MB"; else printf "%.1f MB\\n", s}'; }
if [ \${#left[@]} -gt 0 ]; then
  echo "Left in place on purpose, because they hold deleted data: the diary and the kept old versions. Removing them would free at most \$(freed "\${left[@]}"):"
  for d in "\${left[@]}"; do echo "  \$d  (\$(freed "\$d"))"; done
  printf 'To remove them when sure: sudo rm -rf'; printf ' %q' "\${left[@]}"; echo
fi
echo "If ScriptKitty is still listed in System Settings > Privacy & Security > Full Disk Access, select it there and press -."
EOF

cat > "$BIN" <<EOF
#!/bin/sh
# ScriptKitty command (written by install-mac.sh).
case "\${1:-}" in
  restart)   exec launchctl kickstart -k system/$LABEL ;;
  uninstall) exec /bin/bash "$REAL_LIB/uninstall.sh" ;;
esac
exec "$REAL_LIB/python/bin/python3" "$REAL_LIB/mac.py" "\$@"
EOF

# Row m5 (real Mac runs 18-20): from the .pkg, System Settings opened during the install came up IN FRONT of Installer's
# last page, the page that says what to do in it. So under Installer this waiter opens the pane only once Installer has
# quit (the person pressed Close). It runs as the person at the screen, as its own launchd job (not a child of the install),
# waits at most $PANE_WAIT seconds, then gives up without a word. The one-line install has no Installer page: it opens the
# pane at once, as before.
PANE_LABEL=com.scriptkitty.fda-pane
PANE_WAIT=1800
PANE_LOG=/private/tmp/scriptkitty-fda-pane.log
cat > "$LIB/fda-pane.sh" <<EOF
#!/bin/bash
# Written by install-mac.sh (row m5). Opens System Settings at Full Disk Access once Installer has quit, as the person.
# --detached: started without launchd (it refused the job), so it writes its own log, opened as the person.
# SK_TEST_PANE_WAIT: for tests only (a real run's short bound); launchd starts this job without it, so it waits ${PANE_WAIT}s.
if [ "\${1:-}" = --detached ]; then
  { [ ! -L "$PANE_LOG" ] && exec >>"$PANE_LOG" 2>&1; } 2>/dev/null
  echo "\$(date -u +%FT%TZ) started detached, as \$(id -un): launchd did not take the job"
fi
wait_s=\${SK_TEST_PANE_WAIT:-$PANE_WAIT}
case \$wait_s in ''|*[!0-9]*) wait_s=$PANE_WAIT ;; esac
t0=\$(date +%s)
echo "\$(date -u +%FT%TZ) waiting for Installer to quit (at most \${wait_s}s)"
while pgrep -x Installer >/dev/null 2>&1; do
  if [ \$((\$(date +%s) - t0)) -ge \$wait_s ]; then echo "\$(date -u +%FT%TZ) Installer still open after \${wait_s}s: the pane is not opened"; exit 0; fi
  sleep 1
done
echo "\$(date -u +%FT%TZ) Installer has quit: opening Full Disk Access"
open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles" >/dev/null 2>&1
exit 0
EOF
cat > "$LIB/fda-pane.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$PANE_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$REAL_LIB/fda-pane.sh</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <false/>
    <key>StandardOutPath</key>
    <string>$PANE_LOG</string>
    <key>StandardErrorPath</key>
    <string>$PANE_LOG</string>
</dict>
</plist>
EOF

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$REAL_LIB/ScriptKitty</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>1</integer>
    <key>ProcessType</key>
    <string>Background</string>
    <key>StandardErrorPath</key>
    <string>$LOG</string>
    <key>StandardOutPath</key>
    <string>$LOG</string>
</dict>
</plist>
EOF

if [ -n "$HAVE_CLOUD" ]; then
# The cloud engine (skd/cloud.py): root, at boot, kept alive. NOT loaded here: it has no certificate and no pass until
# `sudo sk cloud setup` has run, and that command loads it. It runs with ScriptKitty's own Python (it needs no Full Disk Access).
cat > "$CLOUD_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$CLOUD_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$REAL_LIB/python/bin/python3</string>
        <string>-u</string>
        <string>$REAL_LIB/cloud.py</string>
        <string>serve</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>1</integer>
    <key>ProcessType</key>
    <string>Background</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
        <key>PYTHONDONTWRITEBYTECODE</key>
        <string>1</string>
    </dict>
    <key>StandardErrorPath</key>
    <string>$CLOUD_LOG</string>
    <key>StandardOutPath</key>
    <string>$CLOUD_LOG</string>
</dict>
</plist>
EOF
fi

if [ -n "$HAVE_UI" ]; then
cat > "$AGENT" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$AGENT_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$REAL_LIB/python/bin/python3</string>
        <string>$REAL_LIB/ui/tray.py</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <false/>
    <key>LimitLoadToSessionType</key>
    <string>Aqua</string>
    <key>ProcessType</key>
    <string>Interactive</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
        <key>PYTHONDONTWRITEBYTECODE</key>
        <string>1</string>
    </dict>
</dict>
</plist>
EOF
fi

chown -R root:wheel "$LIB" "$BIN" "$PLIST"
[ -n "$HAVE_CLOUD" ] && chown root:wheel "$CLOUD_PLIST"
[ -n "$HAVE_UI" ] && chown root:wheel "$AGENT"
chmod -R go-w "$LIB"
chmod -R a+rX "$LIB/ui" 2>/dev/null
chmod 755 "$BIN" "$LIB/uninstall.sh" "$LIB/ScriptKitty"
chmod 644 "$PLIST" "$LIB/mac.py" "$LIB/fda-pane.sh" "$LIB/fda-pane.plist"
[ -n "$HAVE_CLOUD" ] && chmod 644 "$CLOUD_PLIST" "$LIB/cloud.py" "$LIB/cloudcert.py"
[ -n "$HAVE_UI" ] && chmod 644 "$AGENT"

# No file ScriptKitty puts here carries the mark that makes Gatekeeper ask (row m4). macOS judges only files with
# com.apple.quarantine: a browser puts it on what it downloads, curl in Terminal does not, so the one-line install never has it.
# Taken off anyway, in case the files came from a browser's download (a script, a Python tarball or a checkout kept in
# Downloads), and looked for again, so a mark that stayed is said and not hidden.
xattr -dr com.apple.quarantine "$LIB" "$BIN" "$PLIST" "$AGENT" >/dev/null 2>&1 || true
if xattr -rl "$LIB" "$BIN" "$PLIST" "$AGENT" 2>/dev/null | grep -q 'com\.apple\.quarantine'; then
  say "Note: macOS's download mark (com.apple.quarantine) is still on some of ScriptKitty's files, and macOS may ask about them. Look: xattr -rl \"$REAL_LIB\" | grep quarantine"
fi

# 4. Start it.
if ! launchctl bootstrap system "$PLIST"; then
  die "the service would not start (launchctl bootstrap). The files are in place; see $LOG, or remove them with: sudo sk uninstall"
fi
ok=""
for _ in 1 2 3 4 5; do
  sleep 1
  if launchctl print "system/$LABEL" 2>/dev/null | grep -q 'state = running'; then ok=1; break; fi
done
[ -n "$ok" ] || say "The service was loaded but is not running yet; see $LOG."
# the cloud engine: started again when it was set up before (its certificate is there), with the new files. A fresh install
# leaves it for `sudo sk cloud setup`.
if [ -n "$HAVE_CLOUD" ] && [ -n "$CLOUD_WAS_ON" ] && [ -f "$CLOUD_STATE/ca.pem" ]; then
  launchctl bootstrap system "$CLOUD_PLIST" >/dev/null 2>&1 || say "The cloud engine could not be started again; run: sudo sk cloud setup"
fi

# 5. The cat: into the menu bar of the person at the screen now; everyone else gets it at their next login.
if [ -n "$HAVE_UI" ]; then
  if [ -n "$CUID" ] && launchctl print "gui/$CUID" >/dev/null 2>&1; then
    if launchctl bootstrap "gui/$CUID" "$AGENT" >/dev/null 2>&1; then
      say "The cat is in your menu bar."
    else
      say "The cat could not be started just now (launchctl bootstrap gui/$CUID). It appears at your next login."
    fi
  else
    say "The cat appears in the menu bar at your next login."
  fi
fi

say "Installed to $REAL_LIB and started. Use: sudo sk status | list | mark | undo N | back 10m"
[ -n "$HAVE_CLOUD" ] && say "To keep a copy before an agent's cloud call deletes something: sudo sk cloud setup (then sudo sk cloud env says how to point the agent at it)."
[ -n "$HAVE_UI" ] && say "The window: sk window (without sudo), or click the cat."
say ""
say "One step only you can do: give ScriptKitty Full Disk Access, or macOS may keep it out of Documents,"
say "Desktop, Downloads and iCloud Drive. In System Settings > Privacy & Security > Full Disk Access, press +,"
say "then Command-Shift-G, paste this path, press Return and then Open:"
say "    $REAL_LIB/ScriptKitty"
say "It shows in the list as ScriptKitty. Then run: sudo sk restart"
if [ -n "$OLDGRANT" ]; then
  say "An earlier ScriptKitty asked you to add its python3.13 to that list. Select python3.13 there and press -:"
  say "ScriptKitty no longer needs it, and any program started with that Python would have that access."
fi
if [ -n "$CUID" ] && [ -n "${SK_FROM_PKG:-}" ]; then   # under Installer: the pane once Installer has quit (row m5, see fda-pane.sh)
  launchctl bootout "gui/$CUID/$PANE_LABEL" >/dev/null 2>&1 || true
  if ! launchctl bootstrap "gui/$CUID" "$LIB/fda-pane.plist" >/dev/null 2>&1; then
    # no launchd job: the same waiter as the person, detached from this install, every output of the install closed
    # (the waiter writes its own log, opened as the person: fda-pane.sh --detached)
    launchctl asuser "$CUID" sudo -u "#$CUID" /bin/bash "$LIB/fda-pane.sh" --detached </dev/null >/dev/null 2>&1 &
  fi
elif [ -n "$CUID" ]; then    # the person at the screen (Installer.app runs this as root with no SUDO_USER)
  launchctl asuser "$CUID" sudo -u "#$CUID" open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles" >/dev/null 2>&1 || true
fi
say ""
say "This is a prototype. Do not install it on a machine you care about."
