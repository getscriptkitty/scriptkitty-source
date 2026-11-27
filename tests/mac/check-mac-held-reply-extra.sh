#!/bin/bash
# picked up by tests/pi-suites.sh: the Mac go-back counts a place that already held its bytes apart, as its preview said it
exec python3 "$(dirname "$0")/check-mac-held-reply.py"
