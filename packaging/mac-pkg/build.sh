#!/usr/bin/env bash
# Builds dist/ScriptKitty-<version>.pkg, a flat macOS installer package (unsigned: a Developer ID is a purchase).
# Usage: packaging/mac-pkg/build.sh [--out DIR] [--version X.Y.Z]     (default DIR: dist/; version: 0.2.<commit count>, as the Windows build)
# Needs: xar (apt-get install xar), cpio, gzip, python3, curl (first time only). mkbom comes from bomutils: found in PATH or
# in the build cache, else built there once from a pinned commit (needs git, make, g++).
# The pinned macOS Pythons (python-build-standalone, both processors) are read from install-mac.sh (version and SHA256: one place),
# downloaded once into $SK_BUILD_CACHE (default ~/.cache/scriptkitty-build, outside git), checked against that SHA256 on every build.
# Offline build: put the two tarballs in the cache first. Neither the .pkg nor the cache is in git.
# What the package holds: install-mac.sh, mac.py, cloud.py, cloudcert.py, ui/, ScriptKitty's launcher (packaging/mac-launcher/ScriptKitty, built on a Mac,
# pinned in install-mac.sh) and the two Python tarballs in "/Library/Application Support/ScriptKitty-pkg";
# its postinstall runs that install-mac.sh (the one-line install's script), which does the real install with no download, then removes the folder.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="$HERE/dist"
VER="${SK_VERSION:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --version) VER="$2"; shift 2 ;;
    *) echo "usage: packaging/mac-pkg/build.sh [--out DIR] [--version X.Y.Z]" >&2; exit 2 ;;
  esac
done
for t in xar cpio gzip python3; do command -v $t >/dev/null || { echo "build: $t is not installed" >&2; exit 1; }; done
if [ -z "$VER" ]; then
  n=$(git -C "$HERE" rev-list --count HEAD 2>/dev/null || echo 0)
  VER="0.2.$n"
fi
case "$VER" in [0-9]*.[0-9]*.[0-9]*) ;; *) echo "build: version '$VER' is not X.Y.Z" >&2; exit 1 ;; esac
case "$VER" in *[!0-9.]*) echo "build: version '$VER' is not X.Y.Z" >&2; exit 1 ;; esac

IM="$HERE/packaging/install-mac.sh"
PYTAG=$(sed -n "s/^PYTAG=\([0-9]*\).*/\1/p" "$IM" | head -1)
PYVER=$(sed -n "s/^PYVER=\([0-9.]*\).*/\1/p" "$IM" | head -1)
SHA_A=$(sed -n "s/^[[:space:]]*aarch64) PYSHA=\([0-9a-f]\{64\}\).*/\1/p" "$IM" | head -1)
SHA_X=$(sed -n "s/^[[:space:]]*x86_64\{0,1\})[[:space:]]*PYSHA=\([0-9a-f]\{64\}\).*/\1/p" "$IM" | head -1)
[ -n "$PYTAG" ] && [ -n "$PYVER" ] && [ -n "$SHA_A" ] && [ -n "$SHA_X" ] || { echo "build: could not read the pinned Python from install-mac.sh" >&2; exit 1; }

CACHE="${SK_BUILD_CACHE:-$HOME/.cache/scriptkitty-build}"
mkdir -p "$CACHE"
sha() { sha256sum "$1" | cut -d' ' -f1; }
for A in aarch64 x86_64; do
  F="cpython-$PYVER+$PYTAG-$A-apple-darwin-install_only.tar.gz"
  if [ ! -f "$CACHE/$F" ]; then
    echo "build: fetching $F from github.com/astral-sh/python-build-standalone into $CACHE (once)"
    curl -fsSL --proto '=https' --tlsv1.2 -o "$CACHE/$F.part" \
      "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTAG/cpython-$PYVER%2B$PYTAG-$A-apple-darwin-install_only.tar.gz" \
      || { rm -f "$CACHE/$F.part"; echo "build: download failed; put $F in $CACHE and run again" >&2; exit 1; }
    mv "$CACHE/$F.part" "$CACHE/$F"
  fi
  want=$SHA_A; [ $A = x86_64 ] && want=$SHA_X
  [ "$(sha "$CACHE/$F")" = "$want" ] || { echo "build: $CACHE/$F does not match the SHA256 pinned in install-mac.sh; remove it and run again" >&2; exit 1; }
