#!/bin/bash
# picked up by tests/pi-suites.sh: the go-back preview counts Windows' own files the go-back leaves, as the reply does (run 24 finding 189)
exec python3 "$(dirname "$0")/check-win-preview-own.py"
