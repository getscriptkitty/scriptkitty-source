#!/bin/bash
# The cloud Mac check leaves no process behind, on any way out (see check-cloud-leftovers-extra.py). pi-suites runs every tests/*/check-*-extra.sh with no arguments.
R=$(cd "$(dirname "$0")/../.." && pwd)
python3 "$R/tests/cloud/check-cloud-leftovers-extra.py" "$R"
