python3 - "$1" "$D" <<'PY'
import json, sys, urllib.request
n, D = sys.argv[1:]; tok = open(D + "/secret").read().strip()
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def gql(q):
    r = urllib.request.Request("http://127.0.0.1:3000/graphql", data=json.dumps({"query": q}).encode(),
                               headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok})
    return json.load(op.open(r, timeout=30))["data"]
out = {}
for p in gql("{pages{list(limit:500){id path}}}")["pages"]["list"]:
    s = gql("{pages{single(id:%d){path title description content editor isPublished isPrivate locale tags{tag}}}}" % p["id"])["pages"]["single"]
    s["tags"] = sorted(t["tag"] for t in s["tags"])
    out["page:" + s.pop("path")] = s
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "entries")
PY
