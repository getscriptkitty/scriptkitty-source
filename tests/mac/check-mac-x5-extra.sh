#!/bin/bash
# Row x5 (opening the window from the cat's menu) on the Pi, with FAKES: what runs on a real Mac is tests/mac/real/real-x5.sh
# with tests/mac/real/cat-click.c and cat-menu.js. SUBSTITUTED here: the Mac. A fake clang, tool, pgrep, pkill, sqlite3,
# osascript, screencapture and sudo stand in; the fake "window" appears only when the fake click path the script took is the
# one the fake accepts. So this shows the script's logic (the grants it writes, where it clicks, what it counts as opened, that a
# click that opens nothing is reported as NOT OPENED, that every GUI call is bounded) and that cat-click.c has no typo against
# the declarations of Apple's headers as remembered (tests/mac/stubs); it does NOT show that a click works on a Mac.
# Each check has a CONTROL: the same check on a changed script, tool or fake that must fail.
R=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $1"; ok=$((ok + 1)); }
fail() { echo "FAIL  $1"; bad=$((bad + 1)); }
S="$R/tests/mac/real/real-x5.sh"; C="$R/tests/mac/real/cat-click.c"

# ---- 1. cat-click.c against the (remembered) declarations
gcc -Wall -Wextra -Werror -fsyntax-only -I"$R/tests/mac/stubs" "$C" 2>"$W/gcc.txt" \
  && pass "cat-click.c compiles against the stubbed Apple declarations" || fail "cat-click.c: $(head -3 "$W/gcc.txt")"
sed 's/AXUIElementPerformAction(m,/AXUIElementPerformActio(m,/' "$C" > "$W/mut.c"
gcc -Wall -Wextra -Werror -fsyntax-only -I"$R/tests/mac/stubs" "$W/mut.c" 2>/dev/null \
  && fail "CONTROL: a misspelt Accessibility call still compiled, so the check above shows nothing" || pass "CONTROL: a misspelt Accessibility call is caught"

# ---- 2. every call that can hang on the GUI goes through bnd/out; nothing calls sk window
bare() {  # lines that start a GUI program not through bnd or out
  grep -nE '(^|[;&|] *)(osascript|screencapture|open |"\$TOOL"|launchctl|killall|pkill|sk window)' "$1" | grep -vE '^[0-9]+:[[:space:]]*#|bnd [0-9]+|out [0-9]+|sudo killall tccd'
}
[ -z "$(bare "$S")" ] && pass "real-x5.sh: every GUI call is bounded (bnd/out), no bare call" || fail "unbounded call: $(bare "$S" | head -2)"
grep -q 'sk window' <(grep -v '^#' "$S" | grep -v 'does not call\|say "') && fail "real-x5.sh calls sk window" || pass "real-x5.sh never calls sk window (a window seen came from the menu)"
sed 's|^clean() {|osascript -e "x"\nclean() {|' "$S" > "$W/mut.sh"
[ -n "$(bare "$W/mut.sh")" ] && pass "CONTROL: a bare osascript call is found by the same check" || fail "CONTROL: the bare-call check missed a bare osascript"

# ---- 3. the fakes
mkdir -p "$W/bin" "$W/state"
cat > "$W/fake-tool" <<'EOF'
#!/bin/bash
# fake sk-catclick: SKFAKE_WAY says which way the fake accepts: ax, mouse, keyboard, systemevents (via fake osascript) or none
ST=$SKFAKE_STATE; echo "tool $*" >> "$ST/calls"
case $1 in
  trusted) echo "AXIsProcessTrusted=1" ;;
  windows) case $2 in 4242) echo "win pid=4242 owner=\"osascript\" layer=25 onscreen=1 bounds=1500,0,24,24 name=\"Item-0\""; [ -e "$ST/menu" ] && echo "win pid=4242 owner=\"osascript\" layer=101 onscreen=1 bounds=1450,24,200,120 name=\"\"" ;;
             "Google Chrome") [ -e "$ST/chrome" ] && echo "win pid=777 owner=\"Google Chrome\" layer=0 onscreen=1 bounds=100,100,900,700 name=\"ScriptKitty\"" ;; esac; echo "n window(s)" ;;
  where) case $3 in statusitem) echo "1500 0 24 24" ;; menu) [ -e "$ST/menu" ] && echo "1450 24 200 120" || exit 1 ;; esac ;;
  ax) echo "AX role=\"AXMenuBarItem\""; [ -e "$ST/menu" ] && echo "  AX role=\"AXMenuItem\" title=\"Open ScriptKitty\"" ;;
  axmenu) [ "$SKFAKE_WAY" = ax ] || [ "$SKFAKE_WAY" = none ] && touch "$ST/menu"; echo "AXPress on the cat: AX error 0" ;;
  axpos) [ "$SKFAKE_NOAXPOS" = 1 ] && exit 3; echo "1550 40" ;;
  axitem) [ -e "$ST/menu" ] && [ "$SKFAKE_WAY" = ax ] && touch "$ST/chrome"; echo "AXPress" ;;
  click) if [ "$2 $3" = "1512 12" ]; then touch "$ST/menu"
         elif [ -e "$ST/menu" ] && { [ "$2 $3" = "1550 40" ] || [ "$SKFAKE_NOAXPOS" = 1 -a "$2 $3" = "1550 40" ]; } && [ "$SKFAKE_WAY" = mouse ]; then touch "$ST/chrome"; fi
         echo "clicked at $2,$3" ;;
  key) [ -e "$ST/menu" ] && [ "$SKFAKE_WAY" = keyboard ] && [ "$2" = return ] && touch "$ST/chrome"; echo "key $2" ;;
