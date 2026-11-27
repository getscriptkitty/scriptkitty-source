#!/usr/bin/env python3
"""ui/words.py: the engine's answers put into plain words. By script, no model.

Every sentence the window shows is made here, and only from fields of an engine answer.
A sentence is a dict {"text": "...", "from": ["counts.delete", "where"]}: `from` names the fields of
the answer the sentence was built from, so a checker can hold the sentence against the answer.
Nothing here talks to the engine, reads a file of the user's, or knows the time unless it is given.

The verbs are the same ones `sk` uses (skd/cli.py: what(), print_report()), so the window and the
command line say the same thing about the same change.

As a command (for a checker; all input is JSON, "-" reads standard input):
    words.py window --status F --list F [--held F] [--now EPOCH] [--down]
    words.py line   --group F [--now EPOCH]
    words.py report --reply F [--kind undo|back] [--before-mark N]
    words.py show   --reply F
    words.py space  --reply F [--now EPOCH]
"""

import datetime as dt
import json
import os
import re
import shlex
import sys
import time

SCHEMA = 1

# ---------------------------------------------------------------- small words (as in skd/cli.py)


def num(n):
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "0"


def to_int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def plural(n, one, many=None):
    n = to_int(n)
    return f"{num(n)} {one if n == 1 else (many or one + 's')}"


def hsize(n):
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0.0
    if n < 1000:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        n /= 1000.0
        if n < 1000 or unit == "PB":
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
    return f"{n:.0f} B"


def clock(t, now=None):
    """14:32, or 'yesterday 14:32', or 'Nov 10 14:32'."""
    try:
        d = dt.datetime.fromtimestamp(float(t))
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"
    today = dt.datetime.fromtimestamp(now or time.time()).date()
    hm = d.strftime("%H:%M")
    if d.date() == today:
        return hm
    if d.date() == today - dt.timedelta(days=1):
        return f"yesterday {hm}"
    if d.year == today.year:
        return f"{d.strftime('%b')} {d.day} {hm}"
    return f"{d.strftime('%b')} {d.day} {d.year} {hm}"


def when(t, now=None):
    """'2 min ago' for recent things, a clock time for older ones."""
    now = now or time.time()
    try:
        age = now - float(t)
    except (TypeError, ValueError):
        return "?"
    if age < 10:
        return "just now"
    if age < 60:
        return f"{int(age)} s ago"
    if age < 3600:
        return f"{int(age // 60)} min ago"
    return clock(t, now)


def duration(s):
    try:
        s = float(s or 0)
    except (TypeError, ValueError):
        s = 0.0
    if s < 0.05:
        return "under 0.1 s"
    if s < 60:
        return f"{s:.1f} s"
    m, sec = divmod(int(round(s)), 60)
    if m < 60:
        return f"{m} min {sec} s"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def span(hours):
    try:
        h = float(hours)
    except (TypeError, ValueError):
        return "?"
    if h < 1:
        return plural(round(h * 60), "minute")
    if h >= 24 and abs(h / 24 - round(h / 24)) < 1e-9:
        return plural(round(h / 24), "day")
    if abs(h - round(h)) < 1e-9:
        return plural(round(h), "hour")
    return f"{h:g} hours"


def join_words(parts):
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def one_line(text, limit=None):
    """Text from the engine (a path, a program name, a sentence of its own), as its characters.
    Nothing is cut, joined or tidied: a name chosen by a program is data and is shown as it is.
    The page puts it on screen as text, never as markup. (`limit` is kept for callers; unused.)"""
    return "" if text is None else str(text)


def cap(text):
    return text[:1].upper() + text[1:] if text else text


def S(text, *frm):
    """One sentence and the answer fields it was built from."""
    return {"text": text, "from": [f for f in frm if f]}


# ---------------------------------------------------------------- one change (a group of `list`)

MAJOR_OPS = ("delete", "rmdir", "change")
KNOWN_OPS = ("delete", "rmdir", "change", "create", "mkdir", "rename", "attr")


def counts_of(g):
    c = g.get("counts")
    return c if isinstance(c, dict) else {}


def level(g):
    """Major: it removed or overwrote something, could not save something, touched a service,
    container or database in a way the engine calls destructive, or is a put-back of ours.
    Minor: everything else. Returns (level, the fields that made it major)."""
    if _moments().quiet_of(g):
        return "minor", []              # the platform's own churn is background, whatever it removed (moments.QUIET)
    c = counts_of(g)
    why = ["counts." + k for k in MAJOR_OPS if to_int(c.get(k)) > 0]
    if to_int(g.get("lost")) > 0:
        why.append("lost")
    kinds = [k for k in (g.get("kinds") or []) if k != "files"]
    if g.get("destructive") and _cloud_items(g):
        why.append("cloud")             # a cloud call that deleted or overwrote something (engine key `cloud`)
    elif g.get("destructive") and kinds:
        why.append("kinds")             # a service, container or volume (engine key `kinds`)
    elif g.get("destructive") and g.get("what"):
        why.append("what")              # engines without `kinds`: the step is only told in text
    elif g.get("destructive") and g.get("also"):
        why.append("also")
    if g.get("by_sk"):
        why.append("by_sk")
    return ("major" if why else "minor"), why


RAW_CLOUD = re.compile(r"^[A-Z]{3,7} https?://")


def _moments():
    import moments
    return moments


def _cloud_items(g):
    return _moments().cloud_items(g)


def settings_things(total, folders):
    """'5 files and 1 folder' from a total and how many of it are folders (the twin of skd/cli.py settings_things):
    the go-back's reply (`attrs`, `attrs_folders`) and a change's row (`counts.attr`, `attr_folders`)."""
    tot = to_int(total)
    dirs = max(0, min(tot, to_int(folders)))
    bits = ([plural(tot - dirs, "file")] if tot - dirs else []) + ([plural(dirs, "folder")] if dirs else [])
    return " and ".join(bits) or plural(tot, "file")


def what_words(g):
    """The verb part: 'removed 212 files and 31 folders'. Same verbs as `sk list`."""
    c = counts_of(g)
    n = lambda k: to_int(c.get(k))
    parts, frm = [], []
    files, dirs = n("delete"), n("rmdir")
    if files or dirs:
        bits = []
        if files:
            bits.append(plural(files, "file"))
            frm.append("counts.delete")
        if dirs:
            bits.append(plural(dirs, "folder"))
            frm.append("counts.rmdir")
        parts.append("removed " + " and ".join(bits))
    for key, verb, thing in (("change", "changed", "file"), ("create", "added", "file"),
                             ("mkdir", "made", "folder"), ("rename", "moved", "thing")):
        if n(key):
            parts.append(f"{verb} {plural(n(key), thing)}")
            frm.append("counts." + key)
    if n("attr"):
        # files and folders apart, as the go-back's reply says them (round 13; engine key `attr_folders`)
        parts.append("changed settings on " + settings_things(n("attr"), g.get("attr_folders")))
        frm.extend(("counts.attr", "attr_folders") if to_int(g.get("attr_folders")) else ("counts.attr",))
    other = sum(to_int(v) for k, v in c.items() if k not in KNOWN_OPS)
    if other:
        parts.append("made " + plural(other, "other change"))
        frm.extend("counts." + k for k in c if k not in KNOWN_OPS and to_int(c.get(k)))
    if parts:
        return S(join_words(parts), *frm)
    if g.get("n"):
        return S("made " + plural(g["n"], "change"), "n")
    return S("made some changes")


def who_words(g):
    """Who did it, as its own short sentence: 'The program rm did this.' Never more than the
    answer says. `by` holds the programs that made the change; `who` is the process that led
    them. None when the answer names nobody."""
    if g.get("off"):
        return S("It happened while I was not running.", "off")
    if g.get("by_sk"):
        return S("I did this when an undo or a go-back was asked for.", "by_sk")
    w = g.get("who") if isinstance(g.get("who"), dict) else {}
    argv = [str(a) for a in (w.get("argv") or [])]
    by = [one_line(b, 40) for b in (g.get("by") or []) if b]
    names, src = [], ""
    if by:
        names, src = by[:3], "by"
    elif w.get("comm"):
        names, src = [one_line(w["comm"], 40)], "who.comm"
    elif argv:
        names, src = [one_line(os.path.basename(argv[0]), 40)], "who.argv"
    noun = ("the program " if len(names) == 1 else "the programs ") + join_words(names) if names else ""
    if len(by) > 3:
        noun += " and others"
    if w.get("agent_markers"):
        if noun:
            return S(f"An AI helper did this, through {noun}.", "who.agent_markers", src)
        return S("An AI helper did this.", "who.agent_markers")
    if noun:
        return S(cap(noun) + " did this.", src)
    return None


def command_words(g):
    """The command line of the process that led the change, when it says more than a name."""
    w = g.get("who") if isinstance(g.get("who"), dict) else {}
    argv = [str(a) for a in (w.get("argv") or [])]
    if len(argv) < 2:
        return None
    return S(one_line(" ".join([os.path.basename(argv[0])] + argv[1:]), 200), "who.argv")


def things_in(g):
    return sum(to_int(v) for v in counts_of(g).values())


