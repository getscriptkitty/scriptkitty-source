#!/bin/bash
# The real-Mac workflow (.github/workflows/mac-real.yml) is ready to run and can't spend minutes by itself:
# it parses, starts only by hand, every file it runs exists, and the real-Mac script is valid bash. Control included.
R=$(cd "$(dirname "$0")/../.." && pwd)
ok=0; bad=0
pass() { echo "ok    $1"; ok=$((ok+1)); }
fail() { echo "FAIL  $1"; bad=$((bad+1)); }
chk() {  # workflow file -> prints problems
python3 - "$1" "$R" <<'PY'
import os, re, sys, yaml
wf, R = sys.argv[1], sys.argv[2]
d = yaml.safe_load(open(wf))
on = d.get(True, d.get('on'))
if set(on) != {'workflow_dispatch'}: print('starts on something other than by hand: %s' % list(on))
txt = open(wf).read()
for f in sorted(set(re.findall(r'(?:bash|python3) ((?:packaging|tests)/[\w./-]+)', txt))):
    if not os.path.exists(os.path.join(R, f)): print('runs a file that does not exist: ' + f)
if 'contents: read' not in txt: print('token is not read-only')
PY
}
p=$(chk "$R/.github/workflows/mac-real.yml"); [ -z "$p" ] && pass "mac-real.yml parses, by hand only, read-only token, every file it runs exists" || fail "$p"
bash -n "$R/tests/mac/real/real-undo.sh" && pass "real-undo.sh is valid bash" || fail "real-undo.sh syntax"
bash -n "$R/tests/mac/real/real-cloud.sh" && for f in cloud-standin cloud-agent cloud-ask cloud-dump diary; do python3 -c "import ast,sys;ast.parse(open(sys.argv[1]).read())" "$R/tests/mac/real/$f.py" || { echo "bad $f"; false; }; done \
  && grep -q "lim 240 sudo sk undo" "$R/tests/mac/real/real-cloud.sh" && ! grep -qE '^\s*sudo sk (undo|list|cloud)' "$R/tests/mac/real/real-cloud.sh" \
  && pass "real-cloud.sh (row n24, the real Mac) and its helpers parse, and every sudo sk step has a time limit" || fail "real-cloud.sh: syntax, or a sk step with no time limit"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
sed 's/^  workflow_dispatch:/  push:\n  workflow_dispatch:/' "$R/.github/workflows/mac-real.yml" > "$T/bad.yml"
p=$(chk "$T/bad.yml"); [ -n "$p" ] && pass "CONTROL: a workflow that also starts on push is caught" || fail "control: push trigger not caught"
echo "$ok ok, $bad FAIL"; [ $bad -eq 0 ]
