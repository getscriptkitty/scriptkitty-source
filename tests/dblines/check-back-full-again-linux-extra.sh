#!/bin/bash
# picked up by tests/pi-suites.sh: a second go-back to the same bookmark on a full disk keeps the file (VM 115, 1 Dec)
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-full-again-linux.py" "$R"
