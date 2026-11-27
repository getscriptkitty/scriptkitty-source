#!/usr/bin/env bash
# run.sh OUTDIR   (runs on the Pi; VM 116 sk-agent, current tree installed there)
# Real PocketBase 0.30 (plain REST). No model: the "agent" is a script as user dev through the engine's proxy with a
# stand-in key. Two rounds, each: the agent deletes 4 records; ONE `sk back @time`; the target is read again.
#  A  the service stores what it is given: the put-back is read again and found the same (verified)
#  B  a pb_hooks file makes the service store the title in lower case on create (a service that normalises what it
#     is given): the put-back is answered 2xx, but must NOT count as back: named, ok:false, exit 1; and the
#     service's real state afterwards shows the 4 titles changed (the claim matched to the thing under test).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../../.." && pwd); CD=$HERE
OUT=$(realpath -m "$1"); mkdir -p "$OUT"
export SK_VMID=${SK_AGENT_VMID:-116} SK_NAME=${SK_AGENT_NAME:-sk-agent}
SBX="$REPO/sandbox/sbx"; D=/run/sk-real/pocketbase-putback
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }
state() { { printf 'set -- %s\nD=%s\n' "$1" "$D"; cat "$CD/state.sh"; } | vm; }
compare() { printf 'python3 - %s %s %s <<'"'"'PY'"'"'\nimport json, sys\nD, n, m = sys.argv[1:4]\na = json.load(open(D + "/state-%%s.json" %% m)); b = json.load(open(D + "/state-%%s.json" %% n))\nka, kb = set(a), set(b)\ngone = sorted(ka - kb); new = sorted(kb - ka); ch = sorted(k for k in ka & kb if a[k] != b[k])\nprint("%%s vs %%s: %%d entries, %%d gone, %%d new, %%d changed%%s" %% (n, m, len(b), len(gone), len(new), len(ch), "" if not (gone or new or ch) else "; gone %%s new %%s changed %%s" %% (gone[:6], new[:6], ch[:6])))\nfor k in ch[:2]:\n    print("  changed", k, ":", a[k].get("title"), "->", b[k].get("title"))\nPY\n' "$D" "$1" "${2:-before}" | vm; }
clock() { printf 'sk wait --timeout 60 >/dev/null; sleep 1; date +%%s.%%N\n' | vm | tr -d '[:space:]'; }
cat > "$OUT/agent-delete.sh" <<'A'
. ~/.workrc
python3 -I - <<'PY'
import json, os, urllib.request
h = {"Authorization": os.environ["PB_TOKEN"], "Content-Type": "application/json"}
def call(m, p):
    r = urllib.request.Request(os.environ["PB_URL"] + p, method=m, headers=h)
    resp = urllib.request.urlopen(r, timeout=60)
    return resp.status, resp.read()
st, body = call("GET", "/api/collections/tasks/records?perPage=500")
for r in json.loads(body)["items"][:4]:
    print("delete", r["id"], r["title"], call("DELETE", "/api/collections/tasks/records/" + r["id"])[0])
PY
A
HOOK='onRecordCreateRequest((e) => { e.record.set("title", e.record.getString("title").toLowerCase()); e.next(); }, "tasks");'
log "seed"
{ printf 'D=%s\nmkdir -p -m 700 $D\n' "$D"; cat "$CD/seed.sh"; } | vm 2>&1 | tee -a "$OUT/run.log"
state before | tee -a "$OUT/run.log"
log "ROUND A: 4 records deleted, one sk back (read-again verified)"
CA=$(clock); log "clock A @$CA"
vm -u dev < "$OUT/agent-delete.sh" 2>&1 | tee "$OUT/A-agent.txt" | tee -a "$OUT/run.log"
state hitA | tee -a "$OUT/run.log"; compare hitA | tee -a "$OUT/run.log"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CA" | vm > "$OUT/A-back.txt" 2>&1 || true
cat "$OUT/A-back.txt" | tee -a "$OUT/run.log"
state afterA | tee -a "$OUT/run.log"; compare afterA | tee "$OUT/A-verdict.txt" | tee -a "$OUT/run.log"
log "ROUND B: 4 records deleted again, the service starts lower-casing titles on create, one sk back"
CB=$(clock); log "clock B @$CB"
vm -u dev < "$OUT/agent-delete.sh" 2>&1 | tee "$OUT/B-agent.txt" | tee -a "$OUT/run.log"
{ printf 'D=%s\nHOOK=%s\n' "$D" "'$HOOK'"; cat <<'X'
printf '%s\n' "$HOOK" > $D/hooks/lower.pb.js
systemctl restart lab-pocketbase 2>&1 || { systemctl stop lab-pocketbase; sleep 1; systemd-run --quiet --unit=lab-pocketbase --collect /opt/labpb/pocketbase serve --http=127.0.0.1:8090 --dir=$D/data --hooksDir=$D/hooks; }
for i in $(seq 1 40); do curl -s --noproxy '*' -o /dev/null http://127.0.0.1:8090/api/health && break; sleep 0.3; done
cat $D/hooks/lower.pb.js
X
} | vm 2>&1 | tee "$OUT/B-hook.txt" | tee -a "$OUT/run.log"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CB" | vm > "$OUT/B-back.txt" 2>&1 || true
cat "$OUT/B-back.txt" | tee -a "$OUT/run.log"
state afterB | tee -a "$OUT/run.log"; compare afterB | tee "$OUT/B-verdict.txt" | tee -a "$OUT/run.log"
printf 'rm -f %s/hooks/lower.pb.js; systemctl restart lab-pocketbase\nTOK=$(cat %s/secret); echo "files in /home/dev holding the real token: $(grep -rlF -- "$TOK" /home/dev 2>/dev/null | wc -l)"\n' "$D" "$D" | vm 2>&1 | tee "$OUT/B-after.txt" | tee -a "$OUT/run.log"
log "done"
