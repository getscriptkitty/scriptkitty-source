#!/usr/bin/env bash
# make-public-copy.sh: build the public copy of ScriptKitty (tracked files of one ref, ONE fresh
# commit, no history) and refuse it if anything private is still inside.
#
#   tools/make-public-copy.sh [--ref REF] [--out DIR] [--report FILE.tsv]
#
# Exit 0 = clean copy built in DIR. Exit 1 = built, but hits were found (listed in the report and
# on stderr); do not publish it. Exit 2 = could not check (missing tool or file); fails closed.
#
# It never pushes, never adds a remote. Publishing is a separate, manual step.
#
# Left out of the copy (EXCLUDE below; the private repo keeps them): the examiner's workspace,
# the internal plan and handoff notes, raw test-run logs and screenshots, and build output
# (installers ship as release assets, not in the source tree).
#
# What it checks:
#   1. gitleaks over the one-commit copy.
#   2. Private patterns from $SK_PUBLIC_PATTERNS (default ~/.config/scriptkitty/public-copy-patterns.txt),
#      one "label<TAB>extended-regex" per line, case-insensitive. The file lives OUTSIDE this repo so
#      the words it guards never ship with it.
#   3. A second term list, $SK_PUBLIC_TERMS (default ~/.config/scriptkitty/public-copy-terms.txt; whole
#      words, case-insensitive, fixed strings; lines starting # or ! are skipped).
#   4. Every e-mail address except makers@scriptkitty.info.
# Text files are matched line by line; binary files (images, video, executables) are matched too,
# reported as line 0, because grep skips binaries silently otherwise.
#
# Reviewed hits that should stay go in $SK_PUBLIC_ALLOW (default ~/.config/scriptkitty/public-copy-allow.txt,
# outside the repo like the lists): "label<TAB>path-regex[<TAB>text-regex]" per line, label as printed in the
# report. With a text-regex, only hits whose whole line (read from the copy, not the cut report text) matches it
# are allowed (Python re.search, case-sensitive).
set -uo pipefail

REF=main; OUT=""; REPORT=""
PATTERNS="${SK_PUBLIC_PATTERNS:-$HOME/.config/scriptkitty/public-copy-patterns.txt}"
TERMS="${SK_PUBLIC_TERMS:-$HOME/.config/scriptkitty/public-copy-terms.txt}"
KEEP_EMAIL='makers@scriptkitty.info'
# Paths left out of the public copy (git pathspec globs). Edit here, not by deleting from the repo.
EXCLUDE=(
  'exam/**'                             # examiner workspace: verdicts, review notes, run results
  'PLAN-full.md'                        # internal build plan
  'HANDOFF-finish.md'                   # internal handoff notes
  'dist/**'                             # build output; ships as release assets
  'sandbox/winrec/run-*/**'             # raw Windows test-run logs and screenshots
  'sandbox/winrec/his-try-*/shots/**'   # screenshots of a hand rehearsal (its words.txt ships: a test reads it)
  'tests/his-try-*/**'                  # notes and logs of a hand rehearsal
  'tests/*-control-*.txt'               # raw control-run logs (build paths, worktree names): evidence for the private repo
  'tests/**/*-control-*.txt'            #   the same, one folder down or more
  'launch/**'                           # launch concepts, research and drafts: never public
)
while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="$2"; shift 2;;
    --out) OUT="$2"; shift 2;;
    --report) REPORT="$2"; shift 2;;
    -h|--help) sed -n "2,$(( $(grep -n '^set -uo pipefail' "$0" | cut -d: -f1) - 1 ))p" "$0"; exit 0;;
    *) echo "unknown argument: $1" >&2; exit 2;;
  esac
done

