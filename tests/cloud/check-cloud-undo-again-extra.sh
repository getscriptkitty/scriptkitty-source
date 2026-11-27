#!/bin/bash
# sk cloud undo never writes an old copy over a newer save, and names another address a call overwrote (break test 26 Nov,
# findings 2 and 3); on the Pi with a stand-in store, see check-cloud-undo-again.py.  pi-suites.sh runs every tests/*/check-*-extra.sh.
R=$(cd "$(dirname "$0")/../.." && pwd)
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
python3 "$R/tests/cloud/check-cloud-undo-again.py" "$W"
