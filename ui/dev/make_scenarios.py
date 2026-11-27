#!/usr/bin/env python3
"""Writes ui/dev/scenarios/*. Values are MADE UP from ENGINE-API.md field tables.
Times are seconds relative to now (<= 0); fake_engine.py turns them into epochs."""
import json, os

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scenarios")
SHOP = "/home/sam/shop"
H = 3600


def put(scn, name, obj):
    d = os.path.join(BASE, scn)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".json"), "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")


def who(pid, comm, argv, markers=None, parents=None):
    w = {"pid": pid, "comm": comm, "argv": argv, "uid": 1000, "sid": 3900, "pgid": pid,
         "tty": "pts/1", "cgroup": "/user.slice/user-1000.slice/session-3.scope"}
    if markers:
        w["agent_markers"] = markers
    if parents:
        w["parents"] = parents
    return w


def group(id, t0, t1, w, by, counts, bytes_, where, paths, n, destructive, lost=0,
          undone=False, by_sk=False, **extra):
    g = {"id": id, "t0": t0, "t1": t1, "who": w, "by": by, "counts": counts, "bytes": bytes_,
         "where": where, "paths": paths, "n": n, "destructive": destructive, "lost": lost,
         "undone": undone, "by_sk": by_sk}
    g.update(extra)
    return g


FS = [
    {"mnt": "/", "type": "ext4", "cow": False, "hidden": True, "free_bytes": 31000000000,
     "size_bytes": 120000000000, "kept_bytes": 2400000000, "standing_bytes": 300000000, "packs_bytes": 0},
    {"mnt": "/data", "type": "btrfs", "cow": True, "hidden": True, "free_bytes": 410000000000,
     "size_bytes": 1000000000000, "kept_bytes": 5100000000, "standing_bytes": 0, "packs_bytes": 800000000},
]
NOT_KEPT = [
    {"path": "/var/log", "why": "log files change all the time and are not worth keeping"},
    {"path": "/var/cache", "why": "caches can be made again"},
]


def status(**kw):
    s = {"ok": True, "watching": True, "scanning": False, "since": -200000, "version": "0.2",
         "filesystems": FS, "protected": [], "not_kept": NOT_KEPT, "files": 184233, "folders": 21107,
         "kept": {"bytes": 7500000000, "things": 5120, "standing_bytes": 300000000},
         "keep_hours": 24.0, "oldest": -80000, "held": [], "gaps": [], "databases": None,
         "low": [], "backlog": {"events_bytes": 0, "settling": 0, "opens_waiting": 0},
         "unprotected": [],
         "stats": {"held": 0, "lost": 0, "unprotected": 0, "flushes": 412, "gate_timeouts": 0, "leases": 38}}
    s.update(kw)
    return s


def space(st):
    return {"ok": True, "filesystems": st["filesystems"], "biggest": [
        {"path": SHOP + "/node_modules/.cache/webpack/main.pack", "bytes": 910000000, "t": -30000, "id": 1061},
        {"path": SHOP + "/data/orders.sqlite", "bytes": 734003200, "t": -9000, "id": 1262},
        {"path": SHOP + "/node_modules/typescript/lib/typescript.js", "bytes": 9100000, "t": -30000, "id": 1075},
        {"path": SHOP + "/src/assets/hero.psd", "bytes": 8200000, "t": -30000, "id": 1090},
        {"path": SHOP + "/worker/queue.json", "bytes": 1200000, "t": -9000, "id": 1263}],
        "keep_hours": st["keep_hours"], "oldest": st["oldest"], "databases": None}


def common(scn, st, groups, held=None):
    put(scn, "status", st)
    put(scn, "list", {"ok": True, "groups": groups})
    put(scn, "held", {"ok": True, "held": held or []})
    put(scn, "space", space(st))
    put(scn, "keep", {"ok": True, "keep_hours": st["keep_hours"]})


