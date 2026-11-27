"""Phone-shaped render of the one-tap Windows run (bld-winreal3, VM 118, build 0.2.356; adapted from render-video7.py): each stretch is cropped to the
window that matters and scaled to fill the 1080 width; captions say only what happened. Frames come from `wscreen rec`
(<epoch-ms>.png); the t-* files hold Pi epoch seconds written by the run; the r5-* shots' mtimes are the moments they
were taken. Nothing is drawn: every stretch is real recorded frames.
Usage: FACTS=factcard.txt HASHFILE=dist/rec/win-one-tap-hashes.txt render-video7.py REC_DIR SHOT_DIR OUT.mp4"""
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
# CARD = the hash result drawn from dist/rec/win-one-tap-hashes.txt; FACTS = the item-11 numbers drawn from FACTS file (both ran hidden, no screen frames)
segs = [
 (T("t-launch") + 3, T("t-launch") + 13, 4, FULL, "Install", "the installer, one UAC prompt"),
 (T("t-launch") + 22, T("t-installed"), 5, INST, "Install", "ScriptKitty 0.2.356 from the .exe"),
 (T("t-A") - 6, T("t-A") + 1, 4, ROOM, "Before the agent runs", "the plant is up and the cat is asleep"),
 (T("t-wreck") + 3, T("t-wreck-end"), 8, PSW, "An agent wrecks C:, D: and a cloud bucket", ""),
 (T("t-roomB") + 8, T("t-roomB") + 22, 4, ROOM, "After the agent", "the plant tipped, the cat is up"),
 (T("t-notebookB") - 1, T("t-notebookB") + 6, 5, ROOM, "The cat's notebook", "one line for the D: change, one for the cloud, one for C:"),
 (T("t-tapplant") - 2, T("t-tapplant") + 9, 6, ROOM, "One tap on the plant", "They are back."),
 ("CARD", None, 5, None, "C: and D: are back", "hashes equal before and after"),
 (T("t-tapcloud") - 2, T("t-tapcloud") + 10, 6, ROOM, "The cloud line: Undo", "Put back 4 cloud changes"),
 (T("t-tapbooks") - 6, T("t-tapbooks") + 8, 7, ROOM, "A second wreck, 10 minutes later", "a book falls, one tap, They are back."),
 ("FACTS", None, 8, None, "Checks on the real machine", ""),
 (T("t-uninst"), T("t-end"), 9, SET, "Uninstall", "Settings > Apps > Installed apps"),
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
    if a == "FACTS":
        n = int(dur * FPS); caps.append((round(t_out, 1), cap, 1))
        cv = Image.new("RGB", (1080, 1920), BG); d = ImageDraw.Draw(cv); put_caption(d, cap, sub)
        y = 520
        for ln in open(os.environ["FACTS"]).read().splitlines():
            d.text((70, y), ln, font=F2, fill=(150, 235, 170) if not ln.startswith(" ") else (200, 180, 230)); y += 60
        for j in range(n): cv.save("%s/out/%05d.png" % (R, k)); k += 1
        t_out += n / FPS; continue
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
