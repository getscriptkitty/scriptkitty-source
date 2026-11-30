#!/bin/bash
# picked up by tests/pi-suites.sh: a file put back on Windows keeps its old creation and last-access times (limits.html)
exec python3 "$(dirname "$0")/check-win-old-times.py"
