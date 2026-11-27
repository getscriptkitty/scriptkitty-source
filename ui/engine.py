#!/usr/bin/env python3
"""ui/engine.py: talk to the engine's socket. One JSON line out, one JSON line back.

The same framing `sk` uses (skd/cli.py call()). The engine reads who is asking from the socket
itself, so a request sent from here has exactly the rights of the user this runs as.
"""

import json
import os
import socket
import sys
import time

# macOS has no /run: its service listens in /var/run. SK_SOCK still wins on both.
DEFAULT_SOCK = "/var/run/scriptkitty.sock" if sys.platform == "darwin" else "/run/scriptkitty.sock"
PLATFORM = sys.platform                          # a check may set another
TIMEOUTS = {"undo": 3610.0, "back": 3610.0}      # the engine gives these up to an hour


# ---------------------------------------------------------------- a timing trace, off unless asked for (run 22)
# The window's side of skd/win.py's trace: when the go-back is pressed, when each ask is left for the service, when its
# answer is seen; and every second the stacks of the window's threads that are inside its own code. On when SK_TRACE_UI
# names a file, or when `trace-ui.on` is in the folder the server passes (%LOCALAPPDATA%\ScriptKitty: the person's own),
# then written to trace-ui.jsonl beside it.
_UT = {"fh": None, "lock": None}


def trace(_ev, **kv):
    fh = _UT["fh"]
    if fh is None:
        return
    kv["w"], kv["t"], kv["th"] = _ev, round(time.time(), 3), __import__("threading").current_thread().name
    try:
        with _UT["lock"]:
            fh.write(json.dumps(kv, default=str) + "\n")
    except Exception:          # a trace must never stop the thing it watches
        pass


def trace_start(folder):
    import threading
    path = os.environ.get("SK_TRACE_UI") or None
    if not path and folder and os.path.exists(os.path.join(folder, "trace-ui.on")):
        path = os.path.join(folder, "trace-ui.jsonl")
    if not path or _UT["fh"] is not None:
        return None
    try:
        _UT["fh"], _UT["lock"] = open(path, "a", encoding="utf-8", buffering=1), threading.Lock()
    except OSError:
        return None
    threading.Thread(target=_ui_sampler, daemon=True, name="sk-ui-trace").start()
    trace("start", pid=os.getpid())
    return path


def _ui_sampler():
    import threading
    me = threading.get_ident()
    names = {t.ident: t.name for t in threading.enumerate()}
    while _UT["fh"] is not None:
        time.sleep(1.0)
        try:
            names.update({t.ident: t.name for t in threading.enumerate()})
            for ident, fr in sys._current_frames().items():
                if ident == me:
                    continue
                st, ours = [], False
                while fr is not None and len(st) < 14:
                    fn = os.path.basename(fr.f_code.co_filename)
                    ours = ours or fn in ("server.py", "engine.py", "words.py", "moments.py")
                    st.append("%s:%s:%d" % (fn, fr.f_code.co_name, fr.f_lineno))
                    fr = fr.f_back
                if ours and "serve_forever" not in st[0]:
                    trace("sample", thread=names.get(ident), s=st)
        except Exception:
            pass


class Unreachable(Exception):
    """The service could not be asked: no socket, refused, cut off, or no answer in time."""


def sock_path():
    return os.environ.get("SK_SOCK") or DEFAULT_SOCK


# ---------------------------------------------------------------- Windows: a folder instead of a socket
#
# The Windows service (skd/win.py serve) runs as SYSTEM and cannot be dialled by a person's program. It keeps, per
# person, <state>\users\<SID>\view.json (the `status` and `list` answers, only that person's own changes) and
# reads asks from <that>\ask\, answering in <that>\answers\. Only `status`, `list`, `undo`, `mark` and `back` exist
# there (`held` and `show` are answered from the view).

WIN_STALE = 30.0           # a view older than this means the service is not running
WIN_READ_MAX = 16 << 20
WIN_BEHIND = 20.0           # a view this old is shown, with status.view_behind set (words.BEHIND_AFTER says it)
_sid = None


def win_sid():
    """The SID of the person running this, from `whoami /user`. Cached."""
    global _sid
    if _sid:
        return _sid
    import csv
    import subprocess
    try:
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20).stdout
        row = next(csv.reader(out.strip().splitlines()[:1]))
        sid = row[1].strip()
    except (OSError, ValueError, StopIteration, IndexError, subprocess.SubprocessError):
        raise Unreachable("this program could not tell which Windows user it is running as") from None
    if not sid.startswith("S-1-"):
        raise Unreachable("this program could not tell which Windows user it is running as")
    _sid = sid
    return sid


