#!/bin/bash
# picked up by tests/pi-suites.sh: item 11's race replayed with the fakes (real run 4, findings 48 and 49)
exec python3 "$(dirname "$0")/check-win-race.py"
