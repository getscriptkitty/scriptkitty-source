#!/bin/bash
# picked up by tests/pi-suites.sh: a window go-back that lost nothing reads calm, no raw reply key (run 7 finding 73)
exec python3 "$(dirname "$0")/check-win-goback-words.py"
