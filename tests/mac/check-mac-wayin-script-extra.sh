#!/usr/bin/env bash
# Row m4: a dry run of tests/mac/real/real-wayin.sh on the Pi, so the script that will spend Mac minutes has no shell bug in it.
# REAL: the script itself under bash, packaging/bundle.sh's install-mac.sh served by a real HTTP server on 127.0.0.1 and fetched by
#       a real curl, the one-liner taken from site/install.html and run through a real pipe into bash, install-mac.sh's own
#       work into a DESTDIR folder, the SHA-256 compares, the scan for marks.
# STAND-INS (every Mac command): sudo, launchctl, spctl, xattr (marks kept in a list file), codesign, ps, pgrep, sk, shasum
#       (for the Python tarball), the diary, screencapture, open. They answer as a Mac was seen to (tests/mac/real-runs/).
# NOT shown: anything macOS does: Gatekeeper, launchd, quarantine, the real signature. That is the Mac run.
# CONTROLS: (1) the same script run with an installer that leaves a mark on a file FAILs the "no mark" check; (2) with a spctl
#       that accepts the quarantined .pkg it FAILs the control line; (3) with an undo that puts back other bytes it FAILs.
set -u
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
W=$(mktemp -d); trap 'if [ -n "${KEEP:-}" ]; then echo "kept $W"; else rm -rf "$W"; fi' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
fin() { echo "$ok ok, $bad FAIL"; [ $bad = 0 ]; exit; }
command -v python3 >/dev/null && command -v curl >/dev/null || { fail "needs python3 and curl"; fin; }

bash "$R/packaging/bundle.sh" --url http://127.0.0.1:8765 --out "$W/dist" >/dev/null 2>&1 || { fail "bundle.sh failed"; fin; }
head -c 20000 /dev/urandom > "$W/dist/ScriptKitty-9.9.9.pkg"
mkdir -p "$W/fakepy/python/bin" "$W/home" "$W/kept" "$W/tmp"
printf '#!/bin/sh\necho 3\n' > "$W/fakepy/python/bin/python3"; chmod 755 "$W/fakepy/python/bin/python3"
tar -C "$W/fakepy" -czf "$W/fake.tgz" python
PIN=9c985cbf327425873469896ce748c7134b6deca8edb81e93c589ad2fc5aff445
REALCURL=$(command -v curl); REALPY=$(command -v python3)
S="$W/stubs"; mkdir -p "$S"
mk() { printf '#!/bin/bash\n%s\n' "$2" > "$S/$1"; chmod 755 "$S/$1"; }
mk uname 'case "$1" in -s) echo Darwin;; -m) echo arm64;; *) /usr/bin/uname "$@";; esac'
mk sw_vers 'if [ "${1:-}" = -productVersion ]; then echo 15.8.2; else printf "ProductName: macOS\nProductVersion: 15.8.2\n"; fi'
mk id 'case "$1" in -u) echo 0;; -un) echo runner;; *) echo 0;; esac'
mk stat 'echo dev'
mk sysctl 'echo 1'
mk chown ':'
mk sleep ':'
mk open ':'
mk screencapture ':'
mk killall ':'
mk pkill ':'
mk pgrep 'exit 1'
mk codesign 'echo "Identifier=com.scriptkitty.launcher"; echo "Signature=adhoc"'
mk launchctl 'case "$1" in print) [ -e '"$W"'/root/Library/LaunchDaemons/com.scriptkitty.mac.plist ] && echo "state = running" || exit 113;; esac; exit 0'
mk ps 'printf "  100     1 root /Library/Application Support/ScriptKitty/ScriptKitty\n  101   100 root /Library/Application Support/ScriptKitty/python/bin/python3 -E -s -u mac.py serve\n"'
mk shasum "f=\$3; case \"\$f\" in *.tar.gz) echo \"$PIN  \$f\";; *) sha256sum \"\$f\";; esac"
# curl: the local address goes to the real curl; anything else (the Python download) is the stand-in tarball
mk curl "case \"\$*\" in *127.0.0.1*) exec $REALCURL \"\$@\";; esac; o=''; while [ \$# -gt 0 ]; do [ \"\$1\" = -o ] && o=\$2; shift; done; cp $W/fake.tgz \"\$o\""
# xattr: the marks are a list of paths in $W/marks (a Mac keeps them on the files)
cat > "$S/xattr" <<EOF
#!/bin/bash
M=$W/marks; touch "\$M"
case "\$1" in
  -w) printf '%s\n' "\$4" >> "\$M" ;;
  -dr) shift 2; for p in "\$@"; do grep -vF -- "\$p" "\$M" > "\$M.n"; mv "\$M.n" "\$M"; done ;;
  -rl|-l) shift; for p in "\$@"; do [ -e "\$p" ] || { echo "xattr: \$p: No such file" >&2; continue; }; grep -F -- "\$p" "\$M" | while read -r f; do echo "\$f: com.apple.quarantine: 0081;5ff;Safari;"; done; done ;;
