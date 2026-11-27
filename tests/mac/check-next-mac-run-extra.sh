#!/bin/bash
# check-next-mac-run-extra: tests/mac/NEXT-MAC-RUN.md (the plan for the next real Mac run, round 9) names only
# scripts that exist and parse, and steps that real-run27.sh has; the job it names runs those steps.
#   tests/mac/check-next-mac-run-extra.sh [TREE]
# What: every tests/... .sh/.py path in the plan, and the bare names real-run27.sh, room-shots.py and window-undo.py
# (tests/mac/real/), exist and pass `bash -n` or a Python compile (to a temporary file); every `real-run27.sh WORD` is a
# case of real-run27.sh; mac-real.yml's job mac-run27 runs each of those steps. A dry syntax check only: nothing is run.
# CONTROL (in this file): the same plan with room-shots.py renamed to one that does not exist, and with a step the script
# does not have, must FAIL. Against the parent ff5c05f (no plan; real-run27.sh with no uninstall step) it FAILs, and this
# tree's plan against the parent's scripts and job FAILs on the uninstall step: tests/mac/next-mac-run-control-20261123.txt.
set -u
T=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
judge() {   # plan file -> prints ok/FAIL lines, exit 1 on any FAIL
  python3 - "$T" "$1" "$W" <<'PY'
import os, py_compile, re, subprocess, sys
T, plan, W = sys.argv[1:4]
txt = open(plan, encoding="utf-8").read()
names = set(re.findall(r"\btests/[\w./-]+\.(?:sh|py)\b", txt))
for bare in ("real-run27.sh", "room-shots.py", "window-undo.py"):
    names.add("tests/mac/real/" + bare)
for row in re.findall(r"^\| P\d+ \|[^|]*\|([^|]*)\|", txt, re.M):     # the Step column: bare names are in tests/mac/real
    for m in re.findall(r"\b([\w-]+\.(?:sh|py))\b", row):
        if not any(n.endswith("/" + m) for n in names):
            names.add("tests/mac/real/" + m)
bad = 0
for n in sorted(names):
    p = os.path.join(T, n)
    if not os.path.isfile(p):
        print("FAIL %s: named in the plan, not there" % n); bad += 1; continue
    if n.endswith(".sh"):
        r = subprocess.run(["bash", "-n", p], capture_output=True, text=True)
        ok, why = r.returncode == 0, r.stderr.strip()[:200]
    else:
        try:
            py_compile.compile(p, cfile=os.path.join(W, "x.pyc"), doraise=True); ok, why = True, ""
        except py_compile.PyCompileError as e:
            ok, why = False, str(e)[:200]
    print(("ok   " if ok else "FAIL ") + n + (" parses" if ok else ": " + why)); bad += not ok
script = open(os.path.join(T, "tests/mac/real/real-run27.sh"), encoding="utf-8").read() if os.path.isfile(os.path.join(T, "tests/mac/real/real-run27.sh")) else ""
cases = set(re.findall(r"^([a-z]+)\)$", script, re.M))
steps = set(re.findall(r"real-run27\.sh ([a-z]+)\b", txt))
yml = open(os.path.join(T, ".github/workflows/mac-real.yml"), encoding="utf-8").read()
job = yml.split("  mac-run27:", 1)[1].split("\n  mac-", 1)[0] if "  mac-run27:" in yml else ""
for s in sorted(steps):
    ok = s in cases
    print(("ok   " if ok else "FAIL ") + "real-run27.sh %s %s" % (s, "is a step of the script" if ok else "is not a step of the script"))
    bad += not ok
    ran = ("real-run27.sh %s" % s) in job
    print(("ok   " if ran else "FAIL ") + "job mac-run27 %s real-run27.sh %s" % ("runs" if ran else "does not run", s))
    bad += not ran
if not steps:
    print("FAIL the plan names no real-run27.sh step"); bad += 1
sys.exit(1 if bad else 0)
PY
}
ok=0; fail=0
if judge "$T/tests/mac/NEXT-MAC-RUN.md" > "$W/plan.txt"; then ok=$((ok+1)); r=ok; else fail=$((fail+1)); r=FAIL; fi
sed 's/^/      /' "$W/plan.txt"
echo "$r   tests/mac/NEXT-MAC-RUN.md names only scripts that exist and parse, and steps the script and the job have"
sed 's/room-shots\.py/room-shotz.py/' "$T/tests/mac/NEXT-MAC-RUN.md" > "$W/c1.md"
if judge "$W/c1.md" > "$W/c1.txt"; then fail=$((fail+1)); r=FAIL; else ok=$((ok+1)); r=ok; fi
echo "$r   CONTROL: the plan with room-shots.py renamed to room-shotz.py fails ($(grep -c '^FAIL' "$W/c1.txt") FAIL)"
sed 's/`real-run27.sh uninstall`/`real-run27.sh uninstal`/' "$T/tests/mac/NEXT-MAC-RUN.md" > "$W/c2.md"
if judge "$W/c2.md" > "$W/c2.txt"; then fail=$((fail+1)); r=FAIL; else ok=$((ok+1)); r=ok; fi
echo "$r   CONTROL: the plan with a step the script does not have fails ($(grep -c '^FAIL' "$W/c2.txt") FAIL)"
echo "$ok ok, $fail FAIL"
[ "$fail" -eq 0 ]
