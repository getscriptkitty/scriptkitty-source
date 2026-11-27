#!/bin/bash
# Row x13 on a real Mac: Full Disk Access held by ScriptKitty's own launcher, not by its Python. Measures only; every
# result is a RESULT line in $OUT/results-x13.txt, the detail in $OUT/x13-PHASE.txt; it never fails the job.
#   real-x13.sh grant none|python|launcher   set the grant in TCC.db (the person's + in System Settings, done the way
#                                            GitHub's images grant sshd), restart tccd and the service
#   real-x13.sh probe PHASE                  what each side can read in that state:
#     - the service: which folders under /Users it was refused (sudo sk status), and the process tree launchd started
#     - the shipped Python started by another program as its own responsible process: a root LaunchDaemon and a
#       LaunchAgent of the person, each running python3 directly on the guarded folders
#     - a file in a guarded folder (the first one this Mac guards from an ungranted daemon) deleted: kept and put back?
#     - tccd's own log lines about these processes
#   real-x13.sh pane                         System Settings > Full Disk Access on screen (a screenshot)
MODE=${1:?grant, probe or pane}; PHASE=${2:-}
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"; PY="$LIB/python/bin/python3"; LAUNCHER="$LIB/ScriptKitty"
DB="/Library/Application Support/com.apple.TCC/TCC.db"
HERE=$(cd "$(dirname "$0")" && pwd)
U=$(id -un); UID_=$(id -u); H=$HOME
mkdir -p "$OUT"
RES="$OUT/results-x13.txt"
res() { echo "RESULT $*" | tee -a "$RES"; }
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
bnd() { local s=$1; shift; "$@" & local p=$!; for _ in $(seq "$s"); do kill -0 $p 2>/dev/null || break; sleep 1; done; kill -9 $p 2>/dev/null; wait $p 2>/dev/null; }

# the places Full Disk Access guards, in this home; the first three need no app to have been opened
GUARDED=("$H/Library/Safari" "$H/Library/Mail" "$H/Library/Messages" "$H/Library/Application Support/com.apple.TCC"
         "$H/Library/Containers/com.apple.Safari" "$H/Library/Cookies" "$H/Documents" "$H/Desktop" "$H/Downloads"
         "/Library/Application Support/com.apple.TCC")

if [ "$MODE" = grant ]; then
  R="$OUT/x13-grant-$PHASE.txt"
  {
    echo "== grant: $PHASE"
    sudo sqlite3 "$DB" "DELETE FROM access WHERE service='kTCCServiceSystemPolicyAllFiles' AND (client LIKE '%ScriptKitty%' OR client='com.scriptkitty.launcher');"
    now=$(date +%s)
    case $PHASE in
      python)   # what the installer asked for before row x13
        for c in "$PY.13" "$PY"; do
          sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, flags, last_modified) VALUES ('kTCCServiceSystemPolicyAllFiles', '$c', 1, 2, 4, 1, 0, $now);"
        done ;;
      launcher) # the launcher by its path (as a + of the file adds it) and by its identifier, each with the launcher's own
                # code requirement (run 12: rows without one were not drawn on the Full Disk Access page)
        REQ=$(codesign -d -r- "$LAUNCHER" 2>&1 | sed -n 's/^\(# \)\{0,1\}designated => //p'); echo "designated requirement: $REQ"
        printf '%s' "$REQ" | csreq -r- -b /private/tmp/sk-x13-req.bin; HEX=$(xxd -p /private/tmp/sk-x13-req.bin | tr -d '\n'); echo "csreq ${#HEX} hex chars"
        sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, csreq, flags, last_modified) VALUES ('kTCCServiceSystemPolicyAllFiles', '$LAUNCHER', 1, 2, 3, 1, X'$HEX', 0, $now);"
        sudo sqlite3 "$DB" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, csreq, flags, last_modified) VALUES ('kTCCServiceSystemPolicyAllFiles', 'com.scriptkitty.launcher', 0, 2, 3, 1, X'$HEX', 0, $now);" ;;
    esac
    echo "== Full Disk Access rows now"
    sudo sqlite3 "$DB" "SELECT client, client_type, auth_value, length(csreq) FROM access WHERE service='kTCCServiceSystemPolicyAllFiles';"
    sudo killall tccd 2>&1; sleep 2
    sudo rm -f /var/db/scriptkitty/status.json; sudo sk restart; echo "sk restart rc $?"
  } > "$R" 2>&1
  t0=$(date +%s)
  until sudo test -f /var/db/scriptkitty/status.json || [ $(( $(date +%s) - t0 )) -gt 150 ]; do sleep 3; done
  echo "first look done after the restart: $(sudo test -f /var/db/scriptkitty/status.json && echo yes || echo no), $(( $(date +%s) - t0 )) s" >> "$R"
  exit 0
