#!/usr/bin/env python3
"""ui/mac_tray.py: the cat in the macOS menu bar. One small process per logged-in user, nothing to install.

NOT RUN ON A MAC. Written from reading and from memory of AppKit through JXA; see the list in the
report that came with it. What can be run anywhere (the choice of the look, the picture, the state
file, the child's life cycle) is checked on Linux by tests/mac/check-mac-ui.py with a fake osascript.

How it works:
  * this Python process (run as the user, by the LaunchAgent) asks the engine every POLL seconds
    (ui/engine.py, the socket of skd/mac.py) and picks the cat's look the way ui/tray.py does
    (ui/cat.py);
  * it starts ONE child, `osascript -l JavaScript ui/mac_tray.js STATEFILE`, which owns an
    NSStatusItem (the cat, 18 points high, not a template image), a menu (Open ScriptKitty, a status
    line, Quit) and an NSTimer that re-reads STATEFILE every second;
  * STATEFILE is a small JSON file in a private temporary folder: {t, v, image, tooltip, line, fallback}.
    `t` is a heartbeat: the child quits when it is more than 30 seconds old, so a dead Python never
    leaves a cat behind. `v` changes when the picture or the words change;
  * the child tells this process what was clicked by printing a line on its standard output:
    `open` or `quit`;
  * the pictures are the same SVGs ui/tray.py uses (ui/web/looks/tray/<dark|light>/). They are pixel
    art made of rectangles, so they are drawn here to PNG by a few lines of pure Python (no library, no
    tool) the first time a look is needed, into the private temporary folder.
It protects nothing. With this process gone the service keeps protecting and `sk` works.
"""

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cat            # noqa: E402
import engine         # noqa: E402

POLL = 3.0
LOOKS_DIR = os.path.join(HERE, "web", "looks", "tray")
JS_FILE = os.path.join(HERE, "mac_tray.js")
WINDOW_PY = os.path.join(HERE, "window.py")
OSASCRIPT = "/usr/bin/osascript"
SCALE = 4                       # 22 pixel art cells -> 88 pixels; the child shows it 18 points high
FAIL_WITHIN = 8.0               # a child that ends this soon after it started did not manage to show the cat


# ---------------------------------------------------------------- the look, the same as ui/tray.py


def read_look(watching_seconds=None):
    """Ask the engine and pick the look. No display needed: usable and testable anywhere."""
    now = time.time()
    st = engine.ask({"cmd": "status"}, 10)
    down_for, tries = cat.down_clock(st is not None and bool(st.get("ok")), now)
    if st is None or not st.get("ok"):
        return cat.look(None, [], [], now, reach=False, down_for=down_for, tries=tries)
    groups, held = [], st.get("held") or []
    if st.get("watching"):
        lst = engine.ask({"cmd": "list", "all": True, "limit": 5, "since": now - 3600}, 10) or {}
        groups = lst.get("groups") if lst.get("ok") else []
    return cat.look(st, groups, held, now, reach=True,
                    watching_seconds=watching_seconds or cat.WATCHING_SECONDS)


def bar_kind():
    """'dark' (the cat in light ink, for a dark bar) or 'light'. From the system appearance:
    `defaults read -g AppleInterfaceStyle` prints Dark in dark mode and fails in light mode.
    The bar can differ from the appearance (it follows the wallpaper on recent releases); untried."""
    try:
        r = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
                           capture_output=True, text=True, timeout=5)
        return "dark" if r.returncode == 0 and r.stdout.strip().lower() == "dark" else "light"
    except (OSError, subprocess.SubprocessError):
        return "light"


# ---------------------------------------------------------------- SVG pixel art -> PNG


def svg_rects(svg):
    """[(x, y, w, h, (r, g, b))] and (width, height) from one of ui/web/looks/tray/*/*.svg: paths made of
    M, h, v and z only. Anything else raises ValueError (the caller then shows a text title)."""
    m = re.search(r'viewBox="\s*0\s+0\s+(\d+)\s+(\d+)\s*"', svg)
    if not m:
        raise ValueError("no viewBox")
    size = (int(m.group(1)), int(m.group(2)))
    rects = []
    for fill, d in re.findall(r'<path\s+[^>]*?fill="#([0-9A-Fa-f]{6})"[^>]*?\sd="([^"]*)"', svg):
        color = tuple(int(fill[i:i + 2], 16) for i in (0, 2, 4))
        pts = None
        x = y = 0.0

        def close():
            if pts and len(pts) > 1:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                rects.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys), color))
        for cmd, nums in re.findall(r"([MhvzZ])([^MhvzZ]*)", d):
            vals = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", nums)]
            if cmd == "M":
                close()
                if len(vals) != 2:
                    raise ValueError("bad M")
                x, y = vals
                pts = [(x, y)]
            elif cmd == "h" and len(vals) == 1 and pts is not None:
                x += vals[0]
                pts.append((x, y))
            elif cmd == "v" and len(vals) == 1 and pts is not None:
                y += vals[0]
                pts.append((x, y))
            elif cmd in "zZ":
                close()
                pts = None
            else:
                raise ValueError("path command not handled: " + cmd)
        close()
    if not rects:
        raise ValueError("nothing to draw")
    return rects, size


