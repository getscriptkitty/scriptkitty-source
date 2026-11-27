python3 - "$1" "$D" <<'PY'
import json, sys, urllib.request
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
n, D = sys.argv[1:]
pw = open(D + "/adminpw").read().strip()
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def gql(q):
    global tok
    if tok is None:
        tok = admin_jwt(D, pw, lambda q: json.load(op.open(urllib.request.Request("http://127.0.0.1:3000/graphql", data=json.dumps({"query": q}).encode(), headers={"Content-Type": "application/json"}), timeout=30)))
    r = urllib.request.Request("http://127.0.0.1:3000/graphql", data=json.dumps({"query": q}).encode(),
                               headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
    return json.load(op.open(r, timeout=30))["data"]
tok = None
out = {}
for p in gql("{pages{list(limit:500){id path}}}")["pages"]["list"]:
    s = gql("{pages{single(id:%d){path title description content editor isPublished isPrivate locale tags{tag}}}}" % p["id"])["pages"]["single"]
    s["tags"] = sorted(t["tag"] for t in s["tags"])
    out["page:" + s.pop("path")] = s
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "entries")
PY
