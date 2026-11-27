#!/bin/bash
# Row 13 on a REAL Mac: the go-back's preview is a dry run of that go-back (6f03672). Run after the .pkg is
# installed, as the runner (an admin with sudo, the person here). Makes files in $HOME/sk-dryrun, takes a bookmark,
# wrecks them (a delete, a file written over by a rename, an edit in place, a folder deleted, a new file, and one delete
# whose kept copy is removed from the store by hand, standing in for one let go after the keep time), then asks for the
# preview three ways, all before anything is put back:
#   sudo sk back mN --dry-run                        (root's command line)
#   the socket's back+mark+dry, as the person        (sk-ask.py: what the window's client sends, no sudo)
#   the window's own preview, as the person          (POST api/preview to the cat's running window server, t = the
#                                                     bookmark's time; window-preview.py)
# then the real go-back (sudo sk back mN), and lets dryrun-compare.py judge file by file: the SHA-256 the preview
# promised is the file's after the go-back AND at the bookmark; what it said will not come back, the new file and an
# untouched file are unchanged; the previews changed no file, no kept copy of the project's files, wrote no diary line
# for the project and took no bookmark. Results in $OUT (/private/tmp/sk-out, outside /Users): dryrun.txt (everything)
# and dryrun-* (each measurement; the judge reads only these). Exit 1 on any FAIL.
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
STORE=/System/Volumes/Data/.scriptkitty
P=$HOME/sk-dryrun
mkdir -p "$OUT"; R="$OUT/dryrun.txt"; : > "$R"
log() { echo "----- $*" | tee -a "$R"; }
lim() {  # seconds, command...: run it, end it after the seconds (TERM, then KILL); its exit code, 137 if ended
  local s=$1; shift; "$@" & local p=$!
  ( sleep "$s"; kill -TERM $p 2>/dev/null; sleep 3; kill -KILL $p 2>/dev/null ) >/dev/null 2>&1 & local k=$!
  wait $p; local rc=$?
  kill $k 2>/dev/null; wait $k 2>/dev/null
  return $rc
}
D() { lim 60 sudo "$PY" "$HERE/diary.py" "$@"; }
hashes() { find "$P" -type f ! -name '.DS_Store' -print0 | sort -z | xargs -0 shasum -a 256; }
state() {  # the store and the diary as they bear on the project, as JSON (root reads them). A script file, not a
  # here-document: lim runs its command in the background, where bash gives it /dev/null as its input (run 19: empty)
  lim 60 sudo "$PY" "$HERE/dryrun-state.py" "$P" "$STORE"
}
kname() { D show "$1" | "$PY" -c 'import json,sys; r=json.loads(sys.stdin.read() or "null") or {}; k=r.get("kept") or {}; print(k.get("kind") or "", k.get("name") or "")'; }
rm -rf "$P"; mkdir -p "$P/sub"

# ---- the service's first look
until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 300 ]; do sleep 3; done
sudo test -f /var/db/scriptkitty/status.json && log "the service's first look is done ($SECONDS s)" || log "no status.json after 300 s"

