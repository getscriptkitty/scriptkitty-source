#!/usr/bin/env python3
"""frames2mp4: a folder of screenshots -> a vertical 1080x1920 H.264 phone mp4.

usage: frames2mp4.py [-h] -o OUT [--fps FPS] [--title T] [--subtitle S] [--end-text T]
                     [--caption-file JSON] [--max-gap SEC] [--same-cap SEC] FRAMES_DIR

  Files: *.png / *.ppm / *.jpg, any landscape size. Time comes from the names when they carry a timestamp
  (epoch seconds or ms, or YYYYMMDD-HHMMSS); otherwise they are a sequence shown at --fps (default 2).
  Captions JSON: [{"t": seconds, "text": "..."}]  t = seconds from the first frame (after the title card).
"""
import argparse, os, re, sys, calendar, time, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recbase as rb
from PIL import Image

EXT = (".png", ".ppm", ".jpg", ".jpeg", ".bmp")


def stamp(name):
    stem = os.path.splitext(name)[0]
    m = re.search(r"(\d{8})[-_T](\d{6})", stem)
    if m:
        return calendar.timegm(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
    nums = re.findall(r"\d+(?:\.\d+)?", stem)
    if not nums:
        return None
    v = float(nums[-1])
    if v >= 1e11: return v / 1000.0
    if v >= 1e8: return v
    return None


def main():
    ap = argparse.ArgumentParser(prog="frames2mp4.py", description="screenshots -> 1080x1920 phone mp4")
    ap.add_argument("frames", help="folder of screenshots")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--fps", type=float, default=2.0, help="for sequence-numbered names (default 2 frames per second)")
    ap.add_argument("--title"); ap.add_argument("--subtitle"); ap.add_argument("--end-text", default="ScriptKitty")
    ap.add_argument("--caption-file")
    ap.add_argument("--max-gap", type=float, default=2.0, help="longest a frame stays on screen (default 2 s)")
    ap.add_argument("--same-cap", type=float, default=0.8, help="longest a run of identical frames stays (default 0.8 s)")
    a = ap.parse_args()
    if not os.path.isdir(a.frames):
        rb.die("not a folder: " + a.frames)
    names = sorted(f for f in os.listdir(a.frames) if f.lower().endswith(EXT))
    if not names:
        rb.die("no screenshots in " + a.frames)
    caps = rb.load_captions(a.caption_file)
    st = [stamp(n) for n in names]
    if all(s is not None for s in st):
        order = sorted(range(len(names)), key=lambda i: st[i])
        names = [names[i] for i in order]; times = [st[i] for i in order]
    else:
        times = [i / a.fps for i in range(len(names))]
    avail = rb.H - rb.BAND
    sink = rb.Sink()
    sink.add(rb.card(a.title or "ScriptKitty", a.subtitle), 2.0)
    # durations: gap to the next frame, capped; identical neighbours merge and are capped shorter
    items = []
    for i, n in enumerate(names):
        try:
            im = Image.open(os.path.join(a.frames, n)).convert("RGB")
        except OSError as e:
            rb.die("cannot read %s: %s" % (n, e))
        gap = (times[i + 1] - times[i]) if i + 1 < len(names) else 1.5
        key = hashlib.md5(im.resize((64, 36)).tobytes()).hexdigest()
        if items and items[-1][2] == key:
            items[-1][1] += gap; items[-1][3] += 1
        else:
            items.append([im, gap, key, 1])
    out_t = 0.0
    for im, dur, key, cnt in items:
        dur = max(0.15, min(dur, a.same_cap if cnt > 1 else a.max_gap))
        s = rb.W / im.width
        h = round(im.height * s)
        if h > avail - 40:
            s = (avail - 40) / im.height
        im2 = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        cv = rb.base_canvas()
        cv.paste(im2, ((rb.W - im2.width) // 2, rb.BAND + (avail - im2.height) // 2))
        rb.draw_caption(cv, rb.caption_at(caps, out_t))
        sink.add(cv, dur)
        out_t += dur
    sink.add(rb.card(a.end_text, "an undo button for AI agents", rb.TEAL), 2.0)
    sink.finish(a.out)


if __name__ == "__main__":
    main()
