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
