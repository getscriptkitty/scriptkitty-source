#!/usr/bin/env python3
"""tty2mp4: a `script` recording -> a vertical 1080x1920 H.264 phone mp4.

usage: tty2mp4.py [-h] -t TIMING -o OUT [--cols N] [--title T] [--subtitle S] [--end-text T]
                  [--caption-file JSON] [--max-pause SEC] [--max-seconds SEC] OUTPUT_FILE.mp4

  record:  script --log-timing T --log-out O -c "stty cols 50; ...", e.g.  -c 'python3 skd/cli.py help'      (or the old: script -t 2>T O)
  render:  tty2mp4.py -t T -o clip.mp4 O
  captions JSON: [{"t": 0.0, "text": "1. install"}, ...]  t = seconds into the recording (after the title card)
"""
import argparse, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recbase as rb
from PIL import Image, ImageDraw

DEF_FG, DEF_BG = rb.MILK, None
C16 = ["#150B26", "#FF5C8A", "#3FD6C8", "#FFB45E", "#B26BFF", "#FF4FD8", "#7FE8DE", "#D9B8FF",
       "#4D3378", "#FF8FB0", "#7CF0E4", "#FFD08A", "#CFA2FF", "#FF9BE8", "#B5F5EE", "#FFE6FA"]


def c256(n):
    if n < 16:
        return C16[n]
    if n >= 232:
        v = 8 + (n - 232) * 10
        return "#%02x%02x%02x" % (v, v, v)
    n -= 16
    lv = [0, 95, 135, 175, 215, 255]
    return "#%02x%02x%02x" % (lv[n // 36], lv[n // 6 % 6], lv[n % 6])


def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


class Term:
    def __init__(self, cols):
        self.cols = cols
        self.reset()
        self.fg = self.bg = None
        self.bold = self.dim = self.rev = False
        self.pend = b""
        self.dirty = True

    def reset(self):
        self.lines = [[]]
        self.r = self.c = 0
        self.top = 0              # first line of the "screen" (for ESC[H)

    def attr(self):
        return (self.fg, self.bg, self.bold, self.dim, self.rev)

    def put(self, ch):
        if self.c >= self.cols:
            self.nl(); self.c = 0
        row = self.lines[self.r]
        while len(row) < self.c:
            row.append((" ", (None, None, False, False, False)))
        cell = (ch, self.attr())
        if self.c < len(row):
            row[self.c] = cell
        else:
            row.append(cell)
        self.c += 1
        self.dirty = True

    def nl(self):
        self.r += 1
        while len(self.lines) <= self.r:
            self.lines.append([])
        self.dirty = True

    def sgr(self, params):
        p = [int(x) if x.isdigit() else 0 for x in params.split(";")] if params else [0]
        i = 0
        while i < len(p):
            n = p[i]
            if n == 0:
                self.fg = self.bg = None; self.bold = self.dim = self.rev = False
            elif n == 1: self.bold = True
            elif n == 2: self.dim = True
            elif n == 22: self.bold = self.dim = False
            elif n == 7: self.rev = True
            elif n == 27: self.rev = False
            elif 30 <= n <= 37: self.fg = C16[n - 30] if n != 30 else "#8A7AA8"
            elif n == 39: self.fg = None
            elif 40 <= n <= 47: self.bg = C16[n - 40]
            elif n == 49: self.bg = None
            elif 90 <= n <= 97: self.fg = C16[n - 90 + 8]
            elif 100 <= n <= 107: self.bg = C16[n - 100 + 8]
            elif n in (38, 48):
                col = None
                if i + 2 < len(p) and p[i + 1] == 5:
                    col = c256(min(p[i + 2], 255)); i += 2
                elif i + 4 < len(p) and p[i + 1] == 2:
                    col = "#%02x%02x%02x" % tuple(min(v, 255) for v in p[i + 2:i + 5]); i += 4
                if col:
                    if n == 38: self.fg = col
                    else: self.bg = col
            i += 1

    def feed(self, data):
        data = self.pend + data
        self.pend = b""
        s = data.decode("utf-8", "ignore") if not data[-1:] >= b"\xc2" else data[:-1].decode("utf-8", "ignore")
        if data[-1:] >= b"\xc2":
            self.pend = data[-1:]
        i, n = 0, len(s)
        while i < n:
            ch = s[i]
            if ch == "\x1b":
                m = re.compile(r"\x1b\[([0-9;?]*)([ -/]*)([@-~])").match(s, i)
                if m:
                    self.csi(m.group(1), m.group(3)); i = m.end(); continue
                m = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)").match(s, i)   # OSC
                if m:
                    i = m.end(); continue
                if i + 1 >= n:
                    self.pend = s[i:].encode(); break
                i += 3 if s[i + 1] in "()" else 2
                continue
            if ch == "\r": self.c = 0
            elif ch == "\n": self.nl(); self.c = 0
            elif ch in "\x08\x7f": self.c = max(0, self.c - 1)
            elif ch == "\t": self.c = min(self.cols - 1, (self.c // 8 + 1) * 8)
            elif ch >= " ": self.put(ch)
            i += 1

    def csi(self, args, fin):
        a = [int(x) if x.isdigit() else 0 for x in args.split(";")] if args and "?" not in args else []
        k = a[0] if a and a[0] else 1
        if fin == "m": self.sgr(args)
        elif fin == "J":
            if (a[0] if a else 0) in (2, 3) or args == "":
                if (a[0] if a else 0) == 3 or (a[0] if a else 0) == 2:
                    self.reset()
            self.dirty = True
        elif fin == "H" or fin == "f":
            self.r = self.top + ((a[0] - 1) if a and a[0] else 0)
            self.c = (a[1] - 1) if len(a) > 1 and a[1] else 0
            while len(self.lines) <= self.r: self.lines.append([])
        elif fin == "K":
            mode = a[0] if a else 0
            row = self.lines[self.r]
            if mode == 0: del row[self.c:]
            elif mode == 2: row.clear()
            self.dirty = True
        elif fin == "C": self.c = min(self.cols - 1, self.c + k)
        elif fin == "D": self.c = max(0, self.c - k)
        elif fin == "G": self.c = max(0, k - 1)
        elif fin == "A": self.r = max(0, self.r - k)
        elif fin == "B":
            self.r += k
            while len(self.lines) <= self.r: self.lines.append([])
        # everything else (modes, cursor save, etc.) is ignored on purpose

    def render(self, cap_text, fnt_r, fnt_b, cw, lh, rows):
        im = rb.base_canvas()
        d = ImageDraw.Draw(im)
        x0, y0 = 30, rb.BAND + 30
        d.rounded_rectangle([x0 - 15, y0 - 15, rb.W - 15, rb.H - 40], 24, fill=rb.INK, outline=rb.IRIS, width=3)
        for k, col in enumerate((rb.PINK, rb.AMBER, rb.TEAL)):
            d.ellipse([x0 + k * 30, y0 - 2, x0 + k * 30 + 16, y0 + 14], fill=col)
        y0 += 36
        last = max(self.r, len(self.lines) - 1)
        first = max(0, last - rows + 1)
        for ri, row in enumerate(self.lines[first:last + 1]):
            y = y0 + ri * lh
            for ci, (chv, (fg, bg, bold, dim, rev)) in enumerate(row):
                f_, b_ = (fg or DEF_FG), bg
                if rev: f_, b_ = (bg or rb.INK), (fg or DEF_FG)
                x = x0 + ci * cw
                if b_: d.rectangle([x, y, x + cw, y + lh], fill=b_)
                if chv != " ":
                    if dim and not rev:
                        r, g, b = hexrgb(f_) if f_.startswith("#") else (255, 255, 255)
                        f_ = "#%02x%02x%02x" % (r * 6 // 10, g * 6 // 10, b * 6 // 10 + 20)
                    d.text((x, y), chv, font=fnt_b if bold else fnt_r, fill=f_)
        if (self.r - first) < rows:                       # block cursor
            x, y = x0 + min(self.c, self.cols - 1) * cw, y0 + (self.r - first) * lh
            d.rectangle([x, y + 4, x + cw, y + lh - 2], fill=rb.PINK)
        rb.draw_caption(im, cap_text)
        return im


def read_timing(path):
    """Both formats: advanced `O 0.01 12` / `I ...` / `H ...` / `S ...` lines, and classic `0.01 12`."""
    ev = []
    try:
        with open(path) as fh:
            for ln in fh:
                p = ln.split()
                if not p:
                    continue
                if p[0] in ("O", "I", "S", "H", "T"):
                    if p[0] == "O" and len(p) >= 3:
                        ev.append((float(p[1]), int(p[2])))
                    elif p[0] in ("I",):
                        pass
                    continue
                if len(p) == 2:
                    ev.append((float(p[0]), int(p[1])))
    except (OSError, ValueError) as e:
        rb.die("cannot read timing file %s: %s" % (path, e))
    if not ev:
        rb.die("timing file %s has no output events" % path)
    return ev


def main():
    ap = argparse.ArgumentParser(prog="tty2mp4.py", description="script recording -> 1080x1920 phone mp4")
    ap.add_argument("output", help="the typescript written by script (--log-out file, or the old positional file)")
    ap.add_argument("-t", "--timing", required=True, help="the timing file (--log-timing, or the stderr of script -t)")
    ap.add_argument("-o", "--out", required=True, help="mp4 to write")
    ap.add_argument("--cols", type=int, default=50, help="terminal columns that fill the width (default 50)")
    ap.add_argument("--title"); ap.add_argument("--subtitle"); ap.add_argument("--end-text", default="ScriptKitty")
    ap.add_argument("--caption-file", help='JSON list of {"t": seconds, "text": "..."}')
    ap.add_argument("--max-pause", type=float, default=2.0, help="cap any pause at this many seconds (default 2)")
    ap.add_argument("--max-seconds", type=float, default=0, help="speed everything up so the body is at most this long")
    a = ap.parse_args()
    if not os.path.exists(a.output):
        rb.die("recording file not found: " + a.output)
    ev = read_timing(a.timing)
    caps = rb.load_captions(a.caption_file)
    raw = open(a.output, "rb").read()
    if raw.startswith(b"Script started on"):                 # old form: first line is a header, last is a footer
        raw = raw.split(b"\n", 1)[1] if b"\n" in raw else b""
    raw = re.sub(rb"\r?\nScript done on.*\Z", b"", raw, flags=re.S)
    # chunk the bytes and compress the clock
    chunks, pos = [], 0
    for delay, n in ev:
        seg = raw[pos:pos + n]; pos += n
        if len(seg) == 0:
            continue
        d = min(delay, a.max_pause)
        if n <= 3 and d < 1.0:
            d = min(d, 0.12) * 0.5                          # typed echo: speed it up
        chunks.append([d, seg])
    if a.max_seconds and sum(c[0] for c in chunks) > a.max_seconds:
        k = a.max_seconds / sum(c[0] for c in chunks)
        for c in chunks: c[0] *= k
    cw_f = 1020 / (a.cols * 0.602)
    size = int(cw_f)
    fr, fb = rb.font(size), rb.font(size, bold=True)
    cw = round(fr.getlength("M")); lh = int(size * 1.3)
    rows = (rb.H - rb.BAND - 130) // lh
    term = Term(a.cols)
    sink = rb.Sink()
    sink.add(rb.card(a.title or "ScriptKitty", a.subtitle), 2.0)
    t = 0.0
    # a frame is rendered when the screen changed and >=1/12 s of output time has passed (or at the very end)
    pending_dur = 0.0
    last_img_t = -1.0
    shown = None
    def emit(upto):
        nonlocal shown, last_img_t
        im = term.render(rb.caption_at(caps, upto), fr, fb, cw, lh, rows)
        if shown is not None:
            sink.add(shown[0], max(upto - shown[1], 0.034))
        shown = (im, upto)
    emit(0.0)
    for d, seg in chunks:
        t += d
        term.feed(seg)
        if term.dirty and (t - shown[1]) >= 1 / 12:
            emit(t); term.dirty = False
    if term.dirty or True:
        emit(t)
    sink.add(shown[0], 1.2)
    sink.add(rb.card(a.end_text, "an undo button for AI agents", rb.TEAL), 2.0)
    sink.finish(a.out)


if __name__ == "__main__":
    main()
