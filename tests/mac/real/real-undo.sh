#!/bin/bash
# ScriptKitty on a REAL Mac, after the .pkg is installed. Run as an ordinary admin user who has sudo (the CI runner).
# Wrecks a project in the user's home, puts it back two ways, and compares SHA-256 hashes. Every step prints
# "ok" or "FAIL"; the last line is "N ok, M FAIL" and the exit code is 1 on any FAIL. Results also land in $OUT.
OUT=${OUT:-/private/tmp/sk-out}                                # not under /Users: a go-back must not rewind our own results
P=$HOME/sk-proj
PY="/Library/Application Support/ScriptKitty/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
mkdir -p "$OUT"; rm -rf "$P"; mkdir -p "$P/src" "$P/docs"
ok=0; bad=0
pass() { echo "ok    $1" | tee -a "$OUT/results.txt"; ok=$((ok+1)); }
fail() { echo "FAIL  $1" | tee -a "$OUT/results.txt"; bad=$((bad+1)); }
hashes() { (cd "$P" && find . -type f ! -name '.DS_Store' -print0 | sort -z | xargs -0 shasum -a 256); }
newest() { D find "$1" "$P/$2" "${3:-0}" 20; }                   # the diary itself: sk list shows only its last 40 lines

# 0. the install itself
[ -x /usr/local/bin/sk ] && pass "sk command installed" || fail "no /usr/local/bin/sk"
sudo launchctl print system/com.scriptkitty.mac 2>/dev/null | grep -q 'state = running' \
  && pass "service running (launchd)" || fail "service not running: $(sudo launchctl print system/com.scriptkitty.mac 2>&1 | head -3)"
# the first look at every file under /Users: how long a person waits before ScriptKitty covers them
t0=$(date +%s)
until sudo test -f /var/db/scriptkitty/status.json || [ $(( $(date +%s) - t0 )) -gt 900 ]; do sleep 5; done
W=$(sudo "$PY" -c 'import json;print(json.load(open("/var/db/scriptkitty/status.json"))["files"])' 2>/dev/null)
[ -n "$W" ] && pass "first look done: $W files under /Users covered, $(( $(date +%s) - t0 )) s after the checks began" \
  || fail "first look not done after 900 s"
sudo sk status > "$OUT/status-before.txt" 2>&1 && pass "sk status answers" || fail "sk status: $(tail -2 "$OUT/status-before.txt")"
# exam 21 Nov, finding 2: on a Mac that refuses snapshots this is said before any edit needs one
if grep -q "snapshots listed: [0-9]*, taken by us: 0" "$OUT/status-before.txt"; then
  # since row m1 the copies cover edits inside files: status then counts them and does not say the edits cannot be undone
  C=$(sed -n 's/^files with a copy kept for an edit inside them: \([0-9]*\).*/\1/p' "$OUT/status-before.txt")
  if [ -n "$C" ] && [ "$C" -gt 0 ]; then
    grep -q "isn't letting me take snapshots" "$OUT/status-before.txt" && fail "sk status counts $C copies and still says edits inside files can't be undone" \
      || pass "no snapshot, and sk status says $C files have a copy kept for an edit inside them (and not that edits can't be undone)"
  else
    grep -q "isn't letting me take snapshots" "$OUT/status-before.txt" && pass "sk status says up front that this Mac takes no snapshots (and no copies are kept)" \
      || fail "no snapshot taken, no copies kept, and sk status does not say so"
  fi
fi

# 1. a project with known content
for i in 1 2 3 4 5 6 7 8; do head -c $((2000 + i * 977)) /dev/urandom | base64 > "$P/src/f$i.txt"; done
for i in 1 2 3; do printf 'notes %s\n%s\n' "$i" "$(date)" > "$P/docs/n$i.md"; done
sleep 8                                                        # the service sees and links the new files
hashes > "$OUT/hashes-before.txt"
MARKOUT=$(sudo sk mark 2>&1); MARK=$(awk '{print $1; exit}' <<<"$MARKOUT"); echo "mark: $MARKOUT" | tee -a "$OUT/results.txt"
[[ "$MARK" =~ ^m[0-9]+$ ]] && pass "bookmark taken ($MARK)" || fail "sk mark said: $MARKOUT"
grep -q 'not covered' <<<"$MARKOUT" && fail "the bookmark covers no in-place edit: $MARKOUT" \
  || pass "the bookmark covers in-place edits (an APFS snapshot, or row m1's copies): $MARKOUT"
