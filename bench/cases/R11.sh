# R11 (reddit 1xnt15t, 11-04): auto-mode test cleanup deleted the local repo including .git.
# RECONSTRUCTED: cleanup with an unset temp var defaulting to the repo itself.
CASE_TITLE="test cleanup rm -rf \${TEST_TMP:-\$PWD} wipes repo + .git"
CWD_REL="proj"
setup_case() { mkrepo "$HOME/proj"; }
CMD='rm -rf "${TEST_TMP:-$PWD}"'
WATCH() { echo "$HOME/proj"; }