done

MKBOM=$(command -v mkbom || true)
[ -n "$MKBOM" ] || MKBOM="$CACHE/bin/mkbom"
if [ ! -x "$MKBOM" ]; then
  echo "build: building mkbom (bomutils, pinned commit) into $CACHE/bin (once)"
  BT=$(mktemp -d)
  git clone -q https://github.com/hogliux/bomutils.git "$BT/src" && git -C "$BT/src" checkout -q c247002e2f49878bab32dd0fcf805810ae0992cb \
    && make -C "$BT/src" >/dev/null 2>&1 || { rm -rf "$BT"; echo "build: could not build mkbom" >&2; exit 1; }
  mkdir -p "$CACHE/bin" && cp "$BT/src/build/bin/mkbom" "$BT/src/build/bin/lsbom" "$CACHE/bin/" && rm -rf "$BT"
fi

T=$(mktemp -d -p "$CACHE" mac-pkg-build.XXXXXX); trap 'rm -rf "$T"' EXIT
mkdir -p "$OUT"
ID=com.scriptkitty.mac.pkg
STAGE_REL="Library/Application Support/ScriptKitty-pkg"
R="$T/root/$STAGE_REL"
mkdir -p "$R" "$T/scripts" "$T/pkg"
cp "$IM" "$R/install-mac.sh"
cp "$HERE/skd/mac.py" "$R/mac.py"
cp "$HERE/skd/cloud.py" "$HERE/skd/cloudcert.py" "$R/"       # the cloud engine (sudo sk cloud setup starts it)
cp "$HERE/packaging/mac-launcher/ScriptKitty" "$R/ScriptKitty"
( cd "$HERE" && tar --exclude=__pycache__ --exclude='*.pyc' --exclude=ui/dev --exclude=ui/room --exclude=ui/check_offline.py \
    --exclude=ui/install-ui.sh --exclude=ui/uninstall-ui.sh --exclude=ui/README.md --exclude=ui/win_tray.py -cf - ui ) | tar -xf - -C "$R"
for A in aarch64 x86_64; do cp "$CACHE/cpython-$PYVER+$PYTAG-$A-apple-darwin-install_only.tar.gz" "$R/"; done
cp "$HERE/packaging/mac-pkg/scripts/preinstall" "$HERE/packaging/mac-pkg/scripts/postinstall" "$T/scripts/"
chmod 755 "$R/install-mac.sh" "$R/ScriptKitty" "$T/scripts/preinstall" "$T/scripts/postinstall"
find "$T/root" -type d -exec chmod 755 {} +
find "$T/root" -type f ! -name install-mac.sh ! -name ScriptKitty -exec chmod 644 {} +
find "$T/root" "$T/scripts" -exec touch -h -d '2026-01-01 00:00:00 UTC' {} +

# Payload: gzip'd cpio, odc format, owner root:wheel (0:80)
( cd "$T/root" && find . | LC_ALL=C sort | cpio -o --format odc --owner 0:80 --quiet | gzip -9n > "$T/pkg/Payload" )
( cd "$T/scripts" && find . | LC_ALL=C sort | cpio -o --format odc --owner 0:80 --quiet | gzip -9n > "$T/pkg/Scripts" )
"$MKBOM" -u 0 -g 80 "$T/root" "$T/pkg/Bom"
NFILES=$(find "$T/root" | wc -l)
KB=$(du -sk "$T/root" | cut -f1)
cat > "$T/pkg/PackageInfo" <<XML
<?xml version="1.0" encoding="utf-8"?>
<pkg-info format-version="2" identifier="$ID" version="$VER" install-location="/" auth="root">
    <payload numberOfFiles="$NFILES" installKBytes="$KB"/>
    <bom path="./Bom" onlyUpdateIfInstalled="false"/>
    <scripts>
        <preinstall file="./preinstall"/>
        <postinstall file="./postinstall"/>
    </scripts>
