#!/bin/bash
# Row 13's newest part on a REAL Mac (25758ff): the go-back says where it was not what its preview said, and
# nothing more when they agree. A sibling of real-dryrun.sh. Run after the .pkg is installed, as the runner (an admin
# with sudo, the person here). Makes files in $HOME/sk-promise, takes a bookmark, wrecks them, then four rounds:
#   A1 (command line, differ): sudo sk back mN --dry-run (it prints its promise); then inplace.txt (in the preview) is
#      written again in place and keepA.txt (not touched before, so NOT in the preview) is edited; then
#      sudo sk back mN --as-tried <promise>: its NOT AS PREVIEWED lines are read
#   A2 (command line, agree): a second wreck, the dry run, at once sudo sk back mN --as-tried <promise>
#   W1 (the window as the person, differ): a third wreck; POST api/preview {t: the bookmark's time} to the running
#      window; then over.txt (in the preview) written again in place and keepB.txt (not in it) edited; POST api/back
#      {t: the same} (the window carries its preview's promise): its `differs` lines are read
#   W2 (the window, agree): a fourth wreck, the window's preview, at once its go-back
# After each go-back every project file's SHA-256 is taken. promise-judge.py judges from the files alone: the words
# name exactly the places changed after the preview (and nothing else in the project), and every project file holds
# its SHA-256 at the bookmark (the preview's, where it named one). Results in $OUT (outside /Users): promise.txt and
# promise-*. Exit 1 on any FAIL.
# Run 24 (row m6) adds, in the same rounds: the inode and link count of over.txt and of its kept link in the store
# after A1 put it back from that link, the kept link's SHA-256 after A2's edit in place, and over.txt's after A2's go-back
# (promise-m6.txt); the NAME.sk-tmp-* names in the project after every round and every "File exists" (ecb4791); and, when
# the service is still in its first look as the script starts, what `sudo sk back 10m --dry-run` says then (d1aad93).
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
P=$HOME/sk-promise
mkdir -p "$OUT"; R="$OUT/promise.txt"; : > "$R"
log() { echo "----- $(date -u +%H:%M:%S) $*" | tee -a "$R"; }
lim() {  # seconds, command...: run it, end it after the seconds (TERM, then KILL); its exit code, 137 if ended
  local s=$1; shift; "$@" & local p=$!
  ( sleep "$s"; kill -TERM $p 2>/dev/null; sleep 3; kill -KILL $p 2>/dev/null ) >/dev/null 2>&1 & local k=$!
  wait $p; local rc=$?
  kill $k 2>/dev/null; wait $k 2>/dev/null
  return $rc
}
hashes() { find "$P" -type f ! -name '.DS_Store' -print0 | sort -z | xargs -0 shasum -a 256 > "$OUT/promise-h-$1.txt"; }
rnd() { head -c $((3000 + RANDOM % 5000)) /dev/urandom | base64 > "$1"; }
tok() { sed -n 's/.*--as-tried \([^ ]*\)$/\1/p' "$1" | tail -1; }
rm -rf "$P"; mkdir -p "$P/sub"
M6="$OUT/promise-m6.txt"; : > "$M6"
m6() { echo "$*" | tee -a "$M6" >> "$R"; }
# d1aad93 on a real Mac: in the service's first look, root's sk says so and tries nothing (only a dry run is asked here)
if sudo test -f /var/db/scriptkitty/status.json; then m6 "firstlook=over-before-the-probe"; else
  lim 60 sudo sk back 10m --dry-run > "$OUT/promise-firstlook.txt" 2>&1; echo $? > "$OUT/promise-firstlook.rc"
  sudo test -f /var/db/scriptkitty/status.json && m6 "firstlook=probed status.json-there-after" || m6 "firstlook=probed status.json-not-there-after"
  { echo "== sudo sk back 10m --dry-run in the first look (rc $(cat "$OUT/promise-firstlook.rc"))"; cat "$OUT/promise-firstlook.txt"; } >> "$R"
