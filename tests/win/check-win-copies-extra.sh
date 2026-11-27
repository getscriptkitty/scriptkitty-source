#!/bin/bash
# picked up by tests/pi-suites.sh: uninstall removes only our shadow copies; a restore point that goes is told (exam 2026-11-16 finding 7)
exec python3 "$(dirname "$0")/check-win-copies.py"
