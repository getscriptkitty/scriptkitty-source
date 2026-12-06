# ScriptKitty

**An AI agent wrecks your files. `sk back` puts them back.**

![A real recording: in a throwaway box an agent runs rm -rf on a project, then sk back 2m puts every file back](docs/sk-back.svg)

<sub>A real recording of the try box below, not a mock-up: the agent deletes `app/`, `db/` and `uploads/` and rewrites `README.md`; `sk back 2m` puts all 38 files back and `shop-check` compares each one byte for byte. Replay it yourself: `asciinema play docs/sk-back.cast`.</sub>

**Install** (version 0.2.1175; checksums are in [Download](#download) below):

- **Linux:** `curl -fsSL https://github.com/getscriptkitty/scriptkitty-source/releases/download/v0.2.1175/scriptkitty-0.2.1175.tar.gz | tar xz && cd scriptkitty-0.2.1175 && sudo ./install.sh`
- **Mac:** `curl -fsSL https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download/install-mac.sh | sudo bash`
- **Windows:** download [ScriptKitty-Setup-0.2.1175.exe](https://github.com/getscriptkitty/scriptkitty-source/releases/download/v0.2.1175/ScriptKitty-Setup-0.2.1175.exe) and double-click it (it is unsigned, so Windows warns you first).

**Try it in a throwaway box (Linux + Docker):**

```
docker build -t sk-try https://github.com/getscriptkitty/scriptkitty-source.git#main:try
docker run --rm -it --network none --cap-add SYS_ADMIN --cap-add DAC_READ_SEARCH --security-opt apparmor=unconfined --device /dev/loop-control --device-cgroup-rule 'b 7:* rwm' sk-try
```

The flags give ScriptKitty's service inside the box root-level powers over this computer for as long as the box runs, and no folder of yours is mounted in it.

**Or try the same box with nothing installed:** [![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/getscriptkitty/scriptkitty-source?quickstart=1)
It runs on GitHub's machines, not yours, and uses the free Codespaces hours of your own GitHub account. Open a terminal in it and follow the two steps it prints.

In testing: [what it can't undo yet](https://sk.scriptkitty.info/limits).

---

# ScriptKitty: the local core

An undo button for a computer that AI agents work on. A small background service keeps old versions of the files on
this machine's own disks, its Docker containers and volumes, its systemd units and a local PostgreSQL,
and is built to keep a copy of each thing before it is deleted or changed. A disk that can be taken
out (USB, a card) or that somebody mounted by hand is kept only when asked: `sudo sk keep DISK`. The `sk` command puts
back what was kept: one change, or all of it as it was at a bookmark or a clock time. A clock
time is less exact than a bookmark for a file a program was writing then: that file is named
and left as it is. Some places and some
kinds of change are not kept: `sk status` lists the places, and `DESIGN.md` section 6 lists the
rest.

Nothing ever leaves your machine except the calls you and your agent make: no account, no telemetry, and every old copy, cloud ones too, stays on your own disk. For a cloud API, it talks only to the service the agent was calling, with the agent's own keys.

**This is software in testing.** The Known issues below say what has been run, where, and what has not been run
yet.

## Known issues

These lines are taken from the site's limits page (sk.scriptkitty.info/limits, source `site/limits.html`), which
has the full list, in its own words. Nothing here is softened.

- ScriptKitty is in testing on Linux, Windows and macOS. What this list says comes from test machines and test
  setups: the examiner's sandbox VM, the Linux and Windows virtual machines used for the break tests, GitHub's cloud
  Mac, checks on the Pi with stand-ins for parts of the system, and in some places only from reading the code. A soak
  harness that does a person's ordinary work against it for days has been written; no long run of it is reported
  here yet. On 3 Dec it ran for 2 hours 13 minutes on one everyday Linux PC in real use, its first; this list holds
  the failures found so far, not every failure there is.
- **Found on 3 Dec on a real Linux PC, fixed in the current release (0.2.1117 still has it):** a file that keeps growing,
  like an AI coding agent's session log, got a whole kept copy each time it grew (a 477 MB Claude Code log written every
  2 s made 490 GB of copies in 33 minutes). Now a growing file keeps only what was added, and a file of 64 MiB or more gets
  at most one whole copy every 10 minutes (on a test VM: 0.5 GB of copies against 21.5 GB). The cost: a go-back inside
  those 10 minutes leaves such a file, changed in place, as it is and names it. On 0.2.1117: `sudo sk forget
  ~/.claude/projects`, then `sudo sk free ~/.claude/projects`, or update. On the same PC, with the whole disk covered,
  a go-back or its preview made ScriptKitty stop answering and restart (not fixed yet); the real go-back had still put
  back all 8,536 files right, but it said it hung up. That happened 12 times in the run, each restart was slower than the
  last, and memory grew across them to 1.1 GB. In its 3 real go-backs all 25,608 files came back right and none were
  wrong without being named. The Linux uninstall now says how much the kept copies in `/.scriptkitty` hold (58 GB there
  after two hours) and asks whether to delete them; swap files are no longer kept.
- **Found on 3 Dec on a test VM, fixed in the current release (0.2.1117 still has it):** a SQLite database made after
  install and held open by its writer could come back from a go-back as its first 8 KB copy, with nothing named. Now it
  is left as it is and named.
- **Not safe yet on a computer that other people log in to.** On Linux, the worst holes are now closed. On Windows,
  every attack we tried is closed on a two-account test machine as of 0.2.1158, not yet on a real shared PC. The Mac
  has not had these attacks tried on a shared machine, so treat ScriptKitty as unsafe on a shared Mac.
- We tried to break the go-back on Linux with 14 new cases, 30 runs, each compared byte for byte with how things were. 10 of the cases came back whole in every run. Three of the other four lost data; one of them is fixed since 28 Nov, one since 30 Nov, and one is fixed in part.
  - Fixed 28 Nov on Linux: a file put back after a delete, then changed in place, did not go back to the bookmark's bytes on a second go-back to the same bookmark, and the go-back said it worked. (4 of 4 runs on 26 Nov.) A delete is now put back as a new file, so the kept copy stays as it was.
  - Fixed 30 Nov on Linux: a file renamed over (or deleted) while another program still holds it open for writing came back with what that program wrote after the rename. (6 of 6 runs on 26 Nov.) Now, when the last name of such a file goes, ScriptKitty takes a copy of it as it is at that moment, and a go-back puts back those bytes. On a Debian 13 test VM (ext4), with a 300 KB file and a program that kept writing after the rename, the go-back gave the bookmark's bytes and ended with exit code 0 in 3 of 3 runs, and with a 1 GiB file that had already been copied when the program opened it, again the bookmark's bytes and exit code 0 (1 run); the old build gave the program's later writes in 3 of 3. Copying the file at the rename holds up every other change ScriptKitty is handling, so since 1 December that copy is given up after 2 seconds, or at once if the file is written meanwhile, and a copy that is already standing of the same bytes is used instead of a second one (with the 1 GiB file the next unrelated change waited 0.16 s; before, 18.9 s, and two copies, 2 GiB, were made). On that VM, with no copy already standing, a held file of 256, 512, 640 and 768 MB was copied in time (the next unrelated change waited 1.0 to 2.0 s; go-back gave the bookmark's bytes, exit code 0), and a file of 896 MB and of 1 GiB was not (the copy was given up after 2 seconds, the file came back with what the program wrote afterwards, it was named, and the go-back ended with exit code 1; 1 run each). The line is a time, not a size, so on a slower disk it falls at a smaller file. Where there is no room for the copy, or the file was written before ScriptKitty handled the rename, the file is still named as coming back with what the program wrote afterwards (1 run of the no room case). A program that was already writing between the bookmark and the rename or delete is not fixed: on the same VM, with a 1 GiB file and a 4 GiB file, renamed and deleted, 3 runs each (12 runs), the go-back did not give the bookmark's bytes. The file came back as it was before the program's writes, it was named ("it came back as it was when last saved; a later change was not caught in time"), and the go-back ended with exit code 1 in 12 of 12. The rename or delete itself waited at most 0.02 s, and the next unrelated change at most 0.01 s. Not run: xfs or btrfs for this case, a program that writes through /proc after the rename, a Mac, Windows.
  - A go-back to a clock time run right after a big burst of changes left 8 small files missing and did not name them, and runs of the case did not agree. The cause: the time ScriptKitty writes down for a new file can be up to 8 ms after the file was made, so a file made just before the time counted as made after it, and deleted later, it was neither put back nor named. Now a file made within a short margin of the time may have been there at that time, so it is kept, or put back if it was deleted later, and the go-back ends with an error code. Any other change in that margin is undone as before. The margin is 8 ms, or two steps of the computer's clock where its clock moves in steps longer than 4 ms, so it can be wider than 8 ms; it is narrower when ScriptKitty can tell the change reached it after the time. A file made within that margin after the time is kept too, and if it is deleted later it is put back as it was when ScriptKitty first saw it, which can be empty. On the test VM on 30 Nov, on this build, in 14 runs of the small-file case (10 as an ordinary user, 4 with sudo), no file was missing, the go-back named each such file NOT CHECKED, and it showed no line about files "in folders you cannot open".
- On Windows and on a Mac: a file ScriptKitty never wrote down as made, because its service was stopped or had not
  heard of the file yet, is not named if it was made after the newest copy and then lost with no change written
  down. A file deleted while the service was stopped, before the time a go-back goes back to, is said to be already gone at that time and left as it is; if that time falls while the service was stopped, the go-back says it cannot tell whether the file went before or after it, and ends with an error. This trusts that the service hears every change while it runs.
- On a Mac: a very large folder delete is not always fully recorded. A Mac go-back now waits for the service to write
  those deletes down (up to five minutes) and, if it is still behind, puts nothing back and says how far behind it is,
  instead of reporting success. On a Mac in GitHub's cloud on 1 December, 20,000 deleted files all came back after a
  wait of about 2.5 minutes; after 30,000 deleted files in 60 folders, 7,799 came back and the go-back named the 45
  folders whose deletes were never written down (fix in progress). 3 empty folders in a small Git repository were
  neither put back nor named; fixed 1 December (61 of 61 back in two runs, each folder named). The refusal itself has not yet been seen on a real Mac.
- On Windows: after a very large folder delete, about 20,000 files, ScriptKitty can be minutes behind. The go-back
  then waits up to five minutes and, if it is still behind, puts nothing back and says why, instead of reporting
  success.
- A flood of renames: fixed on Linux, and on Windows in 0.2.1158 (0 seconds behind in 5 of 5 runs of 380,000 to 510,000 renames a minute on a test machine, where the build before fell about 3 minutes behind). Not yet measured on a Mac.

The examiner's workspace (`exam/`), the internal plan and handoff notes, raw run logs and build output are kept in
the private repo and are not in this one, so a reference to `exam/...` in these files points at a file you will not
find here.

## Download

The files are on the newest release: <https://github.com/getscriptkitty/scriptkitty-source/releases/latest>. Their SHA-256 sums are in `SHA256SUMS` there,
and written here at build time by `tools/fill-downloads.sh`.

- **Linux:** `scriptkitty-<version>.tar.gz`, the source. Unpack it, go into its folder, run `sudo ./install.sh`.
- **Windows:** `ScriptKitty-Setup-<version>.exe`, unsigned. The install page shows the two Windows screens it meets.
- **Mac:** `install-mac.sh`, run by one line in Terminal (below).

<!-- downloads:start (filled by tools/fill-downloads.sh at build time; do not edit by hand) -->
| File | For | SHA-256 |
| --- | --- | --- |
| `scriptkitty-0.2.1190.tar.gz` | Linux: the source; unpack it and run sudo ./install.sh | `1f3865c976a3a6dabf308f0a8044d140466c10709f4dbf70ef81a5b060372a2e` |
| `ScriptKitty-Setup-0.2.1190.exe` | Windows: Setup, double-click it (unsigned) | `a9649f756016d8f22bec61328a938fe3976be4f505d4516d0fe678389088371d` |
| `install-mac.sh` | Mac: the one-line install, in Terminal | `136c825344fb112d3e7ff8048ce42f81ff08b20800981b3aa2366726d8ddcd10` |

To check a file before you run it, compare its sum with the one above:
`sha256sum FILE` on Linux, `shasum -a 256 FILE` on a Mac, `Get-FileHash FILE` in Windows PowerShell.
<!-- downloads:end -->

Then, in Claude Code, add the plugin: `/plugin marketplace add getscriptkitty/scriptkitty-source`, then
`/plugin install scriptkitty@scriptkitty` (`integrations/agent/README.md`).

It does not read commands and does not ask the agent for anything: no approvals, no prompts. It
is built to stay out of a program's way, and there are known cases where it does not:

- When a disk has no room for a copy, a change to a file there goes through with no copy kept.
  ScriptKitty never refuses a change because the disk is full. Its own copies take room,
  though: on a nearly full disk a program can be told "No space left on device" for a write
  that would have fitted without ScriptKitty. For a change that got no copy, `sk status` names
  the file and the moment, and what is in the way when a bookmark's copy takes the room; a
  go-back over that moment cannot put that file back and says so. Deleting files on that disk
  gives no room back while their copies are kept:
  `sudo sk free PATH` does, and so does the end of the keep time.
- A go-back needs room too: it keeps how a file is now before it puts the old version back, so
  that the go-back can itself be taken back. On a full disk it puts the old version back
  anyway and names that file as one this go-back cannot take back. (Checked on the Pi with the
  disk's room made up; not yet run on a full disk.)
- On ext4, a go-back of a deleted big file writes a new file from the kept copy, so it needs
  room as well: on a full disk it puts nothing back for that file and names it ("the disk is
  full"); the kept copy stays and the same go-back works once there is room. Since 28 November
  the preview (`sk back ... --dry-run`) counts that room against the room free on the disk plus
  the room the same go-back gives back first by taking away files made after the time, and
  names each such file that would not fit, the same way, as far as the room is only what
  the files put back take. Where only a file the go-back writes smaller first could make the
  room, it says the file may not fit: that room is not counted. It also counts the copy the
  go-back keeps of how a changed file over 4 KB is now before it writes the older one back
  (on ext2 and ext3 with the disk's own records of that copy, its blocks of block numbers, and on ext4 the blocks of its extent tree past the four its inode holds),
  and the room writing that older one takes (on an ext4 file with holes, the blocks its extent tree gains while the go-back holds that room, followed as ext4 splits it, with each block of a hole longer than one block counted as an extent of its own and one split more up the tree, so it can count a few blocks more than the hold takes);
  where that copy finds room only once the go-back lets go of older in-between copies, it says
  that file, and a later one, may not fit. One kind of room is not counted, so there the
  preview can say a file fits that the go-back then names: a file taken away that a program
  still holds open gives its room back only once it is closed. (Checked on the Pi with the
  disk's room made up; not yet run on a full disk.)
- A go-back that writes a changed file back bigger than the room left (since 29 November): before
  it changes a byte it counts the room the copy takes against the room free, the disk's own
  records of the new blocks included (on ext2 and ext3 its blocks of block numbers, counted to
  the block), and where the disk can hold room ahead (tmpfs, ext4, vfat) it holds it too. When the
  room is not there it leaves the file exactly as it is (same bytes, length and modified time),
  leaves the disk's free room as it was, and names the file ("the disk is full", with the room it
  counted and the room free); the kept copy stays and the same go-back works once there is room.
  On ext2 and ext3 (no fallocate) the room is counted, not held, so a program that fills the disk
  in the moment between can still cut that write short. Not measured: btrfs, xfs, ZFS and NFS; on
  a disk that copies on write, holding room ahead does not promise room for writing over blocks
  that are already there. (The check for this runs on a small tmpfs, and as root on small ext2,
  ext2 with 1 KB blocks, ext4 and vfat loop disks, with exactly the counted room free; not run on
  a real full disk of a person's.)
- When ScriptKitty's own copy of a file fails for another reason than a full disk (a failing
  disk, for one), the change goes through with no copy kept. `sk status` lists the file under
  "Could not protect", and a go-back over that moment names the file and leaves it. (Read in
  the code; not tried yet. On the build before, nothing was written down and a go-back could
  leave that file changed without saying so.) The older copy ScriptKitty held of that file is
  then set aside in its store: no go-back can use it, it takes room that `sk status` does not
  count, until the room comes back when the service next starts (read in the code, not tried;
  `DESIGN.md` section 6, point 24).
- On a nearly full disk a write can wait. How long is not given here.
- `sk status` says how much room ScriptKitty is holding on each disk: the old copies, and the
  copies of files as they are now that it keeps ready for their next change. A copy that is
  still being taken is not in the figure yet. (Counting the ready copies is new: read in the
  code; not yet shown by the examiner's runs. Before, a disk could read "holding 0 B" with
  tens of megabytes taken.)
- Opening a file to read it is never held, never refused and never written down. One corner is
  left. When another program has that file open for writing, the kept copy of it is old, and
  the service cannot tell whether an open is for reading, that open waits for the copy as a
  writer's would (with no room on the disk: about a second), then goes through. `sk status`
  then says the file was opened and that it could not tell whether it would be changed; it does
  not call that a change. The service cannot tell for: a program that opens files through
  io_uring or with the `openat2` call; a program one of whose threads is busy at that same
  instant, or is opening a file for writing at that same instant; a 32-bit program; a program
  with more than 64 threads; a program that reaches its files through overlayfs (most programs
  inside containers); most programs while the disk is being opened tens of thousands of times a
  second; and every program on a machine that is not x86-64, where eCryptfs is loaded, or whose
  kernel does not show the administrator where a program's threads are (`CONFIG_STACKTRACE`
  off).
- On an ext4 disk, a file over 4 KB (a new one once it passes 64 KB) carries a second name in the
  service's store, so its link count reads 2. On btrfs, and on xfs unless it was made without
  shared blocks, no file carries one.
  logrotate skips such a log unless its rule says `allowhardlink`, a lock made by counting a
  file's names can fail, and `gzip` and `bzip2` refuse such a file ("has 1 other link") unless given
  `-f`, as does `xz` unless given `-k` or `-f`; `tar` and `rsync -aH` copy it whole. `sk status` says how many files carry one. A new way to keep big files
  on ext4 is designed but not built yet; with it, no file there carries a second name either.
- Fixed 3 Dec: on ext4, a second go-back to the same time, on a disk with less free room than a big
  file's size, could take that file out of the folder (it already held the right bytes) and say "the disk
  is full" (8 of 8 on a test VM, 4 GB file, 1 Dec). Now it gives the file its name back without a copy
  (11 of 11 on a test VM, under 0.4 s); a file changed after the first go-back gets the bookmark's bytes
  from the kept copy (3 of 3). Also found on 1 Dec: while the service wrote down its own state, opening a covered file (starting
  `python3`, or `sk` itself) waited 5 to 22 s on a slow test VM disk with a 4 GB file being kept. Since
  2 Dec the state is written down beside that work: in a save, `python3` started in 0.016 s in the middle;
  one start in 1,578 took 0.5 s, cause not yet found.
- Found on 2 Dec, fixed the same day: if the top of a covered disk was also mounted onto a folder inside it
  when the service started (`mount --bind / /mnt/view`), it went through every file twice and used more and
  more memory (1.6 GB within a minute on a 2 GB test VM, then stopped). Since 2 Dec it does not go into such
  a mount: each file once, 404 MB, the same as without the mount.
- Found on 2 Dec, fixed the same day: while something was mounted over a covered folder, the service could not
  see that folder's own files and, at a start, wrote them down as deleted or as made again, so a go-back in that
  folder could remove them though they were there all along (2,000 of 2,000 on a test VM). Since 2 Dec it keeps
  the names under a mount as they were, and a go-back does not remove files only written down as gone because a
  mount covered them, even from lines an older version wrote. On the same VM (bind, stacked and tmpfs mounts) every
  go-back kept the 2,000 files with the right bytes, and real deletes and changes still went back and forth right.
- Found on 2 Dec, not fixed yet: a go-back that has to write a very big file again from its kept copy does that
  copy on the same part of the service that answers programs opening covered files. On a 2 GB test VM, a go-back
  putting back a 4 GB file was held up mid-copy by Python's memory clean-up long enough that the service stopped
  answering and was started again; the go-back answered "ScriptKitty hung up without an answer" and the file was
  not back (1 of 2 runs on the released code, 1 of 16 on a fix being tested). Until this is fixed, on a machine
  with little memory, put back files of several GB when nothing else is busy, and check the file is there after.
- Found on 2 Dec, not fixed yet: if the computer loses power suddenly, a go-back made after it starts again can
  come back wrong and still say it worked. Files changed in the last seconds before the power went are the ones at
  risk. On 3 Dec, on an ext4 test VM, 63 files were changed after a bookmark and the power was cut 0.04 to 16 s after
  the last change: on the code as it was that morning the go-back said it worked but left files wrong in 9 of 14 runs (3 to 62
  files each, none named); in 4 more it named some of the wrong files but not all; 1 came back right. A first fix did
  not stop it. Later on 3 Dec, 14 more runs on a build that writes its note of each change to the
  disk before it acts on it (power cut 0.4 to 6.5 s after the last change): better, not fixed. The go-back said it
  worked but left files wrong in 4 of 14 (5 to 7 files each, none named); it named every wrong file in 2, some in 5;
  3 came back right. A further fix that day checks each kept copy before a go-back puts it back and names one
  that did not survive the power cut: in 20 more runs it said it worked but left files wrong in 4 (3 to 6 files each,
  none named); it named every wrong file in 3, some in 4; 9 came back right. A next fix, being tested, checks the
  files' bytes after a power cut: in 14 runs it named every wrong file, but it is not released yet because it kept
  ScriptKitty busy for over two minutes at the first start after the cut. Until it is fixed: after a power cut, do not trust a
  go-back to a bookmark from just before it; check the files it put back.
- On btrfs and xfs a big file that is deleted while a program is still writing it, or in the
  moment before the service has looked at it again after a change, comes back as it was when
  the service last looked; the undo says so ("it came back as it was when last saved; a later
  change was not caught in time"). A file in use as a
  disk (a swap file, a mounted image) is not kept there; `sk status` lists it.
- Swap files on btrfs and xfs are not kept. A file that held data, is made into swap space with
  `mkswap` and then switched on with `swapon` loses the kept copy of that data at the `swapon`
  (the system refuses a swap file while a copy shares its blocks); `sk status` names the file and
  the moment. Until the `swapon`, a `mkswap` on the wrong file can be undone.
- A disk the service keeps is held by it: `umount` answers "target is busy". On a disk it keeps
  that message means ScriptKitty. `sudo sk letgo DISK` lets go of the disk; it returns when
  everything of ScriptKitty's is written and nothing of ScriptKitty's holds the disk, and after it
  `umount` works as it always does. `sk status` prints that command under each such disk. From
  then on nothing that changes on the disk can be undone, until `sudo sk keep DISK`. The command
  also works while the service is stopped: what holds the disk then is a hold the service left
  on its hidden folder there, and `sudo sk letgo DISK` takes it off.
- So that taking a disk out stays as safe as it is without ScriptKitty, a disk that can be taken
  out (USB, a card) and a disk this computer does not mount by itself at start-up are not kept
  at all unless you ask. Nothing on them is kept and nothing on them can be undone. `sk status`
  says under its first line how many disks are not kept, and names each one under "Disks"
  with the command that starts keeping it.
- `sudo sk keep DISK` lasts until `sudo sk letgo DISK`. A disk taken out the proper way
  (let go, unmount, unplug) is therefore not kept when it is plugged in again: ask again. A
  disk that went away without `sk letgo` (pulled out, or the computer restarted) is kept
  again when it is mounted at the same folder.
- A disk that carries a `.scriptkitty` folder made on another computer is not kept, and that
  folder is never touched: it holds the other computer's old copies. `sudo sk keep` refuses
  such a disk and says why, and `sk-reset` leaves the folder alone and names it.
- The keep time is only rough for databases. Their changes are let go by whole stretches of the
  change log, and a fresh base copy of the databases is taken at most once an hour. A database
  change is kept for at least the keep time and can stay up to twice that long; with a keep
  time under an hour, up to an hour more. `sk keep` and `sk status` say so.
- While a go-back puts database tables back, a program that reads or writes one of them waits.
  A program that was writing to such a table may get an error from the database and has to try
  again. A database that is put back whole is closed for that time, and its programs are
  disconnected.
- Rows a program saved in a database while a go-back was running are not thrown away. They are
  in the file the reply names, with the command that loads it. Taking the go-back back
  (`sk back mN`, the reply names the bookmark) returns them too when that database was the only
  thing the go-back had to close; when one go-back deals with several databases or tables, the
  reply says in plain words which rows are only in the named files.
- A big file that a program is still making when you take a bookmark (a download, an export, a
  disk image: anything over 64 KB on an ext4 disk that began empty and is not closed yet) has no
  copy from that moment. Going back to that bookmark leaves that file as it is, names it, and
  ends with an error code. `sk status` names such files for the newest bookmark only, and
  only until the service restarts.
- Found in a break test on 26 Nov (a Debian 13 test VM, this build), cases where a go-back did not put everything back:
  a file that a go-back had put back, then changed in place, was not back to its bookmark bytes by a second go-back
  to the same bookmark (four runs); of two files that other programs held open and that were renamed over, one did
  not come back as it was; and a go-back run right after the change, with no wait, left 8 files missing (an 800 MB
  file changed and deleted with 5,000 other files deleted at the same time) and 67 files missing (the clock had been
  set back two hours between the bookmark and the change). With a wait before the go-back, the last two came back whole.
- Found on 28 Nov on a Debian 13 test VM under heavy load, and fixed the same day: an 800 MB file changed in place and
  then deleted came back from a go-back with the bytes written after the delete, not the bytes of the moment asked for.
  The diary line for the change was written after the line for the delete (1.9 s and 3.8 s after it in the two runs that
  failed), so the go-back met the change first and found no file. The go-back now takes such a change back right after
  it puts the file back. On the fixed build, 3 of 3 loaded test runs that had such a late line came back whole, and so did 3 of 3
  loaded runs that had none. Six runs is a small number.

`DESIGN.md` section 6 has the list as far as it is known.

## What is in this folder

| Path | What it is |
|---|---|
| `DESIGN.md` | How it works, what it costs, what it cannot do and why. Start here. |
| `skd/daemon.py` | The service. |
| `skd/cli.py` | The `sk` command. |
| `skd/adapters.py` | Docker containers and volumes, systemd units. |
| `skd/pgtrash.py` | The trash can for a local PostgreSQL. |
| `skd/cloud.py` | The cloud engine: a go-between for an agent's web and cloud calls (below). |
| `skd/sysx.py` | The kernel calls the service uses. |
| `install.sh` | Installs and starts it (inside the machine to protect; needs root). `--uninstall` removes the program, says how much the old copies it kept hold (in a hidden folder on each disk) and asks once whether to delete them too (`--delete-kept` / `--keep-kept` answer for a script). On Linux the desktop cat window and tray are off by default (the `sk` command is the product); `sudo env SK_WINDOW=1 ./install.sh` sets them up too. |
| `sandbox/build.sh` | Builds the fenced test VM from nothing, and destroys it again. |
| `sandbox/sbx` | The one door into that VM: copy the code in, run a script. |
| `tests/` | The builder's own probes, cost script and hand tests, with their raw output. |
| `exam/` | The examiner's cases, findings and verdict table. Not written by the builder. Kept in the private repo, not in this one. |
| `bench/` | The builder's first port of the 12 Nov bench. `exam/` is what counts. |

## Does it work?

It has run in test machines, not yet on a person's own computer. The records of those runs are in this tree: `tests/agent/real/REPORT.md` (real Claude Code agents wrecking made-up data, one go-back each, with the cloud rows), `tests/mac/REAL-RUN.md` (the Mac runs) and `sandbox/winrec/README.md` (the Windows runs). Read them for what was run and what was not; the lists in this file of what it cannot undo are the other half.

## Trying it (in the test VM only)

```
sandbox/build.sh up
sandbox/sbx sync
sandbox/sbx run <<< 'bash /opt/scriptkitty-src/install.sh'
sandbox/sbx run <<< 'sk'
sandbox/build.sh destroy
```

`build.sh up` needs a Proxmox host reachable over ssh (its name in `SK_PVE_HOST`, default `proxmox`; local
settings can live in `~/.config/scriptkitty/sandbox.env`, see `sandbox/build.sh`) that holds Debian 13's cloud image, and
it refuses to start unless 3 GB of memory would stay free on that host. The VM gets no mounts, no
keys and no accounts, and it cannot reach the local network.

## The commands

```
sk                  how things are, and the latest changes
sk list             the changes it saw lately, newest at the bottom
sk undo 12          put back what change number 12 did to your files
sk undo --last      undo the most recent change
sk show 12          see which files change 12 touched
sk back 10m         put what was kept back like it was 10 minutes ago
sk back 14:32       go back to a time today (also: 2h, 1d, m1234)
sk back 1h --only ~/project    go back, but only for one folder
sk mark             save a bookmark in time; prints m1234 for sk back m1234
sk space            how much room the old copies take
sudo sk keep 3d     keep old copies for 3 days (the default is 1 day); sk keep alone shows it
sk held             files that have no room for a copy, and changes waiting for room right now
sudo sk free PATH   let go, for good, of the old copies kept for a file or folder
sudo sk free --disk /mnt/disk   the same for everything kept on one disk, oldest first: it shows the
                    cost first; --yes does it, --oldest 500MB gives back only that much
sudo sk keep /mnt/disk      keep old versions on a disk that is not kept by default
sudo sk letgo /mnt/disk     let go of a disk, so that it can be unmounted
```

A clock time (`10m`, `14:32`) cannot be exact for a file that a program was writing at that
time. The go-back names such a file, leaves it as it is now and ends with an error code; it
does not put it back. A bookmark is more exact, because `sk mark` looks at each file at that
moment: `sk mark` first, then `sk back m1234` (for a big file still being made, see the limit
above). Times in
minutes, hours or days are taken to the whole second. (Read in the code; not yet shown by the
examiner's runs. On the build before, such a file could be left without a word.)

Add `--json` to any command for scripts. An ordinary user can undo only what they could have
changed by hand. In a go-back to a time, changes that were someone else's are left alone and
counted in a closing line (sudo includes them). A change asked for by number that is not theirs
is not undone, and the reply says it needs sudo.

## Cloud calls

The cloud engine is a second small service. It holds the real keys and the agent gets stand-ins; the agent
talks to the web through it. Reads pass straight through. A call that makes something is written down. A
call that deletes or overwrites something waits while that thing is read and kept, then goes on; `sk back`
and `sk undo` put it back like a file. It never stops a call: when no copy can be taken, the call goes on
and the diary says so. There are no connectors: one recipe shape serves every API (read the same address
before, write it back after), and a model can write a recipe for a kind of call the plain one cannot
handle (off unless set; the recipe stays on this computer).

```
sudo sk cloud setup                         make its certificate and start it; says where the proxy's password is kept, never prints it
sudo sk cloud setup --show                  the same, and prints the lines for the agent, password included
sudo sk cloud add-key GITHUB_TOKEN --host api.github.com    hold a key (read from input); prints the stand-in
sudo sk cloud env                           the lines to give the agent (proxy with its password, certificate, stand-ins)
sk cloud status        sk cloud list        sudo sk cloud undo ID
```

Tried on this Pi against a made-up API on the same machine (`tests/cloud/`), and in throwaway test VMs with a real
Claude Code agent against MinIO's public playground, a hosted Neon Postgres and a hosted dynv6 DNS zone, and against
open-source APIs run on the VM (`tests/agent/real/REPORT.md`). Never against AWS, Google Cloud, Azure or GitHub. Not covered: HTTP/2 and gRPC (list such hosts under "tunnel" in its settings:
passed through blind, unprotected), S3 uploads signed chunk by chunk, presigned links.

An undo puts the kept version back over whatever is there now. In a break test on 26 Nov (the Pi, a made-up API), after
the agent's change a person saved a newer version of the same thing: `sudo sk cloud undo ID` replaced that newer version
with the kept one and the reply did not say so, and a second `sudo sk cloud undo ID` of the same line replaced it again.

## Limits, said plainly

- **A go-back's preview is a dry run of that go-back, and promises only what it measured** (22 Nov, row 13). `sk back 10m
  --dry-run` (on Linux; `sudo sk back 10m --dry-run` on a Mac, `sk back 10m --dry-run` in an administrator's PowerShell on
  Windows), and the window's confirm before Go back, walk the very go-back with nothing written and no bookmark: the
  same selection, the same checks (is the same file there, is the kept copy still there, may this person write there, is a
  folder empty) and the same refusals. They list, per place, what it will hold afterwards (a file and the SHA-256 of the
  copy it comes back from, a folder made again, a thing taken away, a thing moved back) and what will not come back and
  why. Measured: the preview's list equals what the go-back then did, place by place, path and SHA-256 (Pi checks
  `tests/dblines/check-back-dry-run-linux.py`, `tests/win/check-win-dry-run.py`, `tests/mac/check-mac-dry-run.py`; real
  Linux on VM 119, 12 of 12 places, `tests/agent/real/real-runs/linux-dryrun-20261122/`). What it does not foresee, and
  says: anything changed between the preview and the go-back; a write that goes wrong once begun (a full disk, a file open
  in another program on Windows); on Linux the databases, services and containers, and what a program wrote into a file
  it still holds open (looked at only when the go-back runs); on a Mac a file that comes back from a snapshot (its bytes
  are read only then, so no SHA-256 is promised for it); cloud changes. Not run on a real Windows or a real Mac.
- **Databases on Linux: lines, undo by number, go back to a time.** `sudo sk list` (and plain `sudo sk`) show what a
  person or program deleted, changed or dropped in a local PostgreSQL as lines among the file lines, in time order,
  each with its own number: "deleted 400 rows from customers in sdb", "changed 100 rows in items in sdb", "dropped the
  table orders in sdb". `--json` carries them too. `sudo sk undo N` puts back that one transaction's tables, and only
  those: the reply names them and anything changed in them since. A table goes back **whole** to how it was just before
  that transaction, so rows saved in it after the transaction go with it (the reply says which transactions, and a copy
  of the table as it was just now is saved, with the command that loads it). `sudo sk back m12` or `sudo sk back 10m`
  puts every table back to a moment. Checked on the test VM 16 Nov (`tests/db-cli-20261116.txt`, 3 tables, row counts
  and contents equal). What is not there:
  - The lines are **root's**. The diary does not say who made a database change (PostgreSQL's change log has no user
    name), so an ordinary user's `sk list` names none of them and says how many it left out; `sk undo N` on one tells
    them it needs sudo.
  - A line appears within about half a minute of the change, and its words are what the database holds at that moment:
    a table that was dropped and made again before the line was written can read "emptied or rewrote" instead of
    "dropped". A change our own undo makes is not listed as a line of its own (it is told apart by the time the undo ran,
    so a program's change in the same few seconds is not listed either).
  - Rows only added are not lines (a busy database adds rows all day); `sk back` to a time still takes them out and says so.
    `sk undo --last` takes the last file change, never a database line: say its number.
  - Undo by number of a table that a later transaction also changed puts the table back to the earlier state: that is the
    only thing PostgreSQL's log allows, and the reply names those later transactions.
  - The Linux desktop window (off by default, `SK_WINDOW=1`) does not show database lines. Linux ships as a command line
    (decided 20 Nov); there `sudo sk list` shows them.
- **What a database or cloud put-back checks before it says "back".** A table refilled from the copy is read again in
  the same transaction, before it is saved, and compared with the copy it came from: the row count, and one md5 over
  every row (each row as text, in primary-key order; a table with no key: sorted by all its columns as text). A table
  that came back different (a changed value with the same number of rows is enough) is named in the reply, with the time
  of the copy, and is not counted as put back (exit code 1). A table with more than 2,000,000 rows or 1 GiB, or one
  whose rows could not be read in 120 seconds, is put back and the reply says so in so many words ("customers in sdb:
  put back; too big to check its rows"): only its row count is compared. Tables made again are hashed the same way
  after they are made. A **whole database put back** (when its shape changed or it was dropped) is restored by
  PostgreSQL's own restore program and its rows are not compared (the headline says so). A cloud thing put back through GraphQL is read again by
  the query that read it before (by the new id when the service gave one) and the fields put back are compared with the
  copy (ids and timestamps the service sets itself are skipped, and named in the reply). A service whose schema gives no
  read that works after the write is told so: "sent back; the service didn't let us check", the undo says ok:false and
  the window does not say it is back. Checked on the Pi with stand-ins for PostgreSQL and the service
  (`putback_verifies_db_content`, `putback_verifies_graphql`, `graphql_unreadable_says_sent_not_back`) and, for
  PostgreSQL itself, on the test VM (`tests/db-cli-20261116c.txt`). Still not checked: SQL rows written by a cloud call
  (written, not read again), and the reply's headline counts only the tables whose rows were checked ("Restored N database
  tables"); a table put back but too big to check has its own clause ("put back N more database tables without checking
  their rows (too big)"). A whole database put back is written by ScriptKitty itself (PostgreSQL's restore program) and its
  rows are not compared, so the headline says "put N databases back whole; not checked row by row"
  (`db_headline_counts_only_checked`, `db_headline_whole_database_not_checked`).
- **Cloud things made again get new ids.** Some services (GraphQL ones, for example Wiki.js) hand out the id
  themselves, so a thing ScriptKitty puts back comes back under a new id. The undo reply says so, with the old and the
  new id. Links or other records that pointed at the old id will not find it, and ScriptKitty does not mend them.

## Install on a Mac: Terminal first

The Mac's first way in is one line in Terminal; it fetches `install-mac.sh` from the newest release:

```
curl -fsSL https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download/install-mac.sh | sudo bash        # remove it later: sudo sk uninstall
```

The `.pkg` (`packaging/mac-pkg/build.sh`) is unsigned, because a Developer ID is a purchase (open-list row m4), and macOS
refuses a downloaded one with "Not Opened". Gatekeeper judges only files that carry `com.apple.quarantine`, which a browser
sets and `curl` in Terminal does not, so the one-line install never meets it (`packaging/install-mac.sh` also takes the mark
off everything it installs, and says so if one stayed). Whether it behaves so on a person's own Mac has not been measured;
on GitHub's Mac see `tests/mac/real/real-wayin.sh` and `tests/mac/real-runs/`.

## What it needs

Linux with a kernel that has fanotify permission events (run on 6.12 only), root for the service,
Python 3 with nothing beyond its standard library. ext4, xfs and btrfs disks are kept. macOS has so far run only on GitHub's cloud Mac
(`tests/mac/REAL-RUN.md`), and Windows only on one fresh Windows 11 test machine, a VM (`sandbox/winrec/README.md`). NTFS and ReFS disks are
kept: `C:\Users`, and every other fixed disk whole (`D:\`), except removable and network drives. Each disk keeps
its copies in its own hidden `.scriptkitty` folder. `sk keep E:\` (administrator) also keeps a removable disk
and `sk letgo D:\` lets go of one; a disk added later is picked up when the service next starts. A person sees
the changes to the files they own on every disk it keeps, not only under their own profile folder.
`sk back` and `sk status` say Windows' own churn under AppData (temporary files, Windows' and the browsers' caches,
`*.tmp`, `~$*`, `Thumbs.db`, `desktop.ini`) as one counted line; `--all` (or `--json`) lists every file. On Linux
`sk back --all` does the same for caches and temporary folders (`~/.cache`, `/tmp`, the trash).
