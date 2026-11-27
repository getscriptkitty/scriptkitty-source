#!/usr/bin/env bash
# check-win-words-extra: words in the Windows Setup a person reads, from the hand rehearsal (21 Nov, VM 118, 0.2.537):
# the progress line was cut off mid-word and named "the one-line install"; the uninstall page's text ran to a fourth line that
# the box cut off. The page quotes the second sentence of that text, so it must stay word for word.
#   tests/install/check-win-words-extra.sh [TREE]     Control: a tree at 41ab52b fails rows 1 and 2.
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
N=$T/packaging/win-installer/ScriptKitty.nsi
ok=0; bad=0
row() { if eval "$2"; then echo "ok   $1"; ok=$((ok+1)); else echo "FAIL $1"; bad=$((bad+1)); fi; }
TOP=$(sed -n 's/^!define MUI_UNCONFIRMPAGE_TEXT_TOP "\(.*\)"$/\1/p' "$N")
row "1 the install progress line is short and plain" \
  'grep -q "DetailPrint \"Installing \${APP} \${VERSION}...\"" "$N" && ! grep -q "DetailPrint.*one-line install" "$N"'
row "2 the uninstall page text fits three lines (240 characters at most; was 312)" '[ -n "$TOP" ] && [ ${#TOP} -le 240 ]'
row "3 it keeps the sentence the install page quotes, and says restore points are not touched" \
  'case "$TOP" in *"The diary and the kept old versions of deleted and replaced files stay where they are (C:\\ProgramData\\ScriptKitty and the .scriptkitty folder on each drive)."*) true;; *) false;; esac && case "$TOP" in *"restore points"*) true;; *) false;; esac'
echo "$ok ok, $bad FAIL"; [ "$bad" -eq 0 ]
