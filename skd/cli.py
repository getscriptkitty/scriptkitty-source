#!/usr/bin/env python3
"""sk - the ScriptKitty command line.

Talks to the ScriptKitty background service over a unix socket
(default /run/scriptkitty.sock, override with the SK_SOCK environment variable).
Python 3.11+, standard library only.

Exit codes: 0 fine, 1 not fine (not watching / could not put everything back),
2 the request was refused or not understood, 3 `sk wait` timed out,
4 the service cannot be reached, 5 the service said "denied".
Set SK_DEBUG=1 to see a full error trace. Set NO_COLOR to turn colour off.
"""
import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time

CAT = "=^..^="
NOT_RUNNING = "ScriptKitty is not running. Start it with: sudo systemctl start scriptkitty"
HINT = "Undo one: sk undo NUMBER    Go back in time: sk back 10m"


# ---------------------------------------------------------------- output helpers

# The room's palette (ui/room/draw.py), so the command line wears the same colours as the window.
PALETTE = {"pink": (255, 79, 216), "rose": (255, 155, 232), "milk": (255, 230, 250), "violet": (178, 107, 255),
           "lilac": (217, 184, 255), "iris": (106, 74, 156), "amber": (255, 180, 94), "teal": (63, 214, 200),
           "alarm": (255, 95, 135)}
# What the old names mean in that palette (the basic 16-colour codes are the fallback below).
MEANS = {"green": "teal", "red": "alarm", "yellow": "amber", "cyan": "lilac"}


def vt_enabled(stream):
    """True when this console understands colour codes. Always true off Windows; on Windows only if VT
    processing is on (or can be switched on), else plain text."""
    if os.name != "nt":
        return True
    if os.environ.get("WT_SESSION") or os.environ.get("ANSICON") or os.environ.get("TERM_PROGRAM"):
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11 if stream is sys.stdout else -12)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        if mode.value & 0x4:
            return True
        return bool(k.SetConsoleMode(h, mode.value | 0x4))
    except Exception:
        return False


def cube(rgb):
    """The nearest xterm-256 colour for an (r, g, b)."""
    lv = (0, 95, 135, 175, 215, 255)
    idx = [min(range(6), key=lambda i: abs(lv[i] - c)) for c in rgb]
    return 16 + 36 * idx[0] + 6 * idx[1] + idx[2]


class Style:
    """Adds colour only when the stream is a terminal that can show it, and NO_COLOR is not set.
    Truecolour or 256 colours when the terminal says so, else the basic 16."""

    CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33",
             "cyan": "36"}

    def __init__(self, stream):
        try:
            tty = stream.isatty()
        except Exception:
            tty = False
        self.tty = bool(tty) and os.environ.get("TERM") != "dumb" and vt_enabled(stream)
        self.on = self.tty and "NO_COLOR" not in os.environ
        term = os.environ.get("TERM", "")
        ct = os.environ.get("COLORTERM", "").lower()
        self.depth = 24 if ct in ("truecolor", "24bit") else 8 if "256color" in term else 4
        try:
            self.utf = "utf" in (stream.encoding or "").lower()
        except Exception:
            self.utf = False

    def code(self, n):
        if n in PALETTE or n in MEANS:
            rgb = PALETTE[MEANS.get(n, n)]
            if self.depth == 24:
                return "38;2;%d;%d;%d" % rgb
            if self.depth == 8:
                return "38;5;%d" % cube(rgb)
            return {"green": "32", "red": "31", "yellow": "33", "cyan": "36", "pink": "35", "rose": "95",
                    "milk": "97", "violet": "35", "lilac": "96", "iris": "34", "amber": "33", "teal": "36",
                    "alarm": "31"}[n]
        return self.CODES[n]

    def __call__(self, text, *names):
        names = [n for n in names if n]
        if not self.on or not names or not text:
            return text
        seq = ";".join(self.code(n) for n in names)
        return f"\033[{seq}m{text}\033[0m"


OUT = Style(sys.stdout)
ERR = Style(sys.stderr)


# ---------------------------------------------------------------- the cat

# Her moods are the tray's (ui/cat.py): asleep, watching, holding, not_protecting; the go-back result adds
# pleased and worried. (eyes, colour of the eyes, what is beside her)
MOODS = {"asleep": ("-.-", "lilac", "zzz"), "watching": ("o.o", "teal", ""), "holding": ("o.o", "amber", "?"),
         "not_protecting": ("O.O", "alarm", "!"), "pleased": ("^.^", "pink", "{heart}"),
         "worried": (";.;", "amber", "...")}


def art_on(st=None):
    """Cat art is for a person at a terminal: a tty that is not TERM=dumb. NO_COLOR keeps the art, drops the colour."""
    st = st or OUT
    return st.tty


def cat_art(st, mood):
    """Three lines of cat, 7 columns wide plus a one-word note on the last line (colours only when st.on)."""
    eyes, ec, note = MOODS[mood]
    note = note.replace("{heart}", "\u2665" if st.utf else "<3")
    nc = "pink" if mood in ("pleased", "asleep") else ec
    return [" " + st("/\\_/\\", "milk"),
            st("(", "milk") + " " + st(eyes, ec, "bold") + " " + st(")", "milk"),
            " " + st(">", "milk") + " " + st("^", "rose") + " " + st("<", "milk") + " " + st(note, nc)]


def cat_mood(r, st_held=None):
    """The tray's look for a status answer (ui/cat.py look(): "not protecting" wins over every other)."""
    if not r.get("watching"):
        return "not_protecting"
    db = r.get("databases") if isinstance(r.get("databases"), dict) else {}
    if db.get("gap"):
        return "not_protecting"
    for x in r.get("not_kept") or []:
        if isinstance(x, dict) and x.get("kind") in ("disk", "volume", "asked"):
            path = str(x.get("path") or "")
            if x.get("kind") == "disk" and any(path == b or path.startswith(b + "/") for b in ("/boot", "/efi")):
                continue
            return "not_protecting"
    if any(isinstance(h, dict) and not h.get("go") for h in (r.get("held") or [])):
        return "holding"
    b = r.get("backlog") if isinstance(r.get("backlog"), dict) else {}
    if b.get("events_bytes") or b.get("settling") or b.get("opens_waiting"):
        return "watching"
    return "watching" if st_held else "asleep"


def headline(st, text, mood):
    """The first line of `sk`: the cat beside the sentence. Without a terminal it is the one-line cat, as before."""
    if not art_on(st):
        say(st(CAT, "bold") + "  " + text)
        return
    c = cat_art(st, mood)
    say(c[0])
    say(c[1] + " " + text)
    say(c[2])


def show_mood(st, mood):
    if art_on(st):
        for line in cat_art(st, mood):
            say(line.rstrip())


def say(text=""):
    print(text)


def warn(text=""):
    try:
        sys.stdout.flush()
    except Exception:
        pass
    print(text, file=sys.stderr)


def term_width():
    if sys.stdout.isatty():
        return max(60, shutil.get_terminal_size((100, 24)).columns)
    return 120


def num(n):
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "0"


def plural(n, one, many=None):
    n = int(n or 0)
    return f"{num(n)} {one if n == 1 else (many or one + 's')}"


def settings_things(total, folders):
    """'5 files and 1 folder' for an undo's `attrs` (every thing whose settings were put back) and `attrs_folders`
    (how many of those are folders). An engine that does not send attrs_folders is counted as files, as before."""
    try:
        d = max(0, min(int(total or 0), int(folders or 0)))
    except (TypeError, ValueError):
        d = 0
    f = int(total or 0) - d
    bits = ([plural(f, "file")] if f else []) + ([plural(d, "folder")] if d else [])
    return " and ".join(bits) or plural(0, "file")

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


def secs_span(a, b):
    """Two moments as clock times, with seconds where the minutes alone would read the same."""
    ca, cb = clock(a), clock(b)
    if ca == cb:
        try:
            ca, cb = (dt.datetime.fromtimestamp(float(x)).strftime("%H:%M:%S") for x in (a, b))
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return ca, cb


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


def when_long(t):
    """'14:02 (3 h ago)' style, for the status screen."""
    try:
        age = time.time() - float(t)
    except (TypeError, ValueError):
        return "?"
    if age < 3600:
        return when(t)
    if age < 86400:
        return f"{clock(t)} ({int(age // 3600)} h ago)"
    return f"{clock(t)} ({int(age // 86400)} d ago)"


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


def db_keep_line(r, pad=""):
    """The keep time is also a promise that a thing is gone, and database changes are let go later than files:
    by whole stretches of the change log, from one base copy to the next (at most one base copy an hour).  Said
    wherever the keep time is said, when a database is kept."""
    try:
        k, dk = float(r.get("keep_hours")), float(r.get("db_keep_hours"))
    except (TypeError, ValueError):
        return
    if dk <= k:
        return
    if k < 1:
        say(pad + "Changes in databases are kept longer: up to an hour more than that.")
    else:
        say(pad + "Changes in databases are kept longer: up to %s." % span(dk))


def clip(text, width, left=False):
    text = str(text or "")
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return ("..." + text[-(width - 3):]) if left else (text[:width - 3] + "...")


def join_words(parts):
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


# ---------------------------------------------------------------- talking to the service

class Stop(Exception):
    """Ends the program with one plain sentence."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def sock_path():
    return os.environ.get("SK_SOCK") or "/run/scriptkitty.sock"


def call(req, timeout=600.0, on_note=None):
    """Send one request, return (reply dict, raw reply text).  A request that carries "notes": true may get interim
    lines first ({"note": "..."}, e.g. "A package install is running; going back as soon as it finishes."): each is
    handed to on_note and the reply is the first line that is not one."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(10.0)
    try:
        try:
            s.connect(sock_path())
        except (FileNotFoundError, ConnectionRefusedError):
            raise Stop(4, NOT_RUNNING)
        except PermissionError:
            raise Stop(4, "ScriptKitty would not let me in. Try again with sudo in front, like: sudo sk")
        except socket.timeout:
            raise Stop(4, "ScriptKitty did not answer. Is it busy? Try again in a moment.")
        except OSError:
            raise Stop(4, NOT_RUNNING)
        s.settimeout(float(timeout))
        try:
            s.sendall((json.dumps(req) + "\n").encode())
            buf = b""
            while True:
                while b"\n" not in buf:
                    chunk = s.recv(1 << 16)
                    if not chunk:
                        break
                    buf += chunk
                head, sep, rest = buf.partition(b"\n")
                if not sep or not req.get("notes"):
                    break
                try:
                    j = json.loads(head)
                except ValueError:
                    break
                if not (isinstance(j, dict) and isinstance(j.get("note"), str) and "ok" not in j):
                    break
                if on_note:
                    on_note(j["note"])
                buf = rest
        except socket.timeout:
            raise Stop(1, "ScriptKitty is taking too long to answer. It may still be working on it.")
        except OSError:
            raise Stop(4, "ScriptKitty stopped answering. Check it with: sudo systemctl status scriptkitty")
    finally:
        s.close()
    raw = buf.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
    if not raw:
        raise Stop(1, "ScriptKitty hung up without an answer. Try again in a moment.")
    try:
        reply = json.loads(raw)
    except ValueError:
        raise Stop(1, "ScriptKitty gave an answer I could not read. Is sk out of date?")
    if not isinstance(reply, dict):
        raise Stop(1, "ScriptKitty gave an answer I could not read. Is sk out of date?")
    return reply, raw


class Ctx:
    def __init__(self, as_json):
        self.json = as_json


