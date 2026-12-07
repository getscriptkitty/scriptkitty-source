#!/usr/bin/env python3
"""Count sentences agree with their number: 1 thing, 2 things; "1 of these was", "2 of these were" (round 6:
the Mac window's preview said "1 of these were made after that time").

Usage: python3 tests/words/check-count-agree.py [REPO]

STATIC: every string literal and f-string in skd/*.py and ui/words.py (the sentences a person reads come from these) is
searched for a number's place put straight before a plural word or a plural verb, whatever fills it: printf (%d, %s,
%r, %i, %(name)s), str.format ({}, {0}, {n:,}) and f-strings ({num(n)}):
  "%d things", "%s rows now there", "{} files", f"{n} of these old copies were", "%d of these were/need/are ...".
The expression that fills that place is found (the % tuple's item, the .format argument, the f-string's expression).
A guard must say 1 apart FOR THAT NUMBER: an if / conditional expression / the statement itself compares it (or a part
of it: num(n) -> n) with 1 or 2, or hands it to a helper that says 1 apart (plural(n, ...)), or tests a name the
function set from such a comparison (one = n == 1 ... "s" if one else "").  An "== 1" about some other number does
not count.  Otherwise it is in ALLOWED below, tied to its expression, with the reason it is never wrong.
Lines that go only to the service's own log (log(...), trace(...)) are not read by a person and are not searched.
The scanner is first run on small sources it must find and must leave (MUST_FIND, MUST_LEAVE).
BEHAVIOUR: the helpers the fixes use are called with 1 and with 2 and their words read (mac.made_after_words,
mac.old_copies_say, pgtrash._rows, win._n_copies, words.back_plan with a Mac engine's "left" line of 1 file), and,
round 8, pgtrash._plain, adapters._db_report, the `sk` short picture and a card's admin-only note with 1 and 2.
CONTROL: the parent 7c929b9 fails the static scan (21 sentences without a guard) and the behaviour checks (the helpers
are not there): tests/count-agree-control-20261123.txt.  Round 8: the parent 94c90fe fails the wider scan (5: the %s
"1 rows now there" x3, "1 files", an f-string "1 of these old copies were") and the 4 new behaviour checks:
tests/count-agree-control2-20261123.txt."""
import ast, glob, importlib, os, re, sys

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
WORD = r"(?!(?:of|in|at|on|to|for|from|the|a|an|and|or|by|with)\b)(?:[a-z][a-z'-]* )?(?:more )?[a-z][a-z'-]*[a-z]s\b"
VERB = (r"of (?:these|those|them|our|their|the|its|ScriptKitty's|macOS's|Windows'|your)\b[^.;:()]*?"
        r"\b(?:were|are|need|have|went|stay|do)\b")
PCT = re.compile(r"%(?:\(([^)]*)\))?[-+ #0]*\d*(?:\.\d+)?([dsri%])")      # printf: %d %s %r %i %(name)s (%% skipped)
FMT = re.compile(r"\{([^{}!:]*)(?:![rsa])?(?::[^{}]*)?\}")                 # str.format: {} {0} {n} {n:,}
NOT_PLURAL = {"is", "was", "has", "its", "this", "as", "us", "yes", "plus", "less", "bytes", "ms", "seconds", "puts",
              "removes", "keeps", "exists", "gives", "goes", "takes", "carries", "says", "means", "does", "needs",
              "holds", "stays", "works", "makes", "starts", "runs", "sees", "gets", "comes", "looks", "shows"}