def old_groups():
    return [
        group(1001, -18000, -17990, who(3201, "npm", ["npm", "install"]), ["npm", "node"],
              {"create": 25}, 0, SHOP + "/node_modules", [SHOP + "/node_modules/left-pad/index.js",
              SHOP + "/node_modules/left-pad/package.json"], 25, False),
        group(1030, -9000, -8990, who(3340, "git", ["git", "pull"]), ["git"],
              {"create": 6}, 0, SHOP + "/src", [SHOP + "/src/cart.js", SHOP + "/src/checkout.js"], 6, False),
    ]


def quiet():
    st = status()
    common("quiet", st, old_groups())


def busy():
    st = status(backlog={"events_bytes": 4200000, "settling": 3, "opens_waiting": 1})
    gs = old_groups() + [
        group(1100, -19, -14, who(4200, "npm", ["npm", "run", "build"]), ["npm", "node"],
              {"create": 14}, 0, SHOP + "/dist", [SHOP + "/dist/main.js", SHOP + "/dist/main.css"], 14, False),
        group(1114, -12, -8, who(4210, "tsc", ["tsc", "-p", "."]), ["tsc", "node"],
              {"create": 9}, 0, SHOP + "/dist", [SHOP + "/dist/cart.js"], 9, False),
        group(1123, -6, -1, who(4230, "webpack", ["webpack", "--watch"]), ["webpack", "node"],
              {"create": 5}, 0, SHOP + "/dist", [SHOP + "/dist/vendor.js"], 5, False),
    ]
    common("busy", st, gs)


def held():
    item = {"id": 3, "t": -40, "path": SHOP + "/data/orders.sqlite", "size": 734003200,
            "by": "python3", "pid": 6001, "why": "there is no room on this disk to keep a copy first"}
    fs = [dict(FS[0], free_bytes=420000000), FS[1]]
    low = [{"mnt": "/", "free_bytes": 420000000, "size_bytes": 120000000000, "held_bytes": 734003200,
            "waiting": 1, "thinned": 0, "biggest": [
                {"path": "/var/cache/apt/archives", "bytes": 1800000000, "count": 212, "kind": "folder",
                 "free_cmd": "sudo sk free /var/cache/apt/archives"},
                {"path": SHOP + "/node_modules/.cache", "bytes": 910000000, "count": 3400, "kind": "folder",
                 "free_cmd": "sudo sk free " + SHOP + "/node_modules/.cache"}]}]
    st = status(filesystems=fs, low=low, held=[item],
                stats={"held": 1, "lost": 0, "unprotected": 0, "flushes": 412, "gate_timeouts": 0, "leases": 38})
    common("held", st, old_groups(), [item])


def notwatching():
    st = status(watching=False, scanning=False, since=None, gaps=[[-600, None]])
    common("notwatching", st, [])
    put("notwatching", "list", {"ok": False, "say": "ScriptKitty is still taking its first look at your files. Try again in a moment."})


def scanning():
    st = status(watching=False, scanning=True, since=None, oldest=None, files=51200, folders=6020)
    common("scanning", st, [])
    put("scanning", "list", {"ok": False, "say": "ScriptKitty is still taking its first look at your files. Try again in a moment."})


def offgap():
    st = status(gaps=[[-7200, -7000]],
                unprotected=[{"t": -7100, "path": SHOP + "/uploads/banner.png", "why": "ScriptKitty was not running at the time"}],
                stats={"held": 0, "lost": 1, "unprotected": 1, "flushes": 412, "gate_timeouts": 0, "leases": 38})
    gs = old_groups() + [
        group(1050, -7150, -7050, {}, [], {"delete": 3, "change": 1}, 640000, SHOP + "/uploads",
              [SHOP + "/uploads/banner.png", SHOP + "/uploads/logo.png", SHOP + "/uploads/old1.png"], 4, True,
              lost=1, off=True)]
    common("offgap", st, gs)