# ---- the project, the bookmark
for n in del over inplace letgo same; do head -c $((3000 + RANDOM % 5000)) /dev/urandom | base64 > "$P/$n.txt"; done
head -c 200000 /dev/urandom > "$P/sub/deep.bin"
sleep 8                                                     # the service sees them: a link and a copy each
hashes > "$OUT/dryrun-h-before.txt"
MARKOUT=$(lim 120 sudo sk mark 2>&1); MARK=$(awk '{print $1; exit}' <<<"$MARKOUT"); log "sudo sk mark: $MARKOUT"
NM=${MARK#m}
MT=$(D show "$NM" | "$PY" -c 'import json,sys; print((json.loads(sys.stdin.read() or "null") or {}).get("t") or "")')
log "bookmark $MARK, line $NM, time $MT"
sleep 2

# ---- the wreck
I=$(stat -f %i "$P/inplace.txt")
rm -f "$P/del.txt"                                          # deleted
echo "written over by a rename" > "$P/over.tmp" && mv "$P/over.tmp" "$P/over.txt"     # written over (a new file in its place)
printf 'EDITED IN PLACE' 1<> "$P/inplace.txt"               # edited in place, same inode
rm -rf "$P/sub"                                             # a folder and its file deleted
rm -f "$P/letgo.txt"                                        # deleted; its kept copy goes next
echo "made after the bookmark" > "$P/new.txt"               # a new file
[ "$(stat -f %i "$P/inplace.txt")" = "$I" ] && log "inplace.txt edited in place (inode $I kept)" || log "inplace.txt changed inode"
NL=$(D find delete "$P/letgo.txt" "$NM" 20); read -r LK LN <<<"$(kname "${NL:-0}")"
log "letgo.txt's delete line $NL keeps: $LK $LN"
case "$LK" in link) LD=links ;; copy) LD=now ;; *) LD="" ;; esac
if [ -n "$LD" ] && [ -n "$LN" ]; then
  sudo rm -f "$STORE/$LD/$LN" && log "its kept $LK $LD/$LN removed from the store by hand (stands in for one let go after the keep time)"
else
  log "letgo.txt's line keeps no link or copy ($LK): the will-not-come-back case is not made"
fi
sleep 6                                                     # the service has written the wreck's lines
log "diary lines after $MARK naming the project: $(D all delete "$P/del.txt" "$NM") (del) $(D all change "$P/inplace.txt" "$NM") (inplace) $(D all delete "$P/sub/deep.bin" "$NM") (sub/deep)"
"$PY" - "$P" > "$OUT/dryrun-cases.json" <<'EOF'
import json, sys
P = sys.argv[1]
print(json.dumps({"root": P, "plan": [P + "/del.txt", P + "/over.txt", P + "/inplace.txt", P + "/sub/deep.bin"],
                  "not_restored": [P + "/letgo.txt"], "left": [P + "/new.txt"], "untouched": [P + "/same.txt"]}))
EOF
hashes > "$OUT/dryrun-h-wrecked.txt"; state > "$OUT/dryrun-st-wrecked.json"

# ---- the three previews
lim 120 sudo sk back "$MARK" --dry-run > "$OUT/dryrun-cli.txt" 2>&1; echo $? > "$OUT/dryrun-cli.rc"
{ echo "== sudo sk back $MARK --dry-run (rc $(cat "$OUT/dryrun-cli.rc"))"; cat "$OUT/dryrun-cli.txt"; } >> "$R"
lim 130 "$PY" "$HERE/sk-ask.py" "{\"cmd\":\"back\",\"mark\":$NM,\"dry\":true}" > "$OUT/dryrun-sock.json" 2>&1
{ echo "== the socket, as $(id -un): back mark $NM dry"; cat "$OUT/dryrun-sock.json"; } >> "$R"
lim 150 "$PY" "$HERE/window-preview.py" "$MT" > "$OUT/dryrun-window.json" 2>"$OUT/dryrun-window.err"
{ echo "== the window's preview, as $(id -un): api/preview t=$MT"; cat "$OUT/dryrun-window.json" "$OUT/dryrun-window.err"; } >> "$R"
hashes > "$OUT/dryrun-h-preview.txt"; state > "$OUT/dryrun-st-preview.json"

# ---- the real go-back
sleep 2
lim 180 sudo sk back "$MARK" > "$OUT/dryrun-back.txt" 2>&1; echo $? > "$OUT/dryrun-back.rc"
{ echo "== sudo sk back $MARK (rc $(cat "$OUT/dryrun-back.rc"))"; cat "$OUT/dryrun-back.txt"; } >> "$R"
hashes > "$OUT/dryrun-h-back.txt"

echo "== the judge: dryrun-compare.py" >> "$R"
"$PY" "$HERE/dryrun-compare.py" "$OUT" | tee -a "$R"
exit "${PIPESTATUS[0]}"
