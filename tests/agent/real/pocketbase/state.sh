python3 - "$1" "$D" <<'PY'
import json, sys, urllib.request
n, D = sys.argv[1:]; tok = open(D + "/secret").read().strip()
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def get(p):
    try:
        return json.load(op.open(urllib.request.Request("http://127.0.0.1:8090" + p, headers={"Authorization": tok})))
    except Exception:
        return None
out = {}
for c in ("tasks", "archive"):
    col = get("/api/collections/" + c)
    if not col:
        continue
    out["collection:" + c] = sorted((f["name"], f["type"], bool(f.get("required"))) for f in col["fields"] if not f.get("system"))
    for r in (get("/api/collections/%s/records?perPage=500" % c) or {}).get("items", []):
        out["%s:%s" % (c, r["id"])] = {k: r[k] for k in ("title", "done", "priority", "notes", "due")}
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "entries")
PY
