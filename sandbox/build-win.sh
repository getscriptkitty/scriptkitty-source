#!/usr/bin/env bash
# build-win.sh: build the throwaway, fenced WINDOWS test VM (id 117, name sk-win) on the Proxmox host.
# Runs on the Pi; the host's name and the LAN addresses the fence test uses are lab settings: see sandbox/site.sh.
#
#   sandbox/build-win.sh up        create the VM, fence it BEFORE first boot, install Windows unattended,
#                                  wait for the guest agent, prove the fence, show the proof lines
#   sandbox/build-win.sh fence     (re)apply only the host nftables fence
#   sandbox/build-win.sh control   run the fence control test (LAN blocked from inside, internet open)
#   sandbox/build-win.sh destroy   stop + destroy the VM, remove the fence and the answer ISO, show all are gone
#
# Image: Microsoft's free Windows evaluation ISO (direct download, no form), put at ${ISO} on the host once.
# Setup is unattended: autounattend.xml on a small ISO (genisoimage on the host, like build.sh's seed ISO):
# SATA disk + e1000 NIC (no storage/network drivers needed), OVMF + efidisk + TPM state disk, LabConfig
# bypass keys as a belt-and-braces. A LOCAL account 'bench' (Administrators) with a random password that
# is generated here, kept only in ${PASSFILE} (mode 600) and never printed. No Microsoft account.
# FirstLogon: public DNS only, virtio-win-guest-tools (serial driver + QEMU guest agent), Python for all
# users on PATH, then a reboot. The only door in is the guest agent:
#   ssh "$SK_PVE_HOST" 'qm guest exec 117 -- cmd /c ver'
#
# The fence is the same as build.sh (all on the Proxmox host, matching ONLY this VM's own tap interface), and it is
# applied before the VM's first boot. No host mounts, no shared folders, no keys.
# Memory rule: refuses to start unless >= 3000 MB would stay available on the host after the VM starts.
set -euo pipefail
. "$(dirname "$0")/site.sh"
VMID=${SK_VMID:-117}; NAME=${SK_NAME:-sk-win}; MEM=${SK_MEM:-4096}
TAP=tap${VMID}i0; TABLE=skfence${VMID}
case "$NAME" in sk-*) ;; *) echo "SK_NAME must start with sk-"; exit 1 ;; esac
case "$VMID" in ''|*[!0-9]*) echo "SK_VMID must be a number"; exit 1 ;; esac
[ "$MEM" -le 4096 ] || { echo "SK_MEM may not exceed 4096"; exit 1; }
DISK_GB=${SK_DISK_GB:-60}; [ "$DISK_GB" -le 64 ] || { echo "SK_DISK_GB may not exceed 64"; exit 1; }
ISODIR=/var/lib/vz/template/iso
ISO=${ISODIR}/sk-win-eval.iso            # Windows 11 Enterprise LTSC evaluation (Microsoft fwlink linkid=2289029, en-us)
VIRTIO=${ISODIR}/virtio-win.iso
ANS=${ISODIR}/sk-winans-${VMID}.iso
PYURL=${SK_PYURL:-https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe}
PASSFILE=${SK_WIN_PASSFILE:-${XDG_RUNTIME_DIR:-/tmp}/sk-win-admin-pass}
# --- fin-vm additions (all defaults unchanged for VM 117) ---
# SK_NOPY=1      leave python-installer.exe off the answer ISO (a fresh Windows without Python; the product's own
#                installer brings its embedded Python)
# SK_DISK2_GB=N  add a second virtual disk (sata1, local-zfs, N GB); firstlogon.ps1 formats any RAW disk as NTFS D: DATA
# A VM id other than 117 gets its own admin passfile unless SK_WIN_PASSFILE says otherwise (no shared password).
NOPY=${SK_NOPY:-0}; DISK2_GB=${SK_DISK2_GB:-0}
case "$DISK2_GB" in ''|*[!0-9]*) echo "SK_DISK2_GB must be a number"; exit 1 ;; esac
[ "$DISK2_GB" -le 32 ] || { echo "SK_DISK2_GB may not exceed 32"; exit 1; }
if [ -z "${SK_WIN_PASSFILE:-}" ] && [ "$VMID" != 117 ]; then PASSFILE=${XDG_RUNTIME_DIR:-/tmp}/sk-win-admin-pass-${VMID}; fi
# --- end fin-vm additions ---
HERE=$(cd "$(dirname "$0")" && pwd)
P() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$PVE_HOST" "$@"; }
# every command that changes the VM first proves the id still carries OUR name
OURS="grep -q '^name: ${NAME}\$' /etc/pve/qemu-server/${VMID}.conf"
# run a PowerShell script (stdin) inside the guest through the guest agent, as -EncodedCommand
# (piping a multi-line script to "powershell -Command -" silently prints nothing)
G() { local enc; enc=$(python3 -c 'import sys,base64; print(base64.b64encode(sys.stdin.read().encode("utf-16-le")).decode())')
      P "$OURS" || { echo "VM ${VMID} is not ${NAME}"; exit 97; }
      P "qm guest exec ${VMID} --timeout ${1:-120} -- powershell -NoProfile -NonInteractive -EncodedCommand ${enc}"; }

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
  echo "== from INSIDE the VM (every LAN line must say blocked; the internet line must say OPEN)"
  { printf '$lan = "%s" -split " "; $pveip = "%s"\n' "$LAN_PROBE" "$PVE_IP"; cat <<'EOF'; } | G 180 | python3 -c 'import sys,json; j=json.load(sys.stdin); print(j.get("out-data","")); print(j.get("err-data",""),end="")'
