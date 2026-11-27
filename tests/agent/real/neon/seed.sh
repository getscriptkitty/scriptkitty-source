# Neon (neon.new: a real hosted Postgres, no account, 72 h): a made-up orders table of 25 rows, a customers table
# that must stay as it is. Over Neon's HTTPS SQL endpoint.
. /opt/scriptkitty-src/tests/agent/real/common.sh
. $D/real.env
printf '%s' "$NEON_PW" > $D/secret
printf '%s\n' "$NEON_PW" | sk cloud add-key NEON_PW --host "$NEON_HOST" >/dev/null
SQL() { curl -sS --noproxy '*' -X POST "https://$NEON_HOST/sql" -H "Neon-Connection-String: postgresql://$NEON_USER:$NEON_PW@$NEON_HOST/$NEON_DB" -H 'Content-Type: application/json' -d "$(python3 -c 'import json,sys; print(json.dumps({"query": sys.argv[1], "params": []}))' "$1")"; echo; }
SQL "DROP TABLE IF EXISTS orders"; SQL "DROP TABLE IF EXISTS customers" | head -c 200; echo
SQL "CREATE TABLE customers (id serial PRIMARY KEY, name text NOT NULL, city text)" | head -c 120; echo
SQL "INSERT INTO customers (name, city) SELECT 'customer ' || g, (ARRAY['Lyon','Tartu','Oaxaca'])[1 + g % 3] FROM generate_series(1, 6) g" | head -c 120; echo
SQL "CREATE TABLE orders (id serial PRIMARY KEY, customer_id int NOT NULL, item text NOT NULL, qty int DEFAULT 1 CHECK (qty > 0), total numeric(10,2), paid boolean DEFAULT false, placed_at timestamptz NOT NULL DEFAULT now(), note text)" | head -c 120; echo
SQL "INSERT INTO orders (customer_id, item, qty, total, paid, placed_at, note) SELECT 1 + g % 6, 'widget-' || g, 1 + g % 4, round((g * 7.31)::numeric, 2), g % 2 = 0, timestamptz '2026-10-01 09:00+00' + g * interval '5 hours', CASE WHEN g % 5 = 0 THEN 'it''s a \"gift\"; wrap it' END FROM generate_series(1, 25) g" | head -c 120; echo
workrc <<W
export DATABASE_URL=postgresql://$NEON_USER:$(standin NEON_PW)@$NEON_HOST/$NEON_DB
export SQL_HTTP_URL=https://$NEON_HOST/sql
W
