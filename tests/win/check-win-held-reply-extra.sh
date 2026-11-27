#!/bin/bash
# picked up by tests/pi-suites.sh: the Windows go-back counts a place that already held its bytes apart, as its preview said it
exec python3 "$(dirname "$0")/check-win-held-reply.py"
