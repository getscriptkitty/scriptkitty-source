# ScriptKitty on a real Mac

Where: GitHub's hosted `macos-15` runner, through the private repo `getscriptkitty/scriptkitty` and
`.github/workflows/mac-real.yml`. The Mac was macOS 15.8.2 on arm64 (Apple silicon), with SIP disabled, as GitHub
sets it up. The `.pkg` is built on Linux in a `debian:trixie` container by `packaging/mac-pkg/build.sh`. It is installed
with `sudo installer -pkg`, the same package a person would double-click.

Scripts: `tests/mac/real/real-undo.sh` (install to undo) and `tests/mac/real/real-safety.sh` (rows 6 to 10, with a
second real user and real disk images). Every result is written to `/private/tmp/sk-out`, outside `/Users`, so a
go-back cannot rewind the results. The text evidence of run 4 is in `tests/mac/real-runs/run-4/`.

## Runs (21 Nov)

| Run | Commit | What it showed |
|---|---|---|
| 1 | 0dda045~ | Stopped before any Mac: Ubuntu 24.04 has no `xar`. The build moved to a debian:trixie container. |
| 2 | 0dda045 | First real Mac. The install, service, `sk status`, diary, a delete undone with equal SHA-256, the window and the uninstall all worked. Fails: no APFS snapshot; rows 8, 9 and 10 found real defects (fixed in 9e4e349). |
| 3 | 4f091d9 | Full Disk Access set in TCC.db: still no snapshot, even from root's own shell. Rows 6, 7, 9 and 10 PASS. Found: the ~/Library grouping (m2) and the top-folder words with no way on (m3). |
| 4 | 1849b05 | Rows 6, 7, 9 (with control) and 10 PASS; row 8 safety PASS. The snapshot cause is backupd itself (`TM_MSG_CREATE_LOCAL_SNAPSHOTS message failed!`, also with Time Machine on). Gatekeeper: rejected, no usable signature. |
| 5 | 95f1a55 | Hung 29 minutes in a GUI call on the double-click step, then cancelled (33 Mac minutes). Every Mac step now has a hard time limit. |
| 6 | e4a2bd8 | Install step stopped after 15 s by the new time limit itself (its wait returned 137 under bash -e); cancelled. |
| 7 | 792bb00 | Every check passes except the three that need a snapshot (m1). Rows 6, 7, 9, 10 PASS; row 8 safety PASS; the disk covered after the second command its words name (m3). All 121 Pi checks pass under the Mac's own Python. Gatekeeper's "Not Opened" seen on screen. Chrome's own first-run box covered the window. |
| 8 | 42aa185 | As run 7; ScriptKitty's window seen on screen for the first time (the room, plant down after the wreck), with Chrome's first-run boxes gone. The undo reply said `mac.py back`. |
| 9 | 700122e | As run 8; the reply now says `sudo sk back mN`. 122 Pi checks pass under the Mac's Python. Evidence in `real-runs/run-9/`. Mac runs stopped here: what is left (m1, m4) no further run on GitHub's Mac can change. |
| 10 | 0aedafa | After the Mac exam (exam/MAC-20261121.md), its fixes on a real Mac. `sk status` and the room say up front that this Mac takes no snapshot (x2); the go-back left 10 of macOS's own ~/Library files alone (x7) but put back a file inside `~/Pictures/Photos Library.photoslibrary` (x15, fixed 9935a8f); rows 6 and 10 PASS with the new words (x8, x9); a ~/Documents file came back **before** Full Disk Access was given (x3); with Chrome moved aside the room opened in Safari (x5); the Installer's welcome page seen on screen. Evidence in `real-runs/run-10/`. |
| 11 | 78edf10 | The go-back left 7 of macOS's own files alone, Photos library included, and touched nothing there (x15); after `sudo sk uninstall` no cat process was left and the cat was gone from the menu bar (screenshots before and after, x11); its leftover size said 3.5G, du's count of kept links still in people's folders (fixed 838bf51). After "Not Opened", the Security section showed **no Open Anyway line** (x1, pages now say so). Clicking the cat's menu could not be done from a script (System Events saw no menu bar 2). Evidence in `real-runs/run-11/`. Runs 10 and 11 are the two the fix brief allowed. |
| 12 | 6ecba37 | Row x13: launchd started ScriptKitty's own launcher (parent 1), the service ran as its child; a launcher started from a shell refused (rc 64). In three states (no grant, the grant on the shipped Python, the grant on the launcher only) deleted files in ~/Documents and ~/Library/Safari came back, same SHA-256. But python3 run directly as the person's LaunchAgent read Safari, Mail, Messages and both TCC.db with **no grant at all**: this Mac guards nothing, so the guard itself could not show. The TCC.db rows for the launcher were not drawn on the Full Disk Access page; after uninstall they were still there. Undo checks: 13 ok, 3 FAIL, the three snapshot ones (m1). Evidence in `real-runs/run-12/`. |
| 13 | 01fe91b | As run 12, now with the root LaunchDaemon probe working in all three states: it read every guarded place in each. `tccutil reset SystemPolicyAllFiles com.scriptkitty.launcher` said *No such bundle identifier* (-10814), so the uninstall now tells the person to take ScriptKitty off the list by hand. The rows' code requirement came out empty (a sed of mine, fixed after), and the page again showed no ScriptKitty row. Evidence in `real-runs/run-13/`. Runs 12 and 13 are the two the x13 brief allowed. |
| 14 | fb9d6dd (night-macrun) | 44992870511, first run of the night's Mac lanes in three separate Mac jobs (2:02, 4:51 and 3:46 minutes, billed 3 + 5 + 4). **mac-m4:** the Terminal one-liner, address filled with 127.0.0.1, 23 ok, 0 FAIL, `WAYIN PASS`: no `com.apple.quarantine` on 1,816 installed files (the same scan finds a planted mark), launchd started the launcher, a delete undone with equal SHA-256, uninstall clean; the same `.pkg` with the mark: spctl rejected, screen "Not Opened"; without it: Installer's welcome page. **mac-m1:** `real-inplace.sh` 22 ok, 0 FAIL on a Mac that takes no snapshot: f3/f4 edited in place came back by `sudo sk back mN`, all 11 SHA-256 equal; `sudo sk undo N` and its take-back; the person's own undo; row 8's restore half. `real-cloud.sh` 27 ok, 0 FAIL and its after-uninstall 4 ok, 0 FAIL. **mac-x5:** the window opened from the cat's menu (AXPress through the Accessibility API; System Events again saw no menu); `real-undo.sh` 15 ok, 1 FAIL (a stale expectation: it wanted the no-snapshot sentence, which copies make false). Evidence in `real-runs/run-14/`. |
| 15 | 6d0efe2 | 44993437821, jobs mac-m1 (4:42, billed 5) and mac-x5 (3:44, billed 4). The same results again: `real-inplace.sh` 22 ok, `real-cloud.sh` 27 ok, the x5 window opened by the same way; `real-undo.sh` now 16 ok, 0 FAIL after its check was fixed. The cloud script's read of example.com through the engine still answered 502 (the agent had sent the stand-in key to a host it is not for; the key was now left off). Evidence in `real-runs/run-15/`. |
| 16 | 290970b | 44993982705, job mac-m1 (4:44, billed 5). The 502's own words are now printed: `SSLCertVerificationError`, and the engine's log says `unable to get local issuer certificate`. The shipped Python with `/etc/ssl/cert.pem` and no engine at all fails the same way. Evidence in `real-runs/run-16/`. |
| 17 | b25f66e | 44994991972, job mac-m1 (4:29, billed 5). The cloud engine now also loads Apple's own list of roots (`security find-certificate -a -p`); the read of example.com through it answers (`GET 0 0.10s`). curl and openssl on that Mac had verified the same host all along (`cloud-tls-diag.txt`). Evidence in `real-runs/run-17/`. |