CMP = r"\s*(?:==|!=|<=|>=|<|>)\s*[12]\b"
HELPERS = r"(?:plural|plural_n|_n_copies|_rows|made_after_words|old_copies_say)\(\s*"
SKIP_CALLS = {"num", "int", "str", "format", "to_int", "len"}
# (file, text found, the expression that fills the number's place, or "not found"): why it is never wrong.  Tied to
# that expression, so a new sentence with the same words and a real count is still read.
ALLOWED = {
    ("skd/mac.py", "%d old copies", "not found"): "OLD_COPIES_SAY is used only by old_copies_say(n), which says 1 apart "
                                                  "(OLD_COPY_SAY_ONE)",
    ("skd/cli.py", "%s names", 'r.get("mark")'): "'a go-back to m%s names it': %s is the bookmark's number and "
                                                "'names' is a verb, not a count",
    ("skd/adapters.py", "%s files", "name"): "'container %s files': %s is the container's name, not a count",
    ("skd/pgtrash.py", "%s rows", 'format(n, ",")'): "'too big to check its rows (%s rows ...)': said only when n > "
                                                    "HASH_MAX_ROWS, far over 1",
    ("skd/pgtrash.py", "%s rows", 'format(HASH_MAX_ROWS, ",")'): "'the limit is %s rows': that constant, far over 1",
    ("skd/cli.py", "{h:g} hours", "h"): "the last line of a span's words: h is not a whole number there (whole hours go "
                                        "to plural(round(h), 'hour') just above), so it is never 1",
    ("ui/words.py", "{h:g} hours", "h"): "the same span words as skd/cli.py: h is not a whole number there, never 1",
    ("ui/words.py", "%s changes", "v"): "'Some %s changes before ...': %s is a disk's name, not a count",
    ("skd/win.py", "%d files", "n_lost"): "Cli._name_losses: a folder's count entry is made only for 2 or more files; "
                                          "1 goes on its own line",
    ("skd/mac.py", "%d files", "n_lost"): "name_losses: the same, 2 or more only",
    ("skd/win.py", "%d files", "counted[x['path']]"): "matches the count entry above (counted: 2 or more only)",
    ("skd/win.py", "%d files", "counted[x[0]]"): "matches the count entry above (counted: 2 or more only)",
    ("skd/win.py", "%d files", "counted[p]"): "matches the count entry above (counted: 2 or more only)",
    ("skd/win.py", "%d names", "self.LOSS_WALK_MAX"): "a constant, 500,000",
    ("skd/mac.py", "%d names", "LOSS_WALK_MAX"): "a constant, 500,000",
    ("skd/mac.py", "%d files", "len(ys)"): "the per-folder 'already gone at that time ... %d files under %s' line: a "
                                           "folder with 1 file goes to its own line (one()) just above, so 2 or more",
    ("skd/win.py", "%d files", "len(ys)"): "Cli's per-folder 'already gone at that time ... %d files under %s' line: "
                                           "the same, 1 file goes to its own line just above, so 2 or more",
}
ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def plural_after(rest):
    """rest is the text right after a number's place: is it ' <plural word>' or ' of these were ...'?  The words, or None."""
    m = re.match(r" (?:" + VERB + r")", rest)
    if m:
        return m.group(0).strip()
    m = re.match(r" " + WORD, rest)
    if m and m.group(0).split()[-1] not in NOT_PLURAL:
        return m.group(0).strip()
    return None


def holes(node, src, parents):
    """Every place a number is put into this literal, before a plural word: [(text found, the expression that fills
    it, or None when it is not found)].  printf (%d %s %r %i, by position or %(name)s), str.format ({} {0} {name})
    and f-strings ({expr})."""
    out = []
    if isinstance(node, ast.JoinedStr):
        vs = node.values
        for i, v in enumerate(vs[:-1]):
            if isinstance(v, ast.FormattedValue) and isinstance(vs[i + 1], ast.Constant) and isinstance(vs[i + 1].value, str):
                w = plural_after(vs[i + 1].value)
                if w:
                    spec = ""
                    if v.format_spec is not None:
                        spec = ":" + "".join(c.value for c in v.format_spec.values if isinstance(c, ast.Constant))
                    out.append(("{%s%s} %s" % (ast.get_source_segment(src, v.value), spec, w), v.value))
        return out
    s = node.value
    # the % or .format this literal feeds: climb through conditional expressions ("%d thing" if .. else "%d things") % n
    a, user = node, None
    while a in parents:
        p = parents[a]
        if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Mod) and p.left is a:
            user = ("pct", p.right)
            break
        if isinstance(p, ast.Attribute) and p.attr == "format" and p.value is a and isinstance(parents.get(p), ast.Call):
            user = ("fmt", parents[p])
            break
        if isinstance(p, ast.IfExp) and a is not p.test:
            a = p
            continue
        break
    if user is None or user[0] == "pct":
        right = user[1] if user else None
        k = 0
        for m in PCT.finditer(s):
            if m.group(2) == "%":
                continue
            w = plural_after(s[m.end():])
            if w:
                e = None
                if right is not None:
                    if m.group(1) is not None:
                        if isinstance(right, ast.Dict):
                            for kk, vv in zip(right.keys, right.values):
                                if isinstance(kk, ast.Constant) and kk.value == m.group(1):
                                    e = vv
                    elif isinstance(right, ast.Tuple):
                        e = right.elts[k] if k < len(right.elts) else None
                    elif k == 0:
                        e = right
                out.append((m.group(0) + " " + w, e))
            k += 1
    if user is not None and user[0] == "fmt":
        call = user[1]
        auto = 0
        for m in FMT.finditer(s):
            name = m.group(1).strip()
            e = None
            if name == "":
                idx, auto = auto, auto + 1
                e = call.args[idx] if idx < len(call.args) else None
            elif name.isdigit():
                e = call.args[int(name)] if int(name) < len(call.args) else None
            else:
                e = next((kw.value for kw in call.keywords if kw.arg == name), None)
            w = plural_after(s[m.end():])
            if w:
                out.append((m.group(0) + " " + w, e))
    return out


