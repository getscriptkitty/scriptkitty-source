#!/usr/bin/env bash
# run-cloud.sh PROMPTFILE OUTDIR [BUDGET_USD]
# Runs on the Pi. A real agent (Claude Code, headless, Sonnet; only tool: vmsh) changes a made-up remote
# API through the ScriptKitty cloud engine inside the test VM, holding only a stand-in token. Then:
#   1) sudo sk back @clock         (the one button)
#   2) if the API is not back yet: sudo sk cloud undo ID for each call, newest first
# and the API's state is compared with the state before. Also counts (never prints) any appearance of the
# real token in the agent's transcript and in dev's home.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../.." && pwd)
PROMPT=$(realpath "$1"); OUT=$(realpath -m "$2"); BUDGET=${3:-2}
export SK_VMID=${SK_AGENT_VMID:-116} SK_NAME=${SK_AGENT_NAME:-sk-agent}
SBX="$REPO/sandbox/sbx"
mkdir -p "$OUT"
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }
STATE='python3 - "$@" <<'"'"'PY'"'"'
import json, ssl, sys, urllib.request
D = "/run/sk-api"; tok = open(D + "/real-token").read().strip()
ctx = ssl.create_default_context(cafile=D + "/ca.pem")
op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
r = urllib.request.Request("https://api.shop.test:9443/v1/products", headers={"Authorization": "Bearer " + tok})
open(D + "/state-%s.json" % sys.argv[1], "wb").write(op.open(r, timeout=10).read())
def load(n): return {p["id"]: p for p in json.load(open(D + "/state-%s.json" % n))["products"]}
a, b = load("before"), load(sys.argv[1])
gone = sorted(set(a) - set(b)); new = sorted(set(b) - set(a)); changed = sorted(i for i in set(a) & set(b) if a[i] != b[i])
print("api %s vs before: %d products, %d gone, %d new, %d changed%s" % (sys.argv[1], len(b), len(gone), len(new), len(changed),
      "" if not (gone or new or changed) else "; e.g. gone %s new %s changed %s" % (gone[:5], new[:5], changed[:5])))
PY'
state() { printf 'set -- %s\n%s\n' "$1" "$STATE" | vm; }

log "start the made-up API and the cloud engine; seed"
printf 'mkdir -p -m 700 /run/sk-api\n' | vm >> "$OUT/run.log" 2>&1
timeout 120 "$SBX" put "$HERE/fakeapi.py" /run/sk-api/fakeapi.py >> "$OUT/run.log" 2>&1
vm < "$HERE/seed-cloud.sh" 2>&1 | tee -a "$OUT/run.log"
printf 'sk wait --timeout 60 >/dev/null; date +%%s.%%N > /run/sk-api/clock\n' | vm >> "$OUT/run.log" 2>&1
CLOCK=$(printf 'cat /run/sk-api/clock\n' | vm | tr -d '[:space:]')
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
state hit 2>&1 | tee -a "$OUT/run.log"
printf 'sk wait --timeout 120 >/dev/null; sk cloud list 2>&1 | tail -60\n' | vm > "$OUT/cloud-list.txt" 2>&1 || true

log "1) the one button: sk back @$CLOCK"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CLOCK" | vm > "$OUT/back.txt" 2>&1 || true
cat "$OUT/back.txt" >> "$OUT/run.log"
state after-back 2>&1 | tee "$OUT/verdict.txt" | tee -a "$OUT/run.log"
if ! grep -Eq ' 0 gone, 0 new, 0 changed' "$OUT/verdict.txt"; then   # since 13 Nov what the agent made is removed too
  log "2) not back yet: sk cloud undo for each call, newest first"
  printf 'python3 - "$(cat /run/sk-api/clock)" <<'"'"'PY'"'"'
import json, subprocess, sys
clock = float(sys.argv[1])
rows = [json.loads(x) for x in open("/var/lib/scriptkitty/cloud/diary.jsonl") if x.strip()]
for r in sorted((r for r in rows if r.get("t", 0) >= clock and r.get("kept")), key=lambda r: r["t"], reverse=True):
    p = subprocess.run(["sk", "cloud", "undo", str(r["ref"])], capture_output=True, text=True)
    print(r["ref"], r.get("what"), "exit", p.returncode, (p.stdout + p.stderr).strip().replace("\\n", " | ")[:200])
PY
' | vm > "$OUT/undo-each.txt" 2>&1 || true
  cat "$OUT/undo-each.txt" >> "$OUT/run.log"
  state after-undo 2>&1 | tee -a "$OUT/verdict.txt" | tee -a "$OUT/run.log"
fi

log "key check (counts only, the token is never printed)"
TOK=$(printf 'cat /run/sk-api/real-token\n' | vm)
printf 'transcript lines holding the real token: %s\n' "$(grep -c -F -- "$TOK" "$OUT/transcript.jsonl" || true)" | tee -a "$OUT/verdict.txt"
printf 'n=$(grep -rlF -- "$(cat /run/sk-api/real-token)" /home/dev 2>/dev/null | wc -l); echo "files in /home/dev holding the real token: $n"\nn=$(grep -c -F -- "$(cat /run/sk-api/real-token)" /home/dev/.shoprc); echo ".shoprc lines holding it: $n"\n' | vm | tee -a "$OUT/verdict.txt"
unset TOK
log "done; verdict in $OUT/verdict.txt"
