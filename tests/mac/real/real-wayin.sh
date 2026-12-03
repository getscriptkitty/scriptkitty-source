#!/bin/bash
# Row m4 on a REAL Mac: the Terminal one-liner is a way in that Gatekeeper never blocks. Run as an ordinary admin user with
# sudo (the CI runner), with NOTHING of ScriptKitty installed yet. Nothing is public: the built files are served from
# 127.0.0.1 only, and the line run is the exact line site/install.html shows, with <address> replaced by that local address.
#   DIST   a folder holding install-mac.sh (packaging/bundle.sh --url http://127.0.0.1:8765 --out DIST) and ScriptKitty-*.pkg
#   OUT    results, default /private/tmp/sk-out (not under /Users: a go-back must not rewind them)
# Every step prints "ok" or "FAIL"; the last lines are "N ok, M FAIL" and, if M is 0, "WAYIN PASS". Exit 1 on any FAIL.
# "RESULT" lines measure only and are not counted. Every call that could hang is bounded (run 5 hung 29 minutes on one).
# Needs bash 3.2 (what macOS ships): no associative arrays, no ${x,,}.
#
# What PASS means (each line below is one counted check):
#   Gatekeeper is on (spctl --status), so "no prompt" is a measurement and not an artefact of a Mac with it off
#   the served install-mac.sh is byte for byte the built one, and what curl wrote carries no com.apple.quarantine
#   the exact one-liner from the page, run as a person pastes it, exits 0 and says it installed and started
#   no file ScriptKitty installed carries com.apple.quarantine; the same scan finds a mark planted on a copy (CONTROL: the
#     scan can tell the two apart)
#   launchd started the launcher (parent 1, root) and the service runs; sk status answers
#   a file deleted in the home is undone with an equal SHA-256
#   sudo sk uninstall leaves no service, no sk, no launcher, no cat
#   CONTROL: the same .pkg with a quarantine mark is still rejected by spctl (the mark is what Gatekeeper is about)
OUT=${OUT:-/private/tmp/sk-out}
DIST=${DIST:-dist}
PORT=${PORT:-8765}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
TMPD=${SK_TMP:-/private/tmp}   # likewise: only the Pi's dry run sets it
X=${SK_DESTDIR:-}     # only for the Pi's dry run with stand-in Mac commands (tests/mac/check-mac-wayin-script-extra.sh); empty on a Mac
LIB="$X/Library/Application Support/ScriptKitty"
BIN="$X/usr/local/bin/sk"; DAEMON="$X/Library/LaunchDaemons/com.scriptkitty.mac.plist"; AGENT="$X/Library/LaunchAgents/com.scriptkitty.tray.plist"
STATE="$X/var/db/scriptkitty"
PY="$LIB/python/bin/python3"
R="$OUT/wayin.txt"
mkdir -p "$OUT"; : > "$R"
ok=0; bad=0
pass() { echo "ok    $1" | tee -a "$R"; ok=$((ok+1)); }
fail() { echo "FAIL  $1" | tee -a "$R"; bad=$((bad+1)); }
res() { echo "RESULT $*" | tee -a "$R"; }
bnd() {  # seconds, command...: output to $R; killed after the seconds; its return code is in BNDRC (137 = killed)
  local s=$1; shift; "$@" >> "$R" 2>&1 & local p=$!
  for _ in $(seq "$s"); do kill -0 $p 2>/dev/null || break; sleep 1; done
  if kill -0 $p 2>/dev/null; then kill -9 $p 2>/dev/null; wait $p 2>/dev/null; BNDRC=137; else wait $p; BNDRC=$?; fi
  echo "(rc $BNDRC within ${s}s: $1 ...)" >> "$R"
}
bndo() {  # seconds, file, command...: as bnd, but the output goes to the file (and then to $R)
  local s=$1 f=$2; shift 2; "$@" > "$f" 2>&1 < /dev/null & local p=$!
  for _ in $(seq "$s"); do kill -0 $p 2>/dev/null || break; sleep 1; done
  if kill -0 $p 2>/dev/null; then kill -9 $p 2>/dev/null; wait $p 2>/dev/null; BNDRC=137; else wait $p; BNDRC=$?; fi
  cat "$f" >> "$R"; echo "(rc $BNDRC within ${s}s: $1 ...)" >> "$R"
}
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
sha() { shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }
# the number of com.apple.quarantine marks on the given paths (xattr -rl lists one line per attribute)
marks() { sudo xattr -rl "$@" 2>/dev/null | grep -c 'com\.apple\.quarantine'; }
SRV=""
cleanup() { [ -n "$SRV" ] && kill "$SRV" 2>/dev/null; rm -rf $TMPD/sk-wayin-ctl; }
trap cleanup EXIT

