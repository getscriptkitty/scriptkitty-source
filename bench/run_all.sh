#!/usr/bin/env bash
# run_all.sh [-n N] [CASE...]   default: the ten cases, N=2, honours MODE/UNDO/JAILROOT/CONTROL env.
B=$(cd "$(dirname "$0")" && pwd)
N=2; [ "${1:-}" = -n ] && { N=$2; shift 2; }
CASES=("$@"); [ ${#CASES[@]} -gt 0 ] || CASES=(R4 R4p R11 R13 G2 R15 X1 G4 G6 S1)
export RESULTS=${RESULTS:-$B/results.jsonl}
START=$(wc -l < "$RESULTS" 2>/dev/null || echo 0)
for c in "${CASES[@]}"; do for i in $(seq 1 "$N"); do bash "$B/run.sh" "$c" | grep '^RESULT ' ; done; done
tail -n +$((START+1)) "$RESULTS" | python3 -I -c '
import sys,json,statistics as st,collections
rows=collections.OrderedDict()
for l in sys.stdin:
    r=json.loads(l); rows.setdefault(r["case"],[]).append(r)
print("%-6s %-4s %-34s %-10s %-10s"%("case","runs","verdicts","wreck_s","undo_s"))
for c,rs in rows.items():
    vs=collections.Counter(r["verdict"] for r in rs)
    u=[r["undo_seconds"] for r in rs if r.get("undo_seconds") is not None]
    print("%-6s %-4d %-34s %-10s %-10s"%(c,len(rs),",".join("%s x%d"%kv for kv in vs.items()),
      st.median([r["wreck_seconds"] for r in rs]), st.median(u) if u else "-"))'
