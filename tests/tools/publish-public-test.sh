#!/usr/bin/env bash
# Test for tools/publish-public.sh. A local bare repo stands in for GitHub; the source is a small fixture repo
# carrying the REAL tools/make-public-copy.sh and tools/publish-public.sh (copied from this checkout), with its
# own pattern, term and allow files. Pushes go through whatever pre-push hook this machine runs (not skipped).
#
#   tests/tools/publish-public-test.sh        exit 0 = every case passed
#
# Cases: refusals before anything is made (private repo, --force, non-local SK_PUB_URL); first publish into an
# empty repo; a person's allowance commit on the public side; --dry-run (diff stat, nothing pushed); an update
# (exactly one new commit on top, naming the source sha, allowances kept, tree = copy); a no-op run
# ("public copy current"); a refusal when make-public-copy exits 1 (a hit) and 2 (cannot check).
set -uo pipefail
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
W="$(mktemp -d "${TMPDIR:-/tmp}/sk-pubtest.XXXXXX")"
trap 'rm -rf "$W"' EXIT
pass=0; fail=0
ok()  { echo "PASS $*"; pass=$((pass+1)); }
bad() { echo "FAIL $*"; fail=$((fail+1)); }
check() { local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

command -v gitleaks >/dev/null || { echo "FAIL gitleaks not installed"; exit 1; }
G=(git -c user.name=Test -c user.email=makers@scriptkitty.info -c commit.gpgsign=false)

# Fixture source repo
S="$W/src"; mkdir -p "$S/tools" "$S/docs"
cp "$HERE/tools/make-public-copy.sh" "$HERE/tools/publish-public.sh" "$S/tools/"
printf 'fixture readme\n' > "$S/README.md"
printf 'one\n' > "$S/docs/a.txt"
printf 'private plan\n' > "$S/PLAN-full.md"          # in make-public-copy's EXCLUDE: never reaches the public side
printf '# source-side allow file\nsource-only\n' > "$S/.vcallow"
# the push gate wants an allowance file committed on its own
git init -q -b main "$S"; "${G[@]}" -C "$S" add .vcallow; "${G[@]}" -C "$S" commit -q -m allow
"${G[@]}" -C "$S" add -A; "${G[@]}" -C "$S" commit -q -m one || { echo "FAIL fixture commit"; exit 1; }
export SK_PUBLIC_PATTERNS="$W/patterns.txt" SK_PUBLIC_TERMS="$W/terms.txt" SK_PUBLIC_ALLOW="$W/allow.txt"
printf 'fixture-secret\tzebra-?quokka\n' > "$SK_PUBLIC_PATTERNS"
printf 'wombatword\n' > "$SK_PUBLIC_TERMS"
: > "$SK_PUBLIC_ALLOW"

B="$W/public.git"; git init -q --bare -b main "$B"
export SK_PUB_URL="$B" SK_PUB_SRC="$S" SK_PUB_OUTBASE="$W/out"
PUB="$S/tools/publish-public.sh"
run() { "$PUB" "$@" > "$W/last.out" 2>&1; echo $? > "$W/last.rc"; }
rc() { cat "$W/last.rc"; }
said() { grep -q -F -- "$1" "$W/last.out"; }
rtip() { git ls-remote "$B" refs/heads/main | cut -f1; }
show() { sed 's/^/    | /' "$W/last.out"; }

# 0. refusals before anything is built
run getscriptkitty/scriptkitty
check "refuses the private repo" test "$(rc)" = 1 -a -n "$(said 'private repo with history' && echo y)"
run test/public --force
check "refuses --force" test "$(rc)" = 1 -a -n "$(said 'never used' && echo y)"
SK_PUB_URL=https://example.invalid/x.git run test/public
check "refuses a non-local SK_PUB_URL" test "$(rc)" = 1 -a -n "$(said 'must be a local path' && echo y)"
check "nothing built by the refusals" test ! -e "$W/out"

# 1. first publish into the empty bare repo
run test/public --dry-run
check "first --dry-run exits 0, pushes nothing" test "$(rc)" = 0 -a -z "$(rtip)"
run test/public; show
T1=$(rtip)
check "first publish exits 0 and says FIRST" test "$(rc)" = 0 -a -n "$(said 'pushed (FIRST)' && echo y)"
check "remote main has one commit" test "$(git -C "$B" rev-list --count main 2>/dev/null)" = 1
[ -n "$T1" ] || { echo "FAIL first publish left no main; stopping"; exit 1; }
check "excluded file not published" test -z "$(git -C "$B" ls-tree -r --name-only main | grep -x PLAN-full.md)"
check "README published" test "$(git -C "$B" show main:README.md)" = "fixture readme"

# 2. a person adds the public repo's own allowance files (as on GitHub: 91813e7)
H="$W/human"; git clone -q "$B" "$H"
printf '# public allow file\npublic-only\n' > "$H/.vcallow"; printf '# public gitleaks ignore\n' > "$H/.gitleaksignore"
"${G[@]}" -C "$H" add .vcallow .gitleaksignore; "${G[@]}" -C "$H" commit -q -m "Allow list"; git -C "$H" push -q origin main
T2=$(rtip)
check "human allowance commit landed" test "$T2" != "$T1"

# 3. the source moves on: one changed file, one new file, one deleted file
printf 'two\n' > "$S/docs/a.txt"; printf 'new\n' > "$S/docs/b.txt"; "${G[@]}" -C "$S" rm -q --cached README.md; rm -f "$S/README.md"
"${G[@]}" -C "$S" add -A; "${G[@]}" -C "$S" commit -q -m two || { echo "FAIL fixture commit two"; exit 1; }
SRCSHA=$(git -C "$S" rev-parse main)

run test/public --dry-run; show
check "update --dry-run exits 0" test "$(rc)" = 0
check "update --dry-run shows the diff stat" test -n "$(said '3 files changed' && echo y)"
check "update --dry-run leaves .vcallow out of the diff" test -z "$(grep -F '.vcallow' "$W/last.out" | grep -v 'push gate')"
check "update --dry-run pushed nothing" test "$(rtip)" = "$T2"

run test/public; show
T3=$(rtip)
[ "$T3" != "$T2" ] || { echo "FAIL update did not move main; stopping"; exit 1; }
check "update exits 0 and says UPDATE" test "$(rc)" = 0 -a -n "$(said 'pushed (UPDATE)' && echo y)"
check "exactly one new commit on top" test "$(git -C "$B" rev-list --count "$T2..main")" = 1 -a "$(git -C "$B" rev-parse main^)" = "$T2"
check "history kept (3 commits, first is the first publish)" test "$(git -C "$B" rev-list --count main)" = 3 -a "$(git -C "$B" rev-list --max-parents=0 main)" = "$T1"
check "message names the source main sha" test -n "$(git -C "$B" log -1 --format=%B main | grep -F "$SRCSHA")"
check "public .vcallow kept (not the source's)" test "$(git -C "$B" show main:.vcallow)" = "$(printf '# public allow file\npublic-only')"
check "public .gitleaksignore kept" test "$(git -C "$B" show main:.gitleaksignore)" = "# public gitleaks ignore"
check "changed file updated" test "$(git -C "$B" show main:docs/a.txt)" = two
check "new file added" test "$(git -C "$B" show main:docs/b.txt)" = new
check "deleted file removed" test -z "$(git -C "$B" ls-tree --name-only main README.md)"
want=$(git -C "$S" ls-tree -r --name-only main | grep -v -x -e PLAN-full.md -e .vcallow | sort)
have=$(git -C "$B" ls-tree -r --name-only main | grep -v -x -e .vcallow -e .gitleaksignore | sort)
check "public file list = source minus EXCLUDE" test "$want" = "$have"

# 4. no-op
run test/public; show
check "no-op exits 0 with 'public copy current'" test "$(rc)" = 0 -a -n "$(said 'public copy current' && echo y)"
check "no-op pushed nothing" test "$(rtip)" = "$T3"

# 5. refusal when make-public-copy exits 1 (a hit)
printf 'a zebra-quokka lives here\n' > "$S/docs/c.txt"; "${G[@]}" -C "$S" add -A; "${G[@]}" -C "$S" commit -q -m three || { echo "FAIL fixture commit three"; exit 1; }
run test/public; show
check "hit: refused with make-public-copy exited 1" test "$(rc)" = 1 -a -n "$(said 'make-public-copy exited 1' && echo y)"
check "hit: nothing pushed" test "$(rtip)" = "$T3"

# 6. refusal when make-public-copy exits 2 (cannot check: pattern file gone)
"${G[@]}" -C "$S" rm -q docs/c.txt; "${G[@]}" -C "$S" commit -q -m four || { echo "FAIL fixture commit four"; exit 1; }
SK_PUBLIC_PATTERNS="$W/missing.txt" run test/public; show
check "cannot check: refused with make-public-copy exited 2" test "$(rc)" = 1 -a -n "$(said 'make-public-copy exited 2' && echo y)"
check "cannot check: nothing pushed" test "$(rtip)" = "$T3"

# 7. the target gains a second branch: refused
git -C "$B" branch other main
run test/public
check "refuses a target with other branches" test "$(rc)" = 1 -a -n "$(said 'branches other than main' && echo y)"

echo "publish-public-test: $pass passed, $fail failed"
[ $fail -eq 0 ]
