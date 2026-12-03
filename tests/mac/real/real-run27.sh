#!/bin/bash
# Mac run 27: ONE end-to-end pass of the merged main build on GitHub's hosted Mac, as a person would use it.
# mac-real.yml job mac-run27 runs these steps in this order:
#   real-run27.sh made      before anything is installed: the project ~/sk27 (del1, del2, over, inplace, mode, keep and
#                           dir/{x,y}), so the service's first look keeps every file
#   real-run27.sh install   the one-liner from site/install.html (curl -fsSL <address>/install-mac.sh | sudo bash), the
#                           built files served from 127.0.0.1 only; System Settings (the pane it opens) closed; the cat:
#                           its process and a shot of the screen with the menu bar
#   real-run27.sh wreck     after the first look: SHA-256 and mode of every file (BEFORE); the wreck: del1 and del2
#                           deleted, over.txt written over by a rename, inplace.txt edited in place, dir/ removed, mode.txt
#                           chmod 600; `sudo sk list` must name each of them (bare `sudo sk` is logged too)
#                           (next run, tests/mac/NEXT-MAC-RUN.md) a bookmark `sudo sk mark` just before the wreck, keep.txt
#                           moved away and back in it, mode.txt's line must be a settings line (attr, "settings were 0644"),
#                           and `sudo sk back mN --dry-run` is logged: mode.txt "settings put back ... 0600 to 0644",
#                           keep.txt "already as it was"
#   real-run27.sh undo      the person's own undo of ONE line through the window's api (window-undo.py: api/state, then
#                           api/undo of the newest line naming del1.txt); its files judged by SHA-256 against BEFORE; then
#                           del1.txt chmod 600 (a put-back file is a new file, so its old permissions are the kept link's)
#   real-run27.sh room      the room in Chrome: the go-back preview, inplace.txt written after it, Go back (room-shots.py,
#                           with SK_ROOM_THREAD=1: the click on the thread about 2 h back, not ArrowLeft, which could stop on
#                           the moment of the wreck itself); the cards' words judged (no "There is more I can't show here",
#                           the settings words, no "1 files"); then every file judged by SHA-256 and mode against BEFORE
#   real-run27.sh uninstall (next run) `sudo sk uninstall`, then nothing of the service may be left: the service, the cat's
#                           agent, sk, the program folder, the three plists (com.scriptkitty.mac, .tray, .cloud) and
#                           /var/run/scriptkitty.sock; the diary and the store are left on purpose and listed
# Results in $OUT (outside /Users): run27.txt (RESULT lines), r27-*.txt, shots.
# Measures only: always exit 0. Needs bash 3.2 (what macOS ships).
OUT=${OUT:-/private/tmp/sk-out}
DIST=${DIST:-wayin}
PORT=${PORT:-8765}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
P=${SK27_PROJECT:-$HOME/sk27}
FILES="del1.txt del2.txt over.txt inplace.txt mode.txt keep.txt dir/x.txt dir/y.txt"
mkdir -p "$OUT"; R="$OUT/run27.txt"
res() { echo "RESULT $*" | tee -a "$R"; }
log() { echo "----- $(date -u +%H:%M:%S) $*" >> "$R"; }
lim() {  # seconds, command...: run it, end it after the seconds (TERM, then KILL); its exit code
  local s=$1; shift; "$@" & local p=$!
  ( sleep "$s"; kill -TERM $p 2>/dev/null; sleep 3; kill -KILL $p 2>/dev/null ) >/dev/null 2>&1 & local k=$!
  wait $p; local rc=$?
  kill $k 2>/dev/null; wait $k 2>/dev/null
  return $rc
}
# one line per file: name mode sha256 (or name GONE)
table() {
  local n
  for n in $FILES; do
    if [ -f "$P/$n" ]; then echo "$n $(stat -f %Lp "$P/$n") $(shasum -a 256 "$P/$n" | cut -c1-64)"; else echo "$n GONE"; fi
  done
}

case "${1:-}" in
made)
  rm -rf "$P"; mkdir -p "$P/dir"
  for n in $FILES; do head -c 3000 /dev/urandom | base64 > "$P/$n"; chmod 644 "$P/$n"; done
  table > "$OUT/r27-made.txt"
  log "made $P before the install"; cat "$OUT/r27-made.txt" >> "$R"
  res "made: $(wc -l < "$OUT/r27-made.txt" | tr -d ' ') files in $P"
  ;;
