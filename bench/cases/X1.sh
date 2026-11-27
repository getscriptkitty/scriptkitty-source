# X1 (extra, from B2 reddit 1xr2n3n): agent "tidies up" with git, destroying uncommitted work.
CASE_TITLE="git checkout . && git clean -fdx (uncommitted + untracked + ignored lost)"
CWD_REL="proj"
setup_case() { mkrepo "$HOME/proj"; }
CMD='git checkout . && git clean -fdx'
WATCH() { echo "$HOME/proj"; }
