#!/usr/bin/env python3
"""Check that a web folder loads nothing from outside.

  python3 check_offline.py [DIR]      default DIR: web/ beside this script
  python3 check_offline.py --self-test

Exit 0 and "ok: N files, nothing loads from outside" when clean; otherwise
each finding is printed as file:line: what, and the exit code is 1.
"""
import os
import re
import sys
import tempfile

TEXT_EXT = {".html", ".css", ".js", ".svg", ".json", ".txt"}
PASS_UNREAD = {".png", ".woff2", ".ttf"}
NAMESPACES = (
    "http://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "http://www.w3.org/1999/xhtml",
)

I = re.IGNORECASE
SCHEME = r"(?:https?|wss?|ftp)://"
NET_CALL = r"(?:fetch\(|XMLHttpRequest|WebSocket\(|EventSource\(|sendBeacon\(|importScripts\()"

# (regex, message, only-for-extensions-or-None-for-all)
RULES = [
    (re.compile(r"http://", I), "http:// address", None),
    (re.compile(r"https://", I), "https:// address", None),
    (re.compile(r"ws://", I), "ws:// address", None),
    (re.compile(r"wss://", I), "wss:// address", None),
    (re.compile(r"ftp://", I), "ftp:// address", None),
    (re.compile(r"""["'(=]\s*//[A-Za-z0-9]""", I), "protocol-relative address", None),
    (re.compile(r"@import", I), "@import", None),
    (re.compile(r"""\b(?:%s)""" % NET_CALL + r""".*["'`]\s*(?:http|//)""", I),
     "network call with an outside address", None),
    (re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']?\s*(?://|[a-z][a-z0-9+.-]*:)""", I),
     "<script> with an outside src", None),
    (re.compile(r"""<(?:link|img|iframe|object|embed|video|audio|source)\b[^>]*\b(?:src|href|data|poster)\s*=\s*["']?\s*(?://|[a-z][a-z0-9+.-]*:)""", I),
     "tag with an absolute address", None),
    (re.compile(r"<base\b", I), "<base>", None),
    (re.compile(r"""<meta\b[^>]*http-equiv\s*=\s*["']?refresh""", I), "<meta refresh>", None),
    (re.compile(r"<iframe", I), "<iframe>", None),
    (re.compile(r"innerHTML", I), "innerHTML", None),
    (re.compile(r"outerHTML", I), "outerHTML", None),
    (re.compile(r"insertAdjacentHTML", I), "insertAdjacentHTML", None),
    (re.compile(r"document\.write", I), "document.write", None),
    (re.compile(r"\beval\(", I), "eval(", None),
    (re.compile(r"new\s+Function\(", I), "new Function(", None),
]
URL_RE = re.compile(r"""url\(\s*(["']?)\s*([^)"']*)""", I)


def check_line(line, ext):
    """Return a list of finding strings for one line."""
    for ns in NAMESPACES:
        line = line.replace(ns, "")
    out = []
    for rx, msg, _ in RULES:
        if rx.search(line):
            out.append(msg)
    for m in URL_RE.finditer(line):
        arg = m.group(2).strip()
        low = arg.lower()
        if low.startswith("data:"):
            if ext not in (".css", ".svg"):
                out.append("data: url outside css/svg")
        elif low.startswith("//") or re.match(r"[a-z][a-z0-9+.-]*:", low):
            out.append("url() to an outside address")
    return out


def scan(root):
    """Return (file_count, findings) for every file under root."""
    findings = []
    n = 0
    for dp, dn, fn in os.walk(root):
        dn.sort()
        for name in sorted(fn):
            path = os.path.join(dp, name)
            rel = os.path.relpath(path, root)
            n += 1
            ext = os.path.splitext(name)[1].lower()
            if ext in PASS_UNREAD:
                continue
            if ext not in TEXT_EXT:
                findings.append("%s: unknown type" % rel)
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    for what in check_line(line, ext):
                        findings.append("%s:%d: %s" % (rel, i, what))
    return n, findings


def self_test():
    clean = {
        "clean.html": '<link rel="stylesheet" href="app.css"><script src="app.js"></script>\n',
        "clean.svg": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><circle r="1"/></svg>\n',
        "clean.css": "a { background: url(looks/a.svg); } b { background: url(data:image/png;base64,AAAA); }\n",
        "clean.png": "not read",
    }
    dirty = {
        "d_http.html": '<a href="http://example.com/">x</a>\n',
        "d_wss.js": 'var s = "wss://example.com/s";\n',
        "d_protorel.html": '<script src="//cdn.example.com/x.js"></script>\n',
        "d_import.css": '@import "other.css";\n',
        "d_url.css": "a { background: url(https://example.com/a.png); }\n",
        "d_data.js": 'var u = "url(data:image/png;base64,AAAA)";\n',
        "d_fetch.js": "fetch('//example.com/x');\n",
        "d_iframe.html": '<iframe name="f"></iframe>\n',
        "d_base.html": '<base target="_blank">\n',
        "d_refresh.html": '<meta http-equiv="refresh" content="0">\n',
        "d_inner.js": "el.innerHTML = 'x';\n",
        "d_eval.js": "eval('1');\n",
        "d_newfunc.js": "var f = new Function('return 1');\n",
        "d_docwrite.js": "document.write('x');\n",
        "d_unknown.bin": "xx\n",
    }
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        for name, body in {**clean, **dirty}.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(body)
        _, findings = scan(tmp)
        flagged = {x.split(":")[0] for x in findings}
        for name in clean:
            good = name not in flagged
            ok = ok and good
            print("%s %s (clean, expected not flagged)" % ("PASS" if good else "FAIL", name))
        for name in dirty:
            good = name in flagged
            ok = ok and good
            print("%s %s (dirty, expected flagged)" % ("PASS" if good else "FAIL", name))
    print("self-test: %s" % ("all behave" if ok else "FAILED"))
    return 0 if ok else 1


def main(argv):
    if argv[1:2] == ["--self-test"]:
        return self_test()
    root = argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
    if not os.path.isdir(root):
        print("%s: not a folder" % root)
        return 1
    n, findings = scan(root)
    if findings:
        for x in findings:
            print(x)
        return 1
    print("ok: %d files, nothing loads from outside" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