def line(g, now=None):
    """One line of the timeline: the sentence, its parts, its level, and its undo."""
    now = now or time.time()
    lvl, why_major = level(g)
    who, what = who_words(g), what_words(g)
    where = g.get("where")
    t = g.get("t1") or g.get("t0")
    cloud = _cloud_items(g)
    only_cloud = bool(cloud) and not things_in(g)
    only_step = bool(g.get("what")) and not things_in(g) and not only_cloud
    if only_cloud:
        # a cloud change (the engine's `cloud` list): the host and the thing's path, never a key, header or body
        sentence = S("An agent " + _moments().cloud_phrase(cloud, path=True, verbs=_moments().verb_counts(g)) + ".", "cloud")
    elif only_step:
        # a container, service or database step with no files: the engine's own words, as given
        sentence = S(cap(one_line(g["what"])).rstrip(".") + ".", "what")
    else:
        place, pfrom = "", []
        if where:
            place = (": " if things_in(g) == 1 else " in ") + one_line(where)
            pfrom = ["where"]
        if g.get("by_sk") and to_int(g.get("put_back")) > 0:
            # Windows: one put-back is one card, "I put back 10 files in D:\demo." (the folder when they share one)
            pb = to_int(g["put_back"])
            wh = one_line(where) if where else ""
            sentence = S("I put back %s%s." % (plural(pb, "file"), (": " if pb == 1 else " in ") + wh if wh else ""),
                         "put_back", *(["where"] if wh else []))
        elif g.get("by_sk"):
            # our own put-back says so in the line itself, so a closed row is not a riddle
            sentence = S(f"I put things back: {what['text']}{place}.", "by_sk", *(what["from"] + pfrom))
        else:
            sentence = S(f"{cap(what['text'])}{place}.", *(what["from"] + pfrom))
    notes = []
    for i, a in enumerate(g.get("also") or []):
        if cloud and RAW_CLOUD.match(str(a)):
            continue                    # the same call, said in plain words below
        notes.append(S("Also: " + one_line(a).rstrip(".") + ".", f"also[{i}]"))
    if cloud and not only_cloud:
        notes.append(S("Also: an agent " + _moments().cloud_phrase(cloud, path=True, verbs=_moments().verb_counts(g)) + ".", "cloud"))
    if any(c.get("kept") is False and c["verb"] != "made" for c in cloud):
        notes.append({"tone": "warn", **S("No copy of what it was could be kept.", "cloud")})
    if to_int(g.get("lost")) > 0:
        lost = to_int(g["lost"])
        notes.append({"tone": "warn", **S(f"{num(lost)} of these could not be saved.", "lost")})
    if to_int(g.get("admin_only")) > 0:
        n_admin = to_int(g["admin_only"])
        lead = ("1 of these old copies was kept before ScriptKitty marked copies with their owner. Only an administrator "
                "can put it back" if n_admin == 1 else
                f"{num(n_admin)} of these old copies were kept before ScriptKitty marked copies with their owner. Only an "
                "administrator can put them back")
        notes.append({"tone": "warn", **S(lead + ": sudo sk undo and the number of the change.", "admin_only")})
    if g.get("bytes"):
        notes.append(S(f"{hsize(g['bytes'])} of old copies kept for this.", "bytes"))
    cmd = None if g.get("by_sk") else command_words(g)
    if g.get("undone"):
        notes.append(S("This was undone.", "undone"))
    if g.get("undone"):
        undo = {"can": False, "why": S("Already undone.", "undone")}
    elif g.get("id") is None:
        undo = {"can": False, "why": S("This line has no number to undo by.")}
    elif only_cloud and g.get("cloud_who") == "other":
        # Windows: the cloud proxy wrote another person's name on these calls; theirs to put back, from their window
        undo = {"can": False, "why": S("Another person on this computer made this change; it can be undone from their "
                                       "window.", "cloud_who")}
    elif only_cloud and g.get("cloud_admin") and g.get("cloud_mac"):
        # the Mac engine, no owner on the calls (the cloud engine could not tell whose program made them, or root's):
        # the window cannot know they are this person's, so the administrator's command is named, in Terminal's words
        undo = {"can": False, "why": S("No one is on record for this cloud change, so only an administrator can put it "
                                       "back: open Terminal and run sudo sk undo %d." % g["id"], "cloud_admin"),
                "typed": "sudo sk undo %d" % g["id"]}
    elif only_cloud and g.get("cloud_admin") and "cloud_who" not in g:
        # an engine that does not say whose a cloud change is (and has no cloud put-back): no command is named
        undo = {"can": False, "why": S("ScriptKitty for Mac does not put cloud changes back yet.", "cloud_admin")}
    elif only_cloud and g.get("cloud_admin"):
        # Windows, no owner on the line (an old line, or the proxy could not tell who made the call): the window
        # cannot know it is this person's, so the administrator's command is named, once, plainly
        undo = {"can": False, "why": S("No one is on record for this cloud change, so only an administrator can put it "
                                       "back: open PowerShell as administrator and run sk undo %d." % g["id"],
                                       "cloud_admin"),
                "typed": "sk undo %d" % g["id"]}
    elif g.get("by_sk"):
        # a put-back of ours is taken back by going to the bookmark the engine took before it;
        # undoing its line is not the same thing (it would leave databases as they are)
        if g.get("before_mark"):
            undo = {"can": True, "label": "Take it back",
                    "request": {"cmd": "back", "mark": g["before_mark"]}}
        else:
            undo = {"can": False, "why": S("No undo for this line.", "by_sk")}
    else:
        undo = {"can": True, "label": "Undo", "request": {"cmd": "undo", "id": g["id"]}}
    # "Go back to before this": the time just before this change began. It also puts back everything after it,
    # which the confirm step says in numbers (back_preview). A put-back of ours has no such button.
    t0 = g.get("t0") or g.get("t1")
    if g.get("by_sk") or not isinstance(t0, (int, float)) or isinstance(t0, bool):
        go_back = {"can": False, "why": S("A put-back has no go-back of its own.", "by_sk")}
    elif only_cloud and g.get("cloud_admin") and g.get("cloud_mac"):
        go_back = {"can": False, "why": S("In Terminal, sudo sk undo %d puts this back." % g["id"], "cloud_admin"),
                   "typed": "sudo sk undo %d" % g["id"]}
    elif only_cloud and g.get("cloud_admin") and "cloud_who" not in g:
        go_back = {"can": False, "why": S("ScriptKitty for Mac has no go-back for cloud changes yet.", "cloud_admin")}
    elif only_cloud and g.get("cloud_admin"):
        go_back = {"can": False, "why": S("In that same window, this goes back to before this for everything, files too: "
                                          "sk back '@%s'." % ("%.3f" % (t0 - 0.001)).rstrip("0").rstrip("."), "cloud_admin"),
                   "typed": "sk back '@%s'" % ("%.3f" % (t0 - 0.001)).rstrip("0").rstrip(".")}
    elif only_cloud and g.get("cloud_who") == "other":
        go_back = {"can": False, "why": S("This is not your change, so there is no go-back for it here.", "cloud_who")}
    elif only_cloud:
        go_back = {"can": False, "why": S("A cloud change is put back with its own Undo.", "cloud")}
    else:
        go_back = {"can": True, "label": "Go back to before this", "t": t0 - 0.001}
    return {
        "id": g.get("id"),
        "t": t,
        "t0": g.get("t0") or t,
        "go_back": go_back,
        "quiet": bool(_moments().quiet_of(g)),
        "when": S(when(t, now), "t1" if g.get("t1") else "t0"),
        "clock": clock(t, now),
        "level": lvl,
        "why_major": why_major,
        "kind": "putback" if g.get("by_sk") else ("cloud" if only_cloud else "step" if only_step else "change"),
        "sentence": sentence,
        "by": who,
        "command": cmd,
        "notes": notes,
        "undone": bool(g.get("undone")),
        "ai": bool((g.get("who") or {}).get("agent_markers")) if isinstance(g.get("who"), dict) else False,
        "undo": undo,
    }


def sort_groups(groups):
    return sorted([g for g in (groups or []) if isinstance(g, dict)],
                  key=lambda g: (g.get("t1") or g.get("t0") or 0, g.get("id") or 0))


def timeline(groups, now=None, fold=True, extra=None):
    """Newest first. Major lines stand alone; runs of minor lines between them are folded
    into one row that opens. Every line, folded or not, keeps its own undo.
    `extra` is a second source of ready-made lines (each with "t" and "level"), laid in by
    time: database changes are not in `list` and will come from a request of their own."""
    now = now or time.time()
    out, run = [], []
    lines = [line(g, now) for g in sort_groups(groups)]
    lines += [x for x in (extra or []) if isinstance(x, dict) and "sentence" in x]
    lines.sort(key=lambda x: (x.get("t") or 0, x.get("id") or 0))

    def flush():
        if run:
            out.append({"row": "fold", "summary": S(plural(len(run), "smaller change"), "groups"),
                        "lines": list(run)})
            run.clear()

    quiet = [ln for ln in lines if ln.get("quiet")]
    lines = [ln for ln in lines if not ln.get("quiet")]
    for ln in reversed(lines):
        if fold and ln["level"] == "minor":
            run.append(ln)
        else:
            flush()
            out.append({"row": "line", **ln})
    flush()
    if quiet:
        # the platform's own housekeeping: ONE line that opens, last (moments.QUIET says what counts)
        qs = _moments().quiet_summary([g for g in (groups or []) if isinstance(g, dict) and _moments().quiet_of(g)])
        out.append({"row": "quiet", "summary": S(qs["text"] if qs else plural(len(quiet), "change"), "groups"),
                    "count": qs["files"] if qs else len(quiet), "lines": list(reversed(quiet))})
    return out


# ---------------------------------------------------------------- the one sentence


# When "no answer" stops being a pause: cat.DOWN_ESCALATE seconds of failed asks, over cat.DOWN_TRIES asks in a
# row (the reason is written beside them in ui/cat.py; the tray uses cat alone).


