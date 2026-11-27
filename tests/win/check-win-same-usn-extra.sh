#!/bin/bash
# picked up by tests/pi-suites.sh: two time-keeping copies from equal sources are two writes (the NTFS USN), one write seen twice is one
exec python3 "$(dirname "$0")/check-win-same-usn.py"
