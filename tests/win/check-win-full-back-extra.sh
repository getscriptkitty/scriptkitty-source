#!/bin/bash
# picked up by tests/pi-suites.sh: a go-back on a full disk leaves no .sk-back- files behind (limits.html, Windows)
exec python3 "$(dirname "$0")/check-win-full-back.py"