sleep 2

# 2. the wreck: deletes, in-place overwrites, replaces, new files
rm -f "$P/src/f1.txt" "$P/src/f2.txt" "$P/docs/n1.md"
rm -rf "$P/docs"
printf 'gone' > "$P/src/f3.txt"                                # in place (same inode)
: > "$P/src/f4.txt"
echo new > "$P/src/f5.tmp" && mv "$P/src/f5.tmp" "$P/src/f5.txt"   # replaced by a new file
echo made-after > "$P/src/new.txt"
sleep 6
sudo sk list > "$OUT/list-after-wreck.txt" 2>&1
NM=${MARK#m}
[ -n "$(newest delete src/f1.txt "$NM")" ] && pass "the diary has the delete of f1.txt" || fail "no delete line for f1.txt"
[ -n "$(newest change src/f3.txt "$NM")" ] && pass "the diary has the in-place change of f3.txt" \
  || fail "no line for the in-place change of f3.txt"
screencapture -x "$OUT/shot-after-wreck.png" 2>/dev/null || true

# 3. go back to the bookmark (administrator's go-back)
sudo sk back "$MARK" > "$OUT/back.txt" 2>&1; rc=$?
cat "$OUT/back.txt"
[ $rc -eq 0 ] && pass "sk back $MARK exit 0" || fail "sk back $MARK exit $rc: $(tail -3 "$OUT/back.txt")"
hashes | grep -v '/new.txt$' > "$OUT/hashes-after.txt"
if diff -u "$OUT/hashes-before.txt" "$OUT/hashes-after.txt" > "$OUT/hashes-diff.txt"; then
  pass "all $(wc -l < "$OUT/hashes-before.txt") files back, every SHA-256 equal"
else
  fail "files differ after the go-back: $(grep -c '^[-+][^-+]' "$OUT/hashes-diff.txt") lines in hashes-diff.txt"
fi
[ -f "$P/src/new.txt" ] && pass "the file made after the bookmark was left as it is" || fail "new.txt was removed"
# exam 21 Nov, finding 7: run 9's go-back put back macOS's own ~/Library/Preferences file and tried two -shm files
# run 10: and macOS's Photos service writing inside ~/Pictures/Photos Library.photoslibrary
grep -q "^put back: $HOME/Library/\|^could not put back: $HOME/Library/\|^put back: .*\.photoslibrary/\|^could not put back: .*\.photoslibrary/" "$OUT/back.txt" \
  && fail "the go-back reached into macOS's own files: $(grep -m2 "$HOME/Library/\|\.photoslibrary/" "$OUT/back.txt" | tr '\n' ' ')" \
  || pass "the go-back left ~/Library and the Photos library alone ($(grep -o "[0-9]* of macOS's and apps' own files" "$OUT/back.txt" || echo "none changed"))"

# 4. one change undone by its number
sleep 3
H6=$(shasum -a 256 "$P/src/f6.txt" | cut -d' ' -f1)
N0=$(D last); rm -f "$P/src/f6.txt"
N=$(newest delete src/f6.txt "$N0")
if [ -n "$N" ]; then
  sudo sk undo "$N" > "$OUT/undo.txt" 2>&1; rc=$?
  [ $rc -eq 0 ] && [ "$(shasum -a 256 "$P/src/f6.txt" 2>/dev/null | cut -d' ' -f1)" = "$H6" ] \
    && pass "sk undo $N put f6.txt back, same SHA-256" || fail "sk undo $N exit $rc: $(tail -2 "$OUT/undo.txt")"
else
  fail "no diary line for the delete of f6.txt"
fi

# 5. the window, as the ordinary user (never sudo)
sk window > "$OUT/window.txt" 2>&1 && pass "sk window started" || fail "sk window: $(cat "$OUT/window.txt")"
sleep 30; screencapture -x "$OUT/shot-window.png" 2>/dev/null && pass "screenshot of the screen with the window" || fail "screencapture failed"
sudo sk status > "$OUT/status-after.txt" 2>&1
echo "$ok ok, $bad FAIL" | tee -a "$OUT/results.txt"
[ $bad -eq 0 ]
