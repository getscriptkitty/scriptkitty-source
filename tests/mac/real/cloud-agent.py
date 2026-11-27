#!/usr/bin/env python3
"""A scripted agent for the real-Mac cloud run: only what `sudo sk cloud env` gave it (the proxy with its pass, the CA file, the
stand-in key, all from the environment), through urllib with strict TLS. NO_PROXY is dropped by the caller: the stand-in service
is on 127.0.0.1, which NO_PROXY would exempt from the proxy.
  cloud-agent.py BASE METHOD FIRST LAST [PATH]     e.g. https://127.0.0.1:PORT DELETE 1 20   (PATH default /items/%d; a GET of / is "https://example.com GET 0 0 /")
NO_AUTH=1 sends no Authorization header (a read of a real host: the stand-in key must not go to a host it is not for; the engine says so and refuses).
Prints one line per call: the status and the seconds it took (the engine asks lsof who is calling, on every new connection)."""
import os
import ssl
import sys
import time
import urllib.request

base, method, first, last = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
path = sys.argv[5] if len(sys.argv) > 5 else "/items/%d"
op = urllib.request.build_opener(urllib.request.ProxyHandler({"https": os.environ["HTTPS_PROXY"]}),
                                 urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])))
bad = 0
for i in range(first, last + 1):
    t = time.time()
    rq = urllib.request.Request(base + (path % i if "%d" in path else path), method=method, headers={} if os.environ.get("NO_AUTH") else {"Authorization": "Bearer " + os.environ["API_TOKEN"]})
    try:
        r = op.open(rq, timeout=60)
        r.read()
        print("%s %d %.2fs" % (method, i, time.time() - t), flush=True)
    except Exception as e:
        bad += 1
        body = ""
        try:
            body = " body=" + repr(e.read(300))      # an HTTPError carries the engine's own words
        except Exception:
            pass
        print("ERR %s %d %s%s" % (method, i, repr(e)[:160], body), flush=True)
    time.sleep(0.2)
sys.exit(1 if bad else 0)
