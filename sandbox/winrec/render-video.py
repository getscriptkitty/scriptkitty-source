import os, sys, json, hashlib, subprocess
from PIL import Image
S = os.environ.get("SK_SCRATCH", os.path.join(os.environ.get("TMPDIR", "/tmp"), "sk-winrec"))   # frames/, t-launch, t-wreck
SH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "dist", "rec", "win-shots")
MAXGAP, SAMECAP = float(sys.argv[1]), float(sys.argv[2])
mt = lambda p: os.path.getmtime(p)
names = sorted(os.listdir(S + "/frames")); times = [int(n[:-4]) / 1000 for n in names]
t_launch = float(open(S + "/t-launch").read()); t_wreck = float(open(S + "/t-wreck").read())
# the room appears: first dark frame after the install finished
t_done = mt(SH + "/02-complete.png")
room = None
for n, t in zip(names, times):
    if t > t_done + 5:
        im = Image.open(S + "/frames/" + n).convert("L")
        if im.getpixel((500, 300)) < 30 and im.getpixel((300, 100)) < 40:
            room = t; break
marks = [(t_launch - 2, "Install"), (room or t_done + 25, "The cat's room"), (t_wreck - 1, "An agent wrecks files on C:, D: and a cloud bucket"),
         (mt(SH + "/06-room-after-wreck-still-calm.png") - 12, "The room stayed calm here (not yet explained)"),
         (mt(S + "/u1.png") - 6, "Undo: one command in an administrator window"),
         (mt(SH + "/09-sk-back.png") - 55, "sk back: the files and the cloud bucket come back"),
         (mt(SH + "/10-hashes-match.png") - 7, "Everything is back (hashes match)"),
         (mt(S + "/a1.png") - 8, "Uninstall")]
t_back = mt(SH + "/09-sk-back.png"); t_hash = mt(SH + "/10-hashes-match.png"); t_u1 = mt(S + "/u1.png"); t_a1 = mt(S + "/a1.png")
def step(t):
    if t_launch + 12 < t < t_done - 12: return 12            # installer progress
    if (room or t_done) + 10 < t < t_wreck - 10: return 15     # making the cloud engine, projects, bucket
    if t_wreck + 25 < t < t_u1 - 8: return 6                   # after the wreck: looking at the room and notebook
    if t_back - 52 < t < t_back - 12: return 10                # waiting for sk back
    if t_hash + 4 < t < t_a1 - 10: return 8
    if t_a1 + 20 < t: return 5
    return 1.0
import shutil
TH = S + "/thin"; shutil.rmtree(TH, ignore_errors=True); os.makedirs(TH)
last = 0; keep = []
for n, t in zip(names, times):
    if t - last >= step(t):
        os.symlink(S + "/frames/" + n, TH + "/" + n); keep.append((n, t)); last = t
names = [k[0] for k in keep]; times = [k[1] for k in keep]
FR = TH
# replicate frames2mp4 durations to find each marker's output time
items = []
for i, (n, t) in enumerate(zip(names, times)):
    gap = (times[i + 1] - t) if i + 1 < len(names) else 1.5
    im = Image.open(FR + "/" + n).convert("RGB")
    key = hashlib.md5(im.resize((64, 36)).tobytes()).hexdigest()
    if items and items[-1][2] == key:
        items[-1][1] += gap; items[-1][3] += 1
    else:
        items.append([t, gap, key, 1])
out_t, caps = 0.0, []
mi = 0
marks.sort()
for t, gap, key, cnt in items:
    while mi < len(marks) and marks[mi][0] <= t:
        caps.append({"t": round(out_t, 2), "text": marks[mi][1]}); mi += 1
    out_t += max(0.15, min(gap, SAMECAP if cnt > 1 else MAXGAP))
json.dump(caps, open(S + "/caps.json", "w"), indent=1)
print("output seconds (without cards):", round(out_t, 1), caps)
