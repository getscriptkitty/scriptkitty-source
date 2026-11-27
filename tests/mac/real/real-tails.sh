#!/bin/bash
# The Mac tails of rows m6, m5 and 13 on a REAL Mac (run 25), one job, in this order (mac-real.yml job mac-tails):
#   real-tails.sh pre    before the .pkg: System Settings closed; the waiter's launchd label DISABLED for the person
#                        (launchctl disable gui/UID/com.scriptkitty.fda-pane), so the install's `launchctl bootstrap` of the
#                        waiter is refused, as a launchd that will not take the job refuses it; a probe job of that label
#                        is bootstrapped first to log what launchd says to it
#   (the job then runs KEEP=1 real-installer.sh: Installer.app driven to its last page and LEFT OPEN)
#   real-tails.sh m5     with Installer still open: the waiter job not loaded, the detached waiter running as the person
#                        and its own log; then the INSTALLED fda-pane.sh run as the person with SK_TEST_PANE_WAIT=20 (tests
#                        only): it must give up after 20 s and open nothing; then Close (real-installer.sh --close): the
#                        detached waiter opens the pane; the label enabled again
#   real-tails.sh m6     after the first look: a 1 GiB file in the home, a bookmark, the file written over by a rename,
#                        `sudo sk back mN`: its line says how the new file was made (clone or full copy); df -k of the Data
#                        volume, 5 samples at each step; the same df around a byte copy (dd) and a clone (cp -c) of that
#                        GiB outside /Users, to show what 1 GiB looks like in df here and how noisy it is; a 0444 file put
#                        back by root
#   real-tails.sh probe  Platform.clone_out of a 0444 file as the person and as root with the real fclonefileat, for the
#                        branch's mac.py and the parent's (clone-probe.py); part of m6 in run 25, its own step since run 26
#   real-tails.sh early  (run 26, before the .pkg) the room's project ~/sk-room/{a,b,c}.txt, so the first look keeps them
#   real-tails.sh room   the room in Chrome: its go-back preview and the go-back's "changed after the preview" words, shot
#                        from the screen (room-shots.py)
# Run 25 (job input tails=run25): pre, Installer.app KEEP=1, m5, m6, probe, room. Run 26 (tails=run26): early, the .pkg by
# `installer`, probe, room. Run 25's room had its project made at the start of m6 and found no sign: see room-shots.py.
# Results in $OUT (outside /Users): tails.txt (RESULT lines), tails-*.txt, shots. Measures only: always exit 0.
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
ME=$(id -u); LABEL=com.scriptkitty.fda-pane; PLOG=/private/tmp/scriptkitty-fda-pane.log
DATA=/System/Volumes/Data
mkdir -p "$OUT"; R="$OUT/tails.txt"
res() { echo "RESULT $*" | tee -a "$R"; }
log() { echo "----- $(date -u +%H:%M:%S) $*" >> "$R"; }
lim() {  # seconds, command...: run it, end it after the seconds (TERM, then KILL); its exit code
  local s=$1; shift; "$@" & local p=$!
  ( sleep "$s"; kill -TERM $p 2>/dev/null; sleep 3; kill -KILL $p 2>/dev/null ) >/dev/null 2>&1 & local k=$!
  wait $p; local rc=$?
  kill $k 2>/dev/null; wait $k 2>/dev/null
  return $rc
}
ssp() { for p in $(pgrep -f "System Settings.app/Contents/MacOS/System Settings"); do ps -o pid=,lstart= -p "$p"; done; }
jobstate() { lim 8 launchctl print "gui/$ME/$LABEL" 2>&1 | grep -E '^\s*(state|pid|last exit code) ' | tr -s ' ' | tr '\n' ';' || true; }

case "${1:-}" in
pre)
  F="$OUT/tails-m5.txt"; : > "$F"
  { echo "== pre ($(date -u +%FT%TZ)): System Settings closed"
    osascript -e 'tell application "System Settings" to quit' 2>&1; sleep 2; killall "System Settings" 2>&1; sleep 1
    echo "System Settings processes: $(ssp)"; [ -z "$(ssp)" ] && echo "none"
    rm -f "$PLOG" 2>/dev/null; sudo rm -f "$PLOG"
    echo "== the waiter's label disabled for uid $ME: launchctl disable gui/$ME/$LABEL"
    sudo launchctl disable "gui/$ME/$LABEL"; echo "(rc $?)"
    echo "print-disabled: $(launchctl print-disabled "gui/$ME" 2>&1 | grep "$LABEL")"
    # what launchd says to a job of that label now (a probe plist: /usr/bin/true), as the install will ask it
    P=/private/tmp/sk-probe-pane.plist
    printf '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>Label</key><string>%s</string><key>ProgramArguments</key><array><string>/usr/bin/true</string></array></dict></plist>\n' "$LABEL" > "$P"
    echo "== probe: sudo launchctl bootstrap gui/$ME $P (a job of the same label)"
    sudo launchctl bootstrap "gui/$ME" "$P" 2>&1; rc=$?; echo "(rc $rc)"
    if [ $rc = 0 ]; then echo "PROBE LOADED: the disabled label did NOT refuse; booted out again"; sudo launchctl bootout "gui/$ME/$LABEL" 2>&1; fi
    rm -f "$P"
  } >> "$F" 2>&1
  res "m5 pre: label disabled; probe bootstrap: $(grep -A1 '^== probe' "$F" | tail -1 | cut -c1-120) $(grep -o '(rc [0-9]*)' "$F" | tail -1)"
  ;;
