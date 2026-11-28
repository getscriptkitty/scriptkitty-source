#!/bin/bash
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/dblines/check-store-adopt-linux.py"
