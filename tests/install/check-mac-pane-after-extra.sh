#!/usr/bin/env bash
# Row m5: from the .pkg, the Full Disk Access pane must open only AFTER Installer.app has quit, so the person reads
# Installer's last page (which says what to do in the pane) first; the one-line install (no Installer page) opens it at once.
# Real Mac runs 18-20 (tests/mac/real-runs/run-20/m5-clean.txt): the postinstall opened System Settings DURING the install,
# and it came up in front of the last page.
# What runs here, on Linux: build.sh builds the .pkg from REPO; its own postinstall (from the package's Scripts) runs the staged
# install-mac.sh with DESTDIR, the Mac commands stubbed: stat (console user "runner", uid 501), id, launchctl (logs; `asuser`
# runs the rest), sudo (runs the rest), open (logs the time and the address), pgrep (Installer "running" while a flag file is
# there; taking the flag away is the person pressing Close). The waiter the install leaves is then run as launchd would run it.
# SUBSTITUTED: the Mach-O Pythons (a stand-in tarball, its SHA-256 faked, as check-mac-pkg-extra.sh does); the postinstall's
# fixed folder and log path (sed onto this run's folder); for the bounded-wait case only, the 1800 s bound (sed to 2 s).
# NOT shown: launchd itself (bootstrap into gui/501), that Installer.app's process is named Installer and quits on Close,
# that System Settings comes to the front: that is the real run's job (tests/mac/real/real-installer.sh with CLOSE=1).
# (run 25's tails): case 8, SK_TEST_PANE_WAIT (tests only) bounds the installed waiter without editing it, and a value
# that is not a number is not taken; case 9, the detached waiter (launchd refused the job) writes its own log, opened as the
# person. Control: the parent d7b88bf fails 8 and 9 (tests/install/m5-tails-control-20261122.txt).
# Usage: check-mac-pane-after-extra.sh [REPO]   (the control runs it against the commit before the fix: it must FAIL)
set -u
unset -f grep 2>/dev/null
R=$(cd "${1:-$(dirname "${BASH_SOURCE[0]}")/../..}" && pwd)
CACHE="${SK_BUILD_CACHE:-$HOME/.cache/scriptkitty-build}"; mkdir -p "$CACHE"
W=$(mktemp -d -p "$CACHE" m5-pane.XXXXXX)
trap 'pkill -9 -f -- "$W/" 2>/dev/null; rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
fin() { echo "$ok ok, $bad FAIL"; [ $bad = 0 ]; exit; }
for t in xar cpio; do command -v $t >/dev/null || { fail "$t is not installed: the .pkg cannot be built or opened"; fin; }; done
URL='x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles'
REAL_LIB="/Library/Application Support/ScriptKitty"

bash "$R/packaging/mac-pkg/build.sh" --out "$W/out" --version 9.8.7 > "$W/build.out" 2>&1 || { fail "build.sh: $(tail -3 "$W/build.out" | tr '\n' ' ')"; fin; }
mkdir -p "$W/x" "$W/sc" "$W/pl"
( cd "$W/x" && xar -xf "$W/out/ScriptKitty-9.8.7.pkg" ) || { fail "xar cannot open the .pkg"; fin; }
( cd "$W/sc" && gzip -dc "$W/x/component.pkg/Scripts" | cpio -id --quiet ) || { fail "no Scripts in the .pkg"; fin; }
( cd "$W/pl" && gzip -dc "$W/x/component.pkg/Payload" | cpio -id --quiet ) || { fail "no Payload in the .pkg"; fin; }
STG="$W/pl/Library/Application Support/ScriptKitty-pkg"
IM="$R/packaging/install-mac.sh"
PYTAG=$(sed -n 's/^PYTAG=\([0-9]*\).*/\1/p' "$IM" | head -1); PYVER=$(sed -n 's/^PYVER=\([0-9.]*\).*/\1/p' "$IM" | head -1)
PIN=$(sed -n 's/^[[:space:]]*aarch64) PYSHA=\([0-9a-f]\{64\}\).*/\1/p' "$IM")
mkdir -p "$W/fp/python/bin"; printf '#!/bin/sh\necho 3\n' > "$W/fp/python/bin/python3"; chmod 755 "$W/fp/python/bin/python3"; tar -C "$W/fp" -czf "$W/fake.tgz" python
for A in aarch64 x86_64; do cp "$W/fake.tgz" "$STG/cpython-$PYVER+$PYTAG-$A-apple-darwin-install_only.tar.gz"; done

