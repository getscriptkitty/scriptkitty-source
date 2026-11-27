#!/usr/bin/env python3
"""Ask the person's running ScriptKitty window (the cat's own server, ui/server.py) for its go-back preview, as the
window's page does: POST <its address>api/preview {"t": T} with the page's headers. Run as the person (it reads the
address from the person's own window folder, mode 0700). Prints the window's JSON answer as one line.
  window-preview.py T        T: the time to go back to (seconds since 1970)
Used by real-dryrun.sh on a real Mac. If no window is running, says so on stderr and exits 1 (nothing is started)."""
import json
import os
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
req = urllib.request.Request(url.rstrip("/") + "/api/preview", data=json.dumps({"t": float(sys.argv[1])}).encode(),
                             headers={"Content-Type": "application/json", "X-SK-Window": "1",
                                      "Origin": "http://" + port}, method="POST")
with urllib.request.urlopen(req, timeout=140) as r:
    print(json.dumps(json.loads(r.read().decode())))