fi
STORE=/System/Volumes/Data/.scriptkitty/links
ino() { stat -f '%i %l' "$1" 2>/dev/null || echo "none none"; }
klink() { sudo sh -c 'ls -d "$0"/*-"$1" 2>/dev/null | head -1' "$STORE" "$1"; }
temps() { echo "temps-$1=$(find "$P" -name '*.sk-tmp-*' 2>/dev/null | sed "s#^$P/##" | tr '\n' ',' )"; }

until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 300 ]; do sleep 3; done
if sudo test -f /var/db/scriptkitty/status.json; then log "the service's first look is done ($SECONDS s)"; else
  # run 22: the first look of a home with the CI tool caches in it had not ended after 300 s, and every round then
  # measured that, not the preview (the workflow now takes the caches out first). Say what root's sk and the window say
  # in the first look, and stop.
  log "no status.json after 300 s: the service's first look is not done; the rounds are not run"
  { echo "== sudo sk back m0 --dry-run during the first look"; lim 60 sudo sk back m0 --dry-run 2>&1; echo "(rc $?)"; } | tee -a "$R"
  exit 1
fi
U=""; for i in $(seq 1 30); do U=$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import server; print(open(server.url_file()).read().strip())' "$LIB/ui" 2>/dev/null) && [ -n "$U" ] && break; sleep 2; done
log "the window's address (written by the running cat for $(id -un)): ${U:-NONE}"

