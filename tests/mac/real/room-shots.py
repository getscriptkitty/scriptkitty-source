#!/usr/bin/env python3
"""Row 13 on screen on a real Mac (runs 25 and 26): the room's go-back PREVIEW and the go-back's "changed after the preview"
words, each shot from the screen. Run as the person, after the project has been wrecked (real-tails.sh room).

The room is opened as `sk window` opens it on a Mac (ui/window.py: Chrome's --app on the running window's address, the
cat's own server), with two differences, both said in the log: Chrome is started directly (not through `open -na`) with its
own profile folder and --remote-debugging-port=0, so this script can press keys and the mouse in the page
(tests/... ui/dev/cdp.py, the same DevTools client the Pi's room checks use). It then does what a person does:
  ArrowLeft (the room's own key, 3 presses) until the "Go back to here" sign stands on the thread (a moment older than
  60 s), else (run 26) a click on the thread away from the knots, about 2 hours ago;
  a mouse click (Input.dispatchMouseEvent) on the sign; waits for the note card "Go back to ...?  Buttons: Go back, Not now";
  SHOT 1 (screencapture of the screen, and the page's own capture); then writes CHANGE (a file the preview named) in place;
  waits; a mouse click on "Go back"; waits for the answer card; SHOT 2. The card's words are logged from the page's
  #said line (the text the card draws), so a shot can be checked against them; the shots still have to be READ.
  room-shots.py OUT CHANGE      (OUT: the results folder; CHANGE: the file to write after the preview)
Measures only; every step is bounded; Chrome is stopped at the end. Exit 0 when both cards were seen, else 1."""
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "ui", "dev"))
import cdp  # noqa: E402

UI = "/Library/Application Support/ScriptKitty/ui"
sys.path.insert(0, UI)
try:
    import server  # noqa: E402  (the installed window's own code: where the running window writes its address)
except ImportError:
    server = None  # the Pi's dry run (SK_ROOM_URL)

OUT, CHANGE = sys.argv[1], sys.argv[2]
# SK_ROOM_URL, SK_ROOM_CHROME, SK_ROOM_FLAGS, SK_ROOM_PROF: for the Pi's dry run of this script only (a stand-in room,
# headless Chromium); unset on the Mac
CHROME = os.environ.get("SK_ROOM_CHROME") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROF = os.environ.get("SK_ROOM_PROF") or "/private/tmp/sk-room-prof"
LOG = open(os.path.join(OUT, "room-shots.txt"), "a")
SAID = "document.getElementById('said').textContent"


def log(*a):
    s = "%s %s" % (time.strftime("%H:%M:%S"), " ".join(str(x) for x in a))
    print(s)
    LOG.write(s + "\n")
    LOG.flush()


def screen(name):
    p = os.path.join(OUT, name)
    try:
        subprocess.run(["screencapture", "-x", p], timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        log("screencapture %s: %s" % (name, e))
    return "taken" if os.path.exists(p) and os.path.getsize(p) > 0 else "NOT taken"


class AppWindow(cdp.Browser):
    """cdp.Browser, but Chrome on the screen as an --app window of URL (not headless)."""

    def __init__(self, url):
        super().__init__(PROF, chromium=CHROME)
        self.url = url

    def start(self):
        shutil.rmtree(PROF, ignore_errors=True)
        os.makedirs(PROF)
        cmd = [CHROME, "--user-data-dir=" + PROF, "--remote-debugging-port=0", "--no-first-run",
               "--no-default-browser-check", "--window-position=60,60", "--window-size=1100,800", "--app=" + self.url]
        cmd[1:1] = os.environ.get("SK_ROOM_FLAGS", "").split()
        log("Chrome started as: %s" % " ".join(cmd).split("/s/")[0] + "/<its secret path>")
        self.proc = cdp.leash.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        portfile = os.path.join(PROF, "DevToolsActivePort")
        end = time.time() + 40
        while not (os.path.exists(portfile) and open(portfile).read().count("\n")):
            if time.time() > end or self.proc.poll() is not None:
                raise cdp.CDPError("Chrome did not write DevToolsActivePort")
            time.sleep(0.2)
        port = int(open(portfile).read().split("\n")[0])
        target = None
        while time.time() < end and not target:
            with cdp.urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as r:
                target = next((t for t in json.load(r) if t.get("type") == "page" and t.get("url", "").startswith(self.url)), None)
            time.sleep(0.2)
        if not target:
            raise cdp.CDPError("no page of %s" % self.url)
        self.ws = cdp.WebSocket("127.0.0.1", port, "/" + target["webSocketDebuggerUrl"].split("/", 3)[3])
        self.send("Page.enable")
        self.send("Runtime.enable")


def click_at(b, rx, ry):
    """A mouse click (pressed, released) on the room canvas at room pixel (rx, ry), as ui/dev/room_smoke.py does."""
    box = b.evaluate("(()=>{const c=document.getElementById('room'),r=c.getBoundingClientRect(),d=c.getAttribute('data-room').split(',');"
                     "return [r.left,r.top,r.width/+d[0]]})()")
    x, y = box[0] + rx * box[2], box[1] + ry * box[2]
    for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
        b.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})


