#!/bin/bash
# picked up by tests/pi-suites.sh: the notebook shows a new line by itself within 5 s, not over an open panel (run 24 finding 190)
exec python3 "$(dirname "$0")/check-win-notebook-fresh.py"
