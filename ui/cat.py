#!/usr/bin/env python3
"""ui/cat.py: which of its four looks the cat has, decided by script from the engine's answers.

    asleep          protecting, and nothing has changed lately
    watching        protecting, and changes are happening now
    holding         one action is waiting for the person
    not_protecting  the service cannot be reached or is not watching, or part of the machine
                    is not being protected right now

A cat that looks asleep while nothing is protected would be a lie, so "not protecting" wins over
every other look. Nothing here draws anything: the looks themselves come from design/.
"""

import time

LOOKS = ("asleep", "watching", "holding", "not_protecting")
WATCHING_SECONDS = 60          # a change this recent counts as "happening now"

# `not_kept` kinds (engine key `kind`) that mean a place a person may think is protected is not:
# a disk that cannot be watched, a volume inside a watched disk, a place they asked to keep.
UNWATCHED_KINDS = ("disk", "volume", "asked")

TITLES = {"asleep": "Asleep", "watching": "Keeping", "holding": "Holding something",
          "not_protecting": "Not protecting"}


def _s(text, *frm):
    return {"text": text, "from": list(frm)}


# The machine's own start-up partitions (/boot, /boot/efi, /efi and what is under them) are left
# out on every machine. They are named under "what is not kept" and never move the cat, unless
# the person asked to keep one (the engine then says kind "asked").
BOOT_PLACES = ("/boot", "/efi")


def moves_cat(x):
    """Does this `not_kept` entry mean a place the person may count on is not protected?"""
    if not isinstance(x, dict) or x.get("kind") not in UNWATCHED_KINDS:
        return False
    path = str(x.get("path") or "")
    if x.get("kind") == "disk" and any(path == b or path.startswith(b + "/") for b in BOOT_PLACES):
        return False
    return True


def _span(seconds):
    s = int(seconds)
    if s == 60:
        return "minute"
    if s % 60 == 0:
        return "%d minutes" % (s // 60)
    return "%d seconds" % s


# The window calls the service down when it has not rewritten its view for 30 s, and it does that in the same loop
# that takes a shadow copy or answers a go-back (skd/win.py serve), so a stall of tens of seconds is ordinary and the
# service keeps working. Only a silence this long, over this many asks in a row, is said as an alarm.
DOWN_ESCALATE = 60.0
DOWN_TRIES = 3


def long_down(down_for, tries=None):
    """True when the service has not answered for long enough to say so as an alarm. down_for None: the first ask."""
    return down_for is not None and down_for >= DOWN_ESCALATE and (tries is None or tries >= DOWN_TRIES)


_DOWN = {"since": None, "tries": 0}


def down_clock(reach, now=None):
    """For a program that asks again and again (the tray): -> (down_for, tries) over the asks that got no answer in a
    row, (None, 0) while the service answers. The first answer after a silence clears it."""
    now = time.time() if now is None else now
    if reach:
        _DOWN["since"], _DOWN["tries"] = None, 0
        return None, 0
    if _DOWN["since"] is None:
        _DOWN["since"], _DOWN["tries"] = now, 0
    _DOWN["tries"] += 1
    return now - _DOWN["since"], _DOWN["tries"]


def look(status, groups, held, now=None, reach=True, watching_seconds=WATCHING_SECONDS, down_for=None, tries=None):
    """Returns {"look", "title", "sentence"}. `status` is the status answer or None."""
    now = now or time.time()
    st = status if isinstance(status, dict) else {}

    def made(name, sentence):
        return {"look": name, "title": TITLES[name], "sentence": sentence}

    if not reach or not st:
        # one failed ask is a pause, not a verdict (words.no_reach); the sentence follows the same rule
        if not long_down(down_for, tries):
            return made("not_protecting", _s("Can't reach my background service right now; trying again.", "(no answer)"))
        return made("not_protecting", _s("My background service hasn't answered for a minute. Old versions kept before "
                                         "now are safe; new changes may not be kept until it's back.", "(no answer)"))
    if not st.get("watching"):
        if st.get("scanning"):
            return made("not_protecting", _s("I'm still getting to know your files. Not protecting yet.", "watching", "scanning"))
        return made("not_protecting", _s("I'm still starting up. Not protecting yet.", "watching"))
    import words
    if words.busy_of(st, now):
        # alive, in the middle of one long step: the same sentence the window's headline says (ui/words.py busy_sentence)
        return made("watching", words.busy_sentence(words.busy_of(st, now)))
    db = st.get("databases") if isinstance(st.get("databases"), dict) else {}
    if db.get("gap"):
        return made("not_protecting", _s("Files are protected. Changes to databases are not being recorded right now.",
                                         "databases.gap"))
    for i, x in enumerate(st.get("not_kept") or []):
        if moves_cat(x):
            return made("not_protecting", _s("%s is not protected." % " ".join(str(x.get("path", "A place")).split()),
                                             "not_kept[%d].kind" % i, "not_kept[%d].path" % i))
    waiting = [h for h in (held or []) if isinstance(h, dict) and not h.get("go")]
    if waiting:
        n = len(waiting)
        return made("holding", _s("1 change is waiting for you." if n == 1 else "%d changes are waiting for you." % n, "held"))
    b = st.get("backlog") if isinstance(st.get("backlog"), dict) else {}
    newest = max([float(g.get("t1") or g.get("t0") or 0) for g in (groups or []) if isinstance(g, dict)] or [0])
    if b.get("events_bytes") or b.get("settling") or b.get("opens_waiting"):
        return made("watching", _s("Changes are happening right now.", "backlog"))
    if newest and now - newest <= watching_seconds:
        return made("watching", _s("Changes are happening right now.", "groups[].t1"))
    return made("asleep", _s("All quiet. Nothing has changed in the last %s." % _span(watching_seconds), "watching", "groups[].t1"))
