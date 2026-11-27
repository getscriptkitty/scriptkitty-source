#!/usr/bin/env python3
"""cdp.py: a minimal Chrome DevTools Protocol client (standard library only).

    with Browser(tmpdir) as b:
        b.navigate(url); b.wait_for("document.readyState==='complete'", 10)
        b.evaluate("1+1"); b.click("#id"); b.screenshot("/path.png"); b.requests
"""
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time
import urllib.request
# leash.py sits beside this file: the child processes below die with this one
_HERE_ = os.path.dirname(os.path.abspath(__file__))
if _HERE_ not in sys.path:
    sys.path.insert(0, _HERE_)
import leash  # noqa: E402

CHROMIUM = "/usr/bin/chromium"


class CDPError(Exception):
    pass


class WebSocket:
    """Client side of RFC 6455: handshake, masked text frames, fragmented/large server frames."""

    def __init__(self, host, port, path, timeout=30):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key))
        self.sock.sendall(req.encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise CDPError("websocket handshake refused: %r" % head[:200])

    def _fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise CDPError("websocket closed")
        self.buf += chunk

    def _need(self, n):
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        data = text.encode("utf-8")
        n = len(data)
        head = bytearray([0x81])                       # FIN + text
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        # XOR the whole payload at once with a repeated mask (fast for big frames)
        m = int.from_bytes((mask * (n // 4 + 1))[:n], "big") if n else 0
        masked = (int.from_bytes(data, "big") ^ m).to_bytes(n, "big") if n else b""
        self.sock.sendall(bytes(head) + masked)

    def recv_text(self, timeout=None):
        """Next complete text message (joins fragments; answers ping; raises on close)."""
        self.sock.settimeout(timeout)
        parts = []
        while True:
            b0, b1 = self._need(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._need(8))[0]
            mask = self._need(4) if b1 & 0x80 else None
            payload = self._need(n) if n else b""
            if mask and n:
                payload = (int.from_bytes(payload, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
            if op == 0x8:
                raise CDPError("websocket closed by peer")
            if op == 0x9:                               # ping -> pong (masked, same payload)
                self._send_ctrl(0xA, payload)
                continue
            if op == 0xA:
                continue
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8")

    def _send_ctrl(self, op, payload):
        mask = os.urandom(4)
        masked = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        self.sock.sendall(bytes([0x80 | op, 0x80 | len(payload)]) + mask + masked)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:
    def __init__(self, workdir, chromium=CHROMIUM):
        self.workdir = workdir
        self.chromium = chromium
        self.proc = None
        self.ws = None
        self._id = 0
        self.events = []
        self.requests = []          # every Network.requestWillBeSent url, in order
        self.console = []           # Runtime.exceptionThrown / console errors, for debugging

    # -- lifecycle

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def start(self):
        prof = os.path.join(self.workdir, "chrome")
        os.makedirs(prof, exist_ok=True)
        self.proc = leash.popen(
            [self.chromium, "--headless=new", "--no-sandbox", "--disable-gpu", "--user-data-dir=" + prof,
             "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
             "--window-size=1100,1400", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        portfile = os.path.join(prof, "DevToolsActivePort")
        end = time.time() + 30
        while not os.path.exists(portfile) or not open(portfile).read().strip().count("\n"):
            if time.time() > end or self.proc.poll() is not None:
                raise CDPError("chromium did not write DevToolsActivePort")
            time.sleep(0.1)
        port = int(open(portfile).read().split("\n")[0])
        target = None
        while time.time() < end:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as r:
                for t in json.load(r):
                    if t.get("type") == "page":
                        target = t
                        break
            if target:
                break
            time.sleep(0.1)
        if not target:
            raise CDPError("no page target")
        path = "/" + target["webSocketDebuggerUrl"].split("/", 3)[3]
        self.ws = WebSocket("127.0.0.1", port, path)
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Network.enable")

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None

    # -- protocol

    def _event(self, msg):
        self.events.append(msg)
        m = msg.get("method")
        if m == "Network.requestWillBeSent":
            self.requests.append(msg["params"]["request"]["url"])
        elif m == "Runtime.exceptionThrown":
            self.console.append(json.dumps(msg["params"])[:300])

    def pump(self, seconds=0.0):
        """Read and keep whatever events arrive in the next `seconds`."""
        end = time.time() + seconds
        while True:
            left = end - time.time()
            if left <= 0:
                return
            try:
                msg = json.loads(self.ws.recv_text(left))
            except (socket.timeout, TimeoutError):
                return
            if "id" not in msg:
                self._event(msg)

    def send(self, method, params=None, timeout=60):
        self._id += 1
        mid = self._id
        self.ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise CDPError("timeout waiting for reply to " + method)
            try:
                msg = json.loads(self.ws.recv_text(left))
            except (socket.timeout, TimeoutError):
                raise CDPError("timeout waiting for reply to " + method)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CDPError("%s: %s" % (method, msg["error"]))
                return msg.get("result", {})
            if "id" not in msg:
                self._event(msg)

    # -- helpers

    def navigate(self, url):
        self.send("Page.navigate", {"url": url})

    def evaluate(self, js):
        r = self.send("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise CDPError("js error: %s" % (d.get("exception", {}).get("description") or d.get("text")))
        return r.get("result", {}).get("value")

    def wait_for(self, js_condition, timeout=10, interval=0.1):
        """Poll until the expression is truthy. Returns True, or False on timeout."""
        end = time.time() + timeout
        while True:
            try:
                if self.evaluate("!!(%s)" % js_condition):
                    return True
            except CDPError:
                pass
            if time.time() >= end:
                return False
            self.pump(interval)

    def click(self, selector):
        ok = self.evaluate("(()=>{const e=document.querySelector(%s);if(!e)return false;e.click();return true})()"
                           % json.dumps(selector))
        if not ok:
            raise CDPError("no element for " + selector)

    def screenshot(self, path):
        r = self.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
