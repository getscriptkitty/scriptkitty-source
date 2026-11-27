#!/bin/sh
# ui/dev/vmtry.sh UI_DIR [OUT_DIR]: a first try of the cat and the window shell on a machine with
# no desktop. Run as an ordinary user, never as root. It makes a private session bus, a virtual
# display and a stand-in tray host, starts the cat, and prints what the cat says over D-Bus every
# few seconds for SECONDS_TO_WATCH (default 40), so another shell can change things meanwhile.
# Needs: python3-gi, dbus (dbus-run-session), xvfb, libglib2.0-bin (gdbus). It grades nothing.
UI=${1:?give the folder that holds tray.py}
OUT=${2:-$(mktemp -d)}
N=${SECONDS_TO_WATCH:-40}
[ "$(id -u)" = 0 ] && { echo "Run this as an ordinary user."; exit 2; }
if [ -z "$SK_VMTRY_INNER" ]; then
    SK_VMTRY_INNER=1 exec dbus-run-session -- "$0" "$UI" "$OUT"
fi
HERE=$(dirname "$0")
mkdir -p "$OUT"; : > "$OUT/item"
Xvfb :99 -screen 0 1280x1000x24 >"$OUT/xvfb.log" 2>&1 & XV=$!
export DISPLAY=:99
python3 "$HERE/watcher.py" --out "$OUT/item" >"$OUT/watcher.log" 2>&1 & WA=$!
sleep 2
python3 "$UI/tray.py" >"$OUT/tray.log" 2>&1 & TR=$!
i=0
while [ ! -s "$OUT/item" ] && [ $i -lt 20 ]; do sleep 1; i=$((i+1)); done
ITEM=$(head -n 1 "$OUT/item")
if [ -z "$ITEM" ]; then
    echo "The cat did not register with the tray host within 20 seconds."; cat "$OUT/tray.log"
    kill $TR $WA $XV 2>/dev/null; exit 1
fi
echo "item: $ITEM"
prop() { gdbus call --session --dest "$ITEM" --object-path /StatusNotifierItem \
         --method org.freedesktop.DBus.Properties.Get org.kde.StatusNotifierItem "$1" 2>&1; }
t=0
while [ $t -lt "$N" ]; do
    echo "$(date +%H:%M:%S) IconName=$(prop IconName) Status=$(prop Status) ToolTip=$(prop ToolTip)"
    sleep 4; t=$((t+4))
done
echo "IconThemePath=$(prop IconThemePath)"
# the window shell: open it, give it a moment, keep a picture if a tool for that is here
python3 "$UI/window.py" >"$OUT/window.log" 2>&1 & WI=$!
sleep 8
if command -v import >/dev/null 2>&1; then import -window root "$OUT/window.png" && echo "picture: $OUT/window.png"
elif command -v xwd >/dev/null 2>&1; then xwd -root -silent -out "$OUT/window.xwd" && echo "picture: $OUT/window.xwd"
else echo "no tool here to take a picture of the display"; fi
kill -0 $WI 2>/dev/null && echo "window shell: still running after 8 seconds" || { echo "window shell: exited"; cat "$OUT/window.log"; }
kill $WI $TR $WA $XV 2>/dev/null
echo "logs in $OUT"
