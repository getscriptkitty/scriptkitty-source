#!/bin/bash
# Every check that runs on the Pi (fakes, no VM): one line each, exit 1 if any reports a FAIL.
# Usage: bash tests/pi-suites.sh [REPO]   (REPO defaults to the folder this script sits in, one up)
# Scratch: unless SK_SCRATCH is set, a run makes its own folder under ${SK_SUITE_TMP:-${TMPDIR:-/tmp}} (TMPDIR for the
# run), gives each check its own folder inside it as SK_SCRATCH, and removes it all on exit. SK_KEEP_SCRATCH=1 keeps
# it and names it. So two runs at once never share case folders, and none are left behind. The default base is
# TMPDIR or /tmp, not ~/.cache: a home folder may be group-writable, and the Mac checks rightly refuse scratch under
# such a folder (tests/mac/scratch_ok.py), so every mac row would stop there.
# The run folder is mode 755 (mktemp makes 700, which shuts out checks that act as another user) and each check's
# folder is a short c<N>, so socket paths made under it stay well under the 108-byte limit.
R=${1:-$(cd "$(dirname "$0")/.." && pwd)}
OWN=
if [ -z "${SK_SCRATCH:-}" ]; then
    base=${SK_SUITE_TMP:-${TMPDIR:-/tmp}}
    mkdir -p "$base" && OWN=$(mktemp -d "$base/sk.XXXXXX") && chmod 755 "$OWN" || { echo "FAIL  scratch: no folder could be made under $base"; exit 1; }
    export TMPDIR="$OWN"
fi
W=$(mktemp -d)
cleanup() {
    if [ -n "$OWN" ] && [ "${SK_KEEP_SCRATCH:-}" = 1 ]; then echo "kept  scratch: $OWN" >&2; return; fi
    rm -rf "$W"
    [ -n "$OWN" ] && rm -rf "$OWN"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
bad=0
n=0
run() {  # name, command...
    local name=$1; shift
    local scr=${SK_SCRATCH:-}
    n=$((n+1))
    if [ -n "$OWN" ]; then scr="$OWN/c$n"; mkdir -m 755 "$scr"; fi
    local out; out=$(SK_SCRATCH="$scr" timeout 600 "$@" 2>&1); local rc=$?
    local last; last=$(printf '%s\n' "$out" | grep -v '^\s*$' | tail -1)
    if [ $rc -ne 0 ] || printf '%s\n' "$out" | grep -q '^FAIL'; then bad=1; echo "FAIL  $name: $last (rc $rc)"; else echo "ok    $name: $last"; fi
}
run win        python3 "$R/tests/win/check-win.py"
run win-ui     python3 "$R/tests/win/check-win-ui.py"
run win-exam2  python3 "$R/tests/win/check-win-exam2.py"
run win-cloud-ui python3 "$R/tests/win/check-win-cloud-ui.py"
run win-cloud-split python3 "$R/tests/win/check-win-cloud-split.py"
run win-room-cloud python3 "$R/tests/win/check-win-room-cloud.py"
run win-view-locked python3 "$R/tests/win/check-win-view-locked.py"
run win-mark-busy python3 "$R/tests/win/check-win-mark-busy.py"
run win-back-reply python3 "$R/tests/win/check-win-back-reply.py"
run win-real-diary python3 "$R/tests/win/check-win-real-diary.py"
run win-full-notice python3 "$R/tests/win/check-win-full-notice.py"
run win-who-cleared python3 "$R/tests/win/check-win-who-cleared.py"
run mac        python3 "$R/tests/mac/check-mac.py"
run mac-ui     python3 "$R/tests/mac/check-mac-ui.py"
run mac-room-cloud python3 "$R/tests/mac/check-mac-room-cloud.py"
run mac-notebook-cloud python3 "$R/tests/mac/check-mac-notebook-cloud.py"
run mac-library-apart python3 "$R/tests/mac/check-mac-library-apart.py"
run mac-inplace-copies python3 "$R/tests/mac/check-mac-inplace-copies.py"
run mac-pages python3 "$R/tests/mac/check-mac-pages.py"
run mac-launcher bash "$R/tests/mac/check-mac-launcher.sh"
run mac-wayin python3 "$R/tests/mac/check-mac-wayin.py"
run cloud      python3 "$R/tests/cloud/check-cloud.py" "$W"
run installers bash "$R/tests/install/check-installers.sh"
run hook       python3 "$R/tests/agent/check-hook.py"
run agent-mark python3 "$R/tests/agent/check-agent-mark.py"
run words      python3 "$R/tests/words/check-no-watch.py" "$R"
run room-fit    python3 "$R/tests/words/check-room-fit.py" "$R"
run offline    python3 "$R/ui/check_offline.py"
run site-install python3 "$R/tests/site/check-install-page.py"
run site-fence python3 "$R/site/check.py"
run room-smoke python3 "$R/ui/dev/room_smoke.py"
run suite-scratch python3 "$R/tests/suite/check-suite-scratch.py" "$R"
for extra in "$R"/tests/*/check-*-extra.sh; do [ -e "$extra" ] && run "$(basename "$extra")" bash "$extra"; done
exit $bad
