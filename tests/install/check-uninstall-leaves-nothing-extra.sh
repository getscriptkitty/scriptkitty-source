#!/usr/bin/env bash
# check-uninstall-leaves-nothing-extra: `sudo ./install.sh --uninstall` leaves nothing of the service: its units, its
# program, sk, sk-reset, its settings (when unchanged), and its socket and run folder in /run (round 6: on
# the real Linux of 11-23, VM 119, the uninstall left /run/scriptkitty.sock and /run/scriptkitty with its probe file).
#   tests/install/check-uninstall-leaves-nothing-extra.sh [TREE]   TREE: a checkout to check (default: this repo)
# How: install.sh's uninstall is run for real, as it is, on a copy whose absolute paths (/etc, /usr/local, /run,
# /var/lib, /proc/mounts) are moved under a temporary folder; `id` says root, `systemctl` and `umount` do nothing.
# The installed state is made there first: 3 unit files, the program folder, sk, sk-reset, the settings file equal to
# packaging/config.toml, a real listening Unix socket at /run/scriptkitty.sock, /run/scriptkitty/probe.
# Not measured: a real systemd stopping a real service (tests/agent/real/real-runs/linux-e2e-20261123 did, on VM 119).
# Control: the parent 7c929b9 leaves the socket and the run folder (2 rows FAIL): tests/uninstall-run-control-20261123.txt
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
W=$(mktemp -d); trap 'kill $SP 2>/dev/null; rm -rf "$W"' EXIT
SP=
mkdir -p "$W/bin" "$W/src/packaging" "$W/etc/systemd/system" "$W/etc/scriptkitty" "$W/usr/local/lib/scriptkitty" \
         "$W/usr/local/bin" "$W/usr/local/sbin" "$W/run/scriptkitty" "$W/var/lib/scriptkitty"
sed -e "s#/usr/local/#$W/usr/local/#g" -e "s#/etc/#$W/etc/#g" -e "s#/run/#$W/run/#g" -e "s#/var/lib/#$W/var/lib/#g" \
    -e "s#/proc/mounts#$W/mounts#g" "$T/install.sh" > "$W/src/install.sh"
cp "$T/packaging/config.toml" "$W/src/packaging/config.toml"
# the store step (skd/uninstall_store.py, since 3 Dec) runs from the unpacked folder: here it finds no store in the
# empty mount table and names the notes folder; tests/install/check-uninstall-store-extra.sh checks it on a store
[ -f "$T/skd/uninstall_store.py" ] && mkdir -p "$W/src/skd" && cp "$T/skd/uninstall_store.py" "$W/src/skd/"
printf '#!/bin/sh\necho 0\n' > "$W/bin/id"
printf '#!/bin/sh\nexit 0\n' > "$W/bin/systemctl"
printf '#!/bin/sh\nexit 0\n' > "$W/bin/umount"
chmod +x "$W/bin/"*
: > "$W/mounts"
for u in scriptkitty scriptkitty-pg scriptkitty-cloud; do echo "[Unit]" > "$W/etc/systemd/system/$u.service"; done
cp "$T/skd/cli.py" "$T/skd/daemon.py" "$W/usr/local/lib/scriptkitty/"
printf '#!/bin/sh\nexec python3 -B /usr/local/lib/scriptkitty/cli.py "$@"\n' > "$W/usr/local/bin/sk"
cp "$T/tools/sk-reset" "$W/usr/local/sbin/sk-reset"
cp "$T/packaging/config.toml" "$W/etc/scriptkitty/config.toml"
echo / > "$W/run/scriptkitty/probe"
python3 -c 'import socket, sys, time; s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(1); time.sleep(60)' \
    "$W/run/scriptkitty.sock" & SP=$!
for i in $(seq 50); do [ -S "$W/run/scriptkitty.sock" ] && break; sleep 0.1; done
kill $SP 2>/dev/null; wait $SP 2>/dev/null   # the service is stopped: its socket file stays, as on the VM
ok=0; bad=0
row() { if [ "$2" = yes ]; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
there() { [ -e "$1" ] || [ -S "$1" ] && echo yes || echo no; }
row "0 before: the socket is a real socket and the run folder holds its probe file" \
    "$( [ -S "$W/run/scriptkitty.sock" ] && [ -f "$W/run/scriptkitty/probe" ] && echo yes || echo no)"
out=$(PATH="$W/bin:$PATH" bash "$W/src/install.sh" --uninstall 2>&1 </dev/null); rc=$?
printf '%s\n' "$out" | sed "s#$W#<tmp>#g; s/^/    | /"
row "1 the uninstall exits 0 and says it is removed" "$( [ $rc -eq 0 ] && printf '%s' "$out" | grep -q 'ScriptKitty is removed.' && echo yes || echo no)"
n=2
for p in etc/systemd/system/scriptkitty.service etc/systemd/system/scriptkitty-pg.service \
         etc/systemd/system/scriptkitty-cloud.service usr/local/lib/scriptkitty usr/local/bin/sk usr/local/sbin/sk-reset \
         etc/scriptkitty run/scriptkitty.sock run/scriptkitty; do
  row "$n gone after the uninstall: /$p" "$( [ "$(there "$W/$p")" = no ] && echo yes || echo no)"
  n=$((n+1))
done
row "$n the kept store /var/lib/scriptkitty is left, and named" \
    "$( [ -d "$W/var/lib/scriptkitty" ] && printf '%s' "$out" | grep -q 'To delete them too:  sudo rm -rf .*var/lib/scriptkitty' && echo yes || echo no)"
echo "$ok ok, $bad FAIL"
[ $bad -eq 0 ]
