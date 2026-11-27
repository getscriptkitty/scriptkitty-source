case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# REAL PROOF (VM 114 only, through sandbox/sbx): the steps of tests/db-cli-20261116.txt again, with the code that lists
# database changes as numbered lines and undoes them by number.
#   sandbox/sbx sync; sandbox/sbx run -t 1500 < tests/dblines/vm-db-cli.sh
# Step 1 setup + damage; step 2 sk / sk list show the changes; step 3 sk undo N on the DROP, DELETE and UPDATE lines, compare
# after each; step 4 damage again and sk back to a bookmark taken before step 1, compare.  Hash = rows + md5 of ordered rows.
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
settle() { sleep 4; sk wait --timeout 120 >/dev/null; }
st() { local t; for t in customers orders items; do
  echo "$t $(pg -d sdb -c "select count(*) || ' md5 ' || coalesce(md5(string_agg(x::text, ',' order by x::text)),'-') from $t x" 2>&1 | head -1)"; done; }
mkdir -p /tmp/db4
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1; echo "install rc=$?"
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"
pg -d postgres -c "drop database if exists sdb" -c "create database sdb"
pg -d sdb -c "create table customers(id int primary key, email text)" -c "create table orders(id int primary key, customer int, total numeric)" -c "create table items(id int primary key, label text, qty int)" \
   -c "insert into customers select g, 'c'||g||'@example.invalid' from generate_series(1,1000) g" \
   -c "insert into orders select g, 1+(g%1000), g*1.5 from generate_series(1,1000) g" \
   -c "insert into items select g, 'item '||g, g%7 from generate_series(1,500) g"