def restart_fix(platform=None):
    """{"why": S(...), "command": str}: how to start the service again, said for this machine. The names are the
    installers' own: a systemd unit `scriptkitty` on Linux, the scheduled task `ScriptKitty` (run at startup, as
    SYSTEM) on Windows, the launchd job `com.scriptkitty.mac` on macOS."""
    platform = platform or sys.platform
    if platform == "win32":
        return {"why": S("My background service is not answering. It may be stopped. Restarting the computer starts it "
                         "again. Or type this in an administrator PowerShell:", "(no answer)"),
                "command": "Start-ScheduledTask -TaskName ScriptKitty"}
    if platform == "darwin":
        return {"why": S("My background service is not answering. It may be stopped. To start it again, type this in "
                         "Terminal:", "(no answer)"),
                "command": "sudo launchctl kickstart -k system/com.scriptkitty.mac"}
    return {"why": S("My background service is not answering. It may be stopped. To start it, type:", "(no answer)"),
            "command": "sudo systemctl start scriptkitty"}


BUSY_WORDS = {"goback": "I'm busy putting things back; one moment.",
              "snapshot": "Taking a snapshot; one moment.",
              "prune": "Tidying up old snapshots; one moment.",
              "batch": "Catching up on a lot of changes; one moment.",
              "scan": "Catching up on a lot of changes; one moment."}


BUSY_MAX_AGE = 120.0     # a "one moment" line the service has not refreshed for this long is not shown (the heartbeat stamps `at` every few seconds)


def busy_of(status, now=None):
    """The `busy` field of a status answer ({"what", "since", "at"}, written by the Windows service's heartbeat while a long
    step runs) -> the step's name, or None. Anything that is not a known step name counts as the plain 'batch'. A line whose
    `at` (the last time the service said it) is more than BUSY_MAX_AGE before `now` is dropped: a step that is really
    running is said again every few seconds, so an old one is a leftover (real Windows runs 8 and 10: the header stayed on
    "Taking a snapshot; one moment." long after the snapshot was done)."""
    b = status.get("busy") if isinstance(status, dict) else None
    if not isinstance(b, dict):
        return None
    at = b.get("at")
    if now is not None and isinstance(at, (int, float)) and not isinstance(at, bool) and now - at > BUSY_MAX_AGE:
        return None
    what = b.get("what")
    return what if what in BUSY_WORDS else "batch"


def busy_sentence(what):
    """What the window says while the service is alive but in the middle of one long step (tone 'wait', nothing to type)."""
    return S(BUSY_WORDS.get(what) or BUSY_WORDS["batch"], "busy")


# The room shows a sentence in at most two rows of its own pixel letters (ui/web/room.js pick: 129 px wide on a phone held
# upright, 234 on one held flat). The full sentence is said where it fits; these are said where it does not. Every one is
# measured against the room's font by tests/words/check-room-fit.py, which fails on a sentence that would be cut.
BEHIND_AFTER = 20.0      # seconds the window's copy of the list may lag before it says so (n23); the service answers meanwhile
ROOM_SHORT = {"behind": "The list is a little behind; it catches up.",
              "no_reach_wait": "Can't reach my service; trying again.",
              "no_reach_alarm": "Service not answering. Old versions safe; new changes may not be kept.",
              "skipped_copy": "I'm at my copy limit on %s, so edits inside files can't be undone for now.",   # n28: copies, not disk
              "not_keeping": "Not keeping old versions yet. New changes may not be saved.",
              "no_snapshots": "This Mac won't take snapshots, so edits inside files can't be undone."}


def no_reach(down_for=None, tries=None, platform=None):
    """What the window says when the service did not answer. `down_for` is how many seconds the asks have failed in
    a row and `tries` how many asks (None: this is the first). One failed ask is a pause and says so; only a
    long, repeated silence is an alarm. -> {"tone", "sentence", "fix"}"""
    from cat import long_down
    if not long_down(down_for, tries):
        return {"tone": "wait",
                "sentence": S("Can't reach ScriptKitty's service right now; trying again.", "(no answer)"),
                "short": ROOM_SHORT["no_reach_wait"],
                "fix": None}
    return {"tone": "alarm",
            "sentence": S("ScriptKitty's service hasn't answered for a minute. Old versions kept before now are safe; "
                          "new changes may not be kept until it's back.", "(no answer)"),
            "short": ROOM_SHORT["no_reach_alarm"],
            "fix": restart_fix(platform)}


def headline(status, groups, held, now=None, reach=True, cut=False, quiet=False, down_for=None, tries=None, platform=None):
    """The one plain sentence at the top. `status` is the status answer (or None), `groups`
    the groups of `list` with all=true, `held` the held list. Returns {"sentence", "tone"}.
    tone: 'alarm' (not protecting), 'wait' (something is held), 'look' (major changes), 'calm'.
    When the service did not answer (reach false), `down_for` and `tries` say for how long (see no_reach)."""
    now = now or time.time()
    st = status if isinstance(status, dict) else {}
    # the service did not answer the window: that is not the same as nothing being kept
    if not reach:
        return no_reach(down_for, tries, platform)
    vb = st.get("view_behind")
    if isinstance(vb, (int, float)) and not isinstance(vb, bool) and vb >= BEHIND_AFTER:
        # the service answers, but the window's copy of the list could not be refreshed for a while (another program holds
        # the view file): a calm line, never "can't reach" (n23)
        return {"tone": "wait", "sentence": S("The window's copy of the list is a little behind; it catches up by itself.", "view_behind"),
                "short": ROOM_SHORT["behind"], "fix": None}
    if not st.get("watching"):
        # the engine sets `watching` once and never unsets it while it lives (the builder, from
        # skd/daemon.py, 2026-11-12): false means it is starting, with or without `scanning`.
        # Nothing to type: a restart would only start the wait again.
        if st.get("scanning"):
            why = S("I'm still taking my first look at your files. That finishes by itself.", "scanning")
        else:
            why = S("I'm still starting up. That finishes by itself.", "watching")
        return {"tone": "alarm",
                "sentence": S("I'm not keeping old versions yet. Changes made now may not be saved.", "watching", "scanning"),
                "short": ROOM_SHORT["not_keeping"],
                "fix": {"why": why, "command": None}}
    if busy_of(st, now):
        # alive, and in the middle of one long step (it says so itself, see skd/win.py Beat): a pause, not a stop
        return {"tone": "wait", "sentence": busy_sentence(busy_of(st, now)), "fix": None}
    waiting = [h for h in (held or []) if isinstance(h, dict) and not h.get("go")]
    if waiting:
        h = waiting[0]
        text = "%s is waiting to change %s" % (_prog(h),
                                               one_line(h.get("path") or "a file in a folder you cannot open"))
        if h.get("why"):
            text += ": " + one_line(h["why"]).rstrip(".")
        text += "."
        if len(waiting) > 1:
            text += " %s waiting too." % plural(len(waiting) - 1, "more is", "more are")
        return {"tone": "wait", "sentence": S(text, "held[0].by", "held[0].path", "held[0].why", "held")}
    # the first words agree with the cat's look: asleep is "all quiet", otherwise "watching"
    lead = "All quiet right now." if quiet else "I'm keeping old versions."
    all_gs = [g for g in sort_groups(groups) if not g.get("by_sk")]
    gs = [g for g in all_gs if not _moments().quiet_of(g)]
    if not gs and all_gs:
        return {"tone": "calm", "sentence": S(lead + " Only the system's own housekeeping has changed.", "watching", "groups")}
    if not gs:
        return {"tone": "calm", "sentence": S(lead + " I have not recorded a change yet.", "watching", "groups")}
    since = clock(min((g.get("t0") or g.get("t1") or now) for g in gs), now)
    majors = [g for g in gs if level(g)[0] == "major" and not g.get("undone") and g.get("id") is not None]
    big = len(majors)
    with_undo = sum(1 for g in majors if line(g, now)["undo"]["can"])     # "each one has an Undo" counts only real Undos
    n = len(gs)
    frm = ("watching", "groups[].t0", "groups[].counts", "groups[].destructive", "groups[].undone")
    if big:
        # short enough to take in at a glance: how many big ones, since when, and that Undo is there
        if with_undo == big:
            text = "I've recorded %s since %s, and %s an Undo." % (
                plural(big, "big change"), since, "it has" if big == 1 else "each one has")
        elif with_undo == 0:
            text = "I've recorded %s since %s." % (plural(big, "big change"), since)
        else:
            text = "I've recorded %s since %s, and %s of them %s an Undo." % (
                plural(big, "big change"), since, num(with_undo), "has" if with_undo == 1 else "have")
        return {"tone": "look", "sentence": S(text, *frm)}
    if cut:
        text = "%s The last %s I recorded go back to %s." % (lead, plural(n, "small change"), since)
    else:
        text = "%s I've recorded %s since %s." % (lead, plural(n, "small change"), since)
    return {"tone": "calm", "sentence": S(text, *frm)}


def lost_notice(groups):
    """One line for things no copy could be kept of, across the lines shown."""
    lost = sum(to_int(g.get("lost")) for g in (groups or [])
               if isinstance(g, dict) and not g.get("undone") and not _moments().quiet_of(g))
    if not lost:
        return None
    return {"tone": "alarm", **S("%s could not be saved, so I cannot bring %s back. The lines below say which." % (
        plural(lost, "thing"), "it" if lost == 1 else "them"), "groups[].lost")}


# `not_kept` kinds (engine key `kind`) that mean: a place a person may think is protected is not
PLAN_SHOWN = 200


