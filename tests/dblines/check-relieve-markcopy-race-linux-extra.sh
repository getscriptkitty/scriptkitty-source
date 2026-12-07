#!/bin/bash
# The row as it is, then again with the window between a drop's unlink and its count falling held open (r1b).
R=$(cd "$(dirname "$0")/../.." && pwd)
python3 "$R/tests/dblines/check-relieve-markcopy-race-linux.py" || exit 1
echo "== r1b: the same rows with sync_later held 0.3 s"
SK_RELIEVE_HOLD_SYNC=1 exec python3 "$R/tests/dblines/check-relieve-markcopy-race-linux.py"
