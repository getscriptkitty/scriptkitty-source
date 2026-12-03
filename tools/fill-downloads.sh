#!/usr/bin/env bash
# fill-downloads.sh: write the README's download table (each asset's name and SHA-256) from the built files.
#
#   tools/fill-downloads.sh [--dist DIR] [--readme FILE]      (defaults: dist/ and README.md)
#
# Run it after packaging/bundle.sh (install-mac.sh), packaging/win-installer/build.sh and the source archive
# (git archive --prefix=scriptkitty-VER/ -o dist/scriptkitty-VER.tar.gz HEAD), on the same files that go up as
# release assets, so the sums people check are the sums of what they download.
# It rewrites only the lines between the two "downloads:" markers in the README, and writes DIST/SHA256SUMS
# (the release's own asset, in sha256sum's format) with the same sums.
# Exit 0 = table written. Exit 2 = an asset is missing or matched twice, or the markers are not there exactly
# once; the README is then left as it was. It never uploads or publishes anything.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$HERE/dist"
README="$HERE/README.md"
while [ $# -gt 0 ]; do
  case "$1" in
    --dist) DIST="$2"; shift 2 ;;
    --readme) README="$2"; shift 2 ;;
    *) echo "usage: tools/fill-downloads.sh [--dist DIR] [--readme FILE]" >&2; exit 2 ;;
  esac
done

python3 -I - "$DIST" "$README" <<'PY'
import glob, hashlib, os, re, sys

dist, readme = sys.argv[1], sys.argv[2]
def die(msg):
    print("fill-downloads: " + msg, file=sys.stderr)
    sys.exit(2)

# (file pattern, what it is for). Each must match exactly one file in dist.
ASSETS = [
    ("scriptkitty-[0-9]*.tar.gz", "Linux: the source; unpack it and run sudo ./install.sh"),
    ("ScriptKitty-Setup-*.exe", "Windows: Setup, double-click it (unsigned)"),
    ("install-mac.sh",          "Mac: the one-line install, in Terminal"),
]

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

rows, sums = [], []
for pat, what in ASSETS:
    hits = sorted(glob.glob(os.path.join(dist, pat)))
    if len(hits) != 1:
        die("%s: %d file(s) match in %s, want exactly 1" % (pat, len(hits), dist))
    name = os.path.basename(hits[0])
    if "|" in name or "`" in name:
        die("%s: the file name holds | or `" % name)
    s = sha256(hits[0])
    rows.append("| `%s` | %s | `%s` |" % (name, what, s))
    sums.append("%s  %s\n" % (s, name))

START = re.compile(r"^<!-- downloads:start\b.*-->$")
END = re.compile(r"^<!-- downloads:end -->$")
try:
    lines = open(readme, encoding="utf-8").read().split("\n")
except OSError as e:
    die("cannot read %s: %s" % (readme, e))
starts = [i for i, l in enumerate(lines) if START.match(l)]
ends = [i for i, l in enumerate(lines) if END.match(l)]
if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
    die("%s: want one downloads:start marker and one downloads:end marker after it" % readme)

table = [
    "| File | For | SHA-256 |",
    "| --- | --- | --- |",
] + rows + [
    "",
    "To check a file before you run it, compare its sum with the one above:",
    "`sha256sum FILE` on Linux, `shasum -a 256 FILE` on a Mac, `Get-FileHash FILE` in Windows PowerShell.",
]
new = lines[:starts[0] + 1] + table + lines[ends[0]:]
tmp = readme + ".fill-downloads.tmp"
with open(tmp, "w", encoding="utf-8", newline="") as f:
    f.write("\n".join(new))
os.replace(tmp, readme)
with open(os.path.join(dist, "SHA256SUMS"), "w", encoding="ascii", newline="") as f:
    f.write("".join(sums))
print("fill-downloads: %d assets written to %s" % (len(rows), readme))
print("fill-downloads: %s written" % os.path.join(dist, "SHA256SUMS"))
PY