def system_left_words(n, dry=False):
    """One counted line for Windows' own files in the person's profile that changed after the time and that a go-back
    from the window leaves as they are (`system_left`, skd/win.py Views.back_ask: only an administrator's sk back
    touches them). The go-back's reply says it after (dry False); its preview says it before, from the same count in the
    dry run (Windows run 24, README finding 189: the preview said "It would leave 5 files put back." and nothing of
    StartupProfileData-NonInteractive, which the reply then said it left)."""
    one = n == 1
    who = "one of Windows' own files" if one else "%s of Windows' own files" % num(n)
    if dry:
        return S("I would leave %s as %s: %s Windows' own housekeeping, not your work." % (
            who, "it is" if one else "they are", "it is" if one else "they are"), "system_left")
    return S("I left %s as %s: %s Windows' own housekeeping, not your work." % (
        who, "it was" if one else "they were", "it is" if one else "they are"), "system_left")


def back_plan(r, t, now=None, only=None):
    """What a go-back to time `t` will do, said before the person presses (row 13, 22 Nov).  `r` is the engine's
    dry run (`back` with `dry`: the same go-back, nothing written): `plan` (per place, what it holds afterwards:
    file + sha256, folder, nothing, moved back), `not_restored`, `left`, `unplanned` (what the dry run did not walk).
    It promises only what the dry run measured: the places, and what is not put back and why.  It says what could
    still change it: anything changed between now and the press.  Returns {"sentences", "count", "at", "plan", "dry"}."""
    now = now or time.time()
    at = clock(t, now)
    plan = [x for x in (r.get("plan") or []) if isinstance(x, dict) and isinstance(x.get("path"), str)]
    nr = [x for x in (r.get("not_restored") or []) if isinstance(x, dict)]
    left = [x for x in (r.get("left") or []) if isinstance(x, dict) and x.get("say")]
    un = [x for x in (r.get("unplanned") or []) if isinstance(x, dict) and x.get("why")]
    kinds = {}
    for x in plan:
        k = "same" if x.get("same") else x.get("after")       # ends as it is now: not a move, not a taking away
        if x.get("holds") and x.get("after") == "file":
            # the file there already holds the bytes it is put back with (the Linux engine's `holds`): as it is now, or
            # its settings put back; the go-back's reply counts it apart too (`held`; round 8)
            k = "settings" if x.get("settings") else "same"
        if x.get("same") and x.get("settings"):
            # the same bytes, but its owner, permissions or time are put back (a checker on 52b1765)
            k = "folder settings" if x.get("after") == "folder" else "settings"
        if x.get("moved") or x.get("with"):
            continue        # the place a thing moved back leaves, or a thing riding in a moved folder: one move
        kinds[k] = kinds.get(k, 0) + 1
    n_sys = to_int(r.get("system_left"))
    if not plan and not nr:
        out = [S("I tried a go-back to %s just now, changing nothing: it would put nothing back." % at, "dry", "plan")]
        if n_sys > 0:
            out.append(system_left_words(n_sys, dry=True))
        out += [S(str(x["say"]), "left[].say") for x in left]
        out += [S("Not tried in this look: %s." % str(x["why"]), "unplanned[].why") for x in un]
        return {"count": 0, "at": at, "sentences": out, "plan": [], "dry": True}
    bits = []
    if kinds.get("file") or kinds.get("link") or kinds.get("node"):
        bits.append(plural(kinds.get("file", 0) + kinds.get("link", 0) + kinds.get("node", 0), "file") + " put back")
    if kinds.get("nothing"):
        bits.append(plural(kinds["nothing"], "thing") + " made after that time taken away and kept")
    if kinds.get("folder"):
        bits.append(plural(kinds["folder"], "folder") + " made again")
    if kinds.get("moved back"):
        bits.append(plural(kinds["moved back"], "thing") + " moved back")
    if kinds.get("settings"):
        bits.append(plural(kinds["settings"], "file") + " whose bytes stay and whose settings are put back")
    if kinds.get("folder settings"):
        bits.append(plural(kinds["folder settings"], "folder") + " whose settings are put back")
    if kinds.get("same"):
        bits.append(plural(kinds["same"], "place") + (" as it is now" if kinds["same"] == 1 else " as they are now"))
    text = "I tried a go-back to %s just now, changing nothing. It would leave %s" % (
        at, join_words(bits) if bits else "nothing changed")
    out = [S(text + ".", "dry", "plan[].after")]
    if nr:
        names = [one_line(os.path.basename(str(x.get("path") or "").rstrip("/\\")) or str(x.get("path")), 60) for x in nr]
        shown = ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")
        # an entry with a `count` stands for that many files under one folder (skd/win.py Cli._name_losses)
        n_nr = sum(to_int(x.get("count")) or 1 for x in nr)
        out.append({"tone": "alarm", **S("It could not put back %s: %s. The reasons are in the list after the go-back." % (
            plural(n_nr, "thing"), shown), "not_restored[].path")})
    if only:
        out.append(S("Only %s is gone back in." % one_line(only), "only"))
    if n_sys > 0:
        out.append(system_left_words(n_sys, dry=True))
    out += [S(str(x["say"]), "left[].say") for x in left]
    out += [S("Not tried in this look: %s." % str(x["why"]), "unplanned[].why") for x in un]
    out.append(S("That is what the go-back does if nothing changes before you press Go back.", "dry"))
    out.append(S("You can take the go-back back afterwards: a bookmark of how things are now is "
                 "taken first.", "mark (taken first by the window)"))
    rows = [{k: x[k] for k in ("path", "after", "sha256", "from", "same", "holds", "moved", "with", "folder", "settings",
                               "settings_stay") if k in x}
            for x in plan[:PLAN_SHOWN]]
    return {"count": len(plan) + len(nr), "at": at, "sentences": out, "plan": rows, "more": max(0, len(plan) - PLAN_SHOWN),
            "not_put_back": [{"path": str(x.get("path")), "why": str(x.get("why") or "")} for x in nr[:PLAN_SHOWN]], "dry": True}


def back_preview(groups, t, now=None, only=None, full=True, leave_system=False):
    """What a go-back to time `t` would have to deal with, said before the person presses, when the engine cannot
    try the go-back first (a service from before row 13's dry run; back_plan is the preview otherwise).
    It counts what the diary recorded after `t` (the groups of `list` with since=t). It is a
    count of what was recorded, not a promise of what the go-back will do, and it says so.
    `full` False means the list was cut at its limit, so the counts are "at least".
    `leave_system`: a person's go-back on Windows leaves the system's own files alone (an administrator's `sk back`
    is the only thing that touches them), so they are neither counted nor offered. Returns {"sentences": [...], "count": n}."""
    now = now or time.time()
    every = [g for g in sort_groups(groups) if not g.get("by_sk") and not g.get("undone")
             and (g.get("t1") or g.get("t0") or 0) >= t]
    # the system's own housekeeping (moments.QUIET) is counted apart: a person asked to go back to a time,
    # not to a thousand cache files, but it is put back too, so the sentence says so
    quiet = [g for g in every if _moments().quiet_of(g)]
    gs = [g for g in every if not _moments().quiet_of(g)]
    at = clock(t, now)
    if leave_system:
        quiet = []                  # not put back from the window, so not said as if they were (hard rule, see skd/win.py)
        if not gs and every:
            return {"count": 0, "at": at, "sentences": [S(
                "Since %s I recorded only the system's own housekeeping, and I leave that alone, so there is nothing "
                "of yours to put back." % at, "groups[].paths")]}
    if not gs and quiet:
        qs = _moments().quiet_summary(quiet)
        return {"count": len(quiet), "at": at, "quiet": len(quiet), "sentences": [
            S("Since %s I recorded only the system's own housekeeping (%s)." % (at, plural(qs["files"], "file")), "groups[].paths"),
            S("You can take the go-back back afterwards: a bookmark of how things are now is "
              "taken first.", "mark (taken first by the window)")]}
    if not gs:
        return {"count": 0, "at": at, "sentences": [S(
            "I recorded no change since %s, so there is nothing to put back." % at,
            "groups")]}
    tot = {k: sum(to_int(counts_of(g).get(k)) for g in gs) for k in KNOWN_OPS}
    bits = []
    if tot["delete"]:
        bits.append(plural(tot["delete"], "file") + " removed")
    if tot["rmdir"]:
        bits.append(plural(tot["rmdir"], "folder") + " removed")
    if tot["change"]:
        bits.append(plural(tot["change"], "file") + " changed")
    if tot["create"] or tot["mkdir"]:
        made = [plural(tot[k], w) for k, w in (("create", "file"), ("mkdir", "folder")) if tot[k]]
        bits.append(" and ".join(made) + " made")
    if tot["rename"]:
        bits.append(plural(tot["rename"], "file") + " renamed or moved")
    text = "Since %s I recorded %s%s" % (at, "" if full else "at least ", plural(len(gs), "change"))
    if bits:
        text += ": " + join_words(bits)
    text += "."
    out = [S(text, "groups[].counts", "groups[].t1")]
    if only:
        out.append(S("That count is for everywhere. This go-back only touches %s." % one_line(only), "only"))
    if quiet:
        out.append(S("It also puts back %s of the system's own files." % num(_moments().quiet_summary(quiet)["files"]), "groups[].paths"))
    ao = sum(to_int(g.get("admin_only")) for g in gs)
    if ao:
        out.append(S("%s of those old copies %s kept before ScriptKitty marked copies with their owner, so only an "
                     "administrator can put %s back: sudo sk undo and the number of the change." % (
                         num(ao), "was" if ao == 1 else "were", "it" if ao == 1 else "them"),
                     "groups[].admin_only"))
    out.append(S("That is a count of what I recorded, not a promise: this ScriptKitty service cannot try the go-back "
                 "first.", "dry (missing)"))
    out.append(S("Going back puts removed and changed files back. Files made after %s are %s." % (
        at, "left as they are" if leave_system else "taken away and kept"), "t"))
    out.append(S("You can take the go-back back afterwards: a bookmark of how things are now is "
                 "taken first.", "mark (taken first by the window)"))
    return {"count": len(gs), "at": at, "sentences": out}


