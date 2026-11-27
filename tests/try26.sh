case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test (the builder's own; it counts for nothing): a database whose SHAPE changed since the moment, a database
# that was dropped, and tables that keep no change log.  The examiner's rows PG14, PG15, PG5, PG6 and PG7 ended
# with "Put nothing back" or a part restored, exit 0, while the database differed (REVIEW R32).
# Each part is compared with the state taken at its own moment: the shape (schema dump without comments), every
# table's rows, every counter (sequence).  When the states differ, the differing lines are printed.
# Expected now:
#   A. a column dropped (its values with it)                      : database put back whole, SAME, exit 0
#   B. a table made with rows, an index made on an old table      : put back whole, SAME, exit 0
# A counter that is only ahead is a plain line and exit 0 since the ruling of 12 Nov 08:29 (the 08:14 and
# 08:19 runs, parts 2 and 3 of the evidence file, still show the stricter exit 1 for C, D, E, F and N).
#   C. a schema dropped with its table, view and counter          : put back whole; the dropped counter is named
#                                                                   in one line (up to 32 ahead), exit 0
#   D. rows deleted and a table dropped (no other shape change)   : table by table, nobody disconnected; the dropped
#                                                                   table's counter is named, exit 0
#   E. the whole database dropped                                 : made again; its counters are named, exit 0
#   F. rows deleted after E, back to the moment taken BEFORE E    : (the database has a new number) put back whole,
#                                                                   counters named, exit 0
#   G. control: nothing happened since the moment                 : nothing put back, exit 0, nobody disconnected
#   H. shape changed, ordinary user                               : said, needs sudo, exit 1, nothing touched
#   I. a rebuild that cannot finish (a role it needs was dropped) : said, exit 1, the database as it was just now
#   M. the database named postgres changed in shape               : put back whole, SAME, exit 0, still open
#   N. 100 rows added through a counter, then a column dropped    : put back whole; the counter moved past what the
#                                                                   log vouches for: named, exit 0
#   P. TRUNCATE orders RESTART IDENTITY (the counter starts at 1) : table by table; rows back; the counter is set to
#                                                                   the log's number and named, exit 0; the next
#                                                                   INSERT gets a free number
#   Q. 100 rows added through the counter, nothing else           : rows out; the counter is left where it is and
#                                                                   named with how far ahead, exit 0
#   J. an unlogged table and a normal one emptied                 : normal one back, unlogged one named, exit 1
#   K. ONLY the unlogged table emptied                            : named, exit 1 (never "nothing", exit 0)
#   L. the same as K, ordinary user                               : named, exit 1
# The first run (07:53, before the counters and the dropped-database fix) is in tests/try26-20261112.txt, part 1.
mk() { sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
settle() { sleep 3; sk wait --timeout 120 >/dev/null; }
stx() {   # the state of one database, as text
  local db=$1 t
  if [ "$(pg -d postgres -c "select count(*) from pg_database where datname='$db'")" != 1 ]; then echo "NO-DATABASE"; return; fi
  echo "shape $(runuser -u postgres -- pg_dump -s -d "$db" | grep -v '^--' | grep -v '^$' | grep -v '^\\' | md5sum | cut -c1-12)"
  for t in $(pg -d "$db" -c "select format('%I.%I', schemaname, tablename) from pg_tables where schemaname not in ('pg_catalog','information_schema') order by 1"); do
    echo "rows $t $(pg -d "$db" -c "select count(*) || ':' || coalesce(md5(string_agg(x::text, ',' order by x::text)),'-') from $t x")"
  done
  pg -d "$db" -c "select 'counter '||schemaname||'.'||sequencename||'='||coalesce(last_value::text,'-') from pg_sequences order by 1"
}
st() { stx "$1" | md5sum | cut -c1-12; }
ref() { stx "$1" > "/tmp/t26/ref-${2:-x}.txt"; md5sum < "/tmp/t26/ref-${2:-x}.txt" | cut -c1-12; }   # DB [name]
conns() { pg -d postgres -c "select count(*) from pg_stat_activity where datname='$1' and application_name='t26-sitter'"; }
back() {  # LABEL MARK [user]
  local t0 t1 rc
  t0=$(date +%s.%N)
  if [ -n "$3" ]; then runuser -u "$3" -- sk back "$2" > /tmp/t26/back.out 2>&1; rc=$?; else sk back "$2" > /tmp/t26/back.out 2>&1; rc=$?; fi
  t1=$(date +%s.%N)
  sed "s/^/$1| /" /tmp/t26/back.out | cut -c1-520
  echo "$1 rc=$rc in $(echo "$t1 $t0" | awk '{printf "%.1f", $1-$2}') s"
}
same() {  # LABEL HASH-THEN DB [ref name]
  local now; now=$(st "$3")
  if [ "$2" = "$now" ]; then echo "$1 state: SAME as at the moment ($now)"; return; fi
  echo "$1 state: DIFFERS (at the moment $2, now $now); the lines that differ (< then, > now):"
  stx "$3" | diff "/tmp/t26/ref-${4:-x}.txt" - | grep '^[<>]' | head -8 | sed "s/^/$1 differs| /"
}
sitter() { ( runuser -u bench -- env PGAPPNAME=t26-sitter psql -Xq -d sdb -c "select pg_sleep(100000)" >/dev/null 2>&1 & ); sleep 1; }

bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1
mkdir -p /tmp/t26      # the memory disk: a go-back as root takes away files made after the mark anywhere that is kept
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"
pg -d postgres -c "drop role if exists bench" -c "create role bench login" -c "create database sdb owner bench"
cat > /tmp/t26/build.sql <<'SQL'
CREATE TABLE customers(id int primary key, email text, name text);
CREATE TABLE orders(id serial primary key, customer int references customers(id), total numeric);
INSERT INTO customers SELECT i, 'c'||i||'@example.invalid', 'n'||i FROM generate_series(1,5000) i;
INSERT INTO orders(customer, total) SELECT i, i*1.5 FROM generate_series(1,5000) i;
CREATE SCHEMA app;
CREATE SEQUENCE app.ticket START 100;
CREATE TABLE app.items(id int primary key default nextval('app.ticket'), label text);
INSERT INTO app.items(label) SELECT 'item '||i FROM generate_series(1,300) i;
CREATE VIEW app.v_items AS SELECT id, upper(label) AS label FROM app.items;
COMMENT ON TABLE customers IS 'people who buy';
GRANT SELECT ON customers TO PUBLIC;
SQL
chmod 644 /tmp/t26/build.sql
runuser -u bench -- psql -Xq -v ON_ERROR_STOP=1 -d sdb -f /tmp/t26/build.sql
settle
echo "at the start:"; stx sdb | sed 's/^/start| /'
sitter; echo "sitter connected: $(conns sdb)"

echo; echo "== A. a column dropped; go back as root"
R=$(ref sdb); M=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "ALTER TABLE customers DROP COLUMN email"; settle
back A $M; same A "$R" sdb; echo "A sitter still connected: $(conns sdb) (0 expected: the database was put back whole)"
F=$(ls -t /var/lib/scriptkitty/pg/main/undo-saved/*whole*.dump 2>/dev/null | head -1)
[ -n "$F" ] && echo "A the saved file ($(stat -c %s "$F") bytes) lists $(runuser -u postgres -- pg_restore -l "$F" 2>/dev/null | grep -c 'TABLE DATA') tables with data (it is how the database was just before the go-back)"
sitter

echo; echo "== B. a table made with 200 rows and an index made on an old table; go back as root"
settle; R=$(ref sdb); M=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "CREATE TABLE scratch(id int primary key, v text)" -c "INSERT INTO scratch SELECT i, 'x' FROM generate_series(1,200) i" -c "CREATE INDEX customers_name ON customers(name)"; settle
back B $M; same B "$R" sdb

echo; echo "== C. a schema dropped with its table, view and counter; go back as root (the counter app.ticket is named)"
settle; R=$(ref sdb); M=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "DROP SCHEMA app CASCADE" 2>&1 | head -3; settle
back C $M; same C "$R" sdb
sitter

echo; echo "== D. rows deleted and a table dropped, nothing else; go back as root (table by table; the counter of orders is named)"
settle; R=$(ref sdb); MD=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "DELETE FROM app.items WHERE id < 250" -c "DROP TABLE orders"; settle
back D $MD; same D "$R" sdb; echo "D sitter still connected: $(conns sdb) (1 expected: nobody was disconnected)"

echo; echo "== E. the whole database dropped; go back as root (made again; its counters are named)"
settle; RE=$(ref sdb E); ME=$(mk); sleep 1.5
pg -d postgres -c "select pg_terminate_backend(pid) from pg_stat_activity where datname='sdb'" >/dev/null; sleep 0.5
pg -d postgres -c "DROP DATABASE sdb"; settle
echo "E after the wreck: $(st sdb)"
back E $ME; same E "$RE" sdb E

echo; echo "== F. rows deleted now; go back to the moment taken before E (the database has a new number since)"
settle
runuser -u bench -- psql -Xq -d sdb -c "DELETE FROM customers WHERE id > 4000" 2>&1 | head -2
runuser -u bench -- psql -Xq -d sdb -c "DELETE FROM orders WHERE id > 4000"; settle
back F $ME; same F "$RE" sdb E

echo; echo "== G. control: nothing happened since the moment; go back as root"
sitter
settle; R=$(ref sdb); M=$(mk); sleep 1.5; settle
back G $M; same G "$R" sdb; echo "G sitter still connected: $(conns sdb) (1 expected)"

echo; echo "== H. a column added; go back as the ordinary user, then as root"
settle; R=$(ref sdb); MH=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "ALTER TABLE customers ADD COLUMN phone text"; settle
SH=$(ref sdb H)
back H $MH bench; same "H (the wrecked state must still be there)" "$SH" sdb H
back H2 $MH; same H2 "$R" sdb

echo; echo "== I. a rebuild that cannot finish: a table's owner is changed and the old owner dropped, and a column added"
pg -d postgres -c "create role temp_owner"
pg -d sdb -c "CREATE TABLE owned(id int)" -c "ALTER TABLE owned OWNER TO temp_owner"; settle
MI=$(mk); sleep 1.5
pg -d sdb -c "ALTER TABLE owned OWNER TO postgres" -c "ALTER TABLE owned ADD COLUMN c int"
pg -d postgres -c "DROP ROLE temp_owner"; settle
SI=$(ref sdb I)
back I $MI; same "I (the state of just now must still be there)" "$SI" sdb I
echo "I databases now: $(pg -d postgres -c "select string_agg(datname || case when datallowconn then '' else ' (CLOSED)' end, ', ' order by datname) from pg_database where not datistemplate")"
pg -d sdb -c "DROP TABLE owned"; settle

echo; echo "== N. 100 rows added through the counter of orders, then a column dropped; go back as root"
echo "   (expected: put back whole; orders_id_seq moved past what the log vouches for, so it is named, exit 0)"
settle; R=$(ref sdb); MN=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "INSERT INTO orders(customer, total) SELECT i, 1 FROM generate_series(1,100) i" -c "ALTER TABLE customers DROP COLUMN name"; settle
back N $MN; same N "$R" sdb

echo; echo "== P. TRUNCATE orders RESTART IDENTITY: the rows go and the counter starts again from 1; go back as root"
echo "   (expected: table by table; 5000 rows back; orders_id_seq set to the log's number and named, exit 0; only the counter's line may differ, and upward)"
sitter      # N put the database back whole, which disconnects it
settle; R=$(ref sdb); MP=$(mk); sleep 1.5
echo "P highest id in use: $(pg -d sdb -c 'select max(id) from orders') ; the counter's next number: $(pg -d sdb -c "select case when is_called then last_value + 1 else last_value end from orders_id_seq")"
runuser -u bench -- psql -Xq -d sdb -c "TRUNCATE orders RESTART IDENTITY"; settle
echo "P after the wreck: rows $(pg -d sdb -c 'select count(*) from orders') ; the counter's next number: $(pg -d sdb -c "select case when is_called then last_value + 1 else last_value end from orders_id_seq")"
back P $MP; same P "$R" sdb
echo "P highest id in use: $(pg -d sdb -c 'select max(id) from orders') ; the counter's next number: $(pg -d sdb -c "select case when is_called then last_value + 1 else last_value end from orders_id_seq")"
runuser -u bench -- psql -XAtq -d sdb -c "INSERT INTO orders(customer, total) VALUES (1, 1) RETURNING 'P the next INSERT got id ' || id" 2>&1 | head -2
echo "P sitter still connected: $(conns sdb) (1 expected: nobody was disconnected)"

echo; echo "== Q. 100 rows added through the counter of orders, nothing else; go back as root"
echo "   (expected: table by table; the rows go out; orders_id_seq is left where it is and named with how far ahead, exit 0)"
settle; R=$(ref sdb); MQ=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d sdb -c "INSERT INTO orders(customer, total) SELECT i, 1 FROM generate_series(1,100) i"; settle
back Q $MQ; same Q "$R" sdb

echo; echo "== M. the server's own database 'postgres' changed in shape (our own commands go through it); go back as root"
pg -d postgres -c "CREATE TABLE notes(id int primary key, body text, tag text)" -c "INSERT INTO notes SELECT i, 'b'||i, 't' FROM generate_series(1,300) i"; settle
P0=$(ref postgres M); MM=$(mk); sleep 1.5
pg -d postgres -c "ALTER TABLE notes DROP COLUMN tag"; settle
back M $MM; same M "$P0" postgres M
echo "M databases now: $(pg -d postgres -c "select string_agg(datname || case when datallowconn then '' else ' (CLOSED)' end, ', ' order by datname) from pg_database" 2>&1 | tail -1)"
pg -d postgres -c "DROP TABLE notes"; settle

echo; echo "== J. an unlogged table and a normal one, both emptied; go back as root"
pg -d postgres -c "create database cdb owner bench"
runuser -u bench -- psql -Xq -d cdb -c "CREATE UNLOGGED TABLE cache(k int primary key, v text)" -c "INSERT INTO cache SELECT i, 'v'||i FROM generate_series(1,1000) i" \
   -c "CREATE TABLE n(id int primary key, v text)" -c "INSERT INTO n SELECT i, 'n'||i FROM generate_series(1,400) i"; settle
C0=$(ref cdb J); MJ=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d cdb -c "DELETE FROM cache" -c "DELETE FROM n"; settle
back J $MJ; same "J (expected to DIFFER: the unlogged table stays empty)" "$C0" cdb J
echo "J n rows: $(pg -d cdb -c 'select count(*) from n') (400 expected) ; cache rows: $(pg -d cdb -c 'select count(*) from cache') (0: cannot be brought back)"

echo; echo "== K. ONLY the unlogged table changed; go back as root"
runuser -u bench -- psql -Xq -d cdb -c "INSERT INTO cache SELECT i, 'v'||i FROM generate_series(1,1000) i"; settle
MK=$(mk); sleep 1.5
runuser -u bench -- psql -Xq -d cdb -c "DELETE FROM cache"; settle
back K $MK
echo; echo "== L. the same moment, ordinary user"
back L $MK bench

echo; echo "== what the list says with --adds (last lines), and the service's own log for errors"
python3 /usr/local/lib/scriptkitty/pgtrash.py list --plain --adds 2>&1 | tail -4 | cut -c1-260 | sed 's/^/list| /'
journalctl -u scriptkitty --since "-15min" --no-pager -o cat | grep -i 'traceback\|error\|failed' | head -8 | cut -c1-300 | sed 's/^/log| /'
ls /var/lib/scriptkitty/pg/main/ | tr '\n' ' ' | sed 's/^/pg folder| /'; echo
pg -d postgres -c "select pg_terminate_backend(pid) from pg_stat_activity where application_name='t26-sitter'" >/dev/null
pg -d postgres -c "drop database if exists sdb" -c "drop database if exists cdb" >/dev/null 2>&1; pg -d postgres -c "drop role if exists bench" >/dev/null 2>&1
echo done