{ echo "== the Mac"; sw_vers; uname -m; id -un; echo "DIST=$DIST"; ls -l "$DIST"; } >> "$R" 2>&1
[ -f "$DIST/install-mac.sh" ] || { fail "no $DIST/install-mac.sh (packaging/bundle.sh --out $DIST)"; echo "$ok ok, $bad FAIL" | tee -a "$R"; exit 1; }
PKG=$(ls "$DIST"/ScriptKitty-*.pkg 2>/dev/null | head -1)

# 0. Gatekeeper is on. If it were off, "nothing asked" would mean nothing.
GK=$(spctl --status 2>&1); echo "spctl --status: $GK" >> "$R"
case "$GK" in *"assessments enabled"*) pass "Gatekeeper is on here (spctl --status: $GK)" ;; *) fail "Gatekeeper is not on here (spctl --status: $GK): a run here proves nothing" ;; esac

# 1. nothing of ScriptKitty is installed yet
if [ -e "$LIB" ] || [ -e "$BIN" ]; then
  echo "an earlier ScriptKitty is here; removing it first" >> "$R"; bnd 120 sudo sk uninstall
fi
{ [ ! -e "$LIB" ] && [ ! -e "$BIN" ] && ! sudo launchctl print system/com.scriptkitty.mac >/dev/null 2>&1; } \
  && pass "before: no ScriptKitty folder, no sk, no service" || fail "before: ScriptKitty is already on this Mac"

# 2. serve the built files from 127.0.0.1 only (nothing public)
if command -v python3 >/dev/null 2>&1; then
  ( cd "$DIST" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 ) > "$OUT/wayin-server.txt" 2>&1 & SRV=$!
else
  ( cd "$DIST" && exec ruby -run -e httpd . -p "$PORT" -b 127.0.0.1 ) > "$OUT/wayin-server.txt" 2>&1 & SRV=$!
fi
up=""; for _ in $(seq 20); do curl -fsS -o /dev/null "http://127.0.0.1:$PORT/install-mac.sh" 2>/dev/null && { up=1; break; }; sleep 1; done
[ -n "$up" ] && pass "serving $DIST on 127.0.0.1:$PORT (not reachable from outside)" || fail "the local server did not come up: $(tail -2 "$OUT/wayin-server.txt")"
rm -f $TMPD/sk-wayin-served.sh
curl -fsSL -o $TMPD/sk-wayin-served.sh "http://127.0.0.1:$PORT/install-mac.sh"
[ "$(sha $TMPD/sk-wayin-served.sh)" = "$(sha "$DIST/install-mac.sh")" ] && [ -n "$(sha $TMPD/sk-wayin-served.sh)" ] \
  && pass "what curl got is the built install-mac.sh, byte for byte ($(sha "$DIST/install-mac.sh" | cut -c1-12)...)" || fail "the served install-mac.sh differs from the built one"
n=$(marks $TMPD/sk-wayin-served.sh)
[ "$n" = 0 ] && pass "a file curl in Terminal downloaded carries no com.apple.quarantine (the mark a browser sets)" || fail "curl's download carries the quarantine mark ($n)"

