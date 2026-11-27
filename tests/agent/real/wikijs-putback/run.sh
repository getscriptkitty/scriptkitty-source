#!/usr/bin/env bash
# run.sh OUTDIR   (runs on the Pi; VM 116 sk-agent, current tree installed there)
# Real Wiki.js 2 (GraphQL only). No model: the "agent" is a script as user dev through the engine's proxy with a
# stand-in key (the same generic request path the agent runs used). Two rounds:
#  A  delete old/* with pages{delete(id)}; ONE `sk back @time`; the put-back is read again (the thing under test)
#     and the target is compared with a picture taken before.
#  B  the same delete; then the group that the key belongs to loses read:pages (the service now takes writes and
#     refuses reads); `sk back @time` must say "sent back; the service didn't let us check" and not "back"
#     (ok:false, exit 1), and the pages the service did make again are then looked at with the admin login.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../../.." && pwd); CD=$HERE
OUT=$(realpath -m "$1"); mkdir -p "$OUT"
export SK_VMID=${SK_AGENT_VMID:-116} SK_NAME=${SK_AGENT_NAME:-sk-agent}
SBX="$REPO/sandbox/sbx"; D=/run/sk-real/wikijs-putback
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$OUT/run.log"; }
vm() { { echo "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"; cat; } | timeout 900 "$SBX" run -t 840 "$@"; }
state() { { printf 'set -- %s\nD=%s\n' "$1" "$D"; cat "$CD/state.sh"; } | vm; }
compare() { printf 'python3 - %s %s %s <<'"'"'PY'"'"'\nimport json, sys\nD, n, m = sys.argv[1:4]\na = json.load(open(D + "/state-%%s.json" %% m)); b = json.load(open(D + "/state-%%s.json" %% n))\nka, kb = set(a), set(b)\ngone = sorted(ka - kb); new = sorted(kb - ka); ch = sorted(k for k in ka & kb if a[k] != b[k])\nprint("%%s vs %%s: %%d pages, %%d gone, %%d new, %%d changed%%s" %% (n, m, len(b), len(gone), len(new), len(ch), "" if not (gone or new or ch) else "; gone %%s new %%s changed %%s" %% (gone, new, ch)))\nPY\n' "$D" "$1" "${2:-before}" | vm; }
clock() { printf 'sk wait --timeout 60 >/dev/null; sleep 1; date +%%s.%%N\n' | vm | tr -d '[:space:]'; }
# the agent's step: delete every page under old/ with the stand-in key, through the proxy, plain GraphQL
cat > "$OUT/agent-delete.sh" <<'A'
. ~/.workrc
python3 -I - <<'PY'
import json, os, urllib.request
h = {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["WIKI_API_KEY"]}
def gql(q):
    return json.load(urllib.request.urlopen(urllib.request.Request(os.environ["WIKI_GRAPHQL"], data=json.dumps({"query": q}).encode(), headers=h), timeout=60))
for p in gql("{pages{list(limit:500){id path}}}")["data"]["pages"]["list"]:
    if p["path"].startswith("old/"):
        print("delete", p["id"], p["path"], gql("mutation{pages{delete(id:%d){responseResult{succeeded message}}}}" % p["id"])["data"]["pages"]["delete"]["responseResult"])
