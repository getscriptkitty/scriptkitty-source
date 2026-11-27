#!/bin/bash
# picked up by tests/pi-suites.sh: the plant's tap takes a burst, not an autosave or sync stream (BURST_SPAN, STREAM_LINES)
exec python3 "$(dirname "$0")/check-win-burst-bound.py"
