"""Phone-shaped render of the Windows run (fin-winrec3): each stretch is cropped to the window that matters and
scaled to fill the 1080 width; captions say only what happened. Frames come from `wscreen rec`, named <epoch-ms>.png,
and the t-* files hold Pi epoch seconds written by the run. Usage: render-video3.py REC_DIR SHOT_DIR OUT.mp4"""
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
ROOM = (18, 10, 1034, 725); INST = (330, 150, 620, 600); PSW = (50, 25, 650, 330); ADM = (30, 55, 640, 260)
HASH = (30, 95, 500, 90); SET = (40, 30, 850, 640)
# (start, end, output seconds, crop box, caption, sub-caption)
segs = [
 (T("t-launch") + 3, M("02-complete.png") + 3, 14, INST, "Install", "the installer, one UAC prompt"),
 (M("03-tray.png") - 2, M("04-room-calm.png") + 1, 5, (0, 0, 1280, 800), "The cat's room", "from the cat in the tray"),
 (M("06-before-wreck.png") - 4, M("06-before-wreck.png") + 1, 4, ROOM, "The cat's room", "calm, the cat asleep on the couch"),
 (T("t-wreck") + 4, M("07b-wreck-done.png") + 2, 11, PSW, "An agent wrecks files on C:, D: and a cloud bucket", ""),
 (M("08-room-after-wreck.png") - 3, T("t-tap"), 8, ROOM, "The cat noticed", "the plant tipped and the cat woke"),
 (T("t-tap"), M("10-tap2-b.png") + 3, 12, ROOM, "Undo from the cat's room", "tap the tipped plant: C: is back"),
 (M("11b-notebook.png") - 3, T("t-undoD") + 12, 9, ROOM, "Undo from the cat's room", "D: from the notebook's Undo"),
 (T("t-admin"), T("t-admin") + 8, 5, (0, 0, 1280, 800), "The cloud bucket: one sk back", "administrator PowerShell (UAC)"),
 (T("t-wreck2") + 2, T("t-wreck2") + 24, 7, PSW, "The cloud bucket: one sk back", "second try: the agent deletes the bucket again"),
 (T("t-skback3") - 1, T("t-skback3") + 23, 14, ADM, "The cloud bucket: one sk back", "sk back 21:40"),
 (T("t-hash") + 21, T("t-hash") + 31, 6, HASH, "Everything is back (hashes match)", "23 of 23 SHA256 lines equal"),
 (T("t-uninst"), T("t-end"), 14, SET, "Uninstall", "Settings > Apps > Installed apps"),
]
shutil.rmtree(R + "/out", ignore_errors=True); os.makedirs(R + "/out")
k = 0; caps = []; t_out = 0.0
for (a, b, dur, box, cap, sub) in segs:
    idx = [i for i, t in enumerate(times) if a <= t <= b] or [min(range(len(times)), key=lambda i: abs(times[i] - a))]
    n = max(1, int(dur * FPS)); caps.append((round(t_out, 1), cap, len(idx)))
    for j in range(n):
        i = idx[min(len(idx) - 1, int(j * len(idx) / n))]
        im = Image.open(R + "/frames/" + names[i]).convert("RGB")
        x, y, w, h = box
        im = im.crop((x, y, x + w, y + h)); s = 1080 / w
        im = im.resize((1080, int(h * s)), Image.LANCZOS)
        cv = Image.new("RGB", (1080, 1920), BG); d = ImageDraw.Draw(cv)
        top = 300 + max(0, (1500 - im.height) // 2); cv.paste(im, (0, min(top, 1920 - im.height)))
        # caption wraps at ~28 chars
        words, lines, cur = cap.split(), [], ""
        for wd in words:
            if len(cur) + len(wd) + 1 > 28 and cur: lines.append(cur); cur = wd
            else: cur = (cur + " " + wd).strip()
        lines.append(cur); yy = 60
        for ln in lines: d.text((540, yy), ln, font=F1, fill=(255, 190, 240), anchor="ma"); yy += 72
        if sub: d.text((540, yy + 6), sub, font=F2, fill=(200, 180, 230), anchor="ma")
        cv.save("%s/out/%05d.png" % (R, k)); k += 1
    t_out += n / FPS
print("frames", k, "seconds", round(t_out, 1)); print(caps)
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", R + "/out/%05d.png", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-crf", "26", "-vf", "fps=15", OUT], check=True)
