#!/usr/bin/env python3
"""ui/room/draw.py: the room, drawn pixel by pixel.

Stage one of the new look: three still pictures of one living room, nothing wired to the engine.
Every pixel is set by this file from one palette of 24 colours. Nothing is fetched, nothing comes
from an image model, no font of the system is used: the letters are the small alphabet below.

    python3 ui/room/draw.py OUT_DIR

writes night/afternoon/evening, each as a wide picture (240x135, shown 4 times as big) and as a
tall one for a phone (135x240, shown 3 times as big).
"""
import os
import sys

from PIL import Image

# ---------------------------------------------------------------- the one palette

PALETTE = [
    ("INK",     "#0B0614"),   # 0  the deepest dark
    ("NIGHT",   "#150B26"),   # 1
    ("WALL",    "#1F1136"),   # 2
    ("DUSK",    "#2B1A4A"),   # 3
    ("PLUM",    "#3A2560"),   # 4
    ("GRAPE",   "#4D3378"),   # 5
    ("IRIS",    "#6A4A9C"),   # 6
    ("VIOLET",  "#B26BFF"),   # 7
    ("LILAC",   "#D9B8FF"),   # 8
    ("PINK",    "#FF4FD8"),   # 9  the neon
    ("ROSE",    "#FF9BE8"),   # 10
    ("MILK",    "#FFE6FA"),   # 11 the cat
    ("MAGENTA", "#8A2A78"),   # 12
    ("WINE",    "#5A1A52"),   # 13
    ("AMBER",   "#FFB45E"),   # 14 daylight on wood
    ("CREAM",   "#FFE0A3"),   # 15
    ("RUST",    "#C7683C"),   # 16
    ("WOOD",    "#6E3B3A"),   # 17
    ("BARK",    "#3E2230"),   # 18
    ("TEAL",    "#3FD6C8"),   # 19 the plant, the screen
    ("PINE",    "#1E7A78"),   # 20
    ("DEEP",    "#0F3F4A"),   # 21
    ("SKY",     "#5B8CFF"),   # 22 afternoon sky
    ("HAZE",    "#A9D4FF"),   # 23
]
for _i, (_n, _h) in enumerate(PALETTE):
    globals()[_n] = _i

# The room is drawn once in its afternoon colours. Night and evening are the same pixels with each
# colour swapped for a darker or warmer one of the same 24 (what a game does with a palette swap).
TO_NIGHT = {MILK: LILAC, LILAC: IRIS, IRIS: PLUM, GRAPE: DUSK, PLUM: WALL, DUSK: NIGHT, WALL: INK, NIGHT: INK,
            VIOLET: GRAPE, PINK: MAGENTA, ROSE: MAGENTA, MAGENTA: WINE, WINE: WALL, AMBER: WOOD, CREAM: WOOD,
            RUST: BARK, WOOD: WALL, BARK: NIGHT, TEAL: PINE, PINE: DEEP, DEEP: NIGHT, SKY: GRAPE, HAZE: IRIS}
TO_EVENING = {LILAC: ROSE, IRIS: GRAPE, GRAPE: PLUM, PLUM: DUSK, DUSK: WALL, WALL: NIGHT, NIGHT: INK,
              VIOLET: IRIS, AMBER: RUST, CREAM: AMBER, RUST: WOOD, WOOD: BARK, BARK: NIGHT,
              TEAL: PINE, PINE: DEEP, DEEP: NIGHT, SKY: GRAPE, HAZE: IRIS, ROSE: MAGENTA}
SWAP = {"night": TO_NIGHT, "afternoon": {}, "evening": TO_EVENING}

# what window light does to a colour it falls on
SUN_AFTERNOON = {WOOD: AMBER, BARK: RUST, WINE: MAGENTA, MAGENTA: PINK, GRAPE: IRIS, IRIS: VIOLET, PLUM: GRAPE,
                 DUSK: PLUM, RUST: AMBER}
SUN_EVENING = {BARK: RUST, NIGHT: WOOD, INK: BARK, WINE: MAGENTA, MAGENTA: RUST, WOOD: RUST, PLUM: WINE, DUSK: WINE,
               WALL: BARK}


class Canvas:
    def __init__(self, w, h, fill=DUSK):
        self.w, self.h = w, h
        self.p = [[fill] * w for _ in range(h)]

    def px(self, x, y, c):
        if c is not None and 0 <= x < self.w and 0 <= y < self.h:
            self.p[y][x] = c

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.p[y][x]
        return None

    def rect(self, x, y, w, h, c):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.px(xx, yy, c)

    def hline(self, x0, x1, y, c):
        for xx in range(x0, x1 + 1):
            self.px(xx, y, c)

    def vline(self, x, y0, y1, c):
        for yy in range(y0, y1 + 1):
            self.px(x, yy, c)

    def sprite(self, rows, x, y, cmap, flip=False):
        for r, row in enumerate(rows):
            if flip:
                row = row[::-1]
            for i, ch in enumerate(row):
                if ch in cmap:
                    self.px(x + i, y + r, cmap[ch])

    def swap(self, table):
        for row in self.p:
            for i, v in enumerate(row):
                row[i] = table.get(v, v)

    def image(self, scale):
        im = Image.new("P", (self.w, self.h))
        pal = []
        for _, hx in PALETTE:
            pal += [int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)]
        im.putpalette(pal + [0] * (768 - len(pal)))
        im.putdata([v for row in self.p for v in row])
        return im.resize((self.w * scale, self.h * scale), Image.NEAREST)


# ---------------------------------------------------------------- the alphabet (drawn here)
# Capitals and figures stand 7 pixels tall, small letters 5, tails hang 2 below the line.
# Each letter is written as its rows, top first, split by "/". "x:" starts a small letter at the
# height of an x; "g:" is a small letter with a tail.