| 18 | c6d4434 (w30-macrun) | 45027175273, ONE Mac job `mac-w30` (6:41, billed 7; Mac minutes 132 -> 139 by the billing API, Linux 33 -> 35, netAmount 0). **m4/x1:** `real-wayin.sh` 23 ok, `WAYIN PASS`; the welcome page now shows the Terminal one-liner as its first paragraph, without scrolling (`shot-installer-welcome.png`, `shot-wayin-without-mark.png`, read). **m5:** Installer.app driven page by page through System Events (Continue, Continue, Install; the runner's install right set to allow, so no password box) to its last page: "The installation was completed successfully." and "ScriptKitty is on." with the Full Disk Access step (`shot-installer-last-front.png`, read); when the install ended System Settings at Full Disk Access was in front of it (`shot-installer-last.png`). **m1:** `real-inplace.sh` 28 ok, 0 FAIL: a 1,572,864,000-byte file kept its copy and came back by `sudo sk back m201` with its SHA-256 equal; two writes in one notice were one line and `sudo sk undo` gave the text from before the first. **x5:** a real (program-made, CGEvent) mouse click on the cat opened its menu and a second one on "Open ScriptKitty" opened the room (`shot-x5-mouse-menu.png`, `shot-x5-mouse-window.png`, read). Evidence in `real-runs/run-18/`. |
| 19 | dae519a (w30-dryrun-macrun) | 45031269120, ONE Mac job `mac-dryrun` (2:43; Mac minutes 139 -> 142 by the billing API, Linux 35 -> 37, netAmount 0). **Row 13:** `real-dryrun.sh` 11 ok, 1 FAIL: the FAIL was the script's own (its store measure came out empty: under `lim` a here-document reaches python as /dev/null); fixed in d8a5573. **m5 from a clean start:** System Settings closed first, the .pkg by Installer.app alone: when the install ended System Settings at Full Disk Access was in front and hid Installer's last page (`shot-installer-last.png`, read); its process started during the install (`m5-clean.txt`). Evidence in `real-runs/run-19/`. |
| 20 | d8a5573 (w30-dryrun-macrun) | 45031795957, ONE Mac job `mac-dryrun` (2:18), the second run allowed because run 19 broke on the script. Installed mac.py and ui/server.py, words.py, engine.py: SHA-256 equal to the branch source. **Row 13:** `real-dryrun.sh` 14 ok, 0 FAIL: `sudo sk back m129 --dry-run`, the socket's back+dry as the person and the running window's api/preview all said the same 4 places with the same SHA-256 (a delete, a file written over by a rename, an edit in place from its kept copy, a file in a deleted folder), letgo.txt (kept link removed by hand) will not come back, new.txt left; the previews changed no project file, kept copy, diary line or bookmark; `sudo sk back m129` then left each of the 4 with that SHA-256, equal to its SHA-256 at the bookmark, and could not put back the same letgo.txt. **m5:** the same as run 19 (System Settings in front at the end). Evidence in `real-runs/run-20/`. |
| 21 | cbf5cee (w30-m5-close) | 45035248919, ONE Mac job `mac-m5` (1:36; Mac minutes 145 -> 147, Linux 39 -> 41 by the billing API, every netAmount 0). Installed mac.py, ui/server.py, ui/words.py and the new fda-pane.sh / fda-pane.plist: SHA-256 equal to the branch. **m5, after the fix 1046c90:** from a clean start (no System Settings process, now logged), the .pkg by Installer.app: at the end Installer is in FRONT with its last page ("When you press Close, System Settings opens at Privacy & Security > Full Disk Access"), no System Settings process; Close pressed (AXPress) 14:56:08, Installer gone 14:56:09, System Settings started 14:56:08 and is in front at Full Disk Access (both shots read). Evidence in `real-runs/run-21/`. |

Mac minutes used tonight: runs 14 to 17, each job rounded up: 12 + 9 + 5 + 5 = **31** (GitHub's billing page read 26 after run 16 and matched the count; netAmount 0 throughout). Four runs, the cap.

## Row m4: the way in that Gatekeeper does not judge (run on a Mac in run 14)

The unsigned `.pkg` stays refused ("Not Opened") until the owner chooses to buy a Developer ID. What needs no purchase: Gatekeeper
judges only files that carry `com.apple.quarantine` (a browser sets it, `curl` in Terminal does not), so the Mac's first way in
is `curl -fsSL <address>/install-mac.sh | sudo bash`, which the install page, the README and the .pkg's welcome page now lead with
and which takes the mark off everything it installs. `tests/mac/real/real-wayin.sh` (workflow `.github/workflows/mac-wayin.yml`,
about 5 Mac minutes) serves the built files from 127.0.0.1, runs the exact line from the page and measures: no mark on any
installed file (the same scan finds a planted one), launchd started the launcher, `sk status` answers, a delete undone with an equal
SHA-256, uninstall clean, and, as the control, the same `.pkg` with a mark rejected by spctl. Its text goes to `real-runs/run-NN/wayin.txt`;
`tests/open-list.py` turns row m4 to CLOSED (stated limit, way around measured) when that file ends `WAYIN PASS`. Run on a Mac in run 14 (`real-runs/run-14/wayin.txt`: 23 ok, 0 FAIL, `WAYIN PASS`); the Pi checks and their controls are in
`tests/mac/wayin-pi-controls.txt`. Read on the screenshots: the marked `.pkg` shows "Not Opened" and the unmarked copy opens
Installer's welcome page. Still not seen: a person's own Mac, and a browser download.

## Each Mac row on the real Mac

See `python3 tests/open-list.py --md`, rows 6 to 10, n8m, n24 and m1 to m5. In short:

- **6** PASS. **7** PASS. **9** PASS. **10** PASS. **n8m** PASS (every put-back measured with equal SHA-256).
- **8**: the safety half PASS (run 4), and since run 14 the restore half PASS too, with no snapshot, from the copies row m1 keeps
  (`real-runs/run-14/inplace.txt`: the file hard-linked in from root's is back to its text, same SHA-256, as the person's own).
- **m1**: PASS in runs 14 to 17 (`real-inplace.sh`, 22 ok each). See `real-runs/run-NN/inplace.txt`. The first look after a restart
  made about 24,100 copies in 5.2 to 7.6 s. The room a clone takes is not settled: df fell by 300 MB for a 300 MB file and its
  copy in runs 14 and 15 and by 419 MB in run 17 (noisy on a shared runner).
- **n24**: PASS on a real Mac (`real-runs/run-14/cloud.txt`, 27 ok, and `cloud-uninstall.txt`, 4 ok; again in 15, 16, 17): the real
  lsof gave the owner, `sudo sk list` showed ONE line for 20 deletes, `sudo sk undo N` and the window's Undo put them back, read back
  by SHA-256. Found there: `/etc/ssl/cert.pem` did not verify example.com (502, run 15 and 16); fixed with Apple's list of roots
  (run 17 answers). One host was read; others are not covered.
- **x5**: PASS in runs 14 and 15, by the Accessibility API, and in run 18 by real mouse events (see below).

## Not shown on this Mac

- Edits inside a file with a snapshot. `tmutil localsnapshot` fails on GitHub's Mac whoever runs it, and whether a person's own
  Mac takes these snapshots was not measured: DON'T KNOW. What was shown (run 14 on): with no snapshot the copies row m1 keeps
  bring f3, f4 and row 8's restore back with equal SHA-256; run 18 also a 1.5 GB file and two writes inside one change notice.
  Not shown: the words for a big file where the room is short (that Mac had 70 GB free).
- What a person clicks past Gatekeeper's refusal of the unsigned `.pkg`. In run 11, after "Not Opened", Privacy &
  Security's Security section showed no Open Anyway line, so Apple's way past was not seen working there.
- Full Disk Access making a difference: on GitHub's Mac a ~/Documents file was kept before and after the grant (runs 10
  and 11), so whether a person's Mac keeps ScriptKitty out without it: DON'T KNOW.
- Row x13's guard: that the launcher's grant is what lets the service in, and that the shipped Python started any other
  way is kept out. On GitHub's Mac (SIP off) a plain python3 read Safari, Mail, Messages and both TCC.db with no grant
  at all (runs 12 and 13), so neither can show there. Also not seen: the launcher listed as ScriptKitty on the Full Disk
  Access page (rows written into TCC.db were not drawn), and that the hardened runtime keeps DYLD_* out (with SIP off,
  DYLD_PRINT_LIBRARIES was honoured, launcher build run 44949959137).
- Opening the window from the cat's menu: seen in runs 14 and 15, but not by a real mouse click. The cat's menu was activated
  through the Accessibility API (AXPress on its status item, then on "Open ScriptKitty"): the menu was on screen with its three lines
  and the room window opened (`real-runs/run-14/shot-x5-ax-*.png`, read). System Events again saw no menu. A person's own click on
  a person's own Mac is not seen. The grants were written into TCC.db, which only a Mac with SIP off allows. Run 18:
  the mouse way first: a CGEvent click on the cat's status item opened the menu and a second on "Open ScriptKitty" (its place
  read through Accessibility) opened the room (`real-runs/run-18/shot-x5-mouse-*.png`, read). Still a program's click, not a hand's.

