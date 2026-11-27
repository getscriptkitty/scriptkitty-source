#!/bin/bash
# The engine's upstream TLS retry on Windows (missing root), on the Pi with fakes; see check-cloud-winroot-extra.py.
R=$(cd "$(dirname "$0")/../.." && pwd)
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
python3 "$R/tests/cloud/check-cloud-winroot-extra.py" "$W"
