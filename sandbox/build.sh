#!/usr/bin/env bash
# build.sh: rebuild the ScriptKitty sandbox from nothing. Runs on the Pi; drives the Proxmox host over ssh
# (its name and the LAN addresses the fence test uses are lab settings: see sandbox/site.sh).
#
#   sandbox/build.sh up        create the VM, fence it, boot it, prove the fence, provision it
#   sandbox/build.sh resume    VM exists already: wait for it, prove the fence, provision it
#   sandbox/build.sh fence     (re)apply only the host nftables fence
#   sandbox/build.sh control   run the fence control test (LAN blocked from inside, answers from the Pi)
#   sandbox/build.sh destroy   stop + destroy the VM, remove the fence and the seed ISO, show all are gone
#
# Which sandbox (so two can exist side by side, e.g. the builder's and the examiner's):
#   SK_VMID   VM id on the host       (default 114)
#   SK_NAME   VM name and hostname    (default sk-sandbox; must start with "sk-")
#   SK_MEM    memory in MB            (default 2048; never more)
# The interface (tap<ID>i0), the nft table (skfence<ID>) and the seed ISO follow from the id.
#
# The fence (all on the Proxmox host, matching ONLY this VM's own tap interface):
#   - bridge forward: drop IPv6 and every private/LAN IPv4 destination coming from the tap
#   - bridge input:   drop everything from the tap addressed to the Proxmox host itself
# No host mounts, no keys, no accounts. The only door in is the guest agent (sandbox/sbx).
# Memory rule: refuses to create unless >= 3000 MB would stay available on the host after the VM starts.
set -euo pipefail
. "$(dirname "$0")/site.sh"
VMID=${SK_VMID:-114}; NAME=${SK_NAME:-sk-sandbox}; MEM=${SK_MEM:-2048}
TAP=tap${VMID}i0; TABLE=skfence${VMID}
case "$NAME" in sk-*) ;; *) echo "SK_NAME must start with sk-"; exit 1 ;; esac
case "$VMID" in ''|*[!0-9]*) echo "SK_VMID must be a number"; exit 1 ;; esac
[ "$MEM" -le 2048 ] || { echo "SK_MEM may not exceed 2048"; exit 1; }
IMG=/var/lib/vz/template/iso/debian-13-genericcloud-amd64.qcow2
SEED=/var/lib/vz/template/iso/sk-seed-${VMID}.iso
HERE=$(cd "$(dirname "$0")" && pwd)
export SK_VMID=$VMID SK_NAME=$NAME
P() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$PVE_HOST" "$@"; }
# every command that changes the VM first proves the id still carries OUR name
OURS="grep -q '^name: ${NAME}\$' /etc/pve/qemu-server/${VMID}.conf"

fence() {
  P "nft -f -" <<EOF
table bridge ${TABLE}
delete table bridge ${TABLE}
table bridge ${TABLE} {
  chain sk_forward {
    type filter hook forward priority -10; policy accept;
    iifname "${TAP}" ether type ip6 counter drop
    iifname "${TAP}" ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10, 127.0.0.0/8 } counter drop
  }
  chain sk_input {
    type filter hook input priority -10; policy accept;
    iifname "${TAP}" counter drop
  }
}
EOF
  P "nft list table bridge ${TABLE}"
}