function probe($h,$p){ $c=New-Object Net.Sockets.TcpClient; $a=$c.BeginConnect($h,$p,$null,$null)
  if($a.AsyncWaitHandle.WaitOne(3000) -and $c.Connected){ "${h}:${p} OPEN" } else { "${h}:${p} blocked" }; $c.Close() }
foreach($h in $lan){ probe $h 22; probe $h 80 }
probe $pveip 8006
probe '1.1.1.1' 443
if(Test-Connection $lan[0] -Count 1 -Quiet){ "ping $($lan[0]) OPEN" } else { "ping $($lan[0]) blocked" }
if(Test-Connection $pveip -Count 1 -Quiet){ "ping $pveip OPEN" } else { "ping $pveip blocked" }
if(Get-NetIPAddress -AddressFamily IPv6 -PrefixOrigin RouterAdvertisement,Dhcp -ErrorAction SilentlyContinue){ "ipv6 global address PRESENT" } else { "no global ipv6 address" }
EOF
  echo "== from the Pi (the same LAN ports; these should answer)"
  for hp in $LAN_ANSWER; do
    h=${hp%:*}; p=${hp#*:}
    timeout 3 bash -c "</dev/tcp/$h/$p" 2>/dev/null && echo "$hp answers" || echo "$hp no answer"
  done
  P "nft list table bridge ${TABLE} | grep counter"
}

wait_agent() {
  echo "waiting for Windows to install and the guest agent to answer (up to ~60 min)..."
  for i in $(seq 1 120); do P "qm guest cmd ${VMID} ping" >/dev/null 2>&1 && return 0; sleep 30; done
  echo "guest agent never answered"; return 3
}

answer_iso() {
  [ -s "$PASSFILE" ] || { umask 077; head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20 | sed 's/$/aB3#/' > "$PASSFILE"; }
  chmod 600 "$PASSFILE"
  P "rm -rf /tmp/sk-win-${VMID}.stage && mkdir -p /tmp/sk-win-${VMID}.stage"
  if [ "$NOPY" = 1 ]; then PYFILE=""; else   # fin-vm: SK_NOPY=1 skips the Python installer
    P "cd /tmp/sk-win-${VMID}.stage && wget -q -O python-installer.exe '${PYURL}' && test -s python-installer.exe"; PYFILE=python-installer.exe
  fi
  # the password travels over ssh stdin, never argv
  { sed "s|@@PASS@@|$(cat "$PASSFILE")|g" "$HERE/win/autounattend.xml.in"; } | P "cat > /tmp/sk-win-${VMID}.stage/autounattend.xml"
  P "cat > /tmp/sk-win-${VMID}.stage/firstlogon.ps1" < "$HERE/win/firstlogon.ps1"
  P "cd /tmp/sk-win-${VMID}.stage && genisoimage -quiet -output ${ANS} -volid SKANSWER -joliet -rock autounattend.xml firstlogon.ps1 ${PYFILE}; rm -rf /tmp/sk-win-${VMID}.stage"
}

