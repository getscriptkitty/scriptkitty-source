#!/usr/bin/env python3
"""ui/server.py: the window's own small server. Runs as the logged-in user, for that user only.

It listens on this machine alone (127.0.0.1, a port the system picks) and every address it
answers starts with a secret made new at each start, so another user of the machine, or a web
page open in a browser, cannot ask it anything. The address is written to a file only the user
can read (see url_file()); it is never put on a command line.

It adds no power. Every undo and go-back it sends is the same request `sk` sends, over the same
socket, as the same user, so the engine's rule on who may undo what holds unchanged. Anything
that needs root (`free`, letting a held change through) is handed to the system's password
prompt each time (pkexec running `sk`); no right is stored here.

    python3 ui/server.py [--port N] [--web DIR]      then read the address from url_file()
"""

import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cat                    # noqa: E402
import engine                 # noqa: E402
import words                  # noqa: E402
import moments                # noqa: E402

MAX_BODY = 64 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".json": "application/json", ".woff2": "font/woff2", ".ttf": "font/ttf", ".txt": "text/plain; charset=utf-8"}
# The page may load from this server and nowhere else; the browser enforces it too.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SK_BIN = "/usr/local/bin/sk"

# Fixed for this version (there are no window preferences).
POLL_SECONDS = 2
LIST_LIMIT = 200
WATCHING_SECONDS = 60
FOLD_MINOR = True
PREVIEW_LIMIT = 2000


def app_dir():
    """Where the window keeps its own small files when the system has no runtime or state folder of the
    XDG kind: %LOCALAPPDATA%\\ScriptKitty on Windows (the person's own, private by default), and
    ~/Library/Application Support/ScriptKitty on macOS. Linux does not use this."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    else:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    return os.path.join(base, "ScriptKitty")


def run_dir():
    if sys.platform in ("win32", "darwin"):
        d = os.path.join(app_dir(), "window")
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
        return d
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.path.isdir(base):
        base = os.path.join(os.path.expanduser("~"), ".cache")
    d = os.path.join(base, "scriptkitty-window")
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def url_file():
    """Where the running server's address is written (mode 0600, in a folder only the user opens)."""
    return os.path.join(run_dir(), "url")


def first_open():
    """True once per user: the first time the window opens, it shows the first minute instead of the room.
    The mark is a small empty file; removing it shows the first minute again.
    Linux only for now: the first minute (ui/firstminute.py) reads /proc and the passwd database, so on Windows and
    macOS the window opens straight on the room."""
    if sys.platform in ("win32", "darwin"):
        return False
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    mark = os.path.join(base, "scriptkitty", "first-minute-seen")
    if os.path.exists(mark):
        return False
    try:
        os.makedirs(os.path.dirname(mark), mode=0o700, exist_ok=True)
        open(mark, "a").close()
    except OSError:
        return False
    return True


# ---------------------------------------------------------------- what the page can ask for


