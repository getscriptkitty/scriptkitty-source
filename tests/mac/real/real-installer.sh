#!/bin/bash
# Rows m5 and m4/x1 on a real Mac: the .pkg opened in Installer.app as a person double-clicks it, its welcome
# page shot (the Terminal one-liner should now show without scrolling), then Installer driven page by page to its LAST
# page (conclusion.html: "ScriptKitty is on.", the Full Disk Access step), which no run had seen on screen (run 4 saw the
# pane only). Run with nothing of ScriptKitty installed; it leaves ScriptKitty INSTALLED by Installer.app (the next
# steps of the job use that install), or says it is not.
#   $1    the .pkg WITHOUT the quarantine mark (with the mark Gatekeeper says "Not Opened": runs 7, 11, 14)
#   OUT   results (default /private/tmp/sk-out): installer.txt (RESULT lines and every page's buttons and texts),
#         shot-installer-*.png
# HOW it presses: the Accessibility API through System Events (installer-drive.js: AXPress on the page's Continue or
# Install button), with grants root writes into TCC.db (SIP is off on GitHub's Mac, as real-x5.sh does). Installer's
# password box: first `security authorizationdb` set to allow for the install rights (this runner only; the rules before
# are logged); if a password box still shows, the runner's password is set and typed into it. Every GUI call is bounded.
# Measures only: always exits 0; a shot counts only when read.
# KEEP=1 leaves Installer open on its last page; `real-installer.sh --close` (no .pkg) then presses Close and measures the
# pane alone, appending to installer.txt (run 25: row m5's steps while Installer is still open, in between).
OUT=${OUT:-/private/tmp/sk-out}
HERE=$(cd "$(dirname "$0")" && pwd)
PKG=$1
DB=${TCC_DB:-/Library/Application Support/com.apple.TCC/TCC.db}
mkdir -p "$OUT"; L="$OUT/installer.txt"; [ "$PKG" = --close ] || : > "$L"
res() { echo "RESULT installer $*" | tee -a "$L"; }
say() { echo "$*" >> "$L"; }
bnd() {  # seconds, command...: output to the log; killed after the seconds (rc 124)
  local s=$1; shift; "$@" >> "$L" 2>&1 & local p=$! i=0
  while kill -0 $p 2>/dev/null && [ $i -lt "$s" ]; do sleep 1; i=$((i + 1)); done
  if kill -0 $p 2>/dev/null; then kill -9 $p 2>/dev/null; wait $p 2>/dev/null; echo "(killed after ${s}s: $*)" >> "$L"; return 124; fi
  wait $p; local rc=$?; echo "(rc $rc: $1 ...)" >> "$L"; return $rc
}
out() {  # seconds, command...: its standard output on ours, bounded
  local s=$1; shift; local f="$OUT/.inst-out.$$.$RANDOM"
  "$@" > "$f" 2>>"$L" & local p=$! i=0
  while kill -0 $p 2>/dev/null && [ $i -lt "$s" ]; do sleep 1; i=$((i + 1)); done
  kill -9 $p 2>/dev/null; wait $p 2>/dev/null; cat "$f"; rm -f "$f"
}
shot() { bnd 12 screencapture -x "$OUT/$1"; [ -s "$OUT/$1" ] && echo "taken" || echo "NOT taken"; }
drive() { out 30 osascript -l JavaScript "$HERE/installer-drive.js" "$@"; }
installed() { pkgutil --pkg-info com.scriptkitty.mac.pkg >/dev/null 2>&1; }
if [ "$PKG" != --close ]; then
say "== Installer.app with the .pkg ($(date -u +%FT%TZ), $(sw_vers -productVersion 2>/dev/null), $(uname -m)): $PKG"
[ -f "$PKG" ] || { res "NOT RUN: no .pkg at $PKG"; exit 0; }
say "quarantine marks on it: $(xattr -l "$PKG" 2>/dev/null | grep -c com.apple.quarantine)"
installed && say "NOTE: com.scriptkitty.mac.pkg is already installed here"

