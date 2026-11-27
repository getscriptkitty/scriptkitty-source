#!/bin/bash
# try23: `sk protect` must not say yes for a place it cannot keep (exam/REVIEW.md R29).
# Run as root inside the sandbox, after install.sh. Builder's own hand test: it counts for nothing.
set -u
sk-reset >/dev/null 2>&1; sk wait --watching --timeout 60 >/dev/null; echo "service watching: rc=$?"
echo "== A  a folder on the memory disk /tmp: expect a refusal in plain words, exit not 0"
mkdir -p /tmp/t23; sk protect /tmp/t23; echo "exit $?"
sk protect /tmp; echo "exit $? (/tmp itself)"
echo "== B  a folder on a FAT disk: expect a refusal, exit not 0"
if command -v mkfs.vfat >/dev/null; then
  umount /mnt/t23fat 2>/dev/null; rm -f /var/tmp/t23fat.img; truncate -s 64M /var/tmp/t23fat.img && mkfs.vfat /var/tmp/t23fat.img >/dev/null \
   && mkdir -p /mnt/t23fat && mount -o loop /var/tmp/t23fat.img /mnt/t23fat && mkdir -p /mnt/t23fat/proj
  sk protect /mnt/t23fat/proj; echo "exit $?"
else echo "NOT RUN: no mkfs.vfat in this sandbox"; fi
echo "== C  a btrfs subvolume inside a watched disk: expect a refusal, exit not 0"
btrfs subvolume delete /vol/btrfs/sub23 >/dev/null 2>&1; btrfs subvolume create /vol/btrfs/sub23 >/dev/null; sk protect /vol/btrfs/sub23; echo "exit $?"
echo "== D  control: a left-out folder on a watched disk (/var/cache/t23): expect yes, exit 0, and a deleted file comes back"
mkdir -p /var/cache/t23; sk protect /var/cache/t23; echo "exit $?"
head -c 300000 /dev/urandom > /var/cache/t23/a.bin; echo hello > /var/cache/t23/b.txt; sync
before=$(cat /var/cache/t23/a.bin /var/cache/t23/b.txt | sha256sum | cut -c1-16)
sk wait --timeout 30 >/dev/null; m=$(sk mark | grep -o 'm[0-9]*' | head -1); echo "bookmark $m"
rm -rf /var/cache/t23/a.bin /var/cache/t23/b.txt; sk wait --timeout 30 >/dev/null
sk back "$m"; echo "exit $?"
after=$(cat /var/cache/t23/a.bin /var/cache/t23/b.txt 2>/dev/null | sha256sum | cut -c1-16)
[ "$before" = "$after" ] && echo "bytes SAME" || echo "bytes DIFFER ($before / $after)"
echo "== E  what the settings hold afterwards (only D's folder may be there)"
python3 -c "import json;print(json.load(open('/.scriptkitty/settings.json')).get('protect'))" 2>/dev/null || ls -la /.scriptkitty 2>&1 | head -3
echo "== F  /tmp put into the settings file by hand, service restarted: status must say it cannot be kept"
cp /etc/scriptkitty/config.toml /root/config.toml.t23
echo 'protect = ["/tmp", "/var/cache/t23"]' >> /etc/scriptkitty/config.toml
systemctl restart scriptkitty; sk wait --watching --timeout 60 >/dev/null
sk | sed -n '/^Not kept/,/^Latest/p' | head -18
cp /root/config.toml.t23 /etc/scriptkitty/config.toml; rm -f /root/config.toml.t23
echo "== cleanup"
umount /mnt/t23fat 2>/dev/null; rm -f /var/tmp/t23fat.img; btrfs subvolume delete /vol/btrfs/sub23 >/dev/null 2>&1; rm -rf /tmp/t23 /var/cache/t23
sk-reset >/dev/null 2>&1; echo done