die() { echo "make-public-copy: $*" >&2; exit 2; }
REPO="$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null)" || die "not inside the ScriptKitty repo"
ALLOW="${SK_PUBLIC_ALLOW:-$HOME/.config/scriptkitty/public-copy-allow.txt}"
command -v gitleaks >/dev/null || die "gitleaks not installed (fails closed)"
[ -r "$PATTERNS" ] || die "pattern file not readable: $PATTERNS (fails closed)"
[ -r "$TERMS" ] || die "term file not readable: $TERMS (fails closed)"
SHA="$(git -C "$REPO" rev-parse --verify "$REF^{commit}" 2>/dev/null)" || die "no such ref: $REF"

if [ -z "$OUT" ]; then OUT="$(mktemp -d "${TMPDIR:-/tmp}/sk-public.XXXXXX")"; fi
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT" 2>/dev/null)" ]; then die "output dir not empty: $OUT"; fi
mkdir -p "$OUT" || die "cannot create $OUT"
[ -n "$REPORT" ] || REPORT="$OUT.hits.tsv"

# 1. The copy: tracked files of REF only, minus EXCLUDE, one commit, no history, no remote.
SPEC=(.); for x in "${EXCLUDE[@]}"; do SPEC+=(":(exclude,glob)$x"); done
git -C "$REPO" archive "$SHA" -- "${SPEC[@]}" | tar -x -C "$OUT" || die "git archive failed"
git -C "$OUT" init -q -b main || die "git init failed"
git -C "$OUT" add -f -A || die "git add failed"   # -f: tracked files that .gitignore would skip
git -C "$OUT" -c user.name=ScriptKitty -c user.email="$KEEP_EMAIL" -c commit.gpgsign=false \
  commit -q --no-verify -m "ScriptKitty" || die "commit failed"
