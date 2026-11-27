#!/bin/bash
# On the VM, as root (sbx run): the branch's tarball unpacked, any old ScriptKitty removed (and its old store, so this
# is a first install), then install.sh as a person runs it; the installed program files' SHA-256 printed.
set -u
hostname; date -u +%Y-%m-%dT%H:%M:%SZ; uname -r; head -n1 /etc/debian_version
sha256sum /opt/sk-e2e.tgz
rm -rf /opt/sk-e2e && mkdir /opt/sk-e2e && tar -xzf /opt/sk-e2e.tgz -C /opt/sk-e2e || exit 3
if [ -e /usr/local/bin/sk ] || [ -e /etc/systemd/system/scriptkitty.service ]; then
  echo "---- an old install is there: install.sh --uninstall"
  bash /opt/sk-e2e/install.sh --uninstall
fi
for m in $(awk '$1 == "scriptkitty" && $3 == "tmpfs" { print $2 }' /proc/mounts); do umount -l "$m"; done
rm -rf /var/lib/scriptkitty /home/dev/e2e /home/dev/held
for d in $(find / -xdev -maxdepth 3 -name .scriptkitty -type d 2>/dev/null); do rm -rf "$d"; done
echo "---- sudo ./install.sh (from /opt/sk-e2e)"
cd /opt/sk-e2e && bash ./install.sh; echo "install.sh exit $?"
echo "---- installed program files against the tarball's skd/"
(cd /usr/local/lib/scriptkitty && sha256sum *.py) > /tmp/inst.sha
(cd /opt/sk-e2e/skd && sha256sum *.py) > /tmp/src.sha
if cmp -s /tmp/inst.sha /tmp/src.sha; then echo "installed *.py: all $(wc -l < /tmp/inst.sha) the same as the tarball's skd/*.py"; else echo "installed *.py DIFFER:"; diff /tmp/src.sha /tmp/inst.sha; fi
grep -E ' (daemon|cli|pgtrash|adapters)\.py$' /tmp/inst.sha
sha256sum /opt/sk-e2e/install.sh
rm -f /tmp/inst.sha /tmp/src.sha
cat /usr/local/bin/sk
systemctl is-active scriptkitty.service
id dev
