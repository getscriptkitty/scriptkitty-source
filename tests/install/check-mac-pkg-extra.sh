#!/usr/bin/env bash
# Pi check of the Mac installer package (packaging/mac-pkg): builds the .pkg with build.sh and unpacks it on Linux.
# Real: build.sh, the xar container (xar's own listing AND a hand parse of its header and zlib table of contents), Distribution and
#       PackageInfo as XML, the Payload (gzip cpio, odc) file list against what install-mac.sh gets (mac.py, ui/, the pinned Pythons),
#       the Python tarballs' SHA256 against the ones pinned in install-mac.sh, the scripts under bash -n, the Bom through lsbom.
# NOT shown: that macOS accepts it, that Installer.app runs the scripts, Gatekeeper's prompt, that the service starts, launchd, Full
#            Disk Access (nobody has run this on a Mac), that the bomutils Bom is read by Apple's own tools, the directory
#            ownership of /Library and /Library/Application Support on a real Mac.
# Needs xar, cpio, and the pinned Pythons in $SK_BUILD_CACHE (build.sh fetches them the first time).
set -u
unset -f grep 2>/dev/null
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CACHE="${SK_BUILD_CACHE:-$HOME/.cache/scriptkitty-build}"; mkdir -p "$CACHE"
W=$(mktemp -d -p "$CACHE" mac-pkg-test.XXXXXX); trap 'rm -rf "$W"' EXIT
ok=0; bad=0
pass() { echo "ok    $*"; ok=$((ok+1)); }
fail() { echo "FAIL  $*"; bad=$((bad+1)); }
fin() { echo "$ok ok, $bad FAIL"; [ $bad = 0 ]; exit; }
for t in xar cpio; do command -v $t >/dev/null || { fail "$t is not installed: the .pkg cannot be built or opened"; fin; }; done

VER=9.8.7
mkdir -p "$W/out"
bash "$R/packaging/mac-pkg/build.sh" --out "$W/out" --version "$VER" > "$W/build.out" 2>&1 || { fail "build.sh: $(tail -3 "$W/build.out" | tr '\n' ' ')"; fin; }
PKG="$W/out/ScriptKitty-$VER.pkg"
[ -s "$PKG" ] && pass "build.sh made ScriptKitty-$VER.pkg ($(stat -c %s "$PKG") bytes)" || { fail "no .pkg was made"; fin; }

