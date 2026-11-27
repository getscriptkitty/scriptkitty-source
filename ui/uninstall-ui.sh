#!/bin/sh
# ui/uninstall-ui.sh: takes the window and the cat away again. Called by install.sh --uninstall, as root.
# A cat that is running keeps running until its user logs out; it protects nothing itself.
LIB="${1:-/usr/local/lib/scriptkitty}"
rm -f /etc/xdg/autostart/scriptkitty-cat.desktop /usr/local/share/applications/scriptkitty-window.desktop
case "$LIB" in
    /*/*) rm -rf "$LIB/ui" ;;
esac
exit 0