def win_dir():
    """The folder the service keeps for this person. SK_WIN_DIR names it directly (checks, odd installs)."""
    d = os.environ.get("SK_WIN_DIR")
    if d:
        return d
    base = os.environ.get("SK_STATE") or os.path.join(os.environ.get("ProgramData", "C:\\ProgramData"), "ScriptKitty")
    return os.path.join(base, "users", win_sid())


def _read_json(path, cap):
    try:
        with open(path, "rb") as f:
            data = f.read(cap + 1)
    except OSError as e:
        raise Unreachable(str(e)) from None
    if len(data) > cap:
        raise Unreachable("the service wrote something too large to be an answer")
    try:
        j = json.loads(data.decode("utf-8"))
    except ValueError:
        raise Unreachable("the service wrote something that is not an answer") from None
    if not isinstance(j, dict):
        raise Unreachable("the service wrote something that is not an answer")
    return j


_LAST_GOOD = {}                # folder -> the last view that was read whole and fresh (n23)


def _alive(d):
    """True when the service says it is running: skd/win.py writes `alive.json` (just the time) every time it tries to write the
    view, in a file of its own that nobody else holds open. A view that cannot be written or read does not say the service is
    gone; only a silent service does."""
    try:
        t = _read_json(os.path.join(d, "alive.json"), 4096).get("t")
    except Unreachable:
        return False
    return isinstance(t, (int, float)) and not isinstance(t, bool) and abs(time.time() - t) <= WIN_STALE


def _behind(v, secs):
    v = dict(v)
    st = dict(v.get("status") if isinstance(v.get("status"), dict) else {})
    st["view_behind"] = round(max(0.0, secs), 1)
    v["status"] = st
    return v


def win_view():
    """The current view. When view.json cannot be read now (another program holds it open) or is old because the service
    cannot write it, but the service still answers (alive.json is fresh), the last good view is returned with
    status.view_behind = how many seconds old it is (n23, real run 12: 34 s of "Can't reach" during a 60 s hold, though the
    service answered the Undo). Unreachable only when the service itself is silent, or when there is no view at all to show."""
    d = win_dir()
    if not os.path.isdir(d):
        raise Unreachable("ScriptKitty's service has made no folder for this user yet: it is not running")
    try:
        v = _read_json(os.path.join(d, "view.json"), WIN_READ_MAX)
    except Unreachable:
        last = _LAST_GOOD.get(d)
        if last is not None and _alive(d):
            return _behind(last, time.time() - last.get("t", 0))
        raise
    t = v.get("t")
    if not isinstance(t, (int, float)) or abs(time.time() - t) > WIN_STALE:
        if isinstance(t, (int, float)) and not isinstance(t, bool) and _alive(d):
            return _behind(v, time.time() - t)
        raise Unreachable("ScriptKitty's service has not updated its view for over %d seconds: it is not running" % WIN_STALE)
    _LAST_GOOD[d] = v
    if time.time() - t >= WIN_BEHIND:         # readable, not rewritten for a while: the window may say it is a little behind
        return _behind(v, time.time() - t)
    return v


def _newest_first_limit(groups, limit):
    """The last `limit` groups, but the system's own churn (moments.quiet_of) never pushes a change of the person's
    out of them. Found on the real Windows run (2026-11-15): Edge starting wrote 661 AppData groups in 30 seconds, so
    the notebook's last 200 groups began after the wreck made a minute earlier and it listed one big change, not
    two. The person's own changes get the whole `limit`; the churn gets what is left over, newest first, and the
    answer stays in time order."""
    import moments
    own = [g for g in groups if not moments.quiet_of(g)]
    keep = own[-limit:]
    room = limit - len(keep)
    if room > 0:
        quiet = [g for g in groups if moments.quiet_of(g)]
        keep += quiet[-room:]
    ids = {id(g) for g in keep}
    return [g for g in groups if id(g) in ids]