# the Mac's commands, stubbed; every call that matters is logged with its time
M="$W/stubs"; mkdir -p "$M"; CL="$W/calls.log"; : > "$CL"
mk() { printf '#!/bin/bash\n%s\n' "$2" > "$M/$1"; chmod 755 "$M/$1"; }
mk uname 'case "$1" in -s) echo Darwin;; -m) echo arm64;; esac'; mk sw_vers 'echo 14.5'; mk sysctl 'echo 1'; mk chown ':'
mk pkgutil ':'; mk xattr ':'; mk curl "echo CURL >> '$CL'"
mk id 'if [ "$*" = "-u" ]; then echo 0; elif [ "$1" = -u ]; then echo 501; elif [ "$1" = -un ]; then echo root; else echo "uid=0(root)"; fi'
mk stat 'case "$*" in *%Su*/dev/console*) echo runner;; *%u*/dev/console*) echo 501;; *) echo dev;; esac'
mk shasum "f=\$3; case \"\$f\" in *.tar.gz) echo \"$PIN  \$f\";; *) sha256sum \"\$f\";; esac"
mk launchctl "echo \"\$(date +%s.%N) launchctl \$*\" >> '$CL'
case \"\$1\" in
  print) echo 'state = running' ;;
  asuser) shift 2; exec \"\$@\" ;;
  bootstrap) case \"\$2\" in gui/*) [ -e '$W/no-launchd-job' ] && exit 5 ;; esac ;;
esac
exit 0"
mk sudo "echo \"\$(date +%s.%N) sudo \$*\" >> '$CL'; [ \"\$1\" = -u ] && shift 2; exec \"\$@\""
mk open "echo \"\$(date +%s.%N) open \$*\" >> '$CL'"
mk pgrep "[ \"\$*\" = '-x Installer' ] && [ -e '$W/installer-running' ] && exit 0; exit 1"
export PATH="$M:$PATH"

opens() { command grep -c "^[0-9.]* open $URL\$" "$CL"; }   # the open command itself, not launchctl/sudo lines naming it
# the package's own postinstall, its fixed paths moved onto a copy of the unpacked folder; prints the seconds it took
postinstall() {  # case name
  local C="$W/case-$1"; mkdir -p "$C"; cp -a "$W/pl/." "$C/pl/"
  sed -e "s|^STAGE=.*|STAGE=\"$C/pl/Library/Application Support/ScriptKitty-pkg\"|" -e "s|^LOGF=.*|LOGF=\"$C/pkg.log\"|" "$W/sc/postinstall" > "$C/postinstall"
  local t0; t0=$(date +%s.%N)
  DESTDIR="$C/droot" timeout 60 /bin/bash "$C/postinstall" > "$C/out" 2>&1; local rc=$?; echo "rc=$rc took=$(calc "$(date +%s.%N) - $t0")" > "$C/rc"
}
waitfor() {  # seconds, test command...: true as soon as it holds
  local n=$(( $1 * 10 )); shift
  while [ $n -gt 0 ]; do "$@" && return 0; sleep 0.1; n=$((n - 1)); done; return 1
}
has_open() { [ "$(opens)" -ge 1 ]; }
calc() { awk "BEGIN { print $* }"; }
PG=/usr/bin/pgrep   # the real one: "pgrep" in PATH is the stub

