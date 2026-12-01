#!/bin/bash
# picked up by tests/pi-suites.sh: rm, go-back, change in place, go-back again puts back one file once (VM 115, 1 Dec)
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-again-linux.py" "$R"
