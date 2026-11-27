#!/bin/bash
# sk back to a time ahead of the clock is refused in plain words (break test 26 Nov, XB1B); see check-cli-time-ahead.py.
# pi-suites.sh runs every tests/*/check-*-extra.sh with no arguments.
exec python3 "$(dirname "$0")/check-cli-time-ahead.py"
