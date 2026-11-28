#!/bin/bash
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-pgtrash-finish-linux.py"
