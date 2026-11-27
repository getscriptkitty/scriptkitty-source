#!/usr/bin/env python3
"""room_smoke.py: a headless-browser smoke test of the room, the page the window opens.

    python3 ui/dev/room_smoke.py

One world: the stand-in engine with the day that room_demo.py builds (the real engine's answer from
the fixtures at b0fd960, its times moved onto one day), the real server, one browser at phone shape.
One line per check: `PASS name` or `FAIL name: detail`. Exit 0 only when every check passes.
Standard library and PIL (as the drawing scripts); talks to 127.0.0.1 only. This is my own check, not a grade.
"""
import http.client
import json
import os
import re
import shutil
import sys
import subprocess
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import leash        # noqa: E402
import cdp          # noqa: E402
import room_demo    # noqa: E402

RESULTS = []
DASHBOARD = re.compile(r"\b\d[\d,.]*\s?(KB|MB|GB|TB|bytes|B|ms|s|sec|seconds)\b|/|\\")   # a size, a timing, a path
SAID = "document.getElementById('said').textContent"
KEY = "window.dispatchEvent(new KeyboardEvent('keydown',{key:%s}))"


def room_demo_colours(png):
    from PIL import Image
    return len(set(Image.open(png).convert("RGB").getdata()))


class Fail(Exception):
    pass


def need(cond, detail):
    if not cond:
        raise Fail(detail)


def check(name, fn):
    try:
        fn()
    except Fail as x:
        RESULTS.append((name, False))
        print("FAIL %s: %s" % (name, x), flush=True)
    except Exception as x:
        RESULTS.append((name, False))
        print("FAIL %s: %s: %s" % (name, type(x).__name__, x), flush=True)
    else:
        RESULTS.append((name, True))
        print("PASS %s" % name, flush=True)




# ---------------------------------------------------------------- the notebook, the go-back sign, the quiet churn

UI = os.path.dirname(HERE)
SHOTS = os.path.join(os.path.dirname(UI), "dist", "shots")   # this checkout's dist/shots


class World:
    """A stand-in engine on a scenario folder (with a request log) and the real server in front of it."""

    def __init__(self, scenario):
        self.dir = tempfile.mkdtemp(prefix="sk-book-")
        self.scenario = scenario
        self.log = os.path.join(self.dir, "requests.log")
        self.engine = None

    def start(self):
        sock = os.path.join(self.dir, "sk.sock")
        os.environ["SK_SOCK"] = sock
        os.environ["XDG_RUNTIME_DIR"] = self.dir
        os.environ["XDG_STATE_HOME"] = self.dir
        os.makedirs(os.path.join(self.dir, "scriptkitty"), exist_ok=True)
        open(os.path.join(self.dir, "scriptkitty", "first-minute-seen"), "a").close()
        self.engine = leash.popen([sys.executable, os.path.join(HERE, "fake_engine.py"), "--sock", sock, "--scenario",
                                        self.scenario, "--delay", "0.05", "--log", self.log], stdin=subprocess.DEVNULL)
        end = time.time() + 10
        while not os.path.exists(sock):
            if time.time() > end:
                raise SystemExit("the stand-in engine did not start")
            time.sleep(0.05)
        sys.path.insert(0, UI)
        import server
        self.httpd, self.app, self.url = server.serve(0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def asked(self):
        """The requests the engine has had, in order."""
        try:
            return [json.loads(x) for x in open(self.log).read().splitlines() if x.strip()]
        except OSError:
            return []

    def close(self):
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        if self.engine:
            self.engine.terminate()
            try:
                self.engine.wait(5)
            except Exception:
                self.engine.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def scenario_copy(src, dst, mutate):
    """The scenario folder `src` copied to `dst`, its list.json groups passed through mutate(group)."""
    shutil.copytree(src, dst)
    p = os.path.join(dst, "list.json")
    lst = json.load(open(p))
    lst["groups"] = [mutate(g) for g in lst["groups"]]
    json.dump(lst, open(p, "w"))
    return dst


def click_at(b, rx, ry):
    """A real mouse click on the room canvas at room pixel (rx, ry)."""
    box = b.evaluate("(()=>{const c=document.getElementById('room'),r=c.getBoundingClientRect(),d=c.getAttribute('data-room').split(',');"
                     "return [r.left,r.top,r.width/+d[0]]})()")
    x, y = box[0] + rx * box[2], box[1] + ry * box[2]
    for kind in ("mousePressed", "mouseReleased"):
        b.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})