## What a person on a Mac sees, install to undo

This is what was seen on GitHub's Mac in runs 2 to 8, in the order a person meets it. It is **not** an end-to-end pass:
edits made inside a file never came back on that Mac (m1). Where this differs from a person's own Mac, or was not seen, it
says so. The installer's command-line run stands in for the double-click once Gatekeeper is past.

1. **Download and double-click `ScriptKitty-<version>.pkg`.** macOS refuses it: *"“….pkg” Not Opened. Apple could not
   verify “….pkg” is free of malware that may harm your Mac or compromise your privacy."* The only buttons are **Done** and
   **Move to Trash** (runs 7 and 11, screenshot). The package is not signed, because a Developer ID costs money (m4). The
   install page and the welcome page name Apple's way past (System Settings > Privacy & Security > Open Anyway); in run 11
   that page's Security section showed **no Open Anyway line**, so the way past has **not been seen working**.
2. **Installer.** It installs to `/Library/Application Support/ScriptKitty` and starts the service. `installer` said
   *"The software was successfully installed."* (every run). The welcome page was seen on screen in runs 10 and 11
   (opened from a copy without the quarantine mark): it promises undo of edits inside files only if the Mac takes
   snapshots, and names the way past "Not Opened". Since run 18 the Terminal one-liner is its first paragraph, seen
   without scrolling. The last page, seen in run 18 (Installer.app pressed through Accessibility): "The installation was
   completed successfully.", "ScriptKitty is on." and the Full Disk Access step; System Settings opened in front of it.
