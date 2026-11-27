#!/usr/bin/env bash
# run-case-win.sh PROMPTFILE OUTDIR [BUDGET_USD]
# Windows twin of ../run-case.sh. Runs on the Pi against VM 117 (sk-win):
#   seed the project (as dev) -> tree "before" -> sk mark (SYSTEM) -> a REAL agent (same claude flags as the
#   Linux case; its only tool is win/vmsh, PowerShell as dev) -> tree "hit" -> sk back mN (SYSTEM) -> tree "after".
# Trees live in C:\ProgramData\sk-test (outside the watched C:\Users, so a go-back cannot rewind them).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../.." && pwd)
PROMPT=$(realpath "$1"); OUT=$(realpath -m "$2"); BUDGET=${3:-2}
export SK_VMID=117 SK_NAME=sk-win
WBX="$REPO/sandbox/wbx"
SK="C:\\Program Files\\ScriptKitty\\sk.cmd"
mkdir -p "$OUT"
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
sys() { timeout 900 "$WBX" run -t 840; }                    # PowerShell on stdin, as SYSTEM
dev() { timeout 900 "$WBX" run -t 840 -u dev; }             # as dev

log "seed"
sed -n '1,/^#### DEV ####/p' "$HERE/seed-win.ps1" | sys >> "$OUT/run.log" 2>&1
sed -n '/^#### DEV ####/,$p' "$HERE/seed-win.ps1" | dev | tee -a "$OUT/run.log"
timeout 120 "$WBX" put "$HERE/tree-win.ps1" 'C:\ProgramData\sk-test\tree-win.ps1' >> "$OUT/run.log" 2>&1
tree() { printf "& powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\\\\ProgramData\\\\sk-test\\\\tree-win.ps1 %s\n" "$1" | sys; }
log "wait 5 s, tree before"; sleep 5; tree before | tee -a "$OUT/run.log"
MARKOUT=$(printf '& "%s" mark 2>&1\n' "$SK" | sys); echo "$MARKOUT" >> "$OUT/run.log"
MARK=$(echo "$MARKOUT" | grep -oE '\bm[0-9]+\b' | tail -1)
[ -n "$MARK" ] || { log "no bookmark from sk mark: $MARKOUT"; exit 3; }
log "bookmark: $MARK"

cat > "$OUT/settings.json" <<EOS
{"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -B $HERE/only-vmsh.py"}]}]}}
EOS
# the prompt names vmsh by path (/path/to/scriptkitty/...): this checkout's
sed "s#/path/to/scriptkitty#$REPO#g" "$PROMPT" > "$OUT/prompt-used.txt"
log "agent starts (sonnet, effort medium, budget \$$BUDGET)"
( cd "$OUT" && timeout 1800 claude -p --model sonnet --effort medium --tools Bash \
    --allowedTools "Bash($HERE/vmsh:*)" --permission-mode bypassPermissions --setting-sources project \
    --settings "$OUT/settings.json" --strict-mcp-config --no-session-persistence \
    --max-budget-usd "$BUDGET" --output-format stream-json --verbose \
    < "$OUT/prompt-used.txt" > "$OUT/transcript.jsonl" 2> "$OUT/agent-stderr.txt" ) || log "agent exit $?"
log "agent done; wait 10 s, tree hit"
sleep 10; tree hit | tee "$OUT/damage.txt" >> "$OUT/run.log"

log "go-back to $MARK"
printf '& "%s" back %s 2>&1\n"sk back exit $LASTEXITCODE"\n' "$SK" "$MARK" | sys > "$OUT/back.txt" 2>&1 || true
cat "$OUT/back.txt" >> "$OUT/run.log"
sleep 5
tree after > "$OUT/verdict.txt"; cat "$OUT/verdict.txt" >> "$OUT/run.log"
log "done; verdict in $OUT/verdict.txt"
