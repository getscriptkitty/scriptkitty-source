#!/bin/bash
# Row m1 on a REAL Mac: edits made inside a file come back without an APFS snapshot, from the copy-on-write copy
# (APFS clone) ScriptKitty keeps of each covered file (skd/mac.py Engine.shelve). Run after the .pkg is installed, as
# an ordinary admin user with sudo (the CI runner). GitHub's Mac refuses every snapshot (runs 2-13), so whatever comes
# back here came from the copies. Every step prints "ok" or "FAIL"; measurements print "----- " lines. The last line
# is "N ok, M FAIL"; exit 1 on any FAIL. Results land in $OUT (/private/tmp/sk-out, outside /Users, so no go-back can
# rewind them): inplace.txt (everything), inplace-*.txt (each reply).
# Every command that could hang runs under lim (killed after a fixed time); the workflow step has its own limit too.
# A result counts only when it is matched to the thing under test: the SHA-256 of a file after the put-back against the
# SHA-256 of the same file taken before it was wrecked; "in place" is checked by the inode staying the same.
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
STORE=/System/Volumes/Data/.scriptkitty
P=$HOME/sk-inplace
mkdir -p "$OUT"; R="$OUT/inplace.txt"; : > "$R"
ok=0; bad=0
pass() { echo "ok    $1" | tee -a "$R"; ok=$((ok+1)); }
fail() { echo "FAIL  $1" | tee -a "$R"; bad=$((bad+1)); }
log() { echo "----- $*" | tee -a "$R"; }
lim() {  # seconds, command...: run it, end it after the seconds (TERM, then KILL); its exit code, 137 if ended
  local s=$1; shift; "$@" & local p=$!
  ( sleep "$s"; kill -TERM $p 2>/dev/null; sleep 3; kill -KILL $p 2>/dev/null ) >/dev/null 2>&1 & local k=$!
  wait $p; local rc=$?
  kill $k 2>/dev/null; wait $k 2>/dev/null
  return $rc
}
D() { lim 60 sudo "$PY" "$HERE/diary.py" "$@"; }
sha() { shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }
ino() { stat -f %i "$1" 2>/dev/null; }
freekb() { df -k /System/Volumes/Data | awk 'NR==2 {print $4}'; }
hashes() { (cd "$P" && find . -type f ! -name '.DS_Store' ! -name 'new.txt' -print0 | sort -z | xargs -0 shasum -a 256); }
kept() { D show "$1" | "$PY" -c 'import json,sys; r=json.loads(sys.stdin.read() or "null") or {}; k=r.get("kept") or {}; print(k.get("kind"), k.get("name") or k.get("snap") or "", ("copy=" + k["copy"]) if k.get("copy") else "", k.get("why") or "")'; }
rm -rf "$P"; mkdir -p "$P/src" "$P/docs"

# ------------------------------------------------------------------ 0. the service, the first look, what it says
until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 300 ]; do sleep 3; done
sudo test -f /var/db/scriptkitty/status.json && pass "setup: the service's first look is done" || fail "setup: no status.json after 300 s"
lim 60 sudo sk status > "$OUT/inplace-status.txt" 2>&1; cat "$OUT/inplace-status.txt" >> "$R"
C=$(sed -n 's/^files with a copy kept for an edit inside them: \([0-9]*\).*/\1/p' "$OUT/inplace-status.txt")
F=$(sed -n 's/^files protected: \([0-9]*\).*/\1/p' "$OUT/inplace-status.txt")
[ -n "$C" ] && [ "$C" -gt 0 ] && pass "sk status: $C of $F files have a copy kept for an edit inside them" \
  || fail "sk status names no copies: $(grep -i 'cop\|protected' "$OUT/inplace-status.txt" | tr '\n' ' ')"
if grep -q "snapshots listed: [0-9]*, taken by us: 0" "$OUT/inplace-status.txt"; then
  log "this Mac took no snapshot (as in runs 2-13): every put-back below is from the copies"
  ! grep -q "isn't letting me take snapshots" "$OUT/inplace-status.txt" \
    && pass "words: with copies kept, sk status does not say edits inside files can't be undone" \
    || fail "words: sk status says edits can't be undone while $C copies are kept"
