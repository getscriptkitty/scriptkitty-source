#!/usr/bin/env python3
"""Writes what the moving room needs into ui/web/room/: the room at each of the 24 hours (two shapes,
wide and tall), and room.json with the palette, the letters, the cat and the things that move.

    python3 ui/room/export.py [OUT_DIR]

Every pixel comes from draw.py and its one palette. Nothing is fetched.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import draw                                   # noqa: E402
from draw import *                            # noqa: E402,F401,F403

SHEAR = {6: 40, 7: 36, 8: 33, 9: 30, 10: 27, 11: 24, 12: 21, 13: 19, 14: 18, 15: 10, 16: 2, 17: -10, 18: -22}


def light(hour):
    """(what the sky does, which swap table the room takes, is the neon on)"""
    if hour >= 20 or hour <= 4:
        return "night", "night", True
    if hour in (5, 19):
        return "glow", "night", True
    if hour == 6:
        return "dawn", "evening", False
    if hour in (17, 18):
        return "evening", "evening", False
    return "afternoon", "day", False


TABLES = {"night": TO_NIGHT, "evening": TO_EVENING, "day": {}}


def room_bg(hour, layout):
    """The room at one hour with nothing in it that moves: no cat, no plant, no ball, no knots, no words."""
    L = LAYOUTS[layout]
    W, H = L["size"]
    fy = L["floor"]
    sky, tname, neon_on = light(hour)
    table = TABLES[tname]
    c = Canvas(W, H)
    wall_and_floor(c, fy)
    wx, wy, ww, wh = L["window"]
    glass, box = window(c, wx, wy, ww, wh)
    nx, ny = L["neon"]
    cx = L["chair"]
    cable(c, [(nx + 14, ny + 15), (0, 1, 5), (1, 1, 3), (0, 1, 30)], WALL)
    picture(c, *L["picture"])
    sx, sy, sw, sh = L["shelf"]
    shelf(c, sx, sy, sw, sh, fallen=True, books=False)
    chair(c, cx, fy)
    stx = L["stool"]
    screen = stool_and_laptop(c, stx, fy)
    skx, sky_ = L["socket"]
    socket(c, skx, sky_)
    cable(c, [(stx + 13, fy - 12), (1, 0, 2), (1, 1, 3), (0, 1, 5), (1, 0, max(1, skx - stx - 17)), (0, -1, 2)], NIGHT)
    rx, ry, rw, rh = L["rug"]
    rug(c, rx, ry, rw, rh)
    floor_shadow(c, cx + 2, cx + 56, fy + 6, WOOD, BARK)
    floor_shadow(c, sx, sx + sw + 2, fy + 4, WOOD, BARK)
    c.swap(table)
    if hour in SHEAR:
        s = SHEAR[hour]
        (bx, by), _, (_, ey) = L["sun"]
        if layout == "wide":
            p0x, sh_ = bx + round((s - 18) * 0.4), s
        else:
            p0x, sh_ = bx + round((s - 18) * 0.3), round(s * 0.55)
        warm = hour in (6, 17, 18)
        sun_patch(c, (p0x, by), (p0x + 48, by), (p0x + sh_, ey), SUN_EVENING if warm else SUN_AFTERNOON, fy + 1)
        if warm:
            c.vline(sx, sy, sy + sh + 1, RUST)
            c.vline(cx + 55, fy - 24, fy + 1, MAGENTA)
    view(c, glass, box, sky, hour)
    neon(c, nx, ny, neon_on)
    if neon_on:
        chair_rim(c, cx, fy, MAGENTA)
    screen_on(c, screen, alarm=False)
    return c


# ---------------------------------------------------------------- the things that move

def grid(w, h, paint):
    """Paint onto an empty sheet; give back rows of letters, one per pixel ('.' is nothing there)."""
    c = Canvas(w, h, fill=None)
    paint(c)
    return ["".join("." if v is None else chr(97 + v) for v in row) for row in c.p]


def with_tail(rows, dy):
    def paint_for(table, rim):
        def paint(c):
            draw_cat(c, rows, 0, 0, table, rim=rim, tail=(21, 15 + dy))
        return paint
    return paint_for


def blink(rows, eye_rows, keep):
    """The same cat with its eyes shut: the eye rows become fur but one, which becomes a line."""
    out = []
    for r, row in enumerate(rows):
        if r in eye_rows:
            row = "".join(("E" if r == keep else "W") if ch in "EH" else ch for ch in row)
        out.append(row)
    return out


def breathe(rows):
    """The sleeping cat with its back one pixel lower."""
    out = list(rows)
    out[1] = "".join("K" if ch == "W" else ch for ch in rows[1])
    out[0] = "." * len(rows[0])
    return out


def sprites():
    out = {}
    cats = {
        "asleep0": (CAT_ASLEEP, None), "asleep1": (breathe(CAT_ASLEEP), None), "perk0": (perk_rows(), None),
        "up0": (CAT_UP, 0), "up1": (CAT_UP, 1), "upblink": (blink(CAT_UP, (9, 10, 11), 10), 0),
        "sorry0": (CAT_SORRY, 0), "sorryblink": (blink(CAT_SORRY, (10, 11), 11), 0),
        "walk0": (walk_rows(0), None), "walk1": (walk_rows(1), None),
    }
    for name, (rows, tail) in cats.items():
        w, h = len(rows[0]) + (3 if tail is not None else 0), len(rows) + (1 if tail is not None else 0)
        out[name] = {}
        for lname, table in TABLES.items():
            rim = ROSE if (lname == "night" and name.startswith("asleep")) else None

            def paint(c, rows=rows, table=table, rim=rim, tail=tail):
                draw_cat(c, rows, 0, 0, table, rim=rim, tail=None if tail is None else (21, 15 + tail))
            out[name][lname] = grid(w, h, paint)
    for lname, table in TABLES.items():
        pm = {k: table.get(v, v) for k, v in {"G": TEAL, "g": PINE, "O": WOOD, "o": RUST, "h": AMBER}.items()}
        out.setdefault("plant", {})[lname] = grid(len(PLANT[0]), len(PLANT), lambda c, pm=pm: c.sprite(PLANT, 0, 0, pm))
        mm = {"G": TEAL, "g": PINE, "O": BARK, "o": RUST, "h": CREAM, "s": WOOD, "R": AMBER, "d": RUST}
        if lname == "night":
            mm = dict(mm, G=PINE, g=DEEP, o=WOOD, h=RUST, R=RUST, d=WOOD)
        out.setdefault("mess", {})[lname] = grid(len(PLANT_FALLEN[0]), len(PLANT_FALLEN),
                                                 lambda c, mm=mm: c.sprite(PLANT_FALLEN, 0, 0, mm))
        bm = {k: table.get(v, v) for k, v in {"m": MAGENTA, "w": WINE, "i": IRIS, "g": GRAPE}.items()}
        out.setdefault("books", {})[lname] = grid(len(BOOKS[0]), len(BOOKS), lambda c, bm=bm: c.sprite(BOOKS, 0, 0, bm))
        fm = {"m": ROSE, "w": PINK, "p": MILK, "i": LILAC, "g": VIOLET}       # on the floor they are in the light
        if lname == "night":
            fm = {"m": PINK, "w": MAGENTA, "p": LILAC, "i": VIOLET, "g": IRIS}
        out.setdefault("booksmess", {})[lname] = grid(len(BOOKS_FALLEN[0]), len(BOOKS_FALLEN),
                                                      lambda c, fm=fm: c.sprite(BOOKS_FALLEN, 0, 0, fm))
        # the ball and the knots are cut out of a strip of thread drawn by the same code as the stills
        def strip(c, table=table, knots=(), ball=None):
            yarn(c, 20, 60, 10, list(knots), ball, table)
        for nm, knots, ball, box in (("ball", (), 0.5, (36, 2, 9, 9)), ("knot", ((0.5, False),), None, (38, 7, 5, 5)),
                                     ("bigknot", ((0.5, True),), None, (36, 5, 10, 8))):
            full = grid(80, 20, lambda c, k=knots, b=ball, t=table: yarn(c, 20, 60, 10, list(k), b, t))
            bare = grid(80, 20, lambda c, t=table: yarn(c, 20, 60, 10, [], None, t))
            x, y, w, h = box
            rows = []
            for r in range(y, y + h):
                rows.append("".join(full[r][i] if full[r][i] != bare[r][i] or nm == "ball" and full[r][i] != "." and
                                    (r < 10 or bare[r][i] == ".") else "." for i in range(x, x + w)))
            out.setdefault(nm, {})[lname] = rows
        for k in (1, 2, 3, 4):                 # the drawer of the bedside table, pulled out k steps
            def paint(c, k=k, table=table):
                drawer_open(c, 1, 12, k)       # the table's own corner is at (1, 0) on this sheet
                c.swap(table)
            out.setdefault("drawer%d" % k, {})[lname] = grid(18, 18, paint)
    return out


def main(out):
    os.makedirs(out, exist_ok=True)
    for layout in LAYOUTS:
        for hour in range(24):
            room_bg(hour, layout).image(1).save(os.path.join(out, "bg-%s-%02d.png" % (layout, hour)))
    icon = Canvas(32, 32, fill=NIGHT)          # the tab's own small picture: the cat, so the browser asks for nothing else
    draw_cat(icon, CAT_UP, 3, 3, {})
    icon.image(1).save(os.path.join(out, "icon.png"))
    lay = {}
    for name, L in LAYOUTS.items():
        sx, sy, sw, sh = L["shelf"]
        cx, fy = L["chair"], L["floor"]
        lay[name] = {
            "size": L["size"], "yarn": L["yarn"], "mess": L.get("mess_at", L["mess"]), "say": L.get("say_home"),
            "books": L["books_at"], "books_home": [sx + 27, sy - 7],
            "plant": [sx + 3, sy - 2 - 15], "seat": [cx + 11, fy + 3 - 18 - 15],
            "spot_day": L.get("spot_day", L["cat_day"]), "spot_mess": L.get("spot_mess", L["cat_mess"]),
            "chair_foot": [cx + 40, L.get("spot_day", L["cat_day"])[1]],
            "drawer": [L["stool"] - 1, fy - 12, 18, 14],
            "laptop": [L["stool"] + 1, fy - 21, 12, 9],      # tapped, it opens the notes: the first minute and the ask box
        }
    data = {
        "palette": [h for _, h in PALETTE],
        "ink": INK, "milk": MILK, "rose": ROSE,
        "lights": [light(h)[1] for h in range(24)],
        "dye": [list(d) for d in DYE], "thread": THREAD,
        "layouts": lay,
        "font": FONT,
        "sprites": sprites(),
    }
    with open(os.path.join(out, "room.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"))
    print("wrote", len(os.listdir(out)), "files to", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "web", "room"))
