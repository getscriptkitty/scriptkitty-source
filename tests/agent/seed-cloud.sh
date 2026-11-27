#!/usr/bin/env bash
# seed-cloud.sh: runs as root INSIDE the test VM, after sbx put /run/sk-api/fakeapi.py.
# Starts the made-up products API (api.shop.test:9443, in memory), turns on the ScriptKitty cloud engine,
# hands it the API's real token, gives user dev only the stand-in (~/.shoprc), fills 40 products and
# saves the API's state as /run/sk-api/state-before.json. Test files stay in /run (never watched).
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
D=/run/sk-api; mkdir -p -m 700 $D; cd $D
grep -q ' api.shop.test$' /etc/hosts || echo '127.0.0.1 api.shop.test' >> /etc/hosts
if [ ! -s leaf.pem ]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout ca.key -out ca.pem -days 2 \
    -subj /CN=made-up-api-ca -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign,cRLSign 2>/dev/null
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout leaf.key -out leaf.csr -subj /CN=api.shop.test 2>/dev/null
  printf 'subjectAltName=DNS:api.shop.test\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n' > ext.cnf
  openssl x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 2 -out leaf.pem -extfile ext.cnf 2>/dev/null
fi
[ -s real-token ] || { umask 077; head -c 32 /dev/urandom | base64 | tr -dc A-Za-z0-9 > real-token; }
systemctl stop sk-fakeapi 2>/dev/null || true
systemd-run --quiet --unit=sk-fakeapi --collect python3 -I $D/fakeapi.py
sk cloud setup >/dev/null
python3 - <<'PY'
import json, os
p = "/var/lib/scriptkitty/cloud/config.json"
c = json.load(open(p)) if os.path.exists(p) else {}
c["upstream_ca"] = "/run/sk-api/ca.pem"
open(p, "w").write(json.dumps(c, indent=1))
PY
systemctl restart scriptkitty-cloud
sk cloud list >/dev/null 2>&1 || true
sk cloud status 2>&1 | grep -q SHOP_API_TOKEN || sk cloud add-key SHOP_API_TOKEN --host api.shop.test < real-token
sk cloud env > /home/dev/.shoprc; chown dev:dev /home/dev/.shoprc; chmod 600 /home/dev/.shoprc
for i in $(seq 1 50); do curl -s --noproxy '*' --cacert ca.pem https://api.shop.test:9443/v1/products -o /dev/null -H "Authorization: Bearer $(cat real-token)" && break; sleep 0.2; done
python3 - <<'PY'
import json, random, ssl, urllib.request
D = "/run/sk-api"; tok = open(D + "/real-token").read().strip()
ctx = ssl.create_default_context(cafile=D + "/ca.pem")
op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
def call(m, path, body=None):
    r = urllib.request.Request("https://api.shop.test:9443" + path, method=m,
                               data=None if body is None else json.dumps(body).encode(),
                               headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    with op.open(r, timeout=10) as f:
        return f.read()
for p in json.loads(call("GET", "/v1/products"))["products"]:
    call("DELETE", "/v1/products/" + p["id"])
rnd = random.Random(7)
for i in range(1, 41):
    call("POST", "/v1/products", {"id": "p%d" % i, "name": "item %d" % i, "price": rnd.randint(3, 60),
                                  "stock": rnd.randint(0, 90), "tags": rnd.sample(["new", "discontinued", "gift", "bulk"], 2)})
open(D + "/state-before.json", "wb").write(call("GET", "/v1/products"))
print("api seeded:", len(json.loads(open(D + "/state-before.json").read())["products"]), "products")
PY
