#!/usr/bin/env bash
# Builds dist/ScriptKitty-Setup-<version>.exe, the Windows Setup program (NSIS, unsigned: a signing certificate is a purchase).
# Usage: packaging/win-installer/build.sh [--out DIR] [--version X.Y.Z]     (default DIR: dist/; version: 0.2.<commit count>)
# Needs: makensis (apt-get install nsis), python3, curl (only the first time). The pinned embeddable Python zip is read from
# install-win.ps1 (version and SHA256: one place), downloaded once into a cache OUTSIDE git ($SK_BUILD_CACHE, default
# ~/.cache/scriptkitty-build) and checked against that SHA256 on every build. Offline build: put the zip in the cache first.
# The zip and the .exe are never committed (dist/ and the cache are not in git).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="$HERE/dist"
VER="${SK_VERSION:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --version) VER="$2"; shift 2 ;;
    *) echo "usage: packaging/win-installer/build.sh [--out DIR] [--version X.Y.Z]" >&2; exit 2 ;;
  esac
done
command -v makensis >/dev/null || { echo "build: makensis is not installed (sudo apt-get install -y nsis)" >&2; exit 1; }
if [ -z "$VER" ]; then
  n=$(git -C "$HERE" rev-list --count HEAD 2>/dev/null || echo 0)
  VER="0.2.$n"
fi
case "$VER" in [0-9]*.[0-9]*.[0-9]*) ;; *) echo "build: version '$VER' is not X.Y.Z" >&2; exit 1 ;; esac
case "$VER" in *[!0-9.]*) echo "build: version '$VER' is not X.Y.Z" >&2; exit 1 ;; esac

PS1="$HERE/packaging/install-win.ps1"
PYVER=$(sed -n "s/^[[:space:]]*\$PYVER = '\([0-9.]*\)'.*/\1/p" "$PS1" | head -1)
PYSHA=$(sed -n "s/^[[:space:]]*\$PYSHA = '\([0-9A-Fa-f]\{64\}\)'.*/\1/p" "$PS1" | head -1 | tr 'A-F' 'a-f')
[ -n "$PYVER" ] && [ -n "$PYSHA" ] || { echo "build: could not read PYVER and PYSHA from install-win.ps1" >&2; exit 1; }
PYZIP="python-$PYVER-embed-amd64.zip"

CACHE="${SK_BUILD_CACHE:-$HOME/.cache/scriptkitty-build}"
mkdir -p "$CACHE"
sha() { sha256sum "$1" | cut -d' ' -f1; }
if [ ! -f "$CACHE/$PYZIP" ]; then
  echo "build: fetching $PYZIP from python.org into $CACHE (once)"
  curl -fsSL -o "$CACHE/$PYZIP.part" "https://www.python.org/ftp/python/$PYVER/$PYZIP" \
    || { rm -f "$CACHE/$PYZIP.part"; echo "build: download failed; put $PYZIP in $CACHE and run again" >&2; exit 1; }
  mv "$CACHE/$PYZIP.part" "$CACHE/$PYZIP"
fi
if [ "$(sha "$CACHE/$PYZIP")" != "$PYSHA" ]; then
  echo "build: $CACHE/$PYZIP does not match the SHA256 pinned in install-win.ps1; remove it and run again" >&2
  exit 1
fi

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/payload" "$OUT"
# the same install-win.ps1 the one-line install serves (with win.py and ui\ filled in), plus the pinned Python
bash "$HERE/packaging/bundle.sh" --out "$T/bundle" >/dev/null
cp "$T/bundle/install-win.ps1" "$T/payload/install-win.ps1"
cp "$CACHE/$PYZIP" "$T/payload/$PYZIP"

