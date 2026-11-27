#!/usr/bin/env python3
"""check.py: the site's own fence. Exits 1 on any outside address, script, form, mail address, inline style,
or relative link to a file that is not in this folder.

    python3 site/check.py
"""
import html.parser, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The one outside address allowed: the public source repo, exactly, as an <a href>.
PUBLIC_REPO = "https://github.com/getscriptkitty/scriptkitty-source"
OUTSIDE = re.compile(r"(?i)\b(https?:|ftp:|mailto:|data:|javascript:)|(?<![:\w])//[\w.-]")
bad = []


class Links(html.parser.HTMLParser):
    def __init__(self, name):
        super().__init__()
        self.name = name

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "form", "iframe", "object", "embed", "style", "base"):
            bad.append("%s: <%s>" % (self.name, tag))
        if "style" in a:
            bad.append("%s: style attribute on <%s>" % (self.name, tag))
        for key in ("href", "src", "action", "srcset", "poster"):
            v = a.get(key)
            if v is None or v.startswith("#"):
                continue
            if tag == "a" and key == "href" and v == PUBLIC_REPO:
                continue
            if OUTSIDE.search(v):
                bad.append("%s: outside address %s=%r" % (self.name, key, v))
                continue
            target = os.path.normpath(os.path.join(HERE, v.split("#")[0].split("?")[0]))
            if not target.startswith(HERE) or not os.path.isfile(target):
                bad.append("%s: %s=%r points at nothing in site/" % (self.name, key, v))


pages = 0
for name in sorted(os.listdir(HERE)):
    path = os.path.join(HERE, name)
    if name.endswith((".html", ".css")) and not name.startswith("_"):
        text = open(path, encoding="utf-8").read()
        if name == "fonts.css":          # the one place data: is allowed: the fonts, inline, written by fonts/embed.py
            text = re.sub(r"url\(data:font/woff2;base64,[A-Za-z0-9+/=]+\)", "url(img/inline-font)", text)
        text = text.replace('<a href="%s">' % PUBLIC_REPO, "<a href=\"#public-repo\">")
        for m in OUTSIDE.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            bad.append("%s:%d: outside address %r" % (name, line, text[m.start():m.start() + 40]))
        if re.search(r"(?i)@import|url\(\s*['\"]?(?!img/)", text):
            bad.append("%s: @import or url() to something outside img/" % name)
        if name.endswith(".html"):
            pages += 1
            Links(name).feed(text)

for line in bad:
    print("FAIL", line)
print("%d pages, %d problems" % (pages, len(bad)))
sys.exit(1 if bad or not pages else 0)
