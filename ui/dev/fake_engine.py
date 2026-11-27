#!/usr/bin/env python3
"""Fake ScriptKitty engine: replays canned answers from a scenario folder.

Same framing as the real engine (ENGINE-API.md section 1): one JSON object and
a newline in, one JSON object and a newline out, then close.
"""
import argparse, copy, glob, json, os, signal, socket, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
TIME_KEYS = {"t", "t0", "t1", "since", "oldest", "from", "to", "gaps"}
DENIED = {"ok": False, "denied": True, "say": "This needs sudo."}
NO_CHANGE = {"ok": False, "say": "There is no change with that number."}
DENY_CMDS = {"release", "protect", "forget", "free", "expire", "dump"}


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def convert(v, now, in_time=False):
    """Replace numbers <= 0 under time keys by now + value."""
    if isinstance(v, dict):
        return {k: convert(x, now, k in TIME_KEYS) for k, x in v.items()}
    if isinstance(v, list):
        return [convert(x, now, in_time) for x in v]
    if in_time and is_num(v) and v <= 0:
        return now + v
    return v


class Engine:
    def __init__(self, folder, delay, log=None):
        self.delay = delay
        self.log = log                   # a file: one line per request (what the room or the notebook asked, in order)
        self.snaps = {}                  # mark -> {group id: undone}, taken by `mark` (synth scenarios only)
        self.lock = threading.Lock()
        self.now0 = time.time()
        self.folder = folder
        self.later = set()               # later-*.json files already taken in (see c_list)
        self.files = {}
        for p in sorted(glob.glob(os.path.join(folder, "*.json"))):
            with open(p) as f:
                self.files[os.path.basename(p)[:-5]] = convert(json.load(f), self.now0)
        lst = self.files.get("list")
        self.groups = list(lst.get("groups", [])) if isinstance(lst, dict) and lst.get("ok", True) else []
        st = self.files.get("status") or {}
        self.held = copy.deepcopy(self.files["held"]["held"]) if "held" in self.files else copy.deepcopy(st.get("held", []))
        self.next_mark = 9000
        self.synth = "synth" in self.files      # a scenario that holds no per-change answers: they are made from the counts

    def take_mark(self):
        m = self.next_mark
        self.next_mark += 1
        return m

    def nothing(self):
        return {"ok": True, "nothing": True, "mark": self.take_mark(), "not_restored": [], "steps": []}

    def handle(self, req):
        if not isinstance(req, dict):
            return {"ok": False, "say": "That did not work."}
        cmd = req.get("cmd")
        if self.log:
            with open(self.log, "a") as f:
                f.write(json.dumps({k: v for k, v in req.items() if k in ("cmd", "id", "t", "since", "mark", "only", "all")}) + "\n")
        with self.lock:
            return getattr(self, "c_" + cmd, self.c_unknown)(req) if isinstance(cmd, str) and cmd.isidentifier() and cmd in self.CMDS else self.c_unknown(req)

    CMDS = {"status", "list", "show", "undo", "back", "mark", "held", "space", "keep", "wait"} | DENY_CMDS

    def c_unknown(self, req):
        return {"ok": False, "say": "ScriptKitty does not know that request."}

    def _denied(self, req):
        return dict(DENIED)
    c_release = c_protect = c_forget = c_free = c_expire = c_dump = _denied

    def c_wait(self, req):
        return {"ok": True, "caught_up": True}

    def c_status(self, req):
        st = copy.deepcopy(self.files.get("status") or {"ok": True})
        st["held"] = copy.deepcopy(self.held)
        return st

    def c_held(self, req):
        return {"ok": True, "held": copy.deepcopy(self.held)}

    def c_space(self, req):
        return copy.deepcopy(self.files.get("space") or {"ok": True, "filesystems": [], "biggest": [], "keep_hours": 24.0, "oldest": None, "databases": None})

    def c_keep(self, req):
        if req.get("hours") is not None:
            return dict(DENIED)
        return copy.deepcopy(self.files.get("keep") or {"ok": True, "keep_hours": 24.0})

    def c_mark(self, req):
        if self.synth:
            m = self.take_mark()
            self.snaps[m] = {g.get("id"): bool(g.get("undone")) for g in self.groups}
            return {"ok": True, "mark": m, "t": time.time()}
        if "mark" in self.files:
            return copy.deepcopy(self.files["mark"])
        return {"ok": True, "mark": self.take_mark(), "t": time.time()}

    def take_later(self):
        """A check can make the day go on: a file later-NAME.json in the scenario folder ({"groups": [...]}, times <= 0
        relative to when it is first seen) is added to the list the first time a list is asked after it appears
        (tests/win/check-win-notebook-fresh.py: a new line while the notebook is open)."""
        for p in sorted(glob.glob(os.path.join(self.folder, "later-*.json"))):
            if p in self.later:
                continue
            try:
                with open(p) as f:
                    more = convert(json.load(f), time.time())
            except (OSError, ValueError):
                continue                 # being written: taken on the next ask
            self.later.add(p)
            self.groups += list(more.get("groups") or [])

    def c_list(self, req):
        self.take_later()
        lst = self.files.get("list")
        if isinstance(lst, dict) and lst.get("ok") is False:
            return copy.deepcopy(lst)
        gs = self.groups
        if req.get("all") is not True:
            gs = [g for g in gs if g.get("destructive") and not g.get("by_sk")]
        since = req.get("since") or 0
        gs = [g for g in gs if g.get("t1", 0) >= since]
        limit = req.get("limit")
        limit = 30 if limit is None else int(limit)
        gs = gs[-limit:] if limit > 0 else []
        return {"ok": True, "groups": copy.deepcopy(gs)}

    def _group(self, gid):
        for g in self.groups:
            if g.get("id") == gid:
                return g
        return None

    def c_show(self, req):
        r = self.files.get("show-%s" % req.get("id"))
        return copy.deepcopy(r) if r is not None else dict(NO_CHANGE)

    def _undo_id(self, gid):
        g = self._group(gid)
        if g is not None and g.get("undone"):
            return {"ok": False, "say": "That one was already undone."}
        r = self.files.get("undo-%s" % gid)
        if r is None and self.synth and g is not None and not g.get("by_sk"):
            c = g.get("counts") or {}
            r = {"ok": True, "restored": (c.get("delete") or 0) + (c.get("change") or 0), "folders": c.get("rmdir") or 0,
                 "renamed": c.get("rename") or 0, "removed": c.get("create") or 0, "bytes": g.get("bytes") or 0,
                 "not_restored": [], "steps": [], "seconds": 0.1, "mark": self.take_mark(), "before": self.take_mark()}
        if r is None:
            return dict(NO_CHANGE)
        r = copy.deepcopy(r)
        time.sleep(self.delay)
        if g is not None:
            g["undone"] = True
            n = r.get("restored") or 0
            now = time.time()
            self.groups.append({
                "id": max(x["id"] for x in self.groups) + 10, "t0": now, "t1": now,
                "who": {"comm": "sk", "argv": ["sk", "undo", str(gid)]}, "by": ["sk"],
                "counts": {"create": n}, "bytes": 0, "where": g.get("where", ""), "paths": [],
                "n": n, "destructive": False, "lost": 0, "undone": False, "by_sk": True})
        return r

    def c_undo(self, req):
        if req.get("last") is True:
            cand = [g for g in self.groups if g.get("destructive") and not g.get("undone") and not g.get("by_sk")]
            if not cand:
                return self.nothing()
            return self._undo_id(cand[-1]["id"])
        if "id" not in req:
            return dict(NO_CHANGE)
        return self._undo_id(req["id"])

    def c_back(self, req):
        t = req.get("t")
        if t is None and req.get("mark") is None:
            return {"ok": False, "say": "Go back to when?"}
        time.sleep(self.delay)
        if self.synth:
            return self._synth_back(req)
        r = copy.deepcopy(self.files["back"]) if "back" in self.files else self.nothing()
        if r.get("ok") and not r.get("nothing") and t is not None:
            for g in self.groups:
                if g.get("t1", 0) >= t:
                    g["undone"] = True
        return r


    def _synth_back(self, req):
        """A go-back made from the groups: to a time, every group from then on is put back; to a bookmark, the
        undone flags go back as they were when the bookmark was taken (that is how a take-back is answered)."""
        if req.get("mark") is not None:
            snap = self.snaps.get(req["mark"])
            if snap is None:
                return {"ok": False, "say": "There is no bookmark with that number."}
            n = 0
            for g in self.groups:
                if g.get("id") in snap and bool(g.get("undone")) != snap[g["id"]]:
                    g["undone"] = snap[g["id"]]
                    n += 1
            return {"ok": True, "restored": n, "not_restored": [], "steps": [], "seconds": 0.1, "mark": self.take_mark()}
        t = req.get("t")
        hit = [g for g in self.groups if g.get("t1", 0) >= t and not g.get("by_sk") and not g.get("undone")]
        if not hit:
            return self.nothing()
        sums = {}
        for g in hit:
            g["undone"] = True
            for k, v in (g.get("counts") or {}).items():
                sums[k] = sums.get(k, 0) + v
        now = time.time()
        self.groups.append({"id": max(x["id"] for x in self.groups) + 10, "t0": now, "t1": now,
                            "who": {"comm": "sk", "argv": ["sk", "back"]}, "by": ["sk"], "counts": {"create": len(hit)},
                            "bytes": 0, "where": "", "paths": [], "n": len(hit), "destructive": False, "lost": 0,
                            "undone": False, "by_sk": True})
        return {"ok": True, "restored": (sums.get("delete") or 0) + (sums.get("change") or 0), "folders": sums.get("rmdir") or 0,
                "renamed": sums.get("rename") or 0, "removed": sums.get("create") or 0, "not_restored": [], "steps": [],
                "seconds": 0.2, "mark": self.take_mark()}


def serve_one(conn, eng):
    try:
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        try:
            ans = eng.handle(json.loads(buf.decode("utf-8")))
        except Exception:
            ans = {"ok": False, "say": "That did not work."}
        conn.sendall((json.dumps(ans) + "\n").encode())
    except Exception:
        pass
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock")
    ap.add_argument("--scenario")
    ap.add_argument("--delay", type=float, default=0.3)
    ap.add_argument("--log")
    ap.add_argument("--list-scenarios", action="store_true")
    a = ap.parse_args()
    if a.list_scenarios:
        base = os.path.join(HERE, "scenarios")
        for n in sorted(os.listdir(base)):
            if os.path.isdir(os.path.join(base, n)):
                print(n)
        return
    if not a.sock or not a.scenario:
        ap.error("--sock and --scenario are required")
    eng = Engine(a.scenario, a.delay, a.log)
    if os.path.exists(a.sock):
        os.unlink(a.sock)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(a.sock)
    os.chmod(a.sock, 0o666)
    srv.listen(16)

    def bye(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    try:
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=serve_one, args=(conn, eng), daemon=True).start()
    finally:
        srv.close()
        try:
            os.unlink(a.sock)
        except OSError:
            pass


if __name__ == "__main__":
    main()
