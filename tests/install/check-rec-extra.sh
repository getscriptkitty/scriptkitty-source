#!/bin/bash
# the phone-video kit: tty2mp4 (script recording -> mp4) and frames2mp4 (screenshots -> mp4), tiny fake inputs,
# ffprobe on the result: 1080x1920 h264 yuv420p, duration in range; controls that must fail.
R=$(cd "$(dirname "$0")/../.." && pwd)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
fails=0
fail() { echo "FAIL $*"; fails=$((fails+1)); }
pass() { echo "ok   $*"; }
probe() { ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height,pix_fmt:format=duration -of default=nw=1 "$1" 2>/dev/null | sort | tr '\n' ' '; }
chk() { # file min max label
  local p dur; p=$(probe "$1")
  for want in codec_name=h264 height=1920 width=1080 pix_fmt=yuv420p; do
    case "$p" in *"$want"*) ;; *) fail "$4: missing $want in [$p]"; return;; esac
  done
  dur=$(echo "$p" | sed -n 's/.*duration=\([0-9.]*\).*/\1/p')
  python3 -c "import sys; d=float('${dur:-0}'); sys.exit(0 if $2<=d<=$3 else 1)" && pass "$4 is 1080x1920 h264 yuv420p, ${dur}s" || fail "$4: duration ${dur} not in $2..$3"
}
# --- fake recording: colour (16/256/truecolour), bold, dim, CR, backspace, clear
printf '\033[2Jhello \033[31mred\033[0m \033[1;32mbold green\033[0m\r\n\033[38;5;208m256 orange\033[0m \033[38;2;255;79;216mtruecolor pink\033[0m \033[2mdim\033[0m\r\nabc\b\bX  typed\r\nprogress 50%%\rprogress 100%%\r\n\033[1;1H\033[Ksecond screen\r\n' > "$W/o"
n=$(wc -c < "$W/o"); a=$((n/3)); b=$((n/3)); c=$((n-a-b))
printf 'O 0.100 %d\nO 5.000 %d\nO 0.300 %d\n' $a $b $c > "$W/adv.tm"     # advanced format; the 5 s pause must be capped
printf '0.100 %d\n0.200 %d\n0.300 %d\n' $a $b $c > "$W/old.tm"          # classic format
echo '[{"t":0,"text":"1. install"},{"t":1,"text":"2. an agent wrecks the project"}]' > "$W/caps.json"
python3 "$R/tools/rec/tty2mp4.py" -t "$W/adv.tm" -o "$W/a.mp4" --title "Check" --caption-file "$W/caps.json" "$W/o" >/dev/null 2>"$W/err" && chk "$W/a.mp4" 4 9 "tty2mp4 advanced timing (5 s pause capped)" || fail "tty2mp4 advanced: $(cat "$W/err")"
python3 "$R/tools/rec/tty2mp4.py" -t "$W/old.tm" -o "$W/b.mp4" "$W/o" >/dev/null 2>"$W/err" && chk "$W/b.mp4" 3 9 "tty2mp4 classic timing" || fail "tty2mp4 classic: $(cat "$W/err")"
# --- fake frames: a landscape and a different-size PPM, one identical repeat, named with epoch timestamps
python3 - "$W" <<'PY'
import sys, os
from PIL import Image
w = sys.argv[1]; os.makedirs(w + "/fr")
for i, (c, size) in enumerate([("#336699", (640, 360)), ("#336699", (640, 360)), ("#993366", (800, 450)), ("#339966", (640, 360))]):
    Image.new("RGB", size, c).save("%s/fr/shot-%d.%s" % (w, 1800000000 + i, "ppm" if i == 2 else "png"))
PY
python3 "$R/tools/rec/frames2mp4.py" -o "$W/c.mp4" --title "Check" --caption-file "$W/caps.json" "$W/fr" >/dev/null 2>"$W/err" && chk "$W/c.mp4" 4 12 "frames2mp4 (PNG + PPM, timestamps)" || fail "frames2mp4: $(cat "$W/err")"
# --- controls that must fail
python3 "$R/tools/rec/tty2mp4.py" -t "$W/nope.tm" -o "$W/x.mp4" "$W/o" >/dev/null 2>&1 && fail "control: missing timing file exited 0" || pass "control: missing timing file exits non-zero"
python3 "$R/tools/rec/tty2mp4.py" -t "$W/adv.tm" -o "$W/x.mp4" "$W/nope" >/dev/null 2>&1 && fail "control: missing recording exited 0" || pass "control: missing recording exits non-zero"
mkdir "$W/empty"; python3 "$R/tools/rec/frames2mp4.py" -o "$W/x.mp4" "$W/empty" >/dev/null 2>&1 && fail "control: empty frame folder exited 0" || pass "control: empty frame folder exits non-zero"
printf 'not an mp4' > "$W/bad.mp4"; [ -n "$(probe "$W/bad.mp4")" ] && fail "control: probe accepted garbage" || pass "control: the probe rejects a non-video"
[ $fails = 0 ] || exit 1
