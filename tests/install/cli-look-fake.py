#!/usr/bin/env python3
"""A fake ScriptKitty service for check-cli-look-extra.sh: fixed answers on a unix socket. Usage: cli-look-fake.py SOCK"""
import json, os, socket, sys, time

NOW = time.time()
G = [{"id": 11, "t0": NOW - 3600, "t1": NOW - 3600, "n": 2, "bytes": 2048, "by": "bash", "where": "/home/me/project",
      "ops": ["change"]},
     {"id": 12, "t0": NOW - 20, "t1": NOW - 20, "n": 3, "bytes": 5 * 1024 * 1024, "by": "claude", "ai": True,
      "where": "/home/me/project/src", "destructive": True, "ops": ["delete"], "counts": {"delete": 6}}]
ANS = {
    "status": {"ok": True, "watching": True, "since": NOW - 86400, "version": "0.9", "held": [{"id": 3, "t": NOW - 5, "path": "/x/big", "size": 9000000, "by": "claude"}]},
    "list": {"ok": True, "groups": G},
    "show": {"ok": True, "summary": G[1], "entries": [{"op": "delete", "path": "/home/me/project/src/a.py", "size": 120},
                                                     {"op": "rename", "path": "/home/me/b", "to": "/home/me/c"}]},
    "space": {"ok": True, "filesystems": [{"mnt": "/", "free_bytes": 40 * 2**30, "size_bytes": 100 * 2**30, "kept_bytes": 2**30,
                                          "standing_bytes": 0, "packs_bytes": 0}], "keep_hours": 72},
    "held": {"ok": True, "held": [{"id": 3, "t": NOW - 5, "path": "/x/big", "size": 9000000, "by": "claude", "pid": 77}]},
    "undo": {"ok": True, "restored": 3, "bytes": 1234, "seconds": 0.4, "mark": 9, "before": 8},
    "back": {"ok": False, "restored": 1, "not_restored": [{"path": "/x/y", "why": "no copy was kept"}]},
}
MODE = os.environ.get("FAKE_MODE", "")
if MODE == "quiet":
    ANS["status"]["held"] = []
if MODE == "off":      # not watching + a disk nobody watches: warnings the short view must keep
    ANS["status"].update({"watching": False, "held": [], "not_kept": [{"kind": "unwatched", "path": "/mnt/usb", "why": "not kept", "cmd": "sudo sk keep /mnt/usb"}]})
if MODE == "full":     # every honest limit the long status carries
    ANS["status"].update({"held": [], "oldest": NOW - 7200, "files": 1234, "folders": 56, "keep_hours": 72,
                          "kept": {"bytes": 3 * 2**20, "things": 40}, "second_names": 17,
                          "not_kept": [{"kind": "place", "path": "/var/log", "why": "logs are not kept"}]})
if MODE == "small":    # a small delete: no worried cat on sk list
    G[1].update({"counts": {"delete": 1}, "bytes": 1000})

path = sys.argv[1]
if os.path.exists(path):
    os.unlink(path)
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path)
srv.listen(8)
while True:
    c, _ = srv.accept()
    buf = b""
    while b"\n" not in buf:
        d = c.recv(65536)
        if not d:
            break
        buf += d
    try:
        req = json.loads(buf.split(b"\n")[0])
        out = ANS.get(req.get("cmd"), {"ok": True})
    except Exception:
        out = {"ok": False, "say": "bad"}
    c.sendall((json.dumps(out, separators=(",", ":"), sort_keys=False) + "\n").encode())
    c.close()