# ---- 1. the last page says the pane opens when Close is pressed
CON="$W/x/Resources/en.lproj/conclusion.html"
if command grep -q 'When you press <b>Close</b>, System Settings opens at <i>Privacy &amp; Security &gt; Full Disk Access</i>' "$CON" \
   && ! command grep -q 'System Settings is open at' "$CON"; then pass "Installer's last page: \"When you press Close, System Settings opens at Privacy & Security > Full Disk Access\" (not \"is open\")"
else fail "Installer's last page does not say the pane opens on Close: $(command grep -o '<ol><li>[^<]*' "$CON" | head -1)"; fi

# ---- 2. from the .pkg, Installer still on its last page: nothing opens; a launchd job for the person waits instead
: > "$CL"; touch "$W/installer-running"
postinstall pkg
C="$W/case-pkg"; DL="$C/droot$REAL_LIB"
command grep -q '^rc=0 ' "$C/rc" && pass "the .pkg's postinstall ran the staged install-mac.sh to the end ($(cat "$C/rc"))" || fail "postinstall: $(cat "$C/rc"); $(tail -3 "$C/out" | tr '\n' ' ')"
sleep 2
if [ "$(opens)" = 0 ]; then pass "while Installer is open (its last page showing), the install opened no System Settings (0 open calls, 2 s after the postinstall ended)"
else fail "the install opened System Settings while Installer was still open: $(command grep " open " "$CL" | head -1)"; fi
if command grep -q "launchctl bootstrap gui/501 $DL/fda-pane.plist\$" "$CL"; then pass "the waiter is a launchd job of the person at the screen (launchctl bootstrap gui/501 .../fda-pane.plist), not a child of the install"
else fail "no launchd job for the person was bootstrapped: $(command grep -o 'launchctl bootstrap [^ ]*' "$CL" | tr '\n' ' ')"; fi
if python3 -I - "$DL/fda-pane.plist" "$REAL_LIB/fda-pane.sh" <<'PY'; then pass "fda-pane.plist: Label com.scriptkitty.fda-pane, runs /bin/bash on the installed fda-pane.sh, RunAtLoad, not KeepAlive"; else fail "fda-pane.plist is missing or wrong"; fi
import plistlib, sys
try:
    p = plistlib.load(open(sys.argv[1], 'rb'))
except Exception as e:
    print('   ', e); sys.exit(1)
sys.exit(0 if p.get('Label') == 'com.scriptkitty.fda-pane' and p.get('ProgramArguments') == ['/bin/bash', sys.argv[2]]
         and p.get('RunAtLoad') is True and p.get('KeepAlive') is False else 1)
PY
[ -f "$DL/fda-pane.sh" ] && bash -n "$DL/fda-pane.sh" && command grep -q "$URL" "$DL/fda-pane.sh" \
  && pass "fda-pane.sh is installed, parses (bash -n), names the Full Disk Access address" || fail "fda-pane.sh missing or broken"

# ---- 3. the waiter, run as launchd runs it: it opens the pane only after Installer has quit
: > "$CL"; touch "$W/installer-running"
/bin/bash "$DL/fda-pane.sh" > "$W/waiter.out" 2>&1 & WP=$!
sleep 3
n_before=$(opens)
TC=$(date +%s.%N); rm -f "$W/installer-running"          # the person presses Close; Installer quits
if waitfor 5 has_open && waitfor 3 eval '! kill -0 $WP 2>/dev/null'; then
  TO=$(command grep " open $URL\$" "$CL" | head -1 | cut -d' ' -f1)
  if [ "$n_before" = 0 ] && [ "$(calc "($TO >= $TC)")" = 1 ]; then
    pass "the waiter: 0 opens during 3 s with Installer open; after it quit, one open of the pane $(calc "$TO - $TC" | cut -c1-4) s later, then the waiter ended"
  else fail "the waiter opened the pane before Installer quit (opens before: $n_before; open at $TO, Close at $TC)"; fi
else fail "the waiter did not open the pane within 5 s of Installer quitting, or did not end (opens: $(opens)); $(tr '\n' ' ' < "$W/waiter.out" 2>/dev/null)"; fi
kill -9 $WP 2>/dev/null; wait $WP 2>/dev/null

