#!/usr/bin/env python3
"""Ask the ScriptKitty service one thing over its socket, as the user who runs this (the window's own way in).
  sk-ask.py '{"cmd":"list","all":true}'           prints the JSON answer
  sk-ask.py --undo-path /abs/path [op]            finds this user's newest change that names the path and undoes it
Used by real-safety.sh on a real Mac; the answer is printed as one JSON line."""
import json
import socket
import sys

SOCK = "/var/run/scriptkitty.sock"


def ask(req):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(120)
    s.connect(SOCK)
    s.sendall((json.dumps(req) + "\n").encode())
    buf = b""
    while True:
        c = s.recv(65536)
        if not c:
            break
        buf += c
    s.close()
    return json.loads(buf.split(b"\n", 1)[0])


def main(argv):
    if len(argv) >= 3 and argv[1] == "--undo-path":
        path = argv[2]
        lst = ask({"cmd": "list", "all": True, "limit": 500})
        gid = None
        for g in reversed(lst.get("groups", [])):          # newest last in the answer
            if path in g.get("paths", []):
                gid = g["id"]
                break
        if gid is None:
            print(json.dumps({"ok": False, "why": "no change of mine names %s" % path,
                              "seen": [g.get("paths", [])[:3] for g in lst.get("groups", [])][-8:]}))
            return 1
        ans = ask({"cmd": "undo", "id": gid})
        ans["_group"] = gid
        print(json.dumps(ans))
        return 0
    print(json.dumps(ask(json.loads(argv[1]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
