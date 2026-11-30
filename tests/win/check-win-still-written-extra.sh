#!/bin/sh
# picked up by tests/pi-suites.sh: a file still being written is looked at again, not held (item 2)
exec python3 "$(dirname "$0")/check-win-still-written.py"
