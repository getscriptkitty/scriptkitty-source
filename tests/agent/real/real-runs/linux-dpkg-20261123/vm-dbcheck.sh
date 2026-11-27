#!/bin/bash
# On the VM, as root, after the disk was rolled back to the snapshot taken before this round's install: is the package
# database intact, and is nothing of this round left?
set -u
date -u +%FT%TZ; head -n1 /etc/debian_version
systemctl is-active apt-daily-upgrade.timer
pgrep -af 'dpkg|apt-get|unattended-upgrade$' | grep -v pgrep; echo "(package manager processes above)"
echo "status: $(stat -c %s /var/lib/dpkg/status) bytes, $(grep -c '^Package: ' /var/lib/dpkg/status) packages, $(grep -c '^Status: install ok installed$' /var/lib/dpkg/status) 'install ok installed'"
echo "---- dpkg --audit"; dpkg --audit; echo "dpkg --audit rc $?"
echo "---- dpkg --verify"; dpkg --verify > /root/verify.out 2>&1; echo "dpkg --verify rc $?, $(wc -l < /root/verify.out) lines"; cat /root/verify.out; rm -f /root/verify.out
echo "---- apt-get check"; apt-get check 2>&1 | tail -2; echo "apt-get check rc ${PIPESTATUS[0]}"
echo "---- left of this round: $(ls -d /usr/local/bin/sk /usr/local/lib/scriptkitty /.scriptkitty /root/sk-race-*.deb /root/vm-race*.py /home/dev/held /home/dev/r11 /opt/sk-e2e* 2>/dev/null | wc -l) (sk, its program, its store, the lab packages, the probes)"
dpkg-query -W -f '${Package}\n' 'sk-race-*' 2>&1
