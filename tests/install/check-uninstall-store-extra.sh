#!/usr/bin/env bash
# check-uninstall-store-extra: the Linux uninstall's store step (real PC of 3 Dec, finding 5: `sudo ./install.sh
# --uninstall` left a 58 GB /.scriptkitty, said only "NOT deleted", did not say how big, did not offer to delete it, and
# every live file over 4 KB kept a second name in it).
#   tests/install/check-uninstall-store-extra.sh [TREE]   TREE: a checkout to check (default: this repo)
# How: a made-up disk in a fresh scratch folder (SK_SCRATCH_DIR / SK_SCRATCH / TMPDIR): a "home" with live files, and
# a store .scriptkitty holding hard links to them (the kept copies of files still there), objects with two names in the
# store, the diary, this computer's mark, a link out to a live file and a link out to a live folder.  install.sh's
# uninstall is run for real on a copy whose absolute paths are moved under the scratch folder (as in
# check-uninstall-leaves-nothing-extra.sh); `id` says root, systemctl and umount do nothing.
# SUBSTITUTED (so NOT covered here): root (the copy passes --owner-uid <this user> so a store this user made counts as
# root's), a real cover mount, a real swap file (rows 9-10 make unlink answer EPERM for the inode /proc/swaps would
# list, in the helper's own process), a disk mounted inside the store, a real systemd.  The VM proof covers those.
# Runs as an ordinary user only; it refuses to run as root.  Every deletion it causes is inside its mktemp folder.
# Control: on 210eb68 (main before the fix) rows 1-3 and 5-17 FAIL (0 and 4 pass there: the scratch probe, and words
# main already had right): tests/install/uninstall-store-control-20261203.txt.
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
[ "$(id -u)" -ne 0 ] || { echo "FAIL refuses to run as root"; exit 1; }
BASE=${SK_SCRATCH_DIR:-${SK_SCRATCH:-${TMPDIR:-/tmp}}}
[ -d "$BASE" ] || BASE=${TMPDIR:-/tmp}
W=$(mktemp -d "$BASE/sk-unstore.XXXXXX") || { echo "FAIL no scratch folder under $BASE"; exit 1; }
case "$W" in /|"$HOME"|"$HOME"/) echo "FAIL scratch folder is $W"; exit 1 ;; esac
trap 'chmod -R u+w "$W" 2>/dev/null; rm -rf "$W"' EXIT
ok=0; bad=0
row() { if [ "$2" = yes ]; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
yn() { if eval "$1"; then echo yes; else echo no; fi; }
H="$T/skd/uninstall_store.py"
MID=0123456789abcdef0123456789abcdef
MARK=$(python3 -c "import hashlib,sys;print(hashlib.sha256(b'scriptkitty store owner\n'+sys.argv[1].encode()).hexdigest()[:32])" $MID)

# Row 0, before anything is deleted: the scratch folder must hold real links (on a FUSE disk such as sshfs a link can
# show as the folder it points to, and then this check would delete its own made-up live files through it: lanes box,
# 3 Dec).  Anything else and the check stops here.
FST=$(stat -f -c %T "$W")
if [ "${FST#fuse}" != "$FST" ]; then
  echo "FAIL 0 the scratch folder $W is on $FST, where a link can show as a folder: run with TMPDIR on a local disk or tmpfs"
  exit 1
fi
mkdir -p "$W/probe/d"; : > "$W/probe/f"; ln "$W/probe/f" "$W/probe/f2" 2>/dev/null; ln -s d "$W/probe/l" 2>/dev/null
if [ ! -L "$W/probe/l" ] || [ -d "$W/probe/l" -a ! -L "$W/probe/l" ] || [ "$(stat -c %h "$W/probe/f")" != 2 ]; then
  echo "FAIL 0 the scratch folder $W ($FST) does not hold real hard links and links: run with TMPDIR on a local disk or tmpfs"
  exit 1
fi
row "0 the scratch folder holds real hard links and links ($FST)" yes
rm -rf "$W/probe"

# make a fresh made-up disk at $1: live files, a store with copies, the diary and the mark
mkdisk() {
  local D=$1 S=$1/.scriptkitty
  mkdir -p "$D/home/docs" "$D/home/keep" "$S/cur/ab" "$S/obj/cd" "$S/shd/00" "$S/packs"
  head -c 3000000 /dev/urandom > "$D/home/docs/live1.bin"            # live, kept copy = second name (3 MB)
  head -c 1500000 /dev/urandom > "$D/home/docs/live2.bin"            # live, kept copy = second name
  printf 'small live\n' > "$D/home/keep/target.txt"                  # a link in the store points here
  head -c 1000000 /dev/urandom > "$D/home/swapfile"                  # stands for the swap file in use
  ln "$D/home/docs/live1.bin" "$S/cur/ab/live1"
  ln "$D/home/docs/live2.bin" "$S/cur/ab/live2"
  ln "$D/home/swapfile" "$S/cur/ab/swap"
  head -c 4000000 /dev/urandom > "$S/obj/cd/old"                     # an old copy: only the store has it (4 MB)
  ln "$S/obj/cd/old" "$S/shd/00/old-again"                           # and a second name of it, in the store
  head -c 200000 /dev/urandom > "$S/packs/1.pack"
  printf '{"op":"change"}\n' > "$S/journal.jsonl"
  echo "$MARK" > "$S/owner"
  ln -s ../../../home/keep/target.txt "$S/cur/ab/lnk"
  ln -s "$D/home/docs" "$S/cur/dirlink"
}
# the sums of the live files, their link counts
livesum() { (cd "$1/home" && find . -type f -print0 | sort -z | xargs -0 sha256sum); }
links() { stat -c '%h' "$1/home/docs/live1.bin" "$1/home/docs/live2.bin" | tr '\n' ' '; }
# what the store holds, each file once (blocks of each inode once, folders too), and what deleting it frees
expect() {
  python3 - "$1/.scriptkitty" <<'EOF'
import os, sys
sp = sys.argv[1]; ino = {}; dirs = os.lstat(sp).st_blocks * 512
for r, ds, fs in os.walk(sp):
    for d in ds:
        st = os.lstat(os.path.join(r, d))
        if not os.path.islink(os.path.join(r, d)): dirs += st.st_blocks * 512
    for f in fs + [d for d in ds if os.path.islink(os.path.join(r, d))]:
        st = os.lstat(os.path.join(r, f)); v = ino.setdefault(st.st_ino, [st.st_blocks * 512, st.st_nlink, 0]); v[2] += 1
def w(b):
    return "%d KB" % ((b + 1023) // 1024) if b < 1 << 20 else "%.1f MB" % (b / 1048576.0) if b < 1 << 30 else "%.1f GB" % (b / 1073741824.0)
once = dirs + sum(v[0] for v in ino.values()); twice = dirs + sum(v[0] * v[2] for v in ino.values())
frees = dirs + sum(v[0] for v in ino.values() if v[2] >= v[1])
print(w(once), w(twice), w(frees), sep="|")
EOF
}
# install.sh on a copy whose /etc, /usr/local, /run, /var/lib, /proc/mounts are under $W/root
mkroot() {
  local R=$W/root
  rm -rf "$R"; mkdir -p "$R/bin" "$R/src/skd" "$R/src/packaging" "$R/etc/systemd/system" "$R/usr/local/lib/scriptkitty" \
           "$R/usr/local/bin" "$R/usr/local/sbin" "$R/var/lib/scriptkitty"
  sed -e "s#/usr/local/#$R/usr/local/#g" -e "s#/etc/#$R/etc/#g" -e "s#/run/#$R/run/#g" -e "s#/var/lib/#$R/var/lib/#g" \
      -e "s#/proc/mounts#$R/mounts#g" -e "s#/proc/swaps#$R/swaps#g" \
      -e "s#uninstall_store.py\" --mode#uninstall_store.py\" --owner-uid $(id -u) --mode#" "$T/install.sh" > "$R/src/install.sh"
  [ -f "$H" ] && cp "$H" "$R/src/skd/"
  cp "$T/packaging/config.toml" "$R/src/packaging/config.toml"
  printf '#!/bin/sh\necho 0\n' > "$R/bin/id"
  printf '#!/bin/sh\n[ "$1" = is-active ] && exit 3\nexit 0\n' > "$R/bin/systemctl"
  printf '#!/bin/sh\nexit 0\n' > "$R/bin/umount"
  chmod +x "$R/bin/"*
  echo "$MID" > "$R/etc/machine-id"
  echo "note" > "$R/var/lib/scriptkitty/lease-break-time.json"
  printf '/dev/sda1 %s ext4 rw 0 0\n' "$W/disk" > "$R/mounts"
  printf 'Filename\tType\tSize\tUsed\tPriority\n' > "$R/swaps"
}
uninstall() { PATH="$W/root/bin:$PATH" bash "$W/root/src/install.sh" --uninstall "$@" 2>&1; }
show() { printf '%s\n' "$1" | sed "s#$W#<tmp>#g; s/^/    | /"; }

# ---- 1-3: no terminal keeps, and says where and how much, each file once
rm -rf "$W/disk"; mkdisk "$W/disk"; mkroot
IFS='|' read -r ONCE TWICE FREES <<<"$(expect "$W/disk")"
B0=$(livesum "$W/disk"); S0=$(cd "$W/disk/.scriptkitty" && find . | sort | md5sum)
out=$(uninstall </dev/null); rc=$?; show "$out"
row "1 says where the store is and what it holds, each file counted once ($ONCE, not $TWICE)" \
  "$(yn '[ "$ONCE" != "$TWICE" ] && printf "%s" "$out" | grep -qF "$W/disk/.scriptkitty  holds $ONCE in"')"
row "2 says what deleting would free ($FREES: the second names of live files take no room)" \
  "$(yn 'printf "%s" "$out" | grep -qF "would free about $FREES."')"
row "3 with no terminal: rc 0, kept, says so and how to delete; store and live files untouched" \
  "$(yn '[ $rc -eq 0 ] && printf "%s" "$out" | grep -q "^Kept, because there is no one at a terminal to ask.$" \
        && printf "%s" "$out" | grep -qF "To delete them too:  sudo rm -rf $W/disk/.scriptkitty" \
        && [ "$(cd "$W/disk/.scriptkitty" && find . | sort | md5sum)" = "$S0" ] && [ "$(livesum "$W/disk")" = "$B0" ]')"
row "4 the words say old copies and diary, never watch" \
  "$(yn 'printf "%s" "$out" | grep -q "old copies" && printf "%s" "$out" | grep -q "diary" && ! printf "%s" "$out" | grep -qi "watch"')"

# ---- 5: --keep-kept keeps without asking, even at a terminal
out=$(script -qec "PATH=$W/root/bin:\$PATH bash $W/root/src/install.sh --uninstall --keep-kept" /dev/null </dev/null 2>&1); rc=$?
show "$out"
row "5 --keep-kept: never asks, keeps, rc 0" \
  "$(yn '[ $rc -eq 0 ] && printf "%s" "$out" | grep -q "Kept, as asked." && ! printf "%s" "$out" | grep -q "\[y/N\]" && [ -d "$W/disk/.scriptkitty/obj" ]')"

# ---- 6: at a terminal it asks once, and an empty answer keeps (default no)
out=$(printf '\n' | script -qec "PATH=$W/root/bin:\$PATH bash $W/root/src/install.sh --uninstall" /dev/null 2>&1 | tr -d '\r'); rc=${PIPESTATUS[0]}
show "$out"
row "6 at a terminal: asks once [y/N], after the size; Enter keeps" \
  "$(yn '[ $rc -eq 0 ] && [ "$(printf "%s" "$out" | grep -c "Delete the old copies and the diary too? This cannot be undone. \[y/N\]")" -eq 1 ] \
        && [ "$(printf "%s" "$out" | grep -n "holds" | head -1 | cut -d: -f1)" -lt "$(printf "%s" "$out" | grep -n "y/N" | cut -d: -f1)" ] \
        && printf "%s" "$out" | grep -q "Kept\.$" && [ -d "$W/disk/.scriptkitty/obj" ] && [ "$(livesum "$W/disk")" = "$B0" ]')"

# ---- 7-8: --delete-kept deletes the store and nothing else; live files keep their bytes and drop to one name
L0=$(links "$W/disk")
OUTSIDE0=$(cd "$W" && find disk/home root/var/lib -print0 | sort -z | xargs -0 stat -c '%n %s %i' | md5sum)
out=$(uninstall --delete-kept </dev/null); rc=$?; show "$out"
row "7 --delete-kept: rc 0, the store is gone, says it and how much was freed ($FREES)" \
  "$(yn '[ $rc -eq 0 ] && [ ! -e "$W/disk/.scriptkitty" ] && ! [ -L "$W/disk/.scriptkitty" ] \
        && printf "%s" "$out" | grep -qF "Deleted $W/disk/.scriptkitty." && printf "%s" "$out" | grep -qF "Freed $FREES."')"
row "8 nothing outside the store went: live files same bytes (sha256), link targets kept, notes kept; links 2 -> 1 (was: $L0)" \
  "$(yn '[ "$(livesum "$W/disk")" = "$B0" ] && [ "$L0" = "2 2 " ] && [ "$(links "$W/disk")" = "1 1 " ] \
        && [ "$(cat "$W/disk/home/keep/target.txt")" = "small live" ] && [ -f "$W/root/var/lib/scriptkitty/lease-break-time.json" ] \
        && [ "$(cd "$W" && find disk/home root/var/lib -print0 | sort -z | xargs -0 stat -c "%n %s %i" | md5sum)" = "$OUTSIDE0" ]')"

# ---- 9-10: a name the system will not let go of because it is the swap file in use is named, not hidden
rm -rf "$W/disk"; mkdisk "$W/disk"; B0=$(livesum "$W/disk")
printf 'Filename\tType\tSize\tUsed\tPriority\n%s\tfile\t976\t0\t-2\n' "$W/disk/home/swapfile" > "$W/root/swaps"
out=$(python3 -I -B - "$H" "$W" <<'EOF' 2>&1
import errno, importlib.util, os, sys
h, w = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("us", h); us = importlib.util.module_from_spec(spec); spec.loader.exec_module(us)
swap = os.stat(w + "/disk/home/swapfile").st_ino
real = os.unlink
def unlink(name, *a, dir_fd=None, **k):       # what Linux answers for the active swap file's inode
    if os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_ino == swap:
        raise OSError(errno.EPERM, "Operation not permitted")
    return real(name, *a, dir_fd=dir_fd, **k)
os.unlink = unlink
sys.stdin = open(os.devnull)
rc = us.main(["--mode", "delete", "--mounts", w + "/root/mounts", "--swaps", w + "/root/swaps", "--machine-id",
              w + "/root/etc/machine-id", "--notes", w + "/root/var/lib/scriptkitty", "--owner-uid", str(os.getuid())])
print("rc=%d" % rc)
EOF
); show "$out"
row "9 a swap-file name that will not go: named with why, rc 3, the store not called deleted" \
  "$(yn 'printf "%s" "$out" | grep -qF "  $W/disk/.scriptkitty/cur/ab/swap: your swap file; delete this folder again after a restart" \
        && printf "%s" "$out" | grep -q "^rc=3$" && ! printf "%s" "$out" | grep -qF "Deleted $W/disk/.scriptkitty." \
        && printf "%s" "$out" | grep -q "^Not deleted, 1 name:$"')"
row "10 told before the question too; everything else in the store went; the swap file and live files untouched" \
  "$(yn 'printf "%s" "$out" | grep -qF "One name in it is your swap file ($W/disk/home/swapfile)" \
        && [ "$(cd "$W/disk/.scriptkitty" && find . -type f)" = "./cur/ab/swap" ] && [ "$(livesum "$W/disk")" = "$B0" ]')"
printf 'Filename\tType\tSize\tUsed\tPriority\n' > "$W/root/swaps"

# ---- 11: a link at the store's path is refused: nothing read or deleted through it
rm -rf "$W/disk"; mkdir -p "$W/disk"; mkdisk "$W/victim"
rm -rf "$W/victim/.scriptkitty/cur/dirlink"; mv "$W/victim/.scriptkitty" "$W/victim/store"
ln -s "$W/victim/store" "$W/disk/.scriptkitty"
V0=$(cd "$W/victim" && find . -print0 | sort -z | xargs -0 stat -c '%n %s %h' | md5sum)
out=$(uninstall --delete-kept </dev/null); rc=$?; show "$out"
row "11 a link at the store's path: refused and named, the folder it points to untouched" \
  "$(yn 'printf "%s" "$out" | grep -qF "Left alone: $W/disk/.scriptkitty (it is a link, not ScriptKitty" \
        && [ -L "$W/disk/.scriptkitty" ] && [ "$(cd "$W/victim" && find . -print0 | sort -z | xargs -0 stat -c "%n %s %h" | md5sum)" = "$V0" ] \
        && ! printf "%s" "$out" | grep -q "^Freed"')"

# ---- 12: another computer's store is left alone, even with --delete-kept
rm -rf "$W/disk" "$W/victim"; mkdisk "$W/disk"; echo ffffffffffffffffffffffffffffffff > "$W/disk/.scriptkitty/owner"
out=$(uninstall --delete-kept </dev/null); rc=$?; show "$out"
row "12 another computer's store: named, left alone, nothing asked or deleted" \
  "$(yn '[ $rc -eq 0 ] && printf "%s" "$out" | grep -qF "Left alone: $W/disk/.scriptkitty (another computer" && [ -f "$W/disk/.scriptkitty/obj/cd/old" ]')"

# ---- 13: --delete-kept / --keep-kept alone never installs
out=$(PATH="$W/root/bin:$PATH" bash "$W/root/src/install.sh" --delete-kept 2>&1); rc=$?; show "$out"
row "13 --delete-kept without --uninstall stops with a plain line and installs nothing" \
  "$(yn '[ $rc -ne 0 ] && printf "%s" "$out" | grep -q "goes with --uninstall" && [ ! -e "$W/root/usr/local/bin/sk" ]')"

# ---- 14: at a terminal, y deletes (the store only), and says how much was freed
rm -rf "$W/disk"; mkdisk "$W/disk"; mkroot; IFS='|' read -r ONCE TWICE FREES <<<"$(expect "$W/disk")"; B0=$(livesum "$W/disk")
out=$(printf 'y\n' | script -qec "PATH=$W/root/bin:\$PATH bash $W/root/src/install.sh --uninstall" /dev/null 2>&1 | tr -d '\r'); rc=${PIPESTATUS[0]}
show "$out"
row "14 at a terminal: y deletes the store only, says Freed $FREES; live files same bytes, one name each" \
  "$(yn '[ $rc -eq 0 ] && [ ! -e "$W/disk/.scriptkitty" ] && printf "%s" "$out" | grep -qF "Freed $FREES." \
        && [ "$(livesum "$W/disk")" = "$B0" ] && [ "$(links "$W/disk")" = "1 1 " ]')"

# ---- 15: a disk whose copies can share blocks (btrfs) says "up to", never a flat figure
rm -rf "$W/disk"; mkdisk "$W/disk"; printf '/dev/sda2 %s btrfs rw 0 0\n' "$W/disk" > "$W/root/mounts"
out=$(uninstall --keep-kept </dev/null); show "$out"
row "15 on btrfs the figure is \"up to\"" "$(yn 'printf "%s" "$out" | grep -q "would free up to "')"

# ---- 16: the service did not stop: --delete-kept still keeps, and says why
printf '#!/bin/sh\nexit 0\n' > "$W/root/bin/systemctl"
out=$(uninstall --delete-kept </dev/null); rc=$?; show "$out"
row "16 service still running: --delete-kept keeps, says so, store untouched" \
  "$(yn '[ $rc -eq 0 ] && printf "%s" "$out" | grep -q "^Kept, because ScriptKitty is still running.$" && [ -f "$W/disk/.scriptkitty/obj/cd/old" ] \
        && ! printf "%s" "$out" | grep -q "^Deleting the old copies"')"

row "17 install.sh and uninstall_store.py parse" "$(yn 'bash -n "$T/install.sh" && python3 -c "import ast,sys;ast.parse(open(sys.argv[1]).read())" "$H" 2>/dev/null')"
echo "$ok ok, $bad FAIL"
[ "$bad" -eq 0 ]