# ---- the grants (Accessibility for osascript and every process above this one; System Events by bundle id)
tcc() { sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, flags, last_modified) VALUES ('$1', '$2', $3, 2, 4, 1, 0, $(date +%s));" >> "$L" 2>&1; }
{
  clients="/usr/bin/osascript /bin/bash /bin/sh"
  p=$$
  while [ -n "$p" ] && [ "$p" -gt 1 ]; do
    c=$(ps -o comm= -p "$p" 2>/dev/null | sed 's/^ *//'); [ -n "$c" ] && clients="$clients $c"
    p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
  done
  for c in $clients; do case $c in /*) tcc kTCCServiceAccessibility "$c" 1; echo "granted Accessibility: $c" ;; esac; done
  tcc kTCCServiceAccessibility com.apple.systemevents 0
  tcc kTCCServiceAppleEvents /usr/bin/osascript 1
  sudo killall tccd 2>&1; sleep 3
} >> "$L" 2>&1

# ---- the install rights: allow, on this runner only (what they were is logged)
RIGHTS="system.install.software system.install.root.admin system.install.root.user system.install.admin.user system.install.apple-software"
for r in $RIGHTS; do
  { echo "== authorizationdb $r before:"; sudo security authorizationdb read "$r" 2>&1 | tr -d '\n' | cut -c1-600; echo; } >> "$L"
  bnd 15 sudo security authorizationdb write "$r" allow
done

# ---- open it as a double-click does; the welcome page
pkill -x Installer 2>/dev/null; sleep 1
bnd 10 open "$PKG"; sleep 10
pgrep -x Installer >/dev/null && say "Installer is running" || say "NO Installer process after open"
bnd 10 osascript -l JavaScript "$HERE/installer-drive.js" front; sleep 2
S0=$(shot shot-installer-welcome.png)
{ echo "== page 1 (welcome)"; drive state; } >> "$L"
res "the welcome page: shot-installer-welcome.png $S0 (the Terminal line should show without scrolling; read the shot)"

# ---- page by page to the last one
LAST=""; PRESSED=""; AUTHED=""; t0=$(date +%s); n=1
while [ $(( $(date +%s) - t0 )) -lt 240 ]; do
  ST=$(drive state)
  if grep -q '^text: .*\(was successful\|completed successfully\|ScriptKitty is on\)' <<<"$ST" || { grep -q '^button: Close$' <<<"$ST" && ! grep -q '^button: Install$' <<<"$ST"; }; then
    LAST=yes; { echo "== the last page"; echo "$ST"; } >> "$L"; break
  fi
  if pgrep -x SecurityAgent >/dev/null 2>&1 && [ -z "$AUTHED" ]; then
    AUTHED=yes; PW="sk-W30-$RANDOM$RANDOM"
    say "== a password box (SecurityAgent) is up even with the rights set to allow: the runner's password is set and typed"
    S=$(shot shot-installer-password.png); say "shot-installer-password.png $S"
    bnd 15 sudo dscl . -passwd "/Users/$(id -un)" "$PW"
    { drive auth "$(id -un)" "$PW"; } >> "$L"; sleep 6
    continue
  fi
  did=""
  for b in Continue Agree Install; do
    if grep -q "^button: $b\$" <<<"$ST"; then
      n=$((n + 1)); { echo "== page $n: before pressing $b"; echo "$ST"; } >> "$L"
      S=$(shot "shot-installer-page-$n.png"); say "shot-installer-page-$n.png $S"
      { drive press "$b"; } >> "$L"; PRESSED="$PRESSED $b"; did=$b; break
    fi
  done
  sleep 4
done
installed && INS="yes" || INS="no"
if [ -n "$LAST" ]; then
  S1=$(shot shot-installer-last.png)
  bnd 10 osascript -l JavaScript "$HERE/installer-drive.js" front; sleep 2
  S2=$(shot shot-installer-last-front.png)
  res "the LAST page reached after pressing:$PRESSED (password box seen: ${AUTHED:-no}); package receipt there: $INS; shots: shot-installer-last.png $S1 (as it was), shot-installer-last-front.png $S2 (Installer brought to the front); its texts are in installer.txt; read the shots"
else
  S1=$(shot shot-installer-stuck.png)
  res "NOT REACHED: the last page did not show within 240 s after pressing:${PRESSED:- nothing} (password box seen: ${AUTHED:-no}); package receipt there: $INS; shot-installer-stuck.png $S1; the page's state: $(drive state | tr '\n' '|' | cut -c1-400)"
fi
{ echo "== processes"; ps -axo pid=,ppid=,user=,command= | grep -E 'ScriptKitty/(ScriptKitty|python)|mac_tray|System Settings|fda-pane' | grep -v grep; } >> "$L" 2>&1
# KEEP=1 (run 25, row m5): Installer stays open on its last page for the next steps; `real-installer.sh --close`
# then does the Close part below alone
if [ -n "${KEEP:-}" ] && [ -n "$LAST" ]; then res "KEEP: Installer left open on its last page (the next step presses Close: real-installer.sh --close)"; exit 0; fi
if [ -z "${CLOSE:-}" ] || [ -z "$LAST" ]; then pkill -x Installer 2>/dev/null; exit 0; fi
fi

# ---- CLOSE=1 (row m5, run 21): the person reads the last page, then presses Close; the pane should open only now
ssp() { for p in $(pgrep -f "System Settings.app/Contents/MacOS/System Settings"); do ps -o pid=,lstart=,command= -p "$p"; done; }
front() { out 8 lsappinfo info -only name "$(out 5 lsappinfo front)" | tr -d '\n'; }
{ echo "== before Close ($(date -u +%FT%TZ))"
  echo "Installer: $(for p in $(pgrep -x Installer); do ps -o pid=,lstart= -p "$p"; done)"
  echo "System Settings: $(ssp)"; [ -z "$(ssp)" ] && echo "no System Settings process"
  echo "the waiter job: $(out 8 launchctl print "gui/$(id -u)/com.scriptkitty.fda-pane" 2>&1 | grep -E '^\s*(state|pid|last exit code|program) ' | tr -s ' ' | tr '\n' ';')"
  echo "the waiter process: $(pgrep -fl fda-pane.sh || echo none)"
  echo "frontmost (lsappinfo): $(front)"; } >> "$L" 2>&1
# Installer in front again, as the person had it, then Close
bnd 10 osascript -l JavaScript "$HERE/installer-drive.js" front; sleep 1
S3=$(shot shot-close-before.png)
TCLOSE=$(date -u +%FT%TZ); { echo "== pressing Close at $TCLOSE"; drive press Close; } >> "$L" 2>&1
GONE=""; for i in $(seq 1 20); do pgrep -x Installer >/dev/null 2>&1 || { GONE=$(date -u +%FT%TZ); break; }; sleep 1; done
if [ -z "$GONE" ]; then
  { echo "== Installer still running 20 s after Close"; drive state; } >> "$L" 2>&1
  S4=$(shot shot-close-installer-still.png); say "shot-close-installer-still.png $S4"
fi
SSUP=""; for i in $(seq 1 20); do [ -n "$(ssp)" ] && { SSUP=$(date -u +%FT%TZ); break; }; sleep 1; done
sleep 6
S5=$(shot shot-after-close.png)
{ echo "== after Close"
  echo "Installer gone at: ${GONE:-NOT gone within 20 s}"
  echo "System Settings first seen at: ${SSUP:-NOT seen within 20 s of Installer going}"
  echo "System Settings processes (start times): $(ssp)"
  echo "frontmost (lsappinfo): $(front)"
  echo "the waiter's log (/private/tmp/scriptkitty-fda-pane.log):"; cat /private/tmp/scriptkitty-fda-pane.log 2>&1
  echo "the waiter job now: $(out 8 launchctl print "gui/$(id -u)/com.scriptkitty.fda-pane" 2>&1 | grep -E '^\s*(state|pid|last exit code) ' | tr -s ' ' | tr '\n' ';')"; } >> "$L" 2>&1
res "CLOSE: Close pressed at $TCLOSE (shot-close-before.png $S3); Installer gone: ${GONE:-NOT within 20 s}; System Settings first seen: ${SSUP:-NOT within 20 s}; shot-after-close.png $S5; read the shots, times in installer.txt"
pkill -x Installer 2>/dev/null
exit 0
