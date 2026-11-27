#!/usr/bin/env python3
"""The control for real-dryrun.sh, on the Pi: the same steps against the Mac stand-ins of TREE, the same files written,
judged by the same dryrun-compare.py.  On this tree it passes; on the parent of row 13's fix (f11b664) it must fail.
  python3 tests/mac/real/dryrun-standin.py TREE OUTDIR
REAL: TREE's skd/mac.py (Engine, Control and its socket, run_back), ui/server.py (App.preview), ui/engine.py, ui/words.py.
STAND-IN: macOS (TREE/tests/mac/check-mac-ui.py's FakePlatform: no FSEvents, the check tells the engine what changed with
reconcile_paths; no snapshots; NO copy-on-write copies, so here an edit in place is a will-not-come-back case, where on a
real Mac it comes back from its kept copy); `sudo sk back mN --dry-run` is run_back(..., dry=True) as root's command
does after its argv check; the parent's run_back has no dry, and its argv check refuses --dry-run with the usage line
(rc 2): a TypeError here is written as that.  The bookmark is the engine's mark (root's `sk mark`)."""
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys

TREE, OUT = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
sys.dont_write_bytecode = True
os.makedirs(OUT, exist_ok=True)
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(TREE, "tests", "mac", "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World, ALICE = ui.mac, ui.World, ui.ALICE
sys.path.insert(0, os.path.join(TREE, "ui"))
import server  # noqa: E402

w = World()
P = os.path.join(w.alice, "sk-dryrun")
os.makedirs(os.path.join(P, "sub"))
for n in ("del", "over", "inplace", "letgo", "same"):
    w.write(os.path.join(P, n + ".txt"), ("%s %s\n" % (n, os.urandom(8).hex())) * 300)
with open(os.path.join(P, "sub", "deep.bin"), "wb") as f:
    f.write(os.urandom(200000))
w.walk()


def put(name, text):
    with open(os.path.join(OUT, "dryrun-" + name), "w") as f:
        f.write(text)


def hashes(name):
    lines = []
    for root, dirs, files in os.walk(P):
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                lines.append("%s  %s" % (hashlib.sha256(f.read()).hexdigest(), p))
    put(name, "\n".join(sorted(lines, key=lambda l: l[66:])) + "\n")


def state(name):
    inos = set()
    for root, dirs, files in os.walk(P):
        for n in files:
            inos.add(str(os.lstat(os.path.join(root, n)).st_ino))
    shelf_dir = w.eng.sp(w.p.vol, "shelf")
    shelf = sorted(n for n in os.listdir(shelf_dir) if n.rsplit("-", 1)[-1] in inos) if os.path.isdir(shelf_dir) else []
    recs = w.eng.diary.read()
    dp = [r["n"] for r in recs if any(isinstance(r.get(k), str) and (r[k] == P or r[k].startswith(P + "/")) for k in ("path", "from"))]
    store = {d: len(os.listdir(w.eng.sp(w.p.vol, d))) if os.path.isdir(w.eng.sp(w.p.vol, d)) else None for d in ("shelf", "now", "links")}
    put(name, json.dumps({"shelf": shelf, "diary_project": dp, "marks": [r["n"] for r in recs if r.get("op") == "mark"],
                          "diary_lines": len(recs), "store": store}) + "\n")


w.p.clock += 60
hashes("h-before.txt")
NM, _ = w.eng.mark()
MT = next(r["t"] for r in w.eng.diary.read() if r["n"] == NM)
w.p.clock += 60
j = lambda n: os.path.join(P, n)
os.unlink(j("del.txt"))
w.write(j("over.tmp"), "written over by a rename\n")
os.rename(j("over.tmp"), j("over.txt"))
with open(j("inplace.txt"), "r+") as f:
    f.write("EDITED IN PLACE")
shutil.rmtree(j("sub"))
os.unlink(j("letgo.txt"))
w.write(j("new.txt"), "made after the bookmark\n")
w.eng.reconcile_paths([j("del.txt"), j("over.tmp"), j("over.txt"), j("inplace.txt"), j("sub/deep.bin"), j("sub"),
                       j("letgo.txt"), j("new.txt")])
lg = [r for r in w.eng.diary.read() if r.get("op") == "delete" and r.get("path") == j("letgo.txt")]
k = (lg[-1].get("kept") or {}) if lg else {}
sub = {"link": "links/", "copy": "now/"}.get(k.get("kind"))
if sub and k.get("name"):
    os.unlink(w.eng.sp(k.get("vol") or w.p.vol, sub + k["name"]))      # stands in for one let go after the keep time
print("letgo.txt kept: %s %s (removed: %s)" % (k.get("kind"), k.get("name"), bool(sub)))
put("cases.json", json.dumps({"root": P, "plan": [j("del.txt"), j("over.txt"), j("sub/deep.bin")],
                              "not_restored": [j("letgo.txt"), j("inplace.txt")], "left": [j("new.txt")],
                              "untouched": [j("same.txt")]}) + "\n")
w.p.clock += 120
w.up()
os.environ["SK_SOCK"] = w.sock
hashes("h-wrecked.txt")
state("st-wrecked.json")

# the three previews
buf = io.StringIO()
eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
try:
    rc = mac.run_back(eng, "m%d" % NM, buf, dry=True)
except TypeError as ex:
    rc = 2
    buf.write("usage: sk status|list [--all]|mark|undo N|back TIME|mN [--library]|cloud ...|window|restart|uninstall\n"
              "(stand-in: this tree's run_back has no dry run: %s)\n" % ex)
eng.close_stores()
put("cli.txt", buf.getvalue())
put("cli.rc", "%d\n" % rc)
put("sock.json", json.dumps(w.ask(ALICE, {"cmd": "back", "mark": NM, "dry": True}, 120)) + "\n")
w.p.uid = ALICE
put("window.json", json.dumps(server.App(os.path.join(TREE, "ui", "web")).preview(MT)) + "\n")
hashes("h-preview.txt")
state("st-preview.json")

# the real go-back, root's
buf = io.StringIO()
eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
rc = mac.run_back(eng, "m%d" % NM, buf)
eng.close_stores()
put("back.txt", buf.getvalue())
put("back.rc", "%d\n" % rc)
hashes("h-back.txt")
try:
    w.srv.close()
except Exception:
    pass
