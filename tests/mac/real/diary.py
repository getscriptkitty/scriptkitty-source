#!/usr/bin/env python3
"""Read ScriptKitty's diary on a real Mac (run with sudo: it is root's). For the real-Mac scripts only.
  diary.py find OP PATH [AFTER_N] [WAIT_S]   the newest line number with that op and path, above AFTER_N, waiting up
                                             to WAIT_S seconds for it to appear; prints the number, or nothing (rc 1)
  diary.py all OP PATH AFTER_N               every line number with that op and path above AFTER_N, oldest first
  diary.py last                              the last line number
  diary.py show N                            line N as JSON
  diary.py notes AFTER_N                     the 'note' lines above AFTER_N, one per line
  diary.py cloud AFTER_N                     the cloud lines above AFTER_N: count, owners, kept, kinds (as one JSON line)
  diary.py legacy-copy PATH TEXT             a line as ScriptKitty before 0.2.4xx wrote it for an in-place change: a
                                             kept copy in the store's now/ folder with NO owner on it (row 9); prints N
"""
import json
import os
import sys
import time

STATE = "/var/db/scriptkitty"
DIARY = os.path.join(STATE, "diary.jsonl")
DATA = "/System/Volumes/Data"


def read():
    out = []
    with open(DIARY, "rb") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main(a):
    if a[1] == "last":
        r = read()
        print(r[-1]["n"] if r else 0)
        return 0
    if a[1] == "show":
        n = int(a[2])
        print(json.dumps(next((r for r in read() if r.get("n") == n), None)))
        return 0
    if a[1] == "notes":
        after = int(a[2])
        for r in read():
            if r.get("n", 0) > after and r.get("op") == "note":
                print(r.get("note"))
        return 0
    if a[1] == "cloud":
        after = int(a[2])
        ls = [r for r in read() if r.get("n", 0) > after and r.get("op") == "adapter" and str(r.get("kind", "")).startswith("cloud.")]
        print(json.dumps({"count": len(ls), "numbers": [r["n"] for r in ls], "owners": sorted({str(r.get("owner")) for r in ls}),
                          "kept": sorted({str(bool(r.get("kept"))) for r in ls}), "kinds": sorted({str(r.get("kind")) for r in ls}),
                          "destructive": sorted({str(bool(r.get("destructive"))) for r in ls})}))
        return 0
    if a[1] == "find":
        op, path = a[2], a[3]
        after = int(a[4]) if len(a) > 4 else 0
        until = time.time() + (float(a[5]) if len(a) > 5 else 0)
        while True:
            hit = [r["n"] for r in read() if r.get("n", 0) > after and r.get("op") == op and r.get("path") == path]
            if hit:
                print(hit[-1])
                return 0
            if time.time() >= until:
                return 1
            time.sleep(1)
    if a[1] == "all":
        op, path, after = a[2], a[3], int(a[4])
        print(" ".join(str(r["n"]) for r in read() if r.get("n", 0) > after and r.get("op") == op and r.get("path") == path))
        return 0
    if a[1] == "legacy-copy":
        # the same code the service runs, so the line is numbered under the diary's own lock
        sys.path.insert(0, "/Library/Application Support/ScriptKitty")
        import mac
        path, text = a[2], a[3]
        store = os.path.join(DATA, ".scriptkitty")
        os.makedirs(os.path.join(store, "now"), mode=0o700, exist_ok=True)
        name = "legacy-%d" % int(time.time())
        with open(os.path.join(store, "now", name), "w") as f:      # root's, as old copies were
            f.write(text)
        rec = mac.Diary(DIARY).append(time.time(), op="change", path=path, size=os.path.getsize(path), fx="edited",
                                      kept={"kind": "copy", "name": name, "vol": DATA})
        print(rec["n"])
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
