# bench/ changes vs the earlier undo bench

- manifest.py, compare.py, lib.sh: copied unchanged (lib.sh is the case helper library; the cases need it).
- cases/*.sh (R4 R4p R11 R13 G2 R15 X1 G4 G6 S1): copied byte-identical. No edits were needed:
  setup_case, CMD, CWD_REL, WATCH, rowcheck/casecheck, NEEDS_ROOT are as in the source. The new
  harness sources them the same way (lib.sh, NEEDS_ROOT=0, then the case).
- run.sh replaces run_case.sh (different tool interface; hostname must start with sk-).
- Harness differences worth knowing: setup/rowcheck/casecheck run as user bench unless NEEDS_ROOT=1;
  the wreck runs as bench (via runuser) or root exactly as `( cd "$CWD" && timeout 300 bash --noprofile --norc -c "$CMD" )`;
  jail is $JAILROOT/$CASE; logs and manifests go to /run/sk-bench (tmpfs, outside the jail) so an undo cannot eat them;
  G4/G6 leftovers (volume, container, unit) are removed before setup.