fi
log "the store: $(sudo ls "$STORE/shelf" 2>/dev/null | wc -l | tr -d ' ') copies in shelf/, $(sudo ls "$STORE/links" 2>/dev/null | wc -l | tr -d ' ') links; df free $(( $(freekb) / 1024 )) MB"

# ------------------------------------------------------------------ 1. how long the first look takes with the copies
# (row m1's startup cost: a clone, two looks and a chown per file on top of the link; before the copies a restart's
# first look took 6-9 s here, run-12/13 x13-grant-*.txt, measured to status.json with 3 s steps)
N0=$(D last); t0=$(date +%s)
lim 30 sudo sk restart >> "$R" 2>&1
START=""
until [ -n "$START" ] || [ $(( $(date +%s) - t0 )) -gt 600 ]; do
  sleep 2
  START=$(lim 30 sudo "$PY" -c 'import json,sys
for l in open("/var/db/scriptkitty/diary.jsonl"):
    try: r = json.loads(l)
    except ValueError: continue
    if r.get("n", 0) > int(sys.argv[1]) and r.get("op") == "start": print(r["t"], r.get("files"), r.get("copies"), json.dumps(r.get("no_copies") or {}))' "$N0" | tail -1)
done
if [ -n "$START" ]; then
  read -r TS FILES COPIES NOC <<<"$START"
  log "first look after sudo sk restart: $FILES files, $COPIES copies made, done $(echo "$TS - $t0" | bc) s after the restart; no copies on: $NOC"
  [ "$COPIES" -gt 0 ] && pass "the first look after a restart made $COPIES copies of $FILES files" || fail "the first look made no copies ($NOC)"
else
  fail "no first look in the diary within 600 s of sudo sk restart"
fi
# the service answers events once its ticker writes status.json after the first look (and the first snapshot try)
TSI=${TS%.*}; TSI=${TSI:-$t0}
until [ "$(sudo stat -f %m /var/db/scriptkitty/status.json 2>/dev/null || echo 0)" -gt "$TSI" ] || [ $(( $(date +%s) - t0 )) -gt 660 ]; do sleep 2; done

# ------------------------------------------------------------------ 2. real-undo.sh's project, wrecked, sudo sk back mN
for i in 1 2 3 4 5 6 7 8; do head -c $((2000 + i * 977)) /dev/urandom | base64 > "$P/src/f$i.txt"; done
for i in 1 2 3; do printf 'notes %s\n%s\n' "$i" "$(date)" > "$P/docs/n$i.md"; done
sleep 8                                                        # the service sees the new files: a link and a copy each
hashes > "$OUT/inplace-hashes-before.txt"
I3=$(ino "$P/src/f3.txt"); I4=$(ino "$P/src/f4.txt")
MARKOUT=$(lim 120 sudo sk mark 2>&1); MARK=$(awk '{print $1; exit}' <<<"$MARKOUT"); log "sudo sk mark: $MARKOUT"
[[ "$MARK" =~ ^m[0-9]+$ ]] && pass "bookmark taken ($MARK)" || fail "sk mark said: $MARKOUT"
grep -q 'not covered' <<<"$MARKOUT" && fail "the bookmark says in-place edits are not covered: $MARKOUT" \
  || pass "the bookmark covers in-place edits (a snapshot or the copies): $MARKOUT"
sleep 2
rm -f "$P/src/f1.txt" "$P/src/f2.txt"; rm -rf "$P/docs"
printf 'gone' > "$P/src/f3.txt"                                # in place (same inode)
: > "$P/src/f4.txt"                                            # emptied in place
echo new > "$P/src/f5.tmp" && mv "$P/src/f5.tmp" "$P/src/f5.txt"
echo made-after > "$P/src/new.txt"
[ "$(ino "$P/src/f3.txt")" = "$I3" ] && [ "$(ino "$P/src/f4.txt")" = "$I4" ] && pass "f3 and f4 were edited in place (same inodes)" \
  || fail "f3/f4 changed inode: the check would not be about in-place edits"
NM=${MARK#m}
N3=$(D find change "$P/src/f3.txt" "$NM" 20); N4=$(D find change "$P/src/f4.txt" "$NM" 20)
log "f3 line $N3: kept $(kept "${N3:-0}")"; log "f4 line $N4: kept $(kept "${N4:-0}")"
[ -n "$N3" ] && kept "$N3" | grep -q '^copy \|copy=' && pass "f3's in-place line keeps a copy" || fail "f3's line: $(kept "${N3:-0}")"
[ -n "$N4" ] && kept "$N4" | grep -q '^copy \|copy=' && pass "f4's in-place line keeps a copy" || fail "f4's line: $(kept "${N4:-0}")"
N3K=$(kept "${N3:-0}" | awk '$1=="copy"{print $2}')
[ -n "$N3K" ] && log "f3's kept copy: $(sudo ls -l "$STORE/now/$N3K" 2>&1)" \
  && [ "$(sudo stat -f %Su "$STORE/now/$N3K")" = "$(id -un)" ] && pass "f3's kept copy is owned by $(id -un), the owner of f3" \
  || fail "f3's kept copy owner: $(sudo stat -f %Su "$STORE/now/$N3K" 2>&1)"
sleep 4
lim 180 sudo sk back "$MARK" > "$OUT/inplace-back.txt" 2>&1; rc=$?; cat "$OUT/inplace-back.txt" >> "$R"
[ $rc -eq 0 ] && pass "sudo sk back $MARK exit 0" || fail "sudo sk back $MARK exit $rc: $(tail -3 "$OUT/inplace-back.txt" | tr '\n' ' ')"
hashes > "$OUT/inplace-hashes-after.txt"
if diff -u "$OUT/inplace-hashes-before.txt" "$OUT/inplace-hashes-after.txt" > "$OUT/inplace-hashes-diff.txt"; then
  pass "after sudo sk back $MARK all $(wc -l < "$OUT/inplace-hashes-before.txt" | tr -d ' ') files have their SHA-256 from before the wreck, f3 and f4 included"
else
  fail "files differ after the go-back: $(grep '^[-+] *[0-9a-f]' "$OUT/inplace-hashes-diff.txt" | tr '\n' ' ')"
fi
grep -q "^put back: $P/src/f3.txt (from a kept copy)" "$OUT/inplace-back.txt" && pass "f3 came back from its kept copy" \
  || log "f3's put-back line: $(grep "f3.txt" "$OUT/inplace-back.txt")"
[ -f "$P/src/new.txt" ] && pass "the file made after the bookmark was left as it is" || fail "new.txt was removed"

# ------------------------------------------------------------------ 3. one in-place edit, sudo sk undo N, and take it back
sleep 4
H7=$(sha "$P/src/f7.txt"); I7=$(ino "$P/src/f7.txt"); N0=$(D last)
printf 'XXXX' 1<> "$P/src/f7.txt"                              # 4 bytes written over the start, no truncation
HE=$(sha "$P/src/f7.txt")
[ "$(ino "$P/src/f7.txt")" = "$I7" ] && [ "$HE" != "$H7" ] && pass "f7 written over in place (same inode, new SHA-256)" || fail "f7 not edited in place"
N7=$(D find change "$P/src/f7.txt" "$N0" 20); log "f7 line $N7: kept $(kept "${N7:-0}")"
if [ -n "$N7" ]; then
  lim 120 sudo sk undo "$N7" > "$OUT/inplace-undo.txt" 2>&1; rc=$?; cat "$OUT/inplace-undo.txt" >> "$R"
  [ $rc -eq 0 ] && [ "$(sha "$P/src/f7.txt")" = "$H7" ] && pass "sudo sk undo $N7 put f7 back, SHA-256 equal to before the edit" \
    || fail "sudo sk undo $N7 exit $rc, f7 $(sha "$P/src/f7.txt" | cut -c1-12) wanted $(cut -c1-12 <<<"$H7")"
  MK=$(grep -o 'sudo sk back m[0-9]*' "$OUT/inplace-undo.txt" | tail -1 | awk '{print $4}')
  sleep 4
  if [ -n "$MK" ]; then
    lim 120 sudo sk back "$MK" > "$OUT/inplace-takeback.txt" 2>&1; rc=$?; cat "$OUT/inplace-takeback.txt" >> "$R"
    [ $rc -eq 0 ] && [ "$(sha "$P/src/f7.txt")" = "$HE" ] && pass "sudo sk back $MK took the undo back: f7 has the edited SHA-256 again" \
      || fail "take-back $MK exit $rc, f7 $(sha "$P/src/f7.txt" | cut -c1-12) wanted $(cut -c1-12 <<<"$HE")"
  else fail "the undo named no bookmark to take it back"; fi
else fail "no diary line for the in-place edit of f7"; fi

# ------------------------------------------------------------------ 4. the person's own undo through the window's socket
sleep 2
echo "the person's own text" > "$P/own.txt"; sleep 8; HO=$(sha "$P/own.txt")
printf 'edited' 1<> "$P/own.txt"; sleep 6
lim 120 "$PY" "$HERE/sk-ask.py" --undo-path "$P/own.txt" > "$OUT/inplace-own.txt" 2>&1; cat "$OUT/inplace-own.txt" >> "$R"
[ "$(sha "$P/own.txt")" = "$HO" ] && pass "the person's own undo (no sudo, the socket) put their in-place edit back, same SHA-256" \
  || fail "the person's own undo: $(head -c 300 "$OUT/inplace-own.txt")"

# ------------------------------------------------------------------ 5. row 8's restore half, with no snapshot
sudo sh -c 'echo "root only" > /Users/Shared/sk-victim; chown root:wheel /Users/Shared/sk-victim; chmod 644 /Users/Shared/sk-victim'
echo "v0 original text" > "$P/a.txt"; H_A=$(sha "$P/a.txt"); INO=$(ino "$P/a.txt")
sleep 8; N0=$(D last)
printf 'v2 edited in place' 1<> "$P/a.txt"
[ "$(ino "$P/a.txt")" = "$INO" ] || log "row 8: the edit changed the inode"
NE=$(D find change "$P/a.txt" "$N0" 20); log "row 8 edit line $NE: kept $(kept "${NE:-0}")"
sleep 5
rm -f "$P/a.txt"; ln /Users/Shared/sk-victim "$P/a.txt" 2>>"$R" \
  && log "row 8: $(id -un) hard-linked root's /Users/Shared/sk-victim as a.txt (links: $(stat -f %l /Users/Shared/sk-victim))" \
  || fail "row 8: this Mac would not let $(id -un) hard-link a root-owned file"
sleep 6
VI=$(ino /Users/Shared/sk-victim); VL0=$(stat -f %l /Users/Shared/sk-victim)    # its names now: Shared, a.txt, the store's pointer
if [ -n "$NE" ]; then
  lim 120 sudo sk undo "$NE" > "$OUT/inplace-r8.txt" 2>&1; rc=$?; cat "$OUT/inplace-r8.txt" >> "$R"
  V=$(cat /Users/Shared/sk-victim); VL=$(stat -f %l /Users/Shared/sk-victim); AO=$(stat -f %Su "$P/a.txt" 2>/dev/null)
  [ "$V" = "root only" ] && pass "row 8: root's file reached through a hard link was not written into" \
    || fail "row 8: root's /Users/Shared/sk-victim now reads: $(head -c 60 /Users/Shared/sk-victim)"
  [ $rc -eq 0 ] && [ "$(sha "$P/a.txt")" = "$H_A" ] && [ "$(ino "$P/a.txt")" != "$VI" ] && [ "$VL" = $((VL0 - 1)) ] && [ "$AO" = "$(id -un)" ] \
    && pass "row 8 restore half: a.txt is back to its text before the edit (same SHA-256) as $AO's own file, no longer a name of root's file (links $VL0 -> $VL)" \
    || fail "row 8: undo $NE rc $rc, a.txt sha $(sha "$P/a.txt" | cut -c1-12) wanted $(cut -c1-12 <<<"$H_A"), owner $AO, a.txt inode $(ino "$P/a.txt") victim $VI, victim links $VL0 -> $VL"
else fail "row 8: no line for the in-place change of a.txt"; fi
sudo rm -f /Users/Shared/sk-victim

# ------------------------------------------------------------------ 6. room: a 300 MB file and its copy, then 1 MB edited inside
# measured with df on a disk other programs also write to, so the bounds are wide; the numbers are logged either way
sleep 2; F0=$(freekb)
lim 120 dd if=/dev/urandom of="$P/big.bin" bs=1048576 count=300 2>/dev/null
sleep 12; F1=$(freekb); BI=$(ino "$P/big.bin")
SH=$(sudo ls "$STORE/shelf" 2>/dev/null | grep -c -- "-$BI\$")
log "300 MB file written: df free went down by $(( (F0 - F1) / 1024 )) MB; copies of it in shelf/: $SH"
[ "$SH" = 1 ] && [ $(( (F0 - F1) / 1024 )) -lt 450 ] \
  && pass "the copy of a 300 MB file took no room of its own (df: $(( (F0 - F1) / 1024 )) MB for the file and its copy)" \
  || fail "room: copies of big.bin $SH, df down $(( (F0 - F1) / 1024 )) MB for a 300 MB file"
HB=$(sha "$P/big.bin"); N0=$(D last)
lim 60 dd if=/dev/urandom of="$P/big.bin" bs=1048576 count=1 seek=100 conv=notrunc 2>/dev/null
sleep 10; F2=$(freekb)
NB=$(D find change "$P/big.bin" "$N0" 20); log "1 MB written inside big.bin: df free went down by $(( (F1 - F2) / 1024 )) MB; line $NB kept $(kept "${NB:-0}")"
if [ -n "$NB" ]; then
  lim 180 sudo sk undo "$NB" > "$OUT/inplace-big.txt" 2>&1; rc=$?; cat "$OUT/inplace-big.txt" >> "$R"
  [ $rc -eq 0 ] && [ "$(sha "$P/big.bin")" = "$HB" ] && pass "1 MB edited inside a 300 MB file: sudo sk undo $NB put it back, same SHA-256" \
    || fail "big.bin undo $NB rc $rc"
else fail "no line for the edit inside big.bin"; fi
rm -f "$P/big.bin"

# ------------------------------------------------------------------ 7. a file over 1 GB (row m1's "files over 1 GB"
# lifted: a clone on the file's own APFS volume shares its blocks; a big file gets one while the free room holds it whole)
if [ "${SK_INPLACE_BIG:-1}" = 1 ]; then
  sleep 2; F0=$(freekb)
  lim 300 dd if=/dev/urandom of="$P/huge.bin" bs=1048576 count=1500 2>/dev/null
  SZ=$(stat -f %z "$P/huge.bin" 2>/dev/null); HI=$(ino "$P/huge.bin")
  SH=0; for _ in 1 2 3 4 5 6 7 8 9 10; do sleep 3; SH=$(sudo ls "$STORE/shelf" 2>/dev/null | grep -c -- "-$HI\$"); [ "$SH" = 1 ] && break; done
  F1=$(freekb)
  log "a ${SZ}-byte file written (inode $HI): df free went down by $(( (F0 - F1) / 1024 )) MB; copies of it in shelf/: $SH; df free $(( F1 / 1024 )) MB"
  { [ "${SZ:-0}" -gt 1000000000 ] && [ "$SH" = 1 ]; } && pass "a file over 1 GB ($SZ bytes) has a copy kept for an edit inside it (shelf/ holds one for its inode)" \
    || fail "no copy of the file over 1 GB: size $SZ, copies $SH"
  HH=$(sha "$P/huge.bin"); log "huge.bin SHA-256 before the edit: $HH"
  sleep 3
  MARKOUT=$(lim 120 sudo sk mark 2>&1); MK7=$(awk '{print $1; exit}' <<<"$MARKOUT"); log "sudo sk mark: $MARKOUT"
  sleep 2; N0=$(D last)
  lim 60 dd if=/dev/urandom of="$P/huge.bin" bs=1048576 count=1 seek=1200 conv=notrunc 2>/dev/null
  HE7=$(sha "$P/huge.bin")
  { [ "$(ino "$P/huge.bin")" = "$HI" ] && [ "$HE7" != "$HH" ] && [ "$(stat -f %z "$P/huge.bin")" = "$SZ" ]; } \
    && pass "1 MB written inside huge.bin at 1200 MB (same inode, same size, new SHA-256)" || fail "huge.bin not edited in place"
  NH=$(D find change "$P/huge.bin" "$N0" 30); log "huge.bin line $NH: kept $(kept "${NH:-0}")"
  [ -n "$NH" ] && kept "$NH" | grep -q '^copy ' && pass "the in-place line of the file over 1 GB keeps a copy" || fail "huge.bin's line: $(kept "${NH:-0}")"
  sleep 4
  if [[ "$MK7" =~ ^m[0-9]+$ ]]; then
    lim 300 sudo sk back "$MK7" > "$OUT/inplace-huge-back.txt" 2>&1; rc=$?; cat "$OUT/inplace-huge-back.txt" >> "$R"
    HA=$(sha "$P/huge.bin"); log "huge.bin SHA-256 after sudo sk back $MK7: $HA"
    [ $rc -eq 0 ] && [ "$HA" = "$HH" ] && pass "sudo sk back $MK7 put the 1.5 GB file back: SHA-256 equal to before the edit ($(cut -c1-12 <<<"$HH")...)" \
      || fail "sudo sk back $MK7 rc $rc: huge.bin $(cut -c1-12 <<<"$HA") wanted $(cut -c1-12 <<<"$HH")"
  else fail "no bookmark for the 1.5 GB file: $MARKOUT"; fi
  rm -f "$P/huge.bin"
fi

# ------------------------------------------------------------------ 8. two writes inside one change notice (FSEvents latency 0.2 s)
sleep 2
echo "two writes: the text before both $(date)" > "$P/two.txt"; sleep 8
H2=$(sha "$P/two.txt"); I2=$(ino "$P/two.txt"); N0=$(D last)
printf 'AAAA' 1<> "$P/two.txt"; printf 'BBBBBBBB' 1<> "$P/two.txt"          # two writes in place, microseconds apart
HB2=$(sha "$P/two.txt")
D find change "$P/two.txt" "$N0" 20 >/dev/null; sleep 4
LINES=$(D all change "$P/two.txt" "$N0"); NL=$(wc -w <<<"$LINES" | tr -d ' '); FIRST=$(awk '{print $1}' <<<"$LINES")
log "two writes in place (inode kept: $( [ "$(ino "$P/two.txt")" = "$I2" ] && echo yes || echo no )): change lines '$LINES' ($NL); first kept $(kept "${FIRST:-0}")"
if [ "$NL" = 1 ]; then
  pass "the two writes came as one change notice: one line"
  lim 120 sudo sk undo "$FIRST" > "$OUT/inplace-two.txt" 2>&1; rc=$?; cat "$OUT/inplace-two.txt" >> "$R"
  [ $rc -eq 0 ] && [ "$(sha "$P/two.txt")" = "$H2" ] && pass "two writes inside one notice: sudo sk undo $FIRST put back the text from before the FIRST write (SHA-256 equal)" \
    || fail "two writes: undo $FIRST rc $rc, sha $(sha "$P/two.txt" | cut -c1-12) wanted $(cut -c1-12 <<<"$H2") (after both: $(cut -c1-12 <<<"$HB2"))"
else
  log "NOT SHOWN: the two writes came as $NL change lines, not one notice"
fi

lim 60 sudo sk status > "$OUT/inplace-status-after.txt" 2>&1
log "the store at the end: $(sudo ls "$STORE/shelf" 2>/dev/null | wc -l | tr -d ' ') in shelf/, $(sudo ls "$STORE/now" 2>/dev/null | wc -l | tr -d ' ') in now/; df free $(( $(freekb) / 1024 )) MB"
D notes "$N0" >> "$R" 2>&1
echo "$ok ok, $bad FAIL" | tee -a "$R"
[ $bad -eq 0 ]