def say_note(text):
    """An interim line from the service while it works (asked for with "notes": true), on stderr."""
    warn(ERR(text, "yellow"))


def ask(ctx, req, timeout=600.0):
    reply, raw = call(req, timeout, None if ctx.json else say_note)
    if ctx.json:
        print(raw)
    return reply


def refused(reply):
    """If the service said no, print why and return the exit code; else None."""
    if reply.get("ok", True):
        return None
    text = reply.get("say")
    warn(ERR(text if isinstance(text, str) and text else "ScriptKitty could not do that.", "red"))
    return 5 if reply.get("denied") else 2


# ---------------------------------------------------------------- time words

def parse_time(text):
    """Returns ('t', epoch) or ('mark', n). Raises Stop(2, ...) if not understood."""
    s = str(text).strip()
    now = time.time()
    m = re.fullmatch(r"@(\d+(?:\.\d+)?)", s)
    if m:
        return "t", not_ahead(float(m.group(1)), now)
    m = re.fullmatch(r"m(\d+)", s, re.I)
    if m:
        return "mark", int(m.group(1))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd])", s, re.I)
    if m:
        secs = float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2).lower()]
        # Minutes, hours and days ago are cut to the whole second, as a typed 14:32 is: the service names every
        # file that was being made at a whole second (DESIGN.md section 6 point 23).  Seconds stay as typed.
        return "t", now - secs if m.group(2).lower() == "s" else float(int(now - secs))
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if h < 24 and mi < 60 and sec < 60:
            d = dt.datetime.now().replace(hour=h, minute=mi, second=sec, microsecond=0)
            if d.timestamp() > now:
                d -= dt.timedelta(days=1)
            return "t", d.timestamp()
    else:
        try:
            d = dt.datetime.fromisoformat(s)
            return "t", not_ahead(d.timestamp(), now)
        except ValueError:
            pass
    raise Stop(2, f"I did not understand the time \"{s}\". Try 10m (10 minutes ago), "
                  "14:32 (today at that time), or m1234 (a bookmark from sk mark).")


AHEAD_SLACK = 5.0     # seconds a typed time may be ahead of the clock (two machines' clocks, a slow paste)


def not_ahead(t, now):
    """A time ahead of this computer's clock names a moment the diary has not reached: a go-back to it would put
    nothing back and say so with exit 0 (break test XB1B, 26 Nov: the clock was set back 2 h after the moment).
    Refused in plain words instead, before anything is asked of the service."""
    if t > now + AHEAD_SLACK:
        fmt = "%H:%M:%S" if time.strftime("%Y%m%d", time.localtime(t)) == time.strftime("%Y%m%d", time.localtime(now)) \
            else "%d %b %Y %H:%M:%S"
        raise Stop(2, "That time, %s, is ahead of this computer's clock (it says %s now), so nothing that happened after "
                      "it is known yet. Nothing was changed. If the clock was moved back since then, go back to a "
                      "bookmark instead (m1234 from sk mark), or give a time before %s."
                   % (time.strftime(fmt, time.localtime(t)), time.strftime("%H:%M:%S", time.localtime(now)),
                      time.strftime("%H:%M:%S", time.localtime(now))))
    return t


def parse_since(text):
    kind, val = parse_time(text)
    if kind != "t":
        raise Stop(2, "That needs a time, not a bookmark. Try something like 2h or 14:32.")
    return val


def parse_hours(text):
    s = str(text).strip().lower()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mhd]?)", s)
    if not m or float(m.group(1)) <= 0:
        raise Stop(2, f"I did not understand \"{text}\". Try 3d (3 days), 36h (36 hours) or 90m (90 minutes).")
    mult = {"m": 1 / 60, "h": 1, "d": 24, "": 1}[m.group(2)]
    return float(m.group(1)) * mult


def parse_id(text):
    try:
        return int(str(text).lstrip("#"))
    except ValueError:
        raise Stop(2, f"\"{text}\" is not a number. Look at the numbers with: sk list")


# ---------------------------------------------------------------- describing changes

def what(g):
    for key in ("what", "title", "summary"):
        v = g.get(key)
        if isinstance(v, str) and v:
            return v
    c = g.get("counts") or {}

    def n(k):
        try:
            return int(c.get(k) or 0)
        except (TypeError, ValueError):
            return 0

    parts = []
    files, dirs = n("delete"), n("rmdir")
    if files or dirs:
        bits = []
        if files:
            bits.append(plural(files, "file"))
        if dirs:
            bits.append(plural(dirs, "folder"))
        parts.append("removed " + " and ".join(bits))
    if n("change"):
        parts.append("changed " + plural(n("change"), "file"))
    if n("create"):
        parts.append("added " + plural(n("create"), "file"))
    if n("mkdir"):
        parts.append("made " + plural(n("mkdir"), "folder"))
    if n("rename"):
        parts.append("moved " + plural(n("rename"), "thing"))
    if n("attr"):
        # files and folders apart, as the go-back's reply says them (round 13: a folder's chmod was "1 file")
        parts.append("changed settings on " + settings_things(n("attr"), g.get("attr_folders")))
    known = {"delete", "rmdir", "change", "create", "mkdir", "rename", "attr"}
    other = sum(int(v or 0) for k, v in c.items() if k not in known and isinstance(v, (int, float)))
    if other:
        parts.append(plural(other, "other change"))
    if parts:
        return join_words(parts)
    total = g.get("n")
    return plural(total, "change") if total else "made some changes"


def who(g):
    if g.get("off"):
        return "something, while ScriptKitty was not running"
    w = g.get("who") or {}
    argv = [str(a) for a in (w.get("argv") or [])]
    comm = w.get("comm") or ""
    if argv:
        text = " ".join([os.path.basename(argv[0])] + argv[1:])
    elif comm:
        text = comm
    else:
        by = g.get("by") or []
        text = ", ".join(str(b) for b in by) if by else "unknown"
    text = " ".join(text.split())
    return text


def is_ai(g):
    w = g.get("who") or {}
    return bool(w.get("agent_markers"))


def lost_note(g):
    lost = int(g.get("lost") or 0)
    return f"{num(lost)} could not be saved" if lost > 0 else ""


def list_rows(groups, st):
    now = time.time()
    width = term_width()
    rows = []
    for g in groups:
        w = who(g) + (" (AI)" if is_ai(g) else "")
        what_text = what(g)
        if g.get("undone"):
            # the mark is the part that must survive the clipping of a long line (a database change is a long one)
            what_text = (what_text if len(what_text) <= 36 else what_text[:33] + "...") + " (undone)"
        rows.append((str(g.get("id", "?")), when(g.get("t1") or g.get("t0"), now), what_text,
                     hsize(g.get("bytes")) if g.get("bytes") else "-", w,
                     str(g.get("where") or ""), lost_note(g), g))
    if not rows:
        return []
    c_what = min(max(len(r[2]) for r in rows), 46)
    c_num = max(len(r[0]) for r in rows + [("No.",) * 8])
    c_when = max(len(r[1]) for r in rows + [("When",) * 8])
    c_size = max(len(r[3]) for r in rows + [("Size",) * 8])
    left = c_num + c_when + c_what + c_size + 8
    room = max(30, width - left - 2 - max([len(r[6]) + 4 for r in rows if r[6]] or [0]))
    c_who = min(max(len(r[4]) for r in rows), 28 if room < 70 else 34)
    c_where = min(max(len(r[5]) for r in rows), max(14, room - c_who - 2))
    lines = [st("%s  %s  %s  %s  %s  %s" % ("No.".rjust(c_num), "When".ljust(c_when),
                                           "What happened".ljust(c_what), "Size".rjust(c_size),
                                           "Who".ljust(c_who), "Where"), "lilac")]
    for number, wh, wt, size, who_text, where, lost, g in rows:
        line = "%s  %s  %s  %s  %s  %s" % (
            st(number.rjust(c_num), "pink", "bold"), st(wh.ljust(c_when), "dim"),
            st(clip(wt, c_what).ljust(c_what), "red" if g.get("destructive") and not g.get("undone") else ""),
            size.rjust(c_size), st(clip(who_text, c_who).ljust(c_who), "cyan"),
            st(clip(where, c_where, left=True), "dim"))
        if lost:
            line += "  " + st("! " + lost, "red", "bold")
        lines.append(line.rstrip())
        also = [str(a) for a in (g.get("also") or [])]
        pad = " " * (c_num + c_when + 4)
        for a in also[:4]:                  # services, containers and databases changed in the same breath
            lines.append(pad + st(clip("and " + a, max(30, width - len(pad) - 1)), "red" if g.get("destructive") and not g.get("undone") else "dim"))
    return lines


# ---------------------------------------------------------------- commands

def recent_change(ctx):
    """Has anything changed in the last minute (the tray's "watching")? Asked only when the cat is drawn."""
    try:
        g = (call({"cmd": "list", "all": False, "limit": 1})[0].get("groups") or [])
        return bool(g) and time.time() - float(g[-1].get("t1") or g[-1].get("t0") or 0) <= 60
    except Exception:
        return False


def say_stopped(st, r, every):
    """A go-back that was stopped part way: said first, with the places it had not put back.  every: name them
    all (sk status); otherwise the first few and where the rest are."""
    rows = [x for x in (r.get("stopped_gobacks") or []) if isinstance(x, dict)]
    for x in rows:
        say(st("A go-back did not finish: ScriptKitty stopped while it was putting things back (%s)."
               % when_long(x.get("t")) if x.get("t") else "A go-back did not finish.", "red", "bold"))
        names = x.get("names")
        if names is None:
            if x.get("why"):
                say("  Which places it had not put back is not known here: %s." % x["why"])
            elif x.get("by") not in (None, 0):
                say("  It was not yours, so its places are not listed here.")
        elif not names:
            say("  Every place it covered already holds what it should%s." % ("" if x.get("doubt") else
                "; typing it again changes nothing"))
        else:
            say("  %s not put back yet:" % plural(len(names), "place is", "places are"))
            shown = names if every else names[:10]
            for p in shown:
                say("    " + p)
            if len(names) > len(shown):
                say("    and %s more (sk status lists every one)" % num(len(names) - len(shown)))
        doubt = x.get("doubt") or []
        if doubt:
            say("  %s its preview says it may not put back (sk back ... --dry-run says why for each):"
                % plural(len(doubt), "more place", "more places"))
            for p in (doubt if every else doubt[:10]):
                say("    " + p)
            if not every and len(doubt) > 10:
                say("    and %s more (sk status lists every one)" % num(len(doubt) - 10))
        say("  Type it again and it finishes, from what was kept: " + st(str(x.get("cmd")), "bold"))
        say()


