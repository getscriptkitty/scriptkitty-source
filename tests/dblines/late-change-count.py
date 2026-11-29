#!/usr/bin/env python3
"""What the late-line rule (skd/daemon.py late_moves) moves on a real diary.

    python3 tests/dblines/late-change-count.py DIARY.jsonl [--after POINT]

--after POINT is the go-back point: nNNN (keep the lines with n > NNN) or a time (epoch seconds, or ISO 8601 with a
UTC offset, read by datetime.fromisoformat; keep the lines with t > the time).  The filter is applied while the diary
is read, before the start / undo / mark / held strip and net_out, as run_undo's selection comes first; without it a
file made and deleted in the same diary is dropped by net_out as made-and-gone and nothing is counted for it.

The diary's lines go through what run_undo does first (start, undo, mark and held lines out; net_out), newest first,
then late_moves.  Prints each moved change line with the delete it now goes right after (place, numbers, times, how
far apart), then two counts: the lines this rule moves, and, for contrast, the change lines written after ANY earlier
delete of the same handle (no time test, no create guard), which a handle number used again by a new file makes many.
Reads only."""
import datetime, json, os, sys

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

def point(arg):
    """-> ("n", NNN) or ("t", seconds)"""
    a = arg.strip()
    if a[:1] == "n" and a[1:].isdigit():
        return ("n", int(a[1:]))
    try:
        return ("t", float(a))
    except ValueError:
        pass
    d = datetime.datetime.fromisoformat(a)
    if d.tzinfo is None:
        sys.exit("--after: an ISO time needs a UTC offset (e.g. 2026-11-28T13:00:00-05:00): " + arg)
    return ("t", d.timestamp())


args = sys.argv[1:]
after = None
if "--after" in args:
    i = args.index("--after")
    if i + 1 >= len(args):
        sys.exit("--after needs a point: nNNN or a time")
    after = point(args[i + 1])
    del args[i:i + 2]
if len(args) != 1:
    sys.exit("usage: late-change-count.py DIARY.jsonl [--after POINT]")
ents, kept = [], 0
for ln in open(args[0], "rb"):
    try:
        e = json.loads(ln)
    except ValueError:
        continue
    if isinstance(e, dict) and isinstance(e.get("n"), int) and e.get("op"):
        if after is not None:
            v = e["n"] if after[0] == "n" else e.get("t")
            if not isinstance(v, (int, float)) or not v > after[1]:
                continue
            kept += 1
        ents.append(e)
if after is not None:
    print("go-back point: %s (%d lines after it)" % (sys.argv[sys.argv.index("--after") + 1], kept))
ents = daemon.net_out([e for e in ents if e["op"] not in ("start", "undo", "mark", "held")])
ents.sort(key=lambda e: -e["n"])
after = daemon.late_moves(ents)
by_n = {e["n"]: e for e in ents}
moved = 0
for dn in sorted(after):
    d = by_n[dn]
    for e in after[dn]:
        moved += 1
        print("moved: %s  delete n%d t%.3f  change n%d t%.3f  (%+.3f s, %d lines later)" % (
            e.get("path"), dn, d.get("t") or 0, e["n"], e.get("t") or 0, (e.get("t") or 0) - (d.get("t") or 0),
            e["n"] - dn))
dels = {}
for e in ents:
    if e["op"] == "delete" and e.get("h"):
        dels.setdefault((e.get("fs"), e["h"]), []).append(e["n"])
loose = sum(1 for e in ents if e["op"] == "change" and e.get("h")
            and any(n < e["n"] for n in dels.get((e.get("fs"), e["h"]), ())))
print("%d change lines moved by this rule; %d would move with no time test and no create guard" % (moved, loose))
