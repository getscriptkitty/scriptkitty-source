#!/usr/bin/env python3
"""What the stand-in cloud service holds now: {id: sha256 of its body}, read straight from it (no proxy), as one JSON line.
  cloud-dump.py BASE CA_FILE [BASELINE.json]    with a baseline: prints "same N" (rc 0) or "differs: ..." (rc 1)
Used by real-cloud.sh."""
import json
import ssl
import sys
import urllib.request

op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=sys.argv[2])))
now = json.loads(op.open(sys.argv[1] + "/_dump", timeout=30).read())
if len(sys.argv) < 4:
    print(json.dumps(now, sort_keys=True))
    sys.exit(0)
base = json.load(open(sys.argv[3]))
if now == base:
    print("same %d" % len(now))
    sys.exit(0)
print("differs: missing %s, changed %s, extra %s" % (sorted(set(base) - set(now), key=int)[:30],
                                                     sorted((k for k in base if k in now and base[k] != now[k]), key=int)[:30], sorted(set(now) - set(base))[:30]))
sys.exit(1)
