#!/bin/bash
# exam 21 Nov, finding 5: the window was seen only in Chrome started by `sk window`. Here: the cat's own menu item
# "Open ScriptKitty" clicked (System Events), and the window with Chrome moved aside (a Mac as sold has Safari only).
# Every GUI call runs in the background and is killed after a fixed time (run 5 hung 29 minutes on one). Measures only.
OUT=${OUT:-/private/tmp/sk-out}
R="$OUT/window-probes.txt"
bounded() {  # seconds, command...: run it, kill it after the seconds, never hang
  local s=$1; shift; "$@" >> "$R" 2>&1 & local p=$!
  for _ in $(seq "$s"); do kill -0 $p 2>/dev/null || break; sleep 1; done
  kill -9 $p 2>/dev/null; wait $p 2>/dev/null; echo "(rc $? after at most ${s}s: $*)" >> "$R"
}
shot() { bounded 10 screencapture -x "$OUT/$1"; }
echo "== the cat's menu: Open ScriptKitty" > "$R"
pkill -f "Google Chrome" 2>/dev/null; sleep 2
bounded 20 osascript -e 'tell application "System Events" to get name of every process whose name contains "osascript" or name contains "ython"'
HERE=$(cd "$(dirname "$0")" && pwd)
# run 10: "first process whose name is osascript" was the asking osascript itself (-1719); now every osascript is tried
bounded 25 osascript -l JavaScript "$HERE/cat-menu.js"
sleep 2; shot shot-cat-menu.png
bounded 15 osascript -l JavaScript "$HERE/cat-menu.js" open
sleep 25; shot shot-window-from-menu.png
echo "== without Chrome" >> "$R"
pkill -f "Google Chrome" 2>/dev/null; sleep 2
CH="/Applications/Google Chrome.app"
sudo mv "$CH" /private/tmp/chrome-aside.app && echo "Chrome moved aside" >> "$R"
bounded 20 sk window
sleep 25; shot shot-window-nochrome.png
bounded 15 osascript -e 'tell application "Safari" to get URL of document 1'
bounded 10 killall Safari
sudo mv /private/tmp/chrome-aside.app "$CH" && echo "Chrome put back" >> "$R"
exit 0
