#!/usr/bin/env bash
# exam 21 Nov, finding 14: with a group-writable TMPDIR the Mac checks failed in bulk (18, 12 and 13 FAILs) and no
# line named the cause. Now each stops at once with ONE line that names the folder. Control: a TMPDIR at mode 755 passes.
# The cases judge TMPDIR, and a Mac check takes SK_SCRATCH over TMPDIR, so SK_SCRATCH is cleared for them: a suite run
# that gives every check its own SK_SCRATCH would otherwise make this check 1 ok / 3 FAIL (tests/pi-suites.sh run()).
set -u
unset SK_SCRATCH
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W=$(mktemp -d); trap 'chmod -R u+w "$W"; rm -rf "$W"' EXIT
chmod 755 "$W"; mkdir -p "$W/open" "$W/safe"; chmod 775 "$W/open"; chmod g+w "$W/open"; chmod 755 "$W/safe"
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
for c in check-mac.py check-mac-ui.py check-mac-safety.py; do
  out=$(TMPDIR="$W/open" timeout 300 python3 "$R/tests/mac/$c" 2>&1); rc=$?
  n=$(printf '%s\n' "$out" | grep -c '^FAIL')
  if [ $rc -ne 0 ] && [ "$n" = 1 ] && printf '%s\n' "$out" | grep -q "^FAIL  the folder $W/open "; then
    pass "$c under a group-writable TMPDIR: one line names $W/open"
  else
    fail "$c under a group-writable TMPDIR: rc $rc, $n FAIL lines, first: $(printf '%s\n' "$out" | grep -m1 '^FAIL' | cut -c1-160)"
  fi
done
out=$(TMPDIR="$W/safe" timeout 300 python3 "$R/tests/mac/check-mac.py" 2>&1); rc=$?
[ $rc -eq 0 ] && pass "control: check-mac.py under a TMPDIR at mode 755: $(printf '%s\n' "$out" | tail -1)" \
  || fail "control: check-mac.py under a mode-755 TMPDIR failed: $(printf '%s\n' "$out" | tail -1)"
echo "$ok ok, $bad FAIL"
[ $bad = 0 ]
