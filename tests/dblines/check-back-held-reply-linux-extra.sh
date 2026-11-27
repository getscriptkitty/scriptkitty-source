#!/bin/bash
# picked up by tests/pi-suites.sh: the Linux go-back counts a file that already held its bytes apart, as its preview said it
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-back-held-reply-linux.py" "$R"