def cmd_status(ctx, args, with_list=False):
    r = ask(ctx, {"cmd": "status"})
    bad = refused(r)
    if bad:
        return bad
    code = 0 if r.get("watching") else 1
    if ctx.json:
        return code
    st = OUT
    mood = cat_mood(r, recent_change(ctx) if art_on(st) and r.get("watching") else False)
    # the disks that are mounted here and not watched: said under the first line and listed with the disks, so
    # that "is keeping" is never read as "is keeping everything"
    off = [x for x in (r.get("not_kept") or []) if x.get("kind") in ("unwatched", "disk")]
    if r.get("watching"):
        headline(st, st("ScriptKitty is keeping old versions.", "green", "bold"), mood)
        if off:
            say("        " + st("%s not kept: nothing on %s can be undone yet. See Disks below."
                                % (plural(len(off), "disk here is", "disks here are"),
                                   "it" if len(off) == 1 else "them"), "yellow", "bold"))
    else:
        headline(st, st("ScriptKitty is NOT keeping old versions right now.", "red", "bold"), mood)
        say("        Changes made now may not be saved. Start it with: sudo systemctl start scriptkitty")
    bits = []
    if r.get("since"):
        bits.append("Keeping since " + when_long(r["since"]))
    if r.get("version"):
        bits.append("Version " + str(r["version"]))
    if bits:
        say("        " + st("  |  ".join(bits), "dim"))
    if r.get("scanning"):
        say(st("        Still getting to know your files. Give it a minute.", "yellow"))
    say()
    say_stopped(st, r, True)

    for d in r.get("low") or []:
        say(st("The disk at %s is nearly full: %s free of %s." % (
            d.get("mnt", "?"), hsize(d.get("free_bytes")), hsize(d.get("size_bytes"))), "red", "bold"))
        if d.get("deleted_bytes") is None:             # an older service
            say("  ScriptKitty is holding %s of deleted and older things there so you can still undo." % hsize(d.get("held_bytes")))
        else:
            say("  " + low_sentence(d))
        say("  It does not throw any of them away on its own to make room. New writes may get \"no space\" until some is freed.")
        if d.get("waiting"):
            say("  %s waiting for room right now (see: sk held)." % (
                "1 program is" if d["waiting"] == 1 else "%s programs are" % num(d["waiting"])))
        if d.get("thinned"):
            say("  To make room it let go of %s of files that were saved many times; their first" % plural(d["thinned"], "in-between version"))
            say("  and latest kept versions are still here.")
        big = d.get("biggest") or []
        if big:
            say("  The biggest things it is holding, and the command that lets each go for good:")
            for b in big:
                if b.get("path"):
                    say("    %s  %s  %s" % (hsize(b.get("bytes")).rjust(8), b["path"], st("(" + str(b.get("kind", "")) + ")", "dim")))
                    if b.get("bookmark"):
                        say("              " + st("kept for bookmark m%s" % b["bookmark"], "dim"))
                    say("              " + st(str(b.get("free_cmd")), "bold"))
                else:
                    say("    %s  %s" % (hsize(b.get("bytes")).rjust(8), st("in a folder you cannot open (run sudo sk status to see it)", "dim")))
            say("  Letting something go cannot be undone: after that it can no longer be brought back.")
        say()

    disks = r.get("filesystems") or []
    if disks or off:
        say(st("Disks", "lilac", "bold"))
        wm = max([len(str(d.get("mnt", ""))) for d in disks] or [0])
        wt = max([len(str(d.get("type", ""))) for d in disks] or [0])
        for d in disks:
            free, size = d.get("free_bytes") or 0, d.get("size_bytes") or 0
            line = "  %s  %s  %s free of %s   holding %s" % (
                str(d.get("mnt", "?")).ljust(wm), st(str(d.get("type", "")).ljust(wt), "dim"),
                hsize(free).rjust(8), hsize(size).rjust(8),
                # old copies and the copies of files as they are now: both take room there (G11, 13 Nov)
                hsize((d.get("kept_bytes") or 0) + (d.get("standing_bytes") or 0)))
            if size and free / size < 0.05:
                line += "  " + st("nearly full", "red")
            say(line)
            if d.get("unwatch_cmd"):
                say("  %s  %s" % (" " * wm, st("before you unmount it or take it out: " + str(d["unwatch_cmd"]), "dim")))
        if any(d.get("unwatch_cmd") for d in disks):
            say(st("  ScriptKitty holds a disk it keeps: until it lets go, umount answers \"target is busy\".", "dim"))
        if off:
            if disks:
                say()
            say("  " + st("Not kept (nothing on %s can be undone yet)" % ("it" if len(off) == 1 else "these"),
                          "yellow", "bold"))
            wp = min(max(len(str(x.get("path", ""))) for x in off), 40)
            for x in off:
                say("  %s  %s" % (str(x.get("path", "")).ljust(wp), str(x.get("why", ""))))
                if x.get("cmd"):
                    say("  %s  to include it: %s" % (" " * wp, st(str(x["cmd"]), "bold")))
        say()

    k = r.get("kept") or {}
    hours = r.get("keep_hours")
    say(st("Kept copies", "lilac", "bold"))
    say("  Holding %s of old copies (%s)." % (hsize(k.get("bytes")), plural(k.get("things"), "thing")))
    if k.get("standing_bytes"):
        say("  And %s of copies of files as they are now, each ready for its next change (sk space has them per disk)."
            % hsize(k.get("standing_bytes")))
    if hours:
        say("  Old copies are kept for %s." % span(hours))
        db_keep_line(r, "  ")
    oldest = r.get("oldest")
    if oldest:
        say("  You can go back as far as %s." % when_long(oldest))
    else:
        say("  Nothing to go back to yet.")
    if r.get("files") or r.get("folders"):
        say("  Keeping %s in %s." % (plural(r.get("files"), "file"), plural(r.get("folders"), "folder")))
    say()

    dbg = (r.get("databases") or {}).get("gap")
    if dbg:
        say(st("Databases", "lilac", "bold"))
        say("  " + st("Changes to databases are NOT being recorded", "red") + " since %s: %s."
            % (when_long(dbg.get("from")), dbg.get("why")))
        if dbg.get("needs_bytes"):
            say("  Recording starts again by itself when %s are free on the disk of the store." % hsize(dbg["needs_bytes"]))
        else:
            say("  Recording starts again by itself within a minute or two.")
        say()
    dbh = r.get("databases") or {}
    notes = [str(m_.get("text")) for m_ in ((dbh.get("held") or {}).get("mended") or [])][-3:]
    if dbh.get("putback_stuck"):
        notes.append(str(dbh["putback_stuck"]))
    if notes:
        if not dbg:
            say(st("Databases", "lilac", "bold"))
        for n_ in notes:
            say("  " + n_)
        say()
    nk = [x for x in (r.get("not_kept") or []) if x.get("kind") not in ("unwatched", "disk")]
    if nk:
        say(st("Not kept", "lilac", "bold"))
        # every one of them, every time: a place left out in silence reads as a place that is kept
        wp = min(max(len(str(x.get("path", ""))) for x in nk), 40)
        for x in nk:
            say("  %s  %s" % (clip(x.get("path", ""), wp, left=True).ljust(wp), st(str(x.get("why", "")), "dim")))
            if x.get("cmd"):
                say("  %s  to include it: %s" % (" " * wp, st(str(x["cmd"]), "bold")))
        if r.get("not_kept_hidden"):
            say(st("  ...and %s more in folders you cannot open (sudo sk status names them)" % num(r["not_kept_hidden"]), "dim"))
        say()
    elif r.get("not_kept_hidden"):
        say(st("Not kept", "lilac", "bold"))
        say(st("  %s in folders you cannot open (sudo sk status names them)" % plural(r["not_kept_hidden"], "place"), "dim"))
        say()

    if r.get("second_names"):
        say(st("Seen by other programs", "lilac", "bold"))
        say("  %s a second name in ScriptKitty's store: on an ext4 disk, every file over 4 KB outside /etc"
            % ("1 file carries" if r["second_names"] == 1 else "%s files carry" % num(r["second_names"])))
        say("  and /var/spool (a new file once it passes 64 KB). On btrfs, and on xfs unless it was made without")
        say("  shared blocks, no file carries one. A second name is how a big file is kept without a copy on")
        say("  ext4. Its link count reads 2: logrotate skips such a log unless its rule says allowhardlink, and")
        say("  a lock made by counting a file's names can fail.")
        say()

    prot = r.get("protected") or []
    if prot:
        say(st("Protected on purpose", "lilac", "bold"))
        for p in prot[:6]:
            say("  " + str(p))
        if len(prot) > 6:
            say(st("  ...and %s more" % num(len(prot) - 6), "dim"))
        say()

    held = r.get("held") or []
    if held or r.get("held_hidden"):
        n_ = len(held) + (r.get("held_hidden") or 0)
        say(st("%s being held back. See them with: sk held" % plural(n_, "file is", "files are"), "yellow"))
        say()
    print_noroom(r, st)
    print_making(r, st)

    gaps = [g for g in (r.get("gaps") or []) if isinstance(g, (list, tuple)) and g]
    if gaps:
        say(st("Times it was not keeping old versions", "lilac", "bold"))
        for g in gaps[-3:]:
            a = clock(g[0])
            b = clock(g[1]) if len(g) > 1 and g[1] else "now"
            if a == b:      # a gap inside one minute (a restart): "from 03:28 to 03:28" reads like a mistake
                say("  Was not keeping old versions for a moment at %s." % a)
            else:
                say("  Was not keeping old versions from %s to %s." % (a, b))
        if len(gaps) > 3:
            say(st("  ...and %s earlier" % num(len(gaps) - 3), "dim"))
        say()

    # moves followed but not written down one by one (a file moved again and again, many times a second)
    less = [g for g in (r.get("less_detail") or []) if isinstance(g, dict)]
    if less:
        say(st("Times it did not write every move down", "lilac", "bold"))
        for g in less[-3:]:
            a = clock(g.get("from"))
            b = clock(g.get("to")) if g.get("to") else "now"
            stretch = ("at %s" % a) if a == b else ("from %s to %s" % (a, b))
            if g.get("cut"):               # ScriptKitty stopped while it was going on: not counted, runs to the start
                stretch += " (ScriptKitty stopped during it, so it runs until it started again)"
            moves = "an unknown number of moves" if g.get("cut") else plural(g.get("count"), "move")
            say("  %s: %s %s, too fast to write down one by one. A go-back over that time leaves the names there "
                "as they are and says so." % (g.get("path") or "A folder you cannot open", moves, stretch))
        if len(less) > 3:
            say(st("  ...and %s earlier" % num(len(less) - 3), "dim"))
        say()

    # things gone before it got to them, while it was behind (a busy computer): a go-back into that time says so
    behind = [g for g in (r.get("missed_detail") or []) if isinstance(g, dict)]
    if behind:
        say(st("Times it fell behind", "lilac", "bold"))
        for g in behind[-3:]:
            a, b = clock(g.get("from")), clock(g.get("to"))
            stretch = ("at %s" % a) if a == b else ("from %s to %s" % (a, b))
            where = g.get("path") or ("A folder you cannot open" if g.get("hidden") else "Anywhere on %s" % (g.get("fs") or "a disk"))
            say("  %s: %s, %s had gone before it got to them, with no copy. A go-back to a time in there says NOT "
                "CHECKED for it." % (where, stretch, plural(g.get("count"), "thing")))
        if len(behind) > 3:
            say(st("  ...and %s earlier" % num(len(behind) - 3), "dim"))
        say()

    miss = r.get("unprotected") or []
    if miss:
        say(st("Could not protect", "lilac", "bold"))
        for x in miss[:3]:
            say("  %s  %s  %s" % (clock(x.get("t")), clip(x.get("path", ""), 40, left=True), st(str(x.get("why", "")), "dim")))
        if len(miss) > 3:
            say(st("  ...and %s more" % num(len(miss) - 3), "dim"))
        say()

    b = r.get("backlog") or {}
    if b.get("events_bytes") or b.get("settling") or b.get("opens_waiting"):
        say(st("Still catching up on recent changes. To wait for it: sk wait", "yellow"))
        say()

    lw = r.get("lease_wait") if isinstance(r.get("lease_wait"), dict) else {}
    if lw.get("raised") and lw.get("now") and lw.get("was"):
        say(st("A program emptying a big file waits up to %s s for its copy first (the system's own %s s comes back "
               "when ScriptKitty stops)" % (lw["now"], lw["was"]), "dim"))
        say()
    return code