def png_bytes(w, h, rgba):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + bytes(rgba[y * w * 4:(y + 1) * w * 4]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def svg_to_png(svg, scale=SCALE):
    rects, (cw, ch) = svg_rects(svg)
    w, h = cw * scale, ch * scale
    px = bytearray(w * h * 4)                 # transparent
    for rx, ry, rw, rh, (r, g, b) in rects:
        for yy in range(int(round(ry * scale)), min(h, int(round((ry + rh) * scale)))):
            for xx in range(int(round(rx * scale)), min(w, int(round((rx + rw) * scale)))):
                i = (yy * w + xx) * 4
                px[i:i + 4] = bytes((r, g, b, 255))
    return png_bytes(w, h, px), (w, h)


def open_window():
    """Show the window. A separate process, so a stuck page can never stop the cat."""
    try:
        subprocess.Popen([sys.executable, WINDOW_PY], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def start_server():
    """The window's server lives in this process, so the window opens at once (as in ui/tray.py)."""
    try:
        import server
        httpd, app, url = server.serve()
    except Exception:           # any failure: ui/window.py then serves its own page
        return None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


# ---------------------------------------------------------------- the menu-bar cat


class MacCat:
    def __init__(self, work=None, osascript=None):
        self.work = work or tempfile.mkdtemp(prefix="scriptkitty-cat-")     # $TMPDIR is per user and not watched
        os.chmod(self.work, 0o700)
        self.state_file = os.path.join(self.work, "state.json")
        self.err_file = os.path.join(self.work, "osascript.err")
        self.osascript = osascript or os.environ.get("SK_OSASCRIPT") or OSASCRIPT
        self.v = 0
        self.last = None
        self.pngs = {}
        self.stop = threading.Event()
        self.child = None
        self.began = 0.0

    # -- what is shown

    def picture(self, kind, look):
        key = (kind, look)
        if key in self.pngs:
            return self.pngs[key]
        path = None
        try:
            svg = os.path.join(LOOKS_DIR, kind, "scriptkitty-" + look.replace("_", "-") + ".svg")
            with open(svg, encoding="utf-8") as f:
                data, _ = svg_to_png(f.read())
            path = os.path.join(self.work, "%s-%s.png" % (kind, look))
            with open(path, "wb") as f:
                f.write(data)
        except (OSError, ValueError):
            path = None                 # the child shows the text title instead
        self.pngs[key] = path
        return path

    def state_for(self, look, kind):
        s = look["title"] + ". " + look["sentence"]["text"]
        return {"image": self.picture(kind, look["look"]), "tooltip": "ScriptKitty: " + s, "line": s,
                "fallback": "SK", "look": look["look"]}

    def write_state(self, look, kind=None):
        st = self.state_for(look, kind or bar_kind())
        if st != self.last:
            self.v += 1
            self.last = st
        out = dict(st, t=time.time(), v=self.v)
        tmp = self.state_file + ".new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(out, f)
        os.replace(tmp, self.state_file)
        return out

    # -- the child

    def start_child(self):
        err = open(self.err_file, "wb")
        try:
            self.child = subprocess.Popen([self.osascript, "-l", "JavaScript", JS_FILE, self.state_file],
                                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                          text=True)
        finally:
            err.close()
        self.began = time.time()
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.child.stdout:
            word = line.strip()
            if word == "open":
                open_window()
            elif word == "quit":
                self.stop.set()

    def why_it_failed(self):
        try:
            with open(self.err_file, encoding="utf-8", errors="replace") as f:
                return " ".join(f.read().split())[:300]
        except OSError:
            return ""

    def end(self):
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(3)
            except subprocess.TimeoutExpired:
                self.child.kill()
        shutil.rmtree(self.work, ignore_errors=True)

    def run(self, poll=POLL, looks=None):
        """0 when the person chose Quit; 1 when the child could not show the cat or died."""
        try:
            self.write_state(looks() if looks else read_look())
            try:
                self.start_child()
            except OSError as e:
                print("The cat could not be shown in the menu bar (%s). ScriptKitty keeps protecting; use: sk"
                      % (e.strerror or e), file=sys.stderr)
                return 1
            while not self.stop.is_set():
                if self.child.poll() is not None:
                    if self.stop.is_set():
                        return 0
                    rc = self.child.returncode
                    why = self.why_it_failed()
                    if rc == 0 and time.time() - self.began > FAIL_WITHIN:
                        return 0
                    print("The cat could not be shown in the menu bar%s. ScriptKitty keeps protecting; use: sk"
                          % (" (osascript said: %s)" % why if why else ""), file=sys.stderr)
                    return 1
                try:
                    look = looks() if looks else read_look()
                except Exception:                   # the cat must not die of one bad answer
                    look = cat.look(None, [], [], reach=False)
                try:
                    self.write_state(look)
                except OSError:
                    pass
                self.stop.wait(poll)
            return 0
        finally:
            self.end()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--look" in argv:                 # print the look once and leave: for a terminal, needs no menu bar
        print(json.dumps(read_look()))
        return 0
    if os.geteuid() == 0:
        print("The cat runs as you, not as root.", file=sys.stderr)
        return 2
    if not os.path.isfile(JS_FILE):
        print("The cat's menu-bar part is missing (ui/mac_tray.js). ScriptKitty keeps protecting; use: sk",
              file=sys.stderr)
        return 1
    start_server()
    try:
        rc = MacCat().run()
    finally:
        try:
            import server
            os.unlink(server.url_file())
        except Exception:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