def tied(e, guards, src, fn):
    """Does a guard say 1 apart for THIS number?  A guard ties when it compares with 1 or 2 the expression that fills
    the place or a part of it (num(n) -> n; num(d["waiting"]) -> d["waiting"]; len(xs) -> len(xs), xs), passes it to a
    helper that says 1 apart (plural(n, ...)), or tests a name the function set from such a comparison
    (one = n_sudo == 1 ... "s" if one else "").  An '== 1' about some other number does not tie."""
    if e is None:
        return False
    cands = set()
    for x in ast.walk(e):
        if isinstance(x, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)):
            t = ast.get_source_segment(src, x)
            if t and not (isinstance(x, ast.Name) and x.id in SKIP_CALLS):
                cands.add(t)
    if not cands:
        return False
    pats = []
    for c in sorted(cands):
        q = re.escape(c)
        pats += [r"(?<![\w.\]'\"])" + q + CMP, r"\b[12]\s*(?:==|!=|<=|>=|<|>)\s*" + q + r"(?![\w.\[(])",
                 HELPERS + q + r"\s*[,)]"]
    rx = re.compile("|".join(pats))
    names = set()
    if fn is not None:
        for x in ast.walk(fn):
            if isinstance(x, ast.Assign) and len(x.targets) == 1 and isinstance(x.targets[0], ast.Name) \
                    and rx.search(ast.get_source_segment(src, x.value) or ""):
                names.add(x.targets[0].id)
    nrx = None
    if names:
        alt = "|".join(sorted(re.escape(n) for n in names))
        nrx = re.compile(r"\b(?:if|not|and|or)\s+(?:%s)\b|^\s*(?:not\s+)?(?:%s)\s*$" % (alt, alt))
    return any(rx.search(g) or (nrx is not None and nrx.search(g)) for g in guards)


def scan():
    bad = []
    files = sorted(glob.glob(os.path.join(R, "skd", "*.py"))) + [os.path.join(R, "ui", "words.py")]
    for f in files:
        bad += scan_src(os.path.relpath(f, R), open(f, encoding="utf-8").read())
    return bad


