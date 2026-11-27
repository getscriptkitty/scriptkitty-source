#!/usr/bin/env python3
"""The judge of real-promise.sh (row 13): reads only the files it wrote in OUT, prints one line per check and
"N ok, M FAIL", exits 1 on any FAIL.
  promise-judge.py OUT
Checks, per round (a1, a2: `sudo sk`; w1, w2: the window's api as the person):
  *_preview_wrote_nothing     every project file's SHA-256 the same just before and just after the preview
  a*_promise_printed          the dry run printed `--as-tried <promise>`
  a1_names_inplace / w1_names_over      the previewed place written after the preview: "X changed at HH:MM:SS, after
                                        the preview; the go-back put it back as the preview said, so that later change
                                        was undone too."
  a1_names_keepA / w1_names_keepB       the place not in the preview: "X was not in the preview: it changed at
                                        HH:MM:SS, after the preview; the go-back took it in too."
  a1_names_nothing_else / w1_...        no other such line
  a2_says_nothing_extra / w2_...        no such line, no "not checked" line, no `differs` in the window's reply
  *_files_as_at_the_bookmark  every project file there at the bookmark holds its SHA-256 from then; new.txt left
  *_preview_sha_kept          each place the preview named with a SHA-256 holds that SHA-256 after the go-back
The previewed place written after the preview (a1 inplace.txt, w1 over.txt) is expected in the form for what THAT preview
said of it: "put it back as the preview said ..." when it was in the preview's plan, "... it was not put back, as the
preview said." when the preview said it would not be put back (run 23's W1: the judge expected the first form for an
over.txt its preview had said would not come back, and read FAIL on right words).
Run 24 (row m6), from promise-m6.txt when the run wrote one:
  m6_put_back_is_its_own_file  after A1 put over.txt back from its kept link, over.txt is not the kept link's inode
  m6_kept_link_kept_after_edit after A2's edit in place of over.txt, the kept link still holds over.txt's SHA-256 at the bookmark
  m6_edit_taken_back           after A2's go-back over.txt holds its SHA-256 at the bookmark
  tmp_no_names_left            no NAME.sk-tmp-* in the project after any round (ecb4791)
  tmp_no_file_exists           no go-back said "File exists" (ecb4791)
  firstlook_refused            when the probe ran in the service's first look: rc 2 and the first-look words (d1aad93)"""
import json
import os
import re
import sys

OUT = sys.argv[1]
res = []


def check(name, ok, detail=""):
    res.append(ok)
    print("%-5s %s%s" % ("ok" if ok else "FAIL", name, (": " + detail) if detail else ""))