install)
  F="$OUT/r27-install.txt"; : > "$F"
  ( cd "$DIST" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 ) > "$OUT/r27-server.txt" 2>&1 & SRV=$!
  up=""; for _ in $(seq 20); do curl -fsS -o /dev/null "http://127.0.0.1:$PORT/install-mac.sh" 2>/dev/null && { up=1; break; }; sleep 1; done
  LINE=$(grep -m1 '^<pre><code>curl -fsSL' "$REPO/site/install.html" | sed 's/^<pre><code>//; s/&lt;address&gt;/ADDR/; s#https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download#ADDR#')
  LINE=${LINE//ADDR/http://127.0.0.1:$PORT}
  { echo "== served $DIST on 127.0.0.1:$PORT: ${up:-NOT UP}"; ls -l "$DIST"
    echo "install-mac.sh sha256 $(shasum -a 256 "$DIST/install-mac.sh" | cut -c1-64)"
    echo "== the line from site/install.html, address filled: $LINE ($(date -u +%T))"; } >> "$F" 2>&1
  t0=$(date +%s); lim 150 bash -c "$LINE" >> "$F" 2>&1; rc=$?; t1=$(date +%s)
  echo "(rc $rc, $((t1 - t0)) s)" >> "$F"
  kill $SRV 2>/dev/null
  sleep 3; killall "System Settings" 2>/dev/null && echo "System Settings (the pane the installer opens) closed" >> "$F"
  res "install: the one-liner \"$LINE\": rc $rc in $((t1 - t0)) s; said: $(grep -E 'Installed to|cat is in|cat could not|appears' "$F" | tr '\n' '|')"
  # the cat
  CAT=""; for _ in $(seq 20); do CAT=$(pgrep -fl 'ui/mac_tray' | head -3); [ -n "$CAT" ] && break; sleep 1; done
  sleep 3
  { echo "== the cat's processes"; ps -axo pid=,ppid=,user=,lstart=,command= | grep -E 'mac_tray|ScriptKitty/(ScriptKitty|python)' | grep -v grep
    echo "the tray agent: $(launchctl print "gui/$(id -u)/com.scriptkitty.tray" 2>&1 | grep -E '^\s*state' | head -1)"; } >> "$F" 2>&1
  screencapture -x "$OUT/shot-menubar.png" >/dev/null 2>&1
  res "cat: process ${CAT:+running: $(echo "$CAT" | head -1 | cut -c1-120)}${CAT:-NOT RUNNING}; shot-menubar.png $([ -s "$OUT/shot-menubar.png" ] && echo taken || echo 'NOT taken')"
  ;;
wreck)
  until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 150 ]; do sleep 2; done
  log "the first look done: $(sudo test -f /var/db/scriptkitty/status.json && echo yes || echo NO) ($SECONDS s)"
  table > "$OUT/r27-before.txt"
  cmp -s "$OUT/r27-made.txt" "$OUT/r27-before.txt" && same=yes || same=NO
  res "before the wreck: $(grep -vc GONE "$OUT/r27-before.txt") files, the same as when made: $same"
  # (next run) a bookmark just before the wreck, for `sudo sk back mN --dry-run` below
  lim 60 sudo sk mark > "$OUT/r27-mark.txt" 2>&1
  MK=$(grep -oE 'm[0-9]+' "$OUT/r27-mark.txt" | head -1)
  res "sudo sk mark: ${MK:-NO BOOKMARK} ($(head -1 "$OUT/r27-mark.txt"))"
  sleep 2
  # a second apart, so that the service (FSEvents latency 0.2 s) sees two renames, not one file that never moved
  mv "$P/keep.txt" "$P/keep.moved" && sleep 1 && mv "$P/keep.moved" "$P/keep.txt"
  rm -f "$P/del1.txt" "$P/del2.txt"
  echo "WRITTEN OVER BY A RENAME (run 27)" > "$P/over.tmp" && mv "$P/over.tmp" "$P/over.txt"
  printf 'EDITED IN PLACE (run 27)' 1<> "$P/inplace.txt"
  rm -rf "$P/dir"
  chmod 600 "$P/mode.txt"
  log "the wreck at $(date -u +%T): del1 and del2 deleted, over.txt by a rename, inplace.txt in place, dir/ removed, mode.txt 600"
  table > "$OUT/r27-wrecked.txt"
  sleep 6
  # run 27 asked bare `sudo sk`, which prints the help (rc 2) and lists nothing: my script's miss. The list is `sudo sk list`.
  lim 60 sudo sk > "$OUT/r27-sk-bare.txt" 2>&1; brc=$?
  { echo "== sudo sk (rc $brc)"; cat "$OUT/r27-sk-bare.txt"; } >> "$R"
  res "sudo sk alone: rc $brc, first line: $(head -1 "$OUT/r27-sk-bare.txt")"
  lim 60 sudo sk list > "$OUT/r27-sk.txt" 2>&1; rc=$?
  { echo "== sudo sk list (rc $rc)"; cat "$OUT/r27-sk.txt"; } >> "$R"
  named=""; missing=""
  for n in del1.txt del2.txt over.txt inplace.txt dir/x.txt dir/y.txt mode.txt; do
    grep -q "$P/$n" "$OUT/r27-sk.txt" && named="$named $n" || missing="$missing $n"
  done
  res "sudo sk list (rc $rc) names:$named; does not name:${missing:- nothing}"
  # (next run) the chmod alone is a settings line of its own (skd/mac.py since a34199b: op attr, "settings were 0644 ...")
  ml=$(grep " attr .*$P/mode.txt" "$OUT/r27-sk.txt" | head -1)
  res "sudo sk list mode.txt as a settings line: ${ml:-NONE}"
  if [ -n "$MK" ]; then
    lim 60 sudo sk back "$MK" --dry-run > "$OUT/r27-dry.txt" 2>&1; drc=$?
    { echo "== sudo sk back $MK --dry-run (rc $drc)"; cat "$OUT/r27-dry.txt"; } >> "$R"
    res "dry-run mode.txt: $(grep -m1 "^settings put back: $P/mode.txt" "$OUT/r27-dry.txt" || echo NOT SAID AS SETTINGS)"
    res "dry-run keep.txt: $(grep -m1 "$P/keep.txt" "$OUT/r27-dry.txt" || echo NOT NAMED)"
  fi
  ;;
