#!/usr/bin/env python3
"""Press the person's running ScriptKitty window's Go back, as its page does: POST <its address>api/back {"t": T,
"raw": true} with the page's headers (the window takes a bookmark first, then goes back; when the last preview was for
this same T it carries that preview's promise, and the reply's `differs` lines say where the go-back was not what the
preview said). Run as the person. Prints the window's JSON answer as one line.
  window-back.py T        T: the same number window-preview.py was given
Used by real-promise.sh on a real Mac (row 13). If no window is running, says so on stderr and exits 1."""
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
req = urllib.request.Request(url.rstrip("/") + "/api/back", data=json.dumps({"t": float(sys.argv[1]), "raw": True}).encode(),
                             headers={"Content-Type": "application/json", "X-SK-Window": "1",
                                      "Origin": "http://" + port}, method="POST")
with urllib.request.urlopen(req, timeout=170) as r:
    print(json.dumps(json.loads(r.read().decode())))