def big_delete(g):
    """A change that took away or overwrote a lot and is not yet undone: 5 or more files and folders deleted or
    changed in place (the owner's rule, 2026-11-15: same threshold as ui/moments.py BIG_REMOVED), or 10 MB or more."""
    if g.get("undone") or not g.get("destructive"):
        return False
    c = g.get("counts") or {}
    gone = 0
    for k in ("delete", "rmdir", "overwritten" if "overwritten" in g else "change"):
        try:
            gone += int((g if k == "overwritten" else c).get(k) or 0)
        except (TypeError, ValueError):
            pass
    try:
        size = int(g.get("bytes") or 0)
    except (TypeError, ValueError):
        size = 0
    return gone >= 5 or size >= 10 * 1024 * 1024


def db_words_after(r):
    """Said under a list: database changes that are not shown to this user, or could not be read."""
    out = []
    if r.get("db_note"):
        out.append(str(r["db_note"]))
    n = int(r.get("db_hidden") or 0)
    if n:
        out.append("%s not shown: database changes are root's, because the diary does not say who made them. "
                   "sudo sk list shows them." % plural(n, "database change"))
    return out


def cmd_list(ctx, args, limit=None, hint=True):
    req = {"cmd": "list", "all": bool(args.all), "limit": limit or args.n}
    if getattr(args, "since", None):
        req["since"] = parse_since(args.since)
    r = ask(ctx, req)
    bad = refused(r)
    if bad:
        return bad
    if ctx.json:
        return 0
    groups = sorted(r.get("groups") or [], key=lambda g: (g.get("t0") or 0, g.get("id") or 0))
    if limit:
        groups = groups[-limit:]
    db_lines = db_words_after(r)
    if not groups:
        say("Nothing has changed yet." if not args.all else "Nothing to show.")
        for ln in db_lines:
            say(OUT(ln, "dim"))
        return 0
    narrow = sys.stdout.isatty() and short_width() < 76      # a small terminal: two lines a change, never a wrapped table
    for line in (short_rows(groups, OUT, short_width()) if narrow else list_rows(groups, OUT)):
        say(line)
    for ln in db_lines:
        say()
        say(OUT(ln, "dim"))
    if hint:
        say()
        if narrow:
            say(OUT("Undo: sk undo NUMBER   Back: sk back 10m", "dim"))
        else:
            say(OUT(HINT, "dim"))
    big = [g for g in groups if big_delete(g)]
    if big:
        bc = big[-1].get("counts") or {}
        only_chg = not any(bc.get(k) for k in ("delete", "rmdir")) and bool(big[-1].get("overwritten", bc.get("change")))
        text = OUT("#%s %s a lot: sk undo %s" % (big[-1].get("id"), "changed" if only_chg else "removed", big[-1].get("id")), "yellow", "bold")
        say()
        if art_on(OUT):
            c_ = cat_art(OUT, "worried")
            say(c_[0])
            say(c_[1] + " " + text)
            say(c_[2].rstrip())
        else:
            say(text)
    return 0


OPS = {"delete": "removed", "rmdir": "removed folder", "change": "changed", "create": "added",
       "mkdir": "made folder", "rename": "moved", "attr": "changed settings"}


def cmd_show(ctx, args):
    r = ask(ctx, {"cmd": "show", "id": parse_id(args.id), "limit": args.n})
    bad = refused(r)
    if bad:
        return bad
    if ctx.json:
        return 0
    s = r.get("summary") or {}
    st = OUT
    if s:
        say("%s  %s  %s" % (st("#" + str(s.get("id", "?")), "pink", "bold"), st(when(s.get("t1") or s.get("t0")), "dim"), what(s)))
        say("    by %s%s" % (st(who(s), "cyan"), "  (an AI helper)" if is_ai(s) else ""))
        if s.get("where"):
            say("    in " + str(s["where"]))
        note = lost_note(s)
        if note:
            say("    " + st("! " + note, "red", "bold"))
        say()
    entries = r.get("entries") or []
    if not entries:
        say("No file list is available for this one.")
        return 0
    for e in entries:
        op = OPS.get(e.get("op"), str(e.get("op") or "changed"))
        path = str(e.get("path", ""))
        if e.get("op") == "adapter" and e.get("kind") == "db.change":
            op, path = "database", str(e.get("what") or "a change in a database")
            if e.get("xid") is not None:
                path += "  (transaction %s)" % e["xid"]
        line = "  %s  %s" % (st(op.ljust(15), "dim"), path)
        if e.get("op") == "rename" and e.get("to"):
            line += "  ->  " + str(e["to"])
        if e.get("size"):
            line += "  " + st("(%s)" % hsize(e["size"]), "dim")
        if e.get("lost"):
            line += "  " + st("! could not be saved", "red")
        say(line)
    hid = r.get("hidden") or 0
    if hid:
        say(st("  ...and %s in folders you cannot look into (sudo shows them)." % plural(hid, "more thing"), "dim"))
    total = (s.get("n") or 0) - hid
    if total > len(entries):
        say(st("  ...and %s more. Show more with: sk show %s -n %s" % (
            num(total - len(entries)), s.get("id", args.id), min(total, 100000)), "dim"))
    return 0


def places_line(x):
    """The places nothing is ever kept in, as one line: how many, that a change there is not back, and where the list
    is (W59: a fresh install's first go-back ended with a 4-line paragraph naming /run, /tmp, /var/lib/apt/lists ...).
    --all (or -v) prints the engine's own words with every name; so does --json, and a row with no count."""
    n = x.get("count")
    if SHOW_ALL[0] or not isinstance(n, int) or n < 1:
        return str(x["say"])
    return ("Not looked at: %s where nothing is ever kept; anything deleted or changed there is not back "
            "(sk status lists them)." % plural(n, "place"))


def left_lines(r, before_start=True):
    """The closing lines of a go-back, in order: the line about a time before ScriptKitty first started (unless the
    caller already said it under the header), the places nothing is ever kept in, then what others changed, last."""
    left = [x for x in (r.get("left") or []) if isinstance(x, dict) and x.get("say")]
    out = [str(x["say"]) for x in left if x.get("kind") == "before_start"] if before_start else []
    out += [places_line(x) for x in left if x.get("kind") == "places"]
    out += [str(x["say"]) for x in left if x.get("kind") not in ("before_start", "places")]
    return out


def print_left(r, before_start=True):
    """The closing lines of a go-back: what was left alone, and why that is not a failure of this go-back."""
    for line in left_lines(r, before_start):
        say(line)


SHOW_ALL = [False]          # sk back / sk undo --all: nothing left out of the lists
CHURN_ANYWHERE = ("/.cache/", "/.local/share/trash/")      # hidden folders of the desktop: never a person's own project
CHURN_AT_TOP = ("/tmp/", "/var/tmp/", "/var/cache/")        # only these folders themselves, not a folder called tmp in a project


def is_churn(path):
    p = str(path or "").lower() + "/"
    return any(c in p for c in CHURN_ANYWHERE) or any(p.startswith(c) for c in CHURN_AT_TOP)


def print_report(r):
    """Prints an undo report. Returns the exit code."""
    if r.get("nothing"):
        say("Nothing has changed since then.")
        print_left(r)
        return 0
    complete = bool(r.get("ok")) and not (r.get("not_restored") or [])
    if r.get("first"):
        # one side of the go-back stopped as a whole and the other is done: which is which comes first
        say(OUT(str(r["first"]), "yellow", "bold"))
    files = int(r.get("restored") or 0)
    parts = []
    if files:
        parts.append(plural(files, "file") + (" (%s)" % hsize(r.get("bytes")) if r.get("bytes") else ""))
    if r.get("folders"):
        parts.append(plural(r["folders"], "folder"))
    acts = []
    if r.get("services"):
        acts.append("started %s again" % plural(r["services"], "service"))
    if r.get("containers"):
        acts.append("made %s again" % plural(r["containers"], "container"))
    if r.get("tables"):
        acts.append("restored %s" % plural(r["tables"], "database table"))
    if r.get("tables_unchecked"):
        acts.append("put back %s without checking the rows (too big)" % plural(
            r["tables_unchecked"], ("more " if r.get("tables") else "") + "database table"))
    if r.get("databases"):
        acts.append("put %s back whole; not checked row by row" % plural(r["databases"], "database"))
    if r.get("cloud"):
        acts.append("put back %s" % plural(r["cloud"], "cloud change"))
    if r.get("cloud_partly"):
        acts.append("put back only part of %s" % plural(r["cloud_partly"], "cloud change"))
    if r.get("cloud_removed"):
        acts.append("removed %s" % plural(r["cloud_removed"], "thing the agent made in the cloud",
                                          "things the agent made in the cloud"))
    if parts:
        head = "Put back " + join_words(parts) + ((", and " if len(acts) > 1 else " and ") + join_words(acts) if acts else "")
    elif acts:
        head = join_words(acts)
        head = head[0].upper() + head[1:]
    else:
        head = "Put nothing back"
    if r.get("seconds") is not None:
        head += " in " + duration(r["seconds"])
    if r.get("held"):
        # a file that already held the bytes it is put back with: counted apart, as the preview said it ("already as
        # it was: ... it already holds those bytes"; VM 119, 23 Nov: the reply counted it in "Put back 8 files")
        head += "; %s already held those bytes" % plural(r["held"], "file")
    if art_on(OUT):
        c_ = cat_art(OUT, "pleased" if complete else "worried")
        say(c_[0])
        say(c_[1] + " " + OUT(head + ".", "green" if complete else "yellow", "bold"))
        say(c_[2].rstrip())
    else:
        say(OUT(head + ".", "green" if complete else "yellow", "bold"))
    extra = []
    if r.get("removed"):
        extra.append("Cleared away %s that %s not there yet." % (plural(r["removed"], "file"), "was" if r["removed"] == 1 else "were"))
    if r.get("renamed"):
        extra.append("Moved %s back to where %s." % (plural(r["renamed"], "thing"), "it was" if r["renamed"] == 1 else "they were"))
    if r.get("attrs"):
        # files and folders counted apart (real Linux run 7, VM 119, 23 Nov: "6 files" for 5 files and a folder)
        extra.append("Fixed settings on %s." % settings_things(r["attrs"], r.get("attrs_folders")))
    for line in extra:
        say(line)
    for x in r.get("left") or []:
        if isinstance(x, dict) and x.get("kind") == "before_start" and x.get("say"):
            # a go-back to a time before ScriptKitty first started: plain, not red, right under what was put back
            say(str(x["say"]))
    for step in r.get("steps") or []:
        say(OUT("  - " + str(step), "dim"))
    nr = r.get("not_restored") or []
    if nr:
        warn(ERR("Could not put back:", "red", "bold"))
        # caches and temporary folders are the system's own churn: one counted line, the full list behind --all
        # (and always in --json); every one of them is still counted in the exit code
        churn = [] if SHOW_ALL[0] else [x for x in nr if is_churn(x.get("path"))]
        shown = [x for x in nr if x not in churn]
        wp = min(max([len(str(x.get("path", ""))) for x in shown] or [1]), 60)
        for x in shown:
            warn("  %s  %s" % (clip(x.get("path", ""), wp, left=True).ljust(wp), ERR(str(x.get("why", "")), "dim")))
        if churn:
            warn("  " + ERR("and %s in caches and temporary folders (~/.cache, /tmp, /var/cache, the trash), left as they are "
                            "(sk back ... --all lists them)" % plural(len(churn), "file"), "dim"))
    elif not complete:
        warn(ERR("Not everything could be put back.", "red", "bold"))
    still = r.get("still_open") or []
    if still:
        say()
        say("These programs still have an old copy open and may need a restart:")
        for x in still:
            say("  %s (program number %s)  %s" % (x.get("comm", "?"), x.get("pid", "?"), x.get("path", "")))
    if r.get("before"):
        say(OUT("To take this back:  sk back m%s   (how things are now is bookmark m%s)" % (r["before"], r.get("mark")), "dim"))
    ntb = r.get("no_takeback") or []
    if ntb:
        say(OUT("Put back with no room to keep how %s just before, so this go-back cannot be taken back for %s:"
                % (("it was", "it") if len(ntb) == 1 else ("they were", "them")), "yellow"))
        for p in ntb[:20]:
            say(OUT("  " + p, "yellow"))
        if len(ntb) > 20:
            say(OUT("  and %d more" % (len(ntb) - 20), "yellow"))
    elif r.get("mark"):
        say(OUT("Bookmark saved: m%s  (use it with: sk back m%s)" % (r["mark"], r["mark"]), "dim"))
    print_left(r, before_start=False)
    return 0 if complete else 1


