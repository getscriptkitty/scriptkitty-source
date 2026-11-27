#!/usr/bin/env python3
"""room_demo.py: the room on a replayed day, for looking at and for a recording.

    python3 ui/dev/room_demo.py --serve                      prints the address and stays up
    python3 ui/dev/room_demo.py --record OUT.mp4 [--shape tall|wide]

WHAT IS REAL AND WHAT IS NOT, said here once and again in the label file beside every recording:

- The changes are the real engine's own answer, captured by the builder in sandbox VM 114 and read here,
  read only, from the repository at commit b0fd960 (fixtures/root/08-list-all.json and 06-status.json).
  Ids, counts, sizes and places are unchanged.
- Their TIMES are moved. The real record covers 31 minutes (12:13 to 12:43 on 2026-11-12). Here the three
  runs of changes in it (split where the real record pauses for more than two minutes) are placed at
  09:10, 13:40 and 18:20, and the room's clock is set to 22:30, so that one day and its light can be seen.
  `--real` leaves the times and the clock alone.
- The engine behind the page is the stand-in (fake_engine.py). An undo is answered with a reply made up
  from the field table in ENGINE-API.md from the change's own counts. No file is put back anywhere.
- Who made the changes: the sandbox's own wreck script. No AI agent ran.
"""
import argparse, base64, json, os, shutil, subprocess, sys, tempfile, threading, time
# leash.py sits beside this file: the child processes below die with this one
_HERE_ = os.path.dirname(os.path.abspath(__file__))
if _HERE_ not in sys.path:
    sys.path.insert(0, _HERE_)
import leash  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.dirname(HERE)
REPO = os.path.dirname(UI)
COMMIT = "b0fd960"
TARGETS = ["09:10", "13:40", "18:20"]
CLOCK = "22:30"
SPLIT_SECONDS = 120


def fixture(name):
    out = subprocess.run(["git", "-C", REPO, "show", "%s:fixtures/root/%s" % (COMMIT, name)],
                         check=True, capture_output=True).stdout
    return json.loads(out)["answer"]


def at_clock(hhmm, before):
    """The latest moment with this clock time that is not after `before`."""
    lt = time.localtime(before)
    h, m = (int(x) for x in hhmm.split(":"))
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))
    return t if t <= before else t - 86400


def build(folder, real):
    """Writes the scenario folder. Returns the room's clock as seconds to add to the real clock."""
    lst, status = fixture("08-list-all.json"), fixture("06-status.json")
    groups = sorted(lst["groups"], key=lambda g: g["t1"])
    shift = 0.0
    if not real:
        lt = time.localtime()
        h, m = (int(x) for x in CLOCK.split(":"))
        pretend = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))
        shift = pretend - time.time()
        runs = [[groups[0]]]
        for g in groups[1:]:
            (runs[-1].append(g) if g["t1"] - runs[-1][-1]["t1"] < SPLIT_SECONDS else runs.append([g]))
        if len(runs) != len(TARGETS):
            raise SystemExit("the fixture has %d runs of changes, not %d" % (len(runs), len(TARGETS)))
        for run, hhmm in zip(runs, TARGETS):
            move = at_clock(hhmm, pretend) - run[-1]["t1"]
            for g in run:
                g["t0"] += move
                g["t1"] += move
    os.makedirs(folder, exist_ok=True)
    put = lambda name, obj: json.dump(obj, open(os.path.join(folder, name + ".json"), "w"), indent=1)
    put("list", {"ok": True, "groups": groups})
    put("status", status)
    put("held", {"ok": True, "held": []})
    for i, g in enumerate(groups):
        c = g.get("counts") or {}
        if c.get("delete", 0) + c.get("rmdir", 0) >= 5 and not g.get("by_sk"):
            put("undo-%s" % g["id"], {"ok": True, "restored": c.get("delete", 0), "folders": c.get("rmdir", 0),
                                       "bytes": g.get("bytes", 0), "not_restored": [], "steps": [],
                                       "seconds": 0.1, "mark": 9100 + i, "before": 9000 + i})   # `before`: as the real engine answers
    return shift


