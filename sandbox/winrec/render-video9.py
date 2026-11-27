"""Demo clip of the go-back on a real Windows (bld-winreal6, VM 118, build 0.2.407; adapted from render-video8.py).
Every picture is a real recorded frame of the ScriptKitty window only: `wscreen rec` frames (<epoch-ms>.png) already cropped
below y=60 (the title bar, where the window's secret address sits) and OCR-checked for "127.0" and "/s/" by ocrframes. The caption
strip and the last card are drawn text; they carry no address. Waiting stretches are cut; the played stretches run in about real time (the rec took a frame every 0.5 s).
Usage: render-video9.py FRAMEDIR TIMEDIR HASHFILE OUT.mp4
  TIMEDIR holds t-wreck, t-wreck-end, t-nb, t-tap, t-goback (Pi epoch seconds, written by the run); HASHFILE is the after-hash table."""
import os, sys, subprocess, shutil
from PIL import Image, ImageDraw, ImageFont
FD, TD, HF, OUT = sys.argv[1:5]
T = lambda n: float(open(os.path.join(TD, n)).read())
names = sorted(x for x in os.listdir(FD) if x.endswith(".png")); times = [int(n[:-4]) / 1000 for n in names]
WIN = (18, 0, 1052, 674)             # the window inside a cropped frame (y already cut at 60)
FPS = 2
BG = (18, 10, 30)
F1 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
F2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
W, H = WIN[2] - WIN[0], WIN[3] - WIN[1]; CAP = 96
segs = [(times[0] + 2, T("t-wreck") - 1, "Ten files on D:, kept by ScriptKitty", "the room, before the script runs"),
        (T("t-wreck") - 1, T("t-wreck-end") + 6, "A script overwrites 4 files and deletes 6", "the wreck takes about 3 seconds"),
        (T("t-nb") + 1, T("t-tap") - 2, "The cat's notebook", "one line for the whole wreck"),
        (T("t-tap") - 1, T("t-goback") + 7, "One tap: Go back to before this", "then Go back"),
        (T("t-goback") + 7, T("t-goback") + 14, "The files are put back", "each one is noted in the notebook")]
out = os.path.join(os.path.dirname(OUT) or ".", "_r9"); shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
n = 0


def card(lines, i):
    im = Image.new("RGB", (W, H + CAP), BG); d = ImageDraw.Draw(im); y = 70
    for s, f in lines:
        d.text((40, y), s, font=f, fill=(240, 220, 255)); y += 44
    return im


def put(im, name_i):
    im.save(os.path.join(out, "f%05d.png" % name_i))


for a, b, c1, c2 in segs:
    sel = [i for i, t in enumerate(times) if a <= t <= b]
    for i in sel:
        fr = Image.open(os.path.join(FD, names[i])).convert("RGB").crop(WIN)
        im = Image.new("RGB", (W, H + CAP), BG); im.paste(fr, (0, 0)); d = ImageDraw.Draw(im)
        d.text((24, H + 10), c1, font=F1, fill=(255, 190, 240)); d.text((24, H + 54), c2, font=F2, fill=(200, 180, 230))
        put(im, n); n += 1
rows = [l.rstrip() for l in open(HF) if l.strip()]
eq = [l for l in rows if l.startswith("EQUAL")]
lines = [("D:\\demo, 10 files, SHA-256 checked", F1), ("%d of 10 equal to the hash taken before the wreck" % len(eq), F1), ("", F2)]
for l in rows[:10]:
    p = l.split()
    lines.append(("%s  %s...  %s" % (p[0], p[1][:12], p[2].split("\\")[-1]), F2))
card_im = card(lines[:14], 0)
for _ in range(FPS * 6):
    put(card_im, n); n += 1
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", os.path.join(out, "f%05d.png"), "-vf", "format=yuv420p",
                "-c:v", "libx264", "-crf", "27", OUT], check=True)
print(OUT, os.path.getsize(OUT), "bytes,", n, "frames,", round(n / FPS, 1), "s; frames kept in", out)