REPORT_KEYS = ("restored", "not_restored", "nothing", "steps", "removed", "renamed", "still_open", "no_takeback")


def after_report(ctx, r):
    has_report = any(k in r for k in REPORT_KEYS)
    if not r.get("ok") and not has_report:
        return refused(r) or 2
    if r.get("denied"):
        return refused({"ok": False, "say": r.get("say"), "denied": True})
    if ctx.json:
        if r.get("nothing"):
            return 0
        return 0 if r.get("ok") and not (r.get("not_restored") or []) else 1
    if r.get("say") and not r.get("ok"):
        warn(ERR(str(r["say"]), "red"))
    return print_report(r)


def cmd_undo(ctx, args):
    if args.last:
        req = {"cmd": "undo", "last": True}
    elif args.id is not None:
        req = {"cmd": "undo", "id": parse_id(args.id)}
    else:
        raise Stop(2, "Which change? Give its number (see sk list), or use: sk undo --last")
    return after_report(ctx, ask(ctx, req))


def cmd_back(ctx, args):
    if getattr(args, "finish", False):
        # W50 (28 Nov): a database go-back that was stopped half-way is finished only when asked, with this
        if args.time is not None or args.only or getattr(args, "dry_run", False) or getattr(args, "as_tried", None):
            raise Stop(2, "sk back --finish takes nothing else: it only finishes a go-back of a database that was "
                          "stopped half-way. Use it alone: sudo sk back --finish")
        r = ask(ctx, {"cmd": "back", "finish": True})
        if ctx.json:
            return 0 if r.get("ok") else (5 if r.get("denied") else 2)
        if not r.get("ok"):
            return refused(r) or 2
        say(str(r.get("say") or "Done."))
        return 0
    if args.time is None:
        raise Stop(2, "Go back to when? For example: sk back 10m")
    kind, val = parse_time(args.time)
    req = {"cmd": "back", "mark": val} if kind == "mark" else {"cmd": "back", "t": val}
    if args.only:
        req["only"] = os.path.abspath(os.path.expanduser(args.only))
    if getattr(args, "dry_run", False):
        # Asked only of a service that says it can (status `dry_back`, as the window does): one from before row 13
        # does not know `dry` and would do the go-back itself.  Status is asked without echoing it under --json.
        st = ask(argparse.Namespace(**dict(vars(ctx), json=False)), {"cmd": "status"}, timeout=60.0)
        if not st.get("ok"):
            return refused(st) or 2
        if st.get("dry_back") is not True:
            words = ("This ScriptKitty service is older than this sk and cannot try a go-back without doing it, so it "
                     "was not asked to. Nothing was changed. If ScriptKitty was just updated, restarting its service "
                     "starts the new one: sudo systemctl restart scriptkitty")
            if ctx.json:
                print(json.dumps({"ok": False, "dry": False, "say": words}))
            else:
                warn(ERR(words, "yellow"))
            return 2
        req["dry"] = True
        return print_plan(ctx, ask(ctx, req), args.time)
    if getattr(args, "as_tried", None):
        req["promise"] = args.as_tried
    # a root go-back of the whole disk waits for a package install that is running: said while it waits
    req["notes"] = True
    r = ask(ctx, req)
    rc = after_report(ctx, r)
    if isinstance(r.get("finished_stopped"), dict) and not ctx.json:
        say(OUT("This finished the go-back that was stopped part way (%s)." % when_long(r["finished_stopped"].get("t")),
                "dim"))
    # row 13: where the go-back did not do what its preview said (nothing when they agree)
    if r.get("promise_unchecked") and not ctx.json:
        warn(ERR("Not checked against the preview: " + str(r["promise_unchecked"]), "yellow"))
    dif = [x for x in r.get("differs") or [] if isinstance(x, dict) and x.get("say")]
    if dif and not ctx.json:
        warn(ERR("This is not just what the preview said, in %d place%s:" % (len(dif), "" if len(dif) == 1 else "s"), "yellow"))
        for x in dif:
            say("  NOT AS PREVIEWED: %s" % x["say"])
    return (rc or 1) if dif else rc


PLAN_WORDS = {"file": "put back", "nothing": "taken away", "folder": "folder made again", "moved back": "moved back",
              "link": "link put back", "node": "put back"}


SETTING_VERB = {"permissions": "its permissions go", "owner": "its owner and group go"}


def settings_said(ch):
    """A plan row's "settings" ([[what, now, after], ...]) -> "its permissions go from 0600 to 0644", or ""."""
    if not isinstance(ch, list):
        return ""
    out = []
    for c in ch:
        if isinstance(c, list) and len(c) == 3:
            out.append("%s from %s to %s" % (SETTING_VERB.get(str(c[0]), "its %s goes" % c[0]), c[1], c[2]))
    return ", ".join(out)


def print_plan(ctx, r, when):
    """`sk back TIME --dry-run`: the engine walked the same go-back with nothing written (row 13).  Says per place
    what it would hold afterwards, what would not be put back and why, and what the walk did not cover."""
    if not r.get("dry"):
        if any(k in r for k in REPORT_KEYS):
            # it said it could, yet it answered with a go-back's report: say what was done, never "nothing changed"
            warn(ERR("This ScriptKitty service did the go-back instead of only trying it. What it did:", "red"))
            after_report(ctx, r)
            return 2
        if not r.get("ok"):
            return refused(r) or 2
        warn(ERR("This ScriptKitty service answered without a plan, so what it did is not known here; "
                 "sk list --all shows its latest lines.", "yellow"))
        return 2
    if ctx.json:
        return 0
    plan, nr, un = r.get("plan") or [], r.get("not_restored") or [], r.get("unplanned") or []
    if isinstance(r.get("stopped"), dict):
        say(OUT("This go-back was stopped part way (%s). What this lists is what it had not put back yet; typed again "
                "without --dry-run it finishes." % when_long(r["stopped"].get("t")), "yellow"))
    if r.get("nothing") and not plan and not nr:
        say("A go-back to %s would change nothing: no change of yours is recorded since then." % when)
    else:
        say("A go-back to %s would do this (tried just now; nothing was written):" % when)
    shown = plan if SHOW_ALL[0] else plan[:50]
    # one move is said once: the place a thing leaves is in its own "moved back: B (from A)" line (VM 119, 23 Nov:
    # "moved away: README-old.md (back to readme.md)" and "moved back: readme.md (from README-old.md)")
    told = {(x.get("from"), x.get("path")) for x in shown if x.get("after") == "moved back" and not x.get("same")}
    for x in shown:
        if x.get("moved") and (x.get("path"), x.get("moved")) in told and not x.get("settings"):
            continue
        how = PLAN_WORDS.get(x.get("after"), x.get("after"))
        tail = ""
        ch = settings_said(x.get("settings"))
        if x.get("holds") and x.get("sha256") and not x.get("same") and ch:
            # it holds those bytes and an owner or permissions line is put back on it: a settings line, never "already
            # as it was" (round 8: "already as it was: P (...; it already holds those bytes; its permissions
            # go from 0600 to 0644)" said it was as it was and that it changes)
            say("  settings put back: %s (SHA-256 %s; it already holds those bytes, %s)" % (x.get("path"), x["sha256"][:16], ch))
            continue
        if x.get("holds") and x.get("sha256") and not x.get("same"):
            # the file there now already holds those bytes (VM 119, 23 Nov: after `sk undo 25` had put log.txt back,
            # the preview still said "put back: log.txt")
            how, tail = "already as it was", " (SHA-256 %s; it already holds those bytes)" % x["sha256"][:16]
        elif x.get("same"):
            # moved away and back inside the stretch (or a place it passed through): it ends as it is now, so it
            # is not said as a move or a taking away (Linux run on VM 119, 22 Nov: "moved back: d.txt (from d.txt)")
            how = "left as it is"
            if x.get("after") == "nothing":
                tail = " (nothing is there now)"
            elif x.get("sha256"):
                tail = " (SHA-256 %s)" % x["sha256"][:16]
        elif x.get("moved"):
            # the place a thing leaves when it is moved back: that thing is not taken away (a checker on
            # 195fba9: "taken away: G" for a folder moved back from G to F)
            how, tail = "moved away", " (back to %s)" % x["moved"]
        elif x.get("after") == "moved back" and x.get("from"):
            if x.get("with"):
                how = "moved back with its folder"      # it keeps its name inside a folder that is moved back
            tail = " (from %s)" % x["from"]
        elif x.get("sha256"):
            tail = " (SHA-256 %s)" % x["sha256"][:16]
        if ch and x.get("same"):
            # the same thing, and an owner or permissions line put back on it (a checker on 52b1765: it was
            # "left as it is" while the go-back changed its permissions)
            how = "settings put back"
            tail = (" (SHA-256 %s; its bytes do not change, %s)" % (x["sha256"][:16], ch) if x.get("sha256")
                    else " (%s)" % ch)
        elif ch:
            tail = (tail[:-1] + "; " + ch + ")") if tail.endswith(")") else " (%s)" % ch
        say("  %s: %s%s" % (how, x.get("path"), tail))
    if len(plan) > len(shown):
        say("  and %d more (--all lists them)" % (len(plan) - len(shown)))
    for x in nr:
        say("  would NOT be put back: %s: %s" % (x.get("path"), x.get("why")))
    for line in left_lines(r):
        say("  " + line)
    for x in un:
        say("  not tried here: %s" % x.get("why"))
    say("This is what the go-back does if nothing changes before you run it. To do it: sk back %s" % when)
    if r.get("promise"):
        say("To do it and be told where it does not do what this said: sk back %s --as-tried %s" % (when, r["promise"]))
    return 0


def cmd_wait(ctx, args):
    end = time.time() + args.timeout
    while True:
        try:
            r = ask(ctx, {"cmd": "wait", "timeout": max(0.5, end - time.time()), "watching": bool(args.watching)},
                    timeout=args.timeout + 10)
            break
        except Stop as stop:
            # just started: the service may not be listening yet. With --watching, keep trying until time is up.
            if not args.watching or stop.code != 4 or time.time() >= end:
                raise
            time.sleep(0.2)
    bad = refused(r)
    if bad:
        return bad
    if r.get("caught_up"):
        return 0
    warn(ERR("ScriptKitty is still catching up. Try again in a moment.", "yellow"))
    return 3


