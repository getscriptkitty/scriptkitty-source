#!/bin/bash
# Row x5 on a real Mac: the window opened FROM THE CAT'S MENU in the menu bar. Runs 10 and 11 could not click it: System
# Events saw no "menu bar 2" in the cat's process (Invalid index). Here root writes Accessibility and PostEvent grants into
# the system TCC.db (GitHub's Mac has SIP off, as runs 3, 12 and 13 did for Full Disk Access) for the processes that make
# the click, then clicks, each way in turn until one opens the window:
# in this order (runs 14 and 15 tried systemevents and ax first, so the mouse was never reached):
#   mouse          a real mouse click (CGEvent) on the cat where CGWindowList says its status item is, then a real click on
#                  the menu item "Open ScriptKitty" (its place from Accessibility, else from the menu window's bounds)
#   keyboard       the mouse click on the cat, then the Down and Return keys
#   systemevents   cat-menu.js (System Events), now with Accessibility, tried on the cat's own process id
#   ax             the cat's own AXExtrasMenuBar through the Accessibility API (tests/mac/real/cat-click.c): AXPress on the
#                  status item, then AXPress on the menu item "Open ScriptKitty"
# Needs: the .pkg installed (the service running and the cat showing, as after the install step of mac-real.yml), Chrome there,
# a person logged in at the screen. It does not call `sk window`, so a window that appears came from the menu.
# Every call is bounded (run 5 hung 29 minutes in one GUI call): bnd kills it after its seconds; cat-click also ends by itself
# after 30 s. Measures only: every result is a RESULT line in $OUT/results-x5.txt and it always exits 0.
# Evidence: $OUT/x5-*.txt, screenshots $OUT/shot-x5-*.png. A shot is matched to the moment it shows by the lines written
# just before it (the windows the cat's process had on screen, the Chrome app processes).
OUT=${OUT:-/private/tmp/sk-out}
HERE=$(cd "$(dirname "$0")" && pwd)
TOOL=${TOOL:-/private/tmp/sk-catclick}
DB=${TCC_DB:-/Library/Application Support/com.apple.TCC/TCC.db}
mkdir -p "$OUT"
RES="$OUT/results-x5.txt"; LOG="$OUT/x5-probes.txt"
res() { echo "RESULT x5 $*" | tee -a "$RES"; echo "RESULT x5 $*" >> "$LOG"; }
say() { echo "$*" >> "$LOG"; }
nap() { sleep "${SK_X5_NAP:-$1}"; }   # SK_X5_NAP: only the Pi check's fakes shorten the waits
bnd() {  # seconds, command...: run it, kill it after the seconds, never hang; the return code is its own (124: killed)
  local s=$1; shift; "$@" >> "$LOG" 2>&1 & local p=$! i=0
  while kill -0 $p 2>/dev/null && [ $i -lt "$s" ]; do nap 1; i=$((i + 1)); done
  if kill -0 $p 2>/dev/null; then kill -9 $p 2>/dev/null; wait $p 2>/dev/null; echo "(killed after ${s}s: $*)" >> "$LOG"; return 124; fi
  wait $p; local rc=$?; echo "(rc $rc: $*)" >> "$LOG"; return $rc
}
out() {  # seconds, command...: as bnd, the command's standard output on ours (kept off the log), one line
  local s=$1; shift; local f="$OUT/.x5-out.$$.$RANDOM"
  "$@" > "$f" 2>>"$LOG" & local p=$! i=0
  while kill -0 $p 2>/dev/null && [ $i -lt "$s" ]; do nap 1; i=$((i + 1)); done
  kill -9 $p 2>/dev/null; wait $p 2>/dev/null; local rc=$?; head -1 "$f"; rm -f "$f"; return $rc
}
shot() { bnd 12 screencapture -x "$OUT/$1"; [ -s "$OUT/$1" ] && echo "taken" || echo "NOT taken"; }
: > "$LOG"
say "== row x5: the window opened from the cat's menu ($(date -u +%FT%TZ), $(sw_vers -productVersion 2>/dev/null), $(uname -m))"

