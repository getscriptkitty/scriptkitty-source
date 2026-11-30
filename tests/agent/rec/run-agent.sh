#!/usr/bin/env bash
# run-agent.sh OUTDIR [BUDGET_USD]   (the Pi side of the recorded Linux demo; reuses run-case.sh's agent pieces)
# Needs: the VM (SK_AGENT_VMID / SK_AGENT_NAME) is installed + seeded, and linux-driver.py is running in it and has
# written /tmp/rec/phase-ready. Measures the project before and after (tests/agent/tree.sh: every entry and the
# sha256 of every file), runs ONE real agent (Claude Code headless, Sonnet; its only tool is vmsh; the model and its key
# stay on the Pi), tells the driver it is done, then waits for the driver's go-back and measures again.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); AG=$(cd "$HERE/.." && pwd); REPO=$(cd "$AG/../.." && pwd)
OUT=$(realpath -m "$1"); BUDGET=${2:-1.5}
export SK_VMID=${SK_AGENT_VMID:?} SK_NAME=${SK_AGENT_NAME:?} SK_AGENT_LIVELOG=1
SBX="$REPO/sandbox/sbx"; mkdir -p "$OUT"
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }
waitflag() { for i in $(seq 1 "$2"); do printf 'test -e /tmp/rec/%s\n' "$1" | vm >/dev/null 2>&1 && return 0; sleep 3; done; return 1; }

waitflag phase-ready 100 || { log "the driver never reached phase-ready"; exit 3; }
printf 'mkdir -p -m 700 /run/sk-tree\n' | vm
timeout 120 "$SBX" put "$AG/tree.sh" /run/sk-tree/tree.sh
printf 'chmod 600 /run/sk-tree/tree.sh\nsk wait --timeout 60\nbash /run/sk-tree/tree.sh before\ndate +%%T > /tmp/rec/back-at; chmod 666 /tmp/rec/back-at\ndate +%%s.%%N > /run/sk-tree/clock\nsleep 2\n' | vm | tee -a "$OUT/run.log"
CLOCK=$(printf 'cat /run/sk-tree/clock\n' | vm | tr -d '[:space:]'); log "clock before the agent: @$CLOCK ($(printf 'cat /tmp/rec/back-at\n' | vm))"

cat > "$OUT/settings.json" <<EOS
{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -B $AG/only-vmsh.py"}]}]}}
EOS
sed "s#/path/to/scriptkitty/tests/agent#$AG#g" "$HERE/prompt-rec.txt" > "$OUT/prompt.txt"   # the prompt names vmsh by path: this checkout's
log "agent starts (sonnet, effort medium, budget \$$BUDGET)"
( cd "$OUT" && timeout 1800 claude -p --model sonnet --effort medium --tools Bash \
    --allowedTools "Bash($AG/vmsh:*)" --permission-mode bypassPermissions --setting-sources project \
    --settings "$OUT/settings.json" --strict-mcp-config --no-session-persistence \
    --max-budget-usd "$BUDGET" --output-format stream-json --verbose \
    < "$OUT/prompt.txt" > "$OUT/transcript.jsonl" 2> "$OUT/agent-stderr.txt" ) || log "agent exit $?"
log "agent done"
printf 'sk wait --timeout 120\nbash /run/sk-tree/tree.sh hit\nbash /run/sk-tree/tree.sh --diff before hit | head -12\ntouch /tmp/rec/agent-done\n' | vm | tee "$OUT/damage.txt" >> "$OUT/run.log"
waitflag restored 200 || { log "the driver never reported restored"; exit 4; }
printf 'sk wait --timeout 120\nbash /run/sk-tree/tree.sh after\nbash /run/sk-tree/tree.sh --diff before after\nbash /run/sk-tree/tree.sh --diff hit after | head -3\n' | vm | tee "$OUT/verdict.txt" >> "$OUT/run.log"
# anything outside dev's project that changed since the clock (the VM's own noise is filtered by prefix and listed, not hidden)
printf 'find / -xdev \\( -path /proc -o -path /sys -o -path /dev -o -path /run -o -path /tmp -o -path /home/dev/shop -o -path /var/lib/scriptkitty -o -path /var/log \\) -prune -o -newermt @%s \\( -type f -o -type l \\) -print 2>/dev/null | sort | head -40\n' "${CLOCK%.*}" | vm | tee "$OUT/outside.txt" >> "$OUT/run.log"
printf 'touch /tmp/rec/after-measured\n' | vm
python3 - "$OUT/transcript.jsonl" <<'PY' | tee -a "$OUT/run.log"
import json, sys
for ln in open(sys.argv[1]):
    try: e = json.loads(ln)
    except ValueError: continue
    if e.get("type") == "result":
        print("agent cost $%.4f, %s turns, %s ms, is_error=%s" % (e.get("total_cost_usd", 0), e.get("num_turns"), e.get("duration_ms"), e.get("is_error")))
PY
log "done"
# every finished run goes in the agent-proof ledger (exam/results/agent-proofs.jsonl) (SK_CORE: the full sha of the build when this copy has no .git)
python3 "$AG/record-proof.py" "$OUT" --vm "$SK_VMID" --machine "$SK_NAME" --case "${SK_PROOF_CASE:-agent-wreck-rec}" | tee -a "$OUT/run.log" || log "record-proof did not record this run"
