#!/bin/bash
# Linux is the command line (a design decision): install.sh sets up the desktop window/cat only with SK_WINDOW=1.
# Runs the real if-line from install.sh with a stand-in install-ui.sh; a control flips the guard off.
R=$(cd "$(dirname "$0")/../.." && pwd)
ok=0; bad=0
pass() { echo "ok    $1"; ok=$((ok+1)); }
fail() { echo "FAIL  $1"; bad=$((bad+1)); }
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
mkdir -p "$W/ui"; printf 'echo UI-RAN\n' > "$W/ui/install-ui.sh"
block() {  # the window block of install.sh, from its if-line to its fi
  awk '/^if .*ui\/install-ui.sh/{p=1} p{print} p&&/^fi$/{exit}' "$1"
}
B=$(block "$R/install.sh")
[ -n "$B" ] || { echo "FAIL  install.sh has no window block"; echo "0 ok, 1 FAIL"; exit 1; }
run() { (HERE="$W"; LIB=/nonexistent; say() { :; }; eval "$B") 2>/dev/null; }
out=$(SK_WINDOW= run); [[ "$out" != *UI-RAN* ]] && pass "no SK_WINDOW: the window is not set up" || fail "window set up without SK_WINDOW"
out=$(SK_WINDOW=1 run); [[ "$out" == *UI-RAN* ]] && pass "SK_WINDOW=1: the window is set up" || fail "SK_WINDOW=1 did not set it up"
# CONTROL: the old guard (only the file test) sets it up by default, so the first check can fail
sed 's/^if \[ "\${SK_WINDOW:-0}" = "1" \] && /if /' "$R/install.sh" > "$W/old.sh"
B=$(block "$W/old.sh"); out=$(SK_WINDOW= run)
[[ "$out" == *UI-RAN* ]] && pass "CONTROL: without the guard the window is set up by default" || fail "control: guard removal did not change anything"
grep -q 'uninstall-ui.sh' "$R/install.sh" && pass "uninstall still removes a window set up earlier" || fail "uninstall-ui call gone"
echo "$ok ok, $bad FAIL"; [ $bad -eq 0 ]