def box_of(b, attr, which=None):
    v = b.evaluate("document.getElementById('room').getAttribute(%s)" % json.dumps(attr)) or ""
    if which is not None:
        v = dict(x.split(":", 1) for x in v.split()).get(which, "")
    return [int(n) for n in v.split(",")] if v else None


def main():
    url = os.environ.get("SK_ROOM_URL")
    if not url:
        with open(server.url_file()) as f:
            url = f.read().strip()
    log("the running window's address (the cat's own server, as %s): %s/<its secret path>" % (os.environ.get("USER"), url.split("/s/")[0]))
    seen_preview = seen_answer = False
    with AppWindow(url) as b:
        if not b.wait_for("!!document.getElementById('room') && !!document.getElementById('room').getAttribute('data-room')", 40):
            log("NO ROOM drawn within 40 s"); screen("shot-room-none.png"); return 1
        b.pump(2.0)
        try:
            subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to activate'], timeout=10, capture_output=True)
        except (OSError, subprocess.SubprocessError) as e:
            log("Chrome not brought to the front: %s" % e)
        log("the room is drawn: data-room=%s, knots=%s" % (box_of(b, "data-room"), b.evaluate(
            "document.getElementById('room').getAttribute('data-knots')")))
        log("shot-room-start.png %s" % screen("shot-room-start.png"))
        presses = 0 if os.environ.get("SK_ROOM_THREAD") else 3   # SK_ROOM_THREAD: the Pi's dry run of the click below
        for i in range(presses):                            # the room's own key: back one moment at a time
            if box_of(b, "data-sign"):
                break
            b.evaluate("window.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}))")
            b.pump(1.2)
        sign = box_of(b, "data-sign")
        log("after %d ArrowLeft: the sign %s; knots at %s" % (presses, "at %s" % sign if sign else "NOT shown",
                                                              b.evaluate("document.getElementById('room').getAttribute('data-knots')")))
        if not sign:
            # Run 25: ONE knot (x 228, the thread's right end), so ArrowLeft could only reach a moment younger than 60 s:
            # ui/moments.py merges changes under MERGE_SECONDS (600 s) apart into one moment, and a moment's time is its LAST
            # change, so the wreck and everything since the install were one moment, too new for the sign, and a go-back to
            # it would put back nothing of the wreck. A person then lets go of the ball on the thread itself, away from the
            # knot: a click on the thread 20 room pixels left of its end (more than release()'s 8 px snap) is about 2 hours
            # ago (the thread is 24 hours), a time before the .pkg went in. The thread's place: LAYOUTS "yarn" in
            # ui/room/draw.py, (x0, x1, y) = (12, 228, 126) in the wide room and (10, 125, 233) in the tall one; room.js
            # onThread() takes y - 2 within 10.
            room = box_of(b, "data-room")
            x0, x1, ty = (12, 228, 126) if room and room[0] > room[1] else (10, 125, 233)
            log("on the thread: a click at room (%d, %d), %d px left of its end" % (x1 - 20, ty - 2, 20))
            click_at(b, x1 - 20, ty - 2)
            b.pump(2.0)
            sign = box_of(b, "data-sign")
            log("after the click on the thread: the sign %s" % ("at %s" % sign if sign else "NOT shown"))
        if not sign:
            log("shot-room-nosign.png %s" % screen("shot-room-nosign.png")); return 1
        click_at(b, sign[0] + sign[2] // 2, sign[1] + sign[3] // 2)
        t0 = time.time()
        if b.wait_for("/Buttons: Go back, Not now/.test(%s) || /Buttons: OK/.test(%s)" % (SAID, SAID), 150, 0.5):
            said = b.evaluate(SAID)
            seen_preview = "Buttons: Go back, Not now" in said
            log("the preview card after %.1f s, its words (#said): %s" % (time.time() - t0, said))
        else:
            log("NO preview card within 150 s; #said: %r" % b.evaluate(SAID))
        b.pump(1.0)
        log("SHOT 1 shot-room-preview.png %s" % screen("shot-room-preview.png"))
        b.screenshot(os.path.join(OUT, "page-room-preview.png"))
        if not seen_preview:
            return 1
        with open(CHANGE, "r+b") as f:                     # in place: the same file, new bytes, after the preview
            f.write(b"WRITTEN AFTER THE WINDOW'S PREVIEW (a real run)\n")
        log("%s written in place after the preview" % CHANGE)
        b.pump(8.0)                                         # FSEvents and the service see it (real-promise.sh waits 8 s too)
        # (run 28) keep the window's own answer to api/back, as the page receives it, so the log can say which of its keys
        # the room's saidMore() counted (run 27 shot "There is more I can't show here" and its reply was not logged)
        b.evaluate("(()=>{if(window.__skHooked)return 1;window.__skHooked=1;const f=window.fetch;"
                   "window.fetch=function(u,o){return f.apply(this,arguments).then(function(r){"
                   "if(String(u).indexOf('api/back')>=0){r.clone().json().then(function(j){window.__skBack=j;}).catch(function(){});}"
                   "return r;});};return 1})()")
        go = box_of(b, "data-buttons", "go")
        log("Go back button at %s" % go)
        click_at(b, go[0] + go[2] // 2, go[1] + go[3] // 2)
        t0 = time.time()
        if b.wait_for("!/Going back/.test(%s) && /Buttons:/.test(%s) && !/Buttons: Go back, Not now/.test(%s)" % (SAID, SAID, SAID), 170, 0.5):
            said = b.evaluate(SAID)
            seen_answer = True
            log("the answer card after %.1f s, its words (#said): %s" % (time.time() - t0, said))
            log("names the change after the preview: %s" % ("after the preview" in said))
            log("the window's answer to api/back, the keys room.js saidMore() counts: %s" % b.evaluate(
                "JSON.stringify((function(r){var o={};['say','sudo','left_alone','left_out','also_said','still_open','steps']"
                ".forEach(function(k){if(r[k]&&(!Array.isArray(r[k])||r[k].length)){o[k]=r[k];}});"
                "o.outcome=r.outcome;o.before=r.before&&r.before.mark;return o;})(window.__skBack||{}))"))
        else:
            log("NO answer card within 170 s; #said: %r" % b.evaluate(SAID))
        b.pump(1.0)
        log("SHOT 2 shot-room-goback.png %s" % screen("shot-room-goback.png"))
        b.screenshot(os.path.join(OUT, "page-room-goback.png"))
    shutil.rmtree(PROF, ignore_errors=True)
    log("Chrome stopped; its profile folder removed")
    return 0 if seen_preview and seen_answer else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                                  # measured, never a hang: say it and end
        log("room-shots.py ended on %s: %s" % (type(e).__name__, e))
        shutil.rmtree(PROF, ignore_errors=True)
        sys.exit(1)
