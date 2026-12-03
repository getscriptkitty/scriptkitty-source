#!/bin/bash
# picked up by tests/pi-suites.sh: a name given back by a go-back writes its create line, so the next go-back to the same bookmark is not refused (VM 115, 1 Dec)
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-nameback-line-linux.py" "$R"
