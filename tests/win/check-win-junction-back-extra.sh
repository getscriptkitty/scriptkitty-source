#!/bin/bash
# picked up by tests/pi-suites.sh: a go-back names a deleted junction and a folder that is a junction now (limits.html line 88)
exec python3 "$(dirname "$0")/check-win-junction-back.py"