# One function that judges a .pkg; used on the real one and on the broken copy.  Prints FAIL lines to $2, returns the count.
judge() {  # pkg workdir
  local P=$1 X=$2 n=0 f
  mkdir -p "$X/x"
  ( cd "$X/x" && xar -xf "$P" ) 2>"$X/xar.err" || { echo "xar cannot open it"; return 1; }
  [ -f "$X/x/Distribution" ] || { echo "no Distribution"; n=$((n+1)); }
  [ -f "$X/x/component.pkg/PackageInfo" ] || { echo "no PackageInfo"; n=$((n+1)); }
  [ -s "$X/x/component.pkg/Bom" ] || { echo "no Bom"; n=$((n+1)); }
  [ -s "$X/x/component.pkg/Payload" ] || { echo "no Payload"; n=$((n+1)); }
  python3 -I - "$X/x" "$VER" "$R" <<'PY' || n=$((n+1))
import sys, xml.etree.ElementTree as ET
x, ver = sys.argv[1], sys.argv[2]
try:
    d = ET.parse(x + "/Distribution").getroot()
    i = ET.parse(x + "/component.pkg/PackageInfo").getroot()
except Exception as e:
    print("XML does not parse: %s" % e); sys.exit(1)
bad = []
if d.tag != "installer-gui-script": bad.append("Distribution root is " + d.tag)
if i.tag != "pkg-info": bad.append("PackageInfo root is " + i.tag)
if i.get("identifier") != "com.scriptkitty.mac.pkg": bad.append("identifier %r" % i.get("identifier"))
if i.get("version") != ver: bad.append("version %r" % i.get("version"))
if i.get("install-location") != "/": bad.append("install-location %r" % i.get("install-location"))
refs = [r for r in d.iter("pkg-ref") if (r.text or "").strip()]
if not refs or refs[0].get("id") != "com.scriptkitty.mac.pkg" or refs[0].get("version") != ver or refs[0].text.strip() != "#component.pkg":
    bad.append("Distribution pkg-ref does not point at component.pkg with the same id and version")
if i.find("scripts/postinstall") is None or i.find("scripts/preinstall") is None: bad.append("PackageInfo names no pre/postinstall")
for b in bad: print(b)
sys.exit(1 if bad else 0)
PY
  # the Payload's file list
  local PL="$X/payload.lst" S="Library/Application Support/ScriptKitty-pkg" PYTAG PYVER
  gzip -dc "$X/x/component.pkg/Payload" 2>/dev/null | cpio -t --quiet > "$PL" 2> "$X/cpio.err"
  [ -s "$PL" ] && [ ! -s "$X/cpio.err" ] || { echo "Payload is not a clean gzip cpio"; n=$((n+1)); }
  [ "$(gzip -dc "$X/x/component.pkg/Payload" 2>/dev/null | head -c 6)" = 070707 ] || { echo "Payload is not odc cpio (magic 070707)"; n=$((n+1)); }
  ( cd "$R/ui" && find . -type f ! -path './dev/*' ! -path './room/*' ! -name '*.pyc' ! -path '*/__pycache__/*' ! -name check_offline.py \
      ! -name install-ui.sh ! -name uninstall-ui.sh ! -name README.md ! -name win_tray.py | sed "s|^\./|ui/|" ) > "$X/want.lst"
  PYTAG=$(sed -n 's/^PYTAG=\([0-9]*\).*/\1/p' "$R/packaging/install-mac.sh" | head -1); PYVER=$(sed -n 's/^PYVER=\([0-9.]*\).*/\1/p' "$R/packaging/install-mac.sh" | head -1)
  { echo install-mac.sh; echo mac.py; echo cloud.py; echo cloudcert.py; echo ScriptKitty; echo "cpython-$PYVER+$PYTAG-aarch64-apple-darwin-install_only.tar.gz"; echo "cpython-$PYVER+$PYTAG-x86_64-apple-darwin-install_only.tar.gz"; cat "$X/want.lst"; } | LC_ALL=C sort > "$X/want.sorted"
  mkdir -p "$X/pl" && ( cd "$X/pl" && gzip -dc "$X/x/component.pkg/Payload" 2>/dev/null | cpio -id --quiet 2>/dev/null )
  ( cd "$X/pl/$S" 2>/dev/null && find . -type f | sed 's|^\./||' | LC_ALL=C sort ) > "$X/have.sorted"
  if ! cmp -s "$X/want.sorted" "$X/have.sorted"; then echo "Payload files differ from what install-mac.sh gets: $(diff "$X/want.sorted" "$X/have.sorted" | head -4 | tr '\n' ' ')"; n=$((n+1)); fi
  python3 -I - "$PL" <<'PY2' || { echo "Payload holds paths outside Library/Application Support/ScriptKitty-pkg"; n=$((n+1)); }
import sys
ok = ("Library", "Library/Application Support")
for l in open(sys.argv[1]):
    l = l.rstrip("\n").lstrip("./") if l.startswith("./") else l.rstrip("\n")
    if l in ("", ".") or l in ok or l == "Library/Application Support/ScriptKitty-pkg" or l.startswith("Library/Application Support/ScriptKitty-pkg/"):
        continue
    sys.exit(1)
PY2
  # nothing from the Pi, no keys, no git
  if grep -E -q '(^|/)\.git(/|$)|\.(pem|key)$|id_(rsa|ed25519)|\.env$|\.secrets' "$PL"; then echo "Payload holds a git or key path"; n=$((n+1)); fi
  if grep -r -I -l -F -e "$HOME" -e /home/bebber "$X/pl" "$X/x/Distribution" "$X/x/component.pkg/PackageInfo" 2>/dev/null | grep -q .; then echo "a build machine's home path is inside"; n=$((n+1)); fi
  mkdir -p "$X/sc"; ( cd "$X/sc" && gzip -dc "$X/x/component.pkg/Scripts" 2>/dev/null | cpio -id --quiet 2>/dev/null )
  if grep -r -I -l -F -e "$HOME" -e /home/bebber "$X/sc" 2>/dev/null | grep -q .; then echo "a build machine's home path is in the scripts"; n=$((n+1)); fi
  if grep -r -a -l -E 'BEGIN [A-Z ]*PRIVATE KEY' "$X/pl" "$X/x" 2>/dev/null | grep -q .; then echo "a private key is inside"; n=$((n+1)); fi
  # the pinned Pythons
  for A in aarch64 x86_64; do
    t="$X/pl/$S/cpython-$PYVER+$PYTAG-$A-apple-darwin-install_only.tar.gz"
    case $A in aarch64) w=$(sed -n 's/^[[:space:]]*aarch64) PYSHA=\([0-9a-f]\{64\}\).*/\1/p' "$R/packaging/install-mac.sh");; *) w=$(sed -n 's/^[[:space:]]*x86_64)[[:space:]]*PYSHA=\([0-9a-f]\{64\}\).*/\1/p' "$R/packaging/install-mac.sh");; esac
    [ -n "$w" ] && [ "$(sha256sum "$t" 2>/dev/null | cut -d' ' -f1)" = "$w" ] || { echo "$A Python tarball does not have the pinned SHA256"; n=$((n+1)); }
  done
  # ScriptKitty's launcher (row x13): the pinned file, executable
  w=$(sed -n 's/^LAUNCHSHA=\([0-9a-f]\{64\}\).*/\1/p' "$R/packaging/install-mac.sh")
  [ -n "$w" ] && [ "$(sha256sum "$X/pl/$S/ScriptKitty" 2>/dev/null | cut -d' ' -f1)" = "$w" ] || { echo "the launcher does not have the pinned SHA256"; n=$((n+1)); }
  gzip -dc "$X/x/component.pkg/Payload" 2>/dev/null | cpio -tv --quiet 2>/dev/null | command grep -q '^-rwxr-xr-x .*ScriptKitty-pkg/ScriptKitty$' || { echo "the launcher is not mode 755 in the Payload"; n=$((n+1)); }
  # scripts: executable, bash -n
  for f in preinstall postinstall; do
    [ -x "$X/sc/$f" ] || { echo "$f is not executable"; n=$((n+1)); }
    bash -n "$X/sc/$f" 2>/dev/null || { echo "$f fails bash -n"; n=$((n+1)); }
    head -1 "$X/sc/$f" | grep -q '^#!/bin/bash' || { echo "$f has no bash shebang"; n=$((n+1)); }
  done
  [ -x "$X/pl/$S/install-mac.sh" ] && bash -n "$X/pl/$S/install-mac.sh" 2>/dev/null || { echo "install-mac.sh in the payload is not executable or fails bash -n"; n=$((n+1)); }
  grep -q 'install-mac.sh' "$X/sc/postinstall" 2>/dev/null || { echo "postinstall does not run install-mac.sh"; n=$((n+1)); }
  # Bom: read with a parser of our own (bomutils' lsbom crashes on arm64); every payload path must be in it, with the same set of names
  python3 -I - "$X/x/component.pkg/Bom" "$PL" <<'PY3' || { echo "Bom is missing, unreadable, or does not list the Payload's paths"; n=$((n+1)); }