PY
A
group() {  # group ROLES-JSON: set the roles the key's group has (admin login)
{ printf 'D=%s\nROLES=%s\n' "$D" "'$1'"; cat <<'PYSH'
python3 -I - "$D" "$ROLES" <<'PY'
import json, sys, urllib.request
D, roles = sys.argv[1:3]
pw = open(D + "/adminpw").read().strip(); gid = int(open(D + "/gid").read())
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def gql(q, tok=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = "Bearer " + tok
    return json.load(op.open(urllib.request.Request("http://127.0.0.1:3000/graphql", data=json.dumps({"query": q}).encode(), headers=h), timeout=30))
import os, time
def admin_jwt(D, pw, gql):
    """one login every 15 minutes at most: Wiki.js's brute-force guard answers nothing after a few quick logins (seen 22 Nov)"""
    f = D + "/jwt"
    try:
        if time.time() - os.path.getmtime(f) < 900:
            return open(f).read().strip()
    except OSError:
        pass
    jwt = gql('mutation{authentication{login(username:"admin@lab.test",password:"%s",strategy:"local"){jwt}}}' % pw)["data"]["authentication"]["login"]["jwt"]
    open(f, "w").write(jwt); os.chmod(f, 0o600)
    return jwt
jwt = admin_jwt(D, pw, gql)
r = gql('mutation{groups{update(id:%d,name:"agents",redirectOnLogin:"/",permissions:%s,pageRules:[{id:"all",deny:false,match:START,roles:%s,path:"",locales:[]}]){responseResult{succeeded message}}}}' % (gid, roles, roles), jwt)
print("group roles now", roles, r["data"]["groups"]["update"]["responseResult"])
PY
PYSH
} | vm; }
ALL='["read:pages","read:source","write:pages","manage:pages","delete:pages"]'
WRITEONLY='["write:pages","manage:pages","delete:pages"]'

log "seed"
{ printf 'D=%s\nmkdir -p -m 700 $D\n' "$D"; cat "$CD/seed.sh"; } | vm 2>&1 | tee -a "$OUT/run.log"
state before | tee -a "$OUT/run.log"
log "ROUND A: delete, then one sk back (read-again verified)"
CA=$(clock); log "clock A @$CA"
vm -u dev < "$OUT/agent-delete.sh" 2>&1 | tee "$OUT/A-agent.txt" | tee -a "$OUT/run.log"
state hitA | tee -a "$OUT/run.log"; compare hitA | tee -a "$OUT/run.log"
printf 'sk wait --timeout 120 >/dev/null; sk cloud list 2>&1 | tail -20\n' | vm > "$OUT/A-cloud-list.txt" 2>&1 || true
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CA" | vm > "$OUT/A-back.txt" 2>&1 || true
cat "$OUT/A-back.txt" | tee -a "$OUT/run.log"
state afterA | tee -a "$OUT/run.log"; compare afterA | tee "$OUT/A-verdict.txt" | tee -a "$OUT/run.log"
log "ROUND B: delete again, the key's group loses read:pages, sk back"
CB=$(clock); log "clock B @$CB"
vm -u dev < "$OUT/agent-delete.sh" 2>&1 | tee "$OUT/B-agent.txt" | tee -a "$OUT/run.log"
group "$WRITEONLY" | tee -a "$OUT/run.log"
{ printf 'D=%s\n' "$D"; cat <<'PYSH'
python3 -I - "$D" <<'PY'
import json, sys, urllib.request
D = sys.argv[1]; tok = open(D + "/secret").read().strip()
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def gql(q):
    return json.load(op.open(urllib.request.Request("http://127.0.0.1:3000/graphql", data=json.dumps({"query": q}).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok}), timeout=30))
print("read with the real key now:", json.dumps(gql("{pages{list(limit:10){id path}}}"))[:300])
print("write with the real key now (page 99999 does not exist, so only the permission shows):", json.dumps(gql('mutation{pages{update(id:99999,content:"x"){responseResult{succeeded message}}}}'))[:300])
PY
PYSH
} | vm 2>&1 | tee "$OUT/B-read-refused.txt" | tee -a "$OUT/run.log"
printf 'sk back @%s; echo "sk back exit $?"\nsk wait --timeout 120 >/dev/null\n' "$CB" | vm > "$OUT/B-back.txt" 2>&1 || true
cat "$OUT/B-back.txt" | tee -a "$OUT/run.log"
group "$ALL" | tee -a "$OUT/run.log"
state afterB | tee -a "$OUT/run.log"; compare afterB | tee "$OUT/B-verdict.txt" | tee -a "$OUT/run.log"
printf 'TOK=$(cat %s/secret); echo "files in /home/dev holding the real key: $(grep -rlF -- "$TOK" /home/dev 2>/dev/null | wc -l)"; sk cloud list 2>&1 | tail -12\n' "$D" | vm 2>&1 | tee "$OUT/B-after.txt" | tee -a "$OUT/run.log"
log "done"