def cmd_mark(ctx, args):
    r = ask(ctx, {"cmd": "mark"})
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        say("m%s" % r.get("mark"))
        # A file a program holds open that this bookmark could not keep as it is now (too big to copy in time, or
        # written while it was copied): named on stderr, so a script reading the bookmark's number is not misled.
        for x in r.get("not_kept") or []:
            print("Not kept at this bookmark: %s (%s). A program is still writing it; a go-back to m%s names it."
                  % (x.get("path"), x.get("why"), r.get("mark")), file=sys.stderr)
    return 0


def print_noroom(r, st):
    """Files whose changes go through with no copy kept, for want of room: since when, what is in the way, what
    frees it.  And the files whose keeping began again, with the moment."""
    nr = r.get("noroom") or {}
    rows = nr.get("files") or []
    for x in rows[-3:]:
        n_ = x.get("times") or 1
        u_ = min(n_, x.get("unsure") or 0)     # opens ScriptKitty could not tell apart: never called a change (R50)
        if x.get("budget"):
            say(st("No copy is being kept of %s since %s: it changes often, and whole copies of one file are kept up "
                   "to a set amount per 10 minutes. Its newest version is covered again within minutes, and at once "
                   "at a bookmark." % (x.get("path"), clock(x.get("t"))), "yellow"))
        elif x.get("capped"):
            say(st("No copy is being kept of %s since %s: it changes often, and one whole copy of a file this big "
                   "(%s) is kept per 10 minutes." % (x.get("path"), clock(x.get("t")), hsize(x.get("size"))), "yellow"))
        else:
            say(st("No copy is being kept of %s since %s: there is no room on the disk for one (it is %s)." % (
                x.get("path"), clock(x.get("t")), hsize(x.get("size"))), "yellow"))
        if u_ >= n_:
            say("  It was opened %s since then, and ScriptKitty could not tell whether it would be changed."
                % plural(n_, "time", "times"))
            say("  If it was, a go-back over that time cannot put this file back, unless an older copy of it is still kept.")
        else:
            say("  Its changes go through all the same (%s so far%s). A go-back over them cannot put this file back,"
                % (plural(n_ - u_, "change", "changes"), "" if not u_ else
                   "; it was also opened %s where ScriptKitty could not tell whether it would be changed"
                   % plural(u_, "time", "times")))
            say("  unless an older copy of it is still kept.")
        if x.get("in_the_way"):
            say("  In the way: the copy of %s (%s) kept for bookmark m%s." % (
                x["in_the_way"], hsize(x.get("in_the_way_bytes")), x.get("bookmark")))
            say("  To let that copy go for good and make room: " + st(str(x.get("free_cmd")), "bold"))
        elif x.get("bookmark"):
            say("  In the way: a copy kept for bookmark m%s, in a folder you cannot look into (sudo sk status names it)." % x["bookmark"])
        say()
    more = (nr.get("more") or 0) + max(0, len(rows) - 3)
    if more:
        say(st("  ...and %s more with no room for a copy (sk status --json lists them)" % plural(more, "file", "files"), "dim"))
        say()
    for x in (r.get("kept_again") or [])[-3:]:
        if x.get("budget"):
            why = "it changed often, and whole copies of one file are kept up to a set amount per 10 minutes"
        elif x.get("capped"):
            why = "it changed often, and one whole copy of a file this big is kept per 10 minutes"
        else:
            why = "there was no room on the disk"
        say("%s is being kept again since %s. What changed in it from %s until then was not kept (%s)." % (
            x.get("path"), clock(x.get("t")), clock(x.get("from")), why))
        say()
    # In-between versions let go to make room (relieve), said when it happens, not first at a go-back (E6)
    th = r.get("thinned_files") or {}
    trows = th.get("files") or []
    for x in trows[-3:]:
        if x.get("from") is not None and x.get("to") is not None:
            a, b = secs_span(x["from"], x["to"])
            say(st("To make room on the nearly full disk, ScriptKitty let go of the version of %s from %s to %s (%s, let go at %s)." % (
                x.get("path"), a, b, hsize(x.get("bytes")), clock(x.get("t"))), "yellow"))
            say("  A go-back to a moment in that time cannot put this file back as it was then. It names the file and says so.")
        else:
            say(st("To make room on the nearly full disk, ScriptKitty let go of an in-between version of %s (%s, at %s)." % (
                x.get("path"), hsize(x.get("bytes")), clock(x.get("t"))), "yellow"))
            say("  A go-back to the time that version held cannot put this file back as it was then. It names the file and says so.")
        say()
    more = (th.get("more") or 0) + max(0, len(trows) - 3)
    if more:
        say(st("  ...and %s more let go to make room (sk status --json lists them)" % plural(more, "in-between version"), "dim"))
        say()
    if th.get("hidden"):
        say(st("%s let go to make room in folders you cannot look into (sudo sk status names them)." % plural(
            th["hidden"], "in-between version was", "in-between versions were"), "dim"))
        say()


def print_making(r, st):
    """Files a program is still making that are too big to copy at every bookmark.  A go-back to a moment inside
    the making leaves such a file as it is and names it: the person reads that here first."""
    mk = r.get("making") or {}
    rows = mk.get("files") or []
    for x in rows[-3:]:
        say(st("%s is still being made%s (begun %s, %s so far)." % (
            x.get("path"), " by %s" % x["by"] if x.get("by") else "", clock(x.get("t")), hsize(x.get("size"))), "yellow"))
        say("  If you go back to a moment while it was still being made, ScriptKitty may have no copy from that moment.")
        say("  It then leaves this file as it is and says so.")
        say()
    more = (mk.get("more") or 0) + max(0, len(rows) - 3)
    if more:
        say(st("  ...and %s more still being made (sk status --json lists them)" % plural(more, "file", "files"), "dim"))
        say()
    was = mk.get("was") or []
    for x in was[-3:]:
        say(st("%s was still being made when the last bookmark was taken." % x.get("path"), "yellow"))
        say("  If you go back to that bookmark, ScriptKitty has no copy of this file from that moment.")
        say("  It then leaves this file as it is and says so.")
        say()
    more = (mk.get("was_more") or 0) + max(0, len(was) - 3)
    if more:
        say(st("  ...and %s more that were still being made at the last bookmark (sk status --json lists them)"
               % plural(more, "file", "files"), "dim"))
        say()


def cmd_held(ctx, args):
    r = ask(ctx, {"cmd": "held"})
    bad = refused(r)
    if bad:
        return bad
    if ctx.json:
        return 0
    items = r.get("held") or []
    print_noroom(r, OUT)
    print_making(r, OUT)
    more = r.get("held_hidden") or 0
    if not items:
        say("Nothing is being held." if not more else
            "%s being held back in folders you cannot look into (sudo sk held lists them)." % plural(more, "file is", "files are"))
        return 0
    say("These files are being held back until you decide:")
    say()
    for h in items:
        who_text = h.get("by") or "?"
        say("  %s  %s  %s  %s" % (OUT(str(h.get("id", "?")).rjust(4), "pink", "bold"), OUT(when(h.get("t")).ljust(10), "dim"),
                                  hsize(h.get("size")).rjust(8), h.get("path", "")))
        why = h.get("why")
        say(OUT("        by %s%s%s" % (who_text, " (program number %s)" % h["pid"] if h.get("pid") else "",
                                     ": " + str(why) if why else ""), "dim"))
    say()
    say(OUT("Let one go with: sk release NUMBER", "dim"))
    return 0


def cmd_release(ctx, args):
    hid = parse_id(args.id)
    r = ask(ctx, {"cmd": "release", "id": hid})
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        say("Let go of held item %s." % hid)
    return 0


def bar(used, size, width=12):
    if not size:
        return ""
    fill = max(0, min(width, int(round(width * used / size))))
    return "[" + "#" * fill + "." * (width - fill) + "]"


def cmd_space(ctx, args):
    r = ask(ctx, {"cmd": "space"})
    bad = refused(r)
    if bad:
        return bad
    if ctx.json:
        return 0
    st = OUT
    disks = r.get("filesystems") or []
    if disks:
        say(st("Room on each disk", "lilac", "bold"))
        head = ("Disk", "Room left", "Size", "Kept", "Always-ready", "Packed")
        rows = [(str(d.get("mnt", "?")), hsize(d.get("free_bytes")), hsize(d.get("size_bytes")),
                 hsize(d.get("kept_bytes")), hsize(d.get("standing_bytes")), hsize(d.get("packs_bytes")),
                 bar((d.get("size_bytes") or 0) - (d.get("free_bytes") or 0), d.get("size_bytes") or 0))
                for d in disks]
        w = [max(len(head[i]), max(len(r_[i]) for r_ in rows)) for i in range(6)]
        say("  " + st("  ".join([head[0].ljust(w[0])] + [head[i].rjust(w[i]) for i in range(1, 6)]), "lilac"))
        for r_ in rows:
            say("  " + "  ".join([r_[0].ljust(w[0])] + [r_[i].rjust(w[i]) for i in range(1, 6)]) + "  " + st(r_[6], "teal"))
        say(st("  (the bar shows how full the disk is)", "dim"))
        say()
    big = r.get("biggest") or []
    if big:
        say(st("Biggest things kept", "lilac", "bold"))
        wp = min(max(len(str(b.get("path", ""))) for b in big[:8]), 48)
        ww = max(len(when(b.get("t"))) for b in big[:8])
        for b in big[:8]:
            line = "  %s  %s  %s" % (clip(b.get("path", ""), wp, left=True).ljust(wp),
                                     hsize(b.get("bytes")).rjust(8), st(when(b.get("t")).ljust(ww), "dim"))
            if b.get("id") is not None:
                line += st("  sk undo %s" % b["id"], "dim")
            say(line)
        say()
    if r.get("biggest_hidden"):
        say(st("%s kept in folders you cannot look into: in the totals above, not named here (sudo sk space names them)."
               % plural(r["biggest_hidden"], "thing is", "things are"), "dim"))
        say()
    db = r.get("databases") or {}
    held = db.get("held") or {}
    if held:
        say(st("Databases", "lilac", "bold"))
        total = sum(held.get(k) or 0 for k in ("base_bytes", "log_bytes", "saved_bytes", "aside_bytes"))
        say("  %s kept for going back: base copies %s, change log %s%s" % (
            hsize(total), hsize(held.get("base_bytes")), hsize(held.get("log_bytes")),
            (", a copy set aside %s" % hsize(held.get("aside_bytes"))) if held.get("aside_bytes") else ""))
        for s_ in (held.get("saved") or [])[:8]:
            say("  %s  %s  %s" % (str(s_.get("path")), hsize(s_.get("bytes")).rjust(8), st(when(s_.get("t")), "dim")))
            p_ = str(s_.get("path"))
            if p_.endswith(".copy"):
                say(st("      the rows of one table just before a go-back; this makes a table beside it and loads them: "
                       + (s_.get("how") or "sudo -u postgres psql -v ON_ERROR_STOP=1 -d DATABASE -c 'create table NAME (like TABLE)' "
                                           "-c '\\copy NAME from %s'" % p_), "dim"))
            else:
                say(st("      how a database was just before a go-back; this makes a database beside it and loads the copy: "
                       + (s_.get("how") or "sudo -u postgres createdb NAME && sudo -u postgres pg_restore -d NAME %s" % p_), "dim"))
        if db.get("gap"):
            say("  " + st("Database changes are NOT being recorded", "lilac", "bold") + " since %s: %s."
                % (when_long(db["gap"].get("from")), db["gap"].get("why")))
            if db["gap"].get("needs_bytes"):
                say("  Recording starts again by itself when %s are free on the disk of the store." % hsize(db["gap"]["needs_bytes"]))
        if db.get("cannot_renew_bytes"):
            say("  The copy of the databases could not be renewed: that needs %s free on the disk of the store. "
                "Until then its change log keeps growing." % hsize(db["cannot_renew_bytes"]))
        for m_ in (held.get("mended") or [])[-5:]:
            say("  %s  %s" % (st(when(m_.get("t")), "dim"), m_.get("text")))
        if db.get("putback_stuck"):
            say("  " + str(db["putback_stuck"]))
        say()
    hours = r.get("keep_hours")
    if hours:
        say("Old copies are kept for %s." % span(hours))
        db_keep_line(r)
    if r.get("oldest"):
        say("The oldest one goes back to %s." % when_long(r["oldest"]))
    say("To keep things for less or more time: sk keep 3d   (or 36h, or 90m)")
    return 0


