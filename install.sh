#!/usr/bin/env bash
# ScriptKitty installer. Run as root, inside the machine that should be protected.
#   sudo ./install.sh              install and start
#   sudo ./install.sh --uninstall  stop and remove; says how much the old copies and the diary hold, and asks
#                                  once whether to delete them too (default no; with no terminal they are kept)
#   sudo ./install.sh --uninstall --delete-kept   ... and delete them, without asking
#   sudo ./install.sh --uninstall --keep-kept     ... and keep them, without asking
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB=/usr/local/lib/scriptkitty
BIN=/usr/local/bin/sk
RESET=/usr/local/sbin/sk-reset
UNIT=/etc/systemd/system/scriptkitty.service
PGUNIT=/etc/systemd/system/scriptkitty-pg.service
CLOUDUNIT=/etc/systemd/system/scriptkitty-cloud.service
CONF_DIR=/etc/scriptkitty
CONF=$CONF_DIR/config.toml
SOCK=/run/scriptkitty.sock
RUN=/run/scriptkitty

say()  { printf '%s\n' "$*"; }
die()  { printf 'Stopped: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "this needs to run as root. Try: sudo $0 $*"

case "${1:-}" in --delete-kept|--keep-kept) die "$1 goes with --uninstall: sudo $0 --uninstall $1" ;; esac
if [ "${1:-}" = "--uninstall" ]; then
  case "${2:-}" in
    "") STORE_MODE=ask ;;
    --delete-kept) STORE_MODE=delete ;;
    --keep-kept) STORE_MODE=keep ;;
    *) die "unknown option ${2}. Use: sudo $0 --uninstall [--delete-kept | --keep-kept]" ;;
  esac
  say "Stopping ScriptKitty..."
  systemctl disable --now scriptkitty-cloud.service >/dev/null 2>&1 || true
  systemctl disable --now scriptkitty-pg.service >/dev/null 2>&1 || true
  systemctl disable --now scriptkitty.service >/dev/null 2>&1 || true
  # A Postgres slot left behind makes Postgres keep its change log until the disk is full (seen on the test VM,
  # the try of 11-21): let go of it while pgtrash.py is still here.
  [ -f "$LIB/pgtrash.py" ] && timeout 60 python3 -B "$LIB/pgtrash.py" drop-slot 2>/dev/null
  # While it ran, the service kept an empty cover over its hidden folder on each disk it kept.  The covers
  # outlive the service, and a disk with a cover on it answers "target is busy" to umount: take them off.
  KEPT="$(awk '$1 == "scriptkitty" && $3 == "tmpfs" && $2 ~ /\/\.scriptkitty$/ { print $2 }' /proc/mounts 2>/dev/null)"
  printf '%s\n' "$KEPT" | while IFS= read -r m; do [ -n "$m" ] && umount -l "$(printf '%b' "$m")" 2>/dev/null || true; done
  if [ -f "$HERE/ui/uninstall-ui.sh" ]; then
    timeout 60 bash "$HERE/ui/uninstall-ui.sh" "$LIB" \
      || say "Note: not everything of the window could be removed. See ui/README.md for what it installs."
  fi
  rm -f "$UNIT" "$PGUNIT" "$CLOUDUNIT" "$BIN" "$RESET"
  [ -n "$LIB" ] && rm -rf "$LIB"
  # Its socket and its run folder go too, now that the service is stopped (both are in /run and would last until
  # the computer starts again; the real Linux of 11-23, VM 119, found them left after an uninstall).
  rm -f "$SOCK"; [ -n "$RUN" ] && rm -rf "$RUN"
  if [ -f "$CONF" ] && [ -f "$HERE/packaging/config.toml" ] && cmp -s "$CONF" "$HERE/packaging/config.toml"; then
    rm -f "$CONF"; rmdir "$CONF_DIR" 2>/dev/null || true
  fi
  systemctl daemon-reload >/dev/null 2>&1 || true
  say "ScriptKitty is removed."
  [ -f "$CONF" ] && say "Your settings file was left in place: $CONF"
  # The old copies and the diary: say where they are and how much they hold, then ask once whether to delete them
  # too (real PC of 3 Dec: 58 GB left with only "NOT deleted" said, under a cover nobody could see).  The service is
  # stopped and its covers are off by now.  skd/uninstall_store.py runs from this folder, not from $LIB (gone).
  RUNNING=
  systemctl is-active --quiet scriptkitty.service 2>/dev/null && RUNNING=--running
  if [ -f "$HERE/skd/uninstall_store.py" ] && command -v python3 >/dev/null 2>&1; then
    # the line to run again: the one-liner when install-linux.sh ran this (its folder is gone after), else this script
    [ -n "${SK_REMOVE:-}" ] || SK_REMOVE="sudo $0 --uninstall"
    python3 -I -B "$HERE/skd/uninstall_store.py" --mode "$STORE_MODE" --mounts /proc/mounts --swaps /proc/swaps \
      --machine-id /etc/machine-id --notes /var/lib/scriptkitty --again "$SK_REMOVE --delete-kept" $RUNNING
    rc=$?
    [ $rc -eq 0 ] && exit 0
    [ $rc -eq 3 ] && exit 3
    say "(Could not read the folders it kept; they were not deleted.)"
  fi
  # Name the folders, and give a line that still works now that sk-reset is gone (the old words said to run
  # sk-reset "before uninstalling", read only after it).
  LEFT="$(printf '%s\n' "$KEPT" /var/lib/scriptkitty | while IFS= read -r m; do
            m="$(printf '%b' "$m")"; [ -n "$m" ] && [ -d "$m" ] && printf '%s ' "$m"; done)"
  if [ -n "$LEFT" ]; then
    say "The old copies it kept and its diary were NOT deleted, so nothing is lost by removing it. They are in:"
    say "  ${LEFT% }"
    say "To delete them too:  sudo rm -rf ${LEFT% }"
  fi
  exit 0
