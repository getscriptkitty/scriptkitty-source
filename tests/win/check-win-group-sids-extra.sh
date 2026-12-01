#!/bin/bash
# picked up by tests/pi-suites.sh: an owner's access through a domain group, or a group reached through another one, is named and given back (limits.html line 86, row rg)
exec python3 "$(dirname "$0")/check-win-group-sids.py"