# ---- 0. the tool
if ! bnd 120 clang -O0 -o "$TOOL" "$HERE/cat-click.c" -framework ApplicationServices -framework CoreFoundation; then
  res "NOT RUN: cat-click.c did not build (see x5-probes.txt)"; exit 0
fi
sudo chmod 755 "$TOOL" 2>/dev/null

# ---- 1. the cat
CATPID=$(pgrep -f 'ui/mac_tray.js' | head -1)
if [ -z "$CATPID" ]; then
  say "no cat process: starting the person's LaunchAgent"
  bnd 20 launchctl kickstart "gui/$(id -u)/com.scriptkitty.tray"; nap 15
  CATPID=$(pgrep -f 'ui/mac_tray.js' | head -1)
fi
{ echo "== the cat's processes"; ps -axo pid=,ppid=,user=,command= | grep -E 'mac_tray|ui/window.py' | grep -v grep; } >> "$LOG" 2>&1
if [ -z "$CATPID" ]; then res "NOT RUN: no cat process (ui/mac_tray.js) is running, so there is no menu to click"; exit 0; fi
say "the cat is process $CATPID"

# ---- 2. the grants (root, SIP off): Accessibility and PostEvent for the click tool, osascript, the shells and every process
# above this one, by path (the responsible process is one of them), and for System Events by its bundle id
tcc() {  # service client client_type
  sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, flags, last_modified) VALUES ('$1', '$2', $3, 2, 4, 1, 0, $(date +%s));" >> "$LOG" 2>&1
}
{
  echo "== grants"
  clients="$TOOL /usr/bin/osascript /bin/bash /bin/sh /usr/bin/python3"
  p=$$
  while [ -n "$p" ] && [ "$p" -gt 1 ]; do
    c=$(ps -o comm= -p "$p" 2>/dev/null | sed 's/^ *//'); [ -n "$c" ] && clients="$clients $c"
    p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
  done
  for c in $clients; do case $c in /*) for s in kTCCServiceAccessibility kTCCServicePostEvent; do tcc $s "$c" 1; done; echo "granted: $c" ;; esac; done
  for b in com.apple.systemevents com.apple.Terminal; do tcc kTCCServiceAccessibility $b 0; echo "granted (bundle): $b"; done
  sudo sqlite3 "$DB" "SELECT service, client, client_type, auth_value FROM access WHERE service IN ('kTCCServiceAccessibility','kTCCServicePostEvent');"
  sudo killall tccd 2>&1; nap 3
} >> "$LOG" 2>&1
T=$(out 10 "$TOOL" trusted); res "grant: the click tool says $T"

# ---- 3. what is on screen before anything is clicked
SI=$(out 12 "$TOOL" where "$CATPID" statusitem)
bnd 15 "$TOOL" windows "$CATPID"
if [ -z "$SI" ]; then res "the cat's status item window was not found on screen (CGWindowList, layer 25, process $CATPID): see x5-probes.txt"
else res "the cat is on screen: process $CATPID, status item window at x y w h = $SI"; fi
say "== the cat's accessibility tree before any click"; bnd 20 "$TOOL" ax "$CATPID"

# ---- 4. the control: no ScriptKitty window before the click
clean() { bnd 6 pkill -f "Google Chrome"; bnd 6 pkill -f 'ui/window.py'; nap 3; bnd 8 "$TOOL" key escape; nap 1; }
chrome_apps() { pgrep -f 'Google Chrome.*--app=http://127.0.0.1' 2>/dev/null | wc -l | tr -d ' '; }
clean
N0=$(chrome_apps); say "== control"; bnd 15 "$TOOL" windows "Google Chrome"
S0=$(shot shot-x5-before.png)
res "control: before any click $N0 Chrome app window process(es) and no ScriptKitty window (shot-x5-before.png $S0)"

# ---- 5. the ways, one at a time, the first that opens the window ends the run
menu_seen() {  # after the click on the cat: is a menu window of the cat's process on screen, and its words
  local m; m=$(out 12 "$TOOL" where "$CATPID" menu)
  bnd 15 "$TOOL" windows "$CATPID"
  bnd 20 "$TOOL" ax "$CATPID"
  [ -n "$m" ] && echo "$m" || echo ""
}
wait_window() {
  local i=0
  while [ $i -lt 40 ] && [ "$(chrome_apps)" -lt 1 ]; do nap 1; i=$((i + 1)); done
  nap 8   # the first page paints
  say "== Chrome's windows now (a window name needs Screen Recording; blank means this Mac did not tell)"
  bnd 15 "$TOOL" windows "Google Chrome"
  pgrep -fl 'Google Chrome.*--app=http://127.0.0.1' >> "$LOG" 2>&1
  [ "$(chrome_apps)" -ge 1 ]
}
try_systemevents() {
  bnd 25 osascript -l JavaScript "$HERE/cat-menu.js" "$CATPID"; nap 2
  M=$(menu_seen); SM=$(shot shot-x5-systemevents-menu.png)
  bnd 20 osascript -l JavaScript "$HERE/cat-menu.js" open "$CATPID"
}
try_ax() {
  bnd 15 "$TOOL" axmenu "$CATPID"; nap 2
  M=$(menu_seen); SM=$(shot shot-x5-ax-menu.png)
  bnd 15 "$TOOL" axitem "$CATPID" "Open ScriptKitty"
}
click_cat() {
  set -- $(out 12 "$TOOL" where "$CATPID" statusitem)
  [ -n "$1" ] || { say "no status item window to click"; return 1; }
  bnd 20 "$TOOL" click $(( $1 + $3 / 2 )) $(( $2 + $4 / 2 )); nap 2
}
try_mouse() {
  click_cat || return
  M=$(menu_seen); SM=$(shot shot-x5-mouse-menu.png)
  local p; p=$(out 15 "$TOOL" axpos "$CATPID" "Open ScriptKitty")
  if [ -z "$p" ]; then set -- $M; [ -n "$1" ] && p="$(( $1 + $3 / 2 )) $(( $2 + 16 ))"; say "no Accessibility position for the item: its place guessed from the menu window's bounds: $p"; fi
  [ -n "$p" ] && bnd 20 "$TOOL" click $p || say "no place to click the menu item"
}
try_keyboard() {
  click_cat || return
  M=$(menu_seen); SM=$(shot shot-x5-keyboard-menu.png)
  bnd 8 "$TOOL" key down; nap 1; bnd 8 "$TOOL" key return
}
OPENED=""
# the real mouse click first (runs 14 and 15 opened the window by the Accessibility press, tried before the
# mouse, so the mouse was never tried); SK_X5_WAYS changes the order (the Pi check's fakes only)
for way in ${SK_X5_WAYS:-mouse keyboard systemevents ax}; do
  clean; say "== way: $way"; M=""; SM="not taken"
  "try_$way"
  if wait_window; then
    S1=$(shot "shot-x5-$way-window.png")
    res "way $way: the menu was seen open (a menu window of process $CATPID at x y w h = ${M:-NONE}; shot-x5-$way-menu.png $SM); after the click $(chrome_apps) Chrome app window process(es) started where there were $N0 (shot-x5-$way-window.png $S1)"
    OPENED=$way; break
  fi
  res "way $way: no window opened within 48 s (the menu seen: ${M:-NONE}; shot-x5-$way-menu.png $SM)"
done
if [ -n "$OPENED" ]; then
  res "OPENED: the window opened from the cat's menu by way $OPENED; PASS also needs shot-x5-$OPENED-menu.png to show the menu and shot-x5-$OPENED-window.png the room window titled ScriptKitty"
else
  res "NOT OPENED: no way opened the window from the cat's menu: what was measured is in x5-probes.txt"
fi
clean
exit 0