fi

for f in skd/cli.py skd/daemon.py packaging/scriptkitty.service packaging/config.toml tools/sk-reset; do
  [ -f "$HERE/$f" ] || die "I cannot find $f next to install.sh. Run this from a full copy of the ScriptKitty folder."
done
command -v python3 >/dev/null 2>&1 || die "python3 is needed and was not found."
command -v systemctl >/dev/null 2>&1 || die "systemd is needed and was not found."

say "Copying files..."
mkdir -p "$LIB" "$CONF_DIR" || die "could not create folders."
cp "$HERE"/skd/*.py "$LIB"/ || die "could not copy the program files."
chmod 644 "$LIB"/*.py
printf '#!/bin/sh\nexec python3 -B /usr/local/lib/scriptkitty/cli.py "$@"\n' > "$BIN" || die "could not write $BIN."
chmod 755 "$BIN"
install -m 755 "$HERE/tools/sk-reset" "$RESET" || die "could not install sk-reset."
install -m 644 "$HERE/packaging/scriptkitty.service" "$UNIT" || die "could not install the service file."
install -m 644 "$HERE/packaging/scriptkitty-cloud.service" "$CLOUDUNIT" || die "could not install the cloud service file."
if [ -e "$CONF" ]; then
  say "Keeping your existing settings: $CONF"
else
  install -m 644 "$HERE/packaging/config.toml" "$CONF" || die "could not install the settings file."
fi

say "Starting ScriptKitty..."
systemctl daemon-reload || die "systemd did not accept the change."
systemctl enable scriptkitty.service >/dev/null 2>&1 || die "could not switch ScriptKitty on. Look with: journalctl -u scriptkitty -n 50"
# restart, not just start: when this is an update, the service that is already running must pick up the new files
systemctl restart scriptkitty.service >/dev/null 2>&1 || die "could not start ScriptKitty. Look with: journalctl -u scriptkitty -n 50"
if ! "$BIN" wait --watching --timeout 300; then
  die "ScriptKitty started but is not keeping old versions yet. Look with: journalctl -u scriptkitty -n 50"
fi

if command -v pg_lsclusters >/dev/null 2>&1 \
   && pg_lsclusters -h 2>/dev/null | awk '$4=="online"{f=1} END{exit !f}'; then
  say "Found a running Postgres database. Adding undo for it..."
  if [ -f "$LIB/pgtrash.py" ]; then
    python3 "$LIB/pgtrash.py" setup || say "Note: the Postgres part did not set up. Files are still protected."
  fi
fi

# The window and the menu-bar cat are their own piece with their own installer.  It decides where its files go
# and how it starts for each person, and whether this machine has a desktop at all.  It starts nothing as root.
# On Linux ScriptKitty is the command line (sk), on purpose: the desktop cat was never run in a real login session
# on GNOME, KDE or Wayland, so it is set up only when asked for: SK_WINDOW=1 in front of the install command.
if [ "${SK_WINDOW:-0}" = "1" ] && [ -f "$HERE/ui/install-ui.sh" ]; then
  timeout 60 bash "$HERE/ui/install-ui.sh" "$LIB" \
    || say "Note: the window did not set up. ScriptKitty itself runs all the same."
fi

WATCHING="$("$BIN" status --json 2>/dev/null | python3 -c '
import json, sys
try:
    r = json.load(sys.stdin)
    print(", ".join(d.get("mnt", "?") for d in r.get("filesystems", [])))
except Exception:
    pass' 2>/dev/null)"
NOTWATCHED="$("$BIN" status --json 2>/dev/null | python3 -c '
import json, sys
try:
    r = json.load(sys.stdin)
    for x in r.get("not_kept", []):
        if x.get("kind") in ("unwatched", "disk"):
            print("  %s: %s" % (x.get("path"), x.get("why")))
            if x.get("cmd"):
                print("      to keep it too: %s" % x["cmd"])
except Exception:
    pass' 2>/dev/null)"
say ""
say "ScriptKitty is on and keeping old versions on: ${WATCHING:-(sk status lists the disks)}"
if [ -n "$NOTWATCHED" ]; then
  say "Not kept (nothing on these can be undone):"
  say "$NOTWATCHED"
fi
say "See what changed:   sk list"
say "Undo something:     sk undo NUMBER   (or go back in time: sk back 10m)"
say "Remove it:          ${SK_REMOVE:-sudo $0 --uninstall}"
exit 0