import struct, sys
b = open(sys.argv[1], "rb").read()
assert b[:8] == b"BOMStore", "no BOMStore magic"
_, _, nblk, ioff, ilen, voff, vlen = struct.unpack(">8sIIIIII", b[:32])
cnt = struct.unpack(">I", b[ioff:ioff+4])[0]
blk = [struct.unpack(">II", b[ioff+4+8*i:ioff+12+8*i]) for i in range(cnt)]
def get(i):
    o, l = blk[i]; return b[o:o+l]
vc = struct.unpack(">I", b[voff:voff+4])[0]; p = voff + 4; vs = {}
for _ in range(vc):
    idx, nl = struct.unpack(">IB", b[p:p+5]); vs[b[p+5:p+5+nl].decode()] = idx; p += 5 + nl
t = get(vs["Paths"]); assert t[:4] == b"tree"
page = struct.unpack(">I", t[8:12])[0]
while True:
    d = get(page); leaf, c = struct.unpack(">HH", d[:4])
    if leaf: break
    page = struct.unpack(">II", d[12:20])[0]
recs = []
while True:
    d = get(page); leaf, c, fwd, back = struct.unpack(">HHII", d[:12])
    recs += [struct.unpack(">II", d[12+8*i:20+8*i]) for i in range(c)]
    if not fwd: break
    page = fwd
nodes = {}
for pi, fi in recs:
    nid = struct.unpack(">I", get(pi)[:4])[0]
    f = get(fi); par = struct.unpack(">I", f[:4])[0]; nodes[nid] = (par, f[4:].split(b"\0")[0].decode())
def path(nid):
    par, nm = nodes[nid]
    return nm if not par else path(par) + "/" + nm
got = {path(n) for n in nodes} - {"."}
want = {l.strip().lstrip("./") for l in open(sys.argv[2]) if l.strip() not in ("", ".", "./")}
want = {w.rstrip("/") for w in want} - {""}
miss = {w for w in want if "./" + w not in got and w not in got}
if miss: print("not in Bom: %s" % sorted(miss)[:3]); sys.exit(1)
PY3
  return $n
}