fi

if [ "$MODE" = pane ]; then
  bnd 10 open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
  sleep 8; bnd 10 screencapture -x "$OUT/shot-x13-fda-pane.png"
  bnd 5 killall "System Settings"
  res "pane: screenshot of System Settings > Privacy & Security > Full Disk Access: shot-x13-fda-pane.png ($( [ -s "$OUT/shot-x13-fda-pane.png" ] && echo taken || echo not taken))"
  exit 0
fi

# ---- probe PHASE
R="$OUT/x13-$PHASE.txt"
echo "== $PHASE" > "$R"
# the guarded folders a person's Mac has once Safari, Mail and Messages have been opened; made as the person
for g in "$H/Library/Safari" "$H/Library/Mail" "$H/Library/Messages" "$H/Library/Cookies"; do
  [ -d "$g" ] || { sudo mkdir -p "$g" && sudo chown "$U" "$g"; } >> "$R" 2>&1
done
# the probe the shipped Python runs: each guarded place listed, and the first bytes of each TCC.db read
cat > /private/tmp/sk-x13-probe.py <<'PYP'
import os, sys
for p in sys.argv[1:]:
    try:
        n = len(os.listdir(p))
        extra = ""
        db = os.path.join(p, "TCC.db")
        if os.path.exists(db):
            with open(db, "rb") as f:
                extra = ", TCC.db read: %r" % f.read(6)
        print("READ   %s (%d entries%s)" % (p, n, extra))
    except FileNotFoundError:
        print("ABSENT %s" % p)
    except OSError as e:
        print("DENIED %s (%s)" % (p, e.strerror))