UNWATCHED_KINDS = ("disk", "volume", "asked")


def _vol_label(vol):
    return one_line(str(vol or "?")).rstrip("\\/") or "?"


def cleared_notices(status, now=None):
    """Windows removed some of ScriptKitty's own old shadow copies by itself (to stay under the disk's shadow-storage
    cap): the person is told, with the real time of the oldest copy that is left. status.cleared = [{vol, n, t, oldest}]
    (skd/win.py Views._cleared_status; oldest None: no copy is left). Said once per volume, in the notebook; the room
    carries `short` as its standing line. `others` (finding 7): that many copies that are not ours (restore points) are
    gone too; said with ours, or alone with `short` None (nothing of ours lost, no room line). Windows is named only for
    `n_win` of ours and `others_win` of theirs, the ones its own log says it removed (n28, real run 18 finding 144). -> [{"tone", "text", "from", "short", "vol"}]. Nothing in `cleared`, nothing said."""
    now = now or time.time()
    st = status if isinstance(status, dict) else {}
    out = []
    for x in st.get("cleared") or []:
        if not isinstance(x, dict) or not x.get("vol"):
            continue
        v = _vol_label(x["vol"])
        if isinstance(x.get("skipped"), (int, float)):
            # ScriptKitty already keeps its limit of copies of this drive (its own COUNT, skd/win.py CAP; not disk space), and
            # deleting its oldest would make Windows delete an older copy that is not ours (a restore point or another
            # program's), so no new copy is made. Real run 16 (finding 137): "C: is full" read as a full disk with 42 GB free.
            have = x.get("ours") if isinstance(x.get("ours"), int) and x.get("ours") > 0 else None
            first = ("I have %s of %s, as many as I keep." % (plural(have, "saved copy", "saved copies"), v) if have
                     else "I have as many saved copies of %s as I keep." % v)
            out.append({"tone": "note", **S(first + " A new one would mean deleting my oldest, and Windows would then also "
                                            "delete an older copy that isn't mine (a restore point or another program's), "
                                            "so I'm not making one. Until that older copy goes, or Windows clears some of "
                                            "mine, edits made inside files on %s can't be put back. Deleted and replaced "
                                            "files still can." % v, "cleared"),
                        "short": ROOM_SHORT["skipped_copy"] % v, "vol": x["vol"], "kind": "skipped"})
            continue
        # n28 (real run 18, finding 144): Windows is named only for the copies its own log says it removed to make room
        # (`n_win`, `others_win`, skd/win.py windows_took); a copy a person or a program deleted leaves no such record, so
        # for the rest nobody is named. A record from before n28 has no *_win: it names nobody either.
        count = lambda k: x.get(k) if isinstance(x.get(k), int) and x.get(k) > 0 else 0      # noqa: E731
        n, others = count("n"), count("others")
        n_win, o_win = min(count("n_win"), n), min(count("others_win"), others)
        o_gone = others - o_win
        # whose a copy that is not ScriptKitty's was is not known either (a restore point, or another program's copy: run 19
        # cleared one a program made, and "its own restore copies" called it Windows'), so it is never said
        theirs = ("a restore copy on %s that isn't mine" % v if o_win == 1
                  else "%d restore copies on %s that aren't mine" % (o_win, v))
        kind = "a restore point, or another program's copy" if others == 1 else "restore points, or another program's copies"
        lost = ("a restore copy that isn't mine is gone" if o_gone == 1
                else "%d restore copies that aren't mine are gone" % o_gone)
        if not n and others:
            # only copies that are not ScriptKitty's went (a restore point, another program's): nothing of ours is lost, so
            # no "can't be put back" and no standing line in the room; said because ours share that space (finding 7)
            if not o_gone:
                text = "Windows cleared %s to make room (%s)." % (theirs, kind)
            elif not o_win:
                text = "On %s, %s (%s)." % (v, lost, kind)
            else:
                text = ("Windows cleared %s to make room, and %s more that %s mine %s gone (%s)." % (
                    theirs, o_gone, "isn't" if o_gone == 1 else "aren't", "is" if o_gone == 1 else "are", kind))
            out.append({"tone": "note", **S(text + " My copies share that space with %s; none of mine %s." % (
                "it" if others == 1 else "them", "were cleared" if not o_gone else "are gone"), "cleared"),
                        "short": None, "vol": x["vol"]})
            continue
        edge = x.get("oldest") if isinstance(x.get("oldest"), (int, float)) else x.get("t")
        at = clock(edge, now)
        none_left = not isinstance(x.get("oldest"), (int, float))
        if n_win >= n:
            lead = ("Windows cleared my older copies on %s to make room, and I have no older copy left." % v if none_left
                    else "Windows cleared some of my older copies on %s to make room." % v)
        elif not n_win:
            lead = ("My older copies on %s are gone, I didn't remove them, and I have no older copy left." % v if none_left
                    else "Some of my older copies on %s are gone, and I didn't remove them." % v)
        else:
            lead = ("Windows cleared some of my older copies on %s to make room, and more of them are gone that I didn't "
                    "remove.%s" % (v, " I have no older copy left." if none_left else ""))
        also = " Windows also cleared %s to make room." % theirs if o_win else ""
        if o_gone:
            also += " Also, on %s, %s." % (v, lost)
        out.append({"tone": "note", **S("%s Some changes on %s from before %s can't be put back now.%s" % (lead, v, at, also),
                                        "cleared"),
                    "short": "Some %s changes before %s can't be put back now." % (v, at),
                    "vol": x["vol"]})
    return out


def notices(status, now=None, extra_source=False):
    """Short lines under the sentence for things in `status` a person should not miss."""
    now = now or time.time()
    st = status if isinstance(status, dict) else {}
    out = []
    db = st.get("databases") if isinstance(st.get("databases"), dict) else {}
    gap = db.get("gap") if isinstance(db.get("gap"), dict) else None
    if gap:
        out.append({"tone": "alarm", **S("Changes to databases are not being recorded since %s: %s." % (
            clock(gap.get("from"), now), one_line(gap.get("why")).rstrip(".")),
            "databases.gap.from", "databases.gap.why")})
    if db.get("putback_stuck"):
        out.append({"tone": "alarm", **S(one_line(db["putback_stuck"]), "databases.putback_stuck")})
    gaps = [g for g in (st.get("gaps") or []) if isinstance(g, (list, tuple)) and g]
    if gaps:
        g = gaps[-1]
        b = clock(g[1], now) if len(g) > 1 and g[1] else "now"
        text = "I was not keeping old versions from %s to %s." % (clock(g[0], now), b)
        if len(gaps) > 1:
            text += " And %s before that." % plural(len(gaps) - 1, "more time")
        out.append({"tone": "note", **S(text, "gaps")})
    # a change the platform made to its own files (moments.QUIET) is not worth an alarm; it is counted, not announced
    miss = [x for x in (st.get("unprotected") or []) if not (isinstance(x, dict) and _moments().quiet_os(x.get("path")))]
    if miss:
        x = miss[0] if isinstance(miss[0], dict) else {}
        text = "%s could not be protected, the latest at %s: %s (%s)." % (
            plural(len(miss), "change"), clock(x.get("t"), now), one_line(x.get("path")), one_line(x.get("why")).rstrip("."))
        out.append({"tone": "alarm", **S(text, "unprotected")})
    b = st.get("backlog") if isinstance(st.get("backlog"), dict) else {}
    if b.get("events_bytes") or b.get("settling") or b.get("opens_waiting"):
        out.append({"tone": "note", **S("Still catching up on recent changes.", "backlog")})
    ns = st.get("no_snapshots") if isinstance(st.get("no_snapshots"), dict) else None
    if ns:          # a Mac that refuses snapshots: said as long as it lasts (exam 21 Nov, finding 2)
        out.append({"tone": "alarm", **S(one_line(ns.get("say") or "") or
                                         "This Mac isn't letting me take snapshots, so edits made inside files can't be undone.",
                                         "no_snapshots.say")})
    from cat import moves_cat
    for i, x in enumerate(st.get("not_kept") or []):
        if moves_cat(x):
            out.append({"tone": "alarm", **S("%s is not protected: %s." % (
                one_line(x.get("path", "")), one_line(x.get("why", "")).rstrip(".")),
                f"not_kept[{i}].kind", f"not_kept[{i}].path", f"not_kept[{i}].why")})
    for c in cleared_notices(st, now):
        out.append({k: c[k] for k in ("tone", "text", "from")})
    if st.get("databases") is not None and not extra_source:
        # the engine's `list` holds no database changes; say so wherever a database is looked after
        out.append({"tone": "note", **S("This list shows files, services and containers. Changes inside "
                                        "a database are not listed here; a go-back to a time covers them.",
                                        "databases")})
    return out


# ---------------------------------------------------------------- held things


def _prog(h):
    return "The program " + one_line(h["by"], 60) if h.get("by") else "A program"


def held_words(held, now=None):
    now = now or time.time()
    out = []
    for i, h in enumerate(held or []):
        if not isinstance(h, dict):
            continue
        text = "%s is waiting to change %s" % (_prog(h), one_line(h.get("path") or "a file in a folder you cannot open"))
        frm = [f"held[{i}].by", f"held[{i}].path"]
        if h.get("size"):
            text += " (%s)" % hsize(h["size"])
            frm.append(f"held[{i}].size")
        if h.get("why"):
            text += ": " + one_line(h["why"]).rstrip(".")
            frm.append(f"held[{i}].why")
        text += "."
        item = {"id": h.get("id"), "t": h.get("t"), "when": S(when(h.get("t"), now), f"held[{i}].t"),
                "sentence": S(text, *frm), "released": bool(h.get("go"))}
        if h.get("go"):
            item["note"] = S("It was let through.", f"held[{i}].go")
        elif h.get("id") is not None:
            # letting it through means the change happens with no copy kept: that lowers
            # protection, so it goes through the system's password prompt, never a stored right
            item["action"] = {"label": "Let it through without a copy", "needs_password": True,
                              "warn": "The change then happens with no copy kept. It cannot be undone.",
                              "admin": {"do": "release", "id": h["id"]}}
        out.append(item)
    return out


