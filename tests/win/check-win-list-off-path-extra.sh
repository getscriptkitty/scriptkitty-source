#!/bin/bash
# picked up by tests/pi-suites.sh: a slow look at Windows' list of copies does not hold make_copy or tick (W41)
exec python3 "$(dirname "$0")/check-win-list-off-path.py"
