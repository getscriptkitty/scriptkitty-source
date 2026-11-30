#!/bin/bash
# picked up by tests/pi-suites.sh: a file whose only access came from its folder's CREATOR OWNER rule comes back open to its owner, and a lost access is named (limits.html line 86, row d)
exec python3 "$(dirname "$0")/check-win-creator-owner.py"