def room_words(status):
    """For a disk that is nearly full: how much is held there, and for the biggest things held the
    step that lets each go for good (the engine's own command, and the same step for the window)."""
    st = status if isinstance(status, dict) else {}
    out = []
    for i, d in enumerate(st.get("low") or []):
        if not isinstance(d, dict):
            continue
        k = f"low[{i}]"
        text = "The disk at %s is nearly full: %s free of %s. I am holding %s of deleted and older things there so you can still undo." % (
            one_line(d.get("mnt", "?")), hsize(d.get("free_bytes")), hsize(d.get("size_bytes")), hsize(d.get("held_bytes")))
        item = {"mnt": d.get("mnt"), "sentence": S(text, k + ".mnt", k + ".free_bytes", k + ".size_bytes", k + ".held_bytes"),
                "lines": [], "biggest": []}
        if d.get("waiting"):
            item["lines"].append(S("%s waiting for room right now." % plural(d["waiting"], "change is", "changes are"), k + ".waiting"))
        if d.get("thinned"):
            item["lines"].append(S("To make room it let go of %s of files that were saved many times; their first and latest kept versions are still here." % plural(d["thinned"], "in-between version"), k + ".thinned"))
        for j, b in enumerate(d.get("biggest") or []):
            if not isinstance(b, dict):
                continue
            kb = f"{k}.biggest[{j}]"
            if b.get("path"):
                big = {"sentence": S("%s: %s held." % (one_line(b["path"]), hsize(b.get("bytes"))), kb + ".path", kb + ".bytes"),
                       "action": {"label": "Let it go for good", "needs_password": True,
                                  "warn": "After this it can no longer be brought back.",
                                  "admin": {"do": "free", "path": b["path"]}}}
                if b.get("free_cmd"):
                    big["typed"] = S("In a terminal: " + one_line(b["free_cmd"]), kb + ".free_cmd")
            else:
                big = {"sentence": S("%s held in a folder you cannot open." % hsize(b.get("bytes")), kb + ".bytes")}
            item["biggest"].append(big)
        out.append(item)
    return out


# ---------------------------------------------------------------- the reply of an undo or a go-back

# the kinds of Windows' own churn an engine may mark a `differs` line with (skd/win.py churn_kind, CHURN_WORDS)
CHURN_WORDS = {"appdata": "Windows' own files in AppData",
               "helper": "temporary and system helper files (*.tmp, ~$*, Thumbs.db, desktop.ini)"}

REPORT_KEYS = ("restored", "not_restored", "nothing", "steps", "removed", "renamed", "still_open")
# Every key of an undo reply this file knows how to say. Anything else that is set in a reply
# is shown as given under "also said", and the result is then never shown as complete:
# the window may say less than the engine only by saying so.
KNOWN_REPLY_KEYS = {"ok", "nothing", "restored", "removed", "renamed", "folders", "attrs", "attrs_folders", "bytes",
                    "not_restored", "still_open", "steps", "services", "containers", "tables", "tables_unchecked",
                    "databases", "say", "seconds", "mark", "denied", "left", "before", "cloud_partly", "cloud",
                    "cloud_removed", "system_left", "differs", "promise", "made_as", "held"}
# `attrs_folders` (round 12): how many of `attrs` are folders, so "Fixed settings on 5 files and 1 folder" counts
# them apart (real Linux run 7 on VM 119 said "6 files" for 5 files and folder F). `attrs` stays the total.
# `held` (round 8, 3ccc06a): the files a go-back found already holding the bytes it put back; the reply's first line says them
# ("...; 1 file already held those bytes"). Before this key was known here, the window said that head AND an "also said"
# line "held: 1" under the warning "Read the lines below: something was left alone or needs a second step." (real Windows
# run 27 on VM 118, sandbox/winrec/run-27/shots/10-goback-answer.png), over a go-back that lost nothing.
# `made_as` (Mac, row m6 af1afe5): for each file put back from its kept link, whether the new file is an APFS clone
# or a full copy (skd/mac.py _put_link). It is about disk room only. The files and their bytes are the same either way, and
# `sudo sk back` says it on each line, so the window does not say it. Before this key was known here, the window's go-back
# ended with "There is more I can't show here" and an "also said" made_as line (real Mac run 26, shot-room-goback.png, and
# tests/mac/check-mac-ui.py, which failed 2 there).
# `differs` (row 13): after a go-back that followed its preview, each place where it did not do what the
# preview said, or that changed after the preview, as the engine's own sentence (skd/*.py promise_differs). Absent
# when they agree: then nothing more is said.
# `system_left` (Windows, skd/win.py Views.back_ask): how many of Windows' own files in the person's profile changed after
# the time and were left as they are on purpose (only an administrator's sk back touches them). Said in plain words as a
# left-alone line; before run 7 it was not known here and showed as the raw "system_left: 9" (finding 73).
# `before`: the bookmark the engine takes just before an undo or a go-back touches anything;
# `sk back m<before>` takes that undo or go-back back. `mark` is how things are after. The key is in
# the reply only when something was changed; absent means there is nothing to take back. The builder's
# word, read by it in skd/daemon.py (2026-11-12 17:23); seen in the sandbox the same day
# (`"mark": 354, "before": 347`). Not yet in ENGINE-API.md at b0fd960.


