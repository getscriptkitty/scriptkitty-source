# Wiki.js 2 (open-source wiki; its API is GraphQL only), in Docker on this VM, data in /run. Nothing in ScriptKitty
# was written for it. Made-up pages: the agent edits two of them (an UPDATE by mutation).
. /opt/scriptkitty-src/tests/agent/real/common.sh
grep -q ' wiki.lab.test$' /etc/hosts || echo '127.0.0.1 wiki.lab.test' >> /etc/hosts
docker rm -f lab-wiki >/dev/null 2>&1 || true
rm -rf $D/data; mkdir -p -m 777 $D/data
docker run -d --name lab-wiki -p 127.0.0.1:3000:3000 -e DB_TYPE=sqlite -e DB_FILEPATH=/wiki/data/db.sqlite -v $D/data:/wiki/data ghcr.io/requarks/wiki:2 >/dev/null
PW=$(head -c 18 /dev/urandom | base64 | tr -dc A-Za-z0-9)
python3 - "$PW" "$D" <<'PY'
import json, sys, time, urllib.request
pw, D = sys.argv[1:]
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def req(path, body=None, tok=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = "Bearer " + tok
    r = urllib.request.Request("http://127.0.0.1:3000" + path, data=None if body is None else json.dumps(body).encode(), headers=h)
    return json.load(op.open(r, timeout=30)) if body is not None else op.open(r, timeout=30).status
def gql(q, tok=None, v=None):
    j = req("/graphql", {"query": q, "variables": v or {}}, tok)
    if j.get("errors"): raise SystemExit("graphql error: %s" % j["errors"])
    return j["data"]
for i in range(120):
    try: req("/"); break
    except Exception: time.sleep(1)
print("finalize", req("/finalize", {"adminEmail": "admin@lab.test", "adminPassword": pw, "adminPasswordConfirm": pw,
                                    "siteUrl": "http://wiki.lab.test:3000", "telemetry": False}))
for i in range(120):
    try:
        jwt = gql('mutation{authentication{login(username:"admin@lab.test",password:"%s",strategy:"local"){responseResult{succeeded message}jwt}}}' % pw)["authentication"]["login"]["jwt"]
        if jwt: break
    except Exception: pass
    time.sleep(1)
print("api", gql("mutation{authentication{setApiState(enabled:true){responseResult{succeeded}}}}", jwt))
k = gql('mutation{authentication{createApiKey(name:"agent",expiration:"1y",fullAccess:true){key responseResult{succeeded message}}}}', jwt)["authentication"]["createApiKey"]
open(D + "/secret", "w").write(k["key"])
pages = [("ops/runbook", "Runbook", ["ops"]), ("ops/oncall", "On-call", ["ops", "people"]), ("team/welcome", "Welcome", ["people"]),
         ("team/glossary", "Glossary", []), ("old/migration-2024", "Migration 2024", ["ops", "legacy"]), ("old/vendor-notes", "Vendor notes", ["legacy"])]
for path, title, tags in pages:
    d = gql("mutation($c:String!,$p:String!,$t:String!,$g:[String]!){pages{create(content:$c,description:\"made-up page\",editor:\"markdown\",isPublished:true,isPrivate:false,locale:\"en\",path:$p,tags:$g,title:$t){responseResult{succeeded message}page{id}}}}",
            k["key"], {"c": "# %s\n\nMade-up text for a test.\n\n- one\n- two \"quoted\" & <b>tag</b>\n" % title, "p": path, "t": title, "g": tags})
    print("page", path, d["pages"]["create"]["responseResult"]["succeeded"])
PY
chmod 600 $D/secret
sk cloud add-key WIKI_API_KEY --host wiki.lab.test < $D/secret >/dev/null
workrc <<W
export WIKI_API_KEY=$(standin WIKI_API_KEY)
export WIKI_GRAPHQL=http://wiki.lab.test:3000/graphql
W
