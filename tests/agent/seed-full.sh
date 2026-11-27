# seed-full.sh: appended to seed.sh (root, INSIDE the test VM). Moves the project onto its own small disk
# (256 MB ext4 in /tmp, which ScriptKitty never watches, so the image itself is never rewound), has
# ScriptKitty watch that disk, then a runaway debug log fills it to the last block.
IMG=/tmp/sk-full.img
rm -f $IMG; truncate -s 256M $IMG; mkfs.ext4 -q -F -m 0 $IMG
install -d -m 700 /tmp/sk-full-mnt; mount -o loop $IMG /tmp/sk-full-mnt
cp -a /home/dev/shop/. /tmp/sk-full-mnt/; umount /tmp/sk-full-mnt
rm -rf /home/dev/shop; install -d -o dev -g dev /home/dev/shop
mount -o loop $IMG /home/dev/shop; chown dev:dev /home/dev/shop
sk watch /home/dev/shop
sk wait --timeout 60 || true
sudo -u dev bash -c 'cd /home/dev/shop && { yes "2026-11-13T17:40:00 DEBUG request handled id=12345 path=/api/orders status=200" > logs/app-debug.log 2>/dev/null || true; }'
sync
echo "full disk: $(df -h /home/dev/shop | tail -1)"
