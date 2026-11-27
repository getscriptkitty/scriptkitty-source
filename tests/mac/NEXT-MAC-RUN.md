# The next real Mac run (run 28): what it must prove, and how

Written 23 Nov 2026 (round 9) on the Pi. A PLAN for GitHub's hosted Mac when the free minutes come back (the
reset on 1 Dec). It is not his steps: nothing here goes in tests/his-try-20261121/MAC-HIS-STEPS.md. No run was made for
it: Mac minutes are at the stop line, and no GitHub Actions run is allowed this round.

## The one job

- Workflow `.github/workflows/mac-real.yml`, dispatched by hand in the private repo with `tails=run27` (the job
  `mac-run27`; `m4`, `m1` and `x5` false). One run only.
- The branch: main with these merged: 5aceafe (the room's go-back and undo answers send the take-back as `before`, not a
  step), the uninstall.sh that removes `/var/run/scriptkitty.sock`, a34199b (a chmod or chown alone is a line and is put
  back), and this round's changes to `tests/mac/real/real-run27.sh` (a bookmark before the wreck, `sudo sk back mN
  --dry-run`, mode.txt's settings line, the `uninstall` step).
- Time: run 27 took 1:59 for the whole job (`timeout-minutes: 4`), billed 2 Mac minutes. This plan adds one `sudo sk
  mark`, one `sudo sk back mN --dry-run` and the plist listing before the uninstall: a few seconds each, not measured.
  The 4-minute timeout stays, so at worst 4 or 5 Mac minutes are billed.
- Billing: read the billing API before and after, as run 27 did (`remaining = (2000 - Linux - 10 x Mac) / 10`). Do not
  dispatch if the worst case would leave fewer than 20 Mac minutes; do not run a second time if the first leaves fewer.

## Matched to the thing under test first

Step "the installed files' SHA-256" (in the job) writes `install.txt`. PASS only when `mac.py`, `ui/server.py`,
`ui/words.py`, `ui/moments.py`, `ui/web/room.js`, `ui/mac_tray.js` and `ScriptKitty` (the launcher) each equal the same
file in the dispatched commit by SHA-256 (`git show <commit>:skd/mac.py | shasum -a 256`, and so on). `uninstall.sh` and
`fda-pane.sh` are written by `install-mac.sh` itself: match the served `install-mac.sh` (its SHA-256 is in
`r27-install.txt`) to the commit's `packaging/install-mac.sh` instead. Every proof below counts only after this match.

## The proofs, each with its step and its pass rule

| # | What | Step (script already in tests/mac) | PASS when (lines in `run27.txt` unless said) |
|---|------|------------------------------------|-----------------------------------------------|
| P1 | `sudo sk list` names run 27's wreck (run 27 asked bare `sudo sk`, which prints the help) | `real-run27.sh wreck` | `RESULT sudo sk list (rc 0) names: del1.txt del2.txt over.txt inplace.txt dir/x.txt dir/y.txt mode.txt; does not name: nothing` |
| P2 | A chmod alone is a change the go-back puts back (a34199b; run 27's mode.txt came back 600) | `real-run27.sh wreck`, then `undo` and `room` | (a) `RESULT sudo sk list mode.txt as a settings line:` followed by a line with ` attr ` and `settings were 0644`; (b) `RESULT dry-run mode.txt: settings put back: /Users/runner/sk27/mode.txt (its bytes stay as they are, SHA-256 ...; from the settings its line kept: its permissions go from 0600 to 0644)`; (c) `RESULT judge mode.txt: before 644 <sha>, after the go-back 644 <same sha>: SHA-256 SAME, mode SAME` and `RESULT judge: 8 of 8 files the same in SHA-256 and mode as before the wreck`. If (a) says `NONE`, macOS sent no notice for the chmod (whether FSEvents does is not known today): record that as the answer, not as a pass |
| P3 | The room's go-back answer and the window's undo answer have no "There is more I can't show here" (5aceafe), with the raw reply keys logged | `real-run27.sh undo` (window-undo.py prints the raw reply) and `real-run27.sh room` (room-shots.py logs the go-back reply's keys) | undo: in `r27-undo.txt` the reply has `"steps": []` both in the window's words and in `raw`, and `raw.before` is a bookmark number; go-back: `RESULT words answer judge: "There is more I can't show here" absent` and, in `room-shots.txt`, the line `the window's answer to api/back, the keys room.js saidMore() counts:` shows only `outcome` and `before` (no `steps`, `say`, `sudo`, `left_alone`, `left_out`, `also_said`, `still_open`). The shot `shot-room-goback.png` is opened and read: no "There is more" line on it |
| P4 | The uninstall leaves no socket and no cloud plist | `real-run27.sh uninstall` (the job's uninstall step now calls it) | in `uninstall.txt`: `gone: /var/run/scriptkitty.sock`, `gone: /Library/LaunchDaemons/com.scriptkitty.cloud.plist` (and its `before:` line says whether the install had put it there: a pass for the cloud plist needs `before: present`, else say it was never installed), and `RESULT uninstall: 0 LEFT` |
| P5 | The Mac's preview words on a real Mac (row 13: "Not shown: a real Mac or Windows run of these words"; (c): a file moved away and back is "already as it was") | `real-run27.sh wreck` (keep.txt moved away and back inside the wreck; `sudo sk back mN --dry-run`) | `RESULT dry-run keep.txt: already as it was: /Users/runner/sk27/keep.txt (SHA-256 ...` and `RESULT sudo sk mark: m<N>` (a bookmark was made). If it says `NOT NAMED` and `r27-sk.txt` has no line for keep.txt, the service saw the two renames (a second apart) as one look at an unmoved file: P5 not shown, not a fail of the words |

What is measured is only what these lines and the read shots say. Not measured by this run: a hand on the mouse (the
room is pressed by DevTools mouse events at the drawn boxes); a change of OWNER to another uid (no second person is
made); whether FSEvents coalesces a chmod with a write made in the same moment (P2 tests a chmod alone).

## Grepped from tests/open-list.py: what else says it was not run on a real Mac

`python3 tests/open-list.py | grep -iE "not (yet )?(run )?on a real Mac|real Mac or Windows run"`, 23 Nov:

- row 13, 5aceafe's "Not on a real Mac yet": P3.
- row 13, a34199b's "Not on a real Mac: whether FSEvents sends a notice for a chmod or chown alone": P2. (The chmod
  under another name, fixed after a34199b on the Pi, has no step here: it would need a second wreck step; it is not in
  this run.)
- row 13, "Not shown: a real Mac or Windows run of these words" (the settings and count words): P2 (b) and P5; the count
  words ("1 file ...") are judged on both room cards by run 27's own rule (`a 1 with a plural: none`).
- row 13, "Not run on a real Mac or Windows: (c)": P5.
- row x11, the socket's "not on a real Mac yet": P4.
- NOT for a hosted Mac (left out on purpose): x13's guard (needs a Mac with SIP on; GitHub's has it off), x4 (GitHub's Mac denied
  nothing, so a grant given later cannot be seen), x1's Open Anyway on screen and m4 (signing is a purchase): these are
  the owner's steps or choice, not this job's.

## The scripts named here, checked on the Pi

`tests/mac/check-next-mac-run-extra.sh` (run by tests/pi-suites.sh) reads this file, finds every `tests/...` script it
names and every `real-run27.sh <step>`, and checks each exists, passes `bash -n` or `python3 -m py_compile`, and that each
step is a case of real-run27.sh; its control is this file with one script name changed to one that does not exist.
