case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test of the standing leases: a big file emptied or cut BY PATH on ext4 (no open happens).
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1; echo "install rc=$?"
sk-reset >/dev/null 2>&1
sk wait --watching --timeout 120 >/dev/null; echo "watching rc=$?"
W=/home/bench/lt; rm -rf $W; runuser -u bench -- mkdir -p $W
B() { runuser -u bench -- bash -c "cd $W && $1"; }
sha() { sha256sum "$1" 2>/dev/null | cut -c1-16; }
stats() { sk status --json 2>/dev/null | python3 -c "
import sys, json
d = json.load(sys.stdin); s = d.get('stats', {})
print('   stats:', {k: s.get(k) for k in ('leases', 'leases_taken', 'lease_pictures', 'lease_wait_ms', 'lease_skipped', 'lease_errors', 'unprotected', 'lost', 'hook_pictures')})"; }

echo "=== A: new 5 MB file, settled, emptied by path"
B "head -c 5242880 /dev/urandom > a.bin"; S0=$(sha $W/a.bin)
sk wait >/dev/null; M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1); stats
T=$(date +%s.%N); B "python3 -c \"import os; os.truncate('a.bin', 0)\""; echo "   truncate rc=$? took $(python3 -c "import time; print('%.3f s' % (time.time() - $T))") size now $(stat -c %s $W/a.bin)"
sk wait >/dev/null; runuser -u bench -- sk back $M | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]}"
[ "$(sha $W/a.bin)" = "$S0" ] && echo "   A SAME" || echo "   A DIFFERENT (size $(stat -c %s $W/a.bin))"; stats

echo "=== C: new 5 MB file, no wait, clock time"
B "head -c 5242880 /dev/urandom > c.bin"; S0=$(sha $W/c.bin); T0=$(date +%s.%N); sleep 0.02
B "python3 -c \"import os; os.truncate('c.bin', 0)\""
runuser -u bench -- sk back @$T0 | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]}"
[ "$(sha $W/c.bin)" = "$S0" ] && echo "   C SAME" || echo "   C DIFFERENT (size $(stat -c %s $W/c.bin))"

echo "=== D: cut twice (5 MB -> 1 MB -> 200 KB), then go back"
B "head -c 5242880 /dev/urandom > d.bin"; S0=$(sha $W/d.bin)
sk wait >/dev/null; M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1)
B "python3 -c \"import os; os.truncate('d.bin', 1048576)\""; sk wait >/dev/null
B "python3 -c \"import os; os.truncate('d.bin', 204800)\""; sk wait >/dev/null
runuser -u bench -- sk back $M | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]}"
[ "$(sha $W/d.bin)" = "$S0" ] && echo "   D SAME" || echo "   D DIFFERENT (size $(stat -c %s $W/d.bin))"; stats

echo "=== E: ordinary use of a leased file must not change"
B "head -c 3000000 /dev/urandom > e.bin"; sk wait >/dev/null
T=$(date +%s.%N); B "python3 -c \"
import os
fd = os.open('e.bin', os.O_WRONLY | os.O_NONBLOCK); os.write(fd, b'x'); os.close(fd)
print('   non-blocking open for writing: ok')\""; echo "   rc=$? took $(python3 -c "import time; print('%.3f s' % (time.time() - $T))")"
sk wait >/dev/null
T=$(date +%s.%N); B "cat e.bin > /dev/null; echo tail >> e.bin; mv e.bin e2.bin; chmod 600 e2.bin; ln e2.bin e3.bin; rm e3.bin; mv e2.bin e.bin"; echo "   read, append, rename, chmod, link: rc=$? took $(python3 -c "import time; print('%.3f s' % (time.time() - $T))")"

echo "=== G: files that were there before the service started (40 KB and 3 MB), emptied by path"
B "head -c 40000 /dev/urandom > g1.bin; head -c 3000000 /dev/urandom > g2.bin"; G1=$(sha $W/g1.bin); G2=$(sha $W/g2.bin)
sk wait >/dev/null; systemctl restart scriptkitty; sk wait --watching --timeout 120 >/dev/null; stats
M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1)
B "python3 -c \"import os; os.truncate('g1.bin', 0); os.truncate('g2.bin', 100)\""; sk wait >/dev/null
runuser -u bench -- sk back $M | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]}"
[ "$(sha $W/g1.bin)" = "$G1" ] && echo "   G1 SAME" || echo "   G1 DIFFERENT (size $(stat -c %s $W/g1.bin))"
[ "$(sha $W/g2.bin)" = "$G2" ] && echo "   G2 SAME" || echo "   G2 DIFFERENT (size $(stat -c %s $W/g2.bin))"

echo "=== H: delete, go back, then empty by path, go back"
B "head -c 2000000 /dev/urandom > h.bin"; S0=$(sha $W/h.bin); sk wait >/dev/null
M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1)
B "rm h.bin"; sk wait >/dev/null; runuser -u bench -- sk back $M >/dev/null; echo "   back after delete rc=$?"
sk wait >/dev/null; M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1)
B "python3 -c \"import os; os.truncate('h.bin', 0)\""; sk wait >/dev/null
runuser -u bench -- sk back $M | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]}"
[ "$(sha $W/h.bin)" = "$S0" ] && echo "   H SAME" || echo "   H DIFFERENT (size $(stat -c %s $W/h.bin))"

echo "=== I: 200 MB file emptied by path: how long does the caller wait?"
B "head -c 209715200 /dev/urandom > i.bin"; S0=$(sha $W/i.bin); sk wait >/dev/null
M=$(runuser -u bench -- sk mark | grep -o 'm[0-9]*' | head -1)
T=$(date +%s.%N); B "python3 -c \"import os; os.truncate('i.bin', 0)\""; echo "   truncate took $(python3 -c "import time; print('%.3f s' % (time.time() - $T))")"
sk wait >/dev/null; T=$(date +%s.%N); runuser -u bench -- sk back $M | sed 's/^/   | /'; echo "   back rc=${PIPESTATUS[0]} took $(python3 -c "import time; print('%.3f s' % (time.time() - $T))")"
[ "$(sha $W/i.bin)" = "$S0" ] && echo "   I SAME" || echo "   I DIFFERENT (size $(stat -c %s $W/i.bin))"

echo "=== numbers"
stats
MP=$(systemctl show -p MainPID --value scriptkitty)
echo "   descriptors open in the service: $(ls /proc/$MP/fd | wc -l); memory: $(awk '/VmRSS/{print $2" kB"}' /proc/$MP/status); restarts: $(systemctl show -p NRestarts --value scriptkitty)"
grep -E "^(Slab|SUnreclaim|MemAvailable)" /proc/meminfo | tr '\n' ' '; echo
journalctl -u scriptkitty -n 6 --no-pager -o cat | cut -c1-220
rm -rf $W