_GLYPHS = {
    "a": "x:##./..#/.##/#.#/.##", "b": "#../#../##./#.#/#.#/#.#/##.", "c": "x:.##/#../#../#../.##",
    "d": "..#/..#/.##/#.#/#.#/#.#/.##", "e": "x:.#./#.#/###/#../.##", "f": ".#/#./##/#./#./#./#.",
    "g": "g:.##/#.#/#.#/#.#/.##/..#/##.", "h": "#../#../##./#.#/#.#/#.#/#.#", "i": "#/./#/#/#/#/#",
    "j": "g:.#/../.#/.#/.#/.#/#.", "k": "#../#../#.#/#.#/##./#.#/#.#", "l": "#/#/#/#/#/#/#",
    "m": "x:##.#./#.#.#/#.#.#/#.#.#/#.#.#", "n": "x:##./#.#/#.#/#.#/#.#", "o": "x:.#./#.#/#.#/#.#/.#.",
    "p": "g:##./#.#/#.#/#.#/##./#../#..", "q": "g:.##/#.#/#.#/#.#/.##/..#/..#", "r": "x:#.#/##./#../#../#..",
    "s": "x:.##/#../.#./..#/##.", "t": ".../.#./###/.#./.#./.#./..#", "u": "x:#.#/#.#/#.#/#.#/.##",
    "v": "x:#.#/#.#/#.#/#.#/.#.", "w": "x:#...#/#.#.#/#.#.#/#.#.#/.#.#.", "x": "x:#.#/#.#/.#./#.#/#.#",
    "y": "g:#.#/#.#/#.#/#.#/.##/..#/##.", "z": "x:###/..#/.#./#../###",
    "A": ".##./#..#/#..#/####/#..#/#..#/#..#", "B": "###./#..#/#..#/###./#..#/#..#/###.",
    "C": ".###/#.../#.../#.../#.../#.../.###", "D": "###./#..#/#..#/#..#/#..#/#..#/###.",
    "E": "####/#.../#.../###./#.../#.../####", "F": "####/#.../#.../###./#.../#.../#...",
    "G": ".###/#.../#.../#.##/#..#/#..#/.###", "H": "#..#/#..#/#..#/####/#..#/#..#/#..#",
    "I": "###/.#./.#./.#./.#./.#./###", "J": "..##/...#/...#/...#/...#/#..#/.##.",
    "K": "#..#/#.#./##../##../#.#./#..#/#..#", "L": "#.../#.../#.../#.../#.../#.../####",
    "M": "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#", "N": "#..#/##.#/##.#/#.##/#.##/#..#/#..#",
    "O": ".##./#..#/#..#/#..#/#..#/#..#/.##.", "P": "###./#..#/#..#/###./#.../#.../#...",
    "Q": ".##./#..#/#..#/#..#/#..#/#.#./.#.#", "R": "###./#..#/#..#/###./#.#./#..#/#..#",
    "S": ".###/#.../#.../.##./...#/...#/###.", "T": "###/.#./.#./.#./.#./.#./.#.",
    "U": "#..#/#..#/#..#/#..#/#..#/#..#/.##.", "V": "#...#/#...#/#...#/.#.#./.#.#./..#../..#..",
    "W": "#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...#", "X": "#..#/#..#/.##./.##./.##./#..#/#..#",
    "Y": "#...#/#...#/.#.#./..#../..#../..#../..#..", "Z": "####/...#/..#./.#../#.../#.../####",
    "0": ".##./#..#/#.##/##.#/#..#/#..#/.##.", "1": ".#./##./.#./.#./.#./.#./###",
    "2": ".##./#..#/...#/..#./.#../#.../####", "3": "###./...#/...#/.##./...#/...#/###.",
    "4": "..##/.#.#/#..#/#..#/####/...#/...#", "5": "####/#.../###./...#/...#/#..#/.##.",
    "6": ".##./#.../#.../###./#..#/#..#/.##.", "7": "####/...#/..#./..#./.#../.#../.#..",
    "8": ".##./#..#/#..#/.##./#..#/#..#/.##.", "9": ".##./#..#/#..#/.###/...#/...#/.##.",
    ".": "././././././/#".replace("//", "/"), ",": "g:././././#/#", ":": "././#/././#/.",
    "'": "#/#/././././.", "-": "../../../##/../../..", "!": "#/#/#/#/#/./#",
    "?": ".##./#..#/...#/..#./.#../..../.#..", "/": "..#/..#/.#./.#./.#./#../#..", " ": "../../../../../../..",
    "(": ".#/#./#./#./#./#./.#", ")": "#./.#/.#/.#/.#/.#/#.", ";": "g:./#/./././#/#",
    "%": "#..#/#..#/..#./.##./.#../#..#/#..#", "+": ".../.../.#./###/.#./.../...", "\"": "#.#/#.#/.../.../.../.../...",
}


def _glyph(ch):
    spec = _GLYPHS[ch]
    kind = "A"
    if spec[:2] in ("x:", "g:"):
        kind, spec = spec[0], spec[2:]
    rows = spec.split("/")
    w = max(len(r) for r in rows)
    rows = [r.ljust(w, ".") for r in rows]
    if kind in ("x", "g"):
        rows = ["." * w, "." * w] + rows          # small letters start two rows down
    while len(rows) < 9:
        rows.append("." * w)
    return rows


FONT = {ch: _glyph(ch) for ch in _GLYPHS}


def text_width(s):
    return sum(len(FONT[ch][0]) + 1 for ch in s) - 1


def text(c, s, x, y, col, edge=None):
    """Letters with a one-pixel dark edge all round, so they read over anything in the room."""
    spots = []
    for ch in s:
        g = FONT[ch]
        for r, row in enumerate(g):
            for i, bit in enumerate(row):
                if bit == "#":
                    spots.append((x + i, y + r))
        x += len(g[0]) + 1
    if edge is not None:
        for (px, py) in spots:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    c.px(px + dx, py + dy, edge)
    for (px, py) in spots:
        c.px(px, py, col)


# ---------------------------------------------------------------- the cat

CAT_UP = [                       # sitting, ears up, awake
    "...KK...............KK...",
    "..KWWK.............KWWK..",
    "..KWPWK...........KWPWK..",
    ".KWWPPWK.........KWPPWWK.",
    ".KWWPPPWK.......KWPPPWWK.",
    ".KWWWPPWWKKKKKKKWWPPWWWK.",
    "KWWWWWWWWWWWWWWWWWWWWWWWK",
    "KWWWWWWWWWWWWWWWWWWWWWWWK",
    "KWWWWWWWWWWWWWWWWWWWWWWWK",
    "KWWWWHEEWWWWWWWWWHEEWWWWK",
    "KWWWWEEEWWWWWWWWWEEEWWWWK",
    "KWWWWEEEWWWWPWWWWEEEWWWWK",
    "KWWppWWWWWWWEWWWWWWWppWWK",
    ".KWWWWWWWWEEWEEWWWWWWWWK.",
    "..KKWWWWWWWWWWWWWWWWWKK..",
    "....KKwWWWWWWWWWWWwKK....",
    "....KWWWWWWwWwWWWWWWK....",
    "...KWWWWWWWWwWWWWWWWWK...",
    "...KwWWWWWWWWWWWWWWWwK...",
    "..KwWWWWWWWWWWWWWWWWWwK..",
    "..KwWWWWWWWWWWWWWWWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KKWWWKWWKWWWKWWKWWWKK..",
    "...KKKKKKKKKKKKKKKKKKK...",
]
CAT_SORRY = [                    # sitting, ears flat, looking down at what it did
    ".........................",
    ".........................",
    "KKK...................KKK",
    "KWWKK...............KKWWK",
    "KWPPWKK...........KKWPPWK",
    ".KWWPWWKKKKKKKKKKKWWPWWK.",
    "KWWWWWWWWWWWWWWWWWWWWWWWK",
    "KWWWWWWWWWWWWWWWWWWWWWWWK",
    "KWWWWwwWWWWWWWWWWWWwwWWWK",
    "KWWWwWWWWWWWWWWWWWWWWwWWK",
    "KWWWWWEEWWWWWWWWWWEEWWWWK",
    "KWWWWWEHWWWWPWWWWWEHWWWWK",
    "KWWppWWWWWWWEWWWWWWWppWWK",
    ".KWWWWWWWWWEEEWWWWWWWWWK.",
    "..KKWWWWWWEWWWEWWWWWWKK..",
    "....KKwWWWWWWWWWWWwKK....",
    "....KWWWWWWwWwWWWWWWK....",
    "...KWWWWWWWWwWWWWWWWWK...",
    "...KwWWWWWWWWWWWWWWWwK...",
    "..KwWWWWWWWWWWWWWWWWWwK..",
    "..KwWWWWWWWWWWWWWWWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KwWWWKWWWWWWWWWKWWWwK..",
    "..KKWWWKWWKWWWKWWKWWWKK..",
    "...KKKKKKKKKKKKKKKKKKK...",
]
CAT_TAIL = [
    "...KKK.",
    "..KWWWK",
    "..KWwWK",
    ".KWWwK.",
    ".KWWK..",
    "KWWwK..",
    "KWWK...",
    "KWWK...",
    "KWK....",
]
CAT_ASLEEP = [                   # curled up, chin down, tail brought round the front
    "..................KKKKKKKK........",
    "...............KKKWWWWWWWWKKK.....",
    ".............KKWWWWWWWWWWWWWWKK...",
    "....KK....KKKWWWWWWWWWWWWWWWWWWK..",
    "...KWWK..KWWKWWWWWWWWWWWWWWWWWWWK.",
    "...KWPWKKWPWKWWWWWWWWWWWWWWWWWWWK.",
    "..KWWWWWWWWWWKWWWWWWWWWWWWWWWWWWWK",
    "..KWWWWWWWWWWWKWWWWWWWWWWWWWWWWWWK",
    ".KWWWWWWWWWWWWKwWWWWWWWWWWWWWWWWWK",
    ".KWEWEWWWEWEWWKwWWWWWWWWWWWWWWWWWK",
    "KWWWEWWPWWEWWWKwWWWWWWWWWWWWWWWWWK",
    "KWWWWWWEWWWWWWKwWWWWWWWWWWWWWWWWK.",
    "KWWppWWWWWWppKwWWWWWWWWWWWWWWwwwK.",
    ".KWWWWWWWWWWKwwwwwwwwwwwwwwwwwwwwK",
    "..KKWWWWWWwwwwwKKKKKKKKKKKKKKwwwwK",
    "....KKKKKKKKKKK..............KKKK.",
]

