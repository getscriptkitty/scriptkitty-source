#!/usr/bin/env python3
"""Row 13 on a Mac: is the go-back's preview a dry run of that go-back?  The judge of real-dryrun.sh (a real Mac) and of
dryrun-standin.py (its control on the Pi's Mac stand-ins).  It reads only the files the driver wrote in DIR and says
"ok"/"FAIL" per check; the last line is "N ok, M FAIL"; exit 1 on any FAIL.

What the driver wrote (DIR/dryrun-*):
  h-before.txt      SHA-256 and path of every file of the project at the bookmark ("<sha>  <path>", shasum's form)
  h-wrecked.txt     the same after the wreck, before any preview
  h-preview.txt     the same after the three previews        h-back.txt   the same after the real go-back
  st-wrecked.json / st-preview.json   {"shelf": [kept-copy names for the project's inodes], "diary_project": [diary
                    line numbers that name a project path], "marks": [bookmark line numbers], "diary_lines": N,
                    "store": {"shelf": n, "now": n, "links": n}}   (the last two are logged, not judged: other
                    programs in the home write too)
  cli.txt, cli.rc   `sudo sk back mN --dry-run`        sock.json   the socket's `back` with `mark` and `dry`, as the person
  window.json       the window's own preview (api/preview with t = the bookmark's time), as the person
  back.txt, back.rc `sudo sk back mN`, the real go-back
  cases.json        {"plan": [paths the preview must put back], "not_restored": [paths it must say will not come back],
                    "left": [paths made after the bookmark], "untouched": [paths nothing touched]}
A plan row counts only when matched to the thing under test: its SHA-256 against the file's SHA-256 at the bookmark
(h-before) and against the file after the real go-back (h-back)."""
import json
import os
import re
import sys

D = sys.argv[1]
ok_n, fail_n = [0], [0]
out = []


def say(line):
    print(line)
    out.append(line)


def check(name, good, detail=""):
    say(("ok    " if good else "FAIL  ") + name + ((": " + detail) if detail else ""))
    (ok_n if good else fail_n)[0] += 1


def read(name):
    try:
        with open(os.path.join(D, "dryrun-" + name), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def hashes(name):
    t = read(name)
    if t is None:
        return None
    h = {}
    for line in t.splitlines():
        m = re.match(r"^([0-9a-f]{64}) [ *](.+)$", line)
        if m:
            h[m.group(2)] = m.group(1)
    return h


def js(name):
    t = read(name)
    if t is None:
        return None
    try:
        return json.loads(t.strip().splitlines()[-1]) if t.strip() else None
    except ValueError:
        return None


def rc(name):
    t = read(name)
    return int(t.strip()) if t and t.strip().lstrip("-").isdigit() else None


def base(paths):
    return sorted(os.path.basename(p.rstrip("/")) for p in paths)


def diff(a, b):
    return sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))


cases = js("cases.json") or {}
ROOT = (cases.get("root") or "/").rstrip("/") + "/"


def mine(paths):
    """the project's own paths: other programs change files in the same home meanwhile, and root's go-back covers them"""
    return {p for p in paths if isinstance(p, str) and p.startswith(ROOT)}


