#!/bin/bash
# On the VM, as root (sbx run): `sudo ./install.sh --uninstall` as a person runs it, then a look for anything of the
# service left: its units, program, commands, settings, socket, run folder, processes, covers on the disks.
set -u
date -u +%Y-%m-%dT%H:%M:%SZ
echo "---- sudo ./install.sh --uninstall (from /opt/sk-e2e)"
cd /opt/sk-e2e && bash ./install.sh --uninstall; echo "uninstall exit $?"
echo "---- what is left of the service"
left=0
for p in /etc/systemd/system/scriptkitty.service /etc/systemd/system/scriptkitty-pg.service \
         /etc/systemd/system/scriptkitty-cloud.service /usr/local/lib/scriptkitty /usr/local/bin/sk /usr/local/sbin/sk-reset \
         /etc/scriptkitty /run/scriptkitty.sock /run/scriptkitty; do
  if [ -e "$p" ]; then echo "LEFT  $p"; left=$((left+1)); else echo "gone  $p"; fi
done
u=$(systemctl list-unit-files 'scriptkitty*' --no-legend 2>/dev/null | wc -l); echo "unit files systemd knows named scriptkitty*: $u"
a=$(systemctl list-units 'scriptkitty*' --all --no-legend 2>/dev/null | grep -v 'not-found' | wc -l); echo "units loaded named scriptkitty*: $a"
p=$(pgrep -af 'scriptkitty|daemon\.py' | grep -v pgrep | grep -v vm-uninstall | wc -l); echo "processes of it: $p"
pgrep -af 'scriptkitty|daemon\.py' | grep -v pgrep | grep -v vm-uninstall
c=$(awk '$1 == "scriptkitty"' /proc/mounts | wc -l); echo "its covers on the disks (/proc/mounts): $c"
left=$((left + u + a + p + c))
echo "the store it kept (left on purpose, the uninstall names it):"; ls -d /var/lib/scriptkitty /.scriptkitty /home/.scriptkitty 2>/dev/null
echo "LEFT OF THE SERVICE: $left"
