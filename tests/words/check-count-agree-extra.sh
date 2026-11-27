#!/bin/bash
R=$(cd "$(dirname "$0")/../.." && pwd)
exec python3 "$R/tests/words/check-count-agree.py" "$R"