def text(name):
    try:
        with open(os.path.join(OUT, name), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def hashes(tag):
    out = {}
    for ln in text("promise-h-%s.txt" % tag).splitlines():
        m = re.match(r"^([0-9a-f]{64})  (.+)$", ln)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def jload(name):
    try:
        return json.loads(text(name).strip().splitlines()[0])
    except (ValueError, IndexError):
        return {}


mk = jload("promise-mark.json")
P = mk.get("root") or ""
before = hashes("before")
print("bookmark %s, %d project files at it" % (mk.get("mark"), len(before)))
HM = r"\d\d:\d\d:\d\d"
CHANGED = r"^%s changed at " + HM + r", after the preview; the go-back put it back as the preview said, so that later change was undone too\.$"
NOTIN = r"^%s was not in the preview: it changed at " + HM + r", after the preview; the go-back took it in too\.$"
NOTBACK = r"^%s changed at " + HM + r", after the preview; it was not put back, as the preview said\.$"


def said_of(name, planned, not_back):
    """The differ line expected for a previewed place written after the preview, by what that preview said of it."""
    if name in not_back and name not in planned:
        return NOTBACK
    return CHANGED


def files(rnd):
    after = hashes(rnd + "-back")
    wrong = [os.path.relpath(p, P) for p, h in before.items() if after.get(p) != h]
    check(rnd + "_files_as_at_the_bookmark", bool(before) and not wrong and (P + "/new.txt") in after,
          "%d of %d hold their SHA-256 at the bookmark%s; new.txt %s" % (
              len(before) - len(wrong), len(before), (" (not: %s)" % ", ".join(wrong)) if wrong else "",
              "left" if (P + "/new.txt") in after else "GONE"))
    return after


def wrote_nothing(rnd):
    a, b = hashes(rnd + "-wrecked"), hashes(rnd + "-preview")
    check(rnd + "_preview_wrote_nothing", bool(a) and a == b, "%d files, %d differ" % (len(a), len(set(a.items()) ^ set(b.items()))))


def differ_lines(rnd, lines, expect):
    for name, rx in expect:
        hit = [l for l in lines if re.match(rx % re.escape(name), l)]
        check("%s_names_%s" % (rnd, name.split(".")[0]), len(hit) == 1, hit[0] if hit else "NOT SAID (lines: %s)" % lines)
    extra = [l for l in lines if not any(re.match(rx % re.escape(n), l) for n, rx in expect)]
    check(rnd + "_names_nothing_else", not extra, "; ".join(extra) or "none")


# ---- the command line
for rnd in ("a1", "a2"):
    wrote_nothing(rnd)
    dry = text("promise-%s-dry.txt" % rnd)
    check(rnd + "_promise_printed", bool(re.search(r"--as-tried p1\.\S+$", dry, re.M)) and text("promise-%s-dry.rc" % rnd).strip() == "0",
          "rc %s" % text("promise-%s-dry.rc" % rnd).strip())
    said = dict((m.group(1), m.group(2)) for m in re.finditer(r"^put back: (\S+) \(.*SHA-256 ([0-9a-f]{16})\)$", dry, re.M))
    back = text("promise-%s-back.txt" % rnd)
    lines = re.findall(r"^NOT AS PREVIEWED: (.*)$", back, re.M)
    after = files(rnd)
    bad = [os.path.relpath(p, P) for p, h in said.items() if not after.get(p, "").startswith(h)]
    check(rnd + "_preview_sha_kept", bool(said) and not bad, "%d places with a SHA-256 in the preview%s" % (
        len(said), (", not kept: " + ", ".join(bad)) if bad else ", each kept"))
    if rnd == "a1":
        nb = set(os.path.basename(m) for m in re.findall(r"^would NOT be put back: (\S+):", dry, re.M))
        differ_lines(rnd, lines, [("inplace.txt", said_of("inplace.txt", set(os.path.basename(x) for x in said), nb)),
                                  ("keepA.txt", NOTIN)])
    else:
        unchecked = [l for l in back.splitlines() if "as-tried" in l or "preview" in l.lower()]
        check("a2_says_nothing_extra", not lines and not unchecked, "; ".join(lines + unchecked) or "nothing about the preview")
    print("      %s go-back rc %s" % (rnd, text("promise-%s-back.rc" % rnd).strip()))

# ---- the window, as the person
for rnd in ("w1", "w2"):
    wrote_nothing(rnd)
    pv = jload("promise-%s-preview.json" % rnd)
    plan = ((pv.get("preview") or {}).get("plan") or [])
    said = {x["path"]: x["sha256"] for x in plan if isinstance(x, dict) and x.get("sha256") and str(x.get("path", "")).startswith(P + "/")}
    bk = jload("promise-%s-back.json" % rnd)
    raw = ((bk.get("raw") or {}).get("back") or {})
    texts = [x.get("text") for x in bk.get("differs") or [] if isinstance(x, dict)]
    lines = [t for t in texts[1:]]           # [0] is the heading
    rawl = [x.get("say") for x in raw.get("differs") or [] if isinstance(x, dict)]
    print("      %s window: preview ok=%s with %d places (%d in the project with a SHA-256); go-back ok=%s; heading %r; raw differs %d"
          % (rnd, pv.get("ok"), len(plan), len(said), bk.get("ok", raw.get("ok")), texts[0] if texts else None, len(rawl)))
    after = files(rnd)
    bad = [os.path.relpath(p, P) for p, h in said.items() if after.get(p) != h]
    check(rnd + "_preview_sha_kept", bool(said) and not bad, "%d places with a SHA-256 in the window's preview%s" % (
        len(said), (", not kept: " + ", ".join(bad)) if bad else ", each kept"))
    if rnd == "w1":
        nb = set(os.path.basename(str(x.get("path", ""))) for x in (pv.get("preview") or {}).get("not_put_back") or []
                 if isinstance(x, dict))
        pl = set(os.path.basename(str(x.get("path", ""))) for x in plan if isinstance(x, dict))
        differ_lines(rnd, lines, [("over.txt", said_of("over.txt", pl, nb)), ("keepB.txt", NOTIN)])
        check("w1_reply_lines_are_the_engines", lines == rawl and bool(lines), "%d lines" % len(lines))
    else:
        check("w2_says_nothing_extra", not texts and not rawl and "differs" not in json.dumps(bk.get("verdict") or ""),
              "; ".join(texts + rawl) or "nothing about the preview")

# ---- run 24 (row m6, ecb4791, d1aad93): promise-m6.txt and the go-backs' own words
m6 = text("promise-m6.txt")


def kv(prefix):
    """{"over.ino": ..., "keptlink": path, "keptlink.ino": ...} from the promise-m6.txt line that starts with prefix."""
    ln = next((l for l in m6.splitlines() if l.startswith(prefix + " ")), "")
    out, key = {}, ""
    for tok in ln.split()[1:]:
        k, eq, v = tok.partition("=")
        if not eq:
            key = k                           # "over", "keptlink": the fields after it are its own
            continue
        if k == "keptlink":
            out["keptlink"] = v
            key = "keptlink"
            continue
        out[(key + "." if key else "") + k] = v
    return out


if m6:
    b0, a1, e2, a2 = kv("over-at-bookmark"), kv("after-a1"), kv("after-a2-edit"), kv("after-a2-back")
    print("      m6: at the bookmark %s; after A1 %s; after A2's edit %s; after A2's go-back %s" % (b0, a1, e2, a2))
    want = b0.get("sha")
    check("m6_put_back_is_its_own_file", bool(a1.get("over.ino")) and a1.get("keptlink.ino") not in (None, "", "none")
          and a1.get("over.ino") != a1.get("keptlink.ino") and a1.get("over.sha") == want,
          "over.txt inode %s (%s names), its kept link %s inode %s (%s names); over.txt %s the bookmark's SHA-256" % (
              a1.get("over.ino"), a1.get("over.links"), a1.get("keptlink"), a1.get("keptlink.ino"), a1.get("keptlink.links"),
              "holds" if a1.get("over.sha") == want else "does NOT hold"))
    check("m6_kept_link_kept_after_edit", bool(want) and e2.get("keptlink.sha") == want and e2.get("over.sha") != want,
          "after the edit in place over.txt %s, the kept link %s" % (
              "changed" if e2.get("over.sha") != want else "UNCHANGED (no edit?)",
              "holds the bookmark's SHA-256" if e2.get("keptlink.sha") == want else "does NOT hold the bookmark's SHA-256"))
    check("m6_edit_taken_back", bool(want) and a2.get("over.sha") == want,
          "over.txt after A2's go-back %s the bookmark's SHA-256 %s" % ("holds" if a2.get("over.sha") == want else "does NOT hold",
                                                                        (want or "?")[:16]))
    tl = dict(l.split("=", 1) for l in m6.splitlines() if l.startswith("temps-"))
    check("tmp_no_names_left", len(tl) == 4 and not any(v.strip(",") for v in tl.values()),
          "; ".join("%s: %s" % (k[6:], v.strip(",") or "none") for k, v in sorted(tl.items())) or "NOT measured")
    fe = [n for n in ("promise-a1-back.txt", "promise-a2-back.txt", "promise-w1-back.json", "promise-w2-back.json")
          if "File exists" in text(n)]
    check("tmp_no_file_exists", not fe, ", ".join(fe) or "no go-back said it")
    fl = next((l for l in m6.splitlines() if l.startswith("firstlook=")), "firstlook=NOT measured")
    if fl.startswith("firstlook=probed"):
        w = text("promise-firstlook.txt")
        check("firstlook_refused", text("promise-firstlook.rc").strip() == "2" and "still taking its first look" in w
              and "Nothing was changed" in w, "rc %s; %s" % (text("promise-firstlook.rc").strip(), " ".join(w.split())[:160]))
    else:
        print("      first look: not reached (%s): the probe did not run inside it" % fl)
else:
    print("      m6: no promise-m6.txt in this run (runs before 24 did not measure it)")

n_bad = res.count(False)
print("%d ok, %d FAIL" % (len(res) - n_bad, n_bad))
sys.exit(1 if n_bad else 0)