class App:
    def __init__(self, web):
        self.web = os.path.realpath(web)
        self.secret = secrets.token_urlsafe(32)
        self.base = "/s/%s/" % self.secret
        self.port = 0
        self.busy = threading.Lock()         # one undo or go-back at a time
        self.clock = time.time               # the room's clock; ui/dev/room_demo.py sets another for a replayed day
        self.last_seen = time.time()         # the last request that carried the secret (a window that serves itself stays while it is used)
        self.down_since = None               # when the service first went without answering (None while it answers)
        self.down_tries = 0                  # how many asks in a row got no answer
        self.last_look = None                # the cat's look the last time the service answered
        self._reach_lock = threading.Lock()

    def reach_clock(self, reach, now):
        """-> (down_for, tries): how long and over how many asks the service has not answered, (None, 0) while it does.
        One failed ask is a pause (the service is busy or restarting and keeps working); words.no_reach decides when
        a long silence is said as an alarm. The first answer after a silence clears it: the room goes back by itself."""
        with self._reach_lock:
            if reach:
                self.down_since, self.down_tries = None, 0
                return None, 0
            if self.down_since is None:
                self.down_since, self.down_tries = now, 0
            self.down_tries += 1
            return now - self.down_since, self.down_tries

    # -- reading

    def state(self, raw=False):
        now = time.time()
        st = engine.ask({"cmd": "status"}, 20)
        reach = st is not None
        lst = engine.ask({"cmd": "list", "all": True, "limit": LIST_LIMIT}, 60) if reach else None
        held = engine.ask({"cmd": "held"}, 20) if reach else None
        if isinstance(held, dict):
            held = dict(held, held=_narrow(held.get("held")))
        if isinstance(st, dict):
            st = dict(st, held=_narrow(st.get("held")))
        cat.WATCHING_SECONDS = WATCHING_SECONDS
        cut = bool(lst and lst.get("ok") and len(lst.get("groups") or []) >= LIST_LIMIT)
        down_for, tries = self.reach_clock(reach and isinstance(st, dict) and bool(st.get("ok")), now)
        out = words.window(st, lst, held, now, reach=reach, fold=FOLD_MINOR, cut=cut, down_for=down_for, tries=tries,
                           platform=sys.platform)
        if out["reach"]:
            self.last_look = out["cat"]["look"]
        elif self.last_look and out["tone"] == "wait":
            # a pause is not a verdict: the cat keeps the look it had until the silence is long
            out["cat"]["look"], out["cat"]["title"] = self.last_look, cat.TITLES[self.last_look]
        out["poll_seconds"] = POLL_SECONDS
        out["busy"] = self.busy.locked()
        _fix_for_platform(out)
        if raw:
            out["raw"] = {"status": st, "list": lst, "held": held}
        return out

    def room(self):
        """The last 24 hours for the room: moments on the thread, each with its one line. Reads only."""
        now = self.clock()
        st = engine.ask({"cmd": "status"}, 20)
        reach = st is not None
        lst = engine.ask({"cmd": "list", "all": True, "since": now - moments.DAY, "limit": PREVIEW_LIMIT}, 60) if reach else None
        head = None
        down_for, tries = self.reach_clock(reach and isinstance(st, dict) and bool(st.get("ok")), time.time())
        if not reach or not (isinstance(st, dict) and st.get("watching")):
            head = words.headline(st if isinstance(st, dict) else {}, [], [], now, reach=reach, down_for=down_for,
                                  tries=tries, platform=sys.platform)
            short = head.get("short") if isinstance(head, dict) else None
            head = head.get("sentence") if isinstance(head, dict) and "sentence" in head else head
            if short and isinstance(head, dict):
                head = dict(head, short=short)
        elif isinstance(st, dict) and isinstance(st.get("no_snapshots"), dict):
            # a standing line: this Mac refuses snapshots, so edits inside files cannot be undone (exam 21 Nov, finding 2)
            head = {"text": words.one_line(st["no_snapshots"].get("say") or ""), "from": ["no_snapshots.say"],
                    "short": words.ROOM_SHORT["no_snapshots"]}
        elif isinstance(st, dict) and st.get("cleared"):
            # a standing line: Windows removed some of the old copies by itself (the room has one place for such a line)
            c = sorted((x for x in words.cleared_notices(st, now) if x.get("short")), key=lambda x: x.get("kind") != "skipped")   # only Windows' own copies gone: no room line
            if c:
                head = {"text": c[0]["text"], "from": c[0]["from"], "short": c[0]["short"]}
        out = moments.model(lst, now, reach=reach, headline=head)
        out["busy"] = self.busy.locked()
        out["poll_seconds"] = POLL_SECONDS
        return out

    def first(self):
        """The first minute: what is watched on this machine and what is not. Reads only."""
        if sys.platform == "win32":
            return {"ok": False, "say": "The first-minute look is not on Windows yet. ScriptKitty keeps the changes made under C:\\Users. Other drives are not kept unless an administrator adds them."}
        import firstminute
        st = engine.ask({"cmd": "status"}, 20)
        return firstminute.scan(st if isinstance(st, dict) else None)

    def show(self, gid):
        r = engine.ask({"cmd": "show", "id": gid, "limit": 200}, 60)
        if r is None:
            return {"ok": False, "sentence": words.S("ScriptKitty's service cannot be reached right now.", "(no answer)")}
        return words.show_words(r)

    def preview(self, t, only=None):
        """What a go-back to time t would do.  The engine tries the go-back with nothing written (`back` with
        `dry`, row 13) and the words say its plan: what is put back, what is not and why.  An engine that cannot
        try it (an older service) gets the old count of what was recorded, said as a count and not as a promise."""
        now = time.time()
        self.promise = None
        req = {"cmd": "back", "t": t, "dry": True}
        if only:
            req["only"] = only
        # Asked only of a service that says it can (status `dry_back`): a service from before row 13 would take a
        # `back` with `dry` for the go-back itself.
        engine.trace("preview-asked", t=t)
        st = engine.ask({"cmd": "status"}, 20)
        engine.trace("preview-status")
        if isinstance(st, dict) and st.get("watching") is False:
            # real Mac run 22: in the service's first look its go-back is refused and what changed waits in
            # its queue, so the old count below said "I recorded no change since 16:09, so there is nothing to put back"
            # with 5 places changed.  Say what is so instead.
            return {"ok": False, "sentence": words.S(
                "ScriptKitty is still taking its first look at your files. What changed since it started is not all "
                "written down yet, so it cannot say what a go-back would do. Try again in a minute.", "watching")}
        d = engine.ask(req, 120) if isinstance(st, dict) and st.get("dry_back") is True else None
        if isinstance(d, dict) and d.get("ok") is False and isinstance(d.get("behind"), (int, float)):
            # finding M1 (and the Windows diary gap): the service has not written down yet what it heard before the
            # press, so the old count below would say "nothing to put back" over changes still in its queue
            return {"ok": False, "sentence": words.S(words.one_line(str(d.get("say") or ""), 600)
                                                     or "ScriptKitty is still writing down changes. Try again in a minute.",
                                                     "behind")}
        if isinstance(d, dict) and d.get("dry") is True:
            # the preview's promise (row 13): the next go-back to this time carries it, and the engine says
            # where that go-back did not do what this preview said.  One press per preview.
            self.promise = (t, only, d["promise"]) if isinstance(d.get("promise"), str) else None
            return {"ok": True, "t": t, "preview": words.back_plan(d, t, now, only)}
        r = engine.ask({"cmd": "list", "all": True, "since": t, "limit": PREVIEW_LIMIT}, 60)
        if r is None or not isinstance(r, dict) or not r.get("ok", True):
            return {"ok": False, "sentence": words.S("ScriptKitty's service cannot be reached right now.", "(no answer)")}
        groups = r.get("groups") or []
        return {"ok": True, "t": t,
                "preview": words.back_preview(groups, t, now, only, full=len(groups) < PREVIEW_LIMIT,
                                             leave_system=(engine.PLATFORM == "win32"))}

    # -- undoing: the same requests `sk undo N` and `sk back T` send

    def _down(self, kind):
        return words.report({"ok": False, "say": "ScriptKitty's service cannot be reached right now. Nothing was changed."}, kind)

    def undo(self, gid, raw=False):
        if not self.busy.acquire(blocking=False):
            return words.report({"ok": False, "say": "Another undo is still running. Try again when it has finished."})
        try:
            r = engine.ask({"cmd": "undo", "id": gid})
            out = self._down("undo") if r is None else words.report(r, "undo", request={"cmd": "undo", "id": gid})
            if raw:
                out["raw"] = r
            return out
        finally:
            self.busy.release()

    def back(self, t=None, mark=None, only=None, raw=False):
        """Takes a bookmark of how things are now, then goes back."""
        if not self.busy.acquire(blocking=False):
            return words.report({"ok": False, "say": "Another undo is still running. Try again when it has finished."}, "back")
        try:
            engine.trace("back-pressed", mark=mark, t=t)
            m = engine.ask({"cmd": "mark"}, 60)
            engine.trace("back-marked", ok=bool(m and m.get("ok")))
            if m is None:
                return self._down("back")
            if not m.get("ok") or not m.get("mark"):
                return words.report({"ok": False, "say": words.one_line(
                    m.get("say") or "A bookmark could not be taken first, so nothing was changed.", 600)}, "back")
            req = {"cmd": "back"}
            if mark is not None:
                req["mark"] = mark
            else:
                req["t"] = t
            if only:
                req["only"] = only
            pv, self.promise = getattr(self, "promise", None), None
            if pv and (only or None) == (pv[1] or None) and (mark is not None or t == pv[0]):
                req["promise"] = pv[2]      # the engine checks it is for this go-back's time (a bookmark's too)
            r = engine.ask(req)
            engine.trace("back-answered", ok=bool(r and r.get("ok")))
            out = self._down("back") if r is None else words.report(r, "back", before_mark=m["mark"], request=req)
            if isinstance(m.get("late"), str) and isinstance(out.get("before"), dict):
                # the bookmark was taken while the service was still behind (skd/mac.py Views.mark): said with it
                sen = out["before"]["sentence"]
                sen["text"] += " " + words.one_line(m["late"], 600)
                sen["from"].append("late")
            if raw:
                out["raw"] = {"mark": m, "back": r}
            engine.trace("back-said")
            return out
        finally:
            self.busy.release()

    # -- things only root may do: through the system's password prompt, every time

    def admin(self, body):
        do = body.get("do")
        if sys.platform == "win32":
            return _said(False, "Letting a held change through, and letting go of old copies, are not part of "
                                "ScriptKitty for Windows. Nothing is ever held there, and old copies go by themselves "
                                "after the keep time.")
        if do == "release":
            if not isinstance(body.get("id"), int) or body["id"] < 0:
                return _said(False, "Which held change?")
            args = ["release", str(body["id"])]
        elif do == "free":
            path = body.get("path")
            if (not isinstance(path, str) or not path.startswith("/") or "\0" in path or "\n" in path
                    or len(path) > 4096 or os.path.normpath(path) == "/"):
                return _said(False, "Give a full path that starts with /.")
            args = ["free", os.path.normpath(path)]
        else:
            return _said(False, "The window does not know that action.")
        elevate = shutil.which("pkexec", path="/usr/bin:/bin:/usr/sbin:/sbin")
        typed = "sudo sk " + " ".join(args)
        if not elevate:
            return _said(False, "This needs the system's password prompt, and this machine has none the window can use. "
                                "In a terminal: " + typed, typed=typed)
        try:
            p = subprocess.run([elevate, SK_BIN] + args + ["--json"],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=600, text=True)
        except subprocess.TimeoutExpired:
            return _said(False, "The password prompt was left open too long. Nothing was changed.", typed=typed)
        except OSError:
            return _said(False, "The password prompt could not be started. In a terminal: " + typed, typed=typed)
        reply = None
        for ln in (p.stdout or "").splitlines():
            try:
                reply = json.loads(ln)
                break
            except ValueError:
                continue
        if not isinstance(reply, dict):
            if p.returncode == 126:
                return _said(False, "The password prompt was closed or the password was refused. Nothing was changed.", typed=typed)
            if p.returncode == 127:
                return _said(False, "No password prompt could be shown here. In a terminal: " + typed, typed=typed)
            return _said(False, "That did not work. In a terminal: " + typed, typed=typed)
        if not reply.get("ok"):
            return _said(False, words.one_line(reply.get("say") or "That did not work.", 600), "say", typed=typed)
        if do == "free":
            return _said(True, "Let go of %s kept for %s. That freed %s. %s can no longer be brought back." % (
                words.plural(reply.get("freed"), "old copy", "old copies"), args[-1], words.hsize(reply.get("bytes")),
                "It" if reply.get("freed") == 1 else "They"), "freed", "bytes")
        if reply.get("say"):
            return _said(True, words.one_line(reply["say"], 600), "say")
        return _said(True, "Let it through.", "ok")


