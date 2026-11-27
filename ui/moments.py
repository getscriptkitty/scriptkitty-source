#!/usr/bin/env python3
"""The room's reading of the last 24 hours: which changes are a moment on the thread, how big each one
is, and the one line the cat says there. Built by script from the engine's `list` answer; no model.

The rule (the builder's own, written to be ruled on):

1. Only changes of the last 24 hours count. ScriptKitty's own put-backs (`by_sk`) never count.
2. A change is BIG when it removed or overwrote at least BIG_REMOVED things (`counts.delete` + `counts.rmdir` +
   `counts.change`; creates never count) or the
   engine says something could not be saved (`lost` > 0). Every other change is SMALL.
3. Changes less than MERGE_SECONDS apart are one moment. A moment is big while it holds a big change
   that has not been undone. A big moment knocks one thing over: the plant for the first, the books for the next
   separate moment, the plant again after that. A tap on the thing on the floor undoes ALL of that moment's big
   changes (`open[].ids`), however many they are.
4. The cat walks only to a mess: it sits beside it while a big change before the time shown is still
   not undone. At a small moment, or when the hour before the time shown holds a change, it stays where
   it is and only lifts its head and ears.
5. Asleep (nothing risky) = no change in that hour and no big change still not undone.
6. The lines carry no sizes, timings or paths: a count of files and folders, or "Two small changes."
7. A cloud change (the engine's `cloud` list on a group: an agent's call to a web service, kept or written down
   by the cloud engine) is a moment of its OWN kind (`kind: "cloud"`, never big: nothing falls, nothing to tap).
   Cloud changes do NOT merge across runs: each cloud line of the engine's list (one burst of one agent) is one moment,
   with the same id as the notebook's line, so the room's Undo is the notebook's Undo (n20, real run 12). Only groups
   the engine left as SINGLE calls (the Mac engine; no `cloud_who`) fold, by the notebook's rule: same host and kind,
   under CLOUD_GAP (60 s) between neighbours, keeping every member's id. Its line says the host and no path ("An agent
   deleted something on api.example.com."); the notes page (words.py) says the path too. Never a key, header or body:
   the engine's list carries none. The moment carries `act` (cloud_act): the notebook line's own Undo for the room to offer when
   the ball is on it ("Undo this", same ids, the same `undo` call), n25.
8. QUIET BACKGROUND (see QUIET below): changes the platform makes to its own files (Windows' AppData churn,
   caches, the trash, temp files) are never a moment, never big, never tip anything, and never wake the cat. They
   are counted (`quiet` in the model) and the notebook shows them as one line that opens.

    python3 ui/moments.py --list list.json [--now EPOCH]
"""
import argparse, json, sys, time

DAY = 86400
BIG_REMOVED = 5          # provisional (2026-11-12): my pick from one fixture, accepted for the first showing
COUNT_OVERWRITES = True  # the owner's rule (2026-11-15): files changed in place count toward BIG_REMOVED, like deletes
MERGE_SECONDS = 600
BURST_SECONDS = 5        # a small change within this of a line of the burst (a big one, or one already joined) is the same burst: the tap takes it too
BURST_SPAN = 15          # ... but a burst never reaches further than this before its big lines' start or after their end (run 24's slowest: 5.4 s)
STREAM_LINES = 3         # a file in this many small lines near the burst (or through the moment on both sides of it) is a stream: see stream_paths
CLOUD_GAP = 60           # the notebook's own gap (skd/win.py CLOUD_GAP): single cloud calls this close, same host and kind, are one line
AWAKE_SECONDS = 3600
THINGS = ("plant", "books")