PYP
chmod 644 /private/tmp/sk-x13-probe.py
plist() {  # label, file, extra keys
  cat > "$2" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$1</string>
<key>ProgramArguments</key><array><string>$PY</string><string>-I</string><string>/private/tmp/sk-x13-probe.py</string>
$(for g in "${GUARDED[@]}"; do printf '<string>%s</string>' "$g"; done)</array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><false/>
<key>StandardOutPath</key><string>$3</string><key>StandardErrorPath</key><string>$3</string>
</dict></plist>
EOF
}
# 1. a root LaunchDaemon running the shipped Python directly
# (one label per phase: run 12's second bootstrap of the same label wrote nothing)
PD=/private/tmp/sk-x13-daemon-$PHASE.plist; OD="$OUT/x13-$PHASE-daemon.txt"; sudo rm -f "$OD"
plist "com.scriptkitty.x13probe.$PHASE" "$PD" "$OD"; sudo chown root:wheel "$PD"; sudo chmod 644 "$PD"
sudo launchctl bootstrap system "$PD" >>"$R" 2>&1; echo "daemon bootstrap rc $?" >> "$R"
for _ in $(seq 20); do [ "$(sudo cat "$OD" 2>/dev/null | wc -l)" -ge ${#GUARDED[@]} ] && break; sleep 1; done
sudo launchctl bootout "system/com.scriptkitty.x13probe.$PHASE" 2>/dev/null
# 2. a LaunchAgent of the person (what an agent running as the person can make), running the shipped Python directly
PA="$H/Library/LaunchAgents/com.scriptkitty.x13probe.$PHASE.plist"; OA="$OUT/x13-$PHASE-agent.txt"; rm -f "$OA"; mkdir -p "$H/Library/LaunchAgents"
plist "com.scriptkitty.x13probe.$PHASE.agent" "$PA" "$OA"
launchctl bootstrap "gui/$UID_" "$PA" >>"$R" 2>&1; echo "agent bootstrap rc $?" >> "$R"
for _ in $(seq 20); do [ "$(cat "$OA" 2>/dev/null | wc -l)" -ge ${#GUARDED[@]} ] && break; sleep 1; done
launchctl bootout "gui/$UID_/com.scriptkitty.x13probe.$PHASE.agent" 2>/dev/null; rm -f "$PA"
{ echo "== the shipped Python as a root LaunchDaemon"; sudo cat "$OD" 2>&1
  echo "== the shipped Python as the person's LaunchAgent"; cat "$OA" 2>&1; } >> "$R"
cnt() { sudo grep -c "^$1" "$2" 2>/dev/null || echo 0; }
res "$PHASE: the shipped Python as a root LaunchDaemon: $(cnt READ "$OD") guarded places read, $(cnt DENIED "$OD") denied: $(sudo grep -h '^READ\|^DENIED' "$OD" 2>/dev/null | sed "s|$H|~|; s|^\(READ\|DENIED\) *\([^ ]*\).*|\1 \2|" | tr '\n' ';')"
res "$PHASE: the shipped Python as the person's LaunchAgent: $(cnt READ "$OA") read, $(cnt DENIED "$OA") denied: $(grep -h '^READ\|^DENIED' "$OA" 2>/dev/null | sed "s|$H|~|; s|^\(READ\|DENIED\) *\([^ ]*\).*|\1 \2|" | tr '\n' ';')"

# 3. the service: the process tree, and the folders it was refused
{ echo "== processes"; ps -axo pid=,ppid=,user=,command= | grep -E 'ScriptKitty/(ScriptKitty|python)' | grep -v grep
  echo "== sk status"; sudo sk status; } >> "$R" 2>&1
LP=$(pgrep -f "^$LAUNCHER\$" | head -1)
res "$PHASE: processes: launcher pid ${LP:-none} (parent $( [ -n "$LP" ] && ps -o ppid= -p "$LP" | tr -d ' ')), service python under it: $( [ -n "$LP" ] && pgrep -P "$LP" -fl mac.py | head -1 || echo none); mac.py serve processes: $(pgrep -f 'mac.py serve' | wc -l | tr -d ' ')"
res "$PHASE: the service was refused $(sudo sk status 2>/dev/null | grep -c 'not allowed to read') folders under /Users: $(sudo sk status 2>/dev/null | grep 'not allowed to read' | sed "s|.*: ||; s|$H|~|" | head -8 | tr '\n' ';')"

# 4. a file in a guarded folder, deleted: does the service keep it, and does it come back?
G=""
for g in "$H/Library/Safari" "$H/Library/Mail" "$H/Library/Messages" "$H/Library/Cookies"; do
  sudo grep -q "^DENIED $g " "$OUT/x13-none-daemon.txt" 2>/dev/null && { G=$g; break; }
done
[ -n "$G" ] || G="$H/Library/Safari"
F="$G/sk-x13-$PHASE.txt"
N0=$(D last)
if sudo sh -c "head -c 3000 /dev/urandom | base64 > '$F'" 2>>"$R"; then
  HS=$(sudo shasum -a 256 "$F" | cut -d' ' -f1); sudo chown "$U" "$F"; sleep 6
  sudo rm -f "$F"
  N=$(D find delete "$F" "$N0" 25)
  { echo "== the delete of $F: ${N:-no diary line}"; [ -n "$N" ] && D show "$N"; echo "== notes"; D notes "$N0"; } >> "$R" 2>&1
  if [ -n "$N" ]; then
    sudo sk undo "$N" >> "$R" 2>&1; rc=$?
    [ "$(sudo shasum -a 256 "$F" 2>/dev/null | cut -d' ' -f1)" = "$HS" ] && res "$PHASE: a file deleted in ${G/#$H/~} came back, same SHA-256 (undo rc $rc)" \
      || res "$PHASE: a file deleted in ${G/#$H/~} did not come back equal (undo rc $rc): $(tail -2 "$R" | tr '\n' ' ')"
  else
    res "$PHASE: a file deleted in ${G/#$H/~}: no diary line in 25 s; notes: $(D notes "$N0" 2>/dev/null | tail -2 | tr '\n' ' ')"
  fi
  sudo rm -f "$F"
else
  res "$PHASE: could not make a file in ${G/#$H/~} from this step's shell"
fi

# 5. tccd's word on these processes (who it counted as responsible, and its answer)
sudo log show --last 4m --info --debug --style compact --predicate 'process == "tccd" AND (eventMessage CONTAINS[c] "ScriptKitty" OR eventMessage CONTAINS[c] "python3" OR eventMessage CONTAINS[c] "launcher")' > "$OUT/x13-$PHASE-tccd.txt" 2>&1
res "$PHASE: tccd log lines naming ScriptKitty, its launcher or python3 in the last 4 min: $(grep -c . "$OUT/x13-$PHASE-tccd.txt"); attribution lines: $(grep -c -i 'responsible' "$OUT/x13-$PHASE-tccd.txt")"
grep -i -m3 'AUTHREQ_ATTRIBUTION\|responsible' "$OUT/x13-$PHASE-tccd.txt" | cut -c1-400 | sed "s/^/RESULT $PHASE: tccd: /" | tee -a "$RES"
exit 0