def _fix_for_platform(out):
    """The words say how to start the service for the machine they are on (words.restart_fix); this says it again for
    an answer built with another platform's fix line."""
    fix = out.get("fix")
    if isinstance(fix, dict) and fix.get("command"):
        fix.update(words.restart_fix(sys.platform))


def _can_list(path):
    """True when this user can list the folder the path is in (so could have seen the name by hand)."""
    try:
        return os.access(os.path.dirname(str(path)) or "/", os.R_OK | os.X_OK)
    except (OSError, ValueError):
        return False


def _narrow(items):
    """`held` is not narrowed by the engine yet: a name in a folder this user cannot
    list is taken out here, and the words then say "a folder you cannot open"."""
    out = []
    for x in items or []:
        if isinstance(x, dict) and x.get("path") and not _can_list(x["path"]):
            x = dict(x, path=None)
        out.append(x)
    return out


def _said(ok, text, *frm, typed=None):
    out = {"ok": ok, "sentence": words.S(text, *frm)}
    if typed:
        out["typed"] = typed
    return out


# ---------------------------------------------------------------- http


class Handler(BaseHTTPRequestHandler):
    server_version = "sk-window"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    app = None

    def log_message(self, *a):            # the address holds the secret: nothing is logged
        pass

    def _send(self, code, body=b"", ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _inside(self):
        """The part of the address after the secret, or None if this request is not ours."""
        app = self.app
        host = (self.headers.get("Host") or "").lower()
        if host not in ("127.0.0.1:%d" % app.port, "localhost:%d" % app.port):
            return None
        path = urlsplit(self.path).path
        parts = path.split("/", 3)
        if len(parts) < 4 or parts[1] != "s" or not hmac.compare_digest(parts[2].encode(), app.secret.encode()):
            return None
        app.last_seen = time.time()
        return parts[3]

    def do_GET(self):
        rest = self._inside()
        if rest is None:
            return self._send(404, b"", "text/plain")
        q = parse_qs(urlsplit(self.path).query)
        raw = q.get("raw") == ["1"]
        app = self.app
        try:
            if rest == "api/state":
                return self._send(200, app.state(raw))
            if rest == "api/room":
                return self._send(200, app.room())
            if rest == "api/show":
                return self._send(200, app.show(int(q.get("id", ["-1"])[0])))
            if rest == "api/first":
                return self._send(200, app.first())
            if rest.startswith("api/"):
                return self._send(404, {"ok": False})
        except ValueError:
            return self._send(400, {"ok": False})
        if not rest and self.command == "GET" and first_open():
            self.send_response(302)                   # the very first open shows the first minute, once
            self.send_header("Location", "notes.html#first")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        return self._static(rest or "room.html")      # the window opens the room

    do_HEAD = do_GET

    def _static(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)?", name):
            return self._send(404, b"", "text/plain")
        path = os.path.realpath(os.path.join(self.app.web, name))
        ext = os.path.splitext(path)[1].lower()
        if not path.startswith(self.app.web + os.sep) or ext not in TYPES or not os.path.isfile(path):
            return self._send(404, b"", "text/plain")
        with open(path, "rb") as f:
            return self._send(200, f.read(), TYPES[ext])

    def do_POST(self):
        engine.trace("post", path=str(self.path).rsplit("/", 1)[-1][:20])
        rest = self._inside()
        app = self.app
        if rest is None:
            return self._send(404, b"", "text/plain")
        origin = self.headers.get("Origin")
        if origin and origin not in ("http://127.0.0.1:%d" % app.port, "http://localhost:%d" % app.port):
            return self._send(403, {"ok": False})
        if self.headers.get("X-SK-Window") != "1" or "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._send(403, {"ok": False})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_BODY:
                return self._send(413, {"ok": False})
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, {"ok": False})
        raw = body.get("raw") is True
        if rest == "api/undo":
            if not isinstance(body.get("id"), int):
                return self._send(400, {"ok": False})
            return self._send(200, app.undo(body["id"], raw))
        if rest == "api/back":
            t, mark, only = body.get("t"), body.get("mark"), body.get("only")
            if isinstance(body.get("ago"), (int, float)) and body["ago"] > 0:
                t = time.time() - float(body["ago"])
            if mark is not None and not isinstance(mark, int):
                return self._send(400, {"ok": False})
            if mark is None and not (isinstance(t, (int, float)) and t > 0):
                return self._send(400, {"ok": False})
            if only is not None and not (isinstance(only, str) and only.startswith("/") and "\0" not in only and len(only) <= 4096):
                return self._send(400, {"ok": False})
            return self._send(200, app.back(t, mark, only or None, raw))
        if rest == "api/preview":
            t, only = body.get("t"), body.get("only")
            if isinstance(body.get("ago"), (int, float)) and not isinstance(body.get("ago"), bool) and body["ago"] > 0:
                t = time.time() - float(body["ago"])
            if isinstance(t, bool) or not (isinstance(t, (int, float)) and t > 0):
                return self._send(400, {"ok": False})
            if only is not None and not (isinstance(only, str) and only.startswith("/") and "\0" not in only and len(only) <= 4096):
                return self._send(400, {"ok": False})
            return self._send(200, app.preview(float(t), only or None))
        if rest == "api/admin":
            return self._send(200, app.admin(body))
        return self._send(404, {"ok": False})


def serve(port=0, web=None):
    """Start the server. Returns (httpd, app, url). The caller runs httpd.serve_forever()."""
    try:
        engine.trace_start(app_dir() if sys.platform in ("win32", "darwin") else None)   # run 22: off unless asked for
    except OSError:
        pass
    app = App(web or os.path.join(HERE, "web"))
    handler = type("H", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    app.port = httpd.server_address[1]
    url = "http://127.0.0.1:%d%s" % (app.port, app.base)
    path = url_file()
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(url + "\n")
    os.replace(path + ".new", path)
    return httpd, app, url


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="The window's local server.")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--web", help="folder that holds the page (default: web/ beside this file)")
    a = p.parse_args(argv)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Run the window as yourself, not as root. It asks for the password when something needs it.", file=sys.stderr)
        return 2
    httpd, app, url = serve(a.port, a.web)
    print("The window is being served on this machine only. Its address is in " + url_file(), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            os.unlink(url_file())
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
