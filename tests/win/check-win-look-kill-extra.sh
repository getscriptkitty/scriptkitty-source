#!/bin/bash
# picked up by tests/pi-suites.sh: a look stopped at its timeout does not wait on pipes a child still holds (run 28)
exec python3 "$(dirname "$0")/check-win-look-kill.py"
