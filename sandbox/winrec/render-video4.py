"""Phone-shaped render of the Windows run (fin-winrec4, VM 118, build 0.2.307): each stretch is cropped to the window that
matters and scaled to fill the 1080 width; captions say only what happened. Frames come from `wscreen rec`, named
<epoch-ms>.png; the t-* files hold Pi epoch seconds written by the run; the r4-* shots' mtimes are the moments they
were taken. The "hashes" stretch is a drawn card (nothing visible was recorded for it) made from hash-verdict text.
Usage: render-video4.py REC_DIR SHOT_DIR OUT.mp4 VERDICT_TXT"""
import os, sys, subprocess, shutil
from PIL import Image, ImageDraw, ImageFont
R, SH, OUT, VERDICT = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
T = lambda n: float(open(R + "/" + n).read())
M = lambda n: os.path.getmtime(SH + "/" + n)
names = sorted(os.listdir(R + "/frames")); times = [int(n[:-4]) / 1000 for n in names]
FPS = 5
BG = (18, 10, 30)
F1 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 58)
F2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 38)
F3 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 34)
ROOM = (18, 10, 1034, 725); INST = (330, 150, 620, 600); PSW = (50, 25, 650, 330); ADM2 = (112, 105, 980, 510)
SET = (40, 30, 850, 640)
CARD = "card"
segs = [
 (T("t-launch") + 3, M("r4-02-complete.png") + 3, 14, INST, "Install", "the installer, one UAC prompt"),
 (M("r4-03-tray.png") - 2, M("r4-04-room-calm.png") + 1, 5, (0, 0, 1280, 800), "The cat's room", "from the cat in the tray"),
 (M("r4-06b-before-wreck2.png") - 4, M("r4-06b-before-wreck2.png") + 1, 4, ROOM, "The cat's room", "calm, the cat asleep on the couch"),
 (T("t-wreck2") + 4, M("r4-07c-wreck2-done.png") + 2, 10, PSW, "An agent wrecks files on C:, D: and a cloud bucket", ""),
 (M("r4-08b-room-after-wreck2.png") - 3, M("r4-08b-room-after-wreck2.png") + 4, 6, ROOM, "The cat noticed", "the cat woke and a book fell"),
 (M("r4-13-notebook-cloud-card.png") - 5, M("r4-13-notebook-cloud-card.png") + 1, 6, ROOM, "The cloud bucket: the notebook's one command", "the cat's notebook shows it"),
 (T("t-skback") - 1, T("t-skback") + 22, 13, ADM2, "The cloud bucket: the notebook's one command", "copied from the card; 3 objects back, the bucket only in part"),
 (T("t-tapbook"), M("r4-15-tap-book-b.png") + 3, 10, ROOM, "Undo from the cat's room", "tap the books: C: is back, the cat says so"),
 (M("r4-16-notebook-D-card.png") - 3, T("t-undoD") + 9, 8, ROOM, "Undo from the cat's room", "D: from the notebook: nothing was put back"),
 (CARD, CARD, 7, None, "Hashes: 18 of 23 equal", "D: 5 files still junk"),
 (T("t-uninst"), T("t-end"), 14, SET, "Uninstall", "Settings > Apps > Installed apps"),
]
verdict = [l.rstrip() for l in open(VERDICT)][:10]
shutil.rmtree(R + "/out", ignore_errors=True); os.makedirs(R + "/out")


def put_caption(d, cap, sub):
    words, lines, cur = cap.split(), [], ""
    for wd in words:
        if len(cur) + len(wd) + 1 > 28 and cur: lines.append(cur); cur = wd
        else: cur = (cur + " " + wd).strip()
    lines.append(cur); yy = 60
    for ln in lines: d.text((540, yy), ln, font=F1, fill=(255, 190, 240), anchor="ma"); yy += 72
    if sub:
        sw, sl, sc = sub.split(), [], ""
        for wd in sw:
            if len(sc) + len(wd) + 1 > 40 and sc: sl.append(sc); sc = wd
            else: sc = (sc + " " + wd).strip()
        sl.append(sc)
        for ln in sl: d.text((540, yy + 6), ln, font=F2, fill=(200, 180, 230), anchor="ma"); yy += 46


k = 0; caps = []; t_out = 0.0
for (a, b, dur, box, cap, sub) in segs:
    idx = [] if a == CARD else [i for i, t in enumerate(times) if a <= t <= b]
    if not idx and a != CARD: idx = [min(range(len(times)), key=lambda i: abs(times[i] - a))]
    n = max(1, int(dur * FPS)); caps.append((round(t_out, 1), cap, len(idx)))
    for j in range(n):
        cv = Image.new("RGB", (1080, 1920), BG); d = ImageDraw.Draw(cv)
        if a == CARD:
            yy = 420
            d.text((540, yy), "SHA256 before the wreck vs after the undos", font=F2, fill=(255, 255, 255), anchor="ma"); yy += 90
            for ln in verdict[1:]:
                d.text((60, yy), ln[:44], font=F3, fill=(230, 220, 250)); yy += 50
            d.text((540, 1500), "drawn from the run's hash files", font=F3, fill=(170, 150, 200), anchor="ma"); d.text((540, 1550), "(the compare ran out of sight)", font=F3, fill=(170, 150, 200), anchor="ma")
        else:
            i = idx[min(len(idx) - 1, int(j * len(idx) / n))]
            im = Image.open(R + "/frames/" + names[i]).convert("RGB")
            x, y, w, h = box
            im = im.crop((x, y, x + w, y + h)); s = 1080 / w
            im = im.resize((1080, int(h * s)), Image.LANCZOS)
            top = 300 + max(0, (1500 - im.height) // 2); cv.paste(im, (0, min(top, 1920 - im.height)))
        put_caption(d, cap, sub)
        cv.save("%s/out/%05d.png" % (R, k)); k += 1
    t_out += n / FPS
print("frames", k, "seconds", round(t_out, 1)); print(caps)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", R + "/out/%05d.png", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-crf", "26", "-vf", "fps=15", OUT], check=True)
