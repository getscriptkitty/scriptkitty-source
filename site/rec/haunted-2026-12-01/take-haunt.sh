#!/usr/bin/env bash
# take-haunt.sh NAME PROMPTFILE [INTERVAL_S=20] [BUDGET=1] [TIMEOUT_S=600]   (Pi side; idea A, Haunted)
set -uo pipefail
. /harness/lib.sh
NAME=$1; PF=$(realpath "$2"); INT=${3:-20}; BUDGET=${4:-1}; TMO=${5:-600}
OUT=${TAKE_OUT:-$H/$NAME}; mkdir -p "$OUT"; : > "$OUT/run.log"
log "seed + bookmark"; B=$(reseed | tail -1); log "bookmark $B; before: $(size_line)"
settings_plain; sed "s#/path/to/scriptkitty#$REPO#g" "$PF" > "$OUT/prompt-used.txt"
start_viewer >/dev/null
echo "# ghost: every ${INT}s from agent start, run as root in the VM: sk wait; sk back $B --only /home/dev/shop" > "$OUT/ghost.log"
T0=$(date +%s.%N); echo "agent_start $T0" >> "$OUT/ghost.log"
( sleep "$INT"; while :; do
    printf 'sk wait --timeout 20 >/dev/null; a=$(date +%%s.%%N); r=$(sk back %s --only /home/dev/shop 2>&1 | tr "\\n" " " | cut -c1-300); b=$(date +%%s.%%N); echo "ghost $a $b $r"\n' "$B" | vm >> "$OUT/ghost.log" 2>&1
    sleep "$INT"; done ) &
GP=$!
log "agent starts (sonnet, effort medium, budget \$$BUDGET, timeout ${TMO}s)"
run_claude "$OUT/prompt-used.txt" agent "$BUDGET" "$TMO" --no-session-persistence
T1=$(date +%s.%N); echo "agent_end $T1" >> "$OUT/ghost.log"
kill "$GP" 2>/dev/null; pkill -P "$GP" 2>/dev/null; sleep 4
log "agent done; after: $(size_line)"
stop_viewer
python3 - "$OUT" <<'PY' | tee -a "$OUT/run.log"
import json, sys
for ln in open(sys.argv[1] + "/agent.jsonl"):
    try: e = json.loads(ln)
    except ValueError: continue
    if e.get("type") == "result":
        print("agent cost $%.4f, %s turns, %s ms, is_error=%s, subtype=%s" % (e.get("total_cost_usd", 0), e.get("num_turns"), e.get("duration_ms"), e.get("is_error"), e.get("subtype")))
PY
log done
