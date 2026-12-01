#!/bin/bash
# The go-back's room on a nearly full ext4 disk (see the .py).  f2, g1 and h1 need a folder on a real ext4 disk,
# and g1 and h1 fill it, so as root this makes two small loop disks (1 KB and 4 KB blocks), runs the check on each
# (SK_EXT4_FILL=1) and takes them down again; without root, mkfs.ext4 or a loop device it runs the check alone,
# and those rows say NOT COVERED.
R=$(cd "$(dirname "$0")/../.." && pwd)
PY="$R/tests/dblines/check-ext4-extent-edge-linux.py"
if [ "$(id -u)" != 0 ] || ! command -v mkfs.ext4 >/dev/null 2>&1; then
    exec python3 "$PY"
fi
T=$(mktemp -d "$(python3 "$R/tests/dblines/sk_scratch.py")/sk-ext4edge.XXXXXX") || exit 1
done_() { for b in 1024 4096; do mountpoint -q "$T/m$b" 2>/dev/null && umount "$T/m$b"; done; rm -rf "$T"; }
trap done_ EXIT
rc=0
made=0
for b in 1024 4096; do
    mkdir -p "$T/m$b"
    truncate -s 48M "$T/e$b.img"
    if mkfs.ext4 -q -F -b "$b" -m 0 "$T/e$b.img" >/dev/null 2>&1 &&
            mount -o loop "$T/e$b.img" "$T/m$b" 2>/dev/null; then
        made=1
        SK_EXT4_FILL=1 python3 "$PY" "$T/m$b" || rc=1
    else
        echo "NOT COVERED ext4 $b-byte blocks: no loop disk here (mkfs.ext4 or mount refused)"
    fi
done
if [ "$made" = 0 ]; then
    python3 "$PY" || rc=1
fi
exit $rc