class Demo:
    def __init__(self, real=False):
        self.dir = tempfile.mkdtemp(prefix="sk-room-")
        self.real = real
        self.engine = None

    def start(self):
        scen = os.path.join(self.dir, "day")
        self.shift = build(scen, self.real)
        sock = os.path.join(self.dir, "sk.sock")
        os.environ["SK_SOCK"] = sock
        os.environ["XDG_RUNTIME_DIR"] = self.dir
        os.environ["XDG_STATE_HOME"] = self.dir          # the demo opens on the room: the first minute counts as seen
        os.makedirs(os.path.join(self.dir, "scriptkitty"), exist_ok=True)
        open(os.path.join(self.dir, "scriptkitty", "first-minute-seen"), "a").close()
        self.engine = leash.popen([sys.executable, os.path.join(HERE, "fake_engine.py"), "--sock", sock,
                                        "--scenario", scen], stdin=subprocess.DEVNULL)
        end = time.time() + 10
        while not os.path.exists(sock):
            if time.time() > end:
                raise SystemExit("the stand-in engine did not start")
            time.sleep(0.05)
        sys.path.insert(0, UI)
        import server
        self.httpd, self.app, self.url = server.serve(0)
        shift = self.shift
        self.app.clock = lambda: time.time() + shift
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.url + "room.html"

    def now(self):
        return time.time() + self.shift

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


# ---------------------------------------------------------------- the recording


class Recorder:
    """Drives the page with a mouse through the browser's own debugging port and keeps every frame."""

    def __init__(self, browser, frames, scale, size):
        self.b, self.frames, self.scale, self.size = browser, frames, scale, size
        self.n = 0
        self.finger = None
        self.t0 = time.time()
        self.marks = []                     # (frame number, x, y) where the finger is down

    def frame(self):
        r = self.b.send("Page.captureScreenshot", {"format": "png"})
        with open(os.path.join(self.frames, "%05d.png" % self.n), "wb") as f:
            f.write(base64.b64decode(r["data"]))
        if self.finger:
            self.marks.append((self.n, self.finger[0], self.finger[1]))
        self.n += 1

    def hold(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.frame()

    def mouse(self, kind, x, y):
        self.b.send("Input.dispatchMouseEvent", {"type": kind, "x": x * self.scale, "y": y * self.scale,
                                                 "button": "left", "buttons": 1 if kind != "mouseReleased" else 0,
                                                 "clickCount": 1, "pointerType": "mouse"})

    def tap(self, x, y):
        self.finger = (x, y)
        self.mouse("mousePressed", x, y)
        self.hold(0.25)
        self.mouse("mouseReleased", x, y)
        self.finger = None

    def drag(self, x0, x1, y, seconds):
        self.finger = (x0, y)
        self.mouse("mousePressed", x0, y)
        t0 = time.time()
        while True:
            k = min(1.0, (time.time() - t0) / seconds)
            x = x0 + (x1 - x0) * k
            self.finger = (x, y)
            self.mouse("mouseMoved", x, y)
            self.frame()
            if k >= 1.0:
                break
        self.mouse("mouseReleased", x1, y)
        self.finger = None

    def finish(self, out):
        """Marks where the finger was (a small drawn ring, the recorder's own) and joins the frames."""
        from PIL import Image
        s = self.scale
        ring = ["..###..", ".#...#.", "#.....#", "#.....#", "#.....#", ".#...#.", "..###.."]
        for n, x, y in self.marks:
            p = os.path.join(self.frames, "%05d.png" % n)
            im = Image.open(p).convert("RGB")
            for r, row in enumerate(ring):
                for i, bit in enumerate(row):
                    if bit == "#":
                        bx, by = (int(x) - 3 + i) * s, (int(y) - 3 + r) * s
                        for dx in range(s):
                            for dy in range(s):
                                if 0 <= bx + dx < im.width and 0 <= by + dy < im.height:
                                    im.putpixel((bx + dx, by + dy), (255, 230, 250))
            im.save(p)
        seconds = time.time() - self.t0
        fps = self.n / seconds
        w, h = self.size
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", "%.3f" % fps,
                        "-i", os.path.join(self.frames, "%05d.png"),
                        "-vf", "scale=%d:%d:flags=neighbor,format=yuv420p" % (w * 2, h * 2),
                        "-c:v", "libx264", "-crf", "14", "-preset", "slow", "-movflags", "+faststart", out], check=True)
        return self.n, seconds, fps


