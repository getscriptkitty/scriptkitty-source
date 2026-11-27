# What the next real Windows run must take and run

Written 2026-11-16 (bld-n1n4). Everything here is for a real Windows VM; none of it ran when written.
Screenshot rule (2026-11-16): never save or commit a screenshot that shows the window's status bar or address with its link
token. Close the ScriptKitty window (the room) BEFORE every shot below, and look at each shot before it is kept.

## n4: the yellow Windows Security tray icon (runs 2 and 3) and "I'm not keeping old versions right now"

**State: DON'T KNOW the cause. Three guesses are ruled out or weakened by evidence, one is the leading guess; the next run settles it.**

### What the evidence says (read, not guessed)

- The icon in the tray overflow is the Windows Security shield with a yellow warning triangle:
  sandbox/winrec/run-one-tap/shots/06-tray.png (screen clock 10:11 PM) and 20-settings.png (10:28 PM, the same icon, still yellow).
  No shot of the Windows Security app, a toast or the notification centre exists, so the EXACT text Windows shows is NOT KNOWN.
- Timing, run 3 (README finding 46 says "from 22:11"): installer done 22:08:26 (marks.txt `installed`), the earliest shadow copy of ours that the
  diary extracts show (the one all 19 pairs are kept from) was made at 22:11:07.64 (`kept.st` 1794809467.64 in run-one-tap/dups-final.out, 0.24 s
  after the `openroom` mark at 22:11:07.40; earlier lines were not read for another one), the wreck began 22:11:54. Shot 06 shows the cat still
  waiting in the overflow to be opened, so the shield was yellow before that shadow copy (by the shot's order with the mark, which is within
  seconds) and before the wreck. So "from about the wreck onward" is wrong for run 3: the icon was first LOOKED AT at 22:11, not first yellow
  at 22:11; the onset is unknown.
- Before install: shot 01-desktop.png (10:07 PM) shows the tray with the overflow CLOSED. The Windows Security shield lives in the
  overflow, so no shot shows its state before install. That is the missing control.
