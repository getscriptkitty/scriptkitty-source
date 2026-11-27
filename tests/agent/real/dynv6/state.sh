python3 - "$1" "$D" <<'PY'
import json, subprocess, sys
n, D = sys.argv[1:]
env = dict(l.strip().split("=", 1) for l in open(D + "/real.env") if "=" in l)
r = subprocess.run(["curl", "-sS", "--noproxy", "*", "-H", "Authorization: Bearer " + env["DYNV6_TOKEN"],
                    "https://dynv6.com/api/v2/zones/%s/records" % env["DYNV6_ZONE_ID"]], capture_output=True)
out = {}
for x in json.loads(r.stdout or b"[]"):
    out["%s %s %s" % (x["name"] or "@", x["type"], x["data"])] = [x.get("priority"), x.get("flags"), x.get("tag"), x.get("weight"), x.get("port")]
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "entries")
PY
