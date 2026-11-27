#!/bin/sh
# ui/install-ui.sh: puts the window and the cat in place. Called by install.sh, as root, once,
# with one argument: the folder the engine's own files were copied to.
# It starts nothing as root. On a machine with no desktop it copies the files and does nothing else:
# the service and `sk` do not need any part of this.
set -u
LIB="${1:-/usr/local/lib/scriptkitty}"
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$LIB/ui"

mkdir -p "$DEST" || { echo "The window could not be installed: $DEST cannot be made."; exit 1; }
rm -rf "$DEST/web"
cp "$SRC"/words.py "$SRC"/moments.py "$SRC"/firstminute.py "$SRC"/agents.json "$SRC"/cat.py "$SRC"/engine.py "$SRC"/server.py \
   "$SRC"/tray.py "$SRC"/window.py "$DEST"/ || { echo "The window's files could not be copied."; exit 1; }
cp -r "$SRC"/web "$DEST"/web || { echo "The window's page could not be copied."; exit 1; }
rm -rf "$DEST/licences"
cp -r "$SRC"/licences "$DEST"/licences || { echo "The window's licence texts could not be copied."; exit 1; }
chmod -R a+rX,go-w "$DEST"

# the look: hosts find the tray pictures by name in this folder, flat or as an icon theme
for BAR in dark light; do
    T="$DEST/web/looks/tray/$BAR"
    mkdir -p "$T/hicolor/scalable/apps"
    cp "$T"/scriptkitty-*.svg "$T/hicolor/scalable/apps/" 2>/dev/null
done

# is there a desktop on this machine?
# (one folder at a time: `ls` of both fails when either is missing, and a machine with only X
# sessions was then taken for one with no desktop; seen in the sandbox on 2026-11-12)
has_desktop() {
    for f in /usr/share/xsessions/*.desktop /usr/share/wayland-sessions/*.desktop; do
        [ -e "$f" ] && return 0
    done
    return 1
}
if ! has_desktop; then
    echo "No desktop on this machine: the window and the cat are not set up. ScriptKitty works from the command line: sk"
    exit 0
fi

# the cat needs python3-gi (a small package most desktops already have). The window uses WebKitGTK
# when the desktop has it and the user's own browser when it does not; nothing big is pulled in.
if ! python3 -c 'import gi' >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            -o DPkg::Lock::Timeout=10 -o Acquire::http::Timeout=10 -o Acquire::Retries=0 \
            python3-gi gir1.2-glib-2.0 >/dev/null 2>&1 \
            || echo "The cat needs the package python3-gi, and it could not be installed just now. Install it and log in again."
    else
        echo "The cat needs the package python3-gi (PyGObject). Install it and log in again."
    fi
fi

mkdir -p /etc/xdg/autostart /usr/local/share/applications
cat > /etc/xdg/autostart/scriptkitty-cat.desktop <<EOT
[Desktop Entry]
Type=Application
Name=ScriptKitty
Comment=The cat in the tray: shows whether ScriptKitty is protecting
Exec=/usr/bin/python3 $DEST/tray.py
Icon=$DEST/web/looks/asleep.svg
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOT
cat > /usr/local/share/applications/scriptkitty-window.desktop <<EOT
[Desktop Entry]
Type=Application
Name=ScriptKitty
Comment=See what changed on this machine and undo it
Exec=/usr/bin/python3 $DEST/window.py
Icon=$DEST/web/looks/asleep.svg
Terminal=false
Categories=Utility;System;
EOT
chmod 644 /etc/xdg/autostart/scriptkitty-cat.desktop /usr/local/share/applications/scriptkitty-window.desktop
echo "The window and the cat are installed. The cat shows up at your next login; the window is in the application menu as ScriptKitty."
exit 0