def win_call(req, timeout=None):
    cmd = req.get("cmd")
    if cmd == "status":
        st = win_view().get("status")
        if not isinstance(st, dict):
            raise Unreachable("the service's view holds no status")
        return dict(st)
    if cmd == "list":
        lst = win_view().get("list")
        groups = lst.get("groups") if isinstance(lst, dict) else None
        if not isinstance(groups, list):
            raise Unreachable("the service's view holds no list")
        groups = [g for g in groups if isinstance(g, dict)]
        since = req.get("since") or 0
        groups = [g for g in groups if (g.get("t1") or 0) >= since]
        if not req.get("all"):
            groups = [g for g in groups if g.get("destructive") and not g.get("by_sk")]
        limit = req.get("limit", 30)
        if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
            groups = _newest_first_limit(groups, limit)
        return {"ok": True, "groups": groups}
    if cmd in ("undo", "mark", "back"):
        return _win_ask(req, timeout)
    if cmd == "held":           # nothing is ever held on Windows: the watcher reports after the fact
        win_view()
        return {"ok": True, "held": []}
    if cmd == "show":           # one diary line is one change on Windows: its line is in the view already
        lst = win_view().get("list")
        for g in (lst.get("groups") if isinstance(lst, dict) else None) or []:
            if isinstance(g, dict) and g.get("id") == req.get("id"):
                if isinstance(g.get("cloud"), list) and g["cloud"]:     # a cloud line: its words, no path field
                    entries = []
                    for c in g["cloud"][:20]:                     # a burst of one person's calls: one entry each
                        c = c if isinstance(c, dict) else {}
                        what = "an agent %s something on %s%s" % (c.get("verb"), c.get("host"),
                                                                  (": " + c["path"]) if c.get("path") else "")
                        entries.append({"n": g["id"], "t": g.get("t1"), "op": "adapter", "what": what})
                    return {"ok": True, "entries": entries}
                op = next(iter(g.get("counts") or {"change": 1}))
                return {"ok": True, "entries": [{"n": g["id"], "t": g.get("t1"), "op": op, "path": g.get("where")}]}
        return {"ok": False, "say": "That change is no longer in the last day's list."}
    raise Unreachable("ScriptKitty for Windows answers only status, list, undo, mark and back from the window")


def _win_ask(req, timeout):
    """undo, mark and back: an ask file in <dir>\\ask\\, the service's answer in <dir>\\answers\\. The service
    checks every field again; only what each command takes is passed on."""
    import secrets
    cmd = req.get("cmd")
    body = {"cmd": cmd}
    if cmd == "undo":
        n = req.get("id")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise Unreachable("an undo needs the number of a change")
        body["id"] = n
    elif cmd == "back":
        for key in ("t", "mark", "only"):
            if req.get(key) is not None:
                body[key] = req[key]
        if req.get("dry") is True:
            body["dry"] = True            # the preview: the service plans the go-back and writes nothing (row 13)
        if isinstance(req.get("promise"), str) and len(req["promise"]) <= 60000:
            body["promise"] = req["promise"]  # the preview's promise: the go-back says where it differs
    t0 = time.time()
    win_view()                                    # the service must be there to ask it
    d = win_dir()
    trace("ask-view", cmd=cmd, secs=round(time.time() - t0, 3))
    askd, ans = os.path.join(d, "ask"), os.path.join(d, "answers")
    ask_id = secrets.token_hex(16)
    body["ask"] = ask_id
    tmp, final = os.path.join(askd, ".tmp-" + ask_id), os.path.join(askd, ask_id + ".json")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f)
        os.replace(tmp, final)
    except (OSError, ValueError) as e:
        raise Unreachable("the ask could not be left for the service: %s" % (getattr(e, "strerror", None) or e.__class__.__name__)) from None
    want = os.path.join(ans, ask_id + ".json")
    trace("ask-left", cmd=cmd, ask=ask_id[:8])
    end = time.time() + min(timeout or TIMEOUTS.get(cmd, 60.0), 600.0)
    while time.time() < end:
        if os.path.exists(want):
            trace("ask-answered", cmd=cmd, ask=ask_id[:8], secs=round(time.time() - t0, 3))
            try:
                return _read_json(want, 1 << 20)
            except Unreachable:
                time.sleep(0.2)               # half-written is not possible (it is renamed in), but be patient once
                return _read_json(want, 1 << 20)
        time.sleep(0.25)
    for p in (final, tmp):                    # nobody took it: take it back rather than leave it to run later
        try:
            os.remove(p)
        except OSError:
            pass
    raise Unreachable("the service did not answer in time")


def call(req, timeout=None, path=None):
    """Send one request, return the answer as a dict. Raises Unreachable."""
    if PLATFORM == "win32":
        return win_call(req, timeout)
    timeout = timeout or TIMEOUTS.get(req.get("cmd"), 600.0)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(10.0)
        try:
            s.connect(path or sock_path())
        except OSError as e:
            raise Unreachable(str(e)) from None
        s.settimeout(timeout)
        try:
            s.sendall((json.dumps(req) + "\n").encode())
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(1 << 16)
                if not chunk:
                    break
                buf += chunk
        except OSError as e:
            raise Unreachable(str(e)) from None
    finally:
        s.close()
    line = buf.split(b"\n", 1)[0]
    if not line.strip():
        raise Unreachable("the service closed the line without an answer")
    try:
        answer = json.loads(line)
    except ValueError:
        raise Unreachable("the service sent something that is not an answer") from None
    if not isinstance(answer, dict):
        raise Unreachable("the service sent something that is not an answer")
    return answer


def ask(req, timeout=None):
    """Like call(), but an unreachable service comes back as None instead of raising."""
    try:
        return call(req, timeout)
    except Unreachable:
        return None
