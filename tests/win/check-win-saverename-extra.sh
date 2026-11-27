#!/bin/bash
# picked up by tests/pi-suites.sh: the window's Undo of a save-by-rename, and the window after a put-back (exam 2026-11-16 findings 1, 2, 4)
exec python3 "$(dirname "$0")/check-win-saverename.py"