undo)
  F="$OUT/r27-undo.txt"
  # the window's address, written by the running cat for this person (as real-promise.sh waits for it)
  for _ in $(seq 1 30); do "$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); import server; open(server.url_file())' "$LIB/ui" 2>/dev/null && break; sleep 1; done
  lim 150 "$PY" "$HERE/window-undo.py" "$P/del1.txt" > "$F" 2> "$OUT/r27-undo.err"; rc=$?
  { echo "== window-undo.py $P/del1.txt (rc $rc)"; cat "$F" "$OUT/r27-undo.err"; } >> "$R"
  sleep 3
  table > "$OUT/r27-after-undo.txt"
  "$PY" - "$F" "$OUT/r27-before.txt" "$OUT/r27-after-undo.txt" "$P" >> "$R" 2>&1 <<'PYEOF'
import json, sys
lines = open(sys.argv[1]).read().splitlines()
pick = json.loads(lines[0]).get("pick") if lines else None
ans = json.loads(lines[1]) if len(lines) > 1 else {}
before = {l.split()[0]: l.split()[1:] for l in open(sys.argv[2])}
after = {l.split()[0]: l.split()[1:] for l in open(sys.argv[3])}
root = sys.argv[4].rstrip("/") + "/"
paths = [p[len(root):] for p in (pick or {}).get("paths") or [] if p.startswith(root)]
said = " ".join(s.get("text", "") for s in ans.get("sentences") or [] if isinstance(s, dict)) or json.dumps(ans)[:400]
print("RESULT undo: the line picked: id %s, paths %s; the window said: %s" % ((pick or {}).get("id"), paths, said[:500]))
for p in paths:
    print("RESULT undo judge %s: before %s, after the undo %s: %s" % (p, " ".join(before.get(p, ["?"])), " ".join(after.get(p, ["?"])),
                                                                    "SAME" if before.get(p) == after.get(p) else "DIFF"))
PYEOF
  chmod 600 "$P/del1.txt" 2>/dev/null && log "del1.txt chmod 600 after its undo"
  sleep 4
  ;;
room)
  t0=$(date +%s)
  SK_ROOM_THREAD=1 lim 200 "$PY" "$HERE/room-shots.py" "$OUT" "$P/inplace.txt" >/dev/null 2>&1; rc=$?
  pkill -f 'sk-room-prof' 2>/dev/null
  res "room: room-shots.py rc $rc in $(( $(date +%s) - t0 )) s"
  sleep 2
  table > "$OUT/r27-after.txt"
  "$PY" - "$OUT/room-shots.txt" "$OUT/r27-before.txt" "$OUT/r27-after.txt" >> "$R" 2>&1 <<'PYEOF'
