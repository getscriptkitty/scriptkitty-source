#!/usr/bin/env python3
"""The stand-in cloud service for the real-Mac cloud run (tests/mac/real/real-cloud.sh): a tiny REST store, on THIS machine,
127.0.0.1 only, behind TLS from a CA it makes itself with ScriptKitty's own cloudcert.py. Nothing public, nothing paid.
The same service tests/cloud/check-cloud-mac-extra.py uses on the Pi (items under /items, a real token), plus /_dump,
which answers {id: sha256 of its body} to anyone on localhost so the script can read every thing back and compare.
  cloud-standin.py DIR TOKEN COUNT     makes DIR/ca.pem (the CA the engine trusts upstream), serves, writes DIR/port when ready
A thing's body is deterministic from its number (so the run can say what each should be), never random."""
import hashlib
import http.server
import json
import os
import socketserver
import ssl
import sys

sys.path.insert(0, os.environ.get("SK_LIB", "/Library/Application Support/ScriptKitty"))
import cloudcert  # noqa: E402

D, TOKEN, COUNT = sys.argv[1], sys.argv[2], int(sys.argv[3])
os.makedirs(D, exist_ok=True)
cloudcert.make_ca(os.path.join(D, "ca.key"), os.path.join(D, "ca.pem"))
cloudcert.make_leaf(os.path.join(D, "ca.key"), os.path.join(D, "ca.pem"), "127.0.0.1", os.path.join(D, "leaf.pem"))
items = {}
for i in range(1, COUNT + 1):
    items[str(i)] = json.dumps({"id": i, "name": "thing %d" % i, "blob": hashlib.sha256(b"seed%d" % i).hexdigest() * (1 + i % 7),
                                "uni": "café ☃"}).encode()
lock_items = items


class API(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        p = self.path.split("?")[0].strip("/").split("/")
        if p[0] == "_dump":
            return self.out(200, json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in lock_items.items()}).encode())
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.out(401, b'{"error":"bad token"}')
        if p[0] != "items":
            return self.out(404)
        if len(p) == 1 and self.command == "POST":
            i = str(1000 + len(lock_items))
            lock_items[i] = body
            return self.out(201, b'{"id":"%s"}' % i.encode())
        i = p[1]
        if self.command == "GET":
            return self.out(200, lock_items[i]) if i in lock_items else self.out(404, b"{}")
        if self.command == "PUT":
            new = i not in lock_items
            lock_items[i] = body
            return self.out(201 if new else 200, b"{}")
        if self.command == "DELETE":
            return self.out(204) if lock_items.pop(i, None) is not None else self.out(404, b"{}")
        return self.out(405)
    do_GET = do_PUT = do_DELETE = do_POST = go


class TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


srv = TS(("127.0.0.1", 0), API)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(os.path.join(D, "leaf.pem"))
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
with open(os.path.join(D, "port.tmp"), "w") as f:
    f.write(str(srv.server_address[1]))
os.replace(os.path.join(D, "port.tmp"), os.path.join(D, "port"))
srv.serve_forever()