def report(r, kind="undo", before_mark=None, now=None, request=None):
    """Words for the reply of `undo` or `back`. `outcome` is the only thing the window may
    colour by: 'all_back' is the one outcome that may look complete."""
    r = r if isinstance(r, dict) else {}
    out = {"kind": kind, "lines": [], "steps": [], "left_out": [], "left_alone": [], "still_open": [], "also_said": []}
    has_report = any(k in r for k in REPORT_KEYS)
    if not r.get("ok") and not has_report:
        out["outcome"] = "refused"
        out["needs_sudo"] = bool(r.get("denied"))
        out["head"] = S(one_line(r.get("say") or "That did not work.", 600), "say" if r.get("say") else "ok")
        return out
    if r.get("say"):
        out["say"] = S(one_line(r["say"], 600), "say")
    # "Run the same command with sudo" means nothing to a person who pressed a button. In its
    # place: how many need the password and, where the exact command is known, that command.
    n_sudo = sum(1 for x in (r.get("not_restored") or [])
                 if isinstance(x, dict) and "needs sudo" in str(x.get("why") or ""))
    if n_sudo and "sudo" in str(r.get("say") or ""):
        out.pop("say", None)
        one = n_sudo == 1
        cmd = sudo_command(kind, request)
        if cmd:
            why = "%s of these need%s your administrator password. To put %s back too, type this in a terminal:" % (
                num(n_sudo), "s" if one else "", "it" if one else "those")
        else:
            why = "%s of these need%s your administrator password, so I could not put %s back from this window." % (
                num(n_sudo), "s" if one else "", "it" if one else "them")
        out["sudo"] = {"why": S(why, "say", "not_restored"), "command": cmd}
    # the closing lines: what the go-back left alone (other people's changes, databases changed by
    # others, places that are never kept). The engine's finished sentence is shown as given.
    for i, x in enumerate(r.get("left") or []):
        if isinstance(x, dict) and x.get("say"):
            out["left_alone"].append({"kind": x.get("kind"), "count": x.get("count"),
                                      "names": [one_line(n_) for n_ in (x.get("names") or [])],
                                      "sentence": S(one_line(x["say"], 600), f"left[{i}].say")})
        elif x:
            out["left_alone"].append({"kind": None, "count": None, "names": [],
                                      "sentence": S("Left alone: " + one_line(json.dumps(x, sort_keys=True), 600), f"left[{i}]")})
    n_sys = to_int(r.get("system_left"))
    if n_sys > 0:
        out["left_alone"].append({"kind": "system", "count": n_sys, "names": [], "sentence": system_left_words(n_sys)})
    for key in sorted(r):
        if key not in KNOWN_REPLY_KEYS and r[key] not in (None, False, 0, "", [], {}):
            val = r[key] if isinstance(r[key], (str, int, float)) else json.dumps(r[key], sort_keys=True)
            out["also_said"].append(S(f"{key}: {one_line(val, 600)}", key))
    dif = [(i, x) for i, x in enumerate(r.get("differs") or []) if isinstance(x, dict) and x.get("say")]
    # Windows' own files (the engine marks them `churn`, skd/win.py Cli.promise_check) are counted in one line, as the
    # engine's `sk back` does, not said among the person's own places (Windows run 23 finding 178)
    mine = [(i, x) for i, x in dif if x.get("churn") not in CHURN_WORDS]
    own = {}
    for i, x in dif:
        if x.get("churn") in CHURN_WORDS:
            own[x["churn"]] = own.get(x["churn"], 0) + 1
    if dif:
        out["differs"] = []
        if mine:
            out["differs"] = [S("This is not just what the preview said, in %s:" % plural(len(mine), "place"), "differs")] + [
                S(one_line(x["say"], 600), f"differs[{i}].say") for i, x in mine[:50]]
            if len(mine) > 50:
                out["differs"].append(S("and %d more." % (len(mine) - 50), "differs"))
        for kind, c in sorted(own.items()):
            who = ("one of " if c == 1 else "%s of " % num(c)) + CHURN_WORDS[kind]
            text = "%s %s not just as the preview said; Windows and its programs change those by themselves." % (
                who, "was" if c == 1 else "were")
            out["differs"].append(S(("Also " + text) if mine else (text[0].upper() + text[1:]), "differs"))
        out["differs_mine"] = len(mine)
        out["lines"] += out["differs"]
    if r.get("mark"):
        out["bookmark"] = {"mark": r["mark"], "sentence": S(
            f"Bookmark m{r['mark']}: how things are now, after this.", "mark")}
    if not before_mark and isinstance(r.get("before"), int) and not isinstance(r.get("before"), bool) and r["before"] > 0:
        out["before"] = {"mark": r["before"], "sentence": S(
            f"Bookmark m{r['before']}: how things were just before this.", "before"),
            "request": {"cmd": "back", "mark": r["before"]}}
    if before_mark:
        out["before"] = {"mark": before_mark, "sentence": S(
            f"Bookmark m{before_mark}: how things were just before this go-back.", "mark (taken first by the window)"),
            "request": {"cmd": "back", "mark": before_mark}}
    if r.get("nothing"):
        out["outcome"] = "nothing"
        out["head"] = S("I have no recorded change since then, so I put nothing back.", "nothing")
        return _settle(out)
    nr = [x for x in (r.get("not_restored") or []) if isinstance(x, dict)]
    complete = bool(r.get("ok")) and not nr
    parts, frm = [], []
    if to_int(r.get("restored")):
        parts.append(plural(r["restored"], "file") + (" (%s)" % hsize(r["bytes"]) if r.get("bytes") else ""))
        frm += ["restored"] + (["bytes"] if r.get("bytes") else [])
    if r.get("folders"):
        parts.append(plural(r["folders"], "folder"))
        frm.append("folders")
    acts = []
    for key, fmt, thing in (("services", "started %s again", "service"), ("containers", "made %s again", "container"),
                            ("tables", "restored %s", "database table"), ("tables_unchecked", "put back %s without checking the rows (too big)",
                             ("more " if r.get("tables") else "") + "database table"),
                            ("databases", "put %s back whole; not checked row by row", "database"),
                            # a cloud delete whose thing came back but that took more than its read covered
                            # (skd/cloud.py undo); its "Not back" row is in not_restored, so this is never all_back
                            ("cloud_partly", "put back only part of %s", "cloud change")):
        if r.get(key):
            acts.append(fmt % plural(r[key], thing))
            frm.append(key)
    if to_int(r.get("cloud")):
        parts.append(plural(r["cloud"], "cloud change"))
        frm.append("cloud")
    if r.get("cloud_removed"):
        acts.append("took away %s the agent made" % plural(r["cloud_removed"], "thing"))
        frm.append("cloud_removed")
    if parts:
        tail = [x[9:] if x.startswith("put back ") else x for x in acts]       # "Put back 3 ... and only part of 1 ..."
        head = "Put back " + join_words(parts) + ((", and " if len(tail) > 1 else " and ") + join_words(tail) if tail else "")
    elif acts:
        head = cap(join_words(acts))
    else:
        head = "Put nothing back"
    if r.get("seconds") is not None:
        head += " in " + duration(r["seconds"])
        frm.append("seconds")
    if to_int(r.get("held")):
        # files that already held the bytes they are put back with: counted apart, as the preview said them (round 8)
        head += "; %s already held those bytes" % plural(r["held"], "file")
        frm.append("held")
    out["head"] = S(head + ".", *frm)
    if r.get("removed"):
        out["lines"].append(S("Cleared away %s that %s not there yet." % (
            plural(r["removed"], "file"), "was" if r["removed"] == 1 else "were"), "removed"))
    if r.get("renamed"):
        out["lines"].append(S("Moved %s back to where %s." % (
            plural(r["renamed"], "thing"), "it was" if r["renamed"] == 1 else "they were"), "renamed"))
    if r.get("attrs"):
        # files and folders counted apart (real Linux run 7, VM 119, 23 Nov: "6 files" for 5 files and a folder)
        out["lines"].append(S("Fixed settings on %s." % settings_things(r["attrs"], r.get("attrs_folders")),
                              *(("attrs", "attrs_folders") if to_int(r.get("attrs_folders")) else ("attrs",))))
    for i, step in enumerate(r.get("steps") or []):
        out["steps"].append(S(one_line(step, 1200), f"steps[{i}]"))
    for i, x in enumerate(nr):
        out["left_out"].append({"path": one_line(x.get("path", "")), "why": one_line(x.get("why", "")),
                                "sentence": S("%s: %s" % (one_line(x.get("path", "")), one_line(x.get("why", ""))),
                                              f"not_restored[{i}].path", f"not_restored[{i}].why")})
    if not complete and not nr:
        steps = [str(x) for x in (r.get("steps") or [])]
        if steps and all(x.startswith("NOT CHECKED") for x in steps):
            # ok false only because a look could not be done (gate R1-R4, 11-27: no copy of ours from before that time, a
            # folder that could not be read): nothing known was left out, but the window never says it is all back
            out["lines"].append(S("Everything I had a record of is back, but not every place could be checked: "
                                  "read the lines below.", "ok", "steps"))
        else:
            out["lines"].append(S("Not everything could be put back.", "ok"))
    for i, x in enumerate(r.get("still_open") or []):
        if isinstance(x, dict):
            out["still_open"].append(S("%s (program number %s) still has an old copy of %s open and may need a restart." % (
                one_line(x.get("comm", "?"), 60), x.get("pid", "?"), one_line(x.get("path", ""))),
                f"still_open[{i}].comm", f"still_open[{i}].pid", f"still_open[{i}].path"))
    out["outcome"] = "all_back" if complete else "partly"
    return _settle(out)


def sudo_command(kind, request):
    """The exact terminal command that repeats a go-back as root, from the request the window
    sent (the forms `sk back` takes are read from skd/cli.py parse_time: @SECONDS and mN).
    None for an undo by number: the engine marks a line undone even when part of it was left
    out, and refuses a second undo of the same number (read from skd/daemon.py at 4d9cf1c,
    not run), so there is no command known to work."""
    rq = request if isinstance(request, dict) else {}
    if kind != "back":
        return None
    if rq.get("mark") is not None:
        when = "m%d" % to_int(rq["mark"])
    elif isinstance(rq.get("t"), (int, float)):
        when = "@" + ("%.3f" % rq["t"]).rstrip("0").rstrip(".")
    else:
        return None
    cmd = "sudo sk back " + when
    if rq.get("only"):
        cmd += " --only " + shlex.quote(str(rq["only"]))
    return cmd


def _settle(out):
    """A result may look complete only when nothing was left out and nothing more was said."""
    if out.get("outcome") in ("all_back", "nothing") and (
            out.get("left_alone") or out.get("say") or out.get("sudo") or out.get("also_said") or out.get("left_out")
            or out.get("differs")):
        out["outcome"] = "back_with_notes"
    out["looks_complete"] = out.get("outcome") == "all_back"
    if out.get("outcome") == "partly":
        out["verdict"] = S("Not everything is back. What was left out is listed here.", "ok", "not_restored")
    elif out.get("outcome") == "back_with_notes":
        # Nothing lost: everything asked for is back, and the lines only say what was left alone on purpose (a new file,
        # Windows' own files, a cloud change with its own Undo). That is not a warning: no verdict, and `nothing_lost`
        # lets the window draw it calm (run 7 finding 73: an amber "Read the lines below" over a go-back that lost
        # nothing). Only an engine key this file cannot say (also_said) keeps the warning: then the window does not know.
        if out.get("differs_mine"):
            out["verdict"] = S("Read the lines below: this go-back did not do just what its preview said.", "differs")
        elif out.get("also_said") or out.get("left_out") or out.get("sudo"):
            out["verdict"] = S("Read the lines below: something was left alone or needs a second step.",
                               "say", "left")
        else:
            out["nothing_lost"] = True
    return out


# ---------------------------------------------------------------- `show`

OPS = {"delete": "removed", "rmdir": "removed folder", "change": "changed", "create": "added",
       "mkdir": "made folder", "rename": "moved", "attr": "changed settings"}


def show_words(r):
    r = r if isinstance(r, dict) else {}
    if not r.get("ok"):
        return {"ok": False, "sentence": S(one_line(r.get("say") or "That did not work.", 600), "say")}
    out = {"ok": True, "entries": []}
    entries = [e for e in (r.get("entries") or []) if isinstance(e, dict)]
    for i, e in enumerate(entries):
        op = e.get("op")
        if op == "adapter" and e.get("what"):
            out["entries"].append(S(cap(one_line(e["what"])), f"entries[{i}].what"))
            continue
        text = "%s %s" % (OPS.get(op, str(op or "changed")), one_line(e.get("path", "")))
        frm = [f"entries[{i}].op", f"entries[{i}].path"]
        if op == "rename" and e.get("to"):
            text += " to " + one_line(e["to"])
            frm.append(f"entries[{i}].to")
        if e.get("size"):
            text += " (%s)" % hsize(e["size"])
            frm.append(f"entries[{i}].size")
        if e.get("lost"):
            text += ", and it could not be saved"
            frm.append(f"entries[{i}].lost")
        out["entries"].append(S(cap(text), *frm))
    total = to_int((r.get("summary") or {}).get("n"))
    if total > len(entries):
        out["more"] = S("And %s more." % num(total - len(entries)), "summary.n", "entries")
    if not entries:
        out["none"] = S("No file list is available for this one.", "entries")
    return out


# ---------------------------------------------------------------- settings and room