settle
echo "== sk list once before the damage (the service learns the names of the tables)"; sk list --all | tail -3
echo "== state s0 (start)"; st | tee /tmp/db4/s0.txt
echo "== bookmark"; M=$(sk mark | grep -o 'm[0-9][0-9]*' | head -1); echo "bookmark $M"; sleep 2
pg -d sdb -c "delete from customers where id > 600"; sleep 2
pg -d sdb -c "update items set label = 'changed '||id where id <= 100"; sleep 2
pg -d sdb -c "drop table orders"
settle
echo "== damaged"; st | tee /tmp/db4/dam.txt
echo "===== RAW: sk, sk list ====="
echo "== \$ sk"; sk; echo "rc=$?"
echo "== \$ sk list"; sk list; echo "rc=$?"
echo "== \$ sk list --json (database parts)"; sk list --json | python3 -c 'import sys,json; [print(g["id"], g.get("what"), "|", g.get("where"), "|", g.get("who")) for g in json.load(sys.stdin)["groups"] if g.get("db")]'
echo "== \$ sk list --all"; sk list --all | grep -c "sdb"
echo "== \$ sk show (the DROP line)"
LN=$(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; print(" ".join(str(x["id"]) for x in g))'); echo "database line numbers: $LN"
set -- $LN; N_DEL=$1; N_UPD=$2; N_DROP=$3
sk show $N_DROP
echo "===== RAW: step 3, undo by number ====="
echo "== \$ sudo sk undo $N_DROP   (the DROP TABLE line)"; sk undo $N_DROP > /tmp/db4/u1.out 2>&1; echo "rc=$?"; cut -c1-420 /tmp/db4/u1.out
echo "== state after undoing only the DROP line"; st | tee /tmp/db4/a1.txt
echo "== \$ sudo sk undo $N_DEL   (the DELETE line)"; sk undo $N_DEL > /tmp/db4/u2.out 2>&1; echo "rc=$?"; cut -c1-420 /tmp/db4/u2.out
echo "== state after the DROP and DELETE lines (items must still be the damaged one)"; st | tee /tmp/db4/a2.txt
echo "== \$ sudo sk undo $N_UPD   (the UPDATE line)"; sk undo $N_UPD > /tmp/db4/u3.out 2>&1; echo "rc=$?"; cut -c1-420 /tmp/db4/u3.out
echo "== state after all three"; st | tee /tmp/db4/a3.txt
settle
echo "== \$ sk list (after the undos: the three lines marked undone, no line for the put-back itself)"; sk list --all | grep "sdb"
echo "== \$ sk undo $N_DROP again"; sk undo $N_DROP; echo "rc=$?"
echo "== \$ sk undo 99999 (no such number)"; sk undo 99999; echo "rc=$?"
echo "== \$ sk show 99999"; sk show 99999; echo "rc=$?"
echo "== \$ sk undo 99999 as an ordinary user"; runuser -u bench -- sk undo 99999; echo "rc=$?"
echo "== \$ sk list as an ordinary user"; runuser -u bench -- sk list; echo "rc=$?"
echo "== \$ sk undo $N_UPD as an ordinary user (already undone)"; runuser -u bench -- sk undo $N_UPD; echo "rc=$?"
echo "===== RAW: step 4, damage again, sk back $M ====="
pg -d sdb -c "delete from customers where id > 300"; sleep 2; pg -d sdb -c "drop table orders"; sleep 2; pg -d sdb -c "update items set qty = 99"; settle
echo "== damaged again"; st | tee /tmp/db4/dam2.txt
echo "== the other (file) lines of the diary before the go-back"; sk list --all | grep -v "database user" | tail -8
echo "== \$ sudo sk back $M"; sk back $M > /tmp/db4/b.out 2>&1; echo "rc=$?"; cut -c1-300 /tmp/db4/b.out
echo "== state after sk back"; st | tee /tmp/db4/a4.txt
settle; echo "== \$ sk list (after sk back: the go-back's own writes must not be listed as lines)"; sk list --all | grep "sdb"
echo "===== RAW: step 5 (16 Nov, second pass): ONE value changed, the count the same; undo by number must give ok with the same CONTENT ====="
st | tee /tmp/db4/s5.txt
pg -d sdb -c "update customers set email = 'changed-'||id||'@example.invalid' where id <= 20"; settle
echo "== changed (same count, other values)"; st | tee /tmp/db4/dam5.txt
N5=$(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; print(max(x["id"] for x in g))'); echo "the new database line: $N5"
sk show $N5 | head -3
echo "== \$ sudo sk undo $N5"; sk undo $N5 > /tmp/db4/u5.out 2>&1; echo "rc=$?"; cut -c1-300 /tmp/db4/u5.out
echo "== state after undo $N5"; st | tee /tmp/db4/a5.txt
echo "===== RAW: step 6: the refill is corrupted on its way in (an ALWAYS trigger on the table: it fires even for a put-back, which runs with triggers off) ====="
M6=$(sk mark | grep -o 'm[0-9][0-9]*' | head -1); echo "bookmark $M6"; sleep 2
st | tee /tmp/db4/s6.txt
pg -d sdb -c "create function sk_corrupt() returns trigger language plpgsql as \$\$ begin if new.id = 7 then new.email := 'CORRUPT'; end if; return new; end \$\$" \
   -c "create trigger sk_corrupt before insert on customers for each row execute function sk_corrupt()" -c "alter table customers enable always trigger sk_corrupt"
sleep 2; pg -d sdb -c "update customers set email = 'again-'||id||'@example.invalid' where id <= 20"; settle
N6=$(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; print(max(x["id"] for x in g))'); echo "the new database line: $N6"
echo "== \$ sudo sk undo $N6   (the refill goes through the trigger)"; sk undo $N6 > /tmp/db4/u6.out 2>&1; echo "rc=$?"; cut -c1-500 /tmp/db4/u6.out
echo "== state after that (count unchanged; one row differs from the copy)"; st | tee /tmp/db4/a6.txt
echo "== the corrupted row"; pg -d sdb -c "select id, email from customers where id = 7"
pg -d sdb -c "drop trigger sk_corrupt on customers" -c "drop function sk_corrupt()"
echo "== \$ sudo sk back $M6   (heals it; the trigger is gone from the table now)"; sk back $M6 > /tmp/db4/b6.out 2>&1; echo "rc=$?"; cut -c1-300 /tmp/db4/b6.out
echo "== state after sk back $M6"; st | tee /tmp/db4/h6.txt
echo "===== RAW: step 7: a table past the size limit is put back and SAID not to have had its rows checked (the limit is lowered to 700 rows in the installed copy, only for this step) ====="
LIBP=/usr/local/lib/scriptkitty/pgtrash.py; cp $LIBP /tmp/db4/pgtrash.orig
sed -i 's/^HASH_MAX_ROWS = .*/HASH_MAX_ROWS = 700/' $LIBP; grep -n '^HASH_MAX_ROWS' $LIBP
st | tee /tmp/db4/s7.txt
pg -d sdb -c "delete from customers where id > 900"; sleep 2; pg -d sdb -c "delete from items where id > 400"; settle
set -- $(sk list --json | python3 -c 'import sys,json; g=[g for g in json.load(sys.stdin)["groups"] if g.get("db")]; i=sorted(x["id"] for x in g); print(i[-1], i[-2])'); N7a=$1; N7b=$2
echo "== \$ sudo sk undo $N7a   (the newest line: the items delete, 500 rows is under the limit)"; sk undo $N7a > /tmp/db4/u7a.out 2>&1; echo "rc=$?"; cut -c1-260 /tmp/db4/u7a.out | grep -v "^Bookmark\|^Not looked"
echo "== \$ sudo sk undo $N7b   (the customers delete: the copy has 1000 rows, over the limit of 700)"; sk undo $N7b > /tmp/db4/u7b.out 2>&1; echo "rc=$?"; cut -c1-320 /tmp/db4/u7b.out | grep -v "^Bookmark\|^Not looked"
echo "== state after both"; st | tee /tmp/db4/a7.txt
cp /tmp/db4/pgtrash.orig $LIBP; grep -n '^HASH_MAX_ROWS' $LIBP
echo "===== VERDICT ====="
cmp -s /tmp/db4/s0.txt /tmp/db4/a1.txt && echo "after DROP line undo: SAME as s0 (whole)" || { echo "after DROP line undo: orders only:"; diff /tmp/db4/s0.txt /tmp/db4/a1.txt | grep '^[<>]'; }
echo "step3 DROP-line: orders $(grep '^orders' /tmp/db4/a1.txt | cmp -s - <(grep '^orders' /tmp/db4/s0.txt) && echo SAME || echo DIFFERS); items untouched-by-it: $(grep '^items' /tmp/db4/a1.txt | cmp -s - <(grep '^items' /tmp/db4/dam.txt) && echo yes || echo NO); customers untouched-by-it: $(grep '^customers' /tmp/db4/a1.txt | cmp -s - <(grep '^customers' /tmp/db4/dam.txt) && echo yes || echo NO)"
echo "step3 DELETE-line: customers $(grep '^customers' /tmp/db4/a2.txt | cmp -s - <(grep '^customers' /tmp/db4/s0.txt) && echo SAME || echo DIFFERS); items still damaged: $(grep '^items' /tmp/db4/a2.txt | cmp -s - <(grep '^items' /tmp/db4/dam.txt) && echo yes || echo NO)"
cmp -s /tmp/db4/s0.txt /tmp/db4/a3.txt && echo "step3 all three undone: ALL SAME as s0" || echo "step3 all three undone: DIFFERS"
cmp -s /tmp/db4/dam.txt /tmp/db4/s0.txt && echo "CONTROL FAILED: damaged == s0" || echo "control: damaged differs from s0 (the compare can fail)"
cmp -s /tmp/db4/s0.txt /tmp/db4/a4.txt && echo "step4 sk back: ALL SAME as s0" || { echo "step4 sk back: DIFFERS"; diff /tmp/db4/s0.txt /tmp/db4/a4.txt | grep '^[<>]'; }
cmp -s /tmp/db4/dam2.txt /tmp/db4/s0.txt && echo "CONTROL FAILED: damaged2 == s0" || echo "control: damaged again differs from s0"
echo "step5 same-count change: customers differs while the count is the same: $(cmp -s /tmp/db4/s5.txt /tmp/db4/dam5.txt && echo 'CONTROL FAILED: damaged == before' || echo 'control ok, damaged md5 differs')"; echo "  count before $(grep '^customers' /tmp/db4/s5.txt | cut -d' ' -f2), count changed $(grep '^customers' /tmp/db4/dam5.txt | cut -d' ' -f2) (the old count-only rule sees no difference there)"
cmp -s /tmp/db4/s5.txt /tmp/db4/a5.txt && echo "step5 undo by number: rc ok, content SAME as before the change (rows and md5)" || { echo "step5 undo by number: DIFFERS"; diff /tmp/db4/s5.txt /tmp/db4/a5.txt | grep '^[<>]'; }
cmp -s /tmp/db4/s6.txt /tmp/db4/a6.txt && echo "step6 CORRUPTED REFILL NOT SEEN BY THE STATE COMPARE?? (check)" || echo "step6: after the corrupted refill customers is not the copy (count $(grep '^customers' /tmp/db4/a6.txt | cut -d' ' -f2) = $(grep '^customers' /tmp/db4/s6.txt | cut -d' ' -f2), md5 differs)"
grep -q "came back different from the copy" /tmp/db4/u6.out && echo "step6: the reply named it: $(grep -o 'customers in sdb came back different[^.]*' /tmp/db4/u6.out | head -1)" || echo "step6: the reply did NOT name it (FAIL)"
grep -q "Restored 1 database table\|Restored 2" /tmp/db4/u6.out && echo "step6: the reply still says Restored (FAIL)" || echo "step6: the reply does not say Restored"
cmp -s /tmp/db4/s6.txt /tmp/db4/h6.txt && echo "step6 heal: sk back $M6 ALL SAME as before the damage" || { echo "step6 heal: DIFFERS"; diff /tmp/db4/s6.txt /tmp/db4/h6.txt | grep '^[<>]'; }
grep -q "customers in sdb: put back; too big to check its rows" /tmp/db4/u7b.out && echo "step7: customers said: put back; too big to check its rows" || echo "step7: the too-big words are missing (FAIL)"
grep -q "items in sdb: put back" /tmp/db4/u7a.out && echo "step7: items (under the limit) wrongly said not checked (FAIL)" || echo "step7: items (under the limit) was checked, no 'not checked' words"
cmp -s /tmp/db4/s7.txt /tmp/db4/a7.txt && echo "step7: both tables SAME as before their deletes" || { echo "step7: DIFFERS"; diff /tmp/db4/s7.txt /tmp/db4/a7.txt | grep '^[<>]'; }
