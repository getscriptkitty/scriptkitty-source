#!/bin/bash
# The Mac safety rows of HANDOFF-finish.md (6 to 10, closed on the Pi against fakes) on a REAL Mac, with the .pkg
# installed and its service running. Run after real-undo.sh as an ordinary admin user with sudo (the CI
# runner). What the fakes stood in for is real here: a second real user and a real chown, a real hard link to a
# root-owned file, the real socket with the caller's real uid, real disk images mounted with owners off / by a person,
# and the held store folder on APFS. Each step prints "ok" or "FAIL" with the row it serves; the last line is
# "N ok, M FAIL". Undo is per change (sudo sk undo N), so the runner's own files under /Users are never rewound.
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
ASK() { "$PY" "$HERE/sk-ask.py" "$@"; }
DATA=/System/Volumes/Data
STORE=$DATA/.scriptkitty
P=$HOME/sk-safe
mkdir -p "$OUT"; rm -rf "$P"; mkdir -p "$P"
R="$OUT/safety.txt"; : > "$R"
ok=0; bad=0
pass() { echo "ok    $1" | tee -a "$R"; ok=$((ok+1)); }
fail() { echo "FAIL  $1" | tee -a "$R"; bad=$((bad+1)); }
sha() { shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }
log() { echo "----- $*" >> "$R"; }

# ---------------------------------------------------------------- a second real person: skother
if ! id skother >/dev/null 2>&1; then
  sudo dscl . -create /Users/skother
  sudo dscl . -create /Users/skother UserShell /bin/bash
  sudo dscl . -create /Users/skother UniqueID 5011
  sudo dscl . -create /Users/skother PrimaryGroupID 20
  sudo dscl . -create /Users/skother NFSHomeDirectory /Users/skother
  sudo mkdir -p /Users/skother && sudo chown skother:staff /Users/skother && sudo chmod 755 /Users/skother
fi
id skother >> "$R" 2>&1 && pass "setup: a second real user, skother ($(id -u skother))" || fail "setup: no second user"
ME=$(id -un)

# ---------------------------------------------------------------- row 7: a kept link goes back only into its owner's place
N0=$(D last)
echo "skother's file, in $ME's folder" > "$P/theirs.txt"; sudo chown skother:staff "$P/theirs.txt"
H_T=$(sha "$P/theirs.txt")
sudo -u skother sh -c 'echo "skother in their own home" > /Users/skother/own.txt'
H_O=$(sha /Users/skother/own.txt)
sleep 6
sudo rm -f "$P/theirs.txt" /Users/skother/own.txt
NT=$(D find delete "$P/theirs.txt" "$N0" 20); NO=$(D find delete /Users/skother/own.txt "$N0" 20)
log "row 7 lines: theirs=$NT own=$NO"; D show "${NT:-0}" >> "$R"; D show "${NO:-0}" >> "$R"
if [ -n "$NT" ]; then
  sudo sk undo "$NT" > "$OUT/r7-theirs.txt" 2>&1; rc=$?; cat "$OUT/r7-theirs.txt" >> "$R"
  if [ $rc -ne 0 ] && [ ! -e "$P/theirs.txt" ] && grep -q 'belongs to' "$OUT/r7-theirs.txt" \
     && grep -q 'did not put it back here' "$OUT/r7-theirs.txt"; then
    pass "row 7: skother's deleted file is not put back into $ME's folder by root, and it says whose it is"
  else
    fail "row 7: undo $NT of skother's file in $ME's folder: rc $rc, present=$([ -e "$P/theirs.txt" ] && echo yes || echo no)"
  fi
else fail "row 7: no delete line for $P/theirs.txt"; fi
if [ -n "$NO" ]; then
  sudo sk undo "$NO" > "$OUT/r7-own.txt" 2>&1; rc=$?; cat "$OUT/r7-own.txt" >> "$R"
  owner=$(stat -f %Su /Users/skother/own.txt 2>/dev/null)
  [ $rc -eq 0 ] && [ "$(sha /Users/skother/own.txt)" = "$H_O" ] && [ "$owner" = skother ] \
    && pass "row 7 control: skother's file in skother's home comes back, same SHA-256, still skother's" \
    || fail "row 7 control: undo $NO rc $rc, owner '$owner', sha $(sha /Users/skother/own.txt)"