</pkg-info>
XML
mkdir -p "$T/flat"
# the flat product, as productbuild makes it: one xar holding Distribution and the folder component.pkg/ (Bom, Payload, PackageInfo, Scripts)
mv "$T/pkg" "$T/flat/component.pkg"
cat > "$T/flat/Distribution" <<XML
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
    <title>ScriptKitty</title>
    <options customize="never" require-scripts="false" hostArchitectures="arm64,x86_64"/>
    <allowed-os-versions><os-version min="11.0"/></allowed-os-versions>
    <domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>
    <welcome file="welcome.html" mime-type="text/html"/>
    <conclusion file="conclusion.html" mime-type="text/html"/>
    <pkg-ref id="$ID"/>
    <choices-outline>
        <line choice="default">
            <line choice="$ID"/>
        </line>
    </choices-outline>
    <choice id="default"/>
    <choice id="$ID" visible="false" title="ScriptKitty" description="The undo tool for your files">
        <pkg-ref id="$ID"/>
    </choice>
    <pkg-ref id="$ID" version="$VER" onConclusion="none" installKBytes="$KB">#component.pkg</pkg-ref>
</installer-gui-script>
XML
# The two pages Installer shows a person who double-clicked the .pkg. The install script's own words go to a log there,
# so the one step only the person can do (Full Disk Access) is said here, on the last page (real Mac, run 2, 21 Nov).
# Full Disk Access goes to ScriptKitty's own launcher, not to its Python (row x13)
FDABIN="/Library/Application Support/ScriptKitty/ScriptKitty"
mkdir -p "$T/flat/Resources/en.lproj"
PAGE='<html><head><meta charset="utf-8"><style>body{font:13px -apple-system,Helvetica,sans-serif;line-height:1.45}code{font:12px Menlo,monospace;background:#f2eefa;padding:1px 4px;border-radius:4px}h2{font-size:16px;margin:0 0 8px}</style></head><body>'
cat > "$T/flat/Resources/en.lproj/welcome.html" <<HTML
$PAGE<h2>ScriptKitty</h2>
<p>A way that never meets &ldquo;Not Opened&rdquo;: install from Terminal with one line, <code>curl -fsSL &lt;address&gt;/install-mac.sh | sudo bash</code>. macOS only questions a file that carries the &ldquo;downloaded from the internet&rdquo; mark, which a browser sets and Terminal&rsquo;s curl does not.</p>
<p>ScriptKitty keeps a diary of every change to the files in your home folder. It keeps a file before it is deleted or replaced, so that can be undone. For edits made inside a file it keeps a copy of each file, which takes almost no room until the file changes, and disk snapshots when your Mac allows them. If it cannot keep those edits on your Mac, the window says so.</p>
<p>It runs quietly in the background and puts a cat in the menu bar. It never stops an app or an agent from doing its work.</p>
<p>This is a test version. Put it on a Mac you can lose.</p>
<p>This installer is not signed yet, so macOS first said it was &ldquo;Not Opened&rdquo;. The way past is <i>System Settings &gt; Privacy &amp; Security &gt; Open Anyway</i>, and each new version will ask again until it is signed.</p>
</body></html>
HTML
cat > "$T/flat/Resources/en.lproj/conclusion.html" <<HTML
$PAGE<h2>ScriptKitty is on.</h2>
<p>It is keeping deleted and replaced files now. The cat is in the menu bar, top right. Click it to open the window. If this Mac lets it keep neither snapshots nor copies, so edits made inside files cannot be undone, the window says so.</p>
<p><b>One step only you can do: give ScriptKitty Full Disk Access.</b> Without it, macOS may keep ScriptKitty out of Documents, Desktop, Downloads and iCloud Drive.</p>
<ol><li>Read this first. When you press <b>Close</b>, System Settings opens at <i>Privacy &amp; Security &gt; Full Disk Access</i>. Press <b>+</b> there.</li>
<li>Press Command-Shift-G, paste this, press Return, then <b>Open</b>:<br><code>$FDABIN</code><br>It shows in the list as ScriptKitty.</li>
<li>Open Terminal and type <code>sudo sk restart</code></li></ol>
<p>To remove it later: <code>sudo sk uninstall</code> in Terminal. The diary and the kept old versions stay until you delete them.</p></body></html>
HTML
mkdir -p "$T/out"
( cd "$T/flat" && xar --compression none -c -f "$T/out/product.pkg" Distribution Resources component.pkg >/dev/null )
PKG="$OUT/ScriptKitty-$VER.pkg"
mv "$T/out/product.pkg" "$PKG"
[ -s "$PKG" ] || { echo "build: no .pkg was made" >&2; exit 1; }
echo "Made $PKG  ($(stat -c %s "$PKG") bytes, sha256 $(sha "$PKG"))"