before, wrecked, prev, back = (hashes(n) for n in ("h-before.txt", "h-wrecked.txt", "h-preview.txt", "h-back.txt"))
stw, stp = js("st-wrecked.json"), js("st-preview.json")
sock, win = js("sock.json"), js("window.json")
cli, cli_rc = read("cli.txt"), rc("cli.rc")
backt, back_rc = read("back.txt"), rc("back.rc")
if None in (before, wrecked, prev, back) or not cases:
    check("the driver's files are there", False, "h-before %s, h-wrecked %s, h-preview %s, h-back %s, cases %s" % tuple(
        "yes" if x else "MISSING" for x in (before, wrecked, prev, back, cases)))
    say("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
    sys.exit(1)

# ---- 1. the previews wrote nothing
d = diff(wrecked, prev)
check("preview_wrote_no_file: every project file has the same SHA-256 after the three previews as before them (%d files)" % len(wrecked),
      not d, "%d differ: %s" % (len(d), base(d)[:6]))
if stw is None or stp is None:
    check("preview_left_the_store: shelf, diary and bookmarks before/after the previews were measured", False, "st-*.json missing")
else:
    check("preview_left_the_shelf: the kept copies of the project's files are the same names (%d)" % len(stw.get("shelf") or []),
          stw.get("shelf") == stp.get("shelf"), "before %d, after %d" % (len(stw.get("shelf") or []), len(stp.get("shelf") or [])))
    newp = sorted(set(stp.get("diary_project") or []) - set(stw.get("diary_project") or []))
    check("preview_wrote_no_diary_line_for_the_project: no new line names a project path", not newp, "new lines %s" % newp[:8])
    check("preview_took_no_bookmark: the bookmark list is the same (%d bookmarks)" % len(stw.get("marks") or []),
          stw.get("marks") == stp.get("marks"), "before %s, after %s" % ((stw.get("marks") or [])[-4:], (stp.get("marks") or [])[-4:]))
    say("----- measured, not judged (other programs write in the home too): diary lines %s -> %s; store shelf/now/links %s -> %s" % (
        stw.get("diary_lines"), stp.get("diary_lines"), stw.get("store"), stp.get("store")))

# ---- 2. the socket's answer, as the person: a plan
plan = sock.get("plan") if isinstance(sock, dict) and sock.get("dry") is True and isinstance(sock.get("plan"), list) else None
check("socket_is_a_dry_run: the service's answer to back+dry (as the person) is a plan, not a go-back",
      bool(plan), "answer: %s" % json.dumps(sock)[:300] if sock is not None else "no answer")
plan = plan or []
P = {x.get("path"): x for x in plan if isinstance(x, dict) and x.get("path") in mine([x.get("path")])}
NR = {x.get("path"): x.get("why") for x in ((sock or {}).get("not_restored") or []) if isinstance(x, dict)
      and x.get("path") in mine([x.get("path")])}
LEFT = set()
for x in (sock or {}).get("left") or []:
    if isinstance(x, dict) and x.get("kind") == "made":
        LEFT.update(mine(x.get("names") or []))
say("----- the socket's plan: %d rows, %d of them in the project (%s); not put back %d in the project; left %d" % (
    len(plan), len(P), ROOT, len(NR), len(LEFT)))

# ---- 3. the cases the driver made are where they belong
want_plan, want_nr, want_left = set(cases.get("plan") or []), set(cases.get("not_restored") or []), set(cases.get("left") or [])
check("plan_has_each_wrecked_file: %s" % ", ".join(base(want_plan)),
      bool(want_plan) and want_plan <= set(P) and all(P[p].get("after") == "file" for p in want_plan if p in P),
      "missing %s; plan %s" % (base(want_plan - set(P)), base(P)))
check("plan_says_what_will_not_come_back: %s" % ", ".join(base(want_nr) or ["(none asked)"]),
      want_nr <= set(NR) and not (want_nr & set(P)), "not_restored %s" % {os.path.basename(k): v for k, v in NR.items()})
check("plan_leaves_new_files: %s left as it is, not in the plan" % ", ".join(base(want_left) or ["(none)"]),
      want_left <= LEFT and not (want_left & set(P)), "left %s" % base(LEFT))
for p in sorted(want_plan & set(P)):
    say("----- plan %s: after=%s from=%s sha256=%s; at the bookmark %s" % (
        os.path.basename(p), P[p].get("after"), P[p].get("from"), (P[p].get("sha256") or "-")[:16], (before.get(p) or "-")[:16]))

# ---- 4. `sudo sk back mN --dry-run` says the same plan
if cli is None:
    check("cli_dry_run_is_the_plan", False, "no cli.txt")
else:
    cp = {k: v for k, v in re.findall(r"^put back: (.+?) \(from [^,)]*(?:, SHA-256 ([0-9a-f]{16}))?\)$", cli, re.M) if k in mine([k])}
    cn = mine(re.findall(r"^would NOT be put back: (.+?): ", cli, re.M))
    cl = mine(re.findall(r"^made after that time; would be left as it is: (.+)$", cli, re.M))
    shaok = all((cp.get(p) or "") == ((P[p].get("sha256") or "")[:16]) for p in P if p in cp)
    check("cli_dry_run_is_the_plan: rc 0, the same places put back (and SHA-256), not put back and left as the socket's",
          cli_rc == 0 and set(cp) == set(P) and shaok and cn == set(NR) and cl == LEFT and bool(P),
          "rc %s; put back %s vs %s; not %s vs %s; left %s vs %s; sha equal %s" % (
              cli_rc, base(cp), base(P), base(cn), base(NR), base(cl), base(LEFT), shaok))

# ---- 5. the window's preview (its own server, as the person) says the same plan
pre = (win or {}).get("preview") if isinstance(win, dict) else None
if not isinstance(pre, dict):
    check("window_preview_is_the_plan", False, "the window's answer: %s" % (json.dumps(win)[:300] if win is not None else "none"))
else:
    wp = {x.get("path"): x.get("sha256") for x in pre.get("plan") or [] if isinstance(x, dict) and x.get("path") in mine([x.get("path")])}
    wn = sorted(mine(x.get("path") for x in pre.get("not_put_back") or [] if isinstance(x, dict)))
    check("window_preview_is_the_plan: dry, the same places and SHA-256, the same not put back",
          pre.get("dry") is True and wp == {p: x.get("sha256") for p, x in P.items()} and wn == sorted(NR) and bool(P),
          "dry %s; plan %s; not put back %s; words: %s" % (pre.get("dry"), base(wp), base(wn),
                                                          [s.get("text") for s in pre.get("sentences") or [] if isinstance(s, dict)][:2]))
    for s in pre.get("sentences") or []:
        if isinstance(s, dict):
            say("----- window says: %s" % s.get("text"))

# ---- 6. the real go-back did what the preview said, file by file
say("----- the go-back: rc %s; %s" % (back_rc, " | ".join((backt or "").strip().splitlines()[-2:])))
wrong = []
for p, x in sorted(P.items()):
    want = x.get("sha256")
    if not want or back.get(p) != want or before.get(p) != want:
        wrong.append("%s: preview %s, after the go-back %s, at the bookmark %s" % (
            os.path.basename(p), (want or "-")[:12], (back.get(p) or "nothing")[:12], (before.get(p) or "nothing")[:12]))
check("go_back_kept_each_promise: every place in the plan holds the planned SHA-256 after the go-back, equal to its SHA-256 at the bookmark",
      bool(P) and not wrong, "%d planned, %d differ %s" % (len(P), len(wrong), wrong[:3]))
changed = diff(wrecked, back)
unplanned = [p for p in changed if p not in P]
check("go_back_did_nothing_unplanned: every file the go-back changed is in the plan (%d changed)" % len(changed),
      bool(P) and not unplanned, "not in the plan: %s" % base(unplanned))
kept_as = [p for p in list(NR) + sorted(LEFT) + list(cases.get("untouched") or []) if wrecked.get(p) != back.get(p)]
check("go_back_left_what_the_preview_said_it_would: the will-not-come-back, the new and the untouched files are unchanged",
      not kept_as, "changed: %s" % base(kept_as))
cnb = mine(re.findall(r"^could not put back: (.+?): ", backt or "", re.M))
check("go_back_could_not_put_back_the_same: its 'could not put back' list equals the preview's",
      cnb == set(NR), "go-back %s / preview %s" % (base(cnb), base(NR)))
say("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
