#!/usr/bin/env python3
"""check.py: the site's own fence. Exits 1 on any outside address, script, form, mail address, inline style,
or relative link to a file that is not in this folder.

The game in play/ is fenced too. play/ holds only its page, its style and its script. Its page may load one
script, game.js, as <script src="game.js"></script> with nothing inside; no other page may hold a script.
game.js may name no outside address and use nothing that reaches the network or the disk. The rows at the end
feed made-up changes through the same fence and fail the run if one gets through.

    python3 site/check.py
"""
import html.parser, os, posixpath, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The one outside address allowed: the public source repo, exactly, as an <a href>.
PUBLIC_REPO = "https://github.com/getscriptkitty/scriptkitty-source"
OUTSIDE = re.compile(r"(?i)\b(https?:|ftp:|mailto:|data:|javascript:)|(?<![:\w])//[\w.-]")
# The one script allowed: the game's own file, loaded once by the game's own page.
SCRIPT_OK = {"play/index.html": "game.js"}
PLAY_FILES = {"play/index.html", "play/play.css", "play/game.js"}
# In game.js: anything that could reach past the page.
NET = re.compile(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts|Worker|eval|Function|import|"
                 r"postMessage|open)\s*\(|\b(localStorage|sessionStorage|indexedDB|cookie|serviceWorker|RTCPeerConnection)\b")


class Links(html.parser.HTMLParser):
    def __init__(self, name, have, bad):
        super().__init__()
        self.name, self.have, self.bad = name, have, bad
        self.scripts, self.in_script = 0, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script":
            self.scripts += 1
            self.in_script = True
            if not (self.name in SCRIPT_OK and a == {"src": SCRIPT_OK[self.name]} and self.scripts == 1):
                self.bad.append("%s: <script %s> (only play/index.html may load game.js, once)"
                                % (self.name, " ".join("%s=%r" % kv for kv in attrs)))
        elif tag in ("form", "iframe", "object", "embed", "style", "base"):
            self.bad.append("%s: <%s>" % (self.name, tag))
        if "style" in a:
            self.bad.append("%s: style attribute on <%s>" % (self.name, tag))
        for key in ("href", "src", "action", "srcset", "poster"):
            v = a.get(key)
            if v is None or v.startswith("#"):
                continue
            if tag == "a" and key == "href" and v == PUBLIC_REPO:
                continue
            if OUTSIDE.search(v):
                self.bad.append("%s: outside address %s=%r" % (self.name, key, v))
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(self.name), v.split("#")[0].split("?")[0]))
            if v.startswith("/") or target.startswith("..") or target not in self.have:
                self.bad.append("%s: %s=%r points at nothing in site/" % (self.name, key, v))

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_script and data.strip():
            self.bad.append("%s: code inside <script>" % self.name)


def read_by_fence(rel):
    if "/" not in rel:
        return rel.endswith((".html", ".css")) and not rel.startswith("_")
    return rel.startswith("play/") and "/" not in rel[len("play/"):]


def site_files(root):
    """Every file under root by its path from root, and the text of each file the fence reads."""
    have, text = set(), {}
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for n in names:
            rel = os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/")
            have.add(rel)
            if read_by_fence(rel):
                text[rel] = open(os.path.join(d, n), encoding="utf-8", errors="replace").read()
    return have, text


def at(body, m):
    return body.count("\n", 0, m.start()) + 1


def fence(have, text):
    """(pages, problems) for a site given as its file paths and the texts the fence reads."""
    bad, pages = [], 0
    for name in sorted(text):
        body = text[name]
        if name.startswith("play/") and name not in PLAY_FILES:
            bad.append("%s: play/ holds only %s" % (name, ", ".join(sorted(PLAY_FILES))))
            continue
        if name.endswith(".js"):
            for m in OUTSIDE.finditer(body):
                bad.append("%s:%d: outside address %r" % (name, at(body, m), body[m.start():m.start() + 40]))
            for m in NET.finditer(body):
                bad.append("%s:%d: reaches past the page %r" % (name, at(body, m), m.group(0)))
            continue
        if name == "fonts.css":          # the one place data: is allowed: the fonts, inline, written by fonts/embed.py
            body = re.sub(r"url\(data:font/woff2;base64,[A-Za-z0-9+/=]+\)", "url(img/inline-font)", body)
        body = body.replace('<a href="%s">' % PUBLIC_REPO, "<a href=\"#public-repo\">")
        for m in OUTSIDE.finditer(body):
            bad.append("%s:%d: outside address %r" % (name, at(body, m), body[m.start():m.start() + 40]))
        if re.search(r"(?i)@import|url\(\s*['\"]?(?!img/)", body):
            bad.append("%s: @import or url() to something outside img/" % name)
        if name.endswith(".html"):
            pages += 1
            Links(name, have, bad).feed(body)
    return pages, bad


GAME_PAGE = '<!doctype html><title>t</title><link rel="stylesheet" href="play.css"><script src="game.js"></script>\n'
# Made-up changes laid over the real site: (row, files changed, passes). Each one that should fail must be
# caught on the file it changed.
ROWS = [
    ("r_real_site_passes", {}, True),
    ("r_play_page_alone_passes", {"play/index.html": GAME_PAGE}, True),
    ("r_play_second_script", {"play/index.html": GAME_PAGE + '<script src="game.js"></script>\n'}, False),
    ("r_play_other_script", {"play/index.html": GAME_PAGE.replace("game.js", "play.css")}, False),
    ("r_play_inline_script", {"play/index.html": GAME_PAGE + "<script>var a = 1;</script>\n"}, False),
    ("r_play_code_in_allowed_tag", {"play/index.html": GAME_PAGE.replace("></script>", ">var a = 1;</script>")}, False),
    ("r_play_outside_script", {"play/index.html": GAME_PAGE + '<script src="https://cdn.example.com/x.js"></script>\n'}, False),
    ("r_play_script_attrs", {"play/index.html": GAME_PAGE.replace("<script src", '<script type="module" src')}, False),
    ("r_top_page_script", {"index.html": '<!doctype html><title>t</title><script src="play/game.js"></script>\n'}, False),
    ("r_play_extra_file", {"play/more.js": "var a = 1;\n"}, False),
    ("r_game_fetch", {"play/game.js": 'fetch("x");\n'}, False),
    ("r_game_outside_address", {"play/game.js": 'var u = "https://example.com/";\n'}, False),
    ("r_game_storage", {"play/game.js": 'localStorage.setItem("a", "1");\n'}, False),
]


def rows(have, text):
    out = []
    for row, change, passes in ROWS:
        h, t = set(have), dict(text)
        for k, v in change.items():
            h.add(k)
            t[k] = v
        b = fence(h, t)[1]
        caught = [x for x in b if any(x.startswith(k + ":") for k in change)]
        if passes and b:
            out.append("row %s: should pass, got: %s" % (row, b[0]))
        if not passes and not caught:
            out.append("row %s: the fence let it through" % row)
    return out


have, text = site_files(HERE)
pages, bad = fence(have, text)
bad += rows(have, text)
for line in bad:
    print("FAIL", line)
print("%d pages, %d problems, %d rows" % (pages, len(bad), len(ROWS)))
sys.exit(1 if bad or not pages else 0)
