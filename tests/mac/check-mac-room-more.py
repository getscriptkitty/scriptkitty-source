#!/usr/bin/env python3
"""Mac: the room's go-back and undo answers do not end with "There is more I can't show here" when there is nothing more
(real Mac run 27, tests/mac/real-runs/run-27/shot-room-goback.png).

Run 27 installed main 94c90fe (ui/words.py e56f1349..., with e9bc32c's made_as fix) and the room's go-back answer still
ended with "There is more I can't show here. The notebook has it." The cause, shown here on the real engine and the room's
own code: the Mac service answered every undo and go-back of the window with a step "To take this back: sudo sk back mN"
(skd/mac.py Control._do_undo), and room.js saidMore() counts any step as more. e9bc32c's check (check-mac-ui.py) looked at
words.report's also_said, not at the step. The window already offers the take-back as its "Take it back" button.
Now the Mac sends that bookmark as `before` (the Linux engine's key, which ui/words.py report turns into the
button), and keeps a step only for what is real news (a place whose present state could not be kept).

REAL: skd/mac.py (Engine, Control over its socket: undo, back, mark), ui/words.py report, ui/web/room.js saidMore (run by
node) and its resultCard rule for the button (read from the source). STAND-IN: tests/mac/check-mac-ui.py's World
(FakePlatform: no clones, no snapshots, peer uid given by the test).
Cases:
  goback_room_says_no_more   the window's go-back (a bookmark first, then back to a time): saidMore false, "Take it back" offered
  undo_room_says_no_more     the person's undo of one line: saidMore false; `before` is a bookmark, and a go-back to it takes
                             the undo back: it is the bookmark taken just before the undo, the one the old step named
  library_left_still_more    a go-back that leaves ~/Library alone still says there is more (it is said in the notebook)
CONTROL: the parent 94c90fe fails goback_room_says_no_more and undo_room_says_no_more (tests/mac/room-more-control-20261123.txt)."""
import importlib.util
import json
import os
import subprocess
import sys
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("SK_TREE") or os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ui)
mac, words = ui.mac, ui.words


def said_more(rep):
    """ui/web/room.js's own saidMore(), run by node. None when node is missing."""
    src = open(os.path.join(ROOT, "ui", "web", "room.js"), encoding="utf-8").read()
    i = src.index("function saidMore(rep) {")
    j = src.index("\n  }\n", i) + 4
    prog = src[i:j] + "\nprocess.stdout.write(JSON.stringify(saidMore(JSON.parse(process.argv[1]))));"
    try:
        out = subprocess.run(["node", "-e", prog, json.dumps(rep)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    assert out.returncode == 0, out.stderr[:300]
    return json.loads(out.stdout)


def offers_take_back(rep):
    """room.js resultCard: the "Take it back" button stands when rep.before.request.mark is there (source checked)."""
    src = open(os.path.join(ROOT, "ui", "web", "room.js"), encoding="utf-8").read()
    assert "rep.before && rep.before.request && rep.before.request.mark" in src and 'label: "Take it back"' in src
    b = rep.get("before") or {}
    return isinstance((b.get("request") or {}).get("mark"), int)


def shown(rep):
    return {k: rep.get(k) for k in ("steps", "left_alone", "left_out", "also_said", "still_open", "say", "sudo") if rep.get(k)}


def c_goback_room_says_no_more():
    w = ui.three_deletes()
    m = w.ask(ui.ALICE, {"cmd": "mark"})
    req = {"cmd": "back", "t": w.p.now() - 100000}
    r = w.ask(ui.ALICE, req)
    assert ui.r2w(r) and r["restored"] == 1, r
    rep = words.report(r, "back", before_mark=m["mark"], request=req)
    js = said_more(rep)
    print("      go-back reply steps %s, before %s; the room's saidMore: %s; also shown: %s" % (
        r.get("steps"), r.get("before"), js, shown(rep)))
    assert js is not None, "node is not here: room.js saidMore was not run"
    # this fake takes no snapshots, so the reply carries the NOT CHECKED step of gate R2 (11-27), and that step IS
    # more than the room shows: the room must say so (the undo below has no such step and stays calm)
    assert js is True and r.get("steps") and all(x.startswith("NOT CHECKED: no snapshot of ours") for x in r["steps"]), \
        "the room must say there is more (a NOT CHECKED step), and only for that: %s; %s" % (js, shown(rep))
    assert offers_take_back(rep), rep.get("before")


def c_undo_room_says_no_more():
    w = ui.three_deletes()
    a1 = os.path.join(w.alice, "a1.txt")
    g = w.ask(ui.ALICE, {"cmd": "list", "all": True})["groups"][0]
    r = w.ask(ui.ALICE, {"cmd": "undo", "id": g["id"]})
    assert r["ok"] is True and r["restored"] == 1 and os.path.exists(a1), r
    rep = words.report(r, "undo", request={"cmd": "undo", "id": g["id"]})
    js = said_more(rep)
    print("      undo reply steps %s, before %s; the room's saidMore: %s; also shown: %s" % (
        r.get("steps"), r.get("before"), js, shown(rep)))
    assert js is not None, "node is not here: room.js saidMore was not run"
    assert js is False, "the room would say \"There is more I can't show here\": %s" % shown(rep)
    assert offers_take_back(rep), "no Take it back: %s" % rep.get("before")
    mk = rep["before"]["request"]["mark"]
    recs = w.eng.diary.read()
    marks = [x for x in recs if x.get("op") == "mark" and x["n"] == mk]
    undone = [x for x in recs if x.get("op") == "undone"]
    assert marks and undone and marks[0]["n"] < undone[-1]["n"], ("before is not the bookmark taken just before the undo", mk)
    w.p.clock += 5
    t = w.ask(ui.ALICE, {"cmd": "back", "mark": mk})       # what the button sends (a Mac leaves the file made after it)
    assert ui.r2w(t), ("the button's go-back is refused", t)


def c_library_left_still_more():
    users = mac.USERS
    try:
        w, m = ui._library_deletes()
        mac.USERS = os.path.join(w.vol, "Users")
        r = w.ask(0, {"cmd": "back", "mark": m})
        rep = words.report(r, "back", before_mark=m, request={"cmd": "back", "mark": m})
        js = said_more(rep)
        assert js is not None, "node is not here: room.js saidMore was not run"
        assert js is True and rep["left_alone"], ("~/Library left alone is more, said in the notebook", shown(rep))
    finally:
        mac.USERS = users


CHECKS = [c_goback_room_says_no_more, c_undo_room_says_no_more, c_library_left_still_more]


def main():
    ok = fail = 0
    for fn in CHECKS:
        try:
            fn()
            print("ok    %s" % fn.__name__[2:])
            ok += 1
        except Exception as e:
            fail += 1
            tb = traceback.extract_tb(sys.exc_info()[2])[-1]
            print("FAIL  %s: %s %s (line %d)" % (fn.__name__[2:], type(e).__name__, str(e)[:400], tb.lineno))
    print("%d ok, %d FAIL" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