# the cat as an icon, drawn here (ui/win_tray.py: pixel-art SVG -> PNG -> .ico holding a 16 and a 32 pixel picture)
python3 -I - "$HERE/ui" "$T/scriptkitty.ico" <<'PYEOF'
import importlib.util, os, sys
ui, out = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("win_tray", os.path.join(ui, "win_tray.py"))
m = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(m)
data = m.build_ico("watching", "light", os.path.join(ui, "web", "looks", "cat"))
open(out, "wb").write(data)
PYEOF

# the Welcome and Finish pages' picture (NSIS's default is a blue computer): 164 x 314, the same cat as the icon (the same
# drawings, ui/win_tray.py's rasteriser, so nothing to install and nothing fetched: no PIL), in the room's night colours,
# scaled 4x with no smoothing, as an uncompressed 24-bit .bmp (what NSIS wants)
python3 -I - "$HERE/ui" "$T/welcome.bmp" <<'PYEOF'
import importlib.util, os, struct, sys
ui, out = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("win_tray", os.path.join(ui, "win_tray.py"))
m = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(m)
with open(os.path.join(ui, "web", "looks", "cat", "cat-watching-32-dark.svg"), encoding="utf-8") as f:
    w, h, paths = m.parse_svg(f.read())
cat = m.rasterise(w, h, paths)
W, H, K = 164, 314, 4
TOP, BOT, STAR = (0x0B, 0x06, 0x14), (0x2A, 0x18, 0x38), (0xC9, 0xA2, 0xFF)      # the room's night, a violet floor, the cat's lilac
img = []
for y in range(H):
    t = 0.7 * y / (H - 1)
    img.append([tuple(int(a + (b - a) * t) for a, b in zip(TOP, BOT))] * W)
seed = 20261114
for _ in range(16):                                           # a few stars, the same every build
    seed = (seed * 1103515245 + 12345) % 2147483648
    x = seed % (W - 4)
    seed = (seed * 1103515245 + 12345) % 2147483648
    y = 8 + seed % 130
    for dy in range(2 if seed % 3 == 0 else 1):
        for dx in range(2 if seed % 3 == 0 else 1):
            img[y + dy][x + dx] = STAR
x0, y0 = (W - w * K) // 2, 150
for j in range(h):
    for i in range(w):
        r, g, b, a = cat[j][i]
        if a:
            for dy in range(K):
                for dx in range(K):
                    img[y0 + j * K + dy][x0 + i * K + dx] = (r, g, b)
rows = b"".join(b"".join(bytes((b, g, r)) for r, g, b in row) + b"\0" * (-W * 3 % 4) for row in reversed(img))
head = b"BM" + struct.pack("<IHHI", 54 + len(rows), 0, 0, 54) + struct.pack("<IiiHHIIiiII", 40, W, H, 1, 24, 0, len(rows), 2835, 2835, 0, 0)
open(out, "wb").write(head + rows)
PYEOF

EXE="$OUT/ScriptKitty-Setup-$VER.exe"
rm -f "$EXE"
# makensis's own report (pages, sections, the uninstaller's size) goes to $SK_BUILD_LOG when set; tests/install/check-exe-extra.sh reads it
makensis -V3 -INPUTCHARSET UTF8 -DVERSION="$VER" -DOUTFILE="$EXE" -DPAYLOAD="$T/payload" -DPYZIP="$PYZIP" -DICON="$T/scriptkitty.ico" -DWELCOME_BMP="$T/welcome.bmp" \
  "$HERE/packaging/win-installer/ScriptKitty.nsi" > "$T/makensis.log" 2>&1 || { cat "$T/makensis.log" >&2; echo "build: makensis failed" >&2; exit 1; }
grep -E '^(warning|Warning|error|Error)' "$T/makensis.log" >&2 || true
[ -z "${SK_BUILD_LOG:-}" ] || cp "$T/makensis.log" "$SK_BUILD_LOG"
[ -s "$EXE" ] || { echo "build: no .exe was made" >&2; exit 1; }
echo "Made $EXE  ($(stat -c %s "$EXE") bytes, sha256 $(sha "$EXE"))"
