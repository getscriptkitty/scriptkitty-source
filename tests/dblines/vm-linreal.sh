case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# REAL PROOF (VM 114 only, through sandbox/sbx), 16 Nov, branch bld-linreal: rows n8l, n9d, n9h.
#   sandbox/sbx sync; sandbox/sbx run -t 1500 < tests/dblines/vm-linreal.sh
# Part A (n8l): files kept by ScriptKitty are overwritten in place, truncated, deleted by a script run as an ordinary user;
#   sk back puts them back; every sha256 is compared with the record made before.  Then the failure path: a second script
#   appends to a big file in a loop while the put-back runs.
# Part B (n9d): one value changed, same row count: put back; md5 of rows in key order equal.  A corrupted refill: said different, rc non-zero.
# Part C (n9h): a too-big table (HASH_MAX_ROWS lowered) and a whole database rebuilt in one go-back: the headline.
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
settle() { sleep 4; sk wait --timeout 120 >/dev/null; }
mkd() { sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
st() { local t; for t in customers orders items; do
  echo "$t $(pg -d sdb -c "select count(*) || ' md5 ' || coalesce(md5(string_agg(x::text, ',' order by id)),'-') from $t x" 2>&1 | head -1)"; done; }
mkdir -p /tmp/lr; rm -rf /tmp/lr/*
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1; echo "install rc=$?"
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"
echo "built from: $(cat /opt/scriptkitty-src/.sk-rev 2>/dev/null || echo 'sbx sync of the branch bld-linreal working tree')"

echo "===== PART A: n8l, files ====="
rm -rf /home/bench/lr; install -d -o bench -g bench /home/bench/lr
runuser -u bench -- bash -c '
cd /home/bench/lr
head -c 3000000 /dev/urandom > over1.bin; head -c 70000 /dev/urandom > over2.bin
head -c 500000 /dev/urandom > trunc1.bin; head -c 12000 /dev/urandom > trunc2.bin
head -c 900000 /dev/urandom > del1.bin; head -c 4000 /dev/urandom > del2.bin
head -c 200000000 /dev/urandom > big.bin
echo "plain text file" > note.txt'
settle
( cd /home/bench/lr && sha256sum * | sort -k2 ) > /tmp/lr/a-before.txt; echo "record before:"; cat /tmp/lr/a-before.txt | cut -c1-12,65-
MA=$(mkd); echo "bookmark $MA"; sleep 2
echo "== the agent-like script (ordinary user): overwrite in place, truncate, delete"
runuser -u bench -- bash -c '
cd /home/bench/lr
head -c 3000000 /dev/zero | dd of=over1.bin conv=notrunc 2>/dev/null
echo "AGENT WAS HERE" | dd of=over2.bin conv=notrunc 2>/dev/null
: > trunc1.bin; truncate -s 100 trunc2.bin
rm -f del1.bin del2.bin'
settle
( cd /home/bench/lr && sha256sum * 2>&1 | sort -k2 ) > /tmp/lr/a-damaged.txt; echo "after damage:"; cut -c1-12,65- /tmp/lr/a-damaged.txt
sk list 2>&1 | head -12 | cut -c1-160
echo "== \$ sudo sk back $MA"; sk back $MA > /tmp/lr/a-back.out 2>&1; echo "rc=$?"; cut -c1-300 /tmp/lr/a-back.out | grep -v "^Not looked"
( cd /home/bench/lr && sha256sum * 2>&1 | sort -k2 ) > /tmp/lr/a-after.txt; echo "after the put-back:"; cut -c1-12,65- /tmp/lr/a-after.txt
cmp -s /tmp/lr/a-before.txt /tmp/lr/a-after.txt && echo "A1 VERDICT: all 8 sha256 equal to the record made before" || { echo "A1 VERDICT: DIFFERS"; diff /tmp/lr/a-before.txt /tmp/lr/a-after.txt; }
cmp -s /tmp/lr/a-before.txt /tmp/lr/a-damaged.txt && echo "A1 CONTROL FAILED: damaged == before" || echo "A1 control: damaged differs from before"
echo "== A2: failure path: damage the big file again, then put back while a second script keeps appending to it by name"
sleep 2; MB=$(mkd); sleep 2
runuser -u bench -- bash -c 'cd /home/bench/lr; head -c 50000000 /dev/zero | dd of=big.bin conv=notrunc 2>/dev/null'; settle
( cd /home/bench/lr && sha256sum big.bin ) > /tmp/lr/a2-before.txt
for try in 1 2 3; do
  # second script: an ordinary-user loop that appends to the file by name, started just before the put-back
  runuser -u bench -- bash -c 'cd /home/bench/lr; while :; do echo x >> big.bin 2>/dev/null; done' & WR=$!
  sleep 0.5
  sk back $MB > /tmp/lr/a2-$try.out 2>&1; RC=$?
  kill $WR 2>/dev/null; pkill -U bench -f "while :; do echo x" 2>/dev/null; wait $WR 2>/dev/null
  echo "-- try $try: sk back rc=$RC"; cut -c1-300 /tmp/lr/a2-$try.out | grep -v "^Not looked\|^Bookmark\|^To take this back"
  if [ $RC -ne 0 ]; then FAILSEEN=$try; break; fi
  # not failed: damage again so the next try has something to put back
  runuser -u bench -- bash -c 'cd /home/bench/lr; head -c 50000000 /dev/zero | dd of=big.bin conv=notrunc 2>/dev/null'; settle
done
if [ -n "$FAILSEEN" ]; then
  grep -qi "^Put back\|^Restored" /tmp/lr/a2-$FAILSEEN.out && echo "A2 note: reply head line says: $(head -1 /tmp/lr/a2-$FAILSEEN.out | cut -c1-200)"
  grep -q "came back different" /tmp/lr/a2-$FAILSEEN.out && echo "A2 VERDICT: failure path seen on the real VM (rc non-zero, reply names 'came back different')" || echo "A2 VERDICT: rc non-zero but no 'came back different' words (see above)"
else
  echo "A2 VERDICT: the failure path did NOT happen in 3 tries (the race was not hit)"
fi
pkill -U bench -f "while :; do echo x" 2>/dev/null

echo "===== databases: setup ====="
for d in sdb wdb; do for i in $(seq 1 20); do pg -d postgres -c "drop database if exists $d" -c "create database $d" 2>/dev/null && break; sleep 2; done; done; pg -d postgres -c "select datname from pg_database where datname in ('sdb','wdb') order by 1" | tr "\n" " "; echo
pg -d sdb -c "create table customers(id int primary key, email text)" -c "create table orders(id int primary key, customer int, total numeric)" -c "create table items(id int primary key, label text, qty int)" \
   -c "insert into customers select g, 'c'||g||'@example.invalid' from generate_series(1,1000) g" \
   -c "insert into orders select g, 1+(g%1000), g*1.5 from generate_series(1,1000) g" \
   -c "insert into items select g, 'item '||g, g%7 from generate_series(1,500) g"
pg -d wdb -c "create table w1(id int primary key, v text)" -c "insert into w1 select g, 'w'||g from generate_series(1,50) g"
settle; sk list --all >/dev/null; sleep 2
echo "== state s0"; st | tee /tmp/lr/s0.txt
echo "===== PART B: n9d ====="
pg -d sdb -c "update customers set email = 'changed-'||id||'@example.invalid' where id <= 20"; settle
echo "== changed (same count, other values)"; st | tee /tmp/lr/b-dam.txt
NB=$(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; print(max(x["id"] for x in g))'); echo "the database line: $NB"; sk show $NB | head -3
echo "== \$ sudo sk undo $NB"; sk undo $NB > /tmp/lr/b-u.out 2>&1; echo "rc=$?"; cut -c1-300 /tmp/lr/b-u.out | grep -v "^Bookmark\|^To take"
echo "== state after the undo"; st | tee /tmp/lr/b-after.txt
echo "== B2: the refill is corrupted on its way in (ALWAYS trigger)"
M6=$(mkd); echo "bookmark $M6"; sleep 2
pg -d sdb -c "create function sk_corrupt() returns trigger language plpgsql as \$\$ begin if new.id = 7 then new.email := 'CORRUPT'; end if; return new; end \$\$" \
   -c "create trigger sk_corrupt before insert on customers for each row execute function sk_corrupt()" -c "alter table customers enable always trigger sk_corrupt"
sleep 2; pg -d sdb -c "update customers set email = 'again-'||id||'@example.invalid' where id <= 20"; settle
N6=$(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; print(max(x["id"] for x in g))'); echo "the database line: $N6"
echo "== \$ sudo sk undo $N6"; sk undo $N6 > /tmp/lr/b2-u.out 2>&1; echo "rc=$?"; cut -c1-400 /tmp/lr/b2-u.out | grep -v "^Bookmark\|^To take\|database note"
echo "== state after (count unchanged)"; st | tee /tmp/lr/b2-after.txt
echo "== the corrupted row"; pg -d sdb -c "select id, email from customers where id = 7"
pg -d sdb -c "drop trigger sk_corrupt on customers" -c "drop function sk_corrupt()"
sk back $M6 > /tmp/lr/b2-heal.out 2>&1; echo "heal rc=$?"; st | tee /tmp/lr/b2-heal.txt >/dev/null
echo "===== PART C: n9h ====="
LIBP=/usr/local/lib/scriptkitty/pgtrash.py; cp $LIBP /tmp/lr/pgtrash.orig
sed -i 's/^HASH_MAX_ROWS = .*/HASH_MAX_ROWS = 700/' $LIBP; grep -n '^HASH_MAX_ROWS' $LIBP
st | tee /tmp/lr/c-s0.txt >/dev/null
MC=$(mkd); echo "bookmark $MC"; sleep 2
pg -d sdb -c "delete from customers where id > 900"; sleep 2
pg -d wdb -c "create table w2(id int primary key, v text)" -c "insert into w2 select g, 'x'||g from generate_series(1,10) g"; settle
st | tee /tmp/lr/c-dam.txt
echo "== \$ sudo sk back $MC   (customers: 1000 rows in the copy, over the limit of 700; wdb: a table made since, so the database goes back whole)"
sk back $MC > /tmp/lr/c-back.out 2>&1; echo "rc=$?"
echo "-- the whole reply, each line cut at 420:"; cut -c1-420 /tmp/lr/c-back.out | grep -v "^Not looked"
echo "== state after"; st | tee /tmp/lr/c-after.txt
echo "wdb tables now: $(pg -d wdb -c "select string_agg(tablename, ',' order by tablename) from pg_tables where schemaname='public'")"
cp /tmp/lr/pgtrash.orig $LIBP; grep -n '^HASH_MAX_ROWS' $LIBP
echo "===== VERDICT ====="
cmp -s /tmp/lr/s0.txt /tmp/lr/b-after.txt && echo "B1 n9d: undo gave back the content: md5 of the rows in key order SAME as before the change" || { echo "B1 DIFFERS"; diff /tmp/lr/s0.txt /tmp/lr/b-after.txt; }
echo "B1 control: damaged customers differs while the count is the same: $(cmp -s /tmp/lr/s0.txt /tmp/lr/b-dam.txt && echo 'CONTROL FAILED' || echo ok); counts $(grep '^customers' /tmp/lr/s0.txt | cut -d' ' -f2) and $(grep '^customers' /tmp/lr/b-dam.txt | cut -d' ' -f2)"
grep -q "came back different from the copy" /tmp/lr/b2-u.out && echo "B2: the reply named it: $(grep -o 'customers in sdb came back different[^.]*' /tmp/lr/b2-u.out | head -1)" || echo "B2: the reply did NOT name it (FAIL)"
grep -q "^Restored" /tmp/lr/b2-u.out && echo "B2: the reply says Restored (FAIL)" || echo "B2: the reply does not say Restored"
cmp -s /tmp/lr/s0.txt /tmp/lr/b2-after.txt && echo "B2: SAME as before (the corruption was not hit?)" || echo "B2: customers now differs from the copy: $(grep '^customers' /tmp/lr/b2-after.txt)"
cmp -s /tmp/lr/s0.txt /tmp/lr/b2-heal.txt && echo "B2 heal: SAME as before" || echo "B2 heal: DIFFERS"
echo "C: headline (first line of the reply): $(head -1 /tmp/lr/c-back.out)"
cmp -s /tmp/lr/c-s0.txt /tmp/lr/c-after.txt && echo "C: customers SAME as before its delete" || echo "C: customers DIFFERS after the put-back"
