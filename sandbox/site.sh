#!/usr/bin/env bash
# site.sh: sourced by build.sh and build-win.sh. The settings of one particular lab (the Proxmox host's name, the
# LAN addresses the fence test probes) are NOT in this repo: they live in a shell file of your own,
# ${SK_SANDBOX_CONF:-~/.config/scriptkitty/sandbox.env}, which may set:
#   SK_PVE_HOST    the Proxmox host's ssh name (default proxmox)
#   SK_PVE_IP      the Proxmox host's LAN address (default: SK_PVE_HOST looked up)
#   SK_LAN_PROBE   LAN hosts that must be BLOCKED from inside a sandbox VM, space-separated; the first one is
#                  also pinged (default: this machine's default gateway)
#   SK_LAN_ANSWER  host:port pairs that must ANSWER from this machine, space-separated
#                  (default: gateway:80, host:22, host:8006)
# sbx, wbx and wscreen read SK_PVE_HOST from the environment or the same file.
SK_SANDBOX_CONF=${SK_SANDBOX_CONF:-$HOME/.config/scriptkitty/sandbox.env}
if [ -r "$SK_SANDBOX_CONF" ]; then . "$SK_SANDBOX_CONF"; fi
PVE_HOST=${SK_PVE_HOST:-proxmox}
GW=$(ip route show default 2>/dev/null | awk '{print $3; exit}' || true)
PVE_IP=${SK_PVE_IP:-$(getent ahostsv4 "$PVE_HOST" 2>/dev/null | awk '{print $1; exit}' || true)}
LAN_PROBE=${SK_LAN_PROBE:-$GW}
LAN_ANSWER=${SK_LAN_ANSWER:-"$GW:80 $PVE_IP:22 $PVE_IP:8006"}