def cmd_keep(ctx, args):
    if args.time and re.match(r"[/~.]", args.time):      # sk keep /mnt/disk: keep old versions on that disk (was sk watch)
        args.path, args.cmd = args.time, "keep"
        return cmd_watch(ctx, args)
    req = {"cmd": "keep"}
    if args.time:
        req["hours"] = parse_hours(args.time)
    r = ask(ctx, req)
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        if args.time:
            say("Now keeping old copies for %s." % span(r.get("keep_hours", req["hours"])))
        else:
            say("Old copies are kept for %s. Change it with: sk keep 3d" % span(r.get("keep_hours")))
        db_keep_line(r)
    return 0


def cmd_protect(ctx, args):
    req = {"cmd": "protect", "path": os.path.abspath(os.path.expanduser(args.path))}
    if args.mode:
        req["mode"] = args.mode
    r = ask(ctx, req)
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        say("Now protecting %s." % req["path"])
    return 0


def cmd_forget(ctx, args):
    req = {"cmd": "forget", "path": os.path.abspath(os.path.expanduser(args.path))}
    r = ask(ctx, req)
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        say("No longer protecting %s." % req["path"])
    return 0


STOPPED_UNWATCH = "/var/lib/scriptkitty/unwatched-while-stopped"


def mounts_at(folder):
    """The mount table's rows for this folder, bottom first: (kind, source) of each."""
    rows = []
    try:
        with open("/proc/self/mountinfo") as f:
            for line in f:
                a = line.split()
                try:
                    i = a.index("-")
                    if a[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\") == folder:
                        rows.append((a[i + 1], a[i + 2]))
                except (ValueError, IndexError):
                    continue
    except OSError:
        pass
    return rows


def unwatch_stopped(ctx, path):
    """sk unwatch DISK while the service is stopped.  What still holds the disk then is the cover the service left
    on its store folder there (left on purpose: with nobody watching, it is what keeps the store from being
    deleted by its path).  Take it off, and leave a note so that the service does not pick the disk up again
    when it starts."""
    if os.geteuid() != 0:
        raise Stop(5, "Only the computer's administrator can do that (try it with sudo).")
    try:
        state = subprocess.run(["systemctl", "is-active", "scriptkitty"], capture_output=True, text=True,
                               timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        state = ""
    if state in ("active", "activating", "deactivating", "reloading"):
        raise Stop(4, "ScriptKitty is running but did not answer. Try again in a moment.")
    if path == "/":
        raise Stop(2, "/ is the disk the system runs from. It cannot be unmounted while the computer runs.")
    if not mounts_at(path):
        raise Stop(2, "%s is not the top folder of a mounted disk." % path)
    sp = os.path.join(path, ".scriptkitty")
    took = 0
    while took < 8 and mounts_at(sp)[-1:] == [("tmpfs", "scriptkitty")]:
        if subprocess.run(["umount", sp], capture_output=True).returncode != 0:
            break
        took += 1
    if mounts_at(sp)[-1:] == [("tmpfs", "scriptkitty")]:
        raise Stop(1, "ScriptKitty's cover on %s could not be taken off, so umount may still answer "
                      "\"target is busy\"." % sp)
    noted = True
    try:
        os.makedirs(os.path.dirname(STOPPED_UNWATCH), mode=0o755, exist_ok=True)
        fd = os.open(STOPPED_UNWATCH, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, (json.dumps(path) + "\n").encode())
        finally:
            os.close(fd)
    except OSError:
        noted = False
    cmd = "sudo sk keep " + shlex.quote(path)
    text = ("ScriptKitty is stopped, and %s. It can be unmounted or taken out now. "
            % ("its cover on %s is off: nothing of ScriptKitty's holds the disk" % path if took
               else "nothing of ScriptKitty's holds %s" % path))
    if noted:
        text += "When ScriptKitty starts again it will not keep this disk. To include it again: " + cmd
    else:
        text += ("That could not be written down, so ScriptKitty may keep this disk again when it starts, if the "
                 "disk is still mounted then.")
    if ctx.json:
        print(json.dumps({"ok": True, "mnt": path, "stopped": True, "covers": took, "noted": noted,
                          "watch_cmd": cmd, "say": text}))
    else:
        say(text)
    return 0


def cmd_watch(ctx, args):
    """sk keep DISK / sk letgo DISK (old names sk watch / sk unwatch): keep old versions on one more disk, or let go
    of one so it can be unmounted.  The service still knows them as "watch" and "unwatch"."""
    path = os.path.abspath(os.path.expanduser(args.path))
    op = "unwatch" if args.cmd in ("unwatch", "letgo") else "watch"
    try:
        r = ask(ctx, {"cmd": op, "path": path})
    except Stop as e:
        if op != "unwatch" or e.message != NOT_RUNNING:
            raise
        return unwatch_stopped(ctx, path)
    bad = refused(r)
    if bad:
        return bad
    if not ctx.json:
        say(str(r.get("say") or "Done."))
    return 0


def cmd_window(ctx, args):
    """Open the window with the cat (ui/, scriptkitty-a2's lane) as the calling user, detached."""
    if os.geteuid() == 0:
        raise Stop(2, "Run sk window without sudo.")
    w = os.path.join(os.path.dirname(os.path.realpath(__file__)), "ui", "window.py")
    if not os.path.isfile(w):
        w = "/usr/local/lib/scriptkitty/ui/window.py"
    if not os.path.isfile(w):
        raise Stop(1, "The window is not installed on this machine (no desktop was found at install). "
                      "Everything it shows is in sk and sk list.")
    # With no DISPLAY or WAYLAND_DISPLAY the window opens the user's browser on its own: start it anyway.
    subprocess.Popen(["/usr/bin/python3", w], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return 0


def low_sentence(d):
    """The sentence for a nearly full disk (decided 13 Nov): what ScriptKitty holds there, the one command
    that gives the room back, and what that costs."""
    dl, ol = int(d.get("deleted_bytes") or 0), int(d.get("older_bytes") or 0)
    if dl + ol <= 0:
        return "ScriptKitty is holding nothing there that takes room; other files fill it."
    what = [hsize(dl) + " of files that were deleted"] if dl else []
    what += [hsize(ol) + " of older versions of changed files"] if ol else []
    return "ScriptKitty is holding %s there; %s gives that room back, and %s can then no longer be put back." % (
        " and ".join(what), d.get("free_disk_cmd") or "sudo sk free --disk " + shlex.quote(str(d.get("mnt"))),
        "those files" if not ol else "they")


LOW_LINE_ON = [False]        # (not HINT: that name is the undo hint under sk list)


def low_hint():
    """After any other sk line: one sentence per nearly full disk.  On stderr, so piped output stays clean;
    quiet if the service cannot be asked."""
    try:
        r, _ = call({"cmd": "lowhint"}, 5.0)
    except Exception:
        return
    for d in (r.get("low") or []) if isinstance(r, dict) else []:
        warn(ERR("The disk at %s is nearly full (%s free). " % (d.get("mnt"), hsize(d.get("free_bytes"))) + low_sentence(d),
                 "yellow"))


def parse_size(text):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgt]?)b?\s*", str(text), re.I)
    if not m or float(m.group(1)) <= 0:
        raise Stop(2, "I did not understand the size %r. Try 500MB or 2GB." % text)
    return int(float(m.group(1)) * 1000 ** " kmgt".index(m.group(2).lower() or " "))


def cmd_free(ctx, args):
    if bool(args.path) == bool(args.disk):
        raise Stop(2, "Name a file or folder (sudo sk free /home/you/big-file), or a whole disk (sudo sk free --disk /mnt/disk).")
    if not args.disk:
        if args.oldest or args.yes:
            raise Stop(2, "--oldest and --yes go with --disk.")
        req = {"cmd": "free", "path": os.path.abspath(os.path.expanduser(args.path))}
        r = ask(ctx, req)
        bad = refused(r)
        if bad:
            return bad
        if not ctx.json:
            say("Let go of %s kept for %s. That freed %s. %s can no longer be brought back." % (
                plural(r.get("freed"), "old copy", "old copies"), req["path"], hsize(r.get("bytes")),
                "It" if r.get("freed") == 1 else "They"))
        return 0
    mnt = os.path.abspath(os.path.expanduser(args.disk))
    lim = parse_size(args.oldest) if args.oldest else None
    r = ask(ctx, {"cmd": "free", "path": mnt, "disk": True, "limit": lim, "dry": not args.yes})
    bad = refused(r)
    if bad or ctx.json:
        return bad or 0
    n = r.get("count") if r.get("dry") else r.get("freed")
    what = "%s (%s)" % (plural(n, "kept copy", "kept copies"), hsize(r.get("bytes")))
    a, b = (when_long(r["first"]), when_long(r["last"])) if r.get("first") else (None, None)
    span = "" if not a else (", kept %s" % a) if a == b else (", kept between %s and %s" % (a, b))
    k = int(r.get("deleted") or 0)
    dels = "" if not k else ("; it is a file that was deleted" if n == 1 else "; all are files that were deleted"
                             if k == n else "; %s of them %s deleted" % (num(k), "was" if k == 1 else "were"))
    if r.get("dry"):
        go = "sudo sk free --disk %s%s --yes" % (shlex.quote(mnt), (" --oldest " + shlex.quote(args.oldest)) if args.oldest else "")
        say("This would let go of %s on %s: %s%s%s." % (
            "the oldest things ScriptKitty keeps until about %s is given back" % hsize(lim) if lim
            else "every kept copy that takes room", mnt, what, span, dels))
        say(OUT("After that they can no longer be put back.", "bold") + " Nothing has been let go yet.")
        say("To do it: " + OUT(go, "bold"))
        return 0
    say("Let go of %s on %s%s%s. That gave back %s%s." % (
        what, mnt, span, dels, hsize(r.get("bytes")),
        "; the disk now has %s free" % hsize(r["free_bytes"]) if r.get("free_bytes") is not None else ""))
    say("They can no longer be put back.")
    return 0


def short_width():
    """Columns for the short view: the terminal's own (80 when piped), never wider than 80."""
    try:
        cols = shutil.get_terminal_size((80, 24)).columns if sys.stdout.isatty() else 80
    except (OSError, ValueError):
        cols = 80
    return max(30, min(80, cols))


def short_warnings(r, low):
    """The things a person must see even in the short view, one short line each (the full words are in sk status)."""
    w = []
    if not r.get("watching"):
        w.append(("red", "NOT keeping: changes may not be saved.", "Start it: sudo systemctl start scriptkitty"))
    off = [x for x in (r.get("not_kept") or []) if x.get("kind") in ("unwatched", "disk")]
    if off:
        w.append(("yellow", "%s not kept." % plural(len(off), "disk here is", "disks here are"), ""))
    for x in (r.get("not_kept") or []):
        if x.get("kind") in ("volume", "asked") and x.get("path"):
            w.append(("yellow", "Not kept: " + str(x["path"]) + ".", ""))
    for d in low or []:
        w.append(("red", "Disk %s nearly full (%s free)." % (d.get("mnt", "?"), hsize(d.get("free_bytes"))), ""))
    dbs = r.get("databases") if isinstance(r.get("databases"), dict) else {}
    if dbs.get("gap"):
        w.append(("red", "Database changes are NOT being recorded.", ""))
    for x in ((r.get("noroom") or {}).get("files") or [])[-1:]:
        w.append(("yellow", "No room to keep a copy of some files.", ""))
    held = r.get("held") or []
    if held or r.get("held_hidden"):
        n_ = len(held) + (r.get("held_hidden") or 0)
        w.append(("yellow", "%s held back: sk held" % plural(n_, "file is", "files are"), ""))
    if r.get("scanning"):
        w.append(("yellow", "Still getting to know your files.", ""))
    b = r.get("backlog") if isinstance(r.get("backlog"), dict) else {}
    if b.get("events_bytes") or b.get("settling") or b.get("opens_waiting"):
        w.append(("yellow", "Catching up on recent changes.", ""))
    if (r.get("unprotected") or []):
        w.append(("yellow", "Could not protect %s." % plural(len(r["unprotected"]), "file"), ""))
    return w


def short_rows(groups, st, width):
    """Two lines a change: number, when, what; then who and where.  Fits a 50-column terminal."""
    now = time.time()
    out = []
    for g in groups:
        bad = g.get("destructive") and not g.get("undone")
        what_text = what(g) + (" (undone)" if g.get("undone") else "")
        whn = when(g.get("t1") or g.get("t0"), now)
        no = str(g.get("id", "?"))
        room = max(10, width - len(no) - len(whn) - 6)
        out.append("%s  %s  %s" % (st(no.rjust(3), "pink", "bold"), st(whn, "dim"), st(clip(what_text, room), "red" if bad else "")))
        w_ = who(g) + (" (AI)" if is_ai(g) else "")
        lost = lost_note(g)
        tail = "   " + st(clip(w_, max(12, width // 2 - 4)), "cyan")
        left = width - 3 - min(len(w_), max(12, width // 2 - 4)) - 4
        if g.get("where") and left > 8:
            tail += st(" in " + clip(str(g["where"]), left - 4, left=True), "dim")
        out.append(tail)
        if lost:
            out.append("   " + st("! " + lost, "red", "bold"))
    return out


def cmd_default(ctx, args):
    """`sk`: the short picture. The cat, one line of state, what a person must see, the latest changes, and where
    the whole picture is (sk status). Everything it leaves out is in sk status."""
    if ctx.json:
        return cmd_status(ctx, args)
    r = ask(ctx, {"cmd": "status"})
    bad = refused(r)
    if bad:
        return bad
    st = OUT
    width = short_width()
    code = 0 if r.get("watching") else 1
    try:
        lr = call({"cmd": "list", "all": False, "limit": 5})[0]
        groups = sorted(lr.get("groups") or [], key=lambda g: (g.get("t0") or 0, g.get("id") or 0))[-5:]
    except Exception:
        groups = []
    recent = bool(groups) and time.time() - float(groups[-1].get("t1") or groups[-1].get("t0") or 0) <= 60
    mood = cat_mood(r, recent if r.get("watching") else False)
    low = []
    try:
        lh = call({"cmd": "lowhint"}, 5.0)[0]
        low = (lh.get("low") or []) if isinstance(lh, dict) else []
    except Exception:
        pass
    if r.get("watching"):
        headline(st, st("ScriptKitty is keeping old versions.", "green", "bold"), mood)
    else:
        headline(st, st("ScriptKitty is NOT keeping old versions.", "red", "bold"), mood)
    say_stopped(st, r, False)
    bits = []
    if r.get("oldest"):
        bits.append("Can go back to " + clock(r["oldest"]))
    if r.get("files"):
        bits.append(plural(r["files"], "file"))
    if bits:
        say(st(clip(" | ".join(bits), width), "dim"))
    warns = short_warnings(r, low)
    for colour, text, more in warns[:3]:
        say(st(clip(text, width), colour, "bold"))
        if more:
            say(st(clip(more, width), "dim"))
    if len(warns) > 3:
        say(st("...and %d more: sk status" % (len(warns) - 3), "yellow"))
    say()
    say(st("Latest changes", "bold"))
    if not groups:
        say("Nothing has changed yet.")
    else:
        rows = short_rows(groups[-(3 if warns else 4):], st, width)
        for line in rows:
            say(line)
    say()
    say(st("Full picture and every limit: sk status", "dim"))
    say(st("Undo: sk undo NUMBER   Back: sk back 10m", "dim"))
    return code


# ---------------------------------------------------------------- help and parsing

def help_text(st):
    lines = [
        st(CAT, "pink", "bold") + "  " + st("sk", "bold") + " - the undo button for your computer",
        "",
        "ScriptKitty quietly keeps old copies of what gets deleted or changed,",
        "so you can put things back, even after a mistake by you or an AI helper.",
        "(Tried with scripts only, never yet with a real AI helper.)",
        "Not every disk, place or kind of change is kept: sk status and DESIGN.md",
        "section 6 say which.",
        "",
        st("Examples", "lilac", "bold"),
        "  sk                  how things are, and the latest changes",
        "  sk list             the changes it saw lately, newest at the bottom",
        "  sk undo 12          put back what change number 12 did to your files",
        "  sk back 10m         put what was kept back like it was 10 minutes ago",
        "",
        st("More", "lilac", "bold"),
        "  sk undo --last      undo the most recent change",
        "  sk show 12          see which files change 12 touched",
        "  sk back 14:32       go back to a time today (also: 2h, 1d, m1234)",
        "                      (a file being written at that time is named and left; sk mark is more exact)",
        "  sk back 1h --only ~/project    go back, but only for one folder",
        "  sk back 1h --dry-run           what that go-back would do, file by file; changes nothing",
        "  sudo sk back --finish          finish a database go-back that was stopped half-way (sk status says so)",
        "  sk mark             save a bookmark in time; prints m1234 for sk back m1234",
        "  sk space            how much room the old copies take",
        "  sk keep 3d          keep old copies for 3 days",
        "  sk protect PATH     also protect a folder     sk forget PATH  stop doing that",
        "  sk held             files with no room for a copy, and changes waiting for room (sk release NUMBER lets one go)",
        "  sudo sk free PATH   let go, for good, of the old copies kept for a file or folder (frees room)",
        "  sudo sk free --disk DISK   the same for everything kept on a disk, oldest first: shows the cost,",
        "                      --yes does it, --oldest 500MB gives back only that much",
        "  sudo sk keep DISK   also keep old versions on a disk that is not kept by itself (a USB disk, one mounted by hand)",
        "  sudo sk letgo DISK  let go of a disk, so that it can be unmounted or taken out",
        "  sk wait             wait until ScriptKitty has caught up (for scripts)",
        "  sk window           open the window with the cat",
        "",
        "Add --json to any command to get the raw answer for scripts.",
    ]
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        if os.environ.get("SK_DEBUG"):
            warn(message)
        raise Stop(2, "I did not understand that. Here are some things to try: sk help")


def build_parser():
    p = Parser(prog="sk", add_help=False)
    sub = p.add_subparsers(dest="cmd", parser_class=Parser)
    sub.add_parser("status")
    a = sub.add_parser("list")
    a.add_argument("--all", action="store_true")
    a.add_argument("--since")
    a.add_argument("-n", type=int, default=30)
    a = sub.add_parser("show")
    a.add_argument("id")
    a.add_argument("-n", type=int, default=200)
    a = sub.add_parser("undo")
    a.add_argument("id", nargs="?")
    a.add_argument("--all", action="store_true")
    a.add_argument("--last", action="store_true")
    a = sub.add_parser("back")
    a.add_argument("time", nargs="?")
    a.add_argument("--only")
    a.add_argument("--finish", action="store_true")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--as-tried")      # the promise --dry-run printed: the go-back says where it did not keep it
    a.add_argument("--all", "-v", "--verbose", dest="all", action="store_true")   # every name, in every list
    a = sub.add_parser("wait")
    a.add_argument("--timeout", type=float, default=30.0)
    a.add_argument("--watching", action="store_true")
    sub.add_parser("mark")
    sub.add_parser("held")
    a = sub.add_parser("release")
    a.add_argument("id")
    sub.add_parser("space")
    a = sub.add_parser("keep")
    a.add_argument("time", nargs="?")
    a = sub.add_parser("protect")
    a.add_argument("path")
    a.add_argument("--mode", choices=["link", "copy"])
    a = sub.add_parser("forget")
    a.add_argument("path")
    a = sub.add_parser("free")
    a.add_argument("path", nargs="?")
    a.add_argument("--disk", metavar="MOUNT")
    a.add_argument("--oldest", metavar="SIZE")
    a.add_argument("--yes", action="store_true")
    for name in ("letgo", "watch", "unwatch"):      # watch and unwatch are the old names: they work, but are not in the help
        a = sub.add_parser(name)
        a.add_argument("path")
    sub.add_parser("window")
    return p


HANDLERS = {"status": cmd_status, "list": cmd_list, "show": cmd_show, "undo": cmd_undo,
            "back": cmd_back, "wait": cmd_wait, "mark": cmd_mark, "held": cmd_held,
            "release": cmd_release, "space": cmd_space, "keep": cmd_keep,
            "protect": cmd_protect, "forget": cmd_forget, "free": cmd_free,
            "watch": cmd_watch, "unwatch": cmd_watch, "letgo": cmd_watch, "window": cmd_window, None: cmd_default}


def run(argv):
    argv = list(argv)
    if argv and argv[0] == "cloud":
        here = os.path.join(os.path.dirname(os.path.realpath(__file__)), "cloud.py")
        os.execv(sys.executable, [sys.executable, here, "cli"] + argv[1:])
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    if argv and (argv[0] == "help" or any(a in ("-h", "--help") for a in argv)):
        say(help_text(OUT))
        return 0
    args = build_parser().parse_args(argv)
    if getattr(args, "n", 1) is not None and getattr(args, "n", 1) < 1:
        raise Stop(2, "The number after -n must be 1 or more.")
    SHOW_ALL[0] = bool(getattr(args, "all", False)) and args.cmd in ("back", "undo")
    LOW_LINE_ON[0] = not as_json and args.cmd not in (None, "status")   # those two say it in full already
    return HANDLERS[args.cmd](Ctx(as_json), args)


def main():
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except (AttributeError, ValueError):
        pass
    try:
        code = run(sys.argv[1:])
    except Stop as e:
        warn(ERR(e.message, "red"))
        code = e.code
    except KeyboardInterrupt:
        warn("Stopped.")
        code = 130
    except BrokenPipeError:
        code = 0
    except Exception:
        if os.environ.get("SK_DEBUG"):
            raise
        warn(ERR("Something went wrong inside sk. Try again, or run it with SK_DEBUG=1 to see more.", "red"))
        code = 1
    if LOW_LINE_ON[0]:
        try:
            sys.stdout.flush()
            low_hint()
        except Exception:
            pass
    try:
        sys.stdout.flush()
    except Exception:
        pass
    sys.exit(code)


if __name__ == "__main__":
    main()
