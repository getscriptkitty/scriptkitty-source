#!/bin/bash
# A go-back that writes a changed file back bigger on a nearly full disk leaves it as it was (see the .py).
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-change-fits-linux.py"
