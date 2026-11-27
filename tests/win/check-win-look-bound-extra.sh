#!/bin/bash
# picked up by tests/pi-suites.sh: a look at Windows' list of copies gives up (LOOK_TIMEOUT) instead of holding the loop (finding 202)
exec python3 "$(dirname "$0")/check-win-look-bound.py"