def status_words(status, now=None):
    """What the settings part of the window shows, from `status`."""
    now = now or time.time()
    st = status if isinstance(status, dict) else {}
    out = {"lines": [], "disks": [], "not_kept": [], "protected": []}
    if st.get("since") and st.get("watching"):
        out["lines"].append(S("Keeping since %s." % clock(st["since"], now), "since"))
    if st.get("version"):
        out["lines"].append(S("Version %s." % one_line(st["version"], 40), "version"))
    if st.get("keep_hours"):
        out["keep"] = {"hours": st["keep_hours"], "sentence": S("Old copies are kept for %s." % span(st["keep_hours"]), "keep_hours")}
    k = st.get("kept") if isinstance(st.get("kept"), dict) else {}
    if k:
        out["lines"].append(S("Holding %s of old copies (%s)." % (hsize(k.get("bytes")), plural(k.get("things"), "thing")),
                              "kept.bytes", "kept.things"))
    if st.get("oldest"):
        out["lines"].append(S("You can go back as far as %s." % clock(st["oldest"], now), "oldest"))
        out["oldest"] = st["oldest"]
    elif "oldest" in st:
        out["lines"].append(S("Nothing to go back to yet.", "oldest"))
    if st.get("watching") and (st.get("files") or st.get("folders")):
        out["lines"].append(S("Keeping %s in %s." % (plural(st.get("files"), "file"), plural(st.get("folders"), "folder")),
                              "files", "folders"))
    # the short line under the kitty: what it watches and how far back it can go
    out["brief"] = [x for x in out["lines"] if x["from"] and x["from"][0] in ("files", "oldest")]
    out["brief"].sort(key=lambda x: x["from"][0] != "files")
    out["disks"] = disk_words(st.get("filesystems"), "filesystems")
    for i, x in enumerate(st.get("not_kept") or []):
        if isinstance(x, dict):
            out["not_kept"].append({"path": one_line(x.get("path", "")), "kind": x.get("kind"), "sentence": S(
                "%s is left out: %s." % (one_line(x.get("path", "")), one_line(x.get("why", "")).rstrip(".")),
                f"not_kept[{i}].path", f"not_kept[{i}].why")})
    hidden = to_int(st.get("not_kept_hidden"))
    if hidden:
        # places inside folders this person cannot list: counted, never named
        out["not_kept"].append({"path": None, "kind": "hidden", "sentence": S(
            "%s left out too, in folders you cannot open." % plural(hidden, "more place is", "more places are"),
            "not_kept_hidden")})
    for i, p in enumerate(st.get("protected") or []):
        out["protected"].append({"path": one_line(p), "sentence": S("%s is kept on purpose." % one_line(p), f"protected[{i}]")})
    return out


def disk_words(disks, key):
    out = []
    for i, d in enumerate(disks or []):
        if not isinstance(d, dict):
            continue
        free, size = d.get("free_bytes") or 0, d.get("size_bytes") or 0
        text = "%s (%s): %s free of %s, holding %s of old copies." % (
            one_line(d.get("mnt", "?")), one_line(d.get("type", "?"), 20), hsize(free), hsize(size), hsize(d.get("kept_bytes")))
        out.append({"mnt": d.get("mnt"), "full": round(1 - free / size, 4) if size else None,
                    "sentence": S(text, f"{key}[{i}].mnt", f"{key}[{i}].type", f"{key}[{i}].free_bytes",
                                  f"{key}[{i}].size_bytes", f"{key}[{i}].kept_bytes")})
    return out


def space_words(r, now=None):
    now = now or time.time()
    r = r if isinstance(r, dict) else {}
    if not r.get("ok"):
        return {"ok": False, "sentence": S(one_line(r.get("say") or "That did not work.", 600), "say")}
    out = {"ok": True, "disks": disk_words(r.get("filesystems"), "filesystems"), "biggest": [], "lines": []}
    for i, b in enumerate(r.get("biggest") or []):
        if isinstance(b, dict):
            out["biggest"].append({"path": b.get("path"), "sentence": S(
                "%s: %s kept, from %s." % (one_line(b.get("path", "")), hsize(b.get("bytes")), when(b.get("t"), now)),
                f"biggest[{i}].path", f"biggest[{i}].bytes", f"biggest[{i}].t")})
    if r.get("keep_hours"):
        out["lines"].append(S("Old copies are kept for %s." % span(r["keep_hours"]), "keep_hours"))
    if r.get("oldest"):
        out["lines"].append(S("The oldest one goes back to %s." % clock(r["oldest"], now), "oldest"))
    db = r.get("databases") if isinstance(r.get("databases"), dict) else {}
    held = db.get("held") if isinstance(db.get("held"), dict) else {}
    if held:
        total = sum(to_int(held.get(k)) for k in ("base_bytes", "log_bytes", "saved_bytes", "aside_bytes"))
        out["lines"].append(S("Databases: %s kept for going back (base copies %s, change log %s)." % (
            hsize(total), hsize(held.get("base_bytes")), hsize(held.get("log_bytes"))),
            "databases.held.base_bytes", "databases.held.log_bytes", "databases.held.saved_bytes", "databases.held.aside_bytes"))
        for i, s_ in enumerate(held.get("saved") or []):
            if isinstance(s_, dict):
                text = "Saved before a go-back: %s (%s)." % (one_line(s_.get("path")), hsize(s_.get("bytes")))
                frm = [f"databases.held.saved[{i}].path", f"databases.held.saved[{i}].bytes"]
                if s_.get("how"):
                    text += " To load it: " + one_line(s_["how"], 600)
                    frm.append(f"databases.held.saved[{i}].how")
                out["lines"].append(S(text, *frm))
    return out


# ---------------------------------------------------------------- the whole window


def window(status, list_reply, held_reply=None, now=None, reach=True, fold=True, cut=False, down_for=None, tries=None,
           platform=None):
    """Everything the page shows, as one JSON object."""
    from cat import look            # ui/cat.py; kept apart so the tray can use it alone
    now = now or time.time()
    st = status if isinstance(status, dict) and status.get("ok") else None
    lr = list_reply if isinstance(list_reply, dict) else {}
    groups = lr.get("groups") if lr.get("ok") else []
    held = None
    if isinstance(held_reply, dict) and held_reply.get("ok"):
        held = held_reply.get("held")
    if held is None and st:
        held = st.get("held")
    held = held or []
    reach = bool(reach and st is not None)
    out = {"schema": SCHEMA, "now": now, "reach": reach}
    out["cat"] = look(st, groups, held, now, reach, down_for=down_for, tries=tries)
    out.update(headline(st, groups, held, now, reach, cut, quiet=out["cat"]["look"] == "asleep",
                        down_for=down_for, tries=tries, platform=platform))
    # when the one sentence and the cat's own line say the same thing from the same fields,
    # the page shows it once (the tray still shows the cat's line)
    same = set(out["sentence"]["from"]) & set(out["cat"]["sentence"]["from"])
    out["cat"]["said_above"] = bool(same & {"(no answer)", "watching", "scanning", "held", "busy"}) or bool(out.get("fix"))
    out["notices"] = notices(st, now) if st else []
    ln = lost_notice(groups) if st else None
    if ln:
        out["notices"].insert(0, ln)
    out.setdefault("fix", None)
    if out["fix"]:
        # one cause at a time: the bubble and the line under it already say why; a gap that
        # runs to now is that same fact said again
        out["notices"] = [x for x in out["notices"] if not ("gaps" in x["from"] and x["text"].endswith(" to now."))]
    out["timeline"] = timeline(groups, now, fold)
    if isinstance(list_reply, dict) and not lr.get("ok") and lr.get("say") and reach and not out["fix"]:
        out["list_says"] = S(one_line(lr["say"], 600), "say")
    out["held"] = held_words(held, now)
    out["room"] = room_words(st)
    out["settings"] = status_words(st, now) if st else None
    if out["settings"] and not out["timeline"]:
        # no line to show: "You can go back as far as ..." beside an empty list would be two
        # things that cannot both be true
        out["settings"]["brief"] = [x for x in out["settings"]["brief"] if x["from"][0] != "oldest"]
    return out


# ---------------------------------------------------------------- as a command


def _load(path):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(description="The engine's answers in plain words, as JSON.")
    sub = p.add_subparsers(dest="what", required=True)
    w = sub.add_parser("window")
    w.add_argument("--status")
    w.add_argument("--list", dest="lst")
    w.add_argument("--held")
    w.add_argument("--down", action="store_true", help="as if the service could not be reached")
    w.add_argument("--down-for", type=float, help="with --down: seconds the service has not answered")
    w.add_argument("--no-fold", action="store_true")
    ln = sub.add_parser("line")
    ln.add_argument("--group", required=True)
    rp = sub.add_parser("report")
    rp.add_argument("--reply", required=True)
    rp.add_argument("--kind", default="undo", choices=("undo", "back"))
    rp.add_argument("--before-mark", type=int)
    sh = sub.add_parser("show")
    sh.add_argument("--reply", required=True)
    sp = sub.add_parser("space")
    sp.add_argument("--reply", required=True)
    for s in (w, ln, rp, sh, sp):
        s.add_argument("--now", type=float)
    a = p.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if a.what == "window":
        out = window(_load(a.status) if a.status else None, _load(a.lst) if a.lst else None,
                     _load(a.held) if a.held else None, a.now, reach=not a.down, fold=not a.no_fold, down_for=a.down_for)
    elif a.what == "line":
        out = line(_load(a.group), a.now)
    elif a.what == "report":
        out = report(_load(a.reply), a.kind, a.before_mark, a.now)
    elif a.what == "show":
        out = show_words(_load(a.reply))
    else:
        out = space_words(_load(a.reply), a.now)
    json.dump(out, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
