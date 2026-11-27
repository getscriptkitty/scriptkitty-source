#!/bin/bash
# picked up by tests/pi-suites.sh: a chmod between a rename away and back gets its line, and a file made in the stretch is not put back before it is taken away (VM 119)
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-vm-held-linux.py" "$R"