# ---------------------------------------------------------------- the platform's own churn, as ONE table
#
# A change whose every path matches a row here is quiet background: not a moment, not big, nothing falls, the
# cat stays asleep. Matching is on the path with / or \\ as the separator, case folded.
#   "folder"  the path holds these folders in a row (a "*" is any one folder)
#   "name"    the file is called exactly this        "ext"  the file name ends with this
#   "prefix"  the file name starts with this
# os: which platform's own churn it is (only used to word the notebook's line; every row applies on every platform,
# because the list may be read on a different machine from the one that made it).
QUIET = [
    # os,       kind,     pattern
    ("windows", "folder", ["appdata", "local", "temp"]),
    ("windows", "folder", ["appdata", "local", "microsoft"]),        # includes Edge's profile and caches
    ("windows", "folder", ["appdata", "local", "packages"]),
    ("windows", "folder", ["appdata", "local", "d3dscache"]),                     # the GPU shader cache; it filled the notebook after the recorded wreck
    ("windows", "folder", ["appdata", "local", "connecteddevicesplatform"]),   # Windows' activity cache (found on the recorded run: its one unsaved write tipped the plant on a fresh install)
    ("windows", "folder", ["appdata", "locallow"]),                   # low-integrity program data (CryptnetUrlCache, ...)
    ("windows", "folder", ["appdata", "local", "scriptkitty"]),
    ("windows", "folder", ["appdata", "roaming", "microsoft"]),
    ("windows", "folder", ["appdata", "local", "google", "chrome"]),
    ("windows", "folder", ["appdata", "local", "mozilla"]),
    ("windows", "folder", ["appdata", "roaming", "mozilla"]),
    ("windows", "folder", ["appdata", "local", "bravesoftware"]),
    ("windows", "ext", ".tmp"),
    ("windows", "prefix", "~$"),
    ("windows", "name", "thumbs.db"),
    ("windows", "name", "desktop.ini"),
    ("linux", "folder", ["home", "*", ".cache"]),
    ("linux", "folder", ["root", ".cache"]),
    ("linux", "folder", ["home", "*", ".local", "share", "trash"]),
    ("linux", "folder", ["home", "*", ".config", "google-chrome"]),
    ("linux", "folder", ["home", "*", ".config", "chromium"]),
    ("linux", "folder", ["home", "*", ".config", "microsoft-edge"]),
    ("linux", "folder", ["home", "*", ".mozilla"]),
    ("mac", "folder", ["users", "*", "library", "caches"]),
    ("mac", "folder", ["users", "*", "library", "biome"]),            # these three wrote in the background on a real Mac (run 3, 21 Nov)
    ("mac", "folder", ["users", "*", "library", "trial"]),
    ("mac", "folder", ["users", "*", "library", "statuskit"]),
    ("mac", "folder", ["users", "*", ".trash"]),
    ("mac", "folder", ["users", "*", "library", "application support", "google", "chrome"]),
    ("mac", "folder", ["users", "*", "library", "application support", "firefox"]),
    ("mac", "folder", ["users", "*", "library", "application support", "microsoft edge"]),
    ("mac", "name", ".ds_store"),
]
QUIET_WORDS = {"windows": "Windows", "linux": "Your computer", "mac": "macOS"}


def _segments(path):
    return [x for x in str(path).replace("\\", "/").lower().split("/") if x]


def _has_run(segs, pat):
    for i in range(len(segs) - len(pat) + 1):
        if all(p == "*" or p == segs[i + j] for j, p in enumerate(pat)):
            return True
    return False


def quiet_os(path):
    """Which platform's own churn this path is, or None when it is the person's."""
    if not isinstance(path, str) or not path:
        return None
    segs = _segments(path)
    if not segs:
        return None
    base = segs[-1]
    for os_, kind, pat in QUIET:
        if kind == "folder" and _has_run(segs, pat):
            return os_
        if kind == "name" and base == pat:
            return os_
        if kind == "ext" and base.endswith(pat) and base != pat:
            return os_
        if kind == "prefix" and base.startswith(pat):
            return os_
    return None


def quiet_of(g):
    """The platform ('windows', 'linux', 'mac', or 'mixed') when the whole change is the system's own churn, else None.
    The engine lists up to a few paths of a change (`paths`); when it lists fewer than the change holds (`n`), the
    folder it names (`where`) must be quiet too, so a big delete that merely STARTS among cache files is not hidden."""
    if not isinstance(g, dict) or g.get("by_sk") or cloud_items(g) or (g.get("what") and not g.get("paths")):
        return None
    paths = [p for p in (g.get("paths") or []) if isinstance(p, str) and p]
    n = g.get("n")
    complete = bool(paths) and (not isinstance(n, int) or isinstance(n, bool) or n <= len(paths))
    found = [quiet_os(p) for p in paths]
    if paths and all(found):
        if not complete and not quiet_os(g.get("where")):
            return None
        return found[0] if len(set(found)) == 1 else "mixed"
    if not paths and quiet_os(g.get("where")):
        return quiet_os(g.get("where"))
    return None


