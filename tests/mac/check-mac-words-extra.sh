#!/usr/bin/env bash
# check-mac-words-extra: what the Mac `sk` says to a person, from the hand rehearsal (21 Nov, GitHub's Mac, 0.2.551):
# a bare `sk` printed the developer notes ("mac.py serve | ...", the window's socket), and a refused `sk back 1m` said only
# "the diary is root-only: run it with sudo".
#   tests/mac/check-mac-words-extra.sh [TREE]     Control: a tree at 83b514f fails rows 1 and 2.
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
M=$T/skd/mac.py
ok=0; bad=0
row() { if eval "$2"; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
BARE=$(python3 -B "$M" 2>&1)
row "1 a bare sk speaks to a person: no developer notes, and every line it offers is a command sk takes" \
  'case "$BARE" in *mac.py*|*socket*|*SOCKET*) false;; *) true;; esac && printf "%s\n" "$BARE" | grep -q "sudo sk back 10m" && printf "%s\n" "$BARE" | grep -q "^  sk window"'
row "2 a refused command names the exact command to run with sudo" \
  'grep -q "Run:  sudo sk %s" "$M" && ! grep -q "the diary is root-only: run it with sudo\"" "$M"'
row "3 mac.py still parses" 'python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$M"'
echo "$ok ok, $bad FAIL"; [ "$bad" -eq 0 ]
