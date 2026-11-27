#!/bin/bash
# On the VM, as root: what "leave /var/lib/dpkg out of a go-back" leaves behind, approximated with today's engine:
# bookmark, install the 4,000-file lab package (nothing else running), then a go-back of only its files
# (`sk back mN --only /usr/share/sk-race-big`), which puts back everything of that install except dpkg's own folder.
set -u
date -u +%FT%TZ
pgrep -af 'dpkg|apt-get|unattended-upgrade$' | grep -v pgrep; echo "(package manager processes above; none = none)"
sudo -n sk wait; M=$(sudo -n sk mark | awk '{print $1}'); echo "bookmark $M"
SKRT_SLEEP=0 dpkg -i /root/sk-race-big.deb | tail -1
sudo -n sk wait
echo "---- sk back $M --only /usr/share/sk-race-big --dry-run | the lines that are not places"
sudo -n sk back "$M" --only /usr/share/sk-race-big --dry-run | grep -vE '^\s+(put back|taken away|folder made again): ' | sed 's/--as-tried .*/--as-tried <promise>/'
T=$(sudo -n sk back "$M" --only /usr/share/sk-race-big --dry-run | sed -n 's/.*--as-tried \(\S*\)\s*$/\1/p')
echo "---- sk back $M --only /usr/share/sk-race-big --as-tried <promise>"
sudo -n sk back "$M" --only /usr/share/sk-race-big --as-tried "$T"; echo "exit $?"
echo "---- dpkg's view after"
dpkg-query -W -f '${Package} ${Status}\n' sk-race-big
echo "files of it still on the disk: $(find /usr/share/sk-race-big -type f 2>/dev/null | wc -l)"
dpkg --audit; echo "dpkg --audit rc $?"
dpkg --verify sk-race-big | head -3; echo "dpkg --verify sk-race-big: $(dpkg --verify sk-race-big | wc -l) lines"
echo "---- clean-up: dpkg --purge sk-race-big"
dpkg --purge sk-race-big 2>&1 | tail -3; echo "purge rc $?"
dpkg-query -W -f '${Package} ${Status}\n' sk-race-big 2>&1; dpkg --audit; echo "dpkg --audit rc $?"