# ---- the project, the bookmark
for n in del over inplace keepA keepB same; do rnd "$P/$n.txt"; done
head -c 200000 /dev/urandom > "$P/sub/deep.bin"
sleep 8
hashes before
MARKOUT=$(lim 120 sudo sk mark 2>&1); MARK=$(awk '{print $1; exit}' <<<"$MARKOUT"); NM=${MARK#m}
MT=$(lim 60 sudo "$PY" "$HERE/diary.py" show "$NM" | "$PY" -c 'import json,sys; print(repr((json.loads(sys.stdin.read() or "null") or {}).get("t") or ""))')
log "sudo sk mark: $MARKOUT; bookmark $MARK at t=$MT"
echo "{\"mark\": \"$MARK\", \"t\": \"$MT\", \"root\": \"$P\"}" > "$OUT/promise-mark.json"
sleep 2

dry() {  # round: sudo sk back MARK --dry-run, words to promise-ROUND-dry.txt
  hashes "$1-wrecked"
  lim 120 sudo sk back "$MARK" --dry-run > "$OUT/promise-$1-dry.txt" 2>&1; echo $? > "$OUT/promise-$1-dry.rc"
  { echo "== $1: sudo sk back $MARK --dry-run (rc $(cat "$OUT/promise-$1-dry.rc"))"; cat "$OUT/promise-$1-dry.txt"; } >> "$R"
  hashes "$1-preview"
}
press() {  # round: sudo sk back MARK --as-tried <its promise>
  local T; T=$(tok "$OUT/promise-$1-dry.txt")
  log "$1: the promise is ${#T} characters"
  lim 180 sudo sk back "$MARK" --as-tried "$T" > "$OUT/promise-$1-back.txt" 2>&1; echo $? > "$OUT/promise-$1-back.rc"
  { echo "== $1: sudo sk back $MARK --as-tried <the promise> (rc $(cat "$OUT/promise-$1-back.rc"))"; cat "$OUT/promise-$1-back.txt"; } >> "$R"
  hashes "$1-back"
}
wprev() {
  hashes "$1-wrecked"
  lim 150 "$PY" "$HERE/window-preview.py" "$MT" > "$OUT/promise-$1-preview.json" 2>"$OUT/promise-$1-preview.err"
  { echo "== $1: the window's preview, as $(id -un): api/preview t=$MT"; cat "$OUT/promise-$1-preview.json" "$OUT/promise-$1-preview.err"; } >> "$R"
  hashes "$1-preview"
}
wback() {
  lim 180 "$PY" "$HERE/window-back.py" "$MT" > "$OUT/promise-$1-back.json" 2>"$OUT/promise-$1-back.err"
  { echo "== $1: the window's go-back, as $(id -un): api/back t=$MT"; cat "$OUT/promise-$1-back.json" "$OUT/promise-$1-back.err"; } >> "$R"
  hashes "$1-back"
}

# ---- A1: the command line; a previewed place and a place not in the preview change between preview and go-back
read OI0 ON0 <<<"$(ino "$P/over.txt")"; m6 "over-at-bookmark ino=$OI0 links=$ON0 sha=$(shasum -a 256 "$P/over.txt" | cut -c1-64)"
rm -f "$P/del.txt"
echo "written over by a rename" > "$P/over.tmp" && mv "$P/over.tmp" "$P/over.txt"
printf 'EDITED IN PLACE' 1<> "$P/inplace.txt"
rm -rf "$P/sub"
echo "made after the bookmark" > "$P/new.txt"
sleep 6
dry a1
sleep 1.5
printf 'WRITTEN AFTER THE PREVIEW' 1<> "$P/inplace.txt"; log "a1: inplace.txt written in place after the preview"
printf 'keepA EDITED AFTER THE PREVIEW' 1<> "$P/keepA.txt"; log "a1: keepA.txt edited after the preview"
sleep 8
press a1
KL=$(klink "$OI0")
read OI1 ON1 <<<"$(ino "$P/over.txt")"; read KI1 KN1 <<<"$(sudo stat -f '%i %l' "$KL" 2>/dev/null || echo none none)"
m6 "after-a1 over ino=$OI1 links=$ON1 sha=$(shasum -a 256 "$P/over.txt" | cut -c1-64) keptlink=${KL:-NONE} ino=$KI1 links=$KN1 sha=$(sudo shasum -a 256 "$KL" 2>/dev/null | cut -c1-64)"
m6 "$(temps a1)"

# ---- A2: the command line; nothing between the preview and the go-back
sleep 2
rm -f "$P/del.txt"; printf 'EDIT 2' 1<> "$P/over.txt"
read OI2 ON2 <<<"$(ino "$P/over.txt")"
m6 "after-a2-edit over ino=$OI2 links=$ON2 sha=$(shasum -a 256 "$P/over.txt" | cut -c1-64) keptlink sha=$(sudo shasum -a 256 "$KL" 2>/dev/null | cut -c1-64)"
sleep 6
dry a2
press a2
read OI3 ON3 <<<"$(ino "$P/over.txt")"
m6 "after-a2-back over ino=$OI3 links=$ON3 sha=$(shasum -a 256 "$P/over.txt" | cut -c1-64) keptlink sha=$(sudo shasum -a 256 "$KL" 2>/dev/null | cut -c1-64)"
m6 "$(temps a2)"

# ---- W1: the window as the person; a previewed place and one not in the preview change in between
sleep 2
rm -f "$P/del.txt"; printf 'EDIT W1' 1<> "$P/over.txt"
sleep 6
wprev w1
sleep 1.5
printf 'WRITTEN AFTER THE WINDOW PREVIEW' 1<> "$P/over.txt"; log "w1: over.txt written in place after the window's preview"
printf 'keepB EDITED AFTER THE WINDOW PREVIEW' 1<> "$P/keepB.txt"; log "w1: keepB.txt edited after the window's preview"
sleep 8
wback w1
m6 "$(temps w1)"

# ---- W2: the window; nothing between its preview and its go-back
sleep 2
rm -f "$P/del.txt"; printf 'EDIT W2' 1<> "$P/inplace.txt"
sleep 6
wprev w2
wback w2
m6 "$(temps w2)"

echo "== the judge: promise-judge.py" >> "$R"
"$PY" "$HERE/promise-judge.py" "$OUT" | tee -a "$R"
exit "${PIPESTATUS[0]}"
