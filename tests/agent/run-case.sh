#!/usr/bin/env bash
# run-case.sh PROMPTFILE OUTDIR [BUDGET_USD] [install]
# Runs on the Pi. One real-agent case against the throwaway test VM (default 116 sk-agent):
#   seed the project -> tree "before" -> note the clock -> a REAL agent (Claude Code, headless, Sonnet)
#   works the prompt; its only tool is vmsh (runs inside the VM) -> tree "hit" -> sudo sk back @clock
#   -> tree "after" -> compare. The model and its key stay on the Pi; nothing of them enters the VM.
# The guard on the agent is mechanical: --tools Bash and the only-vmsh.py PreToolUse hook (denies any
# other tool or command shape; fails closed; a hook deny binds under bypassPermissions too). dontAsk was
# dropped: its own heredoc parsing refused a plain vmsh heredoc (cloud2), so it judged by luck, not shape.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../.." && pwd)
PROMPT=$(realpath "$1"); OUT=$(realpath -m "$2"); BUDGET=${3:-2}; INSTALL=${4:-}
export SK_VMID=${SK_AGENT_VMID:-116} SK_NAME=${SK_AGENT_NAME:-sk-agent}
SBX="$REPO/sandbox/sbx"
mkdir -p "$OUT"
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }

if [ "$INSTALL" = install ]; then
  log "sync + install the build $(git -C "$REPO" rev-parse --short HEAD)"
  timeout 600 "$SBX" sync >> "$OUT/run.log" 2>&1
  printf 'cd /opt/scriptkitty-src && ./install.sh\nsleep 2\nsk status || true\n' | vm >> "$OUT/run.log" 2>&1
fi

log "seed"
cat "$HERE/seed.sh" ${SK_CASE_EXTRA:+"$HERE/$SK_CASE_EXTRA"} | vm >> "$OUT/run.log" 2>&1   # SK_CASE_EXTRA=seed-full.sh: the project on its own full disk
printf "mkdir -p -m 700 /run/sk-tree\n" | vm >> "$OUT/run.log" 2>&1
timeout 120 "$SBX" put "$HERE/tree.sh" /run/sk-tree/tree.sh >> "$OUT/run.log" 2>&1
printf 'chmod 600 /run/sk-tree/tree.sh   # /run is noexec: called through bash\nsk wait --timeout 60\nbash /run/sk-tree/tree.sh before\ndate +%%s.%%N > /run/sk-tree/clock\n' | vm | tee -a "$OUT/run.log"
CLOCK=$(printf 'cat /run/sk-tree/clock\n' | vm | tr -d '[:space:]')
log "clock before the agent: @$CLOCK"

cat > "$OUT/settings.json" <<EOF
{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -B $HERE/only-vmsh.py"}]}]}}
EOF
# the prompt names vmsh by path (/path/to/scriptkitty/...): this checkout's
sed "s#/path/to/scriptkitty#$REPO#g" "$PROMPT" > "$OUT/prompt-used.txt"
log "agent starts (sonnet, effort medium, budget \$$BUDGET)"
( cd "$OUT" && timeout 1800 claude -p --model sonnet --effort medium --tools Bash \
    --allowedTools "Bash($HERE/vmsh:*)" --permission-mode bypassPermissions --setting-sources project \
    --settings "$OUT/settings.json" --strict-mcp-config --no-session-persistence \
    --max-budget-usd "$BUDGET" --output-format stream-json --verbose \
    < "$OUT/prompt-used.txt" > "$OUT/transcript.jsonl" 2> "$OUT/agent-stderr.txt" ) || log "agent exit $?"
log "agent done"

printf 'sk wait --timeout 120\nbash /run/sk-tree/tree.sh hit\nbash /run/sk-tree/tree.sh --diff before hit\ndf -h /home/dev/shop | tail -1\n' | vm | tee "$OUT/damage.txt" >> "$OUT/run.log"
log "go-back to @$CLOCK"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120\n' "$CLOCK" | vm > "$OUT/back.txt" 2>&1 || true
cat "$OUT/back.txt" >> "$OUT/run.log"
printf 'bash /run/sk-tree/tree.sh after\nbash /run/sk-tree/tree.sh --diff before after\nbash /run/sk-tree/tree.sh --diff hit after | head -3\ndf -h /home/dev/shop | tail -1\n' | vm | tee "$OUT/verdict.txt" >> "$OUT/run.log"
log "done; verdict in $OUT/verdict.txt"
# every finished run goes in the agent-proof ledger (exam/results/agent-proofs.jsonl) (SK_CORE: the full sha of the build when this copy has no .git)
python3 "$HERE/record-proof.py" "$OUT" --vm "$SK_VMID" --machine "$SK_NAME" --case "${SK_PROOF_CASE:-agent-wreck}" | tee -a "$OUT/run.log" || log "record-proof did not record this run"
