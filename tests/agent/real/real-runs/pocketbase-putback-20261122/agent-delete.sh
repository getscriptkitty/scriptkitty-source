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
