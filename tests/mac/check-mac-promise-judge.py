#!/usr/bin/env python3
"""The judge of the real Mac's promise rounds (tests/mac/real/promise-judge.py) against run 23's own files and plants made
from them (run 24).

Run 23's W1: the window's preview said over.txt "would NOT be put back" (A2 had left it so), and after over.txt was written
the go-back said "over.txt changed at 16:19:35, after the preview; it was not put back, as the preview said." - the right
words for that preview.  The judge expected "the go-back put it back as the preview said ..." whatever the preview said,
and read w1_names_over and w1_names_nothing_else as FAIL.  Now it expects the form for what that preview said.
Run 24 adds the m6 / temp-name / first-look checks read from promise-m6.txt.

Usage: check-mac-promise-judge.py [JUDGE]   (JUDGE defaults to this tree's tests/mac/real/promise-judge.py)
Checks:
  run23_w1_over_as_said        on run 23's files: w1_names_over and w1_names_nothing_else ok; the only FAILs are the three
                               *_files_as_at_the_bookmark rounds that miss over.txt (row m6's data loss, which stays a FAIL)
  planted_put_back_form_ok     run 23 with W1's preview planning over.txt and the go-back saying "put it back as the
                               preview said": w1_names_over ok
  planted_wrong_form_fails     run 23's preview (over.txt not put back) with the go-back saying "put it back as the preview
                               said": w1_names_over FAIL (those words would be wrong for that preview)
  planted_m6_good              promise-m6.txt as a fixed Mac would write it: every m6/tmp/firstlook check ok
  planted_m6_one_file_fails    promise-m6.txt as run 23's Mac would have (over.txt the kept link's inode, kept link
                               written by the edit, a temp name, "File exists"): m6_put_back_is_its_own_file,
                               m6_kept_link_kept_after_edit, m6_edit_taken_back, tmp_no_names_left, tmp_no_file_exists FAIL
CONTROL: the parent adb9e20's judge fails run23_w1_over_as_said, planted_wrong_form_fails and both planted_m6 checks
(tests/mac/promise-judge-control-20261122.txt)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
JUDGE = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "real", "promise-judge.py")
RUN23 = os.path.join(HERE, "real-runs", "run-23")
ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def judge(d):
    r = subprocess.run([sys.executable, "-I", JUDGE, d], capture_output=True, text=True, timeout=60)
    res = {}
    for ln in r.stdout.splitlines():
        m = re.match(r"^(ok|FAIL)\s+(\S+?):", ln) or re.match(r"^(ok|FAIL)\s+(\S+)$", ln)
        if m:
            res[m.group(2)] = m.group(1)
    return res, r.stdout


def plant(tmp, name):
    d = os.path.join(tmp, name)
    shutil.copytree(RUN23, d)
    return d


def edit_json(path, fn):
    with open(path) as f:
        first, rest = (f.read().split("\n", 1) + [""])[:2]
    obj = fn(json.loads(first))
    with open(path, "w") as f:
        f.write(json.dumps(obj) + "\n" + rest)


PUT = "over.txt changed at 16:19:35, after the preview; the go-back put it back as the preview said, so that later change was undone too."


def back_says(obj, line):
    """W1's go-back reply with its over.txt line replaced by `line` (the reply's lines and the engine's own differs alike)."""
    for x in obj.get("differs") or []:
        if x.get("text", "").startswith("over.txt"):
            x["text"] = line
    for x in obj.get("lines") or []:
        if x.get("text", "").startswith("over.txt"):
            x["text"] = line
    for x in ((obj.get("raw") or {}).get("back") or {}).get("differs") or []:
        if x.get("path", "").endswith("/over.txt"):
            x["say"] = line
    return obj


def plan_over(obj):
    pv = obj["preview"]
    pv["plan"].append({"path": "/Users/runner/sk-promise/over.txt", "after": "file",
                       "sha256": "d81382ec916f70da" + "0" * 48, "from": "the kept link"})
    pv["not_put_back"] = []
    return obj