def quiet_summary(groups):
    """The one line for a set of quiet changes: {text, groups, files, os, ids}, or None when there are none."""
    gs = [g for g in groups if isinstance(g, dict)]
    if not gs:
        return None
    files = sum(_n(v) for g in gs for v in (g.get("counts") if isinstance(g.get("counts"), dict) else {}).values()) or len(gs)
    kinds = {quiet_of(g) for g in gs}
    who = QUIET_WORDS.get(next(iter(kinds)), "Your computer") if len(kinds) == 1 else "Your computer"
    inside = all("/appdata/" in "/" + "/".join(_segments(p)) + "/" for g in gs for p in (g.get("paths") or [])
                 if isinstance(p, str)) and all(g.get("paths") for g in gs)
    text = "%s tidied %s of its own files%s" % (who, "{:,}".format(files), " in AppData" if inside and kinds == {"windows"} else "")
    return {"text": text, "groups": len(gs), "files": files, "os": next(iter(kinds)) if len(kinds) == 1 else "mixed",
            "ids": [g.get("id") for g in gs]}


def _n(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def plural(n, one, many=None):
    return "%s %s" % ("{:,}".format(n), one if n == 1 else (many or one + "s"))


def overwritten(g):
    """Files written over in place that were there before the change (the engine's `overwritten`; an engine that
    does not send it: `counts.change`). Counted with the deletes, 2026-11-15. Creates never count."""
    if not COUNT_OVERWRITES:
        return 0
    c = g.get("counts") if isinstance(g.get("counts"), dict) else {}
    return _n(g.get("overwritten")) if "overwritten" in g else _n(c.get("change"))


def size_of(g):
    c = g.get("counts") if isinstance(g.get("counts"), dict) else {}
    removed = _n(c.get("delete")) + _n(c.get("rmdir")) + overwritten(g)
    return "big" if removed >= BIG_REMOVED or _n(g.get("lost")) else "small"


def big_line(g):
    c = g.get("counts") if isinstance(g.get("counts"), dict) else {}
    dels, dirs = _n(c.get("delete")), _n(c.get("rmdir"))
    chg = overwritten(g)
    frm = []
    if dels:
        frm.append("counts.delete")
    if dirs:
        frm.append("counts.rmdir")
    if chg:
        frm.append("overwritten" if "overwritten" in g else "counts.change")
    removed = []
    if dels:
        removed.append(plural(dels, "file"))
    if dirs:
        removed.append(plural(dirs, "folder"))
    if removed or chg:
        if chg and not removed:
            text = "%s %s changed." % (plural(chg, "file"), "was" if chg == 1 else "were")
            short = "Changed: %s." % plural(chg, "file")
        else:
            gone = dels + dirs
            text = " and ".join(removed) + (" was deleted" if gone == 1 else " were deleted")
            short = "Deleted: " + ", ".join(removed)
            if chg:
                text += " and %s changed" % ("{:,}".format(chg))
                short += ", changed: %s" % plural(chg, "file")
            text += "."
            short += "."
    else:
        text = short = "Something here could not be saved."
        frm.append("lost")
    if _n(g.get("lost")) and (removed or chg):
        text += " %s could not be saved." % plural(g["lost"], "thing")
        frm.append("lost")
    many = dels + dirs + chg != 1
    return {"text": text, "short": short, "many": many, "from": frm}   # the place (`where`) is left for a tap, later


def same_burst(g, b):
    """Do two lines of the engine's list overlap in time, give or take BURST_SECONDS (t0 to t1, t1 alone when no t0)?"""
    def span(x):
        t1 = x.get("t1")
        t0 = x.get("t0") if isinstance(x.get("t0"), (int, float)) and not isinstance(x.get("t0"), bool) else t1
        return min(t0, t1), max(t0, t1)
    try:
        g0, g1 = span(g)
        b0, b1 = span(b)
    except TypeError:
        return False
    return g0 <= b1 + BURST_SECONDS and b0 <= g1 + BURST_SECONDS


def in_span(g, bigs):
    """Is line g inside the burst's longest reach: from BURST_SPAN before the big lines' start to BURST_SPAN after their end?"""
    def ends(x):
        t1 = x.get("t1")
        t0 = x.get("t0") if isinstance(x.get("t0"), (int, float)) and not isinstance(x.get("t0"), bool) else t1
        return min(t0, t1), max(t0, t1)
    try:
        g0, g1 = ends(g)
        lo = min(ends(b)[0] for b in bigs)
        hi = max(ends(b)[1] for b in bigs)
    except (TypeError, ValueError):
        return False
    return g0 >= lo - BURST_SPAN and g1 <= hi + BURST_SPAN


def stream_paths(lines, bigs=None):
    """Files (lower-cased) that an autosave or a sync tool writes again and again: STREAM_LINES or more of these small lines
    changed them. Only a line whose path list is whole (the engine lists up to its cap) is counted.
    With `bigs` (the moment's big lines), only around the burst: a file is a stream when STREAM_LINES of its small lines
    fall inside the burst's reach (in_span), or when it has STREAM_LINES lines in the moment with lines on BOTH sides of
    that reach (a slower autosave going on through the wreck). A document the person saved a few times in the minutes
    BEFORE the wreck is not a stream: the wreck's own line of it stays in the tap (round 8, a verifier on 7a33b2e:
    counted across the whole ten-minute moment, three saves before a wreck that wrote over that document in its own small
    line left it out of the plant's tap and wrecked; tests/win/check-win-burst-bound.py document_goes_back)."""
    seen, near, sides = {}, {}, {}
    lo = hi = None
    if bigs:
        try:
            lo = min(min(_ends(b)) for b in bigs) - BURST_SPAN
            hi = max(max(_ends(b)) for b in bigs) + BURST_SPAN
        except (TypeError, ValueError):
            lo = hi = None
    for g in lines:
        try:
            g0, g1 = _ends(g)
        except (TypeError, ValueError):
            g0 = g1 = None
        for p in whole_paths(g):
            seen[p] = seen.get(p, 0) + 1
            if lo is None or g0 is None:
                continue
            if g0 >= lo and g1 <= hi:
                near[p] = near.get(p, 0) + 1
            sides.setdefault(p, set()).add("before" if g1 < lo else "after" if g0 > hi else "in")
    if lo is None:
        return {p for p, n in seen.items() if n >= STREAM_LINES}
    return {p for p, n in seen.items() if near.get(p, 0) >= STREAM_LINES
            or (n >= STREAM_LINES and {"before", "after"} <= sides.get(p, set()))}


def _ends(x):
    t1 = x.get("t1")
    t0 = x.get("t0") if isinstance(x.get("t0"), (int, float)) and not isinstance(x.get("t0"), bool) else t1
    return min(t0, t1), max(t0, t1)


def whole_paths(g):
    paths = [p.lower() for p in (g.get("paths") or []) if isinstance(p, str)]
    n = g.get("n") if isinstance(g.get("n"), int) and not isinstance(g.get("n"), bool) else len(paths)
    return set(paths) if paths and len(paths) >= n else set()


def moment_big_line(down):
    """The one line for a moment's big changes still down. One change: its own line. Several (C: deleted and D: written
    over in the same ten minutes): their counts added, a file written over twice by the same paths counted once (Windows
    reported one write twice, findings 27 and 32)."""
    if len(down) == 1:
        return big_line(down[0])
    dels = sum(_n((g.get("counts") or {}).get("delete")) for g in down if isinstance(g.get("counts"), dict))
    dirs = sum(_n((g.get("counts") or {}).get("rmdir")) for g in down if isinstance(g.get("counts"), dict))
    chg, seen = 0, set()
    for g in down:
        n = overwritten(g)
        paths = [p for p in (g.get("paths") or []) if isinstance(p, str)]
        if n and paths and len(paths) >= (g.get("n") if isinstance(g.get("n"), int) else len(paths)):
            fresh = len({p.lower() for p in paths} - seen)
            seen |= {p.lower() for p in paths}
            n = min(n, fresh)
        chg += n
    lost = sum(_n(g.get("lost")) for g in down)
    one = {"counts": {"delete": dels, "rmdir": dirs}, "overwritten": chg}
    if lost:
        one["lost"] = lost
    return big_line(one)


NUMBER_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve"]


def count_word(n):
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else "{:,}".format(n)


def small_line(groups):
    """How many small changes the moment holds, as a person would say it. No sizes, no kinds."""
    n = len(groups)
    text = "%s small change%s." % (count_word(n), "" if n == 1 else "s") if n else "Small changes."
    return {"text": text, "short": "Small changes.", "from": ["groups"]}


VERBS = ("deleted", "changed", "made")


def cloud_items(g):
    """The cloud changes a group of the engine's `list` carries: [{verb, host, path, kept}], only well-formed ones."""
    out = []
    for c in (g.get("cloud") if isinstance(g.get("cloud"), list) else []):
        if isinstance(c, dict) and c.get("verb") in VERBS and isinstance(c.get("host"), str):
            out.append(c)
    return out


def verb_counts(g):
    """The engine's own count of a cloud group's calls per verb (`cloud_verbs`), or None. The `cloud` list stops at 20
    calls, so a burst of 50 deletes counted from it read "deleted 20 things"."""
    v = g.get("cloud_verbs") if isinstance(g, dict) else None
    if isinstance(v, dict) and v and all(k in VERBS and isinstance(c, int) and not isinstance(c, bool) and c > 0 for k, c in v.items()):
        return v
    return None


def cloud_phrase(items, path=False, verbs=None):
    """'deleted something on api.example.com' (with `path`, ': /the/thing' after it). Several: counted, by `verbs` (the
    engine's count per verb, verb_counts) when given, else by the items."""
    n = sum(verbs.values()) if verbs else len(items)
    hosts = sorted({str(c["host"]) for c in items})
    on = hosts[0] if len(hosts) == 1 else "%d places" % len(hosts)
    if n == 1:
        c = items[0]
        text = "%s something on %s" % (c["verb"], on)
        if path and c.get("path"):
            text += ": " + str(c["path"])
        return text
    verbs = set(verbs) if verbs else {c["verb"] for c in items}
    if verbs == {"made"}:
        return "made %s on %s" % (plural(n, "new thing"), on)
    if len(verbs) == 1:
        return "%s %s on %s" % (next(iter(verbs)), plural(n, "thing"), on)
    if "made" not in verbs:
        return "deleted or overwrote %s on %s" % (plural(n, "thing"), on)
    return "changed %s on %s" % (plural(n, "thing"), on)


def cloud_line(cl):
    """The moment's line: the cluster `cl` of cloud changes, as {text, short, from}."""
    live = [c for x in cl if not x["undone"] for c in x["cloud"]]
    if not live:
        return {"text": "A cloud change here was put back.", "short": "This was put back.", "from": ["undone"]}
    counted = [x["verbs"] for x in cl if not x["undone"]]
    verbs = None
    if all(counted):
        verbs = {}
        for v in counted:
            for k, c in v.items():
                verbs[k] = verbs.get(k, 0) + c
    text = "An agent %s." % cloud_phrase(live, verbs=verbs)
    if any(c.get("kept") is False and c["verb"] != "made" for c in live):
        text += " Nothing was kept of it."
    return {"text": text, "short": "A cloud change.", "from": ["cloud"]}


def cloud_act(part):
    """What the room can do for a cloud moment: the notebook line's own Undo (same ids, same `undo` call), or why it cannot.
    {can, label, ids} while a member is not yet put back and the notebook would show an Undo; {can: False, why} when the line is
    another person's or has no owner on record (the notebook shows no Undo there either); None when all of it is put back."""
    live = [x for x in part if not x["undone"] and x["id"] is not None]
    if not live:
        return None
    if any(x.get("who") == "other" for x in live):
        return {"can": False, "why": "Another person on this computer made this change. It can be undone from their window."}
    if any(x.get("admin") for x in live):
        return {"can": False, "why": "Only an administrator can put this back. The notebook has the way."}
    return {"can": True, "label": "Undo this", "ids": [x["id"] for x in live]}


def model(list_reply, now=None, reach=True, headline=None):
    now = time.time() if now is None else now
    out = {"ok": True, "now": now, "span": DAY, "reach": bool(reach), "moments": [], "changes": [],
           "rule": {"big_removed": BIG_REMOVED, "merge_seconds": MERGE_SECONDS, "awake_seconds": AWAKE_SECONDS}}
    if headline:
        out["headline"] = headline
    groups, clouds, quiet = [], [], []
    if isinstance(list_reply, dict) and list_reply.get("ok", True):
        for g in list_reply.get("groups") or []:
            if not isinstance(g, dict) or g.get("by_sk"):
                continue
            if quiet_of(g):
                t_ = g.get("t1")
                if isinstance(t_, (int, float)) and not isinstance(t_, bool) and now - DAY <= t_ <= now + 5:
                    quiet.append(g)
                continue
            t = g.get("t1")
            if not isinstance(t, (int, float)) or isinstance(t, bool) or not (now - DAY <= t <= now + 5):
                continue
            if cloud_items(g):
                ci = cloud_items(g)
                # a group the engine did not fold itself (one call, no `cloud_who`: the Mac engine makes one group per call)
                # may be folded below; the Windows engine's lines always carry `cloud_who` and are already folded
                clouds.append({"id": g.get("id"), "t": t, "undone": bool(g.get("undone")), "cloud": ci,
                               "who": g.get("cloud_who"), "admin": bool(g.get("cloud_admin")), "verbs": verb_counts(g),
                               "single": len(ci) == 1 and "cloud_who" not in g})
                c_ = g.get("counts") if isinstance(g.get("counts"), dict) else {}
                if not any(_n(v) for v in c_.values()):
                    continue                      # only cloud in it: not a file change
            groups.append(g)
    q = quiet_summary(quiet)
    if q:
        out["quiet"] = q
    groups.sort(key=lambda g: (g["t1"], g.get("id") or 0))
    for g in groups:
        out["changes"].append({"id": g.get("id"), "t": g["t1"], "size": size_of(g), "undone": bool(g.get("undone"))})
    clusters = []
    for g in groups:
        if clusters and g["t1"] - clusters[-1][-1]["t1"] < MERGE_SECONDS:
            clusters[-1].append(g)
        else:
            clusters.append([g])
    things = {}
    n_big = 0
    for cl in clusters:
        # Two things in the room can fall, and each stands for a whole MOMENT, not for one change: the plant for the
        # first moment (cluster of big changes), the books for the next separate moment, the plant again after that.
        # One tap puts back that moment's own lines, all of them (`ids`). (Before 2026-11-16 each big change of a
        # cluster took the next thing, so a duplicate D: line took the plant, and the tap found no moment: finding 33.)
        bigs = [g for g in cl if size_of(g) == "big"]
        open_big = []
        if bigs:
            thing = THINGS[n_big % len(THINGS)]
            n_big += 1
            for g in bigs:
                things[g.get("id")] = thing
            down = [g for g in bigs if not g.get("undone")]
            # The same burst written down as two lines because it touched two places (Windows run 24: one wreck deleted
            # and wrote over 6 files in C:\Users\dev\r24 and 2 in D:\r24 in the same second; the D: line was "small", so
            # the tap put back only C: and the cat said "They are back." over D:'s two). A small line inside a big one's
            # own time, give or take BURST_SECONDS, is part of the moment's line and of its tap. Small lines further apart
            # in the ten minutes stay as they are: the tap never takes a change the moment's line does not count.
            # A burst is chained: a small line within BURST_SECONDS of any line already in it joins (run 24's fourth wreck
            # took 8 s on a busy VM: C: big at :43, e.bin alone at :48, D:\r24\db.bin alone at :49; db.bin was 6 s from
            # the big line and was left wrecked under a standing plant).
            # The chain has two bounds (a checker on 6bea283: with none, a stream of small changes each under 5 s apart,
            # an autosave or a sync tool, would all join the plant's tap and be put back with the wreck): no line further
            # than BURST_SPAN from the big lines' own time (run 24's slowest burst reached 5.4 s past its big line), and
            # no line of a file that is a stream (stream_paths: STREAM_LINES small lines near the burst, or on both sides of it); those stay
            # in the notebook with their own Undo. Seen there: one write written down twice is two lines of a file, not three.
            if down:
                # The burst is the big lines still DOWN, not every big line of the moment (round 9, real Windows
                # run 27 on VM 118: a wreck at 03:30:53 was tapped back; a second wreck at 03:37:30, in the same ten
                # minutes, wrote over D:\r27dev\doc.bin, saved by dev three times since 03:35:15. Measured from both
                # wrecks' big lines, the reach ran from 03:30:38 to 03:37:45 and held those saves, so the document read
                # as a stream and its line 197 was left out of the tap: api/room open ids [190]).
                still = list(down)
                small = [g for g in cl if size_of(g) != "big" and not g.get("by_sk")]
                streams = stream_paths(small, still)
                burst, rest, grew = still, [g for g in small if not g.get("undone") and in_span(g, still)
                                            and not (whole_paths(g) and whole_paths(g) <= streams)], True
                while grew:
                    grew = False
                    for g in list(rest):
                        if any(same_burst(g, b) for b in burst):
                            burst.append(g)
                            down.append(g)
                            rest.remove(g)
                            grew = True
                down.sort(key=lambda g: (g["t1"], g.get("id") or 0))
            if down:
                # `ids` newest first: room.js puts them back in this order, and two lines of one file (a file written over
                # twice in the moment, or one write written down twice: run 24, README finding 183) end at the OLDEST
                # version only when the oldest line is put back last. Oldest first ended run 24's tap with c.txt wrecked.
                open_big.append({"id": down[0].get("id"), "ids": [g.get("id") for g in reversed(down)], "thing": thing,
                                 "t": down[-1]["t1"], "line": moment_big_line(down)})
        only_del = all(not overwritten(g) for g in bigs)
        if open_big:
            line = open_big[0]["line"]
            m = {"t": open_big[-1]["t"], "size": "big", "open": open_big, "line": line,
                 "ids": [x.get("id") for x in cl]}
        else:
            line = small_line([g for g in cl if size_of(g) == "small"])
            if bigs:
                line = {"text": ("A big delete here was put back." if only_del else "A big change here was put back."), "short": "This was put back.", "from": ["undone"]}
            m = {"t": cl[-1]["t1"], "size": "small", "open": [], "line": line, "ids": [x.get("id") for x in cl]}
        out["moments"].append(m)
    for c in out["changes"]:
        c["thing"] = things.get(c["id"])
    clouds.sort(key=lambda x: (x["t"], x["id"] or 0))
    chains = {}                      # (host, made or not) -> the open fold of single calls
    folds = []
    for x in clouds:
        out["changes"].append({"id": x["id"], "t": x["t"], "size": "small", "kind": "cloud", "undone": x["undone"],
                               "thing": None})
        # ONE moment per cloud line of the engine's list, never a wider merge (n20, real run 12: the room joined an agent's 3
        # new things with 6 made two minutes before, which the notebook keeps as its own line, so the room's one Undo would
        # have taken away things from another run). The engine already folds one burst into one line; the room shows that
        # line as it is: same members, same id, same Undo. The one exception is a group the engine left as a SINGLE call
        # (the Mac engine): those fold by the notebook's own rule, same host and kind with less than CLOUD_GAP between
        # neighbours, so 20 calls in 30 s are one moment and two runs 2 minutes apart stay two. The moment keeps its members' ids.
        if x["single"]:
            c0 = x["cloud"][0]
            key = (str(c0["host"]), c0["verb"] == "made")
            cur = chains.get(key)
            if cur is not None and x["t"] - cur[-1]["t"] < CLOUD_GAP:
                cur.append(x)
                continue
            cur = chains[key] = [x]
            folds.append(cur)
        else:
            folds.append([x])
    for part in folds:
        out["moments"].append({"t": part[-1]["t"], "size": "small", "kind": "cloud", "open": [], "line": cloud_line(part),
                               "act": cloud_act(part), "ids": [x["id"] for x in part]})
    out["changes"].sort(key=lambda c: (c["t"], c["id"] or 0))
    out["moments"].sort(key=lambda m: m["t"])
    return out


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--list", required=True)
    p.add_argument("--now", type=float)
    a = p.parse_args(argv)
    with (sys.stdin if a.list == "-" else open(a.list)) as f:
        r = json.load(f)
    if isinstance(r, dict) and "answer" in r and "request" in r:
        r = r["answer"]
    json.dump(model(r, a.now), sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
