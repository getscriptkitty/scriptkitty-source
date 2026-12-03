#!/bin/bash
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/disk/check-alive-after-diary.py"