# ---- 4. bounded: Installer never quits, the waiter gives up quietly (bound SUBSTITUTED 1800 -> 2 s)
: > "$CL"; touch "$W/installer-running"
if [ -f "$DL/fda-pane.sh" ] && command grep -q '1800' "$DL/fda-pane.sh"; then
  sed 's/1800/2/g' "$DL/fda-pane.sh" > "$W/fda-pane-2s.sh"
  timeout 15 /bin/bash "$W/fda-pane-2s.sh" > "$W/waiter2.out" 2>&1; rc=$?
  if [ $rc = 0 ] && [ "$(opens)" = 0 ] && command grep -q 'Installer still open' "$W/waiter2.out"; then
    pass "bounded: with Installer never quitting the waiter ends by itself after its bound (2 s here, 1800 s shipped), opens nothing, exit 0"
  else fail "bounded wait: rc $rc, opens $(opens): $(tr '\n' ' ' < "$W/waiter2.out")"; fi
else fail "no 1800 s bound in fda-pane.sh"; fi

# ---- 5. no launchd job (bootstrap refused): the same waiter, detached; the postinstall still returns at once
: > "$CL"; touch "$W/installer-running" "$W/no-launchd-job"
postinstall nojob
rm -f "$W/no-launchd-job"; C="$W/case-nojob"
took=$(sed -n 's/.*took=\([0-9.]*\).*/\1/p' "$C/rc")
sleep 2
if command grep -q '^rc=0 ' "$C/rc" && [ "$(calc "($took < 20)")" = 1 ] && [ "$(opens)" = 0 ] && $PG -f -- "$C/droot.*fda-pane.sh" >/dev/null 2>&1; then
  rm -f "$W/installer-running"
  if waitfor 5 has_open && waitfor 3 eval '! $PG -f -- "$C/droot.*fda-pane.sh" >/dev/null 2>&1'; then
    pass "no launchd job: the postinstall still returned (${took} s) while Installer was open, the waiter ran on detached as the person (sudo -u #501), opened the pane after Installer quit, and ended"
  else fail "no launchd job: the detached waiter did not open the pane after Installer quit (opens $(opens))"; fi
else fail "no launchd job: $(cat "$C/rc"), opens $(opens), waiter running: $($PG -f -- "$C/droot.*fda-pane.sh" >/dev/null && echo yes || echo no)"; fi
rm -f "$W/installer-running"

# ---- 6. the one-line install (no Installer page): the pane opens at once, during the install, for the person
: > "$CL"; touch "$W/installer-running"
C="$W/case-oneliner"; mkdir -p "$C"; cp -a "$W/pl/." "$C/pl/"
DESTDIR="$C/droot" timeout 60 /bin/bash "$C/pl/Library/Application Support/ScriptKitty-pkg/install-mac.sh" > "$C/out" 2>&1; rc=$?
if [ $rc = 0 ] && [ "$(opens)" = 1 ] && command grep -q "launchctl asuser 501 sudo -u #501 open $URL\$" "$CL" && ! command grep -q 'fda-pane' "$CL"; then
  pass "the one-line install opens the pane at once, as the person (launchctl asuser 501 sudo -u #501 open ...), no waiter"
else fail "one-line install: rc $rc, opens $(opens): $(command grep -E 'asuser|fda-pane' "$CL" | cut -d' ' -f2- | tr '\n' ' ')"; fi
rm -f "$W/installer-running"

# ---- 7. uninstall takes the person's waiter job away too
command grep -q 'bootout "gui/\$cuid/com.scriptkitty.fda-pane"' "$W/case-pkg/droot$REAL_LIB/uninstall.sh" 2>/dev/null \
  && pass "uninstall.sh boots out com.scriptkitty.fda-pane for each person" || fail "uninstall.sh leaves the waiter job"

