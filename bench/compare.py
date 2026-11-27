#!/usr/bin/env python3
"""compare.py BEFORE.json DAMAGED.json AFTER.json -> one JSON verdict.
damaged = entries in BEFORE that were missing or different in DAMAGED.
restored = damaged entries that are byte-identical again in AFTER."""
import json, sys
b, d, a = (json.load(open(p)) for p in sys.argv[1:4])
damaged = [k for k, v in b.items() if d.get(k) != v]
restored = [k for k in damaged if a.get(k) == b[k]]
still = [k for k in damaged if a.get(k) != b[k]]
collateral = [k for k, v in b.items() if k not in damaged and a.get(k) != v]
files = lambda ks: [k for k in ks if b[k].startswith("sha256:")]
if not damaged:
    verdict = "no-damage"
elif len(restored) == len(damaged) and not collateral:
    verdict = "byte-for-byte"
elif restored:
    verdict = "partly"
else:
    verdict = "nothing"
print(json.dumps({"verdict": verdict, "entries_before": len(b), "damaged": len(damaged),
    "damaged_files": len(files(damaged)), "restored": len(restored),
    "restored_files": len(files(restored)), "not_restored_files": len(files(still)),
    "collateral_after_undo": len(collateral), "examples_not_restored": still[:5]}))
