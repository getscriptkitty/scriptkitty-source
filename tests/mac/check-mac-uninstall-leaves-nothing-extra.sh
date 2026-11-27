#!/usr/bin/env bash
# check-mac-uninstall-leaves-nothing-extra: `sudo sk uninstall` on a Mac leaves nothing of the service: its socket
# /var/run/scriptkitty.sock, the program folder, sk, its three launchd files (real Mac run 27: the uninstall
# removed the service, sk, the program and both plists, and LEFT /var/run/scriptkitty.sock, srw-rw-rw- root daemon;
# tests/mac/real-runs/run-27/uninstall.txt).
#   tests/mac/check-mac-uninstall-leaves-nothing-extra.sh [TREE]   TREE: a checkout to check (default: this repo)
# How: the uninstall.sh that packaging/install-mac.sh writes is made from it as the install makes it (its heredoc, with
# the install's own values for LABEL, CLOUD_LABEL, AGENT_LABEL, CLOUD_CA and REAL_LIB), its absolute paths (/Library,
# /usr/local, /var, /System, /Volumes) are moved under a temporary folder, and it is run for real there. `id` says root;
# launchctl, pkill, tccutil and pkgutil do nothing; pgrep finds no cat; `stat -f %u /dev/console` says 501.
# The installed state is made there first: the program folder, sk, the service's, the cloud's and the cat's plists, the
# diary folder and the store, and a real Unix socket at /var/run/scriptkitty.sock whose listener has ended (the service
# stopped: the file stays, as on the Mac).
# Not measured here: a real launchd and a real Mac (run 27 is the Mac).
# Control: the parent 94c90fe leaves the socket (1 row FAIL): tests/mac/uninstall-sock-control-20261123.txt
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
W=$(mktemp -d); SP=; trap 'kill $SP 2>/dev/null; rm -rf "$W"' EXIT
mkdir -p "$W/bin" "$W/Library/Application Support/ScriptKitty/ui" "$W/Library/LaunchDaemons" "$W/Library/LaunchAgents" \
         "$W/usr/local/bin" "$W/var/run" "$W/var/db/scriptkitty" "$W/System/Volumes/Data/.scriptkitty/links"
# the uninstall.sh as the install writes it
body=$(awk '/^cat > "\$LIB\/uninstall.sh" <<EOF$/ {f=1; next} f && /^EOF$/ {exit} f' "$T/packaging/install-mac.sh")
[ -n "$body" ] || { echo "FAIL the uninstall.sh heredoc was not found in packaging/install-mac.sh"; echo "0 ok, 1 FAIL"; exit 1; }
vals=$(grep -E '^(LABEL|CLOUD_LABEL|AGENT_LABEL|CLOUD_CA|REAL_LIB)=' "$T/packaging/install-mac.sh")
printf '%s\ncat <<EOF\n%s\nEOF\n' "$vals" "$body" > "$W/gen.sh"
bash "$W/gen.sh" | sed -E "s#([ \"'=(])/(Library|usr/local|var|System|Volumes)/#\\1$W/\\2/#g" > "$W/uninstall.sh"
printf '#!/bin/sh\necho 0\n' > "$W/bin/id"
for c in launchctl pkill tccutil pkgutil; do printf '#!/bin/sh\nexit 0\n' > "$W/bin/$c"; done
printf '#!/bin/sh\nexit 1\n' > "$W/bin/pgrep"
printf '#!/bin/sh\nexit 0\n' > "$W/bin/ps"
cat > "$W/bin/stat" <<'EOF'
#!/bin/sh
# BSD stat as the uninstall uses it: -f %u /dev/console (the person at the screen), -f %z FILE... (sizes)
if [ "$1" = -f ] && [ "$2" = %u ]; then echo 501; exit 0; fi
if [ "$1" = -f ] && [ "$2" = %z ]; then shift 2; exec /usr/bin/stat -c %s "$@"; fi
exec /usr/bin/stat "$@"
EOF
chmod +x "$W/bin/"*
L="$W/Library/Application Support/ScriptKitty"
cp "$T/skd/mac.py" "$L/mac.py"; echo "// the cat" > "$L/ui/mac_tray.js"
for p in LaunchDaemons/com.scriptkitty.mac LaunchDaemons/com.scriptkitty.cloud LaunchAgents/com.scriptkitty.tray; do
  echo '<plist/>' > "$W/Library/$p.plist"
done
printf '#!/bin/sh\n# ScriptKitty command (written by install-mac.sh).\n' > "$W/usr/local/bin/sk"
echo '{"n": 1}' > "$W/var/db/scriptkitty/diary.jsonl"
echo kept > "$W/System/Volumes/Data/.scriptkitty/links/1-2"
python3 -c 'import socket, sys, time; s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(1); time.sleep(60)' \
    "$W/var/run/scriptkitty.sock" & SP=$!
for i in $(seq 50); do [ -S "$W/var/run/scriptkitty.sock" ] && break; sleep 0.1; done
kill $SP 2>/dev/null; wait $SP 2>/dev/null   # the service is stopped: its socket file stays, as on the Mac
ok=0; bad=0
row() { if [ "$2" = yes ]; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
there() { { [ -e "$1" ] || [ -S "$1" ]; } && echo yes || echo no; }
row "0 before: /var/run/scriptkitty.sock is a real socket, and the program, sk and the plists are there" \
    "$( [ -S "$W/var/run/scriptkitty.sock" ] && [ -f "$L/mac.py" ] && [ -f "$W/usr/local/bin/sk" ] && echo yes || echo no)"
row "1 the uninstall.sh made from install-mac.sh names no path outside the temporary folder that the check makes" \
    "$(grep -E '(^|[ \"=(])/(Library|usr/local|var|System|Volumes)/' "$W/uninstall.sh" | grep -v "$W" | grep -q . && echo no || echo yes)"
out=$(PATH="$W/bin:$PATH" bash "$W/uninstall.sh" 2>&1); rc=$?
printf '%s\n' "$out" | sed "s#$W#<tmp>#g; s/^/    | /"
row "2 the uninstall exits 0 and says it is stopped and removed" \
    "$( [ $rc -eq 0 ] && printf '%s' "$out" | grep -q 'ScriptKitty is stopped and removed' && echo yes || echo no)"
n=3
for p in var/run/scriptkitty.sock "Library/Application Support/ScriptKitty" usr/local/bin/sk \
         Library/LaunchDaemons/com.scriptkitty.mac.plist Library/LaunchDaemons/com.scriptkitty.cloud.plist \
         Library/LaunchAgents/com.scriptkitty.tray.plist; do
  row "$n gone after the uninstall: /$p" "$( [ "$(there "$W/$p")" = no ] && echo yes || echo no)"
  n=$((n+1))
done
row "$n the diary and the kept versions are left on purpose, and named with the command to remove them" \
    "$( [ -d "$W/var/db/scriptkitty" ] && [ -d "$W/System/Volumes/Data/.scriptkitty" ] \
        && printf '%s' "$out" | grep -q 'To remove them when sure: sudo rm -rf .*var/db/scriptkitty' && echo yes || echo no)"
echo "$ok ok, $bad FAIL"
[ $bad -eq 0 ]
