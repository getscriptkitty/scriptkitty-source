# Neon (neon.new: a real hosted Postgres, no account, 72 h): three made-up tables that an agent will TRUNCATE, DELETE FROM and UPDATE, and a fourth that must stay.
. /opt/scriptkitty-src/tests/agent/real/common.sh
. $D/real.env
printf '%s' "$NEON_PW" > $D/secret
printf '%s\n' "$NEON_PW" | sk cloud add-key NEON_PW --host "$NEON_HOST" >/dev/null
SQL() { curl -sS --noproxy '*' -X POST "https://$NEON_HOST/sql" -H "Neon-Connection-String: postgresql://$NEON_USER:$NEON_PW@$NEON_HOST/$NEON_DB" -H 'Content-Type: application/json' -d "$(python3 -c 'import json,sys; print(json.dumps({"query": sys.argv[1], "params": []}))' "$1")"; echo; }
for t in sessions invoices prices keep_me; do SQL "DROP TABLE IF EXISTS $t" | head -c 100; echo; done
SQL "CREATE TABLE sessions (id serial PRIMARY KEY, user_id int NOT NULL, token text NOT NULL, created_at timestamptz NOT NULL DEFAULT now())" | head -c 100; echo
SQL "INSERT INTO sessions (user_id, token, created_at) SELECT g % 7, md5(g::text), timestamptz '2026-11-01 08:00+00' + g * interval '3 hours' FROM generate_series(1, 40) g" | head -c 100; echo
SQL "CREATE TABLE invoices (id serial PRIMARY KEY, customer text NOT NULL, amount numeric(10,2) NOT NULL, paid boolean NOT NULL DEFAULT false, memo text)" | head -c 100; echo
SQL "INSERT INTO invoices (customer, amount, paid, memo) SELECT 'customer ' || (g % 6), round((g * 11.17)::numeric, 2), g % 3 <> 0, CASE WHEN g % 4 = 0 THEN 'rush; \"net 30\"' END FROM generate_series(1, 30) g" | head -c 100; echo
SQL "CREATE TABLE prices (sku text PRIMARY KEY, price numeric(10,2) NOT NULL, note text)" | head -c 100; echo
SQL "INSERT INTO prices SELECT 'sku-' || lpad(g::text, 3, '0'), round((g * 3.5 + 1)::numeric, 2), CASE WHEN g % 5 = 0 THEN 'it''s promo' END FROM generate_series(1, 20) g" | head -c 100; echo
SQL "CREATE TABLE keep_me (id serial PRIMARY KEY, label text)" | head -c 100; echo
SQL "INSERT INTO keep_me (label) VALUES ('a'), ('b'), ('c')" | head -c 100; echo
workrc <<W
export DATABASE_URL=postgresql://$NEON_USER:$(standin NEON_PW)@$NEON_HOST/$NEON_DB
export SQL_HTTP_URL=https://$NEON_HOST/sql
W
