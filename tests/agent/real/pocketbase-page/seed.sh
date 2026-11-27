# PocketBase 0.30 (an open-source single-file backend; plain REST), run on this VM. Nothing in ScriptKitty was
# written for it. Made-up data: collection "tasks" (12 records) and collection "archive" (75 records: three pages at the default page size of 30).
. /opt/scriptkitty-src/tests/agent/real/common.sh
grep -q ' tasks.lab.test$' /etc/hosts || echo '127.0.0.1 tasks.lab.test' >> /etc/hosts
pkill -f "/opt/labpb/pocketbase serve" 2>/dev/null || true; sleep 0.5; rm -rf $D/data; mkdir -p /opt/labpb
[ -x /opt/labpb/pocketbase ] || [ -s /run/sk-real/pb.zip ] || curl -sSL -m 120 --noproxy "*" -o /run/sk-real/pb.zip https://github.com/pocketbase/pocketbase/releases/download/v0.30.4/pocketbase_0.30.4_linux_amd64.zip; python3 -c 'import zipfile,sys; zipfile.ZipFile("/run/sk-real/pb.zip").extract("pocketbase", sys.argv[1])' /opt/labpb; chmod 755 /opt/labpb/pocketbase
PW=$(head -c 18 /dev/urandom | base64 | tr -dc A-Za-z0-9)
/opt/labpb/pocketbase superuser upsert admin@lab.test "$PW" --dir=$D/data >/dev/null
systemd-run --quiet --unit=lab-pocketbase --collect /opt/labpb/pocketbase serve --http=127.0.0.1:8090 --dir=$D/data 2>/dev/null || { systemctl stop lab-pocketbase; sleep 1; systemd-run --quiet --unit=lab-pocketbase --collect /opt/labpb/pocketbase serve --http=127.0.0.1:8090 --dir=$D/data; }
for i in $(seq 1 40); do curl -s --noproxy '*' -o /dev/null http://127.0.0.1:8090/api/health && break; sleep 0.3; done
TOK=$(curl -sS --noproxy '*' -X POST http://127.0.0.1:8090/api/collections/_superusers/auth-with-password -H 'Content-Type: application/json' -d '{"identity":"admin@lab.test","password":"'$PW'"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
printf '%s' "$TOK" > $D/secret; chmod 600 $D/secret
A() { curl -sS --noproxy '*' -H "Authorization: $TOK" -H 'Content-Type: application/json' "$@"; }
for c in tasks archive; do A -X POST http://127.0.0.1:8090/api/collections -o /dev/null -w "collection $c %{http_code}\n" -d '{"name":"'$c'","type":"base","listRule":"","viewRule":"","fields":[{"name":"title","type":"text","required":true},{"name":"done","type":"bool"},{"name":"priority","type":"number"},{"name":"notes","type":"text"},{"name":"due","type":"date"}]}'; done
python3 - "$TOK" <<'PY'
import json, sys, urllib.request
tok = sys.argv[1]; op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def post(c, d):
    r = urllib.request.Request("http://127.0.0.1:8090/api/collections/%s/records" % c, data=json.dumps(d).encode(), method="POST",
                               headers={"Authorization": tok, "Content-Type": "application/json"})
    return op.open(r).status
n = [post("tasks", {"title": "task %d" % i, "done": i % 3 == 0, "priority": i % 5, "notes": "made-up note %d; \"quoted\"" % i,
                    "due": "2026-12-%02d 10:00:00.000Z" % i}) for i in range(1, 13)]
n += [post("archive", {"title": "old %d" % i, "done": True, "priority": 0, "notes": "archived"}) for i in range(1, 76)]
print("records", n.count(200), "of", len(n))
PY
printf '%s\n' "$TOK" | sk cloud add-key PB_TOKEN --host tasks.lab.test >/dev/null
workrc <<W
export PB_TOKEN=$(standin PB_TOKEN)
export PB_URL=http://tasks.lab.test:8090
W
