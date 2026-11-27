case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# Hand test: a btrfs subvolume inside a watched disk (there before the service starts, and made while it runs);
# also how long a start takes and what the service uses while nothing happens.
V=/vol/btrfs/bench
bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1; sk-reset >/dev/null 2>&1
for d in sub sub2; do [ -d $V/$d ] && { btrfs subvolume delete $V/$d >/dev/null 2>&1 || rm -rf $V/$d; }; done
btrfs subvolume create $V/sub >/dev/null && chown bench:bench $V/sub
runuser -u bench -- bash -c "mkdir -p $V/sub/proj && for i in 1 2 3 4 5; do head -c 30000 /dev/urandom > $V/sub/proj/f\$i; done; echo hello > $V/plain.txt"
T=$(date +%s.%N); systemctl start scriptkitty; echo "systemctl_start_returned_s $(python3 -c "import time; print('%.2f' % (time.time() - $T))")"
sk wait --watching --timeout 300 >/dev/null; echo "watching_after_s $(python3 -c "import time; print('%.2f' % (time.time() - $T))")"
journalctl -u scriptkitty --since "-20s" --no-pager -o cat | grep -i 'watching\|wrote down\|caught up' | sed 's/^/log| /' | cut -c1-200
echo "== status, Not kept part"; runuser -u bench -- sk status 2>&1 | sed -n '/Not kept/,/^$/p' | sed 's/^/status| /'
M=$(runuser -u bench -- sk mark | grep -o 'm[0-9][0-9]*' | head -1); echo "mark $M"
runuser -u bench -- bash -c "cd $V && rm -rf sub && rm -f plain.txt"; echo "wreck rc=$? ; sub exists: $([ -e $V/sub ] && echo yes || echo no)"
sk wait --timeout 60 >/dev/null
echo "== list"; runuser -u bench -- sk list 2>&1 | head -8 | sed 's/^/list| /'
echo "== sk back as bench"; runuser -u bench -- sk back $M 2>&1 | sed 's/^/bench| /'; echo "bench rc=${PIPESTATUS[0]}"
echo "plain.txt back: $(cat $V/plain.txt 2>&1) ; sub: $(ls -ld $V/sub 2>&1 | cut -c1-60)"
runuser -u bench -- bash -c "rm -f $V/plain.txt"; sk wait --timeout 60 >/dev/null
echo "== sk back as root"; sk back $M 2>&1 | sed 's/^/root| /'; echo "root rc=${PIPESTATUS[0]}"
echo "plain.txt back: $(cat $V/plain.txt 2>&1) ; sub: $(ls -ld $V/sub 2>&1 | cut -c1-60)"
echo; echo "== part 2: a subvolume made while the service runs"
runuser -u bench -- bash -c "btrfs subvolume create $V/sub2 2>&1 | head -2; mkdir -p $V/sub2/p && for i in 1 2 3; do head -c 30000 /dev/urandom > $V/sub2/p/g\$i; done"
sk wait --timeout 60 >/dev/null
runuser -u bench -- sk status 2>&1 | sed -n '/Not kept/,/^$/p' | head -4 | sed 's/^/status2| /'
M2=$(runuser -u bench -- sk mark | grep -o 'm[0-9][0-9]*' | head -1); echo "mark $M2"
runuser -u bench -- bash -c "cd $V && rm -rf sub2"; echo "wreck rc=$? ; sub2 exists: $([ -e $V/sub2 ] && echo yes || echo no)"
sk wait --timeout 60 >/dev/null
echo "== sk back as bench"; runuser -u bench -- sk back $M2 2>&1 | sed 's/^/bench2| /'; echo "bench2 rc=${PIPESTATUS[0]}"
echo "sub2: $(ls -ld $V/sub2 2>&1 | cut -c1-70)"
echo; echo "== part 3: quiet minute"
P=$(systemctl show -p MainPID --value scriptkitty); C0=$(systemctl show -p CPUUsageNSec --value scriptkitty); R0=$(awk '/VmRSS/{print $2}' /proc/$P/status)
sleep 60
C1=$(systemctl show -p CPUUsageNSec --value scriptkitty); R1=$(awk '/VmRSS/{print $2}' /proc/$P/status)
python3 -c "print('cpu_seconds_in_60s_quiet %.3f' % (($C1 - $C0) / 1e9)); print('rss_kb %s -> %s' % ($R0, $R1))"
systemctl show -p MemoryCurrent --value scriptkitty | sed 's/^/unit_memory_bytes /'
for d in sub sub2; do [ -d $V/$d ] && { btrfs subvolume delete $V/$d >/dev/null 2>&1 || rm -rf $V/$d; }; done; rm -f $V/plain.txt
echo DONE
