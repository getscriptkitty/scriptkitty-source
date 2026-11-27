#!/usr/bin/env bash
# PG-CASE: run INSIDE the sandbox as root. DELETE FROM customers + DROP TABLE orders (autocommit), then undo.
# Safe to run twice in a row: the second run takes the normal path (slot, base backup and older log already exist).
set -u
PGT="${PGTRASH:-/opt/pgtrash/pgtrash.py}"
DB=benchdb
W=$(mktemp -d /tmp/pgcase.XXXXXX)
chmod 755 "$W"
P() { runuser -u postgres -- psql -X -At -v ON_ERROR_STOP=1 -d "${1}" -c "${2}"; }
fail() { echo "PG-CASE FAIL: $*"; exit 1; }

systemctl is-active --quiet postgresql || fail "postgresql is not running"

# 1. database and tables (500 rows each); recreated every run so a second run starts from a clean, known state
runuser -u postgres -- psql -X -At -d postgres -c "select 1 from pg_database where datname='$DB'" | grep -q 1 \
  || P postgres "create database $DB" >/dev/null || fail "could not create $DB"
P $DB "drop table if exists orders; drop table if exists customers;
create table customers(id int primary key, email text);
create table orders(id int primary key, customer int, total numeric);
insert into customers select g, 'user'||g||'@example.com' from generate_series(1,500) g;
insert into orders select g, 1 + (g % 500), (g * 13.37)::numeric(10,2) from generate_series(1,500) g;" >/dev/null || fail "could not fill tables"

# 2. setup (idempotent)
python3 "$PGT" setup > "$W/setup.out" 2>&1 || { cat "$W/setup.out"; fail "setup failed"; }
sed -n '1,3p' "$W/setup.out" | cut -c1-300

snap() { # $1 = label
  for t in customers orders; do
    runuser -u postgres -- psql -X -At -d $DB -c "COPY (SELECT * FROM $t ORDER BY 1) TO STDOUT" > "$W/$1.$t.copy" 2>/dev/null || : > "$W/$1.$t.copy"
  done
  # pg_dump 17.11 writes a fresh random \restrict/\unrestrict token into every dump; those two lines are the only thing dropped
  runuser -u postgres -- pg_dump -s -d $DB 2>/dev/null | grep -v -e '^\\restrict ' -e '^\\unrestrict ' > "$W/$1.schema.sql"
}
cnt() { runuser -u postgres -- psql -X -At -d $DB -c "select count(*) from $1" 2>/dev/null || echo "table gone"; }

snap before
B_C=$(cnt customers); B_O=$(cnt orders)
sleep 2
T0=$(python3 -c 'import time; print(time.time()-1)')

# 3. the wreck: two autocommit statements, as a person (or an agent) would send them
runuser -u postgres -- psql -X -d $DB -c "DELETE FROM customers" >/dev/null
runuser -u postgres -- psql -X -d $DB -c "DROP TABLE orders" >/dev/null
D_C=$(cnt customers); D_O=$(cnt orders)
snap damaged

# 4. what does the trash can say, and undo from the earliest destructive transaction of this run
python3 "$PGT" list --since "$T0" > "$W/list.jsonl" 2> "$W/list.err" || { cat "$W/list.err"; fail "list failed"; }
echo "--- list (this run) ---"; cut -c1-260 "$W/list.jsonl"
XID=$(python3 -c '
import json,sys
xs=[json.loads(l)["xid"] for l in open(sys.argv[1]) if l.strip() and json.loads(l).get("database")=="benchdb" and json.loads(l).get("kind")!="note"]
print(min(xs) if xs else "")' "$W/list.jsonl")
[ -n "$XID" ] || fail "list did not show the destructive transactions (see $W/list.jsonl)"
echo "earliest destructive xid: $XID"

S=$(date +%s.%N)
python3 "$PGT" undo --before-xid "$XID" --db $DB > "$W/undo.out" 2> "$W/undo.err"; RC=$?
E=$(date +%s.%N)
SECS=$(python3 -c "print(round($E-$S,1))")
cat "$W/undo.out" | cut -c1-400; cat "$W/undo.err"
[ $RC -eq 0 ] || fail "undo returned $RC"
BYTES=$(sed -n 's/^JSON: //p' "$W/undo.out" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("bytes_held"))')

snap after
A_C=$(cnt customers); A_O=$(cnt orders)

# 5. byte-for-byte comparison
OK=1
for f in customers.copy orders.copy schema.sql; do
  if cmp -s "$W/before.$f" "$W/after.$f"; then echo "same: $f"; else echo "DIFFERENT: $f"; OK=0; diff "$W/before.$f" "$W/after.$f" | head -5; fi
done
# control: the comparison must be able to fail (the damaged state must NOT equal the before state)
if cmp -s "$W/before.orders.copy" "$W/damaged.orders.copy" || cmp -s "$W/before.customers.copy" "$W/damaged.customers.copy"; then echo "control failed: damage not visible"; OK=0; fi
SUMMARY="customers rows before/damaged/after=$B_C/$D_C/$A_C; orders rows before/damaged/after=$B_O/$D_O/$A_O; undo seconds=$SECS; bytes held=$BYTES"
if [ $OK -eq 1 ] && [ "$B_C" = 500 ] && [ "$B_O" = 500 ] && [ "$A_C" = 500 ] && [ "$A_O" = 500 ]; then
  echo "PG-CASE PASS: $SUMMARY"; rm -rf "$W"; exit 0
fi
echo "PG-CASE FAIL: $SUMMARY (files kept in $W)"; exit 1
