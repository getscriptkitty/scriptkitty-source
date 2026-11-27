set -u
echo "---- dpkg database repair after run 4 (the VM's own backup of the status file, then dpkg's own checks)"
cp -a /var/lib/dpkg/status /root/dpkg-status-790-after-run4
sha256sum /var/lib/dpkg/status /var/backups/dpkg.status.0
cp -a /var/backups/dpkg.status.0 /var/lib/dpkg/status
cp -a /var/backups/dpkg.status.0 /var/lib/dpkg/status-old
echo "status: $(grep -c '^Package:' /var/lib/dpkg/status) packages"
dpkg --audit; echo "audit exit $?"
echo "dpkg --verify: $(dpkg --verify 2>/dev/null | wc -l) files differ from their package"
dpkg --verify 2>/dev/null | awk '{print $NF}' | xargs -r dpkg -S 2>/dev/null | cut -d: -f1 | sort | uniq -c | sort -rn | head -20
dpkg -l | awk '/^.[^i ]/ {print}' | head
