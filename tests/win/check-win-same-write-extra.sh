#!/bin/bash
# picked up by tests/pi-suites.sh: two copies that keep one last-write time are two writes (change time ct on change lines)
exec python3 "$(dirname "$0")/check-win-same-write.py"