control() {
  echo "== from INSIDE the sandbox (every LAN line must say blocked; the internet line must say OPEN)"
  { printf 'LAN="%s"; PVE_IP="%s"\n' "$LAN_PROBE" "$PVE_IP"; cat <<'EOF'; } | "$HERE/sbx" run -t 120
probe() { timeout 3 bash -c "</dev/tcp/$1/$2" 2>/dev/null && echo "$1:$2 OPEN" || echo "$1:$2 blocked"; }
for h in $LAN; do probe $h 22; probe $h 80; done
probe $PVE_IP 8006
probe 1.1.1.1 443
ip -6 addr show scope global | grep -q inet6 && echo "ipv6 global address PRESENT" || echo "no global ipv6 address"
timeout 4 ping -6 -c1 2606:4700:4700::1111 >/dev/null 2>&1 && echo "ipv6 OPEN" || echo "ipv6 blocked"
EOF
  echo "== from the Pi (the same LAN ports; these should answer)"
  for hp in $LAN_ANSWER; do
    h=${hp%:*}; p=${hp#*:}
    timeout 3 bash -c "</dev/tcp/$h/$p" 2>/dev/null && echo "$hp answers" || echo "$hp no answer"
  done
  P "nft list table bridge ${TABLE} | grep counter"
}

wait_agent() {
  echo "waiting for the guest agent (first boot installs it from the internet)..."
  for i in $(seq 1 96); do "$HERE/sbx" 'up?' 2>/dev/null && return 0; sleep 5; done
  echo "guest agent never answered"; return 3
}

up() {
  P "test ! -e /etc/pve/qemu-server/${VMID}.conf && test ! -e /etc/pve/lxc/${VMID}.conf" || { echo "id ${VMID} exists; destroy first"; exit 1; }
  # "From nothing" means: from a Proxmox host that holds Debian's own cloud image. It is not fetched here, on purpose:
  # nothing is downloaded onto the host without its owner knowing.
  P "test -s ${IMG}" || { echo "the base image is not on ${PVE_HOST}: ${IMG}"; echo "fetch it once: ssh ${PVE_HOST} 'wget -O ${IMG} https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2'"; exit 5; }
  avail=$(P "free -m | awk '/^Mem:/{print \$7}'")
  echo "${PVE_HOST} available: ${avail} MB; after a ${MEM} MB VM: $((avail-MEM)) MB"
  [ $((avail-MEM)) -ge 3000 ] || { echo "REFUSING: less than 3000 MB would remain on ${PVE_HOST}"; exit 2; }
  fence
  # NoCloud seed: guest agent, an unprivileged 'bench' user with NO sudo, DHCP with public DNS only.
  P "rm -rf /tmp/sk-seed-${VMID} && mkdir -p /tmp/sk-seed-${VMID} && cat > /tmp/sk-seed-${VMID}/user-data" <<EOF
#cloud-config
hostname: ${NAME}
manage_etc_hosts: true
ssh_pwauth: false
users:
  - name: bench
    shell: /bin/bash
    lock_passwd: true
package_update: true
packages: [qemu-guest-agent]
runcmd:
  - systemctl enable --now qemu-guest-agent
EOF
  P "printf 'instance-id: ${NAME}-%s\nlocal-hostname: ${NAME}\n' \$(date +%s) > /tmp/sk-seed-${VMID}/meta-data; cat > /tmp/sk-seed-${VMID}/network-config" <<'EOF'
version: 2
ethernets:
  nic0:
    match: {name: "e*"}
    dhcp4: true
    dhcp6: false
    accept-ra: false
    link-local: []
    dhcp4-overrides: {use-dns: false}
    nameservers: {addresses: [1.1.1.1, 9.9.9.9]}
EOF
  P "cd /tmp/sk-seed-${VMID} && genisoimage -quiet -output ${SEED} -volid cidata -joliet -rock user-data meta-data network-config; rm -rf /tmp/sk-seed-${VMID}"
  P "qm create ${VMID} --name ${NAME} --memory ${MEM} --balloon 0 --cores 4 --cpu host --net0 virtio,bridge=vmbr0 \
       --scsihw virtio-scsi-single --agent enabled=1 --serial0 socket --vga serial0 --ostype l26 --onboot 0 \
       --description 'ScriptKitty sandbox. Throwaway. Fenced by nft table bridge ${TABLE}.' && \
     qm set ${VMID} --scsi0 local-zfs:0,import-from=${IMG},discard=on,iothread=1,mbps_wr=300 && \
     qm disk resize ${VMID} scsi0 24G && \
     qm set ${VMID} --ide2 local:iso/sk-seed-${VMID}.iso,media=cdrom"
  # Boot order goes in its own call and is read back. (Learned 2026-11-11: set together with --ide2 it
  # ended up 'net0;ide2' and the VM network-booted for five minutes instead of touching its disk.)
  P "qm set ${VMID} --boot order=scsi0 >/dev/null; qm config ${VMID} | grep -qx 'boot: order=scsi0'" || { echo "boot order did not take"; exit 4; }
  P "qm start ${VMID}"
  wait_agent
  control
  # SK_BARE=1: a clean machine for the install test (13 Nov): only the cloud image and its guest agent
  [ -n "${SK_BARE:-}" ] && { echo "bare: not provisioned"; return 0; }
  provision
}

resume() {
  P "$OURS" || { echo "VM ${VMID} is not ${NAME}"; exit 97; }
  wait_agent
  control
  provision
}

provision() {
  "$HERE/sbx" run -t 1500 <<'EOF'
set -e
export DEBIAN_FRONTEND=noninteractive
case "$(hostname)" in sk-*) ;; *) exit 9 ;; esac
apt-get update -qq
apt-get install -y -qq python3 git sqlite3 strace btrfs-progs xfsprogs e2fsprogs attr acl rsync jq curl ca-certificates \
   docker.io postgresql postgresql-contrib python3-psycopg gcc libc6-dev linux-image-amd64 >/dev/null