else fail "row 7 control: no delete line for /Users/skother/own.txt"; fi

# ---------------------------------------------------------------- row 8: root never writes through another hard link
sudo sh -c 'echo "root only" > /Users/Shared/sk-victim; chown root:wheel /Users/Shared/sk-victim; chmod 644 /Users/Shared/sk-victim'
echo "v0 original text" > "$P/a.txt"; H_A=$(sha "$P/a.txt"); INO=$(stat -f %i "$P/a.txt")
sleep 62                                  # a fresh snapshot (the service takes at most one a minute)
MK=$(sudo sk mark 2>&1); echo "mark: $MK" >> "$R"
grep -q 'not covered' <<<"$MK" && fail "row 8: the bookmark covers no in-place edit ($MK)"     # row m1: copies cover them
sleep 2; N0=$(D last)
printf 'v2 edited in place' 1<> "$P/a.txt"    # same inode, written over
[ "$(stat -f %i "$P/a.txt")" = "$INO" ] || log "row 8: the edit changed the inode"
NE=$(D find change "$P/a.txt" "$N0" 20); log "row 8 edit line: $NE"; D show "${NE:-0}" >> "$R"
sleep 5
rm -f "$P/a.txt"; ln /Users/Shared/sk-victim "$P/a.txt" 2>>"$R" \
  && log "row 8: $ME hard-linked root's /Users/Shared/sk-victim as a.txt (links: $(stat -f %l /Users/Shared/sk-victim))" \
  || fail "row 8: this Mac would not let $ME hard-link a root-owned file"
sleep 6
if [ -n "$NE" ]; then
  sudo sk undo "$NE" > "$OUT/r8.txt" 2>&1; rc=$?; cat "$OUT/r8.txt" >> "$R"
  V=$(cat /Users/Shared/sk-victim); VL=$(stat -f %l /Users/Shared/sk-victim)
  [ "$V" = "root only" ] && pass "row 8: root's file reached through a hard link was not written into" \
    || fail "row 8: root's /Users/Shared/sk-victim now reads: $(head -c 60 /Users/Shared/sk-victim)"
  # root's file keeps the store's own pointer to it (made when the service saw it at a.txt), so "its own file" is
  # measured by the inode, not by root's file having 1 name
  [ $rc -eq 0 ] && [ "$(sha "$P/a.txt")" = "$H_A" ] && [ "$(stat -f %i "$P/a.txt")" != "$(stat -f %i /Users/Shared/sk-victim)" ] \
    && pass "row 8: a.txt is back to its text before the edit (same SHA-256) as its own file, no longer a name of root's file" \
    || fail "row 8: undo $NE rc $rc, a.txt sha $(sha "$P/a.txt"), victim links $VL"
else fail "row 8: no line for the in-place change of a.txt"; fi
sudo rm -f /Users/Shared/sk-victim

# ---------------------------------------------------------------- row 9: an old root-owned copy, a person's own undo
echo "now" > "$P/old.txt"; sleep 6
NL=$(D legacy-copy "$P/old.txt" "old text"); log "row 9 legacy line: $NL"; D show "${NL:-0}" >> "$R"
sleep 6                                  # a group of its own in the window's list (lines 4 s apart are one change)
ASK --undo-path "$P/old.txt" > "$OUT/r9-person.json" 2>&1; cat "$OUT/r9-person.json" >> "$R"
WANT="This old copy was kept before ScriptKitty marked copies with their owner. Put it back with: sudo sk undo $NL"
if grep -qF "$WANT" "$OUT/r9-person.json" && [ "$(cat "$P/old.txt")" = now ]; then
  pass "row 9: $ME's own undo (through the socket, real uid) refuses the old root-owned copy in plain words, names the command"
else
  fail "row 9: the person's undo answered: $(head -c 300 "$OUT/r9-person.json"); old.txt reads '$(cat "$P/old.txt")'"
fi
sudo sk undo "$NL" > "$OUT/r9-admin.txt" 2>&1; rc=$?; cat "$OUT/r9-admin.txt" >> "$R"
[ $rc -eq 0 ] && [ "$(cat "$P/old.txt")" = "old text" ] && pass "row 9: the command it names (sudo sk undo $NL) puts it back" \
  || fail "row 9: sudo sk undo $NL rc $rc, old.txt reads '$(cat "$P/old.txt")'"
