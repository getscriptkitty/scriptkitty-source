#!/bin/bash
# The cloud engine on its Windows code path, on the Pi with fakes (see check-cloud-win-extra.py for what is real and what is not).
# pi-suites.sh runs every tests/*/check-*-extra.sh with no arguments.
R=$(cd "$(dirname "$0")/../.." && pwd)
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
python3 "$R/tests/cloud/check-cloud-win-extra.py" "$W"
