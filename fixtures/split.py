#!/usr/bin/env python3
"""Split the output of capture.sh (stdin or file arg) into fixtures/<caller>/<NN-name>.<ext>."""
import sys, os
out = os.path.dirname(os.path.abspath(__file__))
text = open(sys.argv[1]).read() if len(sys.argv) > 1 else sys.stdin.read()
cur, buf, n = None, [], 0
for line in text.splitlines(keepends=True):
    if line.startswith("=====FILE "):
        cur, buf = line[10:].strip(), []
    elif line.startswith("=====END") and cur:
        p = os.path.join(out, cur)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("".join(buf))
        n += 1; cur = None
    elif cur:
        buf.append(line)
    elif line.startswith("=====NOTE"):
        print(line.strip())
print(n, "files written")
