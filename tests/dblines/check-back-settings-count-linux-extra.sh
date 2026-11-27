#!/bin/bash
# picked up by tests/pi-suites.sh: a go-back's reply counts the files and the folders whose settings it put back apart (VM 119 run 7)
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-settings-count-linux.py" "$R"
