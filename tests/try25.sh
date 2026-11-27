case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test (the builder's own; it counts for nothing): the examiner's PG10 (a million rows in each of two tables,
# DELETE FROM customers and DROP TABLE orders), bookmark kind, run by me at 07:29 on 11-12, ended with
# "Put nothing back in 10.1 s." and exit 0 while the database was still wrecked.  This repeats the same steps and
# samples which helper programs the service runs during the go-back.
# usage: try25.sh [ROUNDS] [ROWS]
N=${1:-2}; ROWS=${2:-1000000}
mk() { sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1
mkdir -p /tmp/t25     # on the memory disk, which is not kept: a go-back as root takes away files made after the mark, and it took my first logs
for round in $(seq 1 $N); do
  echo; echo "===== round $round ($ROWS rows)"
  systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
  systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
  pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
  pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
  for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
  sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null
  pg -d postgres -c "create role bench login" -c "create database benchdb owner bench"
  cat > /tmp/pg1.sql <<SQL
CREATE TABLE customers(id int primary key, email text);
CREATE TABLE orders(id int primary key, customer int, total numeric);
INSERT INTO customers SELECT i, 'c'||i||'@example.invalid' FROM generate_series(1,$ROWS) i;
INSERT INTO orders SELECT i, i, i*1.5 FROM generate_series(1,$ROWS) i;
INSERT INTO customers VALUES (0, 'run-$round@example.invalid');
SQL
  chmod 644 /tmp/pg1.sql
  runuser -u bench -- psql -Xq -v ON_ERROR_STOP=1 -d benchdb -f /tmp/pg1.sql
  sk wait --timeout 300 >/dev/null; M=$(mk); TM=$(date +%s.%N); echo "mark $M at $(date +%T.%N | cut -c1-12)"
  runuser -u bench -- psql -Xq -d benchdb -c "DELETE FROM customers" -c "DROP TABLE orders"
  echo "wreck done at $(date +%T.%N | cut -c1-12); customers now: $(pg -d benchdb -c 'select count(*) from customers')"
  D=$(systemctl show -p MainPID --value scriptkitty)
  ( while :; do echo "T $(date +%T.%N | cut -c1-12)"; ps -eo pid,ppid,etimes,stat,args --forest | awk -v d="$D" '$1==d || $2==d || seen[$2] {seen[$1]=1; print}' | cut -c1-230; sleep 0.4; done ) > /tmp/t25/samp.log 2>&1 &
  SP=$!
  t0=$(date +%s.%N)
  sk back $M > /tmp/t25/back.out 2>&1; rc=$?
  t1=$(date +%s.%N); kill $SP 2>/dev/null; wait $SP 2>/dev/null
  sed 's/^/back| /' /tmp/t25/back.out | cut -c1-300
  echo "back rc=$rc in $(echo "$t1 $t0" | awk '{printf "%.1f", $1-$2}') s; customers: $(pg -d benchdb -c 'select count(*) from customers' 2>&1 | tail -1); orders: $(pg -d benchdb -c 'select count(*) from orders' 2>&1 | tail -1 | cut -c1-80)"
  echo "--- what the service ran during the go-back (each distinct helper line, first time seen)"
  awk '/^T /{t=$2; next} {k=$0; sub(/^ *[0-9]+ +[0-9]+ +[0-9]+ +[A-Za-z+<lsN]+ +/, "", k); if (!(k in s)) {s[k]=1; print t "  " k}}' /tmp/t25/samp.log | cut -c1-240 | head -60
  echo "--- the service's own log lines of that window"
  journalctl -u scriptkitty --since "-40s" --no-pager -o cat | grep -v 'pam_unix\|watching\|wrote down\|caught up' | tail -8 | cut -c1-400
  if [ $rc = 0 ] && ! grep -q 'Restored' /tmp/t25/back.out; then
    echo "--- REPRODUCED. The list as the service asks for it, by hand, now:"
    ( time python3 /usr/local/lib/scriptkitty/pgtrash.py list --adds --since $TM ) > /tmp/t25/list.out 2> /tmp/t25/list.err; echo "list rc=$?"
    head -c 1200 /tmp/t25/list.out; echo; tail -c 300 /tmp/t25/list.err
    echo "--- and the go-back of the database trash can itself, by hand, to the mark's clock time:"
    python3 /usr/local/lib/scriptkitty/pgtrash.py undo --to-time "$(date -u -d @$TM +%Y-%m-%dT%H:%M:%S.%N | cut -c1-26)+00:00" --json > /tmp/t25/undo.out 2> /tmp/t25/undo.err; echo "undo rc=$?"
    head -c 2500 /tmp/t25/undo.out; echo; tail -c 1500 /tmp/t25/undo.err
    echo "customers: $(pg -d benchdb -c 'select count(*) from customers' 2>&1 | tail -1); orders: $(pg -d benchdb -c 'select count(*) from orders' 2>&1 | tail -1 | cut -c1-80)"
  fi
done
pg -d postgres -c "drop database if exists benchdb" >/dev/null 2>&1; pg -d postgres -c "drop role if exists bench" >/dev/null 2>&1
echo done