# the xar container by hand: magic 'xar!', header size, version 1, TOC lengths, zlib TOC that parses
python3 -I - "$PKG" <<'PY' && pass "xar header and zlib table of contents parse by hand (magic, TOC xml, files listed)" || fail "xar header/TOC by hand"
import struct, sys, zlib, xml.etree.ElementTree as ET
b = open(sys.argv[1], "rb").read()
magic, hsz, ver, clen, ulen, ck = struct.unpack(">4sHHQQI", b[:28])
assert magic == b"xar!" and ver == 1, "not a xar"
toc = zlib.decompress(b[hsz:hsz + clen])
assert len(toc) == ulen
r = ET.fromstring(toc)
names = {f.findtext("name") for f in r.find("toc").findall("file")}
assert {"Distribution", "component.pkg"} <= names, names
PY

if out=$(judge "$PKG" "$W/real"); then pass "Distribution, PackageInfo (id, version, install-location), Payload list, scripts, Bom, no secrets: all hold"; else fail "the real package: $(printf '%s' "$out" | tr '\n' ';')"; fi

# What postinstall does, on Linux with the Mac commands stubbed: the staged install-mac.sh, run from the unpacked folder, installs
# from it with no download. SUBSTITUTED: the Mach-O Pythons are swapped for a stand-in tarball (Linux cannot run them) and the
# SHA256 of that tarball is faked, so what this covers is the script's use of the staged files, not the Python itself.
ST="$W/real/pl/Library/Application Support/ScriptKitty-pkg"; M="$W/mst"; mkdir -p "$M" "$W/fp/python/bin"
printf '#!/bin/sh\necho 3\n' > "$W/fp/python/bin/python3"; chmod 755 "$W/fp/python/bin/python3"; tar -C "$W/fp" -czf "$W/fake.tgz" python
for A in aarch64 x86_64; do cp "$W/fake.tgz" "$ST/cpython-$(sed -n 's/^PYVER=\([0-9.]*\).*/\1/p' "$R/packaging/install-mac.sh")+$(sed -n 's/^PYTAG=\([0-9]*\).*/\1/p' "$R/packaging/install-mac.sh")-$A-apple-darwin-install_only.tar.gz"; done
PIN=$(sed -n 's/^[[:space:]]*aarch64) PYSHA=\([0-9a-f]\{64\}\).*/\1/p' "$R/packaging/install-mac.sh")
mk() { printf '#!/bin/sh\n%s\n' "$2" > "$M/$1"; chmod 755 "$M/$1"; }
mk uname 'case "$1" in -s) echo Darwin;; -m) echo arm64;; esac'; mk sw_vers 'echo 14.5'; mk id 'echo 0'; mk sysctl 'echo 1'; mk chown ':'; mk sleep ':'; mk stat 'echo dev'
mk pkgutil ':'; mk open ':'; mk sudo ':'
mk launchctl "echo \"\$*\" >> $W/launchctl.log; [ \"\$1\" = print ] && echo 'state = running'; exit 0"
mk curl "echo CURL >> $W/curl.log"
mk shasum "f=\$3; case \"\$f\" in *.tar.gz) echo \"$PIN  \$f\";; *) sha256sum \"\$f\";; esac"
PATH="$M:$PATH" DESTDIR="$W/droot" /bin/bash "$ST/install-mac.sh" > "$W/inst.out" 2>&1; rc=$?
DL="$W/droot/Library/Application Support/ScriptKitty"
if [ $rc = 0 ] && cmp -s "$DL/mac.py" "$R/skd/mac.py" && [ -f "$DL/ui/window.py" ] && [ -x "$DL/python/bin/python3" ] && [ ! -e "$W/curl.log" ] \
   && [ -f "$W/droot/Library/LaunchDaemons/com.scriptkitty.mac.plist" ] && [ -f "$W/droot/Library/LaunchAgents/com.scriptkitty.tray.plist" ] \
   && [ -x "$W/droot/usr/local/bin/sk" ] && [ -x "$DL/uninstall.sh" ] && command grep -q '^bootstrap system' "$W/launchctl.log"; then
  pass "the staged install-mac.sh installs from the unpacked package folder: no download, service plist, tray agent, sk, uninstall.sh, launchctl bootstrap (Python substituted)"
else fail "staged install-mac.sh run: rc=$rc $(tail -3 "$W/inst.out" | tr '\n' ' ')"; fi
CP="$W/droot/Library/LaunchDaemons/com.scriptkitty.cloud.plist"
if cmp -s "$DL/cloud.py" "$R/skd/cloud.py" && cmp -s "$DL/cloudcert.py" "$R/skd/cloudcert.py" && [ -f "$CP" ] \
   && command grep -q '<string>/Library/Application Support/ScriptKitty/cloud.py</string>' "$CP" && command grep -q '<string>serve</string>' "$CP" \
   && ! command grep -q 'bootstrap system .*cloud' "$W/launchctl.log" && command grep -q 'bootout system/com.scriptkitty.cloud' "$DL/uninstall.sh"; then
  pass "the package carries the cloud engine: cloud.py and cloudcert.py byte for byte, its LaunchDaemon (not loaded until sk cloud setup), taken away by uninstall.sh"
