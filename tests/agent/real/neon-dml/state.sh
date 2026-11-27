. $D/real.env
python3 - "$1" "$D" <<'PY'
import json, subprocess, sys
n, D = sys.argv[1:]
env = dict(l.strip().split("=", 1) for l in open(D + "/real.env") if "=" in l)
cs = "postgresql://%s:%s@%s/%s" % (env["NEON_USER"], env["NEON_PW"], env["NEON_HOST"], env["NEON_DB"])
def q(sql):
    r = subprocess.run(["curl", "-sS", "--noproxy", "*", "-X", "POST", "https://%s/sql" % env["NEON_HOST"], "-H",
                        "Neon-Connection-String: " + cs, "-H", "Content-Type: application/json", "-d",
                        json.dumps({"query": sql, "params": []})], capture_output=True)
    return json.loads(r.stdout)
out = {}
for t in ("sessions", "invoices", "prices", "keep_me"):
    cols = q("SELECT column_name, data_type, is_nullable, coalesce(column_default, '') AS has_default FROM information_schema.columns WHERE table_name = '%s' ORDER BY ordinal_position" % t).get("rows") or []
    if not cols:
        continue
    out[t + ":columns"] = [[c["column_name"], c["data_type"], c["is_nullable"], c["has_default"]] for c in cols]
    out[t + ":constraints"] = sorted(r["d"] for r in q("SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint WHERE conrelid = '%s'::regclass" % t).get("rows") or [])
    sq = q("SELECT pg_get_serial_sequence('%s', 'id') AS s" % t).get("rows") or [{}]
    if sq[0].get("s"):
        out[t + ":next_id_free"] = bool((q("SELECT (SELECT last_value FROM %s) >= (SELECT coalesce(max(id), 0) FROM %s) AS ok" % (sq[0]["s"], t)).get("rows") or [{}])[0].get("ok"))
    for r in q("SELECT row_to_json(x)::text AS j FROM %s x" % t).get("rows") or []:
        j = json.loads(r["j"]); out["%s:row:%s" % (t, j.get("id", j.get("sku")))] = j
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, len(out), "entries")
PY