def box_of(b, attr, which=None):
    v = b.evaluate("document.getElementById('room').getAttribute(%s)" % json.dumps(attr)) or ""
    if which is not None:
        v = dict(x.split(":", 1) for x in v.split())[which] if which in v else ""
    return [int(n) for n in v.split(",")] if v else None


def book_checks(work):
    """Each browser gets its own profile folder under `work` (a second one in the same folder finds the first one's port file)."""
    sys.path.insert(0, os.path.dirname(HERE))
    import moments
    import words
    base_scn = os.path.join(HERE, "scenarios")

    # -- model level (no browser)
    def i():
        """AppData churn alone leaves the room tidy: no moment, no change on the thread, nothing tipped, nothing that
        'could not be saved'. The control is the same groups moved out of AppData into Documents: the room must then be
        untidy, so the check can fail."""
        import fake_engine
        eng = fake_engine.Engine(os.path.join(base_scn, "appdata"), 0)
        lst = eng.handle({"cmd": "list", "all": True, "limit": 50})
        now = eng.now0 + 5
        m = moments.model(lst, now)
        need(m["moments"] == [] and m["changes"] == [], "moments %s, changes %s" % (len(m["moments"]), len(m["changes"])))
        need(m.get("quiet", {}).get("text") == "Windows tidied 194 of its own files in AppData", "quiet line: %r" % m.get("quiet"))
        tl = words.timeline(lst["groups"], now)
        need([r["row"] for r in tl] == ["quiet"], "notebook rows: %s" % [r["row"] for r in tl])
        need(all(words.level(g)[0] == "minor" for g in lst["groups"]), "a quiet change counted as major")
        need(words.lost_notice(lst["groups"]) is None, "AppData churn made a 'could not be saved' notice")
        moved = [dict(g, where="C:\\Users\\sam\\Documents", paths=["C:\\Users\\sam\\Documents\\a.docx"]) for g in lst["groups"]]
        mm = moments.model({"ok": True, "groups": moved}, now)
        need(any(x["size"] == "big" for x in mm["moments"]) and "quiet" not in mm, "control: the same churn in Documents is not a big moment")
        # the table itself: every row of it, one path each (the list the person reads in moments.QUIET)
        each = {
            "windows": ["C:\\Users\\a\\AppData\\Local\\Temp\\x", "C:\\Users\\a\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cache\\f",
                        "C:\\Users\\a\\AppData\\Local\\Packages\\p\\q", "C:\\Users\\a\\AppData\\Local\\ScriptKitty\\window\\url",
                        "C:\\Users\\a\\AppData\\Roaming\\Microsoft\\Windows\\Recent\\r", "C:\\Users\\a\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\c",
                        "C:\\Users\\a\\Desktop\\x.tmp", "C:\\Users\\a\\Documents\\~$report.docx", "C:\\Users\\a\\Pictures\\Thumbs.db", "C:\\Users\\a\\Desktop\\desktop.ini"],
            "linux": ["/home/a/.cache/pip/x", "/home/a/.local/share/Trash/files/old", "/home/a/.config/google-chrome/Default/Cache/c"],
            "mac": ["/Users/a/.DS_Store", "/Users/a/Library/Caches/com.apple.x/y", "/Users/a/Library/Application Support/Google/Chrome/Default/c"]}
        for os_, paths in each.items():
            for pth in paths:
                need(moments.quiet_os(pth) == os_, "%s is not quiet as %s" % (pth, os_))
        for pth in ("C:\\Users\\a\\Documents\\report.docx", "C:\\Users\\a\\AppData\\Roaming\\Notepad++\\config.xml", "/home/a/proj/.cache/x",
                    "/home/a/work/notes.txt", "/Users/a/Documents/a.docx", "C:\\Users\\a\\Documents\\tmp\\a.txt"):
            need(moments.quiet_os(pth) is None, "%s was taken for the system's own churn" % pth)
        # a big delete that only STARTS among cache files is the person's: the engine listed 2 of 40 paths, `where` is not quiet
        capped = {"id": 9, "t0": now - 50, "t1": now - 40, "counts": {"delete": 40}, "n": 40, "destructive": True, "where": "C:\\Users\\a\\Documents",
                  "paths": ["C:\\Users\\a\\AppData\\Local\\Temp\\a", "C:\\Users\\a\\AppData\\Local\\Temp\\b"]}
        need(moments.quiet_of(capped) is None, "a capped path list hid a delete that is not all quiet")
    check("i the platform's own churn is quiet: the room stays tidy, one line in the notebook (control: the same groups in Documents tip it)", i)

    def j():
        """Every ordinary line carries an Undo and a Go back; a cloud line the Windows engine words (cloud_admin) carries neither
        and says whose job it is. The control: the same line without cloud_admin does carry an Undo."""
        import fake_engine
        eng = fake_engine.Engine(os.path.join(base_scn, "notebook"), 0)
        lst = eng.handle({"cmd": "list", "all": True, "limit": 50})
        now = eng.now0 + 5
        by = {g["id"]: words.line(g, now) for g in lst["groups"]}
        for gid in (2001, 2002, 2003):
            need(by[gid]["undo"]["can"] and by[gid]["go_back"]["can"] and by[gid]["go_back"]["t"] < by[gid]["t0"],
                 "line %s: undo %s go_back %s" % (gid, by[gid]["undo"], by[gid]["go_back"]))
        cl = by[2005]
        need(cl["undo"]["can"] is False and cl["undo"]["why"]["text"].startswith("No one is on record for this cloud change, so only an administrator can put it back") and "sk undo 2005" in cl["undo"]["why"]["text"] and cl["undo"].get("typed") == "sk undo 2005", cl["undo"])
        need(cl["go_back"]["can"] is False and "sk back '@" in cl["go_back"]["why"]["text"] and cl["go_back"]["typed"].startswith("sk back '@") and cl["go_back"]["typed"].endswith("'"), cl["go_back"])
        plain = [g for g in lst["groups"] if g["id"] == 2005][0]
        # a cloud line the window may put back (its own), and another person's: the words, and no administrator in them
        mine = words.line({**plain, "cloud_who": "mine", "cloud_admin": None}, now)
        need(mine["undo"]["can"] is True and mine["undo"]["request"] == {"cmd": "undo", "id": 2005}, "own cloud line: %s" % mine["undo"])
        other = words.line({**plain, "cloud_who": "other", "cloud_admin": None}, now)
        need(other["undo"]["can"] is False and other["undo"]["why"]["text"] == "Another person on this computer made this change; it can be undone from their window."
             and "administrator" not in json.dumps(other), "another person's cloud line: %s" % other["undo"])
        free = words.line({k: v for k, v in plain.items() if k != "cloud_admin"}, now)
        need(free["undo"]["can"] is True, "control: a cloud line with no cloud_admin has no Undo")
        tl = words.timeline(lst["groups"], now)
        need(tl[-1]["row"] == "quiet" and tl[-1]["summary"]["text"].startswith("Windows tidied 226 of its own files in AppData"), tl[-1]["summary"])
    check("j notebook lines: Undo + Go back on ordinary changes, the cloud line read-only with the administrator's words, the quiet row last", j)

    # -- browser: the notebook
    w = World(os.path.join(base_scn, "notebook"))
    try:
        w.start()
        with cdp.Browser(os.path.join(work, "b1")) as b:
            b.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
            b.navigate(w.url + "notes.html")
            q = "document.querySelector(%s)"

            def click(sel):
                b.evaluate((q % json.dumps(sel)) + ".click()")

            def text(sel):
                return b.evaluate("(()=>{const e=%s;return e?e.textContent:null})()" % (q % json.dumps(sel)))

            def k():
                need(b.wait_for("document.querySelectorAll('.entry').length>=6", 15), "the notebook shows %s entries" %
                     b.evaluate("document.querySelectorAll('.entry').length"))
                need(b.evaluate("document.querySelectorAll('.entry[data-id=\"2010\"], .entry[data-id=\"2011\"]').length") == 2, "the quiet lines are not there to open")
                need(b.evaluate("document.querySelector('details.quiet').open") is False, "the quiet row is open at the start")
                need(text("details.quiet > summary") == "Windows tidied 226 of its own files in AppData", text("details.quiet > summary"))
                need(b.evaluate("!!document.querySelector('[data-id=\"2005\"] button.primary')") is False, "the cloud line has an Undo it cannot do")
                need("sk back '@" in b.evaluate("document.querySelector('[data-id=\"2005\"]').textContent"), "no administrator's sk back on the cloud line")
                need(b.evaluate("[...document.querySelectorAll('[data-id=\"2005\"] code.typed')].map(c => c.textContent)[0]") == "sk undo 2005", "the cloud line's first command is not its own cloud-only sk undo")
                before = len(w.asked())
                click('[data-id="2001"] button.primary')                       # Undo on an ordinary small delete
                need(b.wait_for("(document.querySelector('[data-id=\"2001\"] .result .head')||{}).textContent.indexOf('Put back 1 file')===0", 15),
                     "reply: %r" % text('[data-id="2001"] .result'))
                ids = [x for x in w.asked()[before:] if x["cmd"] == "undo"]
                need(ids == [{"cmd": "undo", "id": 2001}], "engine asked: %s" % ids)
                need(b.wait_for("document.querySelector('[data-id=\"2001\"]').classList.contains('undone')", 10), "the line is not marked undone")
                need(b.evaluate("!document.querySelector('[data-id=\"2001\"] button.primary:not([disabled])') || "
                                "document.querySelector('[data-id=\"2001\"] .result button.primary').textContent==='Take it back'"), "no take-back")
                # an overwrite too
                click('[data-id="2002"] button.primary')
                need(b.wait_for("/Put back 1 file/.test((document.querySelector('[data-id=\"2002\"] .result .head')||{}).textContent||'')", 15),
                     "overwrite reply: %r" % text('[data-id="2002"] .result'))
            check("k notebook: an ordinary delete and an overwrite are undone from it (the engine is asked by id); the cloud line has no Undo", k)

            def l():
                before = len(w.asked())
                click('[data-id="2003"] .acts button:not(.primary)')                # Go back to before this
                need(b.wait_for("/Go back to before this/.test((document.querySelector('[data-id=\"2003\"] .panel .head')||{}).textContent||'')", 15),
                     "no preview: %r" % text('[data-id="2003"] .sub'))
                # this stand-in engine does not say dry_back in its status, so the preview asks status, then counts (list)
                seen = [x for x in w.asked()[before:] if x["cmd"] != "status"]
                need([x["cmd"] for x in seen] == ["list"] and seen[0].get("since"), "the preview asked %s" % seen)
                need("Since" in text('[data-id="2003"] .panel') and "recorded" in text('[data-id="2003"] .panel'), text('[data-id="2003"] .panel'))
                click('[data-id="2003"] .panel button.primary')                    # Go back
                need(b.wait_for("/Put back/.test((document.querySelector('[data-id=\"2003\"] .result .head')||{}).textContent||'')", 15),
                     "no reply: %r" % text('[data-id="2003"] .result'))
                order = [x["cmd"] for x in w.asked()[before:] if x["cmd"] != "status"]
                need(order[:3] == ["list", "mark", "back"], "order of asks: %s" % order)
                backs = [x for x in w.asked()[before:] if x["cmd"] == "back"]
                need(len(backs) == 1 and backs[0].get("t") == seen[0]["since"], "the go-back and its preview name different times: %s vs %s" % (backs, seen[0]))
                need(b.evaluate("document.querySelector('[data-id=\"2003\"]').classList.contains('undone')") or
                     b.wait_for("document.querySelector('[data-id=\"2003\"]').classList.contains('undone')", 10), "2003 not undone")
                click('[data-id="2003"] .result button.primary')                   # Take it back
                need(b.wait_for("/Took it back/.test((document.querySelector('[data-id=\"2003\"] .result .head')||{}).textContent||'')", 15),
                     "no take-back reply: %r" % text('[data-id="2003"] .result'))
                need(b.wait_for("!document.querySelector('[data-id=\"2003\"]').classList.contains('undone')", 10), "2003 is still undone after the take-back")
            check("l notebook: Go back to before this = preview, then mark + back at the same time, then Take it back restores", l)

            def m():
                b.pump(0.3)
                pre = "http://127.0.0.1:%d/s/" % urllib.parse.urlsplit(w.url).port
                odd = sorted(set(x for x in b.requests if not x.startswith((pre, "about:blank", "data:", "devtools:"))))
                need(not odd, "other requests: %s" % odd)
                need(not b.console, "console: %s" % [str(x)[:200] for x in b.console])
            check("m notebook: only the window's own server; an empty console", m)
            b.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
            os.makedirs(SHOTS, exist_ok=True)
            b.evaluate("document.querySelector('details.quiet').open=true; window.scrollTo(0,0)")
            b.screenshot(os.path.join(SHOTS, "notebook.png"))
    finally:
        w.close()

    # -- browser: the room, a go-back from a rolled thread, the notebook button, the quiet churn
    w = World(os.path.join(base_scn, "notebook"))
    try:
        w.start()
        with cdp.Browser(os.path.join(work, "b2")) as b:
            b.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
            b.navigate(w.url + "room.html")
            key = lambda k: b.evaluate(KEY % json.dumps(k))
            need(b.wait_for("!!document.getElementById('room').getAttribute('data-room')", 15), "no room")
            b.pump(1.0)

            def n():
                need(box_of(b, "data-sign") is None, "the sign is up with the thread at now")
                for _ in range(3):
                    key("ArrowLeft")
                    b.pump(1.2)
                need(b.wait_for("!!document.getElementById('room').getAttribute('data-sign')", 10), "no sign after rolling the thread back")
                sx, sy, sw, sh = box_of(b, "data-sign")
                before = len(w.asked())
                click_at(b, sx + sw // 2, sy + sh // 2)                           # the mouse, on the sign
                need(b.wait_for("/Go back to/.test(%s) && /Buttons: Go back, Not now/.test(%s)" % (SAID, SAID), 15), "the note card says %r" % b.evaluate(SAID))
                asked = [x for x in w.asked()[before:] if x["cmd"] != "status"]       # status first: no dry_back here, so a count
                need([x["cmd"] for x in asked] == ["list"] and asked[0].get("since"), "the preview asked %s" % asked)
                need("Since" in b.evaluate(SAID) and "bookmark" in b.evaluate(SAID), b.evaluate(SAID))
                need(not [x for x in w.asked()[before:] if x["cmd"] in ("back", "mark")], "something was changed before the person confirmed")
                bx, by_, bw, bh = box_of(b, "data-buttons", "go")
                click_at(b, bx + bw // 2, by_ + bh // 2)                          # Go back, with the mouse
                need(b.wait_for("/Take it back/.test(%s)" % SAID, 15), "no take-back offered: %r" % b.evaluate(SAID))
                after = w.asked()[before:]
                order = [x["cmd"] for x in after if x["cmd"] in ("mark", "back") or (x["cmd"] == "list" and x.get("since") == asked[0]["since"])]
                need(order == ["list", "mark", "back"], "asks in order: %s" % order)
                backs = [x for x in after if x["cmd"] == "back"]
                need(backs[0]["t"] == asked[0]["since"], "the go-back and its preview name different times")
                b.screenshot(os.path.join(SHOTS, "room-goback-done.png"))
                key("Enter")                                                      # Take it back
                need(b.wait_for("/Took it back/.test(%s)" % SAID, 15), "no take-back reply: %r" % b.evaluate(SAID))
                tb = [x for x in w.asked() if x["cmd"] == "back" and x.get("mark") is not None]
                need(len(tb) == 1, "the take-back did not go to a bookmark: %s" % [x for x in w.asked() if x["cmd"] == "back"])
                key("Enter")
                need(b.wait_for("!%s || !/Buttons/.test(%s)" % (SAID, SAID), 10), "the card did not close")
            check("n room: a rolled thread offers 'Go back to here' (the mouse), preview then confirm then mark + back, then Take it back", n)

            def o():
                need(box_of(b, "data-notebook") is not None, "no notebook button in the room")
                nx, ny, nw, nh = box_of(b, "data-notebook")
                click_at(b, nx + nw // 2, ny + nh // 2)
                need(b.wait_for("location.pathname.endsWith('/notes.html')", 10), "the click went to %s" % b.evaluate("location.pathname"))
            check("o room: the notebook opens with the mouse", o)
    finally:
        w.close()

    # -- browser: AppData churn alone, and the same churn as the person's own files (the control)
    for name, mutate, tidy in (("appdata", lambda g: g, True),
                               ("moved", lambda g: dict(g, where="C:\\Users\\sam\\Documents", paths=["C:\\Users\\sam\\Documents\\a.docx"]), False)):
        scn = os.path.join(work, "scn-" + name)
        scenario_copy(os.path.join(base_scn, "appdata"), scn, mutate)
        w = World(scn)
        try:
            w.start()
            with cdp.Browser(os.path.join(work, "b-" + name)) as b:
                b.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
                b.navigate(w.url + "room.html")
                need(b.wait_for("!!document.getElementById('room').getAttribute('data-room')", 15), "no room")
                b.pump(1.5)

                def p(tidy=tidy, name=name, b=b):
                    key = lambda k: b.evaluate(KEY % json.dumps(k))
                    key("ArrowLeft")
                    b.pump(1.5)
                    said = b.evaluate(SAID)
                    if tidy:
                        need(said == "", "the cat says %r with only the system's own churn" % said)
                        need(b.evaluate("document.getElementById('room').getAttribute('data-sign')") == "", "a sign with nothing to go back to")
                    else:
                        need("deleted" in said or "could not be saved" in said, "control: the same churn as the person's files said %r" % said)
                check("p room: %s -> %s" % (name, "tidy: the cat says nothing, nothing to roll to" if tidy else "CONTROL: the same churn in Documents is a big moment"), p)
        finally:
            w.close()

    # -- browser: plant_tap_undoes_its_moment. The second real Windows run (finding 33, room-api-B.json): C: deleted (618), D: written
    # over (626) and the same D: write again (644) in one ten minutes. The plant stands for the MOMENT and one tap puts back every
    # line of it. CONTROL: the model as it was (a thing per change: the duplicate 644 took the plant, in no `open`).
    def old_model(model_fn):
        def old(*a, **kw):
            m = model_fn(*a, **kw)
            big = [c for c in m["changes"] if c.get("size") == "big" and not c.get("undone")]
            for mo in m["moments"]:
                if not mo["open"]:
                    continue
                mine = [c for c in m["changes"] if c["id"] in mo["ids"] and c.get("size") == "big"]
                taken, items = set(), []
                for i, c in enumerate(mine):
                    c["thing"] = ("plant", "books")[i % 2]
                    if not c["undone"] and c["thing"] not in taken:
                        taken.add(c["thing"])
                        items.append({"id": c["id"], "thing": c["thing"], "t": c["t"], "line": mo["open"][0]["line"]})
                mo["open"] = items
            return m
        return old

    def win_b_scenario(dst):
        scenario_copy(os.path.join(base_scn, "appdata"), dst, lambda g: g)
        D = ["D:\\proj\\notes%s.txt" % x for x in ("1", "10", "2", "3", "4")]
        C = ["C:\\Users\\dev\\proj\\notes%d.txt" % i for i in range(1, 7)]

        def grp(i, t, counts, where, paths):
            return {"id": i, "t0": t, "t1": t, "who": {}, "by": [], "counts": counts, "bytes": 0, "where": where, "paths": paths,
                    "n": sum(counts.values()), "destructive": "create" not in counts, "lost": 0, "undone": False, "by_sk": False}
        gs = [grp(83, -387, {"create": 10}, "C:\\Users\\dev\\proj", C[:5]), grp(103, -386, {"create": 10}, "D:\\proj", D),
              grp(618, -227, {"delete": 6}, "C:\\Users\\dev\\proj", C),
              grp(626, -225, {"change": 5}, "D:\\proj", D), grp(644, -188, {"change": 5}, "D:\\proj", D)]
        json.dump({"ok": True, "groups": gs}, open(os.path.join(dst, "list.json"), "w"))

    def tap_run(case, patched):
        scn = os.path.join(work, "scn-winB-" + case)
        win_b_scenario(scn)
        w = World(scn)
        keep = moments.model
        try:
            if patched:
                moments.model = old_model(keep)
            w.start()
            with cdp.Browser(os.path.join(work, "b-winB-" + case)) as b:
                b.send("Emulation.setDeviceMetricsOverride", {"width": 405, "height": 720, "deviceScaleFactor": 1, "mobile": False})
                b.navigate(w.url + "room.html")
                need(b.wait_for("!!document.getElementById('room').getAttribute('data-room')", 15), "no room")
                b.pump(1.5)
                ask = lambda: [x.get("id") for x in w.asked() if x["cmd"] == "undo"]
                b.evaluate(KEY % json.dumps("Enter"))                            # the first tap, the plant, at now
                b.wait_for("%s.indexOf('They are back')===0" % SAID, 12)
                b.pump(1.0)
                return ask(), b.evaluate(SAID)
        finally:
            moments.model = keep
            w.close()

    def q():
        asked, said = tap_run("new", False)
        need(sorted(asked)[:2] == [618, 626] and set(asked) <= {618, 626, 644}, "the first plant tap asked for %s, not C: (618) and D: (626)" % asked)
        need(said == "They are back.", "the cat says %r after the first tap" % said)
        asked2, said2 = tap_run("old", True)
        print("      q control: old per-change plant asked %s, said %r; new asked %s" % (asked2, said2, asked), flush=True)
        need(not (618 in asked2 and 626 in asked2), "CONTROL: the old per-change plant still undid C: and D: on the first tap (asked %s), the check cannot fail" % asked2)
    check("q plant_tap_undoes_its_moment: the real run's C: delete + D: write + duplicate D: line, ONE tap on the plant undoes C: and D:, the cat says 'They are back.' (control: the old per-change plant undoes only C:)", q)


def overwrite_rule():
    """The owner's rule (2026-11-15): files written over in place count with deletes toward the plant, on the
    engine's `list` shape; creates and our own put-backs never; the CLI's cat agrees. CONTROL: not counted, no tip."""
    sys.path.insert(0, UI)
    import moments
    sys.path.insert(0, os.path.dirname(UI))
    from skd import cli
    now = time.time()
    def g(counts, over=None, **kw):
        d = {"id": 1, "t0": now - 30, "t1": now - 29, "counts": counts, "lost": 0, "undone": False, "by_sk": False,
             "destructive": True, "n": sum(counts.values()), "where": "/home/a"}
        if over is not None:
            d["overwritten"] = over
        d.update(kw)
        return d
    def tips(gs):
        return any(m["size"] == "big" for m in moments.model({"ok": True, "groups": gs}, now)["moments"])
    n = moments.BIG_REMOVED
    need(tips([g({"change": n}, n)]) and not tips([g({"change": n - 1}, n - 1)]), "a burst of overwrites at/under the threshold")
    need(tips([g({"delete": 2, "change": n - 2}, n - 2)]), "deletes and overwrites together over the threshold")
    need(not tips([g({"create": 50})]) and not tips([g({"change": 50}, 50, by_sk=True)]), "creates or our put-back tipped the plant")
    need(cli.big_delete(g({"change": n}, n)) and not cli.big_delete(g({"create": 50})), "the cat in sk list disagrees")
    m = moments.model({"ok": True, "groups": [g({"delete": 6, "change": 8}, 8)]}, now)["moments"][0]
    need(m["line"]["text"] == "6 files were deleted and 8 changed." and "watch" not in m["line"]["text"].lower(), m["line"]["text"])
    moments.COUNT_OVERWRITES = False
    try:
        need(not tips([g({"change": 50}, 50)]), "CONTROL: overwrites not counted but the plant still tipped")
    finally:
        moments.COUNT_OVERWRITES = True


def main():
    check("p overwrites tip the plant like deletes; creates and put-backs never; control fails when not counted", overwrite_rule)
    demo = room_demo.Demo(False)
    work = tempfile.mkdtemp(prefix="sk-room-smoke-")
    heard = []                       # every line the cat said during the run
    try:
        demo.start()
        u = urllib.parse.urlsplit(demo.url)
        port, base = u.port, u.path

        def call(method, path, headers=None, body=None, host=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            c.putrequest(method, path, skip_host=host is not None)
            if host is not None:
                c.putheader("Host", host)
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            if body is not None:
                c.putheader("Content-Length", str(len(body)))
            c.endheaders(body)
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, data

        def room():
            st, body = call("GET", base + "api/room")
            need(st == 200, "api/room answered %s" % st)
            return json.loads(body)

        def undone(gid):
            return [c["undone"] for c in room()["changes"] if c["id"] == gid] == [True]

        with cdp.Browser(os.path.join(work, "b4")) as b:
            b.send("Emulation.setDeviceMetricsOverride", {"width": 405, "height": 720, "deviceScaleFactor": 1, "mobile": False})
            b.navigate(demo.url)                 # the window's own address, with no page named

            def key(k):
                b.evaluate(KEY % json.dumps(k))

            def said(want, secs=25):
                ok = b.wait_for("%s===%s" % (SAID, json.dumps(want)), secs)
                got = b.evaluate(SAID)
                if got:
                    heard.append(got)
                need(ok, "the cat says %r, not %r" % (got, want))

            def a():
                need(b.wait_for("!!document.getElementById('room') && document.getElementById('room').width===405", 15),
                     "no canvas holding 3 times 135 pixels across at the window's address")
                scripts = b.evaluate("[...document.querySelectorAll('script')].map(s=>s.getAttribute('src')||'(inline)')")
                need(scripts == ["room.js"], "script elements: %s" % scripts)
                extra = b.evaluate("document.querySelectorAll('img,svg,button,input,select,style,[style]:not(canvas)').length")
                need(extra == 0, "%s elements that are not the drawn room" % extra)
                box = b.evaluate("(()=>{const r=document.getElementById('room').getBoundingClientRect();return [r.width,r.height]})()")
                need(box == [405, 720], "the canvas is shown at %s, not a whole 3 times 135 by 240" % box)
                b.screenshot(os.path.join(work, "a.png"))        # nothing smoothed: only the palette's colours on the glass
                colours = room_demo_colours(os.path.join(work, "a.png"))
                need(colours <= 24, "%d different colours on the screen; the palette has 24" % colours)
            check("a the window's address opens the room: one canvas, one script, whole-number scale", a)

            def old():
                bad = ["%s -> %s" % (n, call("GET", base + n)[0]) for n in ("index.html", "app.js", "app.css", "tokens.css")
                       if call("GET", base + n)[0] != 404]
                need(not bad, "; ".join(bad))
            check("b the old page is not served", old)

            ms = room()["moments"]
            need(len(ms) == 3, "the day has %d moments, not 3" % len(ms))
            need(len(ms[1]["open"]) == 1, "one moment, one thing: %s" % ms[1]["open"])
            first, second = ms[1]["open"][0]["ids"]
            last = ms[2]["open"][0]["id"]

            def c():
                key("ArrowLeft")
                said("4 files and 2 folders were deleted. Tap the books to put them back.")
                key("ArrowLeft")
                said("8 files and 4 folders were deleted. Tap the plant to put them back.")
                key("ArrowLeft")
                said("One small change.")
            check("c each moment has its plain line; one thing per moment (the plant, then the books)", c)

            def d():
                key("ArrowRight")
                said("8 files and 4 folders were deleted. Tap the plant to put them back.")
                key("Enter")                     # the plant: both lines of the moment
                said("A big delete here was put back.")
                need(undone(first) and undone(second) and not undone(last),
                     "after the plant tap: %s" % [(c["id"], c["undone"]) for c in room()["changes"] if c["thing"]])
            check("d one tap on the plant puts back both lines of its moment and nothing else; the books still lie", d)

            def e():
                bad = [s for s in heard if DASHBOARD.search(s)]
                need(heard, "nothing was said at all")
                need(not bad, "lines with a size, a timing or a path: %s" % bad)
            check("e no line carries a size, a timing or a path", e)

            def f():
                js = {"Content-Type": "application/json"}
                body = json.dumps({"id": last}).encode()
                cases = [
                    ("GET /", call("GET", "/")[0], 404),
                    ("GET wrong secret", call("GET", "/s/wrongsecret/api/room")[0], 404),
                    ("POST no X-SK-Window", call("POST", base + "api/undo", js, body)[0], 403),
                    ("POST Origin evil", call("POST", base + "api/undo", dict(js, **{"X-SK-Window": "1", "Origin": "http://evil.invalid"}), body)[0], 403),
                    ("GET Host evil", call("GET", base + "api/room", host="evil.invalid")[0], 404),
                ]
                bad = ["%s -> %s (want %s)" % x for x in cases if x[1] != x[2]]
                need(not bad, "; ".join(bad))
                need(not undone(last), "change %s is undone after the refused requests" % last)
            check("f the server refuses wrong callers", f)

            def g():
                b.pump(0.5)
                pre = "http://127.0.0.1:%d/s/" % port
                odd = sorted(set(x for x in b.requests if not x.startswith((pre, "about:blank", "data:", "devtools:"))))
                need(b.requests, "no requests were logged at all")
                need(not odd, "other requests: %s" % odd)
                need(not b.console, "console: %s" % [str(x)[:200] for x in b.console])
            check("g network: only the window's own server; an empty console", g)
        def h():
            """The stand-in engine's `cloud` scenario (an agent's cloud calls beside one file change) through the room's
            model and the notes page's words: a moment of its own kind, host and no path in the room, the path in the notes."""
            import fake_engine
            sys.path.insert(0, os.path.join(os.path.dirname(HERE)))
            import moments
            import words
            eng = fake_engine.Engine(os.path.join(HERE, "scenarios", "cloud"), 0)
            lst = eng.handle({"cmd": "list", "all": True, "limit": 50})
            now = eng.now0 + 5
            m = moments.model(lst, now)
            kinds = [x.get("kind", "files") for x in m["moments"]]
            need(kinds == ["files"] * 3 + ["cloud"] * 2, "moments: %s" % kinds)
            cm = [x for x in m["moments"] if x.get("kind") == "cloud"]
            need(cm[0]["line"]["text"] == "An agent deleted or overwrote 2 things on api.example.com." and cm[0]["open"] == [],
                 "first cloud moment says %r" % cm[0]["line"]["text"])
            need(cm[1]["line"]["text"] == "An agent made something on api.example.com.", cm[1]["line"]["text"])
            need(not any(DASHBOARD.search(x["line"]["text"]) for x in cm), "a path or size in a cloud moment's line")
            sent = [words.line(g, now)["sentence"]["text"] for g in lst["groups"] if g.get("cloud")]
            need(sent[0] == "An agent deleted something on api.example.com: /bucket/item-7.", sent)
            need(words.line([g for g in lst["groups"] if g.get("cloud")][0], now)["undo"]["can"] is True, "a Linux cloud line cannot be undone")
            # CONTROL: the same list with the cloud lists taken out must show no cloud moment (the check can fail)
            bare = {"ok": True, "groups": [{k: v for k, v in g.items() if k != "cloud"} for g in lst["groups"]]}
            need("cloud" not in [x.get("kind") for x in moments.model(bare, now)["moments"]], "control: a cloud moment with no cloud list")
        check("h cloud changes: their own moment in the room, the path in the notes (stand-in engine, no browser)", h)
        demo.close()
        demo = None
        book_checks(work)
    finally:
        if demo:
            demo.close()
        shutil.rmtree(work, ignore_errors=True)
    bad = [n for n, ok in RESULTS if not ok]
    print("%d checks, %d failed" % (len(RESULTS), len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
