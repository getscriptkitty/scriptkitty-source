#!/usr/bin/env python3
"""Writes ../fonts.css with the woff2 files of this folder inline, so the site needs no font requests at all."""
import base64, os
HERE = os.path.dirname(os.path.abspath(__file__))
FACES = [("Lato", 400, "lato-400"), ("Lato", 700, "lato-700"), ("Lato", 900, "lato-900"),
         ("Plex Mono", 400, "plexmono-400"), ("Silkscreen", 400, "silkscreen-400")]
out = ["/* Lato, IBM Plex Mono and Silkscreen, SIL Open Font License 1.1: see fonts/OFL.txt. Written by fonts/embed.py. */"]
for fam, wt, name in FACES:
    data = base64.b64encode(open(os.path.join(HERE, name + ".woff2"), "rb").read()).decode()
    out.append("@font-face{font-family:'%s';font-weight:%d;font-style:normal;font-display:swap;"
               "src:url(data:font/woff2;base64,%s) format('woff2')}" % (fam, wt, data))
open(os.path.join(HERE, "..", "fonts.css"), "w").write("\n".join(out) + "\n")
