#!/usr/bin/env python3
"""The word "watch" (watch, watches, watched, watching, unwatch, watcher) is never in words a user reads.

Looks at: the string literals in skd/*.py and ui/*.py (not docstrings, not comments, not strings with no space
in them, which are identifiers and keys, not words; not what is passed to log()/journal()), the strings in
ui/web/*.js, the text of ui/web/*.html and site/*.html, ui/README.md, README.md, packaging/*.toml and packaging/win-installer/*.nsi.
Code identifiers, comments and docstrings may keep the word.
Usage: python3 check-no-watch.py [REPO]. The last line is "N ok, M FAIL". A control plants the word in a temp copy and
must see it caught."""
import ast, glob, os, re, shutil, sys, tempfile

WORD = re.compile(r'\b(un)?watch(es|ed|ing|er|ers)?\b', re.I)
LOGCALLS = {'log', '_log', 'journal', 'logging', 'debug', 'info', 'warning', 'error', 'exception'}


def py_hits(path):
    try:
        tree = ast.parse(open(path, encoding='utf-8').read())
    except (OSError, SyntaxError) as e:
        return [(0, 'cannot parse: %s' % e)]
    skip = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], 'value', None), ast.Constant):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', '')
            if name in LOGCALLS:
                for sub in ast.walk(n):
                    skip.add(id(sub))
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip \
                and re.search(r'\s', n.value.strip()) and WORD.search(n.value):
            out.append((n.lineno, n.value[:90]))
    return out


def js_hits(path):
    s = open(path, encoding='utf-8').read()
    s = re.sub(r'/\*.*?\*/', '', s, flags=re.S)
    out = []
    for i, line in enumerate(s.splitlines(), 1):
        for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', line):
            t = m.group(1) or m.group(2) or ''
            if re.search(r'\s', t.strip()) and WORD.search(t):
                out.append((i, t[:90]))
    return out


def html_hits(path):
    s = open(path, encoding='utf-8').read()
    s = re.sub(r'<!--.*?-->', '', s, flags=re.S)
    out = [(0, x) for x in js_hits_text(re.findall(r'<script[^>]*>(.*?)</script>', s, flags=re.S))]
    s = re.sub(r'<(script|style)[^>]*>.*?</\1>', '', s, flags=re.S | re.I)
    s = re.sub(r'<[^>]+>', ' ', s)
    for i, line in enumerate(s.splitlines(), 1):
        if WORD.search(line):
            out.append((i, line.strip()[:90]))
    return out


def js_hits_text(blocks):
    res = []
    for b in blocks:
        for line in b.splitlines():
            for m in re.finditer(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'', line):
                t = m.group(1) or m.group(2) or ''
                if re.search(r'\s', t.strip()) and WORD.search(t):
                    res.append(t[:90])
    return res


def md_hits(path):
    out = []
    for i, line in enumerate(open(path, encoding='utf-8').read().splitlines(), 1):
        # a code span that is one bare name (`watching`, `status.watching`) is a code identifier, not a word he reads
        l2 = re.sub(r'`[\w.\-\[\]]+`', '', line)
        if WORD.search(l2):
            out.append((i, line.strip()[:90]))
    return out


def plain_hits(path):
    out = []
    for i, line in enumerate(open(path, encoding='utf-8', errors='replace').read().splitlines(), 1):
        if line.lstrip().startswith(('#', ';', '!', '//')) and not line.lstrip().startswith('!define'):
            if path.endswith('.toml'):
                pass                       # a comment in a file he edits is read by him
            else:
                continue
        if WORD.search(line):
            out.append((i, line.strip()[:90]))
    return out


def scan(root):
    """-> list of (relative file, line, text)."""
    found = []
    def add(kind, files):
        for f in files:
            for ln, t in kind(f):
                found.append((os.path.relpath(f, root), ln, t))
    g = lambda pat: sorted(glob.glob(os.path.join(root, pat)))   # noqa: E731
    add(py_hits, g('skd/*.py') + g('ui/*.py'))
    add(js_hits, g('ui/web/*.js'))
    add(html_hits, g('ui/web/*.html') + g('site/*.html'))
    add(md_hits, g('README.md') + g('ui/README.md'))
    add(plain_hits, g('packaging/*.toml') + g('packaging/win-installer/*.nsi'))
    return found


def main():
    root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
    ok = fail = 0
    files = (glob.glob(root + '/skd/*.py') + glob.glob(root + '/ui/*.py') + glob.glob(root + '/ui/web/*') + glob.glob(root + '/site/*.html')
             + glob.glob(root + '/README.md') + glob.glob(root + '/ui/README.md') + glob.glob(root + '/packaging/win-installer/*.nsi'))
    if len(files) < 10:
        print('FAIL: found only %d files to look at: the checker is looking in the wrong place' % len(files))
        fail += 1
    else:
        ok += 1
    hits = scan(root)
    for f, ln, t in hits:
        print('FAIL %s:%s: %s' % (f, ln, t))
    fail += len(hits)
    if not hits:
        ok += 1
        print('ok: no "watch" word in %d files of user-facing text' % len(files))
    # the old commands still work, hidden: win and the Linux cli accept watch and unwatch, and list keep and letgo
    for f, need in (('skd/win.py', ["'keep'", "'letgo'", "'watch'", "'unwatch'"]), ('skd/cli.py', ['"letgo"', '"watch"', '"unwatch"'])):
        src = open(os.path.join(root, f), encoding='utf-8').read()
        for n in need:
            if n in src:
                ok += 1
            else:
                fail += 1
                print('FAIL %s: lost %s' % (f, n))
    # CONTROL: plant the word in a temp copy, one place per kind; each must be caught
    tmp = tempfile.mkdtemp()
    try:
        for d in ('skd', 'ui', 'packaging'):
            shutil.copytree(os.path.join(root, d), os.path.join(tmp, d), ignore=shutil.ignore_patterns('__pycache__', 'dev', 'looks', '*.ico', '*.png', '*.svg'))
        shutil.copy(os.path.join(root, 'README.md'), tmp)
        base = scan(tmp)
        with open(os.path.join(tmp, 'skd/win.py'), 'a') as f:
            f.write('\ndef _planted(self):\n    self.say("Now watching D:")\n    sys.exit("To watch it: sk watch D:")\n')
        with open(os.path.join(tmp, 'ui/web/notes.js'), 'a') as f:
            f.write('\nvar x = "ScriptKitty is not watching";\n')
        with open(os.path.join(tmp, 'README.md'), 'a') as f:
            f.write('\nrun `sudo sk unwatch DISK` to stop\n')
        with open(os.path.join(tmp, 'packaging/win-installer/ScriptKitty.nsi'), 'a') as f:
            f.write('!define X "it is watching"\n')
        planted = scan(tmp)
        got = {x[0] for x in planted} - {x[0] for x in base}
        for need in ('skd/win.py', 'ui/web/notes.js', 'README.md', 'packaging/win-installer/ScriptKitty.nsi'):
            if need in got:
                ok += 1
            else:
                fail += 1
                print('FAIL control: planted word in %s was not caught' % need)
        wins = [x for x in planted if x[0] == 'skd/win.py']
        if len(wins) >= 2:
            ok += 1
        else:
            fail += 1
            print('FAIL control: say() and sys.exit() strings in win.py not both caught (%d)' % len(wins))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('%d ok, %d FAIL' % (ok, fail))
    return 1 if fail else 0


if __name__ == '__main__':
    sys.exit(main())