# and a person's own undo of their own change, through the same socket, works (the control)
echo "mine, to be deleted" > "$P/mine.txt"; H_M=$(sha "$P/mine.txt"); sleep 6; N0=$(D last)
rm -f "$P/mine.txt"; NM=$(D find delete "$P/mine.txt" "$N0" 20); sleep 5
ASK --undo-path "$P/mine.txt" > "$OUT/r9-mine.json" 2>&1; cat "$OUT/r9-mine.json" >> "$R"
[ "$(sha "$P/mine.txt")" = "$H_M" ] && grep -qE '"ok": ?true' "$OUT/r9-mine.json" \
  && pass "row 9 control: $ME's own undo of their own delete through the socket puts it back, same SHA-256" \
  || fail "row 9 control: the person's own undo answered $(head -c 300 "$OUT/r9-mine.json")"

# ---------------------------------------------------------------- row 10: disks that keep no owners
IMG=/private/tmp/sk-img; mkdir -p "$IMG"
for v in SKNOOWN SKMINE SKOWNED; do
  rm -f "$IMG/$v.dmg"; hdiutil create -quiet -size 40m -fs APFS -volname $v "$IMG/$v.dmg" || fail "row 10: hdiutil create $v"
done
sudo hdiutil attach -nobrowse -owners off "$IMG/SKNOOWN.dmg" >> "$R" 2>&1
hdiutil attach -nobrowse "$IMG/SKMINE.dmg" >> "$R" 2>&1                     # mounted by a person, not the system
sudo hdiutil attach -nobrowse -owners on "$IMG/SKOWNED.dmg" >> "$R" 2>&1
sudo chown root:wheel /Volumes/SKOWNED && sudo chmod 755 /Volumes/SKOWNED     # the control: a disk only root may change
mount | grep -E 'SKNOOWN|SKMINE|SKOWNED' >> "$R"
ls -ld /Volumes/SKNOOWN /Volumes/SKMINE /Volumes/SKOWNED >> "$R" 2>&1
sleep 3
sudo sk status > "$OUT/r10-status.txt" 2>&1; cat "$OUT/r10-status.txt" >> "$R"
grep -q "Nothing on /Volumes/SKNOOWN can be undone: it does not keep owners" "$OUT/r10-status.txt" \
  && grep -q "sudo diskutil enableOwnership /Volumes/SKNOOWN" "$OUT/r10-status.txt" \
  && pass "row 10: a disk mounted with owners off is said plainly, with the command that covers it" \
  || fail "row 10: sk status says nothing plain about /Volumes/SKNOOWN (owners off)"
# exam 21 Nov, finding 9: the top folder is the person's, so the chown it will need is named in the same sentence
grep -q "enableOwnership /Volumes/SKNOOWN && sudo chown root:wheel /Volumes/SKNOOWN && sudo chmod 1777 /Volumes/SKNOOWN" "$OUT/r10-status.txt" \
  && pass "row 10: both commands that cover the disk are named at once" \
  || fail "row 10: only the first command is named (the chown comes later)"
grep -q "Nothing on /Volumes/SKMINE can be undone" "$OUT/r10-status.txt" \
  && pass "row 10: a disk a person mounted is said plainly" || fail "row 10: sk status says nothing about /Volumes/SKMINE (mounted by $ME)"
grep -q "/Volumes/SKOWNED" "$OUT/r10-status.txt" && fail "row 10 control: a disk mounted by the system with owners on is named as not kept" \
  || pass "row 10 control: a system-mounted disk with owners on is not named"
for v in SKNOOWN SKMINE; do
  [ -e "/Volumes/$v/.scriptkitty" ] && fail "row 10: ScriptKitty made something on /Volumes/$v" || pass "row 10: nothing made on /Volumes/$v"
