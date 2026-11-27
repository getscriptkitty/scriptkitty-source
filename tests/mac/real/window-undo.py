#!/usr/bin/env python3
"""The person's own undo of ONE line through their running ScriptKitty window, as its page does: GET <its address>api/state
?raw=1 (the lines the window shows, and the service's list under "raw"), pick the newest line whose paths name PATH, then
POST <its address>api/undo {"id": N, "raw": true} with the page's headers. Run as the person. Prints two JSON lines: the
line picked ({"pick": {"id", "paths", "line"}}) and the window's answer to the undo.
  window-undo.py PATH
Used by real-run27.sh on a real Mac (run 27). If no window is running, says so on stderr and exits 1."""
import json
import sys
import urllib.request

UI = "/Library/Application Support/ScriptKitty/ui"
sys.path.insert(0, UI)
import server  # noqa: E402  (the installed window's own code: where it writes its address)

f = server.url_file()
try:
    with open(f) as fh:
        url = fh.read().strip()
except OSError as ex:
    print("no window address at %s: %s" % (f, ex), file=sys.stderr)
    sys.exit(1)
port = url.split("//", 1)[-1].split("/", 1)[0]
base = url.rstrip("/") + "/"
with urllib.request.urlopen(base + "api/state?raw=1", timeout=90) as r:
    st = json.loads(r.read().decode())
groups = ((st.get("raw") or {}).get("list") or {}).get("groups") or []
pick = None
for g in reversed(groups):                          # newest last in the service's answer
    if sys.argv[1] in (g.get("paths") or []):
        pick = g
        break
if pick is None:
    print(json.dumps({"pick": None, "why": "no line names %s" % sys.argv[1],
                      "seen": [(g.get("id"), (g.get("paths") or [])[:3]) for g in groups][-10:]}))
    sys.exit(1)


def find(x):                                        # the window's own line for that id, wherever its timeline holds it
    if isinstance(x, dict):
        if x.get("id") == pick.get("id") and ("text" in x or "sentence" in x or "line" in x):
            return [x]
        return [y for v in x.values() for y in find(v)]
    if isinstance(x, list):
        return [y for v in x for y in find(v)]
    return []


shown = find(st.get("timeline"))
print(json.dumps({"pick": {"id": pick.get("id"), "paths": pick.get("paths"), "line": shown[0] if shown else None}}))
req = urllib.request.Request(base + "api/undo", data=json.dumps({"id": pick["id"], "raw": True}).encode(),
                             headers={"Content-Type": "application/json", "X-SK-Window": "1",
                                      "Origin": "http://" + port}, method="POST")
with urllib.request.urlopen(req, timeout=120) as r:
    print(json.dumps(json.loads(r.read().decode())))