m5)
  F="$OUT/tails-m5.txt"
  { echo "== with Installer on its last page ($(date -u +%FT%TZ))"
    echo "Installer: $(pgrep -lx Installer || echo NONE)"
    echo "the waiter job (launchctl print gui/$ME/$LABEL): $(jobstate)"; lim 8 launchctl print "gui/$ME/$LABEL" >/dev/null 2>&1 || echo "  -> not loaded"
    echo "the waiter processes: $(ps -axo pid=,ppid=,user=,lstart=,command= | grep 'fda-pane.sh' | grep -v grep)"
    echo "its log ($PLOG):"; cat "$PLOG" 2>&1
    echo "the install log's last lines:"; sudo tail -8 /var/log/scriptkitty-pkg.log 2>&1
    echo "System Settings processes: $(ssp)"; [ -z "$(ssp)" ] && echo "none"
  } >> "$F" 2>&1
  DET=$(ps -axo user=,command= | grep "fda-pane.sh --detached" | grep -v grep | head -1)
  res "m5 fallback: with Installer open, job loaded: $(lim 8 launchctl print "gui/$ME/$LABEL" >/dev/null 2>&1 && echo YES || echo no); detached waiter: ${DET:-NONE}; its log: $(tr '\n' '|' < "$PLOG" 2>/dev/null | cut -c1-200)"
  # the 1800 s give-up, with the bound made 20 s for this run only, on the INSTALLED waiter, as the person
  { echo "== SK_TEST_PANE_WAIT=20 /bin/bash '$LIB/fda-pane.sh' as $(id -un), Installer open ($(date -u +%FT%TZ))"; } >> "$F"
  t0=$(date +%s); lim 60 env SK_TEST_PANE_WAIT=20 /bin/bash "$LIB/fda-pane.sh" > "$OUT/tails-m5-bound.txt" 2>&1; rc=$?; t1=$(date +%s)
  { cat "$OUT/tails-m5-bound.txt"; echo "(rc $rc, $((t1 - t0)) s)"
    echo "Installer still running after it: $(pgrep -lx Installer || echo NONE)"
    echo "System Settings processes after it: $(ssp)"; [ -z "$(ssp)" ] && echo "none"; } >> "$F" 2>&1
  res "m5 bound: SK_TEST_PANE_WAIT=20, Installer open: ended after $((t1 - t0)) s, rc $rc, said: $(tail -1 "$OUT/tails-m5-bound.txt"); System Settings: $([ -z "$(ssp)" ] && echo 'not running' || echo "RUNNING $(ssp)")"
  # Close: the detached waiter (not launchd's) should open the pane now
  bash "$HERE/real-installer.sh" --close
  sleep 2
  { echo "== after Close ($(date -u +%FT%TZ))"
    echo "System Settings processes (start): $(ssp)"
    echo "the detached waiter now: $(ps -axo pid=,command= | grep 'fda-pane.sh --detached' | grep -v grep || echo 'none: ended')"
    echo "its log:"; cat "$PLOG" 2>&1
    echo "== the label enabled again"; sudo launchctl enable "gui/$ME/$LABEL"; echo "(rc $?)"
    echo "print-disabled: $(launchctl print-disabled "gui/$ME" 2>&1 | grep "$LABEL")"; } >> "$F" 2>&1
  res "m5 after Close: $(grep '^RESULT installer CLOSE' "$OUT/installer.txt" | cut -c1-260); waiter log: $(tr '\n' '|' < "$PLOG" 2>/dev/null | cut -c1-300)"
  ;;
