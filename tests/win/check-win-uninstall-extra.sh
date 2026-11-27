#!/bin/bash
# picked up by tests/pi-suites.sh: the uninstall closes ScriptKitty's own window first, never the person's Edge (run 9 finding 95, n16)
exec python3 "$(dirname "$0")/check-win-uninstall.py"
