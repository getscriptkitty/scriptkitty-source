#!/usr/bin/env python3
"""real-dryrun.sh's measure of the store and the diary as they bear on the project, as one JSON line (run as root):
  dryrun-state.py PROJECT STORE [DIARY]
shelf: the names in STORE/shelf kept for the project's files' inodes; diary_project: the diary line numbers naming a
project path; marks: the bookmark line numbers; diary_lines and store (counts of shelf/, now/, links/): logged only."""
import json
import os
import sys

P, S = sys.argv[1], sys.argv[2]
DIARY = sys.argv[3] if len(sys.argv) > 3 else "/var/db/scriptkitty/diary.jsonl"
inos = set()
for root, dirs, files in os.walk(P):
    for n in files:
        inos.add(str(os.lstat(os.path.join(root, n)).st_ino))
sd = os.path.join(S, "shelf")
shelf = sorted(n for n in os.listdir(sd) if n.rsplit("-", 1)[-1] in inos) if os.path.isdir(sd) else []
dp, marks, lines = [], [], 0
with open(DIARY, "rb") as f:
    for line in f:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        lines += 1
        if r.get("op") == "mark":
            marks.append(r.get("n"))
        if any(isinstance(r.get(k), str) and (r[k] == P or r[k].startswith(P + "/")) for k in ("path", "from")):
            dp.append(r.get("n"))
store = {d: len(os.listdir(os.path.join(S, d))) if os.path.isdir(os.path.join(S, d)) else None for d in ("shelf", "now", "links")}
print(json.dumps({"shelf": shelf, "diary_project": dp, "marks": marks, "diary_lines": lines, "store": store}))
