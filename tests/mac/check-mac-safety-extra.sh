#!/bin/bash
# the Mac engine's safety checks for defects 6 to 10 (held store, kept link owner, hard links, old copies, disks)
exec python3 "$(cd "$(dirname "$0")" && pwd)/check-mac-safety.py"