def wreck():
    st = status()
    A, B, C, D, E, F, G, Hh = 1012, 1060, 1305, 1360, 1410, 1460, 1510, 1530
    claude = [{"pid": 4100, "comm": "claude", "argv": ["claude"]}]
    bp = [SHOP + "/node_modules/express/index.js", SHOP + "/node_modules/express/package.json",
          SHOP + "/node_modules/lodash/lodash.js", SHOP + "/src/index.js", SHOP + "/src/cart.js"]
    gs = [
        group(A, -35500, -35450, who(3201, "npm", ["npm", "install"]), ["npm", "node"], {"create": 40}, 0,
              SHOP + "/node_modules", [SHOP + "/node_modules/express/index.js",
              SHOP + "/node_modules/express/package.json", SHOP + "/node_modules/lodash/lodash.js"], 40, False),
        group(B, -30000, -29990, who(4150, "rm", ["rm", "-rf", "node_modules", "src"], ["CLAUDECODE"], claude),
              ["rm"], {"delete": 212, "rmdir": 31}, 48000000, SHOP, bp, 243, True),
        group(C, -22000, -21990, who(4400, "sed", ["sed", "-i", "s/http:/https:/", "src/app.js", "src/routes.js", "src/cart.js"],
              ["CLAUDECODE"], claude), ["sed"], {"change": 3}, 21000, SHOP + "/src",
              [SHOP + "/src/app.js", SHOP + "/src/routes.js", SHOP + "/src/cart.js"], 3, True),
        group(D, -16000, -15999, who(4500, "mv", ["mv", "old", "archive"]), ["mv"], {"rename": 2}, 0, SHOP,
              [SHOP + "/old", SHOP + "/old.sql"], 2, True),
        group(E, -12000, -11990, {}, ["docker"], {}, 0, "container shop-db", ["container shop-db"], 1, True,
              what="removed the container shop-db"),
        group(F, -9000, -8990, who(4700, "rm", ["rm", "-r", "worker/jobs", "worker/queue.json"]), ["rm", "systemctl"],
              {"delete": 5, "change": 1}, 2400000, SHOP + "/worker",
              [SHOP + "/worker/jobs/1.json", SHOP + "/worker/jobs/2.json", SHOP + "/worker/queue.json"], 6, True,
              lost=2, also=["stopped the service shop-worker"]),
        group(G, -4000, -3990, who(4800, "rm", ["rm", "-f", "logs/a.log"]), ["rm"], {"delete": 9}, 330000,
              SHOP + "/logs", [SHOP + "/logs/a.log", SHOP + "/logs/b.log"], 9, True, undone=True),
        group(Hh, -3900, -3897, {"comm": "sk", "argv": ["sk", "undo", str(G)]}, ["sk"], {"create": 9}, 0,
              SHOP + "/logs", [], 9, False, by_sk=True),
    ]
    common("wreck", st, gs)

    def ent(n, t, op, path, **kw):
        e = {"n": n, "t": t, "op": op, "path": path}
        e.update(kw)
        return e
    ents = [ent(B + 0, -30000, "delete", SHOP + "/node_modules/express/index.js", size=14200, how="link"),
            ent(B + 1, -30000, "delete", SHOP + "/node_modules/express/package.json", size=3100, how="link"),
            ent(B + 2, -30000, "delete", SHOP + "/node_modules/lodash/lodash.js", size=544000, how="copy"),
            ent(B + 3, -30000, "delete", SHOP + "/node_modules/lodash/package.json", size=1800, how="copy"),
            ent(B + 4, -29999, "delete", SHOP + "/node_modules/typescript/lib/typescript.js", size=9100000, how="link"),
            ent(B + 5, -29999, "rmdir", SHOP + "/node_modules/express/lib"),
            ent(B + 6, -29999, "rmdir", SHOP + "/node_modules/express"),
            ent(B + 7, -29995, "delete", SHOP + "/src/index.js", size=2200, how="copy"),
            ent(B + 8, -29995, "delete", SHOP + "/src/cart.js", size=6100, how="copy"),
            ent(B + 9, -29994, "rmdir", SHOP + "/src")]
    put("wreck", "show-%d" % B, {"ok": True, "summary": gs[1], "entries": ents})
    ents = []
    for i, (f, sz) in enumerate([("app.js", 7400), ("app.js", 7410), ("routes.js", 5200), ("routes.js", 5210),
                                  ("cart.js", 6100), ("cart.js", 6110), ("app.js", 7420), ("cart.js", 6120)]):
        ents.append(ent(C + i, -22000 + i * 0.5, "change", SHOP + "/src/" + f, size=sz, bs=sz - 10, how="copy"))
    put("wreck", "show-%d" % C, {"ok": True, "summary": gs[2], "entries": ents})
    ents = [ent(F + i, -9000, "delete", SHOP + "/worker/jobs/%d.json" % (i + 1), size=900 + i, how="copy") for i in range(3)]
    ents += [ent(F + 3, -9000, "delete", SHOP + "/worker/jobs/4.json", size=0, lost=True, why="no copy could be kept"),
             ent(F + 4, -8999, "delete", SHOP + "/worker/jobs/5.json", size=0, lost=True, why="no copy could be kept")]
    ents += [ent(F + 5 + i, -8999 + i, "change", SHOP + "/worker/queue.json", size=1200 + i, bs=1190, how="copy") for i in range(3)]
    put("wreck", "show-%d" % F, {"ok": True, "summary": gs[5], "entries": ents})

    put("wreck", "undo-%d" % B, {"ok": True, "restored": 212, "folders": 31, "bytes": 48000000,
                                   "not_restored": [], "steps": [], "seconds": 0.4, "mark": 1900})
    put("wreck", "undo-%d" % F, {"ok": False, "restored": 3, "bytes": 1200, "not_restored": [
        {"path": SHOP + "/worker/jobs/3.json", "why": "this one needs sudo"},
        {"path": SHOP + "/worker/jobs/4.json", "why": "no copy was kept"}],
        "say": "1 of these need sudo. Run the same command with sudo to put those back too.",
        "steps": ["started the service shop-worker again"], "services": 1, "seconds": 0.2, "mark": 1910})
    put("wreck", "undo-%d" % E, {"ok": True, "containers": 1, "not_restored": [],
                                   "steps": ["made the container shop-db again and started it"], "seconds": 2.1, "mark": 1920})
    put("wreck", "undo-%d" % C, {"ok": True, "restored": 3, "bytes": 21000, "not_restored": [], "steps": [],
                                   "still_open": [{"path": SHOP + "/src/app.js", "pid": 5120, "comm": "node"}],
                                   "seconds": 0.1, "mark": 1930})
    put("wreck", "undo-%d" % D, {"ok": True, "renamed": 2, "not_restored": [], "steps": [], "seconds": 0.1, "mark": 1940})
    put("wreck", "back", {"ok": True, "restored": 220, "folders": 31, "removed": 4, "renamed": 2, "attrs": 1,
                           "bytes": 49000000, "not_restored": [], "steps": [], "seconds": 1.3, "mark": 1950})
    print("wreck ids: a=%d b=%d c=%d d=%d e=%d f=%d g=%d h=%d" % (A, B, C, D, E, F, G, Hh))


