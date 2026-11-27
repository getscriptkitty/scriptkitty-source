#!/usr/bin/env python3
"""Ask the ScriptKitty service about CLOUD changes over its socket, as the user who runs this (the notebook's own way in).
  cloud-ask.py list                 one JSON line per cloud group: id, n (calls), cloud_who, undone (never the owner)
  cloud-ask.py undo ID              the window's Undo on that group; prints the answer as one JSON line
Used by real-cloud.sh on a real Mac."""
import json
import socket
import sys

SOCK = "/var/run/scriptkitty.sock"


def ask(req):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(180)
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


if sys.argv[1] == "list":
    ans = ask({"cmd": "list", "all": True, "limit": 500})
    for g in ans.get("groups", []):
        if g.get("kinds") == ["cloud"]:
            print(json.dumps({"id": g["id"], "n": g["n"], "cloud_who": g.get("cloud_who"), "undone": g.get("undone"),
                              "verbs": g.get("cloud_verbs")}))
elif sys.argv[1] == "undo":
    print(json.dumps(ask({"cmd": "undo", "id": int(sys.argv[2])})))