esac
exit 0
EOF
chmod 755 "$S/xattr"
# spctl: on; a .pkg is rejected (an explicit assessment looks at the signature). SK_SPCTL_ACCEPT=1 is the broken control.
mk spctl 'case "$1" in --status) echo "assessments enabled";; *) f=${@: -1}; if [ -n "${SK_SPCTL_ACCEPT:-}" ]; then echo "$f: accepted"; exit 0; fi; echo "$f: rejected"; echo "source=no usable signature"; exit 3;; esac'
# the diary and sk: a deleted file's content is kept by the rm stand-in and put back by sk undo
mk rm 'for a in "$@"; do case "$a" in */sk-wayin/*) [ -f "$a" ] && cp "$a" '"$W"'/kept/last;; esac; done; exec /bin/rm "$@"'
cat > "$S/sk" <<EOF
#!/bin/bash
case "\$1" in
  status) echo "ScriptKitty is on. 25000 files covered."; exit 0 ;;
  undo) f=\$(ls -d $W/home/sk-wayin 2>/dev/null)/f1.txt; [ "\${SK_UNDO_BROKEN:-}" = 1 ] && { echo broken > "\$f"; exit 0; }; cp $W/kept/last "\$f"; echo "put back: \$f"; exit 0 ;;
  uninstall) DESTDIR=$W/root /bin/bash $W/dist/install-mac.sh --uninstall; exit 0 ;;
esac
EOF
chmod 755 "$S/sk"
# the diary reader is run as "<python> .../diary.py ..." through sudo: answer it here
mk sudo 'case "${1:-}" in */python/bin/python3) case "${3:-}" in last) echo 5;; find) echo 6;; esac; exit 0;; esac; exec "$@"'
mkdir -p "$W/root/var/db/scriptkitty"; echo '{"files": 25000}' > "$W/root/var/db/scriptkitty/status.json"

run() {  # name, extra env...  : the script, on the stand-ins, into $W/root; output in $W/<name>.out
  local name=$1; shift
  rm -rf "$W/root/Library" "$W/root/usr" "$W/out-$name"; : > "$W/marks"
  env "$@" PATH="$S:$PATH" HOME="$W/home" OUT="$W/out-$name" DIST="$W/dist" PORT=8765 SK_DESTDIR="$W/root" SK_TMP="$W/tmp" DESTDIR="$W/root" SUDO_USER=dev \
    bash "$R/tests/mac/real/real-wayin.sh" > "$W/$name.out" 2>&1
  echo $? > "$W/$name.rc"
}

echo "# clean run"
run good X=1
rc=$(cat "$W/good.rc")
[ "$rc" = 0 ] && grep -q '^WAYIN PASS' "$W/good.out" && pass "the script passes on the stand-ins: $(grep -E '^[0-9]+ ok, [0-9]+ FAIL' "$W/good.out")" \
  || { fail "the script on the stand-ins: rc $rc"; grep -E '^FAIL|rror|not found' "$W/good.out" | head -8; }
n=$(grep -c '^ok ' "$W/good.out"); [ "$n" -ge 20 ] && pass "it ran $n counted checks" || fail "only $n counted checks ran"
grep -q "the page's line, address filled: curl -fsSL http://127.0.0.1:8765/install-mac.sh | sudo bash" "$W/good.out" \
  && pass "the line it ran is the one on the install page" || fail "the line is not the page's"
grep -q "CONTROL: the same scan finds the mark on a copy" "$W/good.out" && grep -q "CONTROL: the .pkg with the mark is rejected by spctl" "$W/good.out" \
  && pass "both of its controls ran and passed" || fail "a control line is missing"

echo "# controls"
# (1) an installer that leaves a mark: the stand-in xattr cannot remove it ("-dr" ignored), and a file is marked at install
cp "$S/xattr" "$W/xattr.good"
sed -i 's|^  -dr) .*|  -dr) : ;;|' "$S/xattr"
mk chown 'echo "'"$W"'/root/Library/Application Support/ScriptKitty/mac.py" >> '"$W"'/marks'
run marked X=1
cp "$W/xattr.good" "$S/xattr"; mk chown ':'
grep -q '^FAIL  no com.apple.quarantine on any installed file\|^FAIL  quarantine marks on installed files' "$W/marked.out" && [ "$(cat "$W/marked.rc")" = 1 ] \
  && pass "CONTROL: an installer that leaves a mark on a file makes the script FAIL the no-mark check" || fail "control 1: $(grep -E '^FAIL|^ok    no com' "$W/marked.out" | head -3)"
# (2) Gatekeeper that accepts the quarantined .pkg: the control line fails
run accept SK_SPCTL_ACCEPT=1
grep -q '^FAIL  CONTROL: spctl did not reject the quarantined .pkg' "$W/accept.out" && [ "$(cat "$W/accept.rc")" = 1 ] \
  && pass "CONTROL: a Gatekeeper that accepts the marked .pkg makes the script FAIL its control line" || fail "control 2: $(grep -E '^FAIL' "$W/accept.out" | head -3)"
# (3) an undo that does not restore the file: the SHA-256 check fails
run badundo SK_UNDO_BROKEN=1
grep -q '^FAIL  sk undo' "$W/badundo.out" && [ "$(cat "$W/badundo.rc")" = 1 ] \
  && pass "CONTROL: an undo that puts back different bytes makes the script FAIL the SHA-256 check" || fail "control 3: $(grep -E '^FAIL' "$W/badundo.out" | head -3)"
fin
