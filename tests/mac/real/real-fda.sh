#!/bin/bash
# exam 21 Nov, finding 3: Full Disk Access was never seen to matter or to work. `real-fda.sh before` runs before the
# grant and `real-fda.sh after` after it (and after `sudo sk restart`): a file in ~/Documents (a place macOS guards) is
# made, deleted, and looked for in the diary; after the grant it is also undone and compared by SHA-256. Measures only;
# every result is a line in $OUT/fda-MODE.txt and in results-fda.txt; it never fails the job.
MODE=${1:?before or after}
OUT=${OUT:-/private/tmp/sk-out}
PY="/Library/Application Support/ScriptKitty/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
R="$OUT/fda-$MODE.txt"
mkdir -p "$OUT" "$HOME/Documents"
t0=$(date +%s)
until sudo test -f /var/db/scriptkitty/status.json || [ $(( $(date +%s) - t0 )) -gt 150 ]; do sleep 5; done
echo "== $MODE the grant; first look done: $(sudo test -f /var/db/scriptkitty/status.json && echo yes || echo no), $(( $(date +%s) - t0 )) s" > "$R"
F="$HOME/Documents/sk-fda-$MODE.txt"
N0=$(D last)
head -c 3000 /dev/urandom | base64 > "$F"; H=$(shasum -a 256 "$F" | cut -d' ' -f1); sleep 6
rm -f "$F"
N=$(D find delete "$F" "$N0" 20)
{ echo "== sk status"; sudo sk status; echo "== the delete of $F in the diary: ${N:-none}"; [ -n "$N" ] && D show "$N"
  echo "== notes since line $N0"; D notes "$N0"; } >> "$R" 2>&1
if [ -n "$N" ]; then
  sudo sk undo "$N" >> "$R" 2>&1; rc=$?
  H2=$(shasum -a 256 "$F" 2>/dev/null | cut -d' ' -f1)
  [ "$H2" = "$H" ] && echo "RESULT $MODE: the deleted ~/Documents file came back, same SHA-256 (undo rc $rc)" | tee -a "$R" \
    || echo "RESULT $MODE: the deleted ~/Documents file did not come back equal (undo rc $rc)" | tee -a "$R"
else
  echo "RESULT $MODE: no diary line for the delete of a ~/Documents file" | tee -a "$R"
fi
grep -h "not allowed to read" "$R" | sed "s/^/RESULT $MODE: /" | head -3
grep -h "^RESULT" "$R" >> "$OUT/results-fda.txt"
rm -f "$F"
exit 0