tmp = tempfile.mkdtemp(prefix="sk-judge-")
try:
    res, out = judge(RUN23)
    fails = sorted(k for k, v in res.items() if v == "FAIL")
    check("run23_w1_over_as_said", res.get("w1_names_over") == "ok" and res.get("w1_names_nothing_else") == "ok"
          and fails == ["a2_files_as_at_the_bookmark", "w1_files_as_at_the_bookmark", "w2_files_as_at_the_bookmark"],
          "w1_names_over %s, w1_names_nothing_else %s; FAILs: %s; %s" % (
              res.get("w1_names_over"), res.get("w1_names_nothing_else"), ", ".join(fails) or "none",
              (out.strip().splitlines() or ["?"])[-1]))

    d = plant(tmp, "put-back-form")
    edit_json(os.path.join(d, "promise-w1-preview.json"), plan_over)
    edit_json(os.path.join(d, "promise-w1-back.json"), lambda o: back_says(o, PUT))
    res, out = judge(d)
    check("planted_put_back_form_ok", res.get("w1_names_over") == "ok" and res.get("w1_names_nothing_else") == "ok",
          "w1_names_over %s" % res.get("w1_names_over"))

    d = plant(tmp, "wrong-form")
    edit_json(os.path.join(d, "promise-w1-back.json"), lambda o: back_says(o, PUT))
    res, out = judge(d)
    check("planted_wrong_form_fails", res.get("w1_names_over") == "FAIL",
          "w1_names_over %s (the preview said over.txt would not be put back)" % res.get("w1_names_over"))

    B = "a" * 64
    d = plant(tmp, "m6-good")
    with open(os.path.join(d, "promise-m6.txt"), "w") as f:
        f.write("firstlook=probed status.json-not-there-after\n"
                "over-at-bookmark ino=100 links=2 sha=%s\n"
                "after-a1 over ino=200 links=2 sha=%s keptlink=/System/Volumes/Data/.scriptkitty/links/16777232-100 ino=100 links=1 sha=%s\n"
                "temps-a1=\n"
                "after-a2-edit over ino=200 links=2 sha=%s keptlink sha=%s\n"
                "after-a2-back over ino=300 links=2 sha=%s keptlink sha=%s\n"
                "temps-a2=\ntemps-w1=\ntemps-w2=\n" % (B, B, B, "b" * 64, B, B, B))
    with open(os.path.join(d, "promise-firstlook.txt"), "w") as f:
        f.write("ScriptKitty is still taking its first look at your files. What changed since it started is not all written "
                "down yet, so a go-back now could miss it: it was not tried. Nothing was changed. Try again in a minute.\n")
    with open(os.path.join(d, "promise-firstlook.rc"), "w") as f:
        f.write("2\n")
    for n in ("promise-w2-back.json", "promise-w2-back.err"):
        with open(os.path.join(d, n)) as f:
            t = f.read()
        with open(os.path.join(d, n), "w") as f:
            f.write(t.replace("the system said: File exists", "the system said: (planted away)"))
    res, out = judge(d)
    names = ("m6_put_back_is_its_own_file", "m6_kept_link_kept_after_edit", "m6_edit_taken_back", "tmp_no_names_left",
             "tmp_no_file_exists", "firstlook_refused")
    check("planted_m6_good", all(res.get(n) == "ok" for n in names), ", ".join("%s %s" % (n, res.get(n)) for n in names))

    d = plant(tmp, "m6-one-file")
    with open(os.path.join(d, "promise-m6.txt"), "w") as f:
        f.write("firstlook=over-before-the-probe\n"
                "over-at-bookmark ino=100 links=2 sha=%s\n"
                "after-a1 over ino=100 links=2 sha=%s keptlink=/System/Volumes/Data/.scriptkitty/links/16777232-100 ino=100 links=2 sha=%s\n"
                "temps-a1=sub/deep.bin.sk-tmp-7402,\n"
                "after-a2-edit over ino=100 links=2 sha=%s keptlink sha=%s\n"
                "after-a2-back over ino=100 links=2 sha=%s keptlink sha=%s\n"
                "temps-a2=sub/deep.bin.sk-tmp-7402,\ntemps-w1=\ntemps-w2=\n" % (B, B, B, "b" * 64, "b" * 64, "b" * 64, "b" * 64))
    res, out = judge(d)
    bad = ("m6_put_back_is_its_own_file", "m6_kept_link_kept_after_edit", "m6_edit_taken_back", "tmp_no_names_left",
           "tmp_no_file_exists")
    check("planted_m6_one_file_fails", all(res.get(n) == "FAIL" for n in bad), ", ".join("%s %s" % (n, res.get(n)) for n in bad))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
