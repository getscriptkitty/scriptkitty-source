#!/usr/bin/env python3
"""captions.py T MARKERS.json OUT.json [--max-pause S] [--max-seconds S]
Turns the driver's markers (real seconds from the start of the recording) into the caption list for tools/rec/tty2mp4.py,
using the same clock squeeze tty2mp4 applies (pauses capped, typed echo sped up, optional --max-seconds)."""
import argparse, json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools", "rec"))
import tty2mp4  # noqa: E402

TEXTS = {
    "install": "1. Install (one line). Test VM, served locally",
    "watching": "2. The cat is watching",
    "agent": "3. A real AI agent cleans up the project",
    "did": "4. What the agent did",
    "back": "5. One command: sk back",
    "restored": "6. Everything is back (same hashes)",
    "uninstall": "7. Uninstall",
}
ap = argparse.ArgumentParser()
ap.add_argument("timing"); ap.add_argument("markers", help="markers.json from the driver (else found in the recording)"); ap.add_argument("out")
ap.add_argument("--output-file", help="the script O file, for the markers-less case")
ap.add_argument("--max-pause", type=float, default=2.0); ap.add_argument("--max-seconds", type=float, default=0)
a = ap.parse_args()
ev = tty2mp4.read_timing(a.timing)
chunks, real = [], 0.0
for delay, n in ev:
    real += delay
    d = min(delay, a.max_pause)
    if n <= 3 and d < 1.0:
        d = min(d, 0.12) * 0.5
    chunks.append((real, d))
total = sum(d for _, d in chunks)
k = a.max_seconds / total if a.max_seconds and total > a.max_seconds else 1.0
caps, comp, i = [], 0.0, 0
if os.path.exists(a.markers):
    marks = json.load(open(a.markers))
else:   # the driver's markers.json was lost (14 Nov, the final Ctrl-D closed the recorder before it was written): find the
    # phases in the recording itself. Each phase starts with a typed `clear`, whose output is ESC[H ESC[2J; the 1st, 2nd,
    # 4th, 5th, 7th, 8th and 9th are the phase starts (the 3rd and 6th only clear the screen again before an ls).
    raw = open(a.output_file, "rb").read().split(b"\n", 1)[1]
    pos, offs = 0, []
    while True:
        pos = raw.find(b"\x1b[H\x1b[2J", pos)
        if pos < 0:
            break
        offs.append(pos); pos += 1
    starts = [offs[i] for i in (0, 1, 3, 4, 6, 7, 8)]
    marks, byte, r = [], 0, 0.0
    bounds = []
    for delay, n in ev:
        r += delay; byte += n; bounds.append((byte, r))
    for label, off in zip(("install", "watching", "agent", "did", "back", "restored", "uninstall"), starts):
        marks.append({"label": label, "t_real": next(rr for bb, rr in bounds if bb >= off) - 0.4})
cum = []
for r, d in chunks:
    comp += d * k
    cum.append((r, comp - d * k))
for m in marks:
    t = next((c for r, c in cum if r >= m["t_real"]), comp)
    caps.append({"t": round(t, 2), "text": TEXTS[m["label"]]})
json.dump(caps, open(a.out, "w"), indent=1)
print("body %.1f s squeezed to %.1f s; captions: %s" % (total, total * k, [c["t"] for c in caps]))
