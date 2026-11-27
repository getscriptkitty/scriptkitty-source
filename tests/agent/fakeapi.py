#!/usr/bin/env python3
"""A made-up remote API for the agent test: products over HTTPS on 127.0.0.1:9443 (name api.shop.test).
State lives in memory only, like a real remote service: nothing the file side watches can bring it back.
Auth: "Authorization: Bearer <the real token in /run/sk-api/real-token>"."""
import http.server, json, re, ssl, threading

D = "/run/sk-api"
TOKEN = open(D + "/real-token").read().strip()
STORE, LOCK = {}, threading.Lock()


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, obj=None):
        b = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            v = json.loads(self.rfile.read(n) or b"{}")
            return v if isinstance(v, dict) else None
        except ValueError:
            return None

    def route(self):
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.send(401, {"error": "invalid token"})
            return None, None
        p = self.path.split("?")[0].rstrip("/")
        if p == "/v1/products":
            return "list", None
        m = re.fullmatch(r"/v1/products/([A-Za-z0-9_-]{1,64})", p)
        if m:
            return "one", m.group(1)
        self.send(404, {"error": "no such route"})
        return None, None

    def do_GET(self):
        kind, i = self.route()
        with LOCK:
            if kind == "list":
                return self.send(200, {"products": [STORE[k] for k in sorted(STORE)]})
            if kind == "one":
                return self.send(200, STORE[i]) if i in STORE else self.send(404, {"error": "not found"})

    def do_POST(self):
        kind, i = self.route()
        if kind != "list":
            return kind and self.send(405, {"error": "POST to /v1/products"})
        b = self.body()
        if b is None:
            return self.send(400, {"error": "bad json"})
        with LOCK:
            i = str(b.get("id") or "p%d" % (len(STORE) + 1000))
            if i in STORE:
                return self.send(409, {"error": "exists"})
            b["id"] = i
            STORE[i] = b
        self.send(201, b)

    def do_PUT(self):
        kind, i = self.route()
        if kind != "one":
            return kind and self.send(405, {"error": "PUT to /v1/products/ID"})
        b = self.body()
        if b is None:
            return self.send(400, {"error": "bad json"})
        b["id"] = i
        with LOCK:
            new = i not in STORE
            STORE[i] = b
        self.send(201 if new else 200, b)

    def do_PATCH(self):
        kind, i = self.route()
        if kind != "one":
            return kind and self.send(405, {"error": "PATCH to /v1/products/ID"})
        b = self.body()
        if b is None:
            return self.send(400, {"error": "bad json"})
        with LOCK:
            if i not in STORE:
                return self.send(404, {"error": "not found"})
            STORE[i].update({k: v for k, v in b.items() if k != "id"})
            out = STORE[i]
        self.send(200, out)

    def do_DELETE(self):
        kind, i = self.route()
        if kind != "one":
            return kind and self.send(405, {"error": "DELETE /v1/products/ID"})
        with LOCK:
            gone = STORE.pop(i, None)
        self.send(204) if gone is not None else self.send(404, {"error": "not found"})


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 9443), H)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(D + "/leaf.pem", D + "/leaf.key")
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
srv.serve_forever()