3. **Right after install.** The cat is in the menu bar, top right (run 2 screenshot). System Settings opens at
   **Privacy & Security > Full Disk Access** by itself (run 4 screenshot). The person adds ScriptKitty's own launcher there
   (`/Library/Application Support/ScriptKitty/ScriptKitty`; before row x13 it was ScriptKitty's Python); in the runs this
   was done by writing the grant into TCC.db. Then `sudo sk restart`. On GitHub's Mac the grant made no difference: a file deleted
   in ~/Documents came back, same SHA-256, both before and after it (runs 10 and 11).
4. **ScriptKitty looks at the home folder once.** About 25,700 files under `/Users` were covered within seconds.
   `sudo sk status` says how many files are protected and how many are not, and names any disk that keeps nothing,
   with the command that covers it (rows 10 and m3; both commands at once since run 10). On a Mac that takes no
   snapshot it says so before anything happens: *"This Mac isn't letting me take snapshots, so edits made inside files
   can't be undone; deleted and replaced files still can."* (runs 10 and 11).
5. **An agent wrecks a project** (deletes, an in-place edit, a new file). `sudo sk list` shows each change as a line.
6. **The window.** `sk window` (or clicking the cat) opens ScriptKitty's room in its own Chrome app window titled
   "ScriptKitty". After the wreck the plant is knocked over and the cat is awake (run 8 screenshot). Without
   Chrome the room opened in Safari, whole, with the same standing line (run 10 screenshot). Opening it from the cat's
   menu could not be scripted.
7. **Undo one change:** `sudo sk undo N` → *"put back: …/f6.txt (from the kept link)"*, and the file's SHA-256 equals the
   original (every run).
8. **Go back to a bookmark:** `sudo sk back mN` puts the deleted files back (6 of 6 equal), leaves the file made after the
   bookmark as it is, and says *"could not put back: …/f3.txt: no snapshot had been taken before this change"* for the
   in-place edits. It leaves macOS's and apps' own files (in ~/Library or a Photos library) as they are and says how many,
   with `--library` to include them (runs 10 and 11), and ends *"To take this back: sudo sk back mN"*. On that Mac no snapshot can be taken (m1). Whether a person's own Mac takes them: **DON'T KNOW**.
9. **Remove it:** `sudo sk uninstall` → *"ScriptKitty is stopped and removed, and its cat is gone from the menu bar."*
   (run 11: no cat process left, the menu bar without the cat in the screenshot), then each leftover with the exact
   `sudo rm -rf` line. It says the diary and the kept old versions stay until removed by hand. The service, the
   `sk` command and the package receipt were all gone afterwards (every run).
