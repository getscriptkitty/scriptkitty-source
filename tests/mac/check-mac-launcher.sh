#!/usr/bin/env bash
# Pi check of ScriptKitty's Mac launcher (packaging/mac-launcher/launcher.c, row x13), built here with gcc against a
# test folder (-DSK_LIB) holding a stand-in python3 that writes down how it was started. Fake root and a fake launchd
# come from a user namespace and a pid namespace (unshare -rpf: the shell there is pid 1 and uid 0).
# Real: the launcher's own code: who it refuses, the exact command and environment it starts, the stop signal passed on,
#       the exit code handed back. The committed Mac binary: a universal Mach-O (arm64 and x86_64) whose SHA256 is the one
#       install-mac.sh pins.
# NOT shown here: macOS, launchd, TCC, the hardened runtime (tests/mac/real/real-x13.sh on GitHub's Mac does those).
set -u
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
fin() { echo "$ok ok, $bad FAIL"; [ $bad = 0 ]; exit; }
command -v gcc >/dev/null && command -v unshare >/dev/null || { fail "needs gcc and unshare"; fin; }
unshare -rpf true 2>/dev/null || { fail "this kernel gives no user and pid namespace to a user (unshare -rpf)"; fin; }

SRC=${SK_LAUNCHER_SRC:-$R/packaging/mac-launcher/launcher.c}
L="$W/lib"; mkdir -p "$L/python/bin"
# (the launcher passes it no environment, so where to write is written into it)
cat > "$L/python/bin/python3" <<PY
#!/bin/sh
# the stand-in: writes its arguments and its environment, then waits for a stop signal or ends with the code in $W/rc
SKT=$W
PY
cat >> "$L/python/bin/python3" <<'PY'
{ printf 'arg %s\n' "$@"; env | LC_ALL=C sort | sed 's/^/env /'; } > "$SKT/started"
trap 'echo TERM >> "$SKT/started"; exit 7' TERM
[ -f "$SKT/wait" ] && { while :; do sleep 0.1; done; }
exit "$(cat "$SKT/rc" 2>/dev/null || echo 0)"
PY
chmod 755 "$L/python/bin/python3"
gcc -Wall -Wextra -Werror -DSK_LIB="\"$L\"" -o "$W/launcher" "$SRC" 2>"$W/cc.err" || { fail "gcc: $(head -3 "$W/cc.err")"; fin; }
pass "launcher.c builds with -Wall -Wextra -Werror"

# 1. run by a person: refused, nothing started
rm -f "$W/started"; "$W/launcher" 2>"$W/err1"; rc=$?
[ $rc = 64 ] && [ ! -e "$W/started" ] && grep -q 'only starts' "$W/err1" && pass "CONTROL run by a person (not root): refused with 64, the service is not started" || fail "as a person: rc=$rc $(cat "$W/err1")"
# 2. root, but not started by launchd (its parent is not pid 1): refused
rm -f "$W/started"; unshare -r "$W/launcher" 2>"$W/err2"; rc=$?
[ $rc = 64 ] && [ ! -e "$W/started" ] && pass "CONTROL root but its parent is not pid 1: refused with 64" || fail "root, not launchd: rc=$rc $(cat "$W/err2")"
# 3. root from pid 1, with a hostile environment: the fixed command, the fixed environment
rm -f "$W/started"
env DYLD_INSERT_LIBRARIES=/tmp/x.dylib PYTHONPATH=/tmp/evil PYTHONSTARTUP=/tmp/evil.py PATH=/tmp/evil:/usr/bin:/bin \
  unshare -rpf sh -c "'$W/launcher' extra args; echo rc=\$? > '$W/rc3'"
want="arg -E
arg -s
arg -u
arg $L/mac.py
arg serve"
got=$(grep '^arg ' "$W/started" 2>/dev/null)
[ "$got" = "$want" ] && pass "from launchd as root: starts exactly python3 -E -s -u mac.py serve (its own arguments ignored)" || fail "command: $(tr '\n' ' ' < "$W/started" 2>/dev/null)"
envs=$(grep '^env ' "$W/started" 2>/dev/null | grep -v -E '^env (PWD|SHLVL|_)=' | tr '\n' ' ')
[ "$envs" = "env LANG=en_US.UTF-8 env PATH=/usr/bin:/bin:/usr/sbin:/sbin " ] && pass "the environment is only PATH and LANG: DYLD_*, PYTHON* and a changed PATH do not reach it" || fail "environment (names only): $(grep '^env ' "$W/started" 2>/dev/null | sed 's/=.*//; s/^env //' | tr '\n' ' ')"
[ "$(cat "$W/rc3" 2>/dev/null)" = "rc=0" ] && pass "the service's exit code 0 is the launcher's" || fail "rc: $(cat "$W/rc3" 2>/dev/null)"
# 4. exit code passed back
rm -f "$W/started"; echo 5 > "$W/rc"; unshare -rpf sh -c "'$W/launcher'; echo rc=\$? > '$W/rc4'"
rm -f "$W/rc"
[ "$(cat "$W/rc4" 2>/dev/null)" = "rc=5" ] && pass "the service's exit code 5 is the launcher's (launchd sees it end)" || fail "rc: $(cat "$W/rc4" 2>/dev/null)"
# 5. launchd's stop signal reaches the service
rm -f "$W/started"; touch "$W/wait"
unshare -rpf sh -c "'$W/launcher' & p=\$!; for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do [ -s '$W/started' ] && break; sleep 0.1; done; kill -TERM \$p; wait \$p; echo rc=\$? > '$W/rc5'"
rm -f "$W/wait"
grep -q '^TERM' "$W/started" 2>/dev/null && [ "$(cat "$W/rc5" 2>/dev/null)" = "rc=7" ] && pass "SIGTERM to the launcher reaches the service, and its exit code (7) comes back" || fail "TERM: $(tail -2 "$W/started" 2>/dev/null) $(cat "$W/rc5" 2>/dev/null)"

# 6. the committed Mac binary: universal Mach-O, pinned in install-mac.sh
B="$R/packaging/mac-launcher/ScriptKitty"
PIN=$(sed -n "s/^LAUNCHSHA=\([0-9a-f]\{64\}\).*/\1/p" "$R/packaging/install-mac.sh" | head -1)
if [ -f "$B" ]; then
  python3 -I - "$B" <<'PYX' && pass "packaging/mac-launcher/ScriptKitty is a universal Mach-O with arm64 and x86_64" || fail "the committed launcher is not a universal Mach-O with both processors"
import struct, sys
b = open(sys.argv[1], "rb").read()
magic, n = struct.unpack(">II", b[:8])
assert magic == 0xCAFEBABE, hex(magic)
cpus = {struct.unpack(">I", b[8 + 20 * i: 12 + 20 * i])[0] for i in range(n)}
assert cpus == {0x0100000C, 0x01000007}, cpus     # CPU_TYPE_ARM64, CPU_TYPE_X86_64
PYX
  [ -n "$PIN" ] && [ "$(sha256sum "$B" | cut -d' ' -f1)" = "$PIN" ] && pass "its SHA256 is the one install-mac.sh pins (LAUNCHSHA)" || fail "its SHA256 is not install-mac.sh's LAUNCHSHA ($PIN)"
  grep -a -q 'com.scriptkitty.launcher' "$B" && grep -a -q '<string>ScriptKitty</string>' "$B" && pass "it carries its Info.plist: com.scriptkitty.launcher, named ScriptKitty" || fail "no Info.plist inside"
else
  fail "packaging/mac-launcher/ScriptKitty is not committed"
fi
fin