done
grep -qi watch "$OUT/r10-status.txt" && fail "row 10: sk status says 'watch'" || true
# what a person meets after running the command the words name (measured, not graded)
sudo diskutil enableOwnership /Volumes/SKNOOWN >> "$R" 2>&1
sudo sk status 2>&1 | grep SKNOOWN > "$OUT/r10-after-enable.txt"; ls -ld /Volumes/SKNOOWN >> "$OUT/r10-after-enable.txt" 2>&1
log "row 10, after sudo diskutil enableOwnership /Volumes/SKNOOWN: $(cat "$OUT/r10-after-enable.txt" | tr '\n' ' ')"
# and the command those words name next: afterwards the disk is covered
sudo chown root:wheel /Volumes/SKNOOWN && sudo chmod 1777 /Volumes/SKNOOWN; sudo sk restart >> "$R" 2>&1; sleep 8
sudo sk status 2>&1 > "$OUT/r10-after-chown.txt"; ls -ld /Volumes/SKNOOWN /Volumes/SKNOOWN/.scriptkitty >> "$OUT/r10-after-chown.txt" 2>&1
if grep -q "Nothing on /Volumes/SKNOOWN" "$OUT/r10-after-chown.txt"; then fail "row 10: after both commands the words named, /Volumes/SKNOOWN is still not covered: $(grep SKNOOWN "$OUT/r10-after-chown.txt" | head -1)"
else pass "row 10: after enableOwnership and the chown the words name, /Volumes/SKNOOWN is no longer said as uncovered"; fi
for v in SKNOOWN SKMINE SKOWNED; do hdiutil detach -quiet "/Volumes/$v" 2>/dev/null || sudo hdiutil detach -force -quiet "/Volumes/$v"; done

# ---------------------------------------------------------------- row 6: the store folder is held (swapped after the check)
echo "before the swap" > "$P/s1.txt"; sleep 6
N0=$(D last)
sudo mv "$STORE" "$STORE.real" && sudo mkdir -p "$STORE/links" "$STORE/now" && sudo chown -R "$ME" "$STORE" \
  && log "row 6: the store moved to $STORE.real; a folder of $ME's put in its place" || fail "row 6: could not swap the store"
echo "after the swap" > "$P/s2.txt"; sleep 8
rm -f "$P/s1.txt"; NS=$(D find delete "$P/s1.txt" "$N0" 20); sleep 3
D notes "$N0" > "$OUT/r6-notes.txt"; cat "$OUT/r6-notes.txt" >> "$R"; D show "${NS:-0}" >> "$R"
n_in=$(sudo find "$STORE" -type f | wc -l | tr -d ' ')
[ "$n_in" = 0 ] && pass "row 6: nothing was written into the folder put in the store's place" \
  || fail "row 6: $n_in files written into $ME's folder in the store's place: $(sudo find "$STORE" -type f | head -3)"
grep -q "changed after it was checked" "$OUT/r6-notes.txt" && pass "row 6: the diary says the store changed after it was checked" \
  || fail "row 6: no diary note that the store changed"
# exam 21 Nov, finding 8: the person is told, by `sk status` and by the service's own status (the cat, the notebook)
sudo sk status > "$OUT/r6-status.txt" 2>&1; ASK '{"cmd":"status"}' > "$OUT/r6-status.json" 2>&1
grep -q "Nothing on this Mac can be undone" "$OUT/r6-status.txt" && pass "row 6: sk status says nothing on this Mac can be undone" \
  || fail "row 6: sk status does not say the main disk keeps nothing: $(tail -2 "$OUT/r6-status.txt")"
grep -q "Nothing on this Mac can be undone" "$OUT/r6-status.json" && pass "row 6: the service's status (cat, notebook) says it too" \
  || fail "row 6: the service's status does not say it: $(head -c 300 "$OUT/r6-status.json")"
if [ -n "$NS" ]; then
  sudo sk undo "$NS" > "$OUT/r6-undo.txt" 2>&1; rc=$?; cat "$OUT/r6-undo.txt" >> "$R"
  [ $rc -ne 0 ] && [ ! -e "$P/s1.txt" ] && pass "row 6: an undo does not read through the swapped folder" \
    || fail "row 6: undo $NS rc $rc, s1.txt present=$([ -e "$P/s1.txt" ] && echo yes || echo no)"
else log "row 6: no delete line for s1.txt (nothing could be kept: acceptable)"; fi
sudo rm -rf "$STORE" && sudo mv "$STORE.real" "$STORE" && sudo sk restart >> "$R" 2>&1 \
  && log "row 6: the real store put back, the service restarted" || fail "row 6: could not put the store back"

echo "$ok ok, $bad FAIL" | tee -a "$R"
[ $bad -eq 0 ]