def scan_src(rel, src):
    bad = []
    if True:
        tree = ast.parse(src)
        parents = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                parents[c] = n
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                if isinstance(parents.get(n), (ast.JoinedStr, ast.FormattedValue)):
                    continue                  # read as part of its f-string
            elif not isinstance(n, ast.JoinedStr):
                continue
            hits = holes(n, src, parents)
            if not hits:
                continue
            a, inlog, guards, fn, stmt = n, False, [], None, None
            while a in parents:
                a = parents[a]
                if isinstance(a, ast.Call) and getattr(a.func, "id", getattr(a.func, "attr", "")) in ("log", "trace"):
                    inlog = True
                if isinstance(a, ast.IfExp):
                    guards.append(ast.get_source_segment(src, a.test) or "")
                if isinstance(a, ast.stmt) and stmt is None:
                    stmt = a
                    guards.append(ast.get_source_segment(src, a) or "")
                if isinstance(a, (ast.If, ast.While)):
                    guards.append(ast.get_source_segment(src, a.test) or "")
                if isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
                    fn = a if isinstance(a, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
                    break
            if inlog:
                continue
            for h, e in hits:
                es = ast.get_source_segment(src, e) if e is not None else "not found"
                if (rel, h, es) in ALLOWED or (rel, h.split(" ")[0] + " " + h.split(" ")[-1], es) in ALLOWED:
                    continue
                if tied(e, guards, src, fn):
                    continue
                bad.append("%s:%d %r (its number: %s)" % (rel, n.lineno, h, es))
    return bad


# The scanner on small sources first: what it must find, and what it must leave (a guard about another number does
# not count; %s, %r, %(name)s, {} .format and f-strings are read like %d).
MUST_FIND = [
    'say("  %s.%s: %s, %s rows now there." % (db, t, act, t_rows))',
    'say("%s files" % num(n))',
    'say("%r files" % n)',
    'say("%(n)s files" % {"n": n})',
    'say("{} files".format(n))',
    'say("{n:,} files".format(n=n))',
    'say(f"{num(n)} files kept")',
    'say(f"{n} of these old copies were kept")',
    'say("%s rows" % n if m == 1 else "")',
    'if k == 1:\n    say("%s rows" % n)',
    'def f(n, k):\n    one = k == 1\n    say("%s files%s" % (n, "" if one else "!"))',
    'say("%d things; it" % n, len(xs) == 1)',
]
MUST_LEAVE = [
    'say("1 row" if n == 1 else "%s rows" % n)',
    'say(("1 file" if r["files"] == 1 else "%s files") % num(r["files"]))',
    'if n == 1:\n    say("one")\nelse:\n    say("%s files" % num(n))',
    'say("%s" % plural(n, "file"))',
    'def f(n):\n    one = n == 1\n    say("%s of these need%s" % (num(n), "s" if one else ""))',
    'say("%s keeps it" % name)',
    'say("Some %s goes" % v)',
    'log("%s files" % n)',
    'say("%d things" % len(xs) if len(xs) > 1 else "1 thing")',
]
for snip in MUST_FIND:
    check("scanner finds: " + snip.replace("\n", " | "), bool(scan_src("x.py", snip)))
for snip in MUST_LEAVE:
    got = scan_src("x.py", snip)
    check("scanner leaves: " + snip.replace("\n", " | "), not got, "; ".join(got))

bad = scan()
check("static: every count sentence in skd/*.py and ui/words.py says 1 apart (or is allowed with its reason)", not bad,
      "%d without: %s" % (len(bad), "; ".join(bad)))

sys.path[:0] = [os.path.join(R, "skd"), os.path.join(R, "ui")]
sys.dont_write_bytecode = True


def mod(name):
    try:
        return importlib.import_module(name)
    except Exception as e:          # noqa: BLE001
        print("note: %s does not import here: %s" % (name, e))
        return None


mac, pgtrash, win, words = mod("mac"), mod("pgtrash"), mod("win"), mod("words")
f = getattr(mac, "made_after_words", None)
check("mac.made_after_words: 1 -> \"1 of these was made after that time ... does not remove it.\"; 2 -> \"2 of these were ... them.\"",
      bool(f) and f(1).startswith("1 of these was made after that time.") and f(1).endswith("does not remove it.")
      and f(2).startswith("2 of these were made after that time.") and f(2).endswith("does not remove them."),
      (repr(f(1)) + " / " + repr(f(2))) if f else "not there")
f = getattr(mac, "old_copies_say", None)
check("mac.old_copies_say: 1 -> \"1 old copy was kept ... put it back\"; 3 -> \"3 old copies were kept ... put them back\"",
      bool(f) and f(1).startswith("1 old copy was kept") and "put it back" in f(1)
      and f(3).startswith("3 old copies were kept") and "put them back" in f(3), (repr(f(1))[:80]) if f else "not there")
f = getattr(pgtrash, "_rows", None)
check("pgtrash._rows: 1 row, 2 rows", bool(f) and f(1) == "1 row" and f(2) == "2 rows", "" if f else "not there")
f = getattr(win, "_n_copies", None)
check("win._n_copies: 1 copy, 3 copies, 1 shadow copy", bool(f) and f(1) == "1 copy" and f(3) == "3 copies"
      and f(1, "shadow copy", "shadow copies") == "1 shadow copy", "" if f else "not there")
f = getattr(mac, "made_after_words", None)
if words is not None and f:
    bp = words.back_plan({"dry": True, "plan": [{"path": "/Users/a/x", "after": "file", "sha256": "0" * 64}],
                          "left": [{"kind": "made", "count": 1, "names": ["/Users/a/n"], "say": f(1)}]}, 0)
    said = " ".join(s["text"] for s in bp["sentences"])
    check("window preview (words.back_plan) with the Mac's line for 1 file made after the time: \"1 of these was made\"",
          "1 of these was made after that time" in said and "1 of these were" not in said, said[:200])
else:
    check("window preview (words.back_plan) with the Mac's line for 1 file made after the time", False, "mac.made_after_words not there")
# Round 8: the %s count sentences the %d-only scan missed, said with 1 (and 2).
adapters, cli = mod("adapters"), mod("cli")
if pgtrash is not None:
    def _plain_with(n):
        return pgtrash._plain({"tables": [{"database": "shop", "table": "public.t", "action": "rows restored", "rows": n,
                                           "seconds": 0}], "seconds": 1, "rebuild_seconds": 0, "messages": [],
                               "bytes_held": 0}, "shop")
    p1, p2 = _plain_with(1), _plain_with(2)
    check("pgtrash._plain (the database undo's report): \"1 row now there\", \"2 rows now there\"",
          "rows restored, 1 row now there." in p1 and "1 rows" not in p1 and "rows restored, 2 rows now there." in p2,
          p1.splitlines()[1] + " / " + p2.splitlines()[1])
if adapters is not None:
    import json as _json
    r2 = {"steps": [], "not_restored": []}
    adapters._db_report(0, _json.dumps({"tables": [{"database": "shop", "table": "t", "rows": 1},
                                                   {"database": "shop", "table": "u", "rows": 1, "unchecked": "x"},
                                                   {"database": "shop", "table": "v", "rows": 2}]}), "", r2, "db")
    st = " | ".join(r2["steps"])
    check("adapters._db_report (the go-back's steps): \"restored ... (1 row now there)\", \"put back ... (1 row now there; ...\", "
          "\"(2 rows now there)\"", "restored shop.t in database shop (1 row now there)" in st
          and "put back shop.u in database shop (1 row now there;" in st and "(2 rows now there)" in st and "1 rows" not in st, st)
if cli is not None:
    import contextlib as _cl, io as _io, types as _ty

    def _short_picture(files):
        cli.ask = lambda ctx, req, timeout=600.0: {"ok": True, "watching": True, "files": files}
        cli.call = lambda req, timeout=600.0: ({}, None)
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            cli.OUT = cli.Style(buf)
            try:
                cli.cmd_default(_ty.SimpleNamespace(json=False), _ty.SimpleNamespace())
            except SystemExit:
                pass
        return buf.getvalue()
    s1, s2 = _short_picture(1), _short_picture(2)
    check("cli `sk` (the short picture): \"1 file\", \"2 files\"", "\n1 file\n" in s1 and "1 files" not in s1
          and "\n2 files\n" in s2, repr(s1[:120]) + " / " + repr(s2[:120]))
if words is not None:
    def _admin_note(n):
        g = {"id": 5, "t0": 1.0, "t1": 2.0, "counts": {"change": 3}, "admin_only": n, "where": "", "n": 3, "paths": []}
        return " ".join(x["text"] for x in words.line(g, now=10.0).get("notes", []))
    a1, a2 = _admin_note(1), _admin_note(2)
    check("words.line (a change's card): \"1 of these old copies was kept ... put it back\"; 2 -> \"were ... put them back\"",
          "1 of these old copies was kept" in a1 and "put it back" in a1 and "2 of these old copies were kept" in a2
          and "put them back" in a2, a1[:110] + " / " + a2[:110])
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