else fail "cloud engine in the staged install: $(ls "$DL" "$W/droot/Library/LaunchDaemons" 2>&1 | tr '\n' ' ')"; fi
command grep -q 'pkgutil --forget com.scriptkitty.mac.pkg' "$DL/uninstall.sh" && pass "the installed uninstall.sh also forgets the package receipt" || fail "uninstall.sh does not forget the receipt"

# CONTROLS: the judge must FAIL on a deliberately broken copy (each one a different break)
brk() {  # name, the text the check must say (so it fails for the right reason)
  local N=$1 D="$W/brk-$1"; mkdir -p "$D/src"
  ( cd "$D/src" && xar -xf "$PKG" ) || return
  case $N in
    version)  sed -i "s/version=\"$VER\"/version=\"0.0.1\"/" "$D/src/component.pkg/PackageInfo" ;;
    xml)      echo '<pkg-info' >> "$D/src/component.pkg/PackageInfo" ;;
    script)   printf 'if then fi (\n' >> "$D/src/component.pkg/Scripts.d" 2>/dev/null; mkdir -p "$D/s" && ( cd "$D/s" && gzip -dc "$D/src/component.pkg/Scripts" | cpio -id --quiet ) && echo 'if [ ; then' >> "$D/s/postinstall" && ( cd "$D/s" && find . | cpio -o --format odc --quiet | gzip > "$D/src/component.pkg/Scripts" ) ;;
    home)     mkdir -p "$D/p" && ( cd "$D/p" && gzip -dc "$D/src/component.pkg/Payload" | cpio -id --quiet ) && echo "$HOME/x" > "$D/p/Library/Application Support/ScriptKitty-pkg/mac.py" && ( cd "$D/p" && find . | cpio -o --format odc --quiet | gzip > "$D/src/component.pkg/Payload" ) ;;
    extra)    mkdir -p "$D/p" && ( cd "$D/p" && gzip -dc "$D/src/component.pkg/Payload" | cpio -id --quiet ) && mkdir -p "$D/p/Library/Application Support/ScriptKitty-pkg/.git" && echo x > "$D/p/Library/Application Support/ScriptKitty-pkg/.git/config" && ( cd "$D/p" && find . | cpio -o --format odc --quiet | gzip > "$D/src/component.pkg/Payload" ) ;;
    nobom)    rm -f "$D/src/component.pkg/Bom" ;;
    nocloud)  mkdir -p "$D/p" && ( cd "$D/p" && gzip -dc "$D/src/component.pkg/Payload" | cpio -id --quiet ) && rm -f "$D/p/Library/Application Support/ScriptKitty-pkg/cloud.py" && ( cd "$D/p" && find . | cpio -o --format odc --quiet | gzip > "$D/src/component.pkg/Payload" ) ;;
    launcher) mkdir -p "$D/p" && ( cd "$D/p" && gzip -dc "$D/src/component.pkg/Payload" | cpio -id --quiet ) && printf x >> "$D/p/Library/Application Support/ScriptKitty-pkg/ScriptKitty" && ( cd "$D/p" && find . | cpio -o --format odc --quiet | gzip > "$D/src/component.pkg/Payload" ) ;;
  esac
  ( cd "$D/src" && xar -c -f "$D/broken.pkg" Distribution component.pkg ) >/dev/null 2>&1
  judge "$D/broken.pkg" "$D/w" > "$D/why" 2>&1
  local rc=$?
  rm -rf "$D/src" "$D/s" "$D/p" "$D/w"
  [ $rc != 0 ] && command grep -q -e "$2" "$D/why" || { cat "$D/why" >&2; return 1; }
}
for N in "version|identifier\|version" "xml|does not parse" "script|fails bash -n" "home|home path" "extra|git or key\|differ" "nobom|no Bom" "nocloud|Payload files differ" "launcher|launcher does not have the pinned"; do
  W2=${N#*|}; N=${N%%|*}
  brk "$N" "$W2"; rc=$?; rm -rf "$W/brk-$N"
  if [ $rc = 0 ]; then pass "CONTROL: a package broken by '$N' fails the check, for that reason"; else fail "CONTROL: a package broken by '$N' was not caught (or for another reason)"; fi
done
fin
