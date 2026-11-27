case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand tests for the fixes that followed the read-only review (12 Nov): a container that is slow to stop, the
# database's rows-point-at-rows rules after a restore, and a cut by path that the system stops waiting for.
# Run once on the tree before the fixes (the control) and once after.
# D uses truncate(2) by path: the truncate command of coreutils opens the file first, which is the open hook's road, not the lease's.
mk() { sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1
echo 45 > /proc/sys/fs/lease-break-time
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
docker rm -f slowstop >/dev/null 2>&1; rm -f /home/bench/big.bin
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"

echo; echo "== A. a container that takes about 8 s to stop, then stop + rm, then go back"
docker run -d --name slowstop alpine:3.20 sh -c 'trap "sleep 7; exit 0" TERM; while :; do sleep 1; done' >/dev/null
sleep 3; sk wait --timeout 60 >/dev/null; MA=$(mk); echo "mark $MA ; before: $(docker ps -a --filter name=slowstop --format '{{.Names}} {{.Status}}')"
T=$(date +%s.%N); docker stop slowstop >/dev/null; echo "docker stop took $(python3 -c "import time; print('%.1f' % (time.time() - $T))") s"; docker rm slowstop >/dev/null
sk wait --timeout 60 >/dev/null
sk back $MA 2>&1 | sed 's/^/A| /'; echo "A rc=${PIPESTATUS[0]}"
sleep 2; echo "after: $(docker ps -a --filter name=slowstop --format '{{.Names}} {{.Status}}')"
docker rm -f slowstop >/dev/null 2>&1

echo; echo "== A2. the same container ended with docker kill -s TERM (no docker stop), removed a second after it went"
docker run -d --name slowstop alpine:3.20 sh -c 'trap "sleep 7; exit 0" TERM; while :; do sleep 1; done' >/dev/null
sleep 3; sk wait --timeout 60 >/dev/null; MA=$(mk); echo "mark $MA ; before: $(docker ps -a --filter name=slowstop --format '{{.Names}} {{.Status}}')"
docker kill -s TERM slowstop >/dev/null; for i in $(seq 1 40); do [ "$(docker inspect -f '{{.State.Running}}' slowstop)" = false ] && break; sleep 0.5; done
echo "it went after about $((i / 2)) s"; sleep 1; docker rm slowstop >/dev/null
sk wait --timeout 60 >/dev/null
sk back $MA 2>&1 | sed 's/^/A2| /'; echo "A2 rc=${PIPESTATUS[0]}"
sleep 2; echo "after: $(docker ps -a --filter name=slowstop --format '{{.Names}} {{.Status}}')"
docker rm -f slowstop >/dev/null 2>&1

echo; echo "== B1. parent table put back while a newer row of another table points at a newer parent row"
pg -d postgres -c "create database fkdb"
pg -d fkdb <<'SQL'
create table parent(id int primary key, name text);
create table child(id int primary key, parent int references parent(id), note text);
create table solo(id int primary key, parent int references parent(id));
insert into parent select i, 'p'||i from generate_series(1,100) i;
insert into child select i, i, 'c'||i from generate_series(51,100) i;
insert into solo values (1, 60);
SQL
sleep 2; sk wait --timeout 120 >/dev/null; MB=$(mk); echo "mark $MB"; sleep 1.5
pg -d fkdb -c "insert into parent values (101,'new')" -c "insert into child values (101,101,'new child')"
pg -d fkdb -c "delete from parent where id <= 50"
sleep 2; sk wait --timeout 120 >/dev/null
sk back $MB 2>&1 | sed 's/^/B1| /'; echo "B1 rc=${PIPESTATUS[0]}"
echo "parent rows $(pg -d fkdb -c 'select count(*) from parent') ; child rows $(pg -d fkdb -c 'select count(*) from child') ; child rows pointing at nothing $(pg -d fkdb -c 'select count(*) from child c where not exists (select 1 from parent p where p.id = c.parent)')"

echo; echo "== B2. DROP TABLE parent CASCADE (takes the rules in child and solo along), then go back"
pg -d fkdb -c "delete from child where id = 101"
sleep 2; sk wait --timeout 120 >/dev/null; MC=$(mk); echo "mark $MC"; sleep 1.5
echo "rules before: $(pg -d fkdb -c "select string_agg(conrelid::regclass || '.' || conname, ' ' order by conname) from pg_constraint where contype = 'f'")"
pg -d fkdb -c "drop table parent cascade" 2>&1 | head -3
echo "rules after the drop: $(pg -d fkdb -c "select coalesce(string_agg(conrelid::regclass || '.' || conname, ' ' order by conname), 'none') from pg_constraint where contype = 'f'")"
sleep 2; sk wait --timeout 120 >/dev/null
sk back $MC 2>&1 | sed 's/^/B2| /'; echo "B2 rc=${PIPESTATUS[0]}"
echo "rules after the go-back: $(pg -d fkdb -c "select coalesce(string_agg(conrelid::regclass || '.' || conname, ' ' order by conname), 'none') from pg_constraint where contype = 'f'") ; parent rows $(pg -d fkdb -c 'select count(*) from parent' 2>&1 | tail -1)"

echo; echo "== D. a 2 GiB file emptied by path while the system waits only 3 s for a lease"
runuser -u bench -- bash -c 'head -c 2147483648 /dev/urandom > /home/bench/big.bin'; sync
sk wait --timeout 300 >/dev/null; sleep 6; sk wait --timeout 300 >/dev/null; MD=$(mk); echo "mark $MD"
echo 3 > /proc/sys/fs/lease-break-time
T=$(date +%s.%N); runuser -u bench -- python3 -c "import os; os.truncate('/home/bench/big.bin', 0)"; echo "truncate took $(python3 -c "import time; print('%.2f' % (time.time() - $T))") s"
echo 45 > /proc/sys/fs/lease-break-time
sleep 8; sk wait --timeout 120 >/dev/null
runuser -u bench -- sk status 2>&1 | sed -n '/Not kept/,/^$/p' | head -5 | sed 's/^/Dstatus| /'
runuser -u bench -- sk back $MD 2>&1 | sed 's/^/D| /'; echo "D rc=${PIPESTATUS[0]}"
echo "big.bin now: $(stat -c %s /home/bench/big.bin 2>&1) bytes"
journalctl -u scriptkitty --since "-3min" --no-pager -o cat | grep -i 'traceback\|error\|failed' | head -5 | sed 's/^/log| /'
rm -f /home/bench/big.bin; pg -d postgres -c "drop database if exists fkdb" >/dev/null 2>&1
echo DONE
