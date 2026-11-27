#!/bin/bash
# picked up by tests/pi-suites.sh: a root whole-disk go-back holds dpkg's locks, waits up to 60 s for a package install, else leaves the package folders out and says so
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-pkg-lock-linux.py" "$R"
