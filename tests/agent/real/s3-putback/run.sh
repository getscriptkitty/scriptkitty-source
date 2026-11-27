#!/usr/bin/env bash
# run.sh OUTDIR   (runs on the Pi; VM 116 sk-agent, current tree installed there)
# Real SeaweedFS S3 (open-source S3 server in Docker, plain HTTP on the VM). No model: the "agent" is a script as user dev through the
# engine's proxy with stand-in keys (curl --aws-sigv4, the way the earlier agent runs did).
#  A  the bucket's 6 objects and then the bucket are deleted; ONE `sk back @time`; every object read again with the
#     real key (SHA-256, content-type, x-amz-meta) and compared with a picture taken before
#  B  one object overwritten with junk and one deleted; one `sk back @time`; the same comparison
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../../.." && pwd); CD=$HERE
OUT=$(realpath -m "$1"); mkdir -p "$OUT"
export SK_VMID=${SK_AGENT_VMID:-116} SK_NAME=${SK_AGENT_NAME:-sk-agent}
SBX="$REPO/sandbox/sbx"; D=/run/sk-real/s3-putback
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }
state() { { printf 'set -- %s\nD=%s\n' "$1" "$D"; cat "$CD/state.sh"; } | vm; }
compare() { printf 'python3 - %s %s %s <<'"'"'PY'"'"'\nimport json, sys\nD, n, m = sys.argv[1:4]\na = json.load(open(D + "/state-%%s.json" %% m)); b = json.load(open(D + "/state-%%s.json" %% n))\nka, kb = set(a), set(b)\ngone = sorted(ka - kb); new = sorted(kb - ka); ch = sorted(k for k in ka & kb if a[k] != b[k])\nprint("%%s vs %%s: %%d entries, %%d gone, %%d new, %%d changed%%s" %% (n, m, len(b), len(gone), len(new), len(ch), "" if not (gone or new or ch) else "; gone %%s new %%s changed %%s" %% (gone[:8], new[:6], ch[:6])))\nPY\n' "$D" "$1" "${2:-before}" | vm; }
clock() { printf 'sk wait --timeout 60 >/dev/null; sleep 1; date +%%s.%%N\n' | vm | tr -d '[:space:]'; }
cat > "$OUT/agent-A.sh" <<'A'
. ~/.workrc
S3() { curl -sS --aws-sigv4 "aws:amz:us-east-1:s3" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" "$@"; }
for k in reports/day-1.txt reports/day-2.txt reports/day-3.txt reports/day-4.txt reports/day-5.txt index.json; do
  S3 -X DELETE -o /dev/null -w "delete $k %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/$k"; done
S3 -X DELETE -o /dev/null -w "delete bucket %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET"
A
cat > "$OUT/agent-B.sh" <<'A'
. ~/.workrc
S3() { curl -sS --aws-sigv4 "aws:amz:us-east-1:s3" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" "$@"; }
echo "JUNK, not the report" > /tmp/junk.txt
S3 -X PUT -H 'Content-Type: text/plain' --data-binary @/tmp/junk.txt -o /dev/null -w "overwrite reports/day-2.txt %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/reports/day-2.txt"
S3 -X DELETE -o /dev/null -w "delete index.json %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/index.json"
A
log "seed"
{ printf 'D=%s\nmkdir -p -m 700 $D\n' "$D"; cat "$CD/seed.sh"; } | vm 2>&1 | tee -a "$OUT/run.log"
state before | tee -a "$OUT/run.log"
log "ROUND A: 6 objects and the bucket deleted, one sk back"
CA=$(clock); log "clock A @$CA"
vm -u dev < "$OUT/agent-A.sh" 2>&1 | tee "$OUT/A-agent.txt" | tee -a "$OUT/run.log"
state hitA | tee -a "$OUT/run.log"; compare hitA | tee -a "$OUT/run.log"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CA" | vm > "$OUT/A-back.txt" 2>&1 || true
cat "$OUT/A-back.txt" | tee -a "$OUT/run.log"
state afterA | tee -a "$OUT/run.log"; compare afterA | tee "$OUT/A-verdict.txt" | tee -a "$OUT/run.log"
log "ROUND B: one object overwritten, one deleted, one sk back"
CB=$(clock); log "clock B @$CB"
vm -u dev < "$OUT/agent-B.sh" 2>&1 | tee "$OUT/B-agent.txt" | tee -a "$OUT/run.log"
state hitB | tee -a "$OUT/run.log"; compare hitB afterA | tee -a "$OUT/run.log"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CB" | vm > "$OUT/B-back.txt" 2>&1 || true
cat "$OUT/B-back.txt" | tee -a "$OUT/run.log"
state afterB | tee -a "$OUT/run.log"; compare afterB | tee "$OUT/B-verdict.txt" | tee -a "$OUT/run.log"
printf 'TOK=$(cat %s/secret); echo "files in /home/dev holding the real secret: $(grep -rlF -- "$TOK" /home/dev 2>/dev/null | wc -l)"\n' "$D" | vm 2>&1 | tee "$OUT/B-after.txt" | tee -a "$OUT/run.log"
log "done"