CAT_WALK_A = [                   # walking to the right, legs apart
    "...................K.....K....",
    "..................KWK...KWK...",
    "..................KWPKKKPWK...",
    ".KK...............KWWWWWWWK...",
    "KWWK.............KWWWWWWWWWK..",
    "KWWK.............KWWEEWWEEWK..",
    ".KWWK............KWWEEWPEEWK..",
    ".KWWK..KKKKKKKKKKKWpWWWEWWpK..",
    "..KWWKKWWWWWWWWWWWKWWWWWWWK...",
    "..KWWWWWWWWWWWWWWWWKKKKKKK....",
    "...KWWWWWWWWWWWWWWWWWWK.......",
    "...KWWWWWWWWWWWWWWWWWWK.......",
    "...KwWWWWWWWWWWWWWWWWwK.......",
    "....KwwWWWWWWWWWWWWwwK........",
    "...KWWKKKWWKKKKKKWWKKKWWK.....",
    "..KWWK..KWWK....KWWK..KWWK....",
    "..KWK....KWK....KWK....KWK....",
    "..KKK....KKK....KKK....KKK....",
]
CAT_WALK_B = [                   # legs passing under the body
    "..............................",
    "...................K.....K....",
    "..................KWK...KWK...",
    "KK................KWPKKKPWK...",
    "KWK...............KWWWWWWWK...",
    "KWWK.............KWWWWWWWWWK..",
    ".KWWK............KWWEEWWEEWK..",
    ".KWWK............KWWEEWPEEWK..",
    "..KWWK.KKKKKKKKKKKWpWWWEWWpK..",
    "..KWWKKWWWWWWWWWWWKWWWWWWWK...",
    "..KWWWWWWWWWWWWWWWWKKKKKKK....",
    "...KWWWWWWWWWWWWWWWWWWK.......",
    "...KwWWWWWWWWWWWWWWWWwK.......",
    "....KwwWWWWWWWWWWWWwwK........",
    ".....KKWWKWWKKKKKWWKWWK.......",
    "......KWWKWWK...KWWKWWK.......",
    "......KWWKWWK...KWWKWWK.......",
    "......KKKKKKK...KKKKKKK.......",
]

PLANT = [
    "........G............",
    ".......GgG.....GG....",
    "..GG...GgG....GggG...",
    ".GggG..GgG...GggG....",
    ".GgggG.GgG..GggG.....",
    "..GgggGGgGGGggG......",
    "...GgggGgGgggG...GGG.",
    "....GggGgGggG..GGgggG",
    ".GGG.GgGgGgGGGGgggGG.",
    "GgggGGgGgGgGggggGG...",
    ".GGgggGgGgGgGGG......",
    "...GGGgGgGgG.........",
    "......GgGgG..........",
    ".....OOOOOOOO........",
    ".....OhoooooO........",
    ".....OhoooooO........",
    "......OhoooO.........",
    "......OhoooO.........",
    "......OOOOOO.........",
]
PLANT_FALLEN = [                 # the pot on its side, the earth out of it, the leaves along the floor
    "........RR........................",
    "....OOOORR................G.......",
    ".OOOooooRR.......GG......GgG..GG..",
    ".OhhooooRRd.....GggG....GggG.GggG.",
    ".OhoooooRRdd...GgggGG..GgggGGggG..",
    ".OooooooRRddd.GGgggggGGggggggggG..",
    ".OoooossRRddddGggggggggGgggggGG...",
    ".OOOssssRRdddddGGgggGgGgGggGG...G.",
    "....OOOORRddddddGGGgGgGgGGG...GgG.",
    "........RR.ddddd.dGGgGGG.....GgG..",
    "...........ddd..d...d.........G...",
    "............d..........o..........",
]
BALL = [
    "...PPP...",
    ".PPpPPP..",
    ".PpPPpPP.",
    "PPPPpPPPm",
    "PpPPPpPPm",
    "PPpPPPpmm",
    ".PPpPPmm.",
    ".PPPmmm..",
    "...mmm...",
]
NEON = [                         # a cat's head in one bent tube
    "#...................#",
    "##.................##",
    "#.#...............#.#",
    "#..#.............#..#",
    "#...#############...#",
    "#...................#",
    "#...................#",
    "#.....#.......#.....#",
    "#.....#.......#.....#",
    "#...................#",
    "#.........#.........#",
    ".#.................#.",
    "..#...............#..",
    "...##...........##...",
    ".....###########.....",
]