up() {
  P "test ! -e /etc/pve/qemu-server/${VMID}.conf && test ! -e /etc/pve/lxc/${VMID}.conf" || { echo "id ${VMID} exists; destroy first"; exit 1; }
  P "test -s ${ISO} && test -s ${VIRTIO}" || { echo "missing ${ISO} or ${VIRTIO} on ${PVE_HOST} (see header)"; exit 5; }
  [ -f "$HERE/win/autounattend.xml.in" ] && [ -f "$HERE/win/firstlogon.ps1" ] || { echo "sandbox/win/ files missing"; exit 6; }
  fence                                  # BEFORE the first boot
  answer_iso
  P "qm create ${VMID} --name ${NAME} --memory ${MEM} --balloon 0 --cores 4 --cpu host --machine q35 --bios ovmf \
       --efidisk0 local-zfs:1,efitype=4m,pre-enrolled-keys=1 --tpmstate0 local-zfs:1,version=v2.0 \
       --sata0 local-zfs:${DISK_GB},discard=on,ssd=1 $([ "$DISK2_GB" -gt 0 ] && echo "--sata1 local-zfs:${DISK2_GB},discard=on,ssd=1") --net0 e1000,bridge=vmbr0 --agent enabled=1 --vga std --ostype win11 --onboot 0 \
       --ide0 local:iso/$(basename ${ISO}),media=cdrom --ide1 local:iso/$(basename ${ANS}),media=cdrom --ide2 local:iso/$(basename ${VIRTIO}),media=cdrom \
       --description 'ScriptKitty WINDOWS sandbox. Throwaway. Fenced by nft table bridge ${TABLE}. Evaluation image, unactivated.'"
  # Boot order goes in its own call and is read back (the 11-11 lesson from build.sh).
  P "qm set ${VMID} --boot 'order=ide0;sata0' >/dev/null; qm config ${VMID} | grep -qx 'boot: order=ide0;sata0'" || { echo "boot order did not take"; exit 4; }
  avail=$(P "free -m | awk '/^Mem:/{print \$7}'")
  echo "${PVE_HOST} available: ${avail} MB; after a ${MEM} MB VM: $((avail-MEM)) MB"
  [ $((avail-MEM)) -ge 3000 ] || { echo "REFUSING to start: less than 3000 MB would remain on ${PVE_HOST} (VM created, not started)"; exit 2; }
  start_and_install
}

start_and_install() {
  P "$OURS" || { echo "VM ${VMID} is not ${NAME}"; exit 97; }
  P "qm start ${VMID}"
  # the firmware asks "Press any key to boot from CD": answer it (twice: the first boot and the reboot after the copy phase)
  for i in $(seq 1 25); do P "qm sendkey ${VMID} ret" >/dev/null 2>&1 || true; sleep 2; done
  wait_agent
  echo "== ${PVE_HOST} free -m after start"; P "free -m"
  P "qm guest exec ${VMID} -- cmd /c ver"
  control
}

destroy() {
  P "$OURS" 2>/dev/null && P "qm stop ${VMID} --skiplock 1 2>/dev/null || true; qm destroy ${VMID} --purge 1 --destroy-unreferenced-disks 1 2>/dev/null || true"
  P "rm -f ${ANS}; rm -rf /tmp/sk-win-${VMID}.stage; nft delete table bridge ${TABLE} 2>/dev/null || true"
  rm -f "$PASSFILE"
  echo "== proof it is gone"
  P "qm list | grep -w ${VMID} || echo 'no VM ${VMID}'; ls /etc/pve/qemu-server/${VMID}.conf 2>&1 | tail -1; zfs list -o name | grep -E 'vm-${VMID}-' || echo 'no vm-${VMID} disks'; ls ${ANS} 2>&1 | tail -1; nft list tables | grep ${TABLE} || echo 'no nft table ${TABLE}'"
}

case "${1:-}" in up) up ;; start) start_and_install ;; fence) fence ;; control) control ;; destroy) destroy ;; *) sed -n 2,22p "$0"; exit 1 ;; esac
