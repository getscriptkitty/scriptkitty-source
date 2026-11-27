case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test: an ordinary user's go-back in time and the databases it may not touch.
# Expected: no database change since the moment -> nothing said, exit 0.  One since the moment -> named as
# needing sudo, exit 1, the table untouched.  With --only FOLDER -> databases left alone, nothing said, exit 0.
# Root's go-back -> the table is put back.
mk() { runuser -u bench -- sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
pg() { runuser -u postgres -- psql -XAtq -v ON_ERROR_STOP=1 "$@"; }
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1
systemctl stop scriptkitty-pg scriptkitty 2>/dev/null
systemctl stop postgresql@17-main; pkill -KILL -U postgres; sleep 0.3
pg_dropcluster 17 main 2>/dev/null; rm -rf /var/lib/postgresql/17/main /etc/postgresql/17/main
pg_createcluster 17 main >/dev/null 2>&1; systemctl reset-failed postgresql@17-main 2>/dev/null; systemctl restart postgresql@17-main
for i in $(seq 1 60); do pg_isready -q && break; sleep 0.5; done
rm -f /home/bench/x.txt
sk-reset >/dev/null 2>&1; sk wait --timeout 600 >/dev/null; echo "service up: $(systemctl is-active scriptkitty) $(systemctl is-active scriptkitty-pg)"
pg -d postgres -c "create database udb"
pg -d udb -c "create table t(id int primary key, v text)" -c "insert into t select i, 'v'||i from generate_series(1,100) i"
runuser -u bench -- bash -c 'echo a > /home/bench/x.txt'
sleep 3; sk wait --timeout 120 >/dev/null

echo; echo "== 1. control: files changed, no database change since the moment; go back as the ordinary user"
M=$(mk); echo "mark $M"; sleep 1.5
runuser -u bench -- bash -c 'echo b > /home/bench/x.txt'; sleep 1; sk wait --timeout 60 >/dev/null
runuser -u bench -- sk back $M 2>&1 | sed 's/^/1| /'; echo "1 rc=${PIPESTATUS[0]} ; x.txt: $(cat /home/bench/x.txt) ; rows $(pg -d udb -c 'select count(*) from t')"

echo; echo "== 2. rows deleted in the database since the moment; go back as the ordinary user"
M2=$(mk); echo "mark $M2"; sleep 1.5
runuser -u bench -- bash -c 'echo c > /home/bench/x.txt'
pg -d udb -c "delete from t where id <= 10"
sleep 3; sk wait --timeout 120 >/dev/null
runuser -u bench -- sk back $M2 2>&1 | sed 's/^/2| /'; echo "2 rc=${PIPESTATUS[0]} ; x.txt: $(cat /home/bench/x.txt) ; rows $(pg -d udb -c 'select count(*) from t')"

echo; echo "== 3. the same moment with --only /home/bench, as the ordinary user"
runuser -u bench -- bash -c 'echo d > /home/bench/x.txt'; sleep 1; sk wait --timeout 60 >/dev/null
runuser -u bench -- sk back $M2 --only /home/bench 2>&1 | sed 's/^/3| /'; echo "3 rc=${PIPESTATUS[0]} ; x.txt: $(cat /home/bench/x.txt) ; rows $(pg -d udb -c 'select count(*) from t')"

echo; echo "== 4. the same moment as root"
sk back $M2 2>&1 | sed 's/^/4| /'; echo "4 rc=${PIPESTATUS[0]} ; x.txt: $(cat /home/bench/x.txt) ; rows $(pg -d udb -c 'select count(*) from t')"
journalctl -u scriptkitty --since "-3min" --no-pager -o cat | grep -i 'traceback\|error\|failed' | head -5 | sed 's/^/log| /'
rm -f /home/bench/x.txt; pg -d postgres -c "drop database if exists udb" >/dev/null 2>&1
echo DONE
