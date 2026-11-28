#!/usr/bin/env bash
# publish-public.sh: put the public copy of ScriptKitty on its public GitHub repo, first time or as an update.
#
#   tools/publish-public.sh OWNER/REPO [--dry-run]
#
# The mode comes from the target:
#   FIRST  (the target has no branches): push the copy's one commit as main.
#   UPDATE (the target has main): clone it, replace its tree with the copy, keep the target's own .vcallow and
#          .gitleaksignore (allowances there are added by a person, never by this script), and make ONE new commit
#          on top of its history, naming the source main sha. Nothing to change = exit 0, "public copy current".
# --dry-run stops before the commit/push: FIRST prints the copy's commit, UPDATE prints the diff stat.
#
# It stops at the first thing that is not right (exit 1, "REFUSED: ..."):
#   1. OWNER/REPO missing or malformed, or the private repo with history (getscriptkitty/scriptkitty).
#   2. main's site/check.py names a different public repo than the one given (a missing PUBLIC_REPO is a note).
#   3. tools/make-public-copy.sh does not exit 0 (1 = hits, 2 = could not check: both refuse).
#   4. The copy is not exactly one commit on one branch (main) with no remote.
#   5. The target is not PUBLIC (gh), or ls-remote fails, or it has branches other than main (UPDATE) or any (FIRST).
#   6. No executable pre-push hook would run for the push (the secret gate; this script never passes --no-verify).
#   7. UPDATE: the clone's main is not the main ls-remote reported, or the new commit's parent is not that main.
#   8. The push fails (it is never --force: a target that moved since the clone is refused by git itself),
#      or the target's main read back afterwards is not the commit pushed.
#
# Test seams (the test uses a local bare repo in place of GitHub):
#   SK_PUB_URL     push/clone url instead of https://github.com/OWNER/REPO.git; must be a local path or file://
#                  url, and then the gh visibility check is skipped.
#   SK_PUB_SRC     source repo (default: the repo this script is in).
#   SK_PUB_OUTBASE where the work folders go (default ~/.cache/sk-publish-public).
set -uo pipefail

PRIVATE=getscriptkitty/scriptkitty
die() { echo "publish: REFUSED: $*" >&2; exit 1; }

REPO=""; DRY=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1;;
    -h|--help) sed -n "2,$(( $(grep -n '^set -uo pipefail' "$0" | cut -d: -f1) - 1 ))p" "$0"; exit 0;;
    --force|-f) die "--force is never used";;
    -*) die "unknown option $a";;
    *) [ -z "$REPO" ] || die "one OWNER/REPO only"; REPO="$a";;
  esac
done