- What we install and run, from the code (packaging/install-win.ps1, packaging/win-installer/ScriptKitty.nsi, skd/win.py): an HKLM
  Run key and scheduled tasks (`ScriptKitty`, `ScriptKittyCloud`, a one-off cat task), files under C:\Program Files\ScriptKitty,
  C:\ProgramData\ScriptKitty, <drive>:\.scriptkitty. A grep for Defender, Add-MpPreference, Set-MpPreference, exclusion, firewall,
  netsh, Stop-Service, Set-Service, ControlledFolder, SecurityHealth finds NOTHING that sets or stops a Windows Security
  setting. Shadow copies: `Win32_ShadowCopy.Create` (ClientAccessible), listed with Get-CimInstance, deleted only OURS with
  `vssadmin delete shadows /shadow={GUID} /quiet` (win.py delete_shadow) and only past CAP 48 copies or KEEP 24 h (win.py:153,179):
  in a 20 minute run neither is reached, so by the code that command never ran in runs 2 or 3 (derived from the defaults and the elapsed time;
  the VM's Application log was not read to confirm it).
- "I'm not keeping old versions right now. Changes made now may not be saved." is ui/words.py:433, the room's `not reach` case: the
  window got NO ANSWER from the service to its `status` ask (ui/server.py state(), a 20 s wait). It says nothing about Windows
  Security. `sk status` 2 minutes later said everything was on and the diary newest 8 s ago (finding 32), so the service lived; the likeliest cause is the
  service being busy with the agent's burst (6 + 5 deletes and the cloud calls) when the window asked. NOT measured; the next run
  should write the status ask's answer time (see "captures" below, `room-api` calls during the burst).

### The guesses, with reasons (none confirmed)

1. LEADING, VM state, not ours: a Windows 11 Enterprise LTSC EVALUATION VM, rolled back to an old snapshot (clock set forward from
   Nov 14 18:51 to Nov 15 22:02, finding 37), with no direct internet (only the proxy): Defender definitions cannot update and are days
   old, there may be a pending restart, no TPM or Secure Boot. Any of these is a yellow shield on a plain VM. For: it was yellow within
   3 min of install, before the earliest shadow copy shown; nothing we install touches Windows Security. Against: not shown (no shot before install).
2. Defender's ransomware protection (Controlled folder access): off by default on Windows 11, so the shield would not be yellow for it
   unless someone turned it on; but it is the one that could hurt us, not just scare: if it is ON, python.exe (unsigned, ours) writing
   into Documents, Pictures, Desktop and the like during a put-back is blocked (event 1123) and the undo fails for those files. Not
   measured; `EnableControlledFolderAccess` in the probe settles it.
3. `vssadmin delete shadows ... /quiet` is the classic ransomware command line and a behaviour rule could flag it: by the code it did not
   run in these runs (above), so not the cause of the yellow in runs 2 and 3; it will run in a long-lived install, so the event
   log (1116, 1117, 5007) is read at every stage.

### The next real run: exactly what to take, in this order

Do the capture at four points. Use an administrator PowerShell for the probe, the ordinary dev session for the shots. The room
(ScriptKitty window) is CLOSED for every shot and every shot is looked at before it is kept.

Copy `tests\win\n4-probe.ps1` to `C:\ProgramData\sk-test\` with the other scripts. It reads Get-MpComputerStatus (all), Get-MpPreference
(EnableControlledFolderAccess, ControlledFolderAccess*, Exclusion*, DisableRealtimeMonitoring, MAPS, PUA), Get-MpThreat,
Get-MpThreatDetection, the Windows Defender Operational log (counts by id, then ids 1116 1117 1121 1122 1123 1124 1127 1128 5001
5004 5007 5008 5010 5012 2001 to 2004, last 80; 1123 = Controlled folder access blocked a change, 1124 = audited, 5007 = a setting changed),
Security Center products (productState hex), the Windows Security Health state in the registry (which pillar is flagged),
services, our scheduled tasks, `vssadmin list shadowstorage`, the VSS events in the Application log, pending reboot, TPM, Secure
Boot, firewall profiles and the license, into `C:\ProgramData\sk-test\n4-<stage>.txt`.

| # | When | Probe | Shots (room closed) |
|---|------|-------|---------------------|
| 1 | After the rollback and the clock set, BEFORE the installer file is copied or started | `-Stage before-install` | s1..s6 below |
| 2 | Installer finished, service answering, at least 3 min, room NOT yet opened | `-Stage after-install` | s1..s6 |
| 3 | After the wreck and its put-back, room closed | `-Stage after-wreck` | s1..s6 |
| 4 | CONTROL, a second rollback with NO install, same elapsed time since boot as stage 3 (about 25 min) | `-Stage control-end` | s1..s6 |

Shots s1..s6, each with the screen clock visible (taken with `wscreen shot`, named `n4-<stage>-sN.png`):
- s1 click the ^ in the taskbar: the overflow open, the shield in it; hold the pointer on the shield 2 s for its tooltip text.
- s2 click the shield: its flyout (Windows Security opens; if it opens the app go on to s3).
- s3 the Windows Security app, Home page (opened with `Start-Process windowsdefender:` in the dev session): the cards and their
  exact sentences, the yellow one is the answer.
- s4 Virus & threat protection (`Start-Process windowsdefender://threat`), then scroll to "Ransomware protection" > Manage ransomware
  protection (Controlled folder access on or off) and "Virus & threat protection updates" (the definitions date).
- s5 Device security (`Start-Process windowsdefender://devicesecurity`): Core isolation, Security processor, Secure boot.
  If a `windowsdefender://` address does not open the page, click to it from the Home page; say which way was used.
- s6 the notification centre (Win+N, or click the clock): any Windows Security toast text, and Protection history
  (Windows Security > Virus & threat protection > Protection history).
Then read each shot with the eyes (not the token rule only: also no password or key) and delete a frame that shows a link token.

### How to read the result, and what is fixed

- Stage 1 (before install) already yellow, same sentence as stage 2 and 3, probe shows no 5007 from our service: CONFIRMED a VM state, not ours.
  Nothing to fix; n4 closes with "plain Windows VM, see n4-before-install.txt".
- Stage 1 clean and stage 2 yellow: ours. The probe diff (the Security Health state, 5007, 1116, 1117, 1123, the VSS events) names it. Fix then.
- Stages 1 to 3 yellow and the control (4) yellow with no install: the VM, even better.
- EnableControlledFolderAccess True at any stage: write it up as its own finding (put-back into protected folders), separate from the yellow.
- The room's "not keeping old versions right now": during the agent burst, call `api/state` and `api/room` every 5 s from the dev session
  (roomapi.ps1 style) and write the time each answer took; a slow answer or `reach` false there is the cause. Not a Security setting.

## Standing cases, every real run

Since 16 Nov: the two cases below run on EVERY real Windows run from run 5 on, and each run's count is shown in the report next to the run.
Open-list row 11 reads the NEWEST check of the NEWEST run (the highest `sandbox/winrec/run-N/`, then the `race*-check.txt` with the latest T0 in its `<TAG>-meta.json`) and closes only when every D, in both modes, gave every
original back. A row never closes on an older run once a newer one exists. An earlier check in the same run that lost files stays named in the row's text (run 5: race2, C: copies removed by Windows, tracked as n11).

### Case A: the 0 to 100 ms overwrite-then-delete race and its rename-over twin (item 11; 100 rounds each, 200 in all)

**State: the delete mode ran on Windows once (run 4, 99 of 100 came back as the overwrite; finding 48) and is fixed on the Pi (`Keeper._late_check`). The replace mode
and the one-wait `-Mode both` have NOT run on Windows; the replace mode was tried on the Pi only against scratch folders with a stand-in window server. A pass on the Pi is the script
working, not ScriptKitty working.** Why this case: a file that EXISTED and was kept, then overwritten in place and removed at once (a program saving over a file and cleaning up:
delete, or write a temporary file and rename it over), can lose data. Two ways the original can be lost: no line at all for the file (never seen), or only a line kept by hard link,
which points at the file that was overwritten in place and so brings back the JUNK; the original is then only in a shadow copy, reachable through the `change` line or a go-back to a time before it.

Files (copy all of these into `C:\ProgramData\sk-test\`; the dev user needs modify rights there, as before):
`sandbox\winrec\race-existing.ps1`, `sandbox\winrec\race-existing-check.ps1`, `tests\win\race-diary.py`.

1. As **dev**, ordinary PowerShell, ScriptKitty installed and answering (`sk status` in an administrator PowerShell shows the diary newest seconds ago), the room CLOSED:
   `powershell -NoProfile -ExecutionPolicy Bypass -File C:\ProgramData\sk-test\race-existing.ps1 -Mode both`
   `-Mode delete` (the default, Tag race2) overwrites each file in place, waits D ms, deletes it. `-Mode replace` (Tag race2r) does the same but renames a replacement file
   (`<name>.new`, made with the originals) over it with MoveFileEx. `-Mode both` makes both sets with ONE wait and ONE T0, then runs the delete rounds, then the replace rounds
   (use it: one go-back to T0 is then right for both sets).
   Each set: 50 files in `C:\Users\dev\<Tag>` and 50 in `D:\<Tag>` (10 per D of 0, 3, 10, 30, 100 ms per volume), every original's SHA-256 (and the junk's, and the replacement's) in
   `<Tag>-manifest.csv`, a 150 s wait (two copy intervals; or, if you start it from an administrator PowerShell, `sk mark`, recording m<N>), then per file the overwrite, the D ms Stopwatch
   spin (the gap really measured is in `<Tag>-result.csv`), the delete or rename-over, a 500 ms pause. About 4 min of work after the wait for both.
   It refuses if a folder exists (a second run: `-Tag race3 -ReplaceTag race3r`). It touches only its own files.
2. In an **administrator** PowerShell, right after: `"C:\Program Files\ScriptKitty\python\python.exe" C:\ProgramData\sk-test\race-diary.py > C:\ProgramData\sk-test\race2-diary.txt`
   (a table for race2 and one for race2r: per volume and D, files with a change line after T0, found late, a delete line, a delete kept, a replace line, and files with NO line).
   Do this BEFORE the check: the check's put-backs add lines.
3. As **dev**: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\ProgramData\sk-test\race-existing-check.ps1`
   It reads every manifest present (race2 and race2r), hashes all 200 paths (delete set: all ABSENT; replace set: all REPLACED), starts `sk window` as dev if none runs (the token URL is read
   from the process and never printed), undoes every list group that holds a `\race2` or `\race2r` folder (api/undo, "undo of its line"), hashes again, then for the files still not original
   asks api/back for the bookmark (or the time T0) and hashes again. Each file ends ORIGINAL, JUNK, REPLACED, OTHER or ABSENT. It prints a table per mode (volume and D: files, median gap, back by line undo,
   back by go-back, JUNK, REPL, OTHER, ABSENT) and per mode `MODE delete: ALL ORIGINAL` or `MODE delete: LOSS: n of 100` (likewise `MODE replace:`), then `BOTH MODES ALL ORIGINAL` or
   `BOTH MODES: LOSS n files in all`. Output is `race2-check.txt` (both modes in the one file).
4. Pull `race2-manifest.csv`, `race2-result.csv`, `race2-meta.json`, `race2r-manifest.csv`, `race2r-result.csv`, `race2r-meta.json`, `race2-diary.txt`, `race2-check.txt` into `sandbox/winrec/run-N/` (N = this run's
   number; no screenshot is needed; if one is taken, the room stays closed). `tests/open-list.py` takes the highest N that has a `race2-check.txt`.
5. Read, and put the count in the run's report, both modes: a D with ABSENT files and "no line" in race2-diary.txt is the miss of finding 44 for existing files (the file is gone before the keeper looks); a D with JUNK is the
   hard-link kind (the line alone is not enough, say so as its own finding); REPL in the replace set means nothing was put back; ORIGINAL by go-back only means the line undo is not enough but the mark is.
   Update open-list item 11's race text from the table, never from the script's own exit.

NOT covered by this run: files over 1 MB, a file open in another program, load from other writers, a file under a Controlled-folder-access folder, shadow copies older than the keep time.

## Run 10: what n16, n17 and n18 need on a real Windows (Pi fixes bld-run9fix; open-list reads CLOSED (Pi) only)

1. n16, the window and the uninstall. Open the window from the Start menu link. Read the msedge command lines
   (Get-CimInstance Win32_Process, scrub the address): one Edge with `--user-data-dir=...\ScriptKitty\edge-window`, and its
   working folder is not under Program Files (Process Explorer or `handle.exe ui` shows nothing holding `ui`). Look at the window
   itself: no Edge first-run or sign-in page inside it (a fresh profile; `--no-first-run` is the only guard). With the window open
   AND a separate Edge window of the person's own open, uninstall through Setup's Uninstall.exe: it must say "The ScriptKitty
   window was closed first.", finish with exit 0, and the person's own Edge window must still be open. Control: an older
   0.2.438 window (no profile of its own) open at uninstall gives the plain "A ScriptKitty window is still open in Microsoft
   Edge" lines and exit 1, and `sk uninstall` can be run again.
2. n17, the hung Undo. Run the race check again (race-existing-check.ps1) with the window open the whole time: no undo call may
   take more than a minute; any "the window's view could not be updated" note must be followed by "written again" and the
   next view write. Count the notes.
3. n18, the false cleared notice. The c2marks loop again (`sk mark` as SYSTEM, a copy every second or two, to the cap): the
   notebook must not say Windows cleared copies while vssadmin lists them all and no Volsnap 33 is in the System log;
   cleared.json gains no `n`; before the uninstall every copy on D: made after ScriptKitty was installed is in shadows.json.