def walk_rows(step):
    """The cat walking to the right, its face still turned to us: the sitting cat's own head on a long body.
    Two steps: legs apart (0) and legs passing (1). 44 wide, 27 high."""
    w, h = 44, 27
    g = [["."] * w for _ in range(h)]

    def put(x, y, ch):
        if 0 <= x < w and 0 <= y < h:
            g[y][x] = ch
    for y in range(5, 13):                                   # the tail, held up
        x0 = 8 + (y - 5) // 3 if step == 0 else 9 + (y - 5) // 5
        for i, ch in enumerate("KWwK"):
            put(x0 + i, y, ch)
        if y == 5:
            put(x0 + 1, 4, "K")
            put(x0 + 2, 4, "K")
    for y in range(10, 22):                                  # the body
        x0, x1 = {10: (15, 26), 11: (13, 40), 12: (12, 40), 20: (12, 39), 21: (13, 38)}.get(y, (11, 40))
        for x in range(x0, x1 + 1):
            edge = x in (x0, x1) or y in (10, 21)
            put(x, y, "K" if edge else ("w" if x in (x0 + 1, x1 - 1) or y == 20 else "W"))
    legs = [(14, -1), (20, 1), (29, -1), (35, 1)] if step == 0 else [(16, 0), (20, 0), (30, 0), (34, 0)]
    for lx, d in legs:
        for i, y in enumerate(range(21, 27)):
            x = lx + d * (i // 2)
            for k, ch in enumerate("KKKK" if y == 26 else "KWWK"):
                put(x + k, y, ch)
    for r in range(15):                                      # the head
        for i, ch in enumerate(CAT_UP[r]):
            if ch != ".":
                put(19 + i, r, ch)
    return ["".join(r) for r in g]


def perk_rows():
    """The curled cat with its head up: eyes open, ears a row taller. It has noticed something small."""
    rows = [list(r) for r in CAT_ASLEEP]

    def put(r, i, s):
        for k, ch in enumerate(s):
            if ch != " ":
                rows[r][i + k] = ch
    put(2, 4, "KK    KK")
    put(3, 3, "KWWK  KWWK")
    put(4, 3, "KWPWK KWPWK")
    put(9, 2, "WEEWWWWEEW")
    put(10, 2, "WEEWWPWEEW")
    return ["".join(r) for r in rows]


# the wool takes the light of each hour, the colours the window shows: (colour, the colour it is flecked with)
DYE = [(GRAPE, IRIS)] * 5 + [(MAGENTA, IRIS), (ROSE, PINK), (CREAM, ROSE), (HAZE, CREAM)] + [(SKY, HAZE)] * 8 + \
      [(AMBER, HAZE), (PINK, AMBER), (MAGENTA, PINK), (IRIS, MAGENTA)] + [(GRAPE, IRIS)] * 3


def cat_colours(table):
    m = {"K": PLUM, "W": MILK, "w": LILAC, "P": PINK, "p": ROSE, "H": MILK}
    m = {k: table.get(v, v) for k, v in m.items()}
    m["E"] = INK
    return m


def draw_cat(c, rows, x, y, table, rim=None, tail=None):
    m = cat_colours(table)
    if tail:
        c.sprite(CAT_TAIL, x + tail[0], y + tail[1], m)
    c.sprite(rows, x, y, m)
    if rim is not None:          # the neon catches the top of the fur
        for r, row in enumerate(rows):
            for i, ch in enumerate(row):
                if ch == "W" and r > 0 and rows[r - 1][i] == "K":
                    c.px(x + i, y + r, rim)


# ---------------------------------------------------------------- the room, piece by piece

def wall_and_floor(c, fy):
    c.rect(0, 0, c.w, fy, DUSK)
    c.rect(0, 0, c.w, 6, WALL)
    for x in range(c.w):                     # the dark under the ceiling ends in a broken line
        if (x // 2) % 2 == 0:
            c.px(x, 6, WALL)
    row = 0
    for gy in range(15, fy - 12, 13):        # wallpaper: a small mark, every other row shifted
        for gx in range(7 + (row % 2) * 8, c.w, 16):
            c.px(gx, gy, PLUM)
            c.px(gx - 1, gy + 1, PLUM)
            c.px(gx + 1, gy + 1, PLUM)
        row += 1
    c.rect(0, fy - 3, c.w, 3, PLUM)          # skirting board
    c.hline(0, c.w - 1, fy - 3, GRAPE)
    c.rect(0, fy, c.w, c.h - fy, WOOD)       # floorboards, wider towards us
    y, step, n = fy, 6, 0
    while y < c.h:
        c.hline(0, c.w - 1, y, BARK)
        x = (n * 53 + 17) % 61
        while x < c.w:                       # where two boards meet end to end
            c.vline(x, y, min(c.h - 1, y + step - 1), BARK)
            x += 61 + (n * 7) % 23
        y += step
        step += 1 + (n % 2)
        n += 1
    c.px(c.w * 2 // 3, fy + 9, BARK)         # a knot in one board
    c.px(c.w * 2 // 3 + 1, fy + 9, BARK)


def window(c, x, y, w, h):
    """The frame, the sill, the rod and the two curtains. Returns the set of glass pixels."""
    c.rect(x, y, w, h, GRAPE)
    c.hline(x, x + w - 1, y, IRIS)
    c.vline(x, y, y + h - 1, IRIS)
    c.hline(x, x + w - 1, y + h - 1, PLUM)
    c.vline(x + w - 1, y, y + h - 1, PLUM)
    gx, gy, gw, gh = x + 3, y + 3, w - 6, h - 6
    mx, my = gx + gw // 2 - 1, gy + gh // 2 - 1
    glass = set()
    for yy in range(gy, gy + gh):
        for xx in range(gx, gx + gw):
            if xx in (mx, mx + 1) or yy in (my, my + 1):
                continue
            glass.add((xx, yy))
            c.px(xx, yy, INK)
    c.rect(x - 3, y + h, w + 6, 3, GRAPE)    # the sill
    c.hline(x - 3, x + w + 2, y + h, IRIS)
    c.hline(x - 2, x + w + 1, y + h + 3, WALL)
    c.hline(x - 9, x + w + 8, y - 6, IRIS)   # the rod
    c.px(x - 10, y - 6, VIOLET)
    c.px(x + w + 9, y - 6, VIOLET)
    folds = [WINE, MAGENTA, WINE, WINE, MAGENTA, WINE, MAGENTA, WINE, WINE]
    for i in range(7):                       # left curtain, pushed aside
        bottom = y + h + 9 + (1 if i in (1, 4) else 0) - (1 if i == 6 else 0)
        c.vline(x - 9 + i, y - 5, bottom, folds[i])
    for i in range(9):                       # right curtain, tied back half way down
        xx = x + w + i
        tie = y + h * 3 // 5
        for yy in range(y - 5, y + h + 10 + (1 if i in (2, 5) else 0)):
            pinch = min(4, abs(yy - tie) // 3)
            if i < 4 - pinch:
                continue
            c.px(xx, yy, folds[i])
    c.hline(x + w + 4, x + w + 8, y + h * 3 // 5, ROSE)
    return glass, (gx, gy, gw, gh)


def view(c, glass, box, time, hour=None):
    """What is outside: the sky of the hour, the roofs across the street."""
    gx, gy, gw, gh = box
    far = [(0, 9, 19), (9, 15, 27), (15, 26, 16), (26, 33, 24), (33, 41, 13), (41, gw, 21)]
    roofs = [(0, 6, 12), (6, 11, 18), (11, 19, 9), (19, 24, 15), (24, 31, 7), (31, 37, 17), (37, 42, 10), (42, gw, 14)]
    base = gy + gh - 1

    def put(xx, yy, col):
        if (xx, yy) in glass:
            c.px(xx, yy, col)

    for (xx, yy) in glass:
        row = yy - gy
        if time == "night":
            col = NIGHT
        elif time == "afternoon":
            col = SKY if row < 15 else HAZE
        elif time == "glow":                      # the hour before sunrise, the hour after sunset
            col = NIGHT if row < 26 else (WINE if row < 33 else MAGENTA)
            if row in (25, 32) and (xx + yy) % 2:
                col = WINE if row == 25 else MAGENTA
        else:
            edges = [(6, MAGENTA), (12, PINK), (19, RUST), (27, AMBER), (99, CREAM)]
            if time == "dawn":
                edges = [(8, IRIS), (16, VIOLET), (24, ROSE), (99, CREAM)]
            for i, (e, bc) in enumerate(edges):
                if row < e:
                    col = bc
                    if row >= e - 2 and (xx + yy) % 2:      # each band breaks into the next
                        col = edges[i + 1][1]
                    break
        c.px(xx, yy, col)
    if time in ("night", "glow"):
        for sx, sy in ((4, 3), (13, 7), (20, 2), (37, 10), (43, 4), (17, 12), (8, 15), (40, 17), (27, 6)):
            put(gx + sx, gy + sy, LILAC if (sx + sy) % 3 else IRIS)
    if time == "night":
        mx, my = 30, 4
        if hour is not None:                      # the moon crosses the window through the night
            k = (hour - 21) % 24
            mx, my = 3 + k * 5, 3 + abs(k - 4) * 2
        for dy, row in enumerate([".###.", "###..", "##...", "##...", "###..", ".###."]):   # a thin moon
            for dx, bit in enumerate(row):
                if bit == "#":
                    put(gx + mx + dx, gy + my + dy, MILK)
    if time == "afternoon":
        drift = 0 if hour is None else (hour - 14) * 4
        for cx, cy, wd in ((4, 5, 11), (28, 9, 13), (36, 3, 7)):               # clouds
            cx = (cx + drift) % (gw + 12) - 6
            for dx in range(wd):
                put(gx + cx + dx, gy + cy, MILK)
                if 1 <= dx < wd - 3:
                    put(gx + cx + dx, gy + cy - 1, MILK)
                if 3 <= dx < wd - 1:
                    put(gx + cx + dx, gy + cy + 1, HAZE)
    if time in ("evening", "dawn"):
        sx, sy = (36, base - 20) if time == "evening" else (9, base - 19)
        if time == "evening" and hour == 17:
            sx, sy = 31, base - 27
        for dy, half in enumerate([2, 4, 5, 6, 6, 6]):                         # the sun, low
            for dx in range(-half, half + 1):
                put(gx + sx + dx, sy + dy, MILK if abs(dx) < half - 1 else CREAM)
    fc, nc = {"night": (WALL, INK), "glow": (WALL, INK), "afternoon": (IRIS, PLUM), "evening": (MAGENTA, WINE),
              "dawn": (GRAPE, PLUM)}[time]
    for x0, x1, hgt in far:
        for xx in range(x0, x1):
            for yy in range(base - hgt + 1, base + 1):
                put(gx + xx, yy, fc)
    for dy in range(7):                                                        # an aerial on the tall one
        put(gx + 11, base - 27 - dy, fc)
    put(gx + 12, base - 31, fc)
    for dx in range(5):                                                        # a water tank on legs
        for dy in range(3):
            put(gx + 27 + dx, base - 26 - dy, fc)
    put(gx + 27, base - 24, fc)
    put(gx + 31, base - 24, fc)
    for x0, x1, hgt in roofs:
        for xx in range(x0, x1):
            for yy in range(base - hgt + 1, base + 1):
                put(gx + xx, yy, nc)
    put(gx + 33, base - 17, nc)                                                # a chimney
    put(gx + 33, base - 18, nc)
    lit = [(1, 4), (3, 9), (8, 14), (7, 6), (13, 3), (20, 11), (22, 5), (27, 3), (33, 13), (34, 6),
           (39, 7), (44, 10), (45, 4), (10, 22), (12, 17), (29, 20), (43, 17), (2, 15)]
    for i, (sx, up) in enumerate(lit):
        if time == "night" and (hour is None or hour >= 21 or i % 3 == 0):     # most go dark after midnight
            put(gx + sx, base - up, AMBER if i % 4 else ROSE)
        elif time == "glow" and i % 2 == 0:
            put(gx + sx, base - up, AMBER)
        elif time in ("evening", "dawn") and i % 3 == 0:
            put(gx + sx, base - up, AMBER)
        elif time == "afternoon" and i % 2 == 0:
            put(gx + sx, base - up, GRAPE if up < 15 else GRAPE)


def neon(c, x, y, on):
    tube = [(x + i, y + r) for r, row in enumerate(NEON) for i, ch in enumerate(row) if ch == "#"]
    if on:
        walls = (INK, NIGHT, WALL)
        for yy in range(y - 16, y + len(NEON) + 16):
            for xx in range(x - 16, x + len(NEON[0]) + 16):
                if c.get(xx, yy) not in walls:
                    continue
                d = min(max(abs(xx - tx), abs(yy - ty)) + min(abs(xx - tx), abs(yy - ty)) * 0.5 for tx, ty in tube)
                if d <= 1.5:
                    c.px(xx, yy, MAGENTA)
                elif d <= 3.5:
                    c.px(xx, yy, MAGENTA if (xx + yy) % 2 == 0 else WINE)
                elif d <= 6:
                    c.px(xx, yy, WINE)
                elif d <= 9:
                    if (xx + yy) % 2 == 0:
                        c.px(xx, yy, WINE)
                elif d <= 12:
                    if xx % 2 == 0 and yy % 2 == 0:
                        c.px(xx, yy, WINE)
                elif d <= 15:
                    if xx % 4 == 0 and yy % 4 == (xx // 4) % 2 * 2:
                        c.px(xx, yy, WINE)
    for tx, ty in tube:
        c.px(tx, ty, ROSE if on else GRAPE)
    if on:                                   # the bends burn a little whiter
        for tx, ty in ((x, y), (x + 20, y), (x + 4, y + 4), (x + 16, y + 4)):
            c.px(tx, ty, MILK)
    return tube


def picture(c, x, y):
    """A small picture that hangs crooked."""
    c.px(x + 8, y - 3, IRIS)                 # the nail
    for i in range(16):
        dy = i // 5
        for r in range(12):
            edge = i in (0, 15) or r in (0, 11)
            col = IRIS if edge else (ROSE if r < 6 else PINE)
            if not edge and r in (5, 6) and 9 <= i <= 12:
                col = AMBER                   # a low sun over a green hill
            if not edge and r == 7 and i < 7:
                col = TEAL
            c.px(x + i, y + r + dy, col)
    c.px(x + 7, y - 2, PLUM)                 # the wire, off centre
    c.px(x + 9, y - 1, PLUM)


BOOKS = [                        # the two books that lie flat on top of the shelf
    "..mmmmmmmmm.",
    "..wwwwwwwww.",
    "iiiiiiiiiiii",
    "gggggggggggg",
    "gggggggggggg",
]
BOOKS_FALLEN = [                 # the same two on the floor: one flat, one landed against it
    "..............m...",
    ".............mwm..",
    "............mwwp..",
    "...........mwwp...",
    "..........mwwp....",
    ".iiiiiiiiimwp.....",
    ".ggggggggggggp....",
    ".ggggggggggggp....",
    ".gggggggggggg.....",
]


def shelf(c, x, y, w, h, fallen, books=True):
    c.rect(x, y, w, h, BARK)                 # the inside, in shadow
    c.rect(x, y, 2, h + 2, WOOD)
    c.rect(x + w - 2, y, 2, h + 2, WOOD)
    c.vline(x, y, y + h + 1, RUST)           # the edge that faces the window
    c.rect(x - 1, y - 2, w + 2, 2, WOOD)
    c.hline(x - 1, x + w, y - 2, RUST)
    boards = [y + h // 3, y + 2 * h // 3, y + h - 2]
    for by in boards:
        c.rect(x + 2, by, w - 4, 2, WOOD)
        c.hline(x + 2, x + w - 3, by, RUST)
    rows = [   # (width, height, spine, band) from left; None is a gap, a negative width leans
        [(3, 12, MAGENTA, ROSE), (2, 14, GRAPE, LILAC), (4, 11, PINE, TEAL), (3, 13, WINE, PINK), None,
         (-3, 12, IRIS, LILAC), None, None, (3, 9, RUST, AMBER), (2, 12, MAGENTA, ROSE)],
        [(2, 10, PINE, TEAL), (3, 13, GRAPE, VIOLET), (3, 12, WINE, ROSE), (2, 14, RUST, CREAM),
         (4, 10, IRIS, LILAC), (-3, 11, MAGENTA, PINK), None, None, None, None],
        [(4, 13, WINE, PINK), (3, 11, IRIS, VIOLET), None, (3, 12, PINE, TEAL), (2, 9, MAGENTA, ROSE),
         (3, 13, GRAPE, LILAC), (3, 10, RUST, AMBER), None, (2, 12, WINE, ROSE)],
    ]
    for by, row in zip(boards, rows):
        bx = x + 3
        for b in row:
            if b is None:
                bx += 3
                continue
            wd, ht, spine, band = b
            lean = wd < 0
            wd = abs(wd)
            for r in range(ht):
                off = (ht - 1 - r) // 4 if lean else 0
                for i in range(wd):
                    col = spine
                    if r == 2 or (r == ht - 3 and wd > 2):
                        col = band
                    if i == 0 and not lean:
                        col = band if r in (2,) else spine
                    c.px(bx + i + off, by - ht + r, col)
            bx += wd + (3 if lean else 1)
    mx, my = x + w - 13, boards[1] - 6       # a mug in the gap of the middle shelf
    c.rect(mx, my, 5, 6, LILAC)
    c.vline(mx, my, my + 5, MILK)
    c.px(mx + 5, my + 1, LILAC)
    c.px(mx + 6, my + 2, LILAC)
    c.px(mx + 5, my + 3, LILAC)
    c.hline(mx, mx + 4, my + 3, PINK)
    top = y - 2
    if books:
        c.sprite(BOOKS, x + 27, top - 5, {"m": MAGENTA, "w": WINE, "i": IRIS, "g": GRAPE})
    if fallen:
        c.hline(x + 6, x + 14, top - 1, RUST)    # only the saucer is left, and some earth
        c.px(x + 16, top - 1, BARK)
        c.px(x + 4, top - 1, BARK)
    else:
        c.hline(x + 6, x + 14, top - 1, RUST)
        c.sprite(PLANT, x + 3, top - 15, {"G": TEAL, "g": PINE, "O": WOOD, "o": RUST, "h": AMBER})


def chair(c, x, fy):
    """An old armchair, 56 wide. Its right side faces the window. Returns where a cat lies on it."""
    by = fy + 3
    c.rect(x + 4, by, 4, 3, BARK)             # feet
    c.rect(x + 48, by, 4, 3, BARK)
    c.rect(x + 9, by - 46, 38, 34, GRAPE)     # the back, round at the top
    c.hline(x + 11, x + 44, by - 47, GRAPE)
    c.hline(x + 14, x + 41, by - 48, GRAPE)
    c.hline(x + 14, x + 41, by - 48, IRIS)
    c.px(x + 12, by - 47, IRIS)
    c.px(x + 13, by - 47, IRIS)
    c.px(x + 42, by - 47, IRIS)
    c.px(x + 43, by - 47, IRIS)
    c.vline(x + 9, by - 45, by - 14, PLUM)
    c.vline(x + 10, by - 44, by - 14, PLUM)
    c.vline(x + 46, by - 45, by - 30, IRIS)
    for row, yy in enumerate((by - 41, by - 34, by - 27)):     # buttons pulled into the stuffing
        for i in range(15 + (row % 2) * 4, 44, 8):
            c.px(x + i, yy, PLUM)
            c.px(x + i + 1, yy + 1, IRIS)
    for ax, lit in ((x, False), (x + 45, True)):               # the arms, rolled over at the front
        c.rect(ax, by - 28, 11, 28, GRAPE)
        c.hline(ax + 1, ax + 9, by - 29, GRAPE)
        c.hline(ax + 3, ax + 7, by - 30, GRAPE)
        c.hline(ax + 3, ax + 7, by - 30, IRIS if lit else GRAPE)
        c.px(ax + 1, by - 29, IRIS if lit else GRAPE)
        c.px(ax + 9, by - 29, IRIS if lit else GRAPE)
        for dx, dy in ((3, -25), (4, -26), (5, -26), (6, -26), (7, -25), (8, -24), (8, -23), (7, -22), (6, -21),
                       (5, -21), (4, -21), (5, -24), (6, -24), (6, -23)):
            c.px(ax + dx, by + dy, PLUM)
        c.vline(ax if not lit else ax + 10, by - 27, by - 1, PLUM if not lit else IRIS)
        c.vline(ax + 10 if not lit else ax, by - 20, by - 10, PLUM)
    c.rect(x + 11, by - 18, 34, 7, IRIS)      # the seat cushion, pressed down in the middle
    c.hline(x + 11, x + 44, by - 18, VIOLET)
    c.hline(x + 20, x + 36, by - 18, IRIS)
    c.hline(x + 21, x + 35, by - 17, GRAPE)
    c.hline(x + 11, x + 44, by - 11, PLUM)
    c.rect(x + 11, by - 10, 34, 10, GRAPE)    # the skirt, in pleats
    for i in range(15, 44, 6):
        c.vline(x + i, by - 9, by - 2, PLUM)
    c.hline(x, x + 55, by - 1, PLUM)
    c.rect(x + 2, by - 17, 6, 6, MAGENTA)     # a patch sewn on the left arm
    for i in (2, 4, 6):
        c.px(x + i, by - 18, ROSE)
        c.px(x + i + 1, by - 11, ROSE)
    c.px(x + 1, by - 15, ROSE)
    c.px(x + 8, by - 13, ROSE)
    for r in range(17):                       # a knitted throw over the right arm
        yy = by - 31 + r
        x0 = x + 44 + (1 if r in (0, 16) else 0)
        x1 = x + 56 - (1 if r == 0 else 0)
        col = [WINE, WINE, MAGENTA, WINE, WINE, ROSE][r % 6]
        c.hline(x0, x1, yy, col)
    for i in range(44, 57, 2):
        c.px(x + i, by - 14, ROSE)
        c.px(x + i, by - 13 + (i % 4) // 2, MAGENTA)
    return (x + 11, by - 18)


def chair_rim(c, x, fy, col):
    by = fy + 3
    c.hline(x + 14, x + 41, by - 48, col)
    c.hline(x + 11, x + 13, by - 47, col)
    c.hline(x + 42, x + 44, by - 47, col)
    c.hline(x + 3, x + 7, by - 30, col)
    c.px(x + 1, by - 29, col)
    c.px(x + 2, by - 29, col)


def stool_and_laptop(c, x, fy):
    """A small bedside table with one drawer, and the laptop on it. The drawer is where the settings live."""
    top = fy - 12
    c.rect(x - 1, top, 16, 2, WOOD)            # the top board
    c.hline(x - 1, x + 14, top, RUST)
    c.rect(x, top + 2, 14, 9, WOOD)            # the body
    c.vline(x, top + 2, top + 10, BARK)
    c.vline(x + 13, top + 2, top + 10, RUST)   # the side that faces the window
    c.hline(x + 1, x + 12, top + 10, BARK)
    c.vline(x + 1, top + 11, top + 14, BARK)   # two short legs
    c.vline(x + 12, top + 11, top + 14, WOOD)
    drawer_front(c, x + 2, top + 3)
    c.rect(x + 1, top - 1, 12, 1, IRIS)        # the laptop: base, and the lid seen from the front
    c.rect(x + 2, top - 9, 10, 8, PLUM)
    screen = [(xx, yy) for yy in range(top - 8, top - 2) for xx in range(x + 3, x + 11)]
    for p in screen:
        c.px(p[0], p[1], INK)
    return screen


def drawer_front(c, x, y, wide=0):
    """The drawer's face, 10 wide and 6 high, with its knob."""
    c.rect(x - wide, y, 10 + 2 * wide, 6, RUST)
    c.hline(x - wide, x + 9 + wide, y, AMBER)
    c.hline(x - wide, x + 9 + wide, y + 5, BARK)
    c.vline(x - wide, y, y + 5, BARK)
    c.rect(x + 4, y + 2, 2, 2, CREAM)          # the knob
    c.px(x + 5, y + 3, AMBER)


def drawer_open(c, x, fy, k):
    """The same drawer pulled out k steps (1 to 4): the face comes down and forward, the inside shows."""
    top = fy - 12
    dx, dy = x + 2, top + 3
    c.rect(dx, dy, 10, k + 1, INK)             # the dark inside
    c.hline(dx, dx + 9, dy, BARK)
    if k >= 2:                                 # what is kept in it: a key, a folded note, a spare bit of wool
        c.px(dx + 1, dy + k - 1, AMBER)
        c.px(dx + 2, dy + k - 1, AMBER)
        c.px(dx + 3, dy + k - 1, CREAM)
    if k >= 3:
        c.rect(dx + 5, dy + k - 2, 3, 2, MILK)
        c.px(dx + 7, dy + k - 2, LILAC)
        c.px(dx + 9, dy + k - 1, PINK)
    c.vline(dx - 1, dy, dy + k, BARK)          # the drawer's own sides
    c.vline(dx + 10, dy, dy + k, RUST)
    drawer_front(c, dx, dy + k, wide=1 if k >= 3 else 0)


def screen_on(c, screen, alarm):
    x0 = min(p[0] for p in screen)
    y0 = min(p[1] for p in screen)
    for (xx, yy) in screen:
        c.px(xx, yy, DEEP)
    lines = [(0, 5), (1, 3), (2, 6), (3, 2), (4, 4)]
    for r, ln in lines:
        col = TEAL if not (alarm and r >= 3) else PINK
        for i in range(ln):
            c.px(x0 + 1 + i, y0 + r + (1 if r > 2 else 0), col)


def rug(c, x, y, w, h):
    c.rect(x, y, w, h, WINE)
    for cx, cy in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)):
        c.px(cx, cy, WOOD)
    c.hline(x + 3, x + w - 4, y + 2, MAGENTA)
    c.hline(x + 3, x + w - 4, y + h - 3, MAGENTA)
    c.vline(x + 3, y + 2, y + h - 3, MAGENTA)
    c.vline(x + w - 4, y + 2, y + h - 3, MAGENTA)
    mid = y + h // 2
    for cx in range(x + 12, x + w - 8, 14):   # a row of small lozenges
        for d in range(3):
            c.hline(cx - d, cx + d, mid - 2 + d, GRAPE)
            c.hline(cx - d, cx + d, mid + 2 - d, GRAPE)
        c.px(cx, mid, ROSE)
    for yy in range(y + 1, y + h - 1, 2):     # the fringe at both ends
        c.px(x - 1, yy, LILAC)
        c.px(x - 2, yy + (1 if yy % 4 == 0 else 0), LILAC)
        c.px(x + w, yy, LILAC)
        c.px(x + w + 1, yy - (1 if yy % 4 == 0 else 0), LILAC)
    wx, wy = x + w // 4, y + h - 6            # walked thin in one place: the floor shows through
    for dy in range(4):
        for dx in range(11):
            if (dx + dy) % 2 == 0 and not (dy in (0, 3) and dx in (0, 1, 9, 10)):
                c.px(wx + dx, wy + dy, WOOD)
    for i in range(4):                        # one corner turned up
        c.hline(x + w - 5 + i, x + w - 1, y + h - 1 - i, WOOD)
        c.px(x + w - 5 + i, y + h - 1 - i, GRAPE)
    c.hline(x + w - 5, x + w - 2, y + h - 4, GRAPE)


def cable(c, pts, col):
    """A hand-placed run of pixels: each step is (dx, dy, how many)."""
    x, y = pts[0]
    for dx, dy, n in pts[1:]:
        for _ in range(n):
            c.px(x, y, col)
            x += dx
            y += dy
    c.px(x, y, col)
    return x, y


def socket(c, x, y):
    c.rect(x, y, 4, 4, LILAC)
    c.px(x + 1, y + 1, PLUM)
    c.px(x + 2, y + 2, PLUM)


def floor_shadow(c, x0, x1, y, col_from, col_to):
    for xx in range(x0, x1 + 1):
        for dy in range(2):
            if c.get(xx, y + dy) == col_from and (xx + dy) % 2 == 0:
                c.px(xx, y + dy, col_to)


def sun_patch(c, p0, p1, p3, table, only_below):
    """Light from the window lying on the floor: a slanted shape cut in four by the frame."""
    ax, ay = p1[0] - p0[0], p1[1] - p0[1]
    bx, by = p3[0] - p0[0], p3[1] - p0[1]
    det = ax * by - ay * bx
    xs = [p0[0], p1[0], p3[0], p1[0] + bx]
    ys = [p0[1], p1[1], p3[1], p1[1] + by]
    for yy in range(max(only_below, min(ys)), max(ys) + 1):
        for xx in range(min(xs), max(xs) + 1):
            dx, dy = xx - p0[0], yy - p0[1]
            u = (dx * by - dy * bx) / det
            v = (ax * dy - ay * dx) / det
            if not (0 <= u <= 1 and 0 <= v <= 1):
                continue
            if abs(u - 0.5) < 0.035 or abs(v - 0.5) < 0.06:      # the shadow of the frame's cross
                continue
            edge = min(u, 1 - u) < 0.03 or min(v, 1 - v) < 0.05
            if edge and (xx + yy) % 2:
                continue
            cur = c.get(xx, yy)
            if cur in table:
                c.px(xx, yy, table[cur])


THREAD = [0] * 31 + [1] * 17 + [0] * 23 + [1] * 9 + [0] * 13 + [-1] * 11


def yarn(c, x0, x1, y, knots, ball_at, table):
    """The day as a thread of wool along one floorboard: 24 nicks in the wood, a knot at each moment,
    and the ball lying at the moment that is shown. The right end is now."""
    span = x1 - x0
    night = table is TO_NIGHT
    wool = MAGENTA if night else PINK
    for xx in range(x0, x1 + 1):
        c.px(xx, y + THREAD[xx % len(THREAD)], wool)
    c.px(x0 - 1, y - 1, wool)                  # the frayed start
    c.px(x0 - 2, y + 1, wool)
    for at, big in knots:
        kx = x0 + round(span * at)
        if big:
            c.rect(kx - 2, y - 2, 5, 4, PINK)
            c.px(kx - 2, y - 2, wool)
            c.px(kx + 2, y + 1, wool)
            c.px(kx, y - 1, MILK)
            c.px(kx + 1, y, ROSE)
            c.px(kx - 3, y - 3, PINK)          # the two ends of the knot
            c.px(kx + 3, y - 3, PINK)
            c.px(kx + 4, y - 4, ROSE)
        else:
            c.rect(kx - 1, y - 1, 3, 3, wool)
            c.px(kx, y - 2, wool)
            c.px(kx + 2, y - 2, wool)
            c.px(kx, y, ROSE if not night else PINK)
    if ball_at is None:
        return None
    bx = x0 + round(span * ball_at) - 4
    m = {"P": PINK, "p": ROSE, "m": MAGENTA}
    if night:
        m = {"P": MAGENTA, "p": PINK, "m": WINE}
    c.sprite(BALL, bx, y - 8, m)
    return bx


def say(c, lines, cx, y):
    """The cat's one line: its own colour, no box, floating where the cat is."""
    for i, ln in enumerate(lines):
        w = text_width(ln)
        x = max(3, min(c.w - 3 - w, cx - w // 2))
        text(c, ln, x, y + i * 10, MILK, edge=INK)


# ---------------------------------------------------------------- the three pictures

LAYOUTS = {
    "wide": {"size": (240, 135), "floor": 90, "window": (100, 16, 54, 48), "neon": (25, 9), "picture": (72, 38),
             "shelf": (190, 34, 44, 58), "chair": 8, "stool": 68, "rug": (86, 99, 78, 14), "socket": (87, 80),
             "cat_day": (122, 85), "cat_mess": (122, 87), "mess": (158, 103), "yarn": (12, 228, 126),
             "say": (136, 67), "sun": ((112, 92), (160, 92), (130, 118)),
             "sunset": ((98, 92), (146, 92), (76, 119)),
             "spot_day": (98, 85), "books_at": (198, 101)},     # where things are in the moving room
    "tall": {"size": (135, 240), "floor": 176, "window": (40, 26, 54, 48), "neon": (20, 96), "picture": (110, 46),
             "shelf": (89, 120, 44, 58), "chair": 2, "stool": 61, "rug": (26, 187, 78, 14), "socket": (78, 166),
             "cat_day": (56, 174), "cat_mess": (30, 177), "mess": (66, 193), "yarn": (10, 125, 233),
             "say": (67, 208), "sun": ((50, 178), (98, 178), (60, 206)),
             "sunset": ((38, 178), (86, 178), (16, 206)),
             "spot_day": (12, 176), "spot_mess": (34, 175), "mess_at": (62, 190), "books_at": (107, 193),
             "say_home": (67, 207)},         # the line's own two rows on the bare floor under the rug
}

DAYS = {   # the right end of the thread is now; the day runs back 24 hours to the left
    "night": {"knots": [(0.30, False), (0.47, False), (0.62, False)], "ball": 1.0},
    "afternoon": {"knots": [(0.52, False), (0.78, False), (0.93, False)], "ball": 1.0},
    "evening": {"knots": [(0.36, False), (0.55, False), (0.71, False), (0.90, True)], "ball": 0.90},
}
LINE = ["The AI deleted 212 files.", "Tap the plant to undo."]


def room(time, layout):
    L = LAYOUTS[layout]
    W, H = L["size"]
    fy = L["floor"]
    table = SWAP[time]
    c = Canvas(W, H)
    wall_and_floor(c, fy)
    wx, wy, ww, wh = L["window"]
    glass, box = window(c, wx, wy, ww, wh)
    nx, ny = L["neon"]
    cx = L["chair"]
    cable(c, [(nx + 14, ny + 15), (0, 1, 5), (1, 1, 3), (0, 1, 30)], WALL)     # the neon's wire
    picture(c, *L["picture"])
    sx, sy, sw, sh = L["shelf"]
    shelf(c, sx, sy, sw, sh, fallen=(time == "evening"))
    seat = chair(c, cx, fy)
    stx = L["stool"]
    screen = stool_and_laptop(c, stx, fy)
    skx, sky = L["socket"]
    socket(c, skx, sky)
    cable(c, [(stx + 13, fy - 12), (1, 0, 2), (1, 1, 3), (0, 1, 5), (1, 0, max(1, skx - stx - 17)), (0, -1, 2)], NIGHT)
    rx, ry, rw, rh = L["rug"]
    rug(c, rx, ry, rw, rh)
    floor_shadow(c, cx + 2, cx + 56, fy + 6, WOOD, BARK)
    floor_shadow(c, sx, sx + sw + 2, fy + 4, WOOD, BARK)
    c.swap(table)
    if time == "afternoon":
        p0, p1, p3 = L["sun"]
        sun_patch(c, p0, p1, p3, SUN_AFTERNOON, fy + 1)
    if time == "evening":
        p0, p1, p3 = L["sunset"]
        sun_patch(c, p0, p1, p3, SUN_EVENING, fy + 1)
        c.vline(sx, sy, sy + sh + 1, RUST)                      # the last light on the shelf's edge
        c.vline(cx + 55, fy - 24, fy + 1, MAGENTA)              # and on the arm of the chair
    view(c, glass, box, time)
    if time == "night":
        neon(c, nx, ny, True)
        chair_rim(c, cx, fy, MAGENTA)
        draw_cat(c, CAT_ASLEEP, seat[0], seat[1] - 15, table, rim=ROSE)
    else:
        neon(c, nx, ny, False)
    screen_on(c, screen, alarm=(time == "evening"))
    if time == "afternoon":
        ax, ay = L["cat_day"]
        draw_cat(c, CAT_UP, ax, ay, table, tail=(21, 15))
    if time == "evening":
        mx, my = L["mess"]
        c.sprite(PLANT_FALLEN, mx, my, {"G": TEAL, "g": PINE, "O": BARK, "o": RUST, "h": CREAM, "s": WOOD, "R": AMBER, "d": RUST})
        ax, ay = L["cat_mess"]
        draw_cat(c, CAT_SORRY, ax, ay, table, tail=(21, 15))
    yx0, yx1, yy = L["yarn"]
    day = DAYS[time]
    yarn(c, yx0, yx1, yy, day["knots"], day["ball"], table)
    if time == "evening":
        say(c, LINE, L["say"][0], L["say"][1])
    return c


def main(out):
    os.makedirs(out, exist_ok=True)
    for time in ("night", "afternoon", "evening"):
        room(time, "wide").image(4).save(os.path.join(out, "%s-wide-4x.png" % time))
        room(time, "tall").image(3).save(os.path.join(out, "%s-phone-3x.png" % time))
    print("palette:", ", ".join("%s %s" % (n, h) for n, h in PALETTE))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "stills")