def record(out, shape, real, clip="day"):
    sys.path.insert(0, HERE)
    import cdp
    demo = Demo(real)
    work = tempfile.mkdtemp(prefix="sk-rec-")
    frames = os.path.join(work, "frames")
    os.makedirs(frames)
    try:
        url = demo.start()
        data = json.load(open(os.path.join(UI, "web", "room", "room.json")))
        L = data["layouts"][shape]
        W, H = L["size"]
        scale = 3 if shape == "tall" else 4
        with cdp.Browser(work) as b:
            b.send("Emulation.setDeviceMetricsOverride", {"width": W * scale, "height": H * scale,
                                                          "deviceScaleFactor": 1, "mobile": False})
            b.navigate(url)
            time.sleep(2.5)
            import urllib.request
            model = json.load(urllib.request.urlopen(demo.url + "api/room"))
            x0, x1, ty = L["yarn"]
            xof = lambda t: x0 + round((x1 - x0) * (t - (demo.now() - 86400)) / 86400)
            ms = model["moments"]
            mess = (L["mess"][0] + 12, L["mess"][1] + 6)
            books = (L["books"][0] + 9, L["books"][1] + 5)
            rec = Recorder(b, frames, scale, (W * scale, H * scale))
            if clip == "drawer":                             # only the drawer: open it, read, shut it
                dr = L["drawer"]
                rec.hold(1.5)
                rec.drag(x1, xof(demo.now() - 11.5 * 3600), ty - 2, 3.0)    # to a quiet hour in daylight
                rec.hold(1.5)
                rec.tap(dr[0] + 8, dr[1] + 6)
                rec.hold(7.0)
                rec.tap(dr[0] + 8, dr[1] + 8)
                rec.hold(4.0)
            else:
                rec.hold(2.5)                                # now: night
                rec.drag(x1, x0 + 2, ty - 2, 9.0)            # back through the whole day
                rec.hold(1.0)
                if ms:
                    rec.drag(x0 + 2, xof(ms[0]["t"]), ty - 2, 3.5)
                rec.hold(4.5)                                # the first moment, a small one
                for m in ms[1:]:
                    rec.tap(xof(m["t"]), ty - 2)             # the next knot
                    rec.hold(6.2)                            # the ball rolls, the cat walks, the line
                    for o in m.get("open", []):              # each thing on the floor has its own tap
                        rec.tap(*(mess if o["thing"] == "plant" else books))
                        rec.hold(5.6)
                rec.tap(x1, ty - 2)                          # back to now
                rec.hold(8.0)
            n, seconds, fps = rec.finish(out)
            errors = [str(x)[:300] for x in b.console]
        label = out.rsplit(".", 1)[0] + ".txt"
        with open(label, "w") as f:
            f.write("ScriptKitty, the room: a recording of the page ui/web/room.html, made %s.\n\n" % time.strftime("%Y-%m-%d %H:%M %Z"))
            f.write(__doc__.split("WHAT IS REAL AND WHAT IS NOT", 1)[1].split("\n", 1)[1])
            f.write("\nThe white ring is where the finger is down. The recorder draws it; the page does not.\n")
            f.write("%d frames in %.1f s (%.1f a second), shape %s, shown at %dx and doubled for the file.\n" % (n, seconds, fps, shape, scale))
        print("frames", n, "seconds %.1f" % seconds, "fps %.1f" % fps)
        print("console errors:", errors)
        print("wrote", out, "and", label)
    finally:
        demo.close()
        shutil.rmtree(work, ignore_errors=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--serve", action="store_true")
    p.add_argument("--record")
    p.add_argument("--shape", default="tall", choices=["tall", "wide"])
    p.add_argument("--clip", default="day", choices=["day", "drawer"])
    p.add_argument("--real", action="store_true", help="leave the fixture's times and the clock as they are")
    a = p.parse_args()
    if a.record:
        return record(a.record, a.shape, a.real, a.clip)
    demo = Demo(a.real)
    try:
        print(demo.start(), flush=True)
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        demo.close()


if __name__ == "__main__":
    main()