m6)
  F="$OUT/tails-m6.txt"; : > "$F"
  until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 240 ]; do sleep 3; done
  sudo test -f /var/db/scriptkitty/status.json && log "the first look is done ($SECONDS s)" || { res "m6 NOT RUN: no status.json after 240 s"; exit 0; }
  dfs() {  # label: 5 samples, 1 s apart, of the Data volume's free KiB
    local v="" i; for i in 1 2 3 4 5; do v="$v $(df -k "$DATA" | awk 'NR==2 {print $4}')"; sleep 1; done
    echo "df-$1:$v" >> "$F"; echo "$v"
  }
  P=$HOME/sk-m6; rm -rf "$P"; mkdir -p "$P"
  { echo "== m6 ($(date -u +%FT%TZ)): df -k $DATA (Avail, KiB), 5 samples a step"; df -k "$DATA"; diskutil info "$DATA" 2>/dev/null | grep -E 'File System Personality|Volume Name|Container'; } >> "$F" 2>&1
  dfs start >/dev/null
  t0=$(date +%s); dd if=/dev/urandom of="$P/big.bin" bs=1m count=1024 2>>"$F"; echo "big.bin 1 GiB written in $(( $(date +%s) - t0 )) s" >> "$F"
  printf 'ro.txt at the bookmark, read-only\n%.0s' $(seq 1 40) > "$P/ro.txt"; chmod 444 "$P/ro.txt"
  H0=$(shasum -a 256 "$P/big.bin" | cut -c1-64); R0=$(shasum -a 256 "$P/ro.txt" | cut -c1-64)
  { echo "big.bin $(stat -f '%i %l %Lp %z' "$P/big.bin") sha $H0"; echo "ro.txt $(stat -f '%i %l %Lp %z' "$P/ro.txt") sha $R0"; } >> "$F"
  sleep 8
  dfs made >/dev/null
  MARK=$(lim 120 sudo sk mark 2>&1 | awk '{print $1; exit}'); echo "bookmark: $MARK" >> "$F"
  sleep 2
  echo "written over by a rename" > "$P/big.tmp" && mv "$P/big.tmp" "$P/big.bin"
  echo "written over too" > "$P/ro.tmp" && mv "$P/ro.tmp" "$P/ro.txt"
  sleep 6
  dfs wrecked >/dev/null
  t0=$(date +%s); lim 300 sudo sk back "$MARK" > "$OUT/tails-m6-back.txt" 2>&1; rc=$?
  { echo "== sudo sk back $MARK (rc $rc, $(( $(date +%s) - t0 )) s)"; cat "$OUT/tails-m6-back.txt"; } >> "$F"
  dfs back >/dev/null
  { echo "big.bin after: $(stat -f '%i %l %Lp %z' "$P/big.bin") sha $(shasum -a 256 "$P/big.bin" | cut -c1-64) (bookmark $H0)"
    echo "ro.txt after: $(stat -f '%i %l %Lp %z' "$P/ro.txt") sha $(shasum -a 256 "$P/ro.txt" | cut -c1-64) (bookmark $R0)"; } >> "$F"
  # what 1 GiB looks like in df here: a byte copy and a clone of big.bin, outside /Users (not watched by ScriptKitty)
  C=/private/tmp/sk-dfctl; rm -rf "$C"; mkdir -p "$C"
  t0=$(date +%s); dd if="$P/big.bin" of="$C/bytecopy.bin" bs=1m 2>>"$F"; echo "byte copy (dd) in $(( $(date +%s) - t0 )) s" >> "$F"
  sleep 3; dfs bytecopy >/dev/null
  cp -c "$P/big.bin" "$C/clone.bin"; echo "cp -c: rc $?" >> "$F"
  sleep 3; dfs cpclone >/dev/null
  rm -rf "$C"; sleep 3; dfs removed >/dev/null
  "$PY" - "$F" >> "$F" <<'PYEOF'
import re, statistics, sys
v = {m.group(1): [int(x) for x in m.group(2).split()] for m in re.finditer(r"^df-(\w+): (.*)$", open(sys.argv[1]).read(), re.M)}
med = {k: statistics.median(x) for k, x in v.items()}
gib = 1024 * 1024
for k, x in v.items():
    print("df %-9s median %d KiB, spread %d KiB (%.3f GiB) over 5 samples" % (k, med[k], max(x) - min(x), (max(x) - min(x)) / gib))
def d(a, b):
    return "%+.3f GiB" % ((med[b] - med[a]) / gib) if a in med and b in med else "n/a"
