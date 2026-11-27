#!/usr/bin/env bash
# check-linux-uninstall-extra: the Linux install and uninstall words and the Postgres let-go, found on the try of
# 11-21 (VM 114, 0.2.537): uninstall left Postgres's "scriptkitty" slot in place (the server then keeps its change log
# until the disk is full), told people to run sk-reset "before uninstalling" after it had already uninstalled, and the
# install printed a JSON line, sizes in bytes and "watching".
#   tests/install/check-linux-uninstall-extra.sh [TREE]    TREE: a checkout to check (default: this repo)
# Control: run it on a tree at 41ab52b (git worktree or git archive): rows 1 to 5 fail there.
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
I=$T/install.sh; P=$T/skd/pgtrash.py
ok=0; bad=0
row() { if eval "$2"; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
UN=$(awk '/--uninstall" \]; then/{f=1} f{print} f&&/^  exit 0/{exit}' "$I")

row "1 uninstall lets go of the Postgres slot before the program files are removed" \
  '[ "$(printf "%s\n" "$UN" | grep -n "pgtrash.py\" drop-slot" | cut -d: -f1)" -lt "$(printf "%s\n" "$UN" | grep -n "rm -rf \"\$LIB\"" | cut -d: -f1)" ] 2>/dev/null'
row "2 pgtrash has a drop-slot command that drops only its own slot" \
  'grep -q "\"drop-slot\"" "$P" && python3 - "$P" <<EOF
import ast, sys
src = open(sys.argv[1]).read(); t = ast.parse(src)
f = [n for n in t.body if isinstance(n, ast.FunctionDef) and n.name == "drop_slot"]
assert f, "no drop_slot"
body = ast.get_source_segment(src, f[0])
assert "pg_drop_replication_slot(%s)" in body.replace("\x27", "") and "SLOT" in body and "_slot_there()" in body
EOF'
row "3 the uninstall words never say to do something before uninstalling" \
  '! printf "%s\n" "$UN" | grep -E "^\s*say " | grep -q "before uninstalling"'
row "4 the uninstall names the folders left and gives a line that removes them" \
  'printf "%s\n" "$UN" | grep -q "To delete them too:  sudo rm -rf"'
row "5 install prints no JSON line and no byte counts from the Postgres setup" \
  '! grep -q "print(\"JSON: \" + json.dumps(r))" "$P" && ! grep -q "base backup %d bytes" "$P"'
row "6 no watch word in what install.sh says" \
  '! grep -E "^\s*(say|die)\b|print\(" "$I" | sed -E "s/\\$\{?[A-Z_]+//g" | grep -qi "watch"'
row "7 install.sh and pgtrash.py still parse" \
  'bash -n "$I" && python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$P"'
echo "$ok ok, $bad FAIL"
[ "$bad" -eq 0 ]