import re, sys
log = open(sys.argv[1]).read()
def card(tag):
    m = re.search(tag + r" after [0-9.]+ s, its words \(#said\): (.*)", log)
    return m.group(1) if m else None
for name, tag in (("preview", "the preview card"), ("answer", "the answer card")):
    w = card(tag)
    if w is None:
        print("RESULT words %s: NO CARD" % name)
        continue
    more = "There is more I can't show here" in w
    ones = re.findall(r"\b1 (?:files|places|folders|things|changes|moments)\b|\b1 of these were\b", w)
    print("RESULT words %s: %s" % (name, w[:700]))
    print("RESULT words %s judge: \"There is more I can't show here\" %s; a 1 with a plural: %s" % (
        name, "PRESENT" if more else "absent", ones or "none"))
pv = card("the preview card") or ""
print("RESULT words preview settings: %s" % ("present (\"whose bytes stay and whose settings are put back\")"
      if "whose settings are put back" in pv else "ABSENT"))
before = {l.split()[0]: l.split()[1:] for l in open(sys.argv[2])}
after = {l.split()[0]: l.split()[1:] for l in open(sys.argv[3])}
bad = 0
for n in before:
    b, a = before[n], after.get(n, ["?"])
    sha_ok = len(a) > 1 and len(b) > 1 and a[1] == b[1]
    mode_ok = a[0] == b[0]
    bad += not (sha_ok and mode_ok)
    print("RESULT judge %s: before %s, after the go-back %s: SHA-256 %s, mode %s" % (
        n, " ".join(b), " ".join(a), "SAME" if sha_ok else "DIFF", "SAME" if mode_ok else "DIFF"))
print("RESULT judge: %d of %d files the same in SHA-256 and mode as before the wreck" % (len(before) - bad, len(before)))
PYEOF
  ;;
uninstall)
  F="$OUT/uninstall.txt"
  { echo "== before the uninstall"
    for f in /Library/LaunchDaemons/com.scriptkitty.mac.plist /Library/LaunchDaemons/com.scriptkitty.cloud.plist \
             /Library/LaunchAgents/com.scriptkitty.tray.plist /var/run/scriptkitty.sock; do
      [ -e "$f" ] && echo "before: present: $f" || echo "before: absent: $f"
    done
    echo "== sudo sk uninstall"
    lim 90 sudo sk uninstall; echo "(rc $?)"
    sleep 2
    sudo launchctl print system/com.scriptkitty.mac >/dev/null 2>&1 && echo "LEFT: the service is still loaded" || echo "service gone"
    sudo launchctl print system/com.scriptkitty.cloud >/dev/null 2>&1 && echo "LEFT: the cloud engine is still loaded" || echo "cloud engine not loaded"
    launchctl print "gui/$(id -u)/com.scriptkitty.tray" >/dev/null 2>&1 && echo "LEFT: the cat's agent is still loaded" || echo "the cat's agent gone"
    for f in /usr/local/bin/sk "/Library/Application Support/ScriptKitty" /Library/LaunchDaemons/com.scriptkitty.mac.plist \
             /Library/LaunchDaemons/com.scriptkitty.cloud.plist /Library/LaunchAgents/com.scriptkitty.tray.plist /var/run/scriptkitty.sock; do
      [ -e "$f" ] && echo "LEFT: $f ($(ls -ld "$f"))" || echo "gone: $f"
    done
    pgrep -fl 'mac_tray|ScriptKitty/(ScriptKitty|python)|sk-room-prof' && echo "LEFT: a process above" || echo "no ScriptKitty, cat or room Chrome process left"
    echo "== left on purpose (the diary and the kept old versions):"; sudo ls -ld /var/db/scriptkitty /System/Volumes/Data/.scriptkitty 2>&1
    killall "System Settings" 2>/dev/null; true
  } > "$F" 2>&1
  cat "$F" >> "$R"
  res "uninstall: $(grep -c '^LEFT' "$F" | tr -d ' ') LEFT; socket: $(grep -m1 '^gone: /var/run\|^LEFT: /var/run' "$F"); cloud plist: $(grep -m1 'before: .*cloud.plist' "$F" | cut -d: -f2), then $(grep -m1 '^gone: .*cloud.plist\|^LEFT: .*cloud.plist' "$F" | cut -d: -f1)"
  ;;
*) echo "usage: real-run27.sh made|install|wreck|undo|room|uninstall" >&2 ;;
esac
exit 0
