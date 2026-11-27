case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
# What ScriptKitty costs: the same steps once with the service stopped (control) and once with it running.
# Every line is "key value".  ext4 root disk, user bench.  MODE=control|sk  PART=big|small|opens|all
MODE=${MODE:-sk}; PART=${PART:-all}
W=/home/bench/cost; rm -rf $W
if [ "$MODE" = control ]; then
  systemctl stop scriptkitty 2>/dev/null; sleep 1
  [ "$(systemctl is-active scriptkitty)" = active ] && { echo "service still running"; exit 8; }
else
  bash /opt/scriptkitty-src/install.sh >/dev/null 2>&1; sk-reset >/dev/null 2>&1
  T=$(date +%s.%N); systemctl start scriptkitty 2>/dev/null; sk wait --watching --timeout 300 >/dev/null || { echo "service not watching"; exit 8; }
  echo "start_to_watching_after_reset_s $(python3 -c "import time; print('%.2f' % (time.time() - $T))")"
fi
runuser -u bench -- mkdir -p $W
B() { runuser -u bench -- bash -c "cd $W && $1"; }
tm() { local T=$(date +%s.%N); "$@" >/dev/null 2>&1; local rc=$?; python3 -c "import time; print('%.3f' % (time.time() - $T))"; return $rc; }
settle() { [ "$MODE" = sk ] && tm sk wait --timeout 600 || echo 0; }
held() { [ "$MODE" = sk ] && sk status --json 2>/dev/null | python3 -c "
import sys, json
d = json.load(sys.stdin)
print(json.dumps({k: d.get(k) for k in d if k in ('held_bytes', 'room', 'kept')} or {'keys': sorted(d)[:30]})[:600])" || echo -; }
rss() { [ "$MODE" = sk ] && awk '/VmRSS/{print $2}' /proc/$(systemctl show -p MainPID --value scriptkitty)/status || echo 0; }
echo "mode $MODE"; echo "free_mb_start $(df -m --output=avail / | tail -1 | tr -d ' ')"; echo "rss_kb_start $(rss)"

fresh() {   # sk mode: an empty store and a fresh service, so each part has the whole disk's free room to itself
  [ "$MODE" = sk ] || return 0
  sk-reset >/dev/null 2>&1; systemctl start scriptkitty 2>/dev/null; sk wait --watching --timeout 300 >/dev/null || { echo "service not watching"; exit 8; }
  runuser -u bench -- mkdir -p $W
}
mk2g() { runuser -u bench -- bash -c "cd $W && ( head -c 3000000 /dev/urandom; dd if=/dev/zero bs=1M count=2045 2>/dev/null ) > big.bin && sync big.bin"; }
mark() { runuser -u bench -- sk mark | grep -o 'm[0-9][0-9]*' | head -1; }
sum16() { sha256sum $W/big.bin | cut -c1-16; }
freemb() { df -m --output=avail / | tail -1 | tr -d ' '; }
if [ "$PART" = big ] || [ "$PART" = all ]; then
  # A: made, changed in place twice, taken back, changed again
  echo "bigA_free_mb_before $(freemb)"
  echo "bigA_write_2g_s $(tm mk2g)"; S0=$(sum16); echo "bigA_settle_s $(settle)"; echo "bigA_free_mb_after_make $(freemb)"
  [ "$MODE" = sk ] && M1=$(mark)
  echo "bigA_read_all_s $(tm runuser -u bench -- bash -c "cat $W/big.bin > /dev/null")"
  echo "bigA_open_for_write_1_byte_s $(tm runuser -u bench -- python3 -c "
f = open('$W/big.bin', 'r+b'); f.seek(100); f.write(b'Z'); f.close()")"
  echo "bigA_settle2_s $(settle)"; echo "bigA_free_mb_after_first_change $(freemb)"
  echo "bigA_open_for_write_same_file_again_s $(tm runuser -u bench -- python3 -c "
f = open('$W/big.bin', 'r+b'); f.seek(200); f.write(b'Y'); f.close()")"
  echo "bigA_settle3_s $(settle)"; echo "bigA_free_mb_after_second_change $(freemb)"
  if [ "$MODE" = sk ]; then
    echo "bigA_back_s $(tm runuser -u bench -- sk back $M1)"
    runuser -u bench -- sk back $M1 >/dev/null 2>&1; echo "bigA_back_again_rc $?"
    [ "$(sum16)" = "$S0" ] && echo "bigA_after_back SAME" || echo "bigA_after_back DIFFERENT"
    echo "bigA_free_mb_after_back $(freemb)"; sk wait >/dev/null
    echo "bigA_third_change_on_tight_disk_s $(tm timeout 120 runuser -u bench -- python3 -c "
f = open('$W/big.bin', 'r+b'); f.seek(300); f.write(b'X'); f.close()")"; echo "bigA_third_change_rc $?"
    echo "bigA_held_now $(sk held 2>/dev/null | grep -c 'big.bin')"; echo "bigA_free_mb_end $(freemb)"
    sk status 2>/dev/null | sed -n 1,12p | sed 's/^/statusA| /'
  fi
  rm -f $W/big.bin
  # B: emptied by path (no open), taken back
  fresh
  echo "bigB_write_2g_s $(tm mk2g)"; S0=$(sum16); echo "bigB_settle_s $(settle)"
  [ "$MODE" = sk ] && M2=$(mark)
  echo "bigB_empty_by_path_s $(tm runuser -u bench -- python3 -c "import os; os.truncate('$W/big.bin', 0)")"
  echo "bigB_settle2_s $(settle)"; echo "bigB_free_mb_after_empty $(freemb)"
  if [ "$MODE" = sk ]; then
    echo "bigB_back_s $(tm runuser -u bench -- sk back $M2)"
    [ "$(sum16)" = "$S0" ] && echo "bigB_after_back SAME" || echo "bigB_after_back DIFFERENT"
  fi
  rm -f $W/big.bin
  # C: deleted, taken back
  fresh
  echo "bigC_write_2g_s $(tm mk2g)"; S0=$(sum16); echo "bigC_settle_s $(settle)"; echo "bigC_free_mb_before_delete $(freemb)"
  [ "$MODE" = sk ] && M3=$(mark)
  echo "bigC_delete_s $(tm runuser -u bench -- rm $W/big.bin)"; echo "bigC_settle2_s $(settle)"
  echo "bigC_free_mb_after_delete $(freemb)"
  if [ "$MODE" = sk ]; then
    echo "bigC_back_s $(tm runuser -u bench -- sk back $M3)"
    [ "$(sum16)" = "$S0" ] && echo "bigC_after_back SAME" || echo "bigC_after_back DIFFERENT"
    echo "bigC_kept $(held)"
  fi
  rm -f $W/big.bin; echo "rss_kb_after_big $(rss)"
fi

if [ "$PART" = small ] || [ "$PART" = all ]; then
  fresh; [ "$MODE" = sk ] && M1=$(mark)
  echo "small_make_20000_s $(tm runuser -u bench -- python3 -c "
import os
d = '$W/many'; blob = os.urandom(2000)
for i in range(200):
    os.makedirs('%s/d%03d' % (d, i))
    for j in range(100):
        with open('%s/d%03d/f%03d.txt' % (d, i, j), 'wb') as f:
            f.write(blob[: 500 + (i * j) % 1500])")"
  echo "small_settle_s $(settle)"; echo "rss_kb_after_make $(rss)"
  S0=$(cd $W/many && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16)
  [ "$MODE" = sk ] && M2=$(runuser -u bench -- sk mark | grep -o 'm[0-9][0-9]*' | head -1)
  echo "small_read_all_s $(tm runuser -u bench -- bash -c "cat $W/many/*/* > /dev/null")"
  echo "small_rm_rf_s $(tm runuser -u bench -- rm -rf $W/many)"; echo "small_settle2_s $(settle)"
  if [ "$MODE" = sk ]; then
    echo "small_back_s $(tm runuser -u bench -- sk back $M2)"; echo "small_back_rc $?"
    S1=$(cd $W/many 2>/dev/null && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16)
    [ "$S1" = "$S0" ] && echo "small_after_back SAME" || echo "small_after_back DIFFERENT"
    echo "small_files_back $(find $W/many -type f | wc -l)"; echo "held_after_small $(held)"; echo "rss_kb_after_small $(rss)"
    echo "store_mb $(du -sm /.scriptkitty 2>/dev/null | cut -f1)"
  fi
  rm -rf $W/many
fi

if [ "$PART" = opens ] || [ "$PART" = all ]; then
  B "head -c 1048576 /dev/urandom > one.bin; head -c 2000 /dev/urandom > tiny.cfg; mkdir -p dir"; settle >/dev/null
  runuser -u bench -- python3 - <<PY
import os, time
W = "$W"
def loop(n, fn):
    t = time.perf_counter()
    for _ in range(n):
        fn()
    return (time.perf_counter() - t) / n * 1e6
def rd(p):
    def f():
        os.close(os.open(p, os.O_RDONLY))
    return f
def wr(p):
    def f():
        os.close(os.open(p, os.O_WRONLY))
    return f
def ls():
    os.close(os.open(W + "/dir", os.O_RDONLY | os.O_DIRECTORY))
def st():
    os.stat(W + "/one.bin")
for rnd in (1, 2, 3):
    print("open_read_1mb_us_r%d %.1f" % (rnd, loop(20000, rd(W + "/one.bin"))))
    print("open_read_2kb_us_r%d %.1f" % (rnd, loop(20000, rd(W + "/tiny.cfg"))))
    print("open_write_1mb_unchanged_us_r%d %.1f" % (rnd, loop(3000, wr(W + "/one.bin"))))
    print("open_write_2kb_unchanged_us_r%d %.1f" % (rnd, loop(3000, wr(W + "/tiny.cfg"))))
    print("open_folder_us_r%d %.1f" % (rnd, loop(20000, ls)))
    print("stat_us_r%d %.1f" % (rnd, loop(20000, st)))
PY
  echo "opens_settle_s $(settle)"
fi
echo "free_mb_end $(df -m --output=avail / | tail -1 | tr -d ' ')"; echo "rss_kb_end $(rss)"
[ "$MODE" = sk ] && sk status --json 2>/dev/null | python3 -c "
import sys, json
s = json.load(sys.stdin).get('stats', {})
print('stats', json.dumps({k: s[k] for k in sorted(s) if k in ('pictures', 'picture_bytes', 'hook_pictures', 'hook_wait_ms', 'gate_waits', 'leases', 'leases_taken', 'lease_pictures', 'lease_wait_ms', 'trackers', 'events', 'lost', 'unprotected', 'state_bytes', 'state_ms')}))"
rm -rf $W
