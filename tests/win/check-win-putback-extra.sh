#!/bin/bash
# picked up by tests/pi-suites.sh: our own put-back writes no stray change line on Windows (defect 5)
exec python3 "$(dirname "$0")/check-win-putback.py"
