python3 - "$1" "$D" <<'PY'
import json, subprocess, sys
n, D = sys.argv[1:]
k = open(D + "/secret").read().strip()
r = subprocess.run(["curl", "-sS", "--noproxy", "*", "-H", "X-API-Key: " + k,
                    "http://127.0.0.1:8081/api/v1/servers/localhost/zones/shopfront-lab.test."], capture_output=True)
z = json.loads(r.stdout or b"{}")
out = {}
for rr in z.get("rrsets") or []:
    if rr["type"] == "SOA":
        continue
    out["%s %s" % (rr["name"], rr["type"])] = [rr["ttl"], sorted(x["content"] for x in rr["records"]),
                                               sorted(c["content"] for c in rr.get("comments") or [])]
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "rrsets")
PY
