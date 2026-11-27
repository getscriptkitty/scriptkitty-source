#!/usr/bin/env python3
"""Mac: a go-back that puts a file back from its kept link, when the place already IS that kept link (an earlier go-back
put it there), leaves no `NAME.sk-tmp-PID` in the person's folder, and a later go-back by the same process does not
fail with "File exists" (real Mac run 23, tests/mac/real-runs/run-23/: after `sudo sk back m160` twice and the
window's go-back, sub/deep.bin.sk-tmp-7402 and sub/deep.bin.sk-tmp-5263 were left in the runner's folder as "made after
that time", and the window's next go-back said "sub/deep.bin: the system said: File exists" and "Not everything is
back", with deep.bin holding the right bytes).  Cause (skd/mac.py _put_link): it links the kept file to PATH.sk-tmp-PID
and renames that over PATH; when PATH and the kept file are already one file, rename() does nothing and leaves both names
(POSIX; Linux the same), so the temp name stays, and the next link to that name by the same process id fails.

REAL: skd/mac.py (Engine, run_back, back_core, _put_link). STAND-IN: macOS (tests/mac/check-mac-ui.py's World and
FakePlatform; the check tells the engine what changed with reconcile_paths, as the other Mac checks do).
Checks: first_back_puts_it_back; second_back_leaves_no_temp_name; third_back_has_no_file_exists; bytes_as_at_the_bookmark.
CONTROL: the parent d1aad93 fails second_back_leaves_no_temp_name, third_back_has_no_file_exists and bytes_as_at_the_bookmark
(tests/mac/back-twice-link-control-20261122.txt)."""
import hashlib
import importlib.util
import io
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_mac_ui", os.path.join(HERE, "check-mac-ui.py"))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World = ui.mac, ui.World

ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    try:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


w = World()
sub = os.path.join(w.alice, "sub")
deep = os.path.join(sub, "deep.bin")
os.makedirs(sub)
with open(deep, "wb") as f:
    f.write(os.urandom(200000))
w.walk()
h0 = sha(deep)
w.p.clock += 60
n_mark, _ = w.eng.mark()
w.gone(deep)                                     # the agent deletes it: the service keeps a link to it
w.p.clock += 60


def back(tag):
    out = io.StringIO()
    rc = mac.run_back(w.eng, "m%d" % n_mark, out)
    w.p.clock += 30
    w.eng.reconcile_paths([deep])
    return rc, out.getvalue()


def temps():
    return sorted(n for n in os.listdir(sub) if ".sk-tmp-" in n) if os.path.isdir(sub) else ["(no folder)"]


rc, o1 = back("first")
check("first_back_puts_it_back", sha(deep) == h0 and "put back: %s" % deep in o1, "rc %s; %s" % (rc, o1.strip()[-160:]))
rc, o2 = back("second")
check("second_back_leaves_no_temp_name", not temps(), "in sub/: %s" % (temps() or "nothing else"))
rc, o3 = back("third")
check("third_back_has_no_file_exists", "File exists" not in o3 and "could not put back" not in o3,
      "rc %s; %s" % (rc, o3.strip()[-200:]))
check("bytes_as_at_the_bookmark", sha(deep) == h0 and not temps(), "deep.bin %s; temp names %s" % (
    "equal" if sha(deep) == h0 else "NOT equal", temps() or "none"))
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