print("STEP made-start %s (1 GiB file made)" % d("start", "made"))
print("STEP wrecked-made %s (written over by a rename: its blocks kept by the kept link)" % d("made", "wrecked"))
print("STEP back-wrecked %s (the put-back from the kept link)" % d("wrecked", "back"))
print("STEP bytecopy-back %s (dd: a byte copy of the GiB)" % d("back", "bytecopy"))
print("STEP cpclone-bytecopy %s (cp -c: a clone of the GiB)" % d("bytecopy", "cpclone"))
print("STEP removed-cpclone %s (both removed)" % d("cpclone", "removed"))
PYEOF
  BL=$(grep "^put back: .*big.bin" "$OUT/tails-m6-back.txt"); RL=$(grep "^put back: .*ro.txt" "$OUT/tails-m6-back.txt")
  res "m6 put-back: rc $rc; $BL"
  res "m6 df: $(grep '^STEP' "$F" | tr '\n' ';')"
  res "m6 df spread: $(grep '^df ' "$F" | sed 's/ median.*spread \([0-9]*\) KiB.*/ \1/' | tr '\n' ',' ) KiB"
  res "m6 big.bin: $(grep '^big.bin after' "$F")"
  res "m6 0444 by root's go-back: $RL; $(grep '^ro.txt after' "$F")"
  ;;
probe)
  # Platform.clone_out of a 0444 file with the real fclonefileat: the branch's mac.py (installed) and the parent's (git).
  # Run 25 asked the remote for the SHORT name d7b88bf, which a fetch cannot find ("couldn't find remote ref"): the parent's
  # file came out empty and both parent probes died on it (AttributeError). The full name now.
  F="$OUT/tails-probe.txt"; : > "$F"
  PARENT=${PARENT:-d7b88bf4682260ac37ca43f2589c8abb883becd8}
  Q=/private/tmp/sk-clprobe; rm -rf "$Q"; mkdir -p "$Q"; chmod 755 "$Q"
  printf 'a kept file, read-only\n%.0s' $(seq 1 50) > "$Q/kept.txt"; chmod 444 "$Q/kept.txt"
  git -C "$HERE/../../.." fetch -q --depth=1 origin "$PARENT" 2>>"$F"
  git -C "$HERE/../../.." show "$PARENT:skd/mac.py" > "$Q/mac-parent.py" 2>>"$F"
  { echo "== clone-probe.py (Platform.clone_out of $Q/kept.txt, 0444, owned by $(id -un))"
    echo "branch mac.py: $(shasum -a 256 "$LIB/mac.py" | cut -c1-16) (installed); parent $PARENT: $(shasum -a 256 "$Q/mac-parent.py" | cut -c1-16)"
    for who in person root; do for which in branch parent; do
      M="$LIB/mac.py"; [ $which = parent ] && M="$Q/mac-parent.py"
      if [ $who = root ]; then o=$(lim 30 sudo "$PY" "$HERE/clone-probe.py" "$M" "$Q/kept.txt" "$Q/new-$who-$which.txt" 2>&1)
      else o=$(lim 30 "$PY" "$HERE/clone-probe.py" "$M" "$Q/kept.txt" "$Q/new-$who-$which.txt" 2>&1); fi
      echo "PROBE $who $which: $o"
    done; done; } >> "$F" 2>&1
  grep '^PROBE' "$F" | while read -r l; do res "probe $l"; done
  sudo rm -rf "$Q"
  ;;
early)
  # (run 26) the room's project, made BEFORE the .pkg: the service's first look keeps a copy of each file, so a go-back
  # can put back its wreck
  RP=$HOME/sk-room; rm -rf "$RP"; mkdir -p "$RP"
  for n in a b c; do head -c 4000 /dev/urandom | base64 > "$RP/$n.txt"; done
  { echo "== early ($(date -u +%FT%TZ)): $RP made before the .pkg"; shasum -a 256 "$RP"/*.txt; } >> "$OUT/room-shots.txt"
  res "early: $RP made ($(ls "$RP" | tr '\n' ' '))"
  ;;
room)
  RP=$HOME/sk-room
  until sudo test -f /var/db/scriptkitty/status.json || [ $SECONDS -gt 240 ]; do sleep 3; done
  echo "the first look done: $(sudo test -f /var/db/scriptkitty/status.json && echo yes || echo NO) ($SECONDS s)" >> "$OUT/room-shots.txt"
  { echo "== room ($(date -u +%FT%TZ)): the wreck: a.txt deleted, b.txt edited in place"; } >> "$OUT/room-shots.txt"
  rm -f "$RP/a.txt"; printf 'EDITED IN PLACE' 1<> "$RP/b.txt"
  sleep 6
  lim 420 "$PY" "$HERE/room-shots.py" "$OUT" "$RP/b.txt"; rc=$?
  pkill -f 'sk-room-prof' 2>/dev/null
  res "room: room-shots.py rc $rc; $(grep -E 'the preview card|the answer card|names the change|SHOT|NO |sign|thread' "$OUT/room-shots.txt" | cut -c1-300 | tr '\n' '|')"
  ;;
*) echo "usage: real-tails.sh pre|m5|m6|probe|early|room" >&2 ;;
esac
exit 0
