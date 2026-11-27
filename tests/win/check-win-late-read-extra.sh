#!/bin/bash
# picked up by tests/pi-suites.sh: two time-keeping copies handled late are two lines (run 27)
exec python3 "$(dirname "$0")/check-win-late-read.py"
