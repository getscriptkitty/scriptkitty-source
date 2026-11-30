#!/bin/bash
# picked up by tests/pi-suites.sh: a write in place into a locked file leaves it as it was (limits.html, Windows)
exec python3 "$(dirname "$0")/check-win-lock-overwrite.py"
