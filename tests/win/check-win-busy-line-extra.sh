#!/bin/bash
# picked up by tests/pi-suites.sh: the busy line clears when the snapshot attempt ends (real runs 8 and 10, n19)
exec python3 "$(dirname "$0")/check-win-busy-line.py"
