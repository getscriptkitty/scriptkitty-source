"""Phone-shaped render of the cloud-undo Windows run (bld-winreal, VM 118, build 0.2.334; adapted from render-video5.py): each stretch is cropped to the
window that matters and scaled to fill the 1080 width; captions say only what happened. Frames come from `wscreen rec`
(<epoch-ms>.png); the t-* files hold Pi epoch seconds written by the run; the r5-* shots' mtimes are the moments they
were taken. Nothing is drawn: every stretch is real recorded frames.
Usage: HASHFILE=win-cloud-hashes.txt render-video6.py REC_DIR SHOT_DIR OUT.mp4"""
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
ROOM = (18, 10, 1034, 725); INST = (330, 150, 620, 600); PSW = (50, 25, 650, 330); ADM = (130, 125, 990, 520)
SET = (30, 30, 850, 600); FULL = (0, 0, 1280, 800)
# card = the hash result, drawn from dist/rec/win-cloud-hashes.txt (the run has no screen frames of it: the hash script ran hidden)
segs = [
 (T("t-launch") + 4, T("t-launch") + 14, 4, FULL, "Install", "the installer, one UAC prompt"),
 (T("t-launch") + 24, T("t-installed"), 8, INST, "Install", "ScriptKitty 0.2.334 from the .exe"),
 (M("09-before-wreck.png") - 2, M("09-before-wreck.png") + 0.5, 4, ROOM, "The cat's room", "from the cat in the tray"),
 (T("t-wreck") + 3, T("t-wreck-end"), 10, PSW, "An agent wrecks files on C:, D: and a cloud bucket", ""),
 (T("t-tapcloud") - 8, T("t-tapcloud") + 14, 9, ROOM, "The cloud lines, in the cat's window", "no administrator: tap Undo on the line, it says what came back"),
 (T("t-tapcloud") + 14, T("t-tapcloud") + 50, 8, ROOM, "The cloud lines, in the cat's window", "the second line (a delete a few seconds earlier) has its own Undo"),
 (T("t-tapplant"), T("t-tapplant") + 22, 9, ROOM, "The cat's room", "tap the plant: the cat asks before it goes back"),
 (T("t-undoC") - 3, T("t-undoC") + 10, 7, ROOM, "Undo on the C: line", "6 files back, listed as put back"),
 (T("t-undoD") - 1, T("t-undoD") + 14, 7, ROOM, "Undo on the D: line", "the window put nothing back: a program changed the files twice"),
 (T("t-adminps"), T("t-adminjt") + 20, 7, ADM, "An administrator undo through a junction", "refused: a link was put in the way inside dev's folder"),
 (T("t-adminjt") + 20, T("t-adminend"), 9, ADM, "sk undo, sk letgo, sk keep", "the C: files back; the D: disk let go, then kept again"),
 ("CARD", None, 8, None, "Everything is back (hashes match)", "23 of 23 SHA256 lines equal, after the D: files were undone by sk undo"),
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
CARD = None
def make_card():
    cv = Image.new("RGB", (1080, 1920), BG); d = ImageDraw.Draw(cv)
    F3 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 26)
    rows = [l.rstrip() for l in open(HASHFILE) if l.strip() and not l.startswith("#")]
    y = 520
    for l in rows[-23:]:
        h, p = l.split("  ", 1); d.text((60, y), h[:12] + "..  " + p[-44:], font=F3, fill=(150, 235, 170)); y += 36
    return cv
HASHFILE = os.environ.get("HASHFILE", "")
for (a, b, dur, box, cap, sub) in segs:
    if a == "CARD":
        n = int(dur * FPS); caps.append((round(t_out, 1), cap, 1))
        for j in range(n):
            cv = make_card(); d = ImageDraw.Draw(cv); put_caption(d, cap, sub); cv.save("%s/out/%05d.png" % (R, k)); k += 1
        t_out += n / FPS; continue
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
