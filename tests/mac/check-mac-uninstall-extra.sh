#!/usr/bin/env bash
# exam 21 Nov, finding 11: after `sudo sk uninstall` the cat stayed until the next login, and the leftovers came with no
# command. Runs the uninstall.sh that packaging/install-mac.sh writes, taken out of it as a person's Mac would get it.
# SUBSTITUTED: every command that acts on the system (launchctl, pkgutil, ps, pkill, pgrep, stat, id) is a stub that
# logs, and the three leftover paths are moved into a scratch folder (/var/db/scriptkitty and the disks' .scriptkitty).
set -u
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC=${1:-$R/packaging/install-mac.sh}
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
body=$(awk '/^cat > "\$LIB\/uninstall.sh" <<EOF$/{f=1;next} f&&/^EOF$/{exit} f' "$SRC")
[ -n "$body" ] || { fail "no uninstall.sh in $SRC"; echo "$ok ok, $bad FAIL"; exit 1; }
LABEL=com.scriptkitty.mac CLOUD_LABEL=com.scriptkitty.cloud CLOUD_CA="$W/Library/ScriptKitty-ca" AGENT_LABEL=com.scriptkitty.tray REAL_LIB="$W/lib/ScriptKitty"
eval "cat > '$W/uninstall.sh' <<EOF
$body
EOF"
sed -i "s|/var/db/scriptkitty|$W/var/db/scriptkitty|g; s|/System/Volumes/Data/.scriptkitty|$W/data/.scriptkitty|g; s|/Volumes/\*/.scriptkitty|$W/Volumes/*/.scriptkitty|g; s|/Library/Launch|$W/Library/Launch|g; s|/usr/local/bin/sk|$W/sk|g" "$W/uninstall.sh"
bash -n "$W/uninstall.sh" && pass "uninstall.sh is valid bash" || fail "uninstall.sh: bash -n"
S="$W/stubs"; mkdir -p "$S" "$W/lib/ScriptKitty" "$W/var/db/scriptkitty" "$W/data/.scriptkitty/links" "$W/Volumes/My Disk/.scriptkitty"
head -c 300000 /dev/urandom > "$W/data/.scriptkitty/links/a"; head -c 5000 /dev/urandom > "$W/var/db/scriptkitty/diary"
mk() { printf '#!/bin/bash\n%s\n' "$2" > "$S/$1"; chmod +x "$S/$1"; }
mk id 'echo 0'
mk launchctl "echo \"launchctl \$*\" >> $W/log"
mk pkgutil ':'
mk ps 'printf "  501 osascript -l JavaScript /x/ui/mac_tray.js s\n  502 /x/python3 /x/ui/mac_tray.py\n    0 /sbin/launchd\n"'
mk stat 'if [ "$1" = -f ] && [ "$2" = %z ]; then shift 2; /usr/bin/stat -c %s "$@"; else echo 501; fi'
mk pkill "echo \"pkill \$*\" >> $W/log"
mk pgrep "exit \${SK_PGREP:-1}"
mk sleep ':'
run() { PATH="$S:$PATH" bash "$W/uninstall.sh" > "$W/out" 2>&1; }
run
grep -q "launchctl bootout gui/501/com.scriptkitty.tray" "$W/log" && grep -q "launchctl bootout gui/502/com.scriptkitty.tray" "$W/log" \
  && pass "every user with a cat showing has it stopped (501 and 502), not only the one at the screen" || fail "bootouts: $(cat "$W/log" | tr '\n' ' ')"
grep -q "pkill -f $W/lib/ScriptKitty/ui/mac_tray" "$W/log" && pass "a cat process left over is ended" || fail "no pkill of the cat"
grep -q "launchctl bootout system/com.scriptkitty.cloud" "$W/log" && grep -q "launchctl bootout system/com.scriptkitty.mac" "$W/log" \
  && pass "the cloud engine's LaunchDaemon is stopped too (n24), with the file service's" || fail "no bootout of the cloud engine: $(cat "$W/log" | tr '\n' ' ')"
grep -q "its cat is gone from the menu bar" "$W/out" && ! grep -q "next login" "$W/out" && pass "it says the cat is gone" || fail "words: $(head -2 "$W/out")"
want="To remove them when sure: sudo rm -rf $W/var/db/scriptkitty $W/data/.scriptkitty $W/Volumes/My\\ Disk/.scriptkitty"
grep -qF "$want" "$W/out" && pass "it names the exact command for every leftover, a disk name with a space quoted" || fail "no exact rm line: $(cat "$W/out")"
# real Mac run 11: du counted the store's links to files still in people's folders (3.5G); only what removal frees is said
ln "$W/data/.scriptkitty/links/a" "$W/still-in-a-folder"; head -c 2000000 /dev/urandom > "$W/data/.scriptkitty/links/b"
ln "$W/data/.scriptkitty/links/b" "$W/also-in-a-folder"; head -c 1000000 /dev/urandom > "$W/data/.scriptkitty/links/c"
run
grep -q "$W/data/.scriptkitty  (1.0 MB)" "$W/out" && grep -q "Removing them would free at most 1.0 MB" "$W/out" \
  && pass "it says what removing the leftovers frees at most, links to files still in folders not counted" || fail "sizes: $(cat "$W/out")"
# row m1: the shelf (a copy-on-write copy of each file as it is now) goes with the service and is not counted
mkdir -p "$W/data/.scriptkitty/shelf" "$W/Volumes/My Disk/.scriptkitty/shelf"
head -c 3000000 /dev/urandom > "$W/data/.scriptkitty/shelf/1-2"; head -c 1000 /dev/urandom > "$W/Volumes/My Disk/.scriptkitty/shelf/3-4"
run
[ ! -e "$W/data/.scriptkitty/shelf" ] && [ ! -e "$W/Volumes/My Disk/.scriptkitty/shelf" ] && grep -q "$W/data/.scriptkitty  (1.0 MB)" "$W/out" \
  && pass "the copies kept for the next edit inside a file (the shelf) are removed and not counted" || fail "shelf: $(ls -R "$W/data/.scriptkitty" | tr '\n' ' '); $(cat "$W/out")"
[ -e "$W/data/.scriptkitty/links/a" ] && [ -e "$W/var/db/scriptkitty/diary" ] && pass "the leftovers are left in place" || fail "a leftover was removed"
mkdir -p "$W/lib/ScriptKitty"; SK_PGREP=0 run
grep -q "A cat still showing" "$W/out" && pass "control: a cat process still found is said as still showing" || fail "control: $(head -1 "$W/out")"
echo "$ok ok, $bad FAIL"
[ $bad = 0 ]
