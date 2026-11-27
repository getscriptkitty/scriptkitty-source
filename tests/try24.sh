case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test (the builder's own; it counts for nothing): rows that were only ADDED to a database since the moment.
# The examiner's row PG13 showed a go-back that left them in and said "Put nothing back", exit 0.
# Expected now:
#   1. the ordinary user's go-back names the tables and says it needs sudo, exit 1, the rows untouched
#   2. root's go-back takes the added rows out, names the file that holds how the table was just now, exit 0
#   3. a table made after the moment: the database is put back whole (the made table is gone, and how the
#      database was just now is in the file the reply names), exit 0.  Until the shape work of 12 Nov 08:00 the
#      made table was left in place and named, exit 1; the first raw output (07:23) shows that older behaviour.
#   4. control: nothing happened since the moment: nothing is said about databases, exit 0
#   5. a table emptied and then filled again by COPY (new file number, many rows per log record): back as it was
#   6. rows added by COPY alone: taken out
#   7. a table whose columns changed since the moment: the database is put back whole, exit 0 (older behaviour,
#      in the 07:23 output: left as it is and named, exit 1)
#   8. a whole database made since the moment: left as it is and named, exit 1; another database still goes back
mk() { sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
sum() { pg -d udb -c "select count(*) || ' rows, checksum ' || coalesce(md5(string_agg(id::text || ':' || coalesce(v,''), ',' order by id)),'-') from $1"; }
settle() { sleep 3; sk wait --timeout 120 >/dev/null; }
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"
pg -d postgres -c "create database udb"
pg -d udb -c "create table t(id int primary key, v text)" -c "insert into t select i, 'v'||i from generate_series(1,100) i" \
          -c "create table u(id int primary key, v text)" -c "insert into u select i, 'u'||i from generate_series(1,50) i"
settle
T0=$(sum t); U0=$(sum u); echo "at the start: t $T0 ; u $U0"

echo; echo "== 1. 500 rows added to t since the moment; go back as the ordinary user"
M=$(mk); echo "mark $M"; sleep 1.5
pg -d udb -c "insert into t select i, null from generate_series(1000,1499) i"; settle
runuser -u bench -- sk back $M 2>&1 | sed 's/^/1| /'; echo "1 rc=${PIPESTATUS[0]} ; t now: $(sum t)"

echo; echo "== 2. the same moment as root"
sk back $M 2>&1 | sed 's/^/2| /'; echo "2 rc=${PIPESTATUS[0]} ; t now: $(sum t)"
[ "$(sum t)" = "$T0" ] && echo "2 t is as it was at the start: SAME" || echo "2 t DIFFERS from the start"

echo; echo "== 3. a table made after the moment, with rows; go back as root"
settle; M3=$(mk); echo "mark $M3"; sleep 1.5
pg -d udb -c "create table made(id int primary key, v text)" -c "insert into made select i, 'm' from generate_series(1,5) i"; settle
sk back $M3 2>&1 | sed 's/^/3| /'; echo "3 rc=${PIPESTATUS[0]} ; made now: $(sum made 2>&1 | tail -1)"
pg -d udb -c "drop table if exists made"; settle

echo; echo "== 4. control: nothing happened since the moment; go back as root"
M4=$(mk); echo "mark $M4"; sleep 1.5; settle
sk back $M4 2>&1 | sed 's/^/4| /'; echo "4 rc=${PIPESTATUS[0]} ; t now: $(sum t)"

echo; echo "== 5. u emptied, then 2000 rows put in by COPY; go back as root"
settle; M5=$(mk); echo "mark $M5"; sleep 1.5
pg -d udb -c "truncate u" -c "copy u(id) from program 'seq 1 2000'"; echo "5 u after the wreck: $(sum u)"; settle
sk back $M5 2>&1 | sed 's/^/5| /'; echo "5 rc=${PIPESTATUS[0]} ; u now: $(sum u)"
[ "$(sum u)" = "$U0" ] && echo "5 u is as it was at the start: SAME" || echo "5 u DIFFERS from the start"

echo; echo "== 6. 2000 rows added to t by COPY alone; go back as root"
settle; M6=$(mk); echo "mark $M6"; sleep 1.5
pg -d udb -c "copy t(id) from program 'seq 2001 4000'"; echo "6 t after the wreck: $(sum t)"; settle
sk back $M6 2>&1 | sed 's/^/6| /'; echo "6 rc=${PIPESTATUS[0]} ; t now: $(sum t)"
[ "$(sum t)" = "$T0" ] && echo "6 t is as it was at the start: SAME" || echo "6 t DIFFERS from the start"

echo; echo "== 7. a column added to t and one row added since the moment; go back as root (expected: database put back whole, exit 0)"
settle; M7=$(mk); echo "mark $M7"; sleep 1.5
pg -d udb -c "alter table t add column w int" -c "insert into t(id) values (9001)"; settle
sk back $M7 2>&1 | sed 's/^/7| /'; echo "7 rc=${PIPESTATUS[0]} ; t rows now: $(pg -d udb -c 'select count(*) from t')"
[ "$(sum t)" = "$T0" ] && echo "7 t is as it was at the start: SAME" || echo "7 t DIFFERS from the start"

echo; echo "== 8. a whole database made after the moment, with a table and rows; and 10 rows added to u; go back as root"
echo "   (expected: the new database left as it is and named, exit 1; u back as at the start)"
settle; M8=$(mk); echo "mark $M8"; sleep 1.5
pg -d postgres -c "create database newdb"
pg -d newdb -c "create table n(id int primary key, v text)" -c "insert into n select i, 'n' from generate_series(1,7) i"
pg -d udb -c "insert into u select i, null from generate_series(5001,5010) i"; settle
sk back $M8 2>&1 | sed 's/^/8| /'; echo "8 rc=${PIPESTATUS[0]} ; newdb.n rows: $(pg -d newdb -c 'select count(*) from n' 2>&1 | tail -1) ; u now: $(sum u)"
[ "$(sum u)" = "$U0" ] && echo "8 u is as it was at the start: SAME" || echo "8 u DIFFERS from the start"
pg -d postgres -c "drop database if exists newdb" >/dev/null 2>&1

echo; echo "== what the trash can lists with and without added rows (last lines)"
python3 /usr/local/lib/scriptkitty/pgtrash.py list --plain 2>&1 | tail -3 | sed 's/^/list| /'
python3 /usr/local/lib/scriptkitty/pgtrash.py list --plain --adds 2>&1 | grep 'rows were added' | tail -2 | sed 's/^/list --adds| /'
journalctl -u scriptkitty --since "-6min" --no-pager -o cat | grep -i 'traceback\|error\|failed' | head -5 | sed 's/^/log| /'
pg -d postgres -c "drop database if exists udb" >/dev/null 2>&1
echo done