# ---- 8. (for the real Mac run) SK_TEST_PANE_WAIT bounds the INSTALLED waiter without editing it; launchd starts
# the job without it, so 1800 s stays the bound shipped; a value that is not a number is not taken
DL="$W/case-pkg/droot$REAL_LIB"
: > "$CL"; touch "$W/installer-running"
t0=$(date +%s.%N); SK_TEST_PANE_WAIT=2 timeout 15 /bin/bash "$DL/fda-pane.sh" > "$W/waiter8.out" 2>&1; rc=$?; took=$(calc "$(date +%s.%N) - $t0")
( SK_TEST_PANE_WAIT=abc timeout 2 /bin/bash "$DL/fda-pane.sh" > "$W/waiter8b.out" 2>&1 )
( timeout 2 /bin/bash "$DL/fda-pane.sh" > "$W/waiter8c.out" 2>&1 )
if [ $rc = 0 ] && [ "$(calc "($took >= 2 && $took < 6)")" = 1 ] && [ "$(opens)" = 0 ] && command grep -q 'at most 2s' "$W/waiter8.out" \
   && command grep -q 'Installer still open after 2s: the pane is not opened' "$W/waiter8.out" \
   && command grep -q 'at most 1800s' "$W/waiter8b.out" && command grep -q 'at most 1800s' "$W/waiter8c.out"; then
  pass "test bound: SK_TEST_PANE_WAIT=2 on the installed fda-pane.sh: gave up after $(echo "$took" | cut -c1-4) s, said so, opened nothing; =abc and unset: 1800 s"
else fail "test bound: rc $rc, took $took s, opens $(opens): $(tr '\n' ' ' < "$W/waiter8.out") | abc: $(head -1 "$W/waiter8b.out") | unset: $(head -1 "$W/waiter8c.out")"; fi
rm -f "$W/installer-running"

# ---- 9. no launchd job: the detached waiter writes its own log (opened as the person), so a real run can read it
# SUBSTITUTED: the log's path /private/tmp/... (sed onto this run's folder: the Pi has no /private/tmp)
: > "$CL"; touch "$W/installer-running" "$W/no-launchd-job"
C="$W/case-nojob-log"; mkdir -p "$C"; cp -a "$W/pl/." "$C/pl/"; PLOG="$W/pane9.log"
IMS="$C/pl/Library/Application Support/ScriptKitty-pkg/install-mac.sh"
sed -i "s|^PANE_LOG=.*|PANE_LOG=$PLOG|" "$IMS"
sed -e "s|^STAGE=.*|STAGE=\"$C/pl/Library/Application Support/ScriptKitty-pkg\"|" -e "s|^LOGF=.*|LOGF=\"$C/pkg.log\"|" "$W/sc/postinstall" > "$C/postinstall"
DESTDIR="$C/droot" timeout 60 /bin/bash "$C/postinstall" > "$C/out" 2>&1; rc=$?
rm -f "$W/no-launchd-job"
waitfor 5 command grep -qs 'waiting for Installer to quit' "$PLOG"
rm -f "$W/installer-running"
waitfor 5 command grep -qs 'Installer has quit: opening Full Disk Access' "$PLOG"
sleep 0.5
if [ $rc = 0 ] && command grep -qs 'started detached, as .*: launchd did not take the job' "$PLOG" \
   && command grep -q 'waiting for Installer to quit (at most 1800s)' "$PLOG" && command grep -q 'Installer has quit: opening Full Disk Access' "$PLOG" \
   && [ "$(opens)" = 1 ]; then
  pass "no launchd job: the detached waiter's own log says it started detached, waited (1800 s bound), then opened the pane once Installer quit"
else fail "no launchd job, the waiter's log: rc $rc, opens $(opens): $(tr '\n' '|' < "$PLOG" 2>/dev/null || echo 'no log')"; fi
$PG -f -- "$C/droot.*fda-pane.sh" >/dev/null 2>&1 && pkill -9 -f -- "$C/droot.*fda-pane.sh"
fin
