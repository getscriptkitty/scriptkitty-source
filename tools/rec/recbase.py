"""Shared bits for the ScriptKitty phone-video kit: palette, fonts, caption band, title/end cards, ffmpeg writer.
Python stdlib + PIL + ffmpeg only. Output is always 1080x1920, H.264, yuv420p, 30 fps."""
import json, os, subprocess, sys, tempfile, shutil
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
BAND = 250                      # caption band height at the top
# the room's palette (ui/room/draw.py)
INK, NIGHT, WALL, DUSK = "#0B0614", "#150B26", "#1F1136", "#2B1A4A"
PLUM, GRAPE, IRIS = "#3A2560", "#4D3378", "#6A4A9C"
VIOLET, LILAC, PINK, ROSE, MILK, TEAL, AMBER = "#B26BFF", "#D9B8FF", "#FF4FD8", "#FF9BE8", "#FFE6FA", "#3FD6C8", "#FFB45E"

HERE = os.path.dirname(os.path.abspath(__file__))
_FONT_DIRS = [os.path.join(HERE, "..", "..", "ui", "web", "fonts"), "/usr/share/fonts/truetype/dejavu"]


def die(msg, code=2):
    print("error: " + msg, file=sys.stderr)
    sys.exit(code)


def find_font(bold=False, mono=True):
    """IBM Plex Mono if a .ttf/.otf is in ui/web/fonts (today only woff2, which PIL cannot read), else DejaVu."""
    d0 = _FONT_DIRS[0]
    if mono and os.path.isdir(d0):
        for f in sorted(os.listdir(d0)):
            low = f.lower()
            if "plexmono" in low.replace(" ", "").replace("-", "").replace("_", "") and low.endswith((".ttf", ".otf")):
                if bold == ("bold" in low or "700" in low):
                    return os.path.join(d0, f)
    name = ("DejaVuSansMono" if mono else "DejaVuSans") + ("-Bold" if bold else "") + ".ttf"
    p = os.path.join(_FONT_DIRS[1], name)
    return p if os.path.exists(p) else None


def font(size, bold=False, mono=True):
    p = find_font(bold, mono)
    return ImageFont.truetype(p, size) if p else ImageFont.load_default()


def base_canvas():
    im = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(im)
    for y in range(H):                       # soft dusk gradient, INK at the top to NIGHT at the bottom
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip((11, 6, 20), (31, 17, 54))))
    return im


def wrap_text(d, text, f, maxw):
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if d.textlength(t, font=f) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def draw_caption(im, text):
    """The caption band on top: dark plate, pink rule, big readable text, shrunk to fit."""
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, BAND], fill=NIGHT)
    d.rectangle([0, BAND - 6, W, BAND], fill=PINK)
    if not text:
        return
    for size in (64, 56, 48, 42, 36):
        f = font(size, bold=True, mono=False)
        lines = wrap_text(d, text, f, W - 100)
        if len(lines) * size * 1.25 <= BAND - 40:
            break
    th = len(lines) * size * 1.25
    y = (BAND - 6 - th) / 2
    for ln in lines:
        d.text((W / 2, y), ln, font=f, fill=MILK, anchor="ma")
        y += size * 1.25


def card(title, sub=None, accent=PINK):
    im = base_canvas()
    d = ImageDraw.Draw(im)
    f = font(96, bold=True, mono=False)
    lines = wrap_text(d, title, f, W - 140)
    y = H / 2 - 120 - (len(lines) - 1) * 60
    for ln in lines:
        d.text((W / 2, y), ln, font=f, fill=MILK, anchor="mm")
        y += 120
    d.rectangle([W / 2 - 120, y + 10, W / 2 + 120, y + 18], fill=accent)
    if sub:
        fs = font(46, mono=False)
        yy = y + 80
        for ln in wrap_text(d, sub, fs, W - 160):
            d.text((W / 2, yy), ln, font=fs, fill=TEAL, anchor="mm")
            yy += 62
    return im


def load_captions(path):
    if not path:
        return []
    try:
        with open(path) as fh:
            caps = json.load(fh)
        caps = sorted(({"t": float(c["t"]), "text": str(c["text"])} for c in caps), key=lambda c: c["t"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        die("cannot read caption file %s: %s" % (path, e))
    return caps


def caption_at(caps, t):
    cur = ""
    for c in caps:
        if c["t"] <= t + 1e-6:
            cur = c["text"]
    return cur


class Sink:
    """Collects (image, seconds) segments; finish() encodes them with ffmpeg's concat demuxer at 30 fps."""
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="skrec-")
        self.segs = []
        self.n = 0
        self.total = 0.0

    def add(self, im, dur):
        if dur <= 0:
            return
        p = os.path.join(self.tmp, "f%05d.png" % self.n)
        im.save(p, compress_level=1)
        self.n += 1
        self.segs.append((p, dur))
        self.total += dur

    def finish(self, out):
        if not self.segs:
            die("nothing to render")
        lst = os.path.join(self.tmp, "list.txt")
        with open(lst, "w") as fh:
            for p, dur in self.segs:
                fh.write("file '%s'\nduration %.4f\n" % (p, dur))
            fh.write("file '%s'\n" % self.segs[-1][0])
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
               "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-pix_fmt", "yuv420p", "-r", "30", "-t", "%.3f" % self.total, "-movflags", "+faststart", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        shutil.rmtree(self.tmp, ignore_errors=True)
        if r.returncode:
            die("ffmpeg failed: " + r.stderr.strip()[-400:], 3)
        print("wrote %s (%.1f s)" % (out, self.total))
