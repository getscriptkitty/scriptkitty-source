#!/bin/bash
# On the VM, as root: the 4,000-file lab package sk-race-big (no network), postinst sleeps SKRT_SLEEP s.
set -u
rm -rf /root/skrb && mkdir -p /root/skrb/DEBIAN
printf 'Package: sk-race-big\nVersion: 1.0\nArchitecture: all\nMaintainer: lab <lab@localhost>\nDescription: lab package for a race test, 4000 files\n' > /root/skrb/DEBIAN/control
printf '#!/bin/sh\nsleep "${SKRT_SLEEP:-1}"\nexit 0\n' > /root/skrb/DEBIAN/postinst; chmod 755 /root/skrb/DEBIAN/postinst
for d in $(seq 0 39); do mkdir -p /root/skrb/usr/share/sk-race-big/d$d; for f in $(seq 0 99); do echo "file $d $f $RANDOM" > /root/skrb/usr/share/sk-race-big/d$d/f$f; done; done
dpkg-deb --build /root/skrb /root/sk-race-big.deb 2>&1 | tail -1; ls -la /root/sk-race-big.deb; find /root/skrb/usr -type f | wc -l
