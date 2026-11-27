#!/bin/bash
# Builds packaging/mac-launcher/ScriptKitty on a Mac (needs clang and codesign; GitHub's macos-15 runner, workflow
# mac-launcher.yml). Both processors in one file, Info.plist inside it (the name System Settings shows), ad-hoc signed
# with the hardened runtime. The result is committed and its SHA256 pinned in install-mac.sh (LAUNCHSHA), so the .pkg
# built on Linux carries exactly this file. Usage: packaging/mac-launcher/build.sh [OUT_FILE]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTF="${1:-$HERE/ScriptKitty}"
[ "$(uname -s)" = Darwin ] || { echo "build: this builds on a Mac only" >&2; exit 1; }
clang -Os -Wall -Wextra -Werror -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 -Wl,-dead_strip \
  -sectcreate __TEXT __info_plist "$HERE/Info.plist" -o "$OUTF" "$HERE/launcher.c"
codesign --force --sign - --options runtime --identifier com.scriptkitty.launcher "$OUTF"
codesign --verify --strict --verbose=2 "$OUTF"
echo "Made $OUTF ($(stat -f %z "$OUTF") bytes, sha256 $(shasum -a 256 "$OUTF" | cut -d' ' -f1))"
