#!/usr/bin/env python3
"""manifest.py ROOT... -> JSON {abs_path: "sha256:<hex>" | "dir" | "link:<target>"} on stdout.
Missing roots are simply absent. Never follows symlinks."""
import hashlib, json, os, sys
out = {}
for root in sys.argv[1:]:
    if not os.path.lexists(root):
        continue
    if os.path.islink(root) or os.path.isfile(root):
        walk = [(os.path.dirname(root), [], [os.path.basename(root)])]
    else:
        out[root] = "dir"
        walk = os.walk(root, followlinks=False)
    for d, dirs, files in walk:
        for x in dirs:
            p = os.path.join(d, x)
            out[p] = "link:" + os.readlink(p) if os.path.islink(p) else "dir"
        for x in files:
            p = os.path.join(d, x)
            if os.path.islink(p):
                out[p] = "link:" + os.readlink(p); continue
            h = hashlib.sha256()
            try:
                with open(p, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""):
                        h.update(b)
                out[p] = "sha256:" + h.hexdigest()
            except OSError as e:
                out[p] = "unreadable:" + str(e.errno)
json.dump(out, sys.stdout, sort_keys=True)