# The expected count is worked out separately (fnmatch, not git pathspec), so the two must agree.
all=$(git -C "$REPO" ls-tree -r --name-only "$SHA" | wc -l)
want=$(git -C "$REPO" ls-tree -r --name-only "$SHA" | python3 -I -c 'import sys, fnmatch
pats = [p[:-3] if p.endswith("/**") else p for p in sys.argv[1:]]
def out(f): return any(fnmatch.fnmatchcase(f, p) or fnmatch.fnmatchcase(f, p + "/*") for p in pats)
print(sum(1 for f in sys.stdin.read().splitlines() if not out(f)))' "${EXCLUDE[@]}")
got=$(git -C "$OUT" ls-files | wc -l)
[ "$want" = "$got" ] || die "file count mismatch: $REF has $want files after EXCLUDE ($all tracked), copy has $got"

printf 'kind\tlabel\tfile\tline\ttext\n' > "$REPORT"
cd "$OUT" || die "cd $OUT"

# 2. gitleaks
GL="$OUT.gitleaks.json"
gitleaks detect -s "$OUT" --no-banner --redact -r "$GL" >/dev/null 2>&1; glrc=$?
if [ $glrc -ne 0 ]; then
  python3 -I -c 'import json,sys
for x in json.load(open(sys.argv[1])) or []: print("gitleaks\t%s\t%s\t%s\t(redacted)"%(x["RuleID"],x["File"].replace(sys.argv[2]+"/",""),x["StartLine"]))' "$GL" "$OUT" >> "$REPORT" \
    || die "gitleaks exited $glrc and its report could not be read"
fi

# Text files vs binary files (grep -I skips binaries, so they get their own pass).
TXT="$OUT.text.lst"; BIN="$OUT.bin.lst"
git ls-files -z | xargs -0 grep -lI '' -- 2>/dev/null | sort > "$TXT"
git ls-files | sort | comm -23 - "$TXT" > "$BIN"

emit() {  # kind label: reads grep -n output "file:line:text" on stdin
  awk -v k="$1" -v l="$2" -F: 'BEGIN{OFS="\t"} {f=$1; n=$2; $1="";$2=""; t=substr($0,3); gsub(/\t/," ",t); print k,l,f,n,substr(t,1,200)}'
}
scan_text() {  # label, grep args...
  local label="$1"; shift
  tr '\n' '\0' < "$TXT" | xargs -0 grep -nH "$@" -- 2>/dev/null | emit text "$label" >> "$REPORT"
}
scan_bin() {
  local label="$1"; shift
  [ -s "$BIN" ] || return 0
  tr '\n' '\0' < "$BIN" | xargs -0 grep -a -l "$@" -- 2>/dev/null | awk -v l="$label" 'BEGIN{OFS="\t"}{print "binary",l,$0,0,"(binary file)"}' >> "$REPORT"
}

# 3. Private patterns
while IFS=$'\t' read -r label rx; do
  case "$label" in ''|\#*) continue;; esac
  [ -n "${rx:-}" ] || die "pattern line without regex: $label"
  scan_text "$label" -i -E -e "$rx"
  scan_bin  "$label" -i -E -e "$rx"
done < "$PATTERNS"

# 4. Term list (whole words, fixed strings)
TL="$OUT.terms.lst"
grep -v -E '^[[:space:]]*(#|!|$)' "$TERMS" | sed 's/[[:space:]]*$//' > "$TL"
if [ -s "$TL" ]; then
  tr '\n' '\0' < "$TXT" | xargs -0 grep -nH -o -i -w -F -f "$TL" -- 2>/dev/null | emit text term >> "$REPORT.t" && awk -F'\t' 'BEGIN{OFS="\t"}{$2="term:" tolower($5); print}' "$REPORT.t" >> "$REPORT"; rm -f "$REPORT.t"
  scan_bin term -i -w -F -f "$TL"
fi

# 5. E-mail addresses other than the public one
tr '\n' '\0' < "$TXT" | xargs -0 grep -nH -o -i -E '[[:alnum:]._%+-]+@[[:alnum:].-]+\.[[:alpha:]]{2,}' -- 2>/dev/null \
  | grep -v -i -F ":$KEEP_EMAIL" | emit text email >> "$REPORT"

# Allow list: reviewed hits that stay (optional file).
python3 -I - "$REPORT" "$ALLOW" <<'PY'
import re, sys, os
rep, allow = sys.argv[1], sys.argv[2]
rules = []
if os.path.exists(allow):
    for ln in open(allow, encoding="utf-8"):
        ln = ln.rstrip("\n")
        if not ln.strip() or ln.startswith("#"): continue
        lab, rx, *tx = ln.split("\t")
        rules.append((lab.strip(), re.compile(rx.strip()), re.compile(tx[0].strip()) if tx and tx[0].strip() else None))
rows = open(rep, encoding="utf-8", errors="replace").read().splitlines()
hdr, body = rows[0], rows[1:]
lines = {}
def whole(f, n):
    if not n.isdigit() or int(n) < 1: return ""
    if f not in lines:
        try: lines[f] = open(f, encoding="utf-8", errors="replace").read().split("\n")
        except OSError: lines[f] = []
    return lines[f][int(n) - 1] if int(n) <= len(lines[f]) else ""
def allowed(row):
    c = row.split("\t") + [""] * 5
    return any(lab == c[1] and rx.search(c[2]) and (tx is None or tx.search(whole(c[2], c[3]))) for lab, rx, tx in rules)
keep = [r for r in body if not allowed(r)]
open(rep, "w", encoding="utf-8").write("\n".join([hdr] + keep) + "\n")
print("make-public-copy: %d hit(s) left, %d allowed by %s" % (len(keep), len(body) - len(keep), os.path.basename(allow)), file=sys.stderr)
PY
[ $? -eq 0 ] || die "allow-list step failed"
HITS=$(($(wc -l < "$REPORT") - 1))

if [ "$HITS" -gt 0 ]; then
  echo "make-public-copy: NOT CLEAN. $HITS hit(s) in $OUT (from $REF ${SHA:0:7}). Report: $REPORT" >&2
  cut -f2 "$REPORT" | tail -n +2 | sort | uniq -c | sort -rn >&2
  exit 1
fi
echo "make-public-copy: clean. One commit, $got files ($((all - got)) left out by EXCLUDE), from $REF ${SHA:0:7}, in $OUT. Not pushed."
exit 0
