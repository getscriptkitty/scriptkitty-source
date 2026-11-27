#!/bin/bash
# On the VM, as root: the two lab packages of round 11 (no network): sk-race-test (vm-facts.sh's "tiny package" lines) and
# sk-race-big (vm-bigdeb.sh).  Each postinst sleeps SKRT_SLEEP s, so a dpkg run holds its locks for a known time.
set -u
rm -rf /root/skrt && mkdir -p /root/skrt/DEBIAN /root/skrt/usr/share/sk-race-test
printf 'Package: sk-race-test\nVersion: 1.0\nArchitecture: all\nMaintainer: lab <lab@localhost>\nDescription: lab package for a race test\n' > /root/skrt/DEBIAN/control
printf '#!/bin/sh\nsleep "${SKRT_SLEEP:-3}"\nexit 0\n' > /root/skrt/DEBIAN/postinst; chmod 755 /root/skrt/DEBIAN/postinst
head -c 200000 /dev/urandom > /root/skrt/usr/share/sk-race-test/blob
dpkg-deb --build /root/skrt /root/sk-race-test.deb 2>&1 | tail -1
bash /opt/vm-bigdeb.sh
