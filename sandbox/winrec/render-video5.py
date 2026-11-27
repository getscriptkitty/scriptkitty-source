"""Phone-shaped render of the final Windows run (fin-winrec5, VM 118, build 0.2.311): each stretch is cropped to the
window that matters and scaled to fill the 1080 width; captions say only what happened. Frames come from `wscreen rec`
(<epoch-ms>.png); the t-* files hold Pi epoch seconds written by the run; the r5-* shots' mtimes are the moments they
were taken. Nothing is drawn: every stretch is real recorded frames.
Usage: render-video5.py REC_DIR SHOT_DIR OUT.mp4"""
import os, sys, subprocess, shutil
from PIL import Image, ImageDraw, ImageFont
R, SH, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
T = lambda n: float(open(R + "/" + n).read())
M = lambda n: os.path.getmtime(SH + "/" + n)
names = sorted(os.listdir(R + "/frames")); times = [int(n[:-4]) / 1000 for n in names]
FPS = 5
BG = (18, 10, 30)
F1 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 58)
F2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 38)
ROOM = (18, 10, 1034, 725); INST = (330, 150, 620, 600); PSW = (50, 25, 650, 330); ADM = (30, 50, 975, 470)
SET = (30, 30, 850, 600); FULL = (0, 0, 1280, 800)
segs = [
 (T("t-launch") + 2, M("r5-02-complete.png") + 3, 14, INST, "Install", "the installer, one UAC prompt"),
 (M("r5-03-tray.png") - 2, M("r5-04-room-calm.png") + 1, 5, FULL, "The cat's room", "from the cat in the tray"),
 (M("r5-06-before-wreck.png") - 4, M("r5-06-before-wreck.png") + 1, 4, ROOM, "The cat's room", "calm, the cat asleep on the couch"),
 (T("t-wreck") + 4, M("r5-07-wreck-done.png") + 2, 10, PSW, "An agent wrecks files on C:, D: and a cloud bucket", ""),
 (M("r5-08-room-after-wreck.png") - 3, M("r5-08-room-after-wreck.png") + 4, 6, ROOM, "The cat noticed", "the cat woke and the plant fell"),
 (T("t-tapplant"), M("r5-10-tap-b.png") + 3, 10, ROOM, "Undo from the cat's room", "tap the plant: C: is back, the cat says so"),
 (M("r5-12-nb-D.png") - 2, T("t-undoD") + 3, 5, ROOM, "Undo from the cat's room", "D: from the notebook: Undo on the D: line"),
 (M("r5-13b-undoD-top.png") - 1, M("r5-13b-undoD-top.png") + 3, 5, ROOM, "Undo from the cat's room", "the notebook lists the D: files it put back"),
 (M("r5-16-nb-bucket-card.png") - 2, M("r5-16-nb-bucket-card.png") + 1, 6, ROOM, "The cloud bucket: the notebook's sk undo", "the notebook's cloud lines: sk undo 483 for the bucket, one per object"),
 (M("r5-18-adminps.png"), T("t-undoobjs") + 30, 14, ADM, "The cloud bucket: the notebook's sk undo", "four sk undo lines from the notebook in an administrator PowerShell: the bucket made again empty, then 3 objects back"),
 (T("t-hashes"), T("t-hashes-end"), 10, ADM, "Everything is back (hashes match)", "23 of 23 SHA256 lines equal"),
 (T("t-uninst"), T("t-end"), 14, SET, "Uninstall", "Settings > Apps > Installed apps"),
]
shutil.rmtree(R + "/out", ignore_errors=True); os.makedirs(R + "/out")


def wrap(s, n):
    out, cur = [], ""
    for wd in s.split():
        if len(cur) + len(wd) + 1 > n and cur: out.append(cur); cur = wd
        else: cur = (cur + " " + wd).strip()
    return out + [cur]


def put_caption(d, cap, sub):
    yy = 60
    for ln in wrap(cap, 28): d.text((540, yy), ln, font=F1, fill=(255, 190, 240), anchor="ma"); yy += 72
    if sub:
        for ln in wrap(sub, 40): d.text((540, yy + 6), ln, font=F2, fill=(200, 180, 230), anchor="ma"); yy += 46


k = 0; caps = []; t_out = 0.0
for (a, b, dur, box, cap, sub) in segs:
    idx = [i for i, t in enumerate(times) if a <= t <= b]
    if not idx: idx = [min(range(len(times)), key=lambda i: abs(times[i] - a))]
    n = max(1, int(dur * FPS)); caps.append((round(t_out, 1), cap, len(idx)))
    for j in range(n):
        cv = Image.new("RGB", (1080, 1920), BG); d = ImageDraw.Draw(cv)
        i = idx[min(len(idx) - 1, int(j * len(idx) / n))]
        im = Image.open(R + "/frames/" + names[i]).convert("RGB")
        x, y, w, h = box
        im = im.crop((x, y, x + w, y + h)); s = 1080 / w
        im = im.resize((1080, int(h * s)), Image.LANCZOS)
        top = 300 + max(0, (1500 - im.height) // 2); cv.paste(im, (0, min(top, 1920 - im.height)))
        put_caption(d, cap, sub)
        cv.save("%s/out/%05d.png" % (R, k)); k += 1
    t_out += n / FPS
print("frames", k, "seconds", round(t_out, 1))
for c in caps: print(c)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", R + "/out/%05d.png", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-crf", "26", "-vf", "fps=15", OUT], check=True)