# real-kernel filesystems to test copy-on-write: loop-backed btrfs and XFS (reflink) volumes
mkdir -p /vol/btrfs /vol/xfs /var/lib/sk-loops
# Fully allocated, not sparse: a case that fills / to the brim must not be able to break the disks that live in files on it
# (measured 2026-11-12: with sparse files btrfs hit a write error and went read-only when / was filled).
[ -f /var/lib/sk-loops/btrfs.img ] || { fallocate -l 6G /var/lib/sk-loops/btrfs.img; mkfs.btrfs -q /var/lib/sk-loops/btrfs.img; }
[ -f /var/lib/sk-loops/xfs.img ]   || { fallocate -l 6G /var/lib/sk-loops/xfs.img;   mkfs.xfs -q -m reflink=1 /var/lib/sk-loops/xfs.img; }
grep -q /vol/btrfs /etc/fstab || echo "/var/lib/sk-loops/btrfs.img /vol/btrfs btrfs loop,nofail,nodiscard 0 0" >> /etc/fstab
grep -q /vol/xfs   /etc/fstab || echo "/var/lib/sk-loops/xfs.img /vol/xfs xfs loop,nofail 0 0" >> /etc/fstab
# The image boots Debian's stripped "cloud" kernel. People's machines run the ordinary one, so test on that:
# make the ordinary kernel the default and reboot into it.
python3 - <<'PY'
import glob, re, subprocess
ks = sorted(k for k in glob.glob('/boot/vmlinuz-*-amd64') if 'cloud' not in k)
ver = ks[-1].split('vmlinuz-')[1]
cfg = open('/boot/grub/grub.cfg').read()
sub = re.search(r"submenu '[^']*' \$menuentry_id_option '([^']+)'", cfg).group(1)
ent = re.search(r"menuentry '[^']*with Linux %s' [^\n]*\$menuentry_id_option '([^']+)'" % re.escape(ver), cfg).group(1)
open('/etc/default/grub.d/99-sk-kernel.cfg', 'w').write("GRUB_DEFAULT='%s>%s'\n" % (sub, ent))
subprocess.check_call(['update-grub'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('default kernel set to', ver)
PY
EOF
  echo "rebooting into the ordinary kernel..."
  "$HERE/sbx" run -t 20 <<< '(sleep 1; systemctl reboot) >/dev/null 2>&1 &' || true
  sleep 20
  wait_agent
  "$HERE/sbx" run -t 600 <<'EOF'
set -e
case "$(uname -r)" in *cloud*) echo "STILL ON THE CLOUD KERNEL: $(uname -r)"; exit 8 ;; esac
systemctl daemon-reload; mount -a
mkdir -p /vol/btrfs/bench /vol/xfs/bench; chown bench:bench /vol/btrfs/bench /vol/xfs/bench
systemctl is-active --quiet docker || systemctl start docker
docker pull -q alpine:3.20 >/dev/null
echo "kernel: $(uname -r)"; df -hT / /vol/btrfs /vol/xfs | cat; docker --version; psql --version
grep -E 'CONFIG_FANOTIFY' /boot/config-$(uname -r)
EOF
}

destroy() {
  P "$OURS" 2>/dev/null && P "qm stop ${VMID} --skiplock 1 2>/dev/null || true; qm destroy ${VMID} --purge 1 --destroy-unreferenced-disks 1 2>/dev/null || true"
  P "rm -f ${SEED} /tmp/sk-console-${VMID}.log; rm -rf /tmp/sk-seed-${VMID}; nft delete table bridge ${TABLE} 2>/dev/null || true"
  echo "== proof it is gone"
  P "qm list | grep -w ${VMID} || echo 'no VM ${VMID}'; ls /etc/pve/qemu-server/${VMID}.conf 2>&1 | tail -1; zfs list -o name | grep -E 'vm-${VMID}-' || echo 'no vm-${VMID} disks'; ls ${SEED} 2>&1 | tail -1; nft list tables | grep ${TABLE} || echo 'no nft table ${TABLE}'"
}

case "${1:-}" in up) up ;; resume) resume ;; fence) fence ;; control) control ;; provision) provision ;; destroy) destroy ;; *) sed -n 2,20p "$0"; exit 1 ;; esac