esac
exit 0
EOF
printf '#!/bin/bash\n# fake clang: the -o target becomes the fake tool\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && { cp "$SKFAKE_TOOL" "$2"; exit 0; }; shift; done\nexit 1\n' > "$W/bin/clang"
printf '#!/bin/bash\nexec "$@"\n' > "$W/bin/sudo"
printf '#!/bin/bash\necho "$@" >> "$SKFAKE_STATE/sql"\n' > "$W/bin/sqlite3"
printf '#!/bin/bash\necho "killall $@" >> "$SKFAKE_STATE/calls"\n' > "$W/bin/killall"
printf '#!/bin/bash\n[ -e "$SKFAKE_STATE/cat-less" ] && exit 1\ncase "$*" in *mac_tray.js*) echo 4242 ;; *"Google Chrome"*) [ -e "$SKFAKE_STATE/chrome" ] && { [ "$1" = -fl ] && echo "777 Chrome --app=http://127.0.0.1:1/" || echo 777; } ;; esac\nexit 0\n' > "$W/bin/pgrep"
printf '#!/bin/bash\ncase "$*" in *Chrome*) rm -f "$SKFAKE_STATE/chrome" ;; esac\nrm -f "$SKFAKE_STATE/menu"; exit 0\n' > "$W/bin/pkill"
printf '#!/bin/bash\n# fake System Events: the cat-menu.js call; "open" only counts when the menu is open and this is the way\ncase "$*" in *cat-menu.js*open*) [ -e "$SKFAKE_STATE/menu" ] && [ "$SKFAKE_WAY" = systemevents ] && touch "$SKFAKE_STATE/chrome" ;; *cat-menu.js*) [ "$SKFAKE_WAY" = systemevents ] && touch "$SKFAKE_STATE/menu" ;; esac\nexit 0\n' > "$W/bin/osascript"
printf '#!/bin/bash\nfor a; do :; done; echo png > "$a"\n' > "$W/bin/screencapture"
printf '#!/bin/bash\necho 15.0\n' > "$W/bin/sw_vers"
printf '#!/bin/bash\nexit 0\n' > "$W/bin/launchctl"
chmod +x "$W"/bin/* "$W/fake-tool"

play() {  # way [script]: run the script against the fakes; the results file is $W/out-WAY/results-x5.txt
  local way=$1 script=${2:-$S} o="$W/out-$1"; rm -rf "$o" "$W/state"; mkdir -p "$o" "$W/state"
  [ -n "$3" ] && touch "$W/state/$3"
  PATH="$W/bin:$PATH" OUT="$o" TOOL="$W/sk-catclick" TCC_DB="$W/TCC.db" SKFAKE_STATE="$W/state" SKFAKE_TOOL="$W/fake-tool" \
    SKFAKE_WAY=$way SKFAKE_NOAXPOS=$SKFAKE_NOAXPOS SK_X5_NAP=0.02 timeout 120 bash "$script" > "$o/stdout.txt" 2>&1
  echo $? > "$o/rc"
}
res_has() { grep -q "$2" "$W/out-$1/results-x5.txt" 2>/dev/null; }

# ---- 4. each way, found by the script; and nothing opened is said as NOT OPENED
for way in systemevents ax mouse keyboard; do
  play $way
  if res_has $way "^RESULT x5 OPENED: .*by way $way;" && [ "$(cat "$W/out-$way/rc")" = 0 ]; then pass "a window opened by the $way way is reported OPENED by $way"; else fail "way $way: $(tail -2 "$W/out-$way/results-x5.txt" 2>/dev/null)"; fi
done
play none
res_has none "^RESULT x5 NOT OPENED" && ! res_has none "^RESULT x5 OPENED" && pass "CONTROL: when no click opens a window the run says NOT OPENED, not OPENED" || fail "CONTROL: none: $(tail -2 "$W/out-none/results-x5.txt")"
res_has ax "way systemevents: no window opened" && pass "an earlier way that opened nothing is reported as such before the next is tried" || fail "no line for the systemevents way that failed first"
res_has none "way keyboard: no window opened" && pass "every one of the four ways was tried before NOT OPENED" || fail "not all ways tried"
# the real mouse click (CGEvent) is tried first: in runs 14 and 15 the Accessibility press came first and opened the
# window, so the mouse way was never reached (CONTROL: the script before this, systemevents first, fails here)
o=$(grep "^RESULT x5 way" "$W/out-ax/results-x5.txt" 2>/dev/null | head -1)
case "$o" in "RESULT x5 way mouse:"*) pass "the real mouse click is the first way tried, before System Events and the Accessibility press" ;; *) fail "the first way tried is not the real mouse click: ${o:-no way line}" ;; esac

# ---- 5. the control state, the grants, the clicks
res_has mouse "^RESULT x5 control: before any click 0 Chrome app window" && [ -s "$W/out-mouse/shot-x5-before.png" ] && pass "the before-shot and the zero-window control are taken before any click" || fail "no control line / shot"
play mouse
grep -q 'click 1512 12' "$W/state/calls" && pass "the mouse way clicks the centre of the status item window (where CGWindowList put it)" || fail "mouse way: $(grep click "$W/state/calls" | head -2)"
grep -q 'click 1550 40' "$W/state/calls" && pass "the mouse way clicks the menu item where Accessibility says it is" || fail "no click on the menu item's place"
SKFAKE_NOAXPOS=1 play mouse
grep -q 'click 1550 40' "$W/state/calls" && res_has mouse "OPENED: .*by way mouse" && pass "without an Accessibility position the item's place comes from the menu window (x centre, y + 16)" || fail "fallback place: $(grep click "$W/state/calls")"
SKFAKE_NOAXPOS=0
for svc in kTCCServiceAccessibility kTCCServicePostEvent; do
  grep -q "$svc', '$W/sk-catclick'" "$W/state/sql" && pass "$svc is written for the click tool" || fail "no $svc row for the tool"
  grep -q "$svc', '/usr/bin/osascript'" "$W/state/sql" && pass "$svc is written for osascript" || fail "no $svc row for osascript"
done
grep -q "kTCCServiceAccessibility', 'com.apple.systemevents', 0" "$W/state/sql" && pass "Accessibility is written for System Events by bundle id" || fail "no System Events row"
grep -q 'killall tccd' "$W/state/calls" && pass "tccd is restarted after the rows are written" || fail "tccd not restarted"
# control: a script that writes no grants has no such rows (the check above is not satisfied by anything else)
sed 's/^tcc() {/tcc() { return 0;/' "$S" > "$W/nogrant.sh"; play ax "$W/nogrant.sh"
grep -q "INSERT OR REPLACE INTO access.*kTCCServiceAccessibility" "$W/state/sql" && fail "CONTROL: rows still written without tcc()" || pass "CONTROL: without the tcc() function no row is written, and the grant check fails there"

# ---- 6. no cat: said, nothing clicked
play ax "$S" cat-less
res_has ax "^RESULT x5 NOT RUN: no cat process" && ! grep -q 'tool click\|tool axmenu' "$W/state/calls" 2>/dev/null && pass "with no cat running the run says so and clicks nothing" || fail "no-cat: $(tail -1 "$W/out-ax/results-x5.txt")"
# ---- 7. cat-menu.js takes the cat's process id
grep -q "unixId() !== want" "$R/tests/mac/real/cat-menu.js" && pass "cat-menu.js tries only the cat's own process when given its id" || fail "cat-menu.js ignores the id"
echo "$ok ok, $bad FAIL"
[ $bad -eq 0 ]
