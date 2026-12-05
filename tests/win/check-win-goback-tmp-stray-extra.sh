#!/bin/bash
# picked up by tests/pi-suites.sh: a go-back stopped part way: its .sk-back- file is removed later, a person's look-alike stays
exec python3 "$(dirname "$0")/check-win-goback-tmp-stray.py"
