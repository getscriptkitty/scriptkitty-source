#!/bin/bash
# picked up by tests/pi-suites.sh: a go-back gives a file back its flags and rules too (limits.html line 86, Windows)
exec python3 "$(dirname "$0")/check-win-flags-back.py"