def cloud():
    """An agent's cloud calls beside one file change: a delete that was kept, an overwrite and a create. The lines are
    as the engine's `list` answers them (`cloud`: verb, host, path, kept; never a key, header or body)."""
    st = status()
    c = lambda verb, host, path, kept: [{"verb": verb, "host": host, "path": path, "kept": kept}]
    cg = lambda id, t, verb, path, kept, destructive: group(
        id, t, t, {}, [], {}, 0, "", [], 1, destructive, kinds=["cloud"], cloud=c(verb, "api.example.com", path, kept))
    gs = old_groups() + [
        group(1400, -3100, -3095, who(4400, "rm", ["rm", "notes.txt"]), ["rm"], {"delete": 1}, 12, SHOP, [SHOP + "/notes.txt"], 1, True),
        cg(1410, -1500, "deleted", "/bucket/item-7", True, True),
        cg(1420, -1490, "changed", "/bucket/item-8", True, True),
        cg(1430, -300, "made", "/bucket/item-9", None, False),
    ]
    common("cloud", st, gs)


def notebook():
    """Ordinary changes (a small delete, an overwrite, a rename), a cloud line the way the Windows engine words it
    (`cloud_admin`), and the platform's own churn in AppData. `synth.json` makes the stand-in answer an undo or a go-back
    for ANY of these from their counts (see fake_engine.py)."""
    st = status()
    WIN = "C:\\Users\\sam\\AppData\\Local\\"
    c = lambda verb, host, path, kept: [{"verb": verb, "host": host, "path": path, "kept": kept}]
    gs = [
        group(2001, -5400, -5399, who(4400, "rm", ["rm", "notes.txt"]), ["rm"], {"delete": 1}, 1200, SHOP, [SHOP + "/notes.txt"], 1, True),
        group(2002, -4000, -3999, who(4410, "sed", ["sed", "-i", "s/a/b/", "src/app.js"]), ["sed"], {"change": 1}, 7400, SHOP + "/src",
              [SHOP + "/src/app.js"], 1, True),
        group(2003, -3000, -2999, who(4420, "mv", ["mv", "old.sql", "archive.sql"]), ["mv"], {"rename": 1}, 0, SHOP,
              [SHOP + "/old.sql"], 1, True),
        group(2004, -2000, -1999, who(4430, "npm", ["npm", "install"]), ["npm"], {"create": 2}, 0, SHOP + "/node_modules",
              [SHOP + "/node_modules/a/index.js"], 2, False),
        group(2005, -1500, -1500, {}, [], {}, 0, "", [], 1, True, kinds=["cloud"], cloud_admin=True, cloud_who="unknown",
              cloud=c("deleted", "api.example.com", "/bucket/item-7", True)),
        group(2010, -1200, -1190, {}, [], {"change": 150}, 0, WIN + "Temp", [WIN + "Temp\\a.tmp", WIN + "Temp\\b.tmp"], 150, True),
        group(2011, -900, -880, {}, [], {"delete": 12, "change": 40}, 0, WIN + "Microsoft\\Edge\\User Data",
              [WIN + "Microsoft\\Edge\\User Data\\Default\\Cache\\f_1"], 52, True, lost=1),
        group(2012, -600, -590, {}, [], {"change": 24}, 0, WIN + "Packages", [WIN + "Packages\\x\\y.dat"], 24, True),
    ]
    common("notebook", st, gs)
    put("notebook", "synth", {"ok": True})
    put("notebook", "show-2001", {"ok": True, "summary": gs[0], "entries": [
        {"n": 2001, "t": -5400, "op": "delete", "path": SHOP + "/notes.txt", "size": 1200, "how": "copy"}]})


def appdata():
    """Only the platform's own churn, and one big-looking delete of its temp files with a `lost`: the room must stay tidy."""
    st = status()
    WIN = "C:\\Users\\sam\\AppData\\Local\\"
    gs = [
        group(2101, -2400, -2390, {}, [], {"change": 150}, 0, WIN + "Temp", [WIN + "Temp\\a.tmp"], 150, True),
        group(2102, -1800, -1790, {}, [], {"delete": 14}, 0, WIN + "Temp", [WIN + "Temp\\b.tmp"], 14, True, lost=2),
        group(2103, -900, -890, {}, [], {"delete": 30}, 0, WIN + "Microsoft\\Windows\\INetCache", [WIN + "Microsoft\\Windows\\INetCache\\x"], 30, True),
    ]
    common("appdata", st, gs)
    put("appdata", "synth", {"ok": True})


for fn in (quiet, busy, held, notwatching, scanning, offgap, wreck, cloud, notebook, appdata):
    fn()
with open(os.path.join(BASE, "README.md"), "w") as f:
    f.write("These answers are MADE UP from the field tables in ENGINE-API.md; they were not captured from a real engine.\n"
            "The real captured ones replace them when the engine's builder delivers them.\n")