# 1
[[ "$REPO" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || die "give OWNER/REPO, got '${REPO}'"
[ "${REPO,,}" = "${PRIVATE,,}" ] && die "$REPO is the private repo with history; the public copy goes to a separate repo"
SRC="${SK_PUB_SRC:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null)}"
[ -n "$SRC" ] && [ -x "$SRC/tools/make-public-copy.sh" ] || die "no tools/make-public-copy.sh in source '$SRC'"
if [ -n "${SK_PUB_URL:-}" ]; then
  case "$SK_PUB_URL" in /*|file:///*) URL="$SK_PUB_URL"; LOCAL=1;; *) die "SK_PUB_URL must be a local path or file:// url";; esac
else
  URL="https://github.com/$REPO.git"; LOCAL=0
  command -v gh >/dev/null || die "gh not installed"
fi
GIT_AUTH=(-c credential.helper= -c credential.helper='!gh auth git-credential')
[ $LOCAL -eq 1 ] && GIT_AUTH=()

# 2
want=$(git -C "$SRC" show main:site/check.py 2>/dev/null | sed -n 's/^PUBLIC_REPO = "https:\/\/github.com\/\([^"]*\)"$/\1/p')
if [ -n "$want" ]; then
  [ "${want,,}" = "${REPO,,}" ] || die "main's site links to github.com/$want, not $REPO"
else
  echo "publish: note: main's site/check.py has no PUBLIC_REPO; the site does not link to $REPO" >&2
fi

# 3
SHA=$(git -C "$SRC" rev-parse --verify main^{commit} 2>/dev/null) || die "no main in $SRC"
OUT="${SK_PUB_OUTBASE:-$HOME/.cache/sk-publish-public}/run-$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$OUT" || die "cannot create $OUT"
"$SRC/tools/make-public-copy.sh" --ref main --out "$OUT/copy" --report "$OUT/report.tsv"; rc=$?
[ $rc -eq 0 ] || die "make-public-copy exited $rc (report: $OUT/report.tsv)"

# 4
C="$OUT/copy"
[ "$(git -C "$C" rev-list --all --count)" = 1 ] || die "copy has more than one commit"
[ "$(git -C "$C" for-each-ref --format='%(refname)' | tr '\n' ' ')" = "refs/heads/main " ] || die "copy has refs other than main"
[ -z "$(git -C "$C" remote)" ] || die "copy has a remote"
ONE=$(git -C "$C" rev-parse HEAD)

# 5
if [ $LOCAL -eq 0 ]; then
  vis=$(gh repo view "$REPO" --json visibility -q .visibility 2>/dev/null) || die "$REPO does not exist or gh cannot see it"
  [ "$vis" = PUBLIC ] || die "$REPO is $vis, not PUBLIC"
fi
heads=$(git "${GIT_AUTH[@]}" ls-remote --heads "$URL") || die "ls-remote $URL failed"
if [ -z "$heads" ]; then
  MODE=FIRST
else
  [ "$(printf '%s\n' "$heads" | cut -f2 | tr '\n' ' ')" = "refs/heads/main " ] || die "$REPO has branches other than main: $(printf '%s\n' "$heads" | cut -f2 | tr '\n' ' ')"
  MODE=UPDATE; TIP=$(printf '%s\n' "$heads" | cut -f1)
fi

# 6: the hook git will run for a push from folder $1
gate() {
  local hp hook
  hp=$(git -C "$1" config --get core.hooksPath 2>/dev/null)
  if [ -n "$hp" ]; then hp="${hp/#\~/$HOME}"; case "$hp" in /*) ;; *) hp="$1/$hp";; esac; hook="$hp/pre-push"
  else hook="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir)/hooks/pre-push"; fi
  [ -f "$hook" ] && [ -x "$hook" ] || die "no executable pre-push hook at $hook: the push would skip the secret gate"
  echo "publish: push gate: $hook -> $(readlink -f "$hook")"
}

if [ $MODE = FIRST ]; then
  echo "publish: FIRST. Copy of main ${SHA:0:7} is clean; one commit ${ONE:0:7}; target $REPO has no branches."
  gate "$C"
  [ $DRY -eq 1 ] && { echo "publish: --dry-run, not pushed. Copy: $C"; exit 0; }
  git -C "$C" "${GIT_AUTH[@]}" push "$URL" "$ONE:refs/heads/main" || die "push failed"
  NEW=$ONE
else
  P="$OUT/public"
  git "${GIT_AUTH[@]}" clone -q --branch main "$URL" "$P" || die "clone of $URL failed"
  [ "$(git -C "$P" rev-parse HEAD)" = "$TIP" ] || die "clone's main $(git -C "$P" rev-parse HEAD) is not ls-remote's $TIP"
  # Replace the tree: every tracked file goes, the copy's files come in, the target's own allowances come back.
  git -C "$P" rm -rq --cached . >/dev/null || die "git rm failed"
  find "$P" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} + || die "clearing the clone failed"
  (cd "$C" && tar --exclude=./.git -cf - .) | (cd "$P" && tar -xf -) || die "copying the copy into the clone failed"
  for f in .vcallow .gitleaksignore; do
    rm -f "$P/$f"
    if git -C "$P" cat-file -e "HEAD:$f" 2>/dev/null; then git -C "$P" show "HEAD:$f" > "$P/$f" || die "restoring $f failed"; fi
  done
  git -C "$P" add -f -A || die "git add failed"
  # The tree must be the copy's tree, except the two allowance files.
  git -C "$P" fetch -q "$C" main || die "fetching the copy's commit into the clone failed"
  d=$(git -C "$P" diff --cached --name-only "$ONE") || die "comparing the staged tree with the copy failed"
  bad=$(printf '%s\n' "$d" | grep -v -x -e '' -e .vcallow -e .gitleaksignore)
  [ -z "$bad" ] || die "staged tree differs from the copy outside the allowance files: $bad"
  if git -C "$P" diff --cached --quiet HEAD; then
    echo "publish: public copy current. $REPO main ${TIP:0:7} already holds main ${SHA:0:7}."; exit 0
  fi
  echo "publish: UPDATE. Copy of main ${SHA:0:7} is clean; $REPO main is ${TIP:0:7}. Change:"
  git -C "$P" diff --cached --stat HEAD
  gate "$P"
  [ $DRY -eq 1 ] && { echo "publish: --dry-run, not committed, not pushed. Clone: $P"; exit 0; }
  git -C "$P" -c user.name=ScriptKitty -c user.email=makers@scriptkitty.info -c commit.gpgsign=false \
    commit -q -m "Update to main $SHA" -m "Public copy of ScriptKitty main $SHA, made by tools/make-public-copy.sh and tools/publish-public.sh." \
    || die "commit failed"
  NEW=$(git -C "$P" rev-parse HEAD)
  [ "$(git -C "$P" rev-parse HEAD^)" = "$TIP" ] && [ "$(git -C "$P" rev-list --count "$TIP..HEAD")" = 1 ] || die "new commit is not one commit on $TIP"
  git -C "$P" "${GIT_AUTH[@]}" push "$URL" "HEAD:refs/heads/main" || die "push failed"
fi

got=$(git "${GIT_AUTH[@]}" ls-remote "$URL" refs/heads/main | cut -f1)
[ "$got" = "$NEW" ] || die "remote main is '$got', expected $NEW"
echo "publish: pushed ($MODE). $REPO main = $NEW (from main ${SHA:0:7}). Work folder: $OUT"
