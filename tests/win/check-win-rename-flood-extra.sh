#!/bin/bash
# picked up by tests/pi-suites.sh: a rename flood by one account is folded, so the loop is never minutes behind and a go-back is not refused
exec python3 "$(dirname "$0")/check-win-rename-flood.py"