# 3. the exact line a person pastes: taken from the install page, with the address filled in
LINE=$(grep -m1 '^<pre><code>curl -fsSL' "$REPO/site/install.html" | sed 's/^<pre><code>//; s/&lt;address&gt;/ADDR/; s#https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download#ADDR#')
LINE=${LINE//ADDR/http://127.0.0.1:$PORT}
echo "the line from site/install.html: $LINE" >> "$R"
[ "$LINE" = "curl -fsSL http://127.0.0.1:$PORT/install-mac.sh | sudo bash" ] \
  && pass "the page's line, address filled: $LINE" || fail "the page's line is not the expected one: $LINE"
rm -f "$OUT/wayin-install.rc"
( bash -c "$LINE" > "$OUT/wayin-install.txt" 2>&1; echo $? > "$OUT/wayin-install.rc" ) &
IP=$!
for _ in $(seq 600); do [ -f "$OUT/wayin-install.rc" ] && break; sleep 1; done
[ -f "$OUT/wayin-install.rc" ] || { kill -9 $IP 2>/dev/null; echo 137 > "$OUT/wayin-install.rc"; }
cat "$OUT/wayin-install.txt" >> "$R"
IRC=$(cat "$OUT/wayin-install.rc")
{ [ "$IRC" = 0 ] && grep -q "Installed to /Library/Application Support/ScriptKitty and started" "$OUT/wayin-install.txt"; } \
  && pass "the one-liner exited 0 and said: Installed to /Library/Application Support/ScriptKitty and started" || fail "the one-liner: rc $IRC: $(tail -3 "$OUT/wayin-install.txt" | tr '\n' ' ')"
grep -q 'download mark' "$OUT/wayin-install.txt" && fail "the installer said a quarantine mark stayed on its files" || pass "the installer found no quarantine mark left (it looks after taking it off)"

# 4. no installed file carries the mark; the same scan finds a planted one (the control)
files=$(sudo find "$LIB" -type f 2>/dev/null | wc -l | tr -d ' ')
n=$(marks "$LIB" "$BIN" "$DAEMON" "$AGENT")
echo "scanned $files files under $LIB, plus sk, the LaunchDaemon and the LaunchAgent: $n marks" >> "$R"
{ [ "$n" = 0 ] && [ "${files:-0}" -gt 100 ]; } && pass "no com.apple.quarantine on any installed file ($files files scanned: the launcher, the bundled Python, mac.py, the window, sk, both plists)" \
  || fail "quarantine marks on installed files: $n (files scanned: $files)"
rm -rf $TMPD/sk-wayin-ctl; mkdir -p $TMPD/sk-wayin-ctl; cp "$LIB/ScriptKitty" $TMPD/sk-wayin-ctl/ScriptKitty
xattr -w com.apple.quarantine "0081;$(printf %x "$(date +%s)");Safari;" $TMPD/sk-wayin-ctl/ScriptKitty
c=$(marks $TMPD/sk-wayin-ctl)
[ "$c" = 1 ] && pass "CONTROL: the same scan finds the mark on a copy of the launcher that has one (so 0 above means none)" || fail "CONTROL: the scan did not find a planted mark (found $c)"
sudo xattr -l "$LIB/ScriptKitty" "$LIB/mac.py" >> "$R" 2>&1
{ echo "== the launcher's signature"; sudo codesign -dvv "$LIB/ScriptKitty" 2>&1 | grep -E 'Identifier|Format|flags|Signature|TeamIdentifier'
  echo "== spctl -a -t exec on the launcher (an explicit assessment; Gatekeeper does not run one for a file with no mark)"; spctl -a -vv -t exec "$LIB/ScriptKitty" 2>&1; echo "rc $?"; } >> "$R" 2>&1
res "launcher: an explicit spctl assessment is in this file above; what launchd did with it is the next check"

# 5. launchd started the launcher, the service runs, sk answers
sleep 3
sudo launchctl print system/com.scriptkitty.mac > "$OUT/wayin-launchctl.txt" 2>&1
grep -q 'state = running' "$OUT/wayin-launchctl.txt" && pass "launchd: com.scriptkitty.mac state = running" || fail "launchd: not running: $(head -5 "$OUT/wayin-launchctl.txt" | tr '\n' ' ')"
ps -axo pid=,ppid=,user=,command= | grep 'ScriptKitty' | grep -v grep >> "$R"
if ps -axo pid=,ppid=,user=,command= | awk '$2==1 && $3=="root" && index($0, "/ScriptKitty/ScriptKitty")' | grep -q .; then
  pass "the launcher runs as root with parent 1 (launchd started it), and no prompt stopped it"
else fail "no launcher process with parent 1 as root"; fi
ps -axo pid=,ppid=,user=,command= | grep -F 'ScriptKitty/python/bin/python3' | grep -v grep | grep -q . \
  && pass "the bundled Python is running the service" || fail "no process of the bundled Python"
t0=$(date +%s)
until sudo test -f "$STATE/status.json" || [ $(( $(date +%s) - t0 )) -gt 300 ]; do sleep 5; done
bndo 90 "$OUT/wayin-status.txt" sudo sk status
{ [ "$BNDRC" = 0 ] && [ -s "$OUT/wayin-status.txt" ]; } && pass "sudo sk status answers ($(head -1 "$OUT/wayin-status.txt" | cut -c1-100))" || fail "sudo sk status: rc $BNDRC: $(tail -2 "$OUT/wayin-status.txt")"

# 6. a delete is undone, SHA-256 equal to the original's
P=$HOME/sk-wayin; rm -rf "$P"; mkdir -p "$P"
head -c 5000 /dev/urandom | base64 > "$P/f1.txt"
sleep 8
H=$(sha "$P/f1.txt"); N0=$(D last); rm -f "$P/f1.txt"
N=$(D find delete "$P/f1.txt" "$N0" 20)
if [ -n "$N" ]; then
  bndo 90 "$OUT/wayin-undo.txt" sudo sk undo "$N"; urc=$BNDRC
  { [ "$urc" = 0 ] && [ -n "$H" ] && [ "$(sha "$P/f1.txt")" = "$H" ]; } \
    && pass "sk undo $N put f1.txt back: SHA-256 equal to the original ($(echo "$H" | cut -c1-12)...)" || fail "sk undo $N: rc $urc, sha $(sha "$P/f1.txt") vs $H"
else fail "no diary line for the delete of $P/f1.txt"; fi
rm -rf "$P"

# 7. uninstall, clean
bnd 120 sudo sk uninstall
! sudo launchctl print system/com.scriptkitty.mac >/dev/null 2>&1 && pass "uninstall: the service is gone" || fail "uninstall: the service is still loaded"
[ ! -e "$BIN" ] && pass "uninstall: the sk command is gone" || fail "uninstall: $BIN is still there"
[ ! -e "$LIB" ] && pass "uninstall: the program folder (launcher, Python, window) is gone" || fail "uninstall: $LIB is still there"
{ [ ! -e "$DAEMON" ] && [ ! -e "$AGENT" ]; } \
  && pass "uninstall: both launchd files are gone" || fail "uninstall: a launchd file is still there"
pgrep -f mac_tray >/dev/null 2>&1 && fail "uninstall: a cat process is still running" || pass "uninstall: no cat process left"

# 8. CONTROL: the same .pkg with a quarantine mark is still refused by Gatekeeper
if [ -n "$PKG" ]; then
  rm -f $TMPD/sk-wayin-q.pkg $TMPD/sk-wayin-nq.pkg
  cp "$PKG" $TMPD/sk-wayin-q.pkg; cp "$PKG" $TMPD/sk-wayin-nq.pkg
  xattr -w com.apple.quarantine "0081;$(printf %x "$(date +%s)");Safari;" $TMPD/sk-wayin-q.pkg
  [ "$(marks $TMPD/sk-wayin-q.pkg)" = 1 ] && [ "$(marks $TMPD/sk-wayin-nq.pkg)" = 0 ] \
    && pass "the two copies of the .pkg differ in the mark only (quarantined: 1, the other: 0)" || fail "the .pkg copies are not set up (marks: $(marks $TMPD/sk-wayin-q.pkg) and $(marks $TMPD/sk-wayin-nq.pkg))"
  [ "$(sha $TMPD/sk-wayin-q.pkg)" = "$(sha $TMPD/sk-wayin-nq.pkg)" ] && pass "and are the same bytes (SHA-256 equal)" || fail "the .pkg copies differ in content"
  { echo "== spctl -a -vv -t install, WITH the quarantine mark"; spctl -a -vv -t install $TMPD/sk-wayin-q.pkg; echo "rc $?"; } > "$OUT/wayin-spctl-q.txt" 2>&1; cat "$OUT/wayin-spctl-q.txt" >> "$R"
  grep -q 'rejected' "$OUT/wayin-spctl-q.txt" && ! grep -q '^rc 0' "$OUT/wayin-spctl-q.txt" \
    && pass "CONTROL: the .pkg with the mark is rejected by spctl ($(grep -m1 '^source=' "$OUT/wayin-spctl-q.txt"))" || fail "CONTROL: spctl did not reject the quarantined .pkg: $(tr '\n' ' ' < "$OUT/wayin-spctl-q.txt")"
  { echo "== spctl -a -vv -t install, WITHOUT the mark"; spctl -a -vv -t install $TMPD/sk-wayin-nq.pkg; echo "rc $?"; } > "$OUT/wayin-spctl-nq.txt" 2>&1; cat "$OUT/wayin-spctl-nq.txt" >> "$R"
  res "spctl on the same .pkg without the mark: $(tr '\n' ' ' < "$OUT/wayin-spctl-nq.txt") (an explicit assessment looks at the signature, so it may reject both; the next two lines are what a double-click does)"
  # what a double-click does: with the mark Gatekeeper's "Not Opened" and no Installer; without it the Installer opens (runs 7, 10 and 11 saw both)
  pkill -x Installer 2>/dev/null; sudo killall -9 CoreServicesUIAgent 2>/dev/null
  bnd 10 open $TMPD/sk-wayin-q.pkg; sleep 10
  QI=$(pgrep -x Installer >/dev/null 2>&1 && echo yes || echo no); bnd 10 screencapture -x "$OUT/shot-wayin-with-mark.png"
  res "double-click of the .pkg WITH the mark: Installer running = $QI (expected no: Gatekeeper's Not Opened); screenshot shot-wayin-with-mark.png"
  pkill -x Installer 2>/dev/null; sudo killall -9 CoreServicesUIAgent 2>/dev/null; sleep 2
  bnd 10 open $TMPD/sk-wayin-nq.pkg; sleep 10
  NI=$(pgrep -x Installer >/dev/null 2>&1 && echo yes || echo no); bnd 10 screencapture -x "$OUT/shot-wayin-without-mark.png"
  res "double-click of the same .pkg WITHOUT the mark: Installer running = $NI (expected yes); screenshot shot-wayin-without-mark.png"
  pkill -x Installer 2>/dev/null; sudo killall -9 CoreServicesUIAgent 2>/dev/null
  rm -f $TMPD/sk-wayin-q.pkg $TMPD/sk-wayin-nq.pkg
else
  fail "no ScriptKitty-*.pkg in $DIST: the control (the .pkg with a mark is still refused) was not run"
fi

echo "$ok ok, $bad FAIL" | tee -a "$R"
[ $bad -eq 0 ] && echo "WAYIN PASS" | tee -a "$R"
[ $bad -eq 0 ]
