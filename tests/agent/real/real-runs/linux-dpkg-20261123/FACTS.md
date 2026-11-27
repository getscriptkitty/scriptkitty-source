# A package manager running during a go-back: the facts (round 11, lane 784-2)

This file gathers facts. It decides nothing. Whether a go-back should wait, refuse, leave something out or take a lock
while a package manager runs is the owner's decision. No code was changed for it.

**Where it came from:** round 10, run 4 (../linux-held-20261123/README.txt). The VM's unattended-upgrades was running
while a whole-disk go-back ran (`sudo sk back mN`). A dpkg that started partway through the go-back read a half-done
`/var/lib/dpkg/status` and wrote one that was 790 bytes long. That emptied the VM's package list, and it was repaired
by hand.

**Where it was measured:** VM 119 sk-lin-fresh, Debian 13.8, dpkg 1.22.22, apt 3.0.4, on 23 Nov 2026 from 09:40 to
09:50 UTC (04:40 to 04:50 EST). The VM was driven from the Pi through sandbox/sbx.
- What ran was this branch at f6f3dfe. The tarball's SHA-256 was 84adbec3b8344968... on the Pi and on the VM. The 9
  installed .py files were byte for byte the tarball's skd/*.py. daemon.py was f88be9ef... and cli.py c74beebb..., the
  same as the branch's (vm119-install.txt).
- Before the install, with the VM stopped, its disk was given a Proxmox snapshot (w30r11pre). Every race below ran on
  that disk. Afterwards the disk was rolled back to the snapshot, then the snapshot was deleted.
- After the rollback: `dpkg --audit` rc 0, `dpkg --verify` rc 0 with 0 lines, `apt-get check` rc 0, 336 packages, all
  "install ok installed", and nothing of this round left (vm119-dbcheck-after-rollback.txt).
- The VM was stopped at the end.

**The test package:** to make dpkg runs without the network, vm-facts.sh and vm-bigdeb.sh build two small lab
packages:
- sk-race-test: 1 file of 200 KB.
- sk-race-big: 4,000 files.

Each package's postinst sleeps, so a dpkg run holds its locks for a known time. A "loop" means `dpkg -i` and `dpkg -r`
of one of these packages run again and again, each run its own process, with 0.2 s between runs.

Files in this folder:

| File | What it holds |
|---|---|
| vm-facts.sh → vm119-facts.txt | The locks, timing an outside look at them, and what apt and dpkg do when the locks are taken |
| vm-race.py → vm119-race.txt | Race R1, the scope questions R2, and holding the locks from outside R3 |
| vm-bigdeb.sh, vm-race2.py → vm119-race2.txt | Race R4, three times, with the 4,000-file package |
| vm-leaveout.sh → vm119-leaveout.txt | What "leave /var/lib/dpkg out" leaves behind |
| vm-dbcheck.sh → vm119-dbcheck-after-rollback.txt | The package database after the rollback |
| vm119-install.txt, vm119-uninstall.txt | The install, and the uninstall (LEFT OF THE SERVICE: 0) |

## (a) Which go-backs touch /var/lib/dpkg

What ScriptKitty never keeps (it is not watched, and no go-back touches it): all of `/var/cache`, which includes
`/var/cache/apt`, and `/var/lib/apt/lists`. `sk status` lists both under "Not kept" (vm119-facts.txt). Every go-back
and every preview names them in its "Not looked at ..." line. `/var/lib/dpkg` and the rest of `/var/lib/apt` are
watched.

The answer depends on how the go-back is asked for. All of the following were measured in R2 (vm119-race.txt), after
15 dpkg runs with the bookmark taken while they ran:

| How it is asked | Plan rows | Rows under /var/lib/dpkg | What it said |
|---|---|---|---|
| A whole-disk go-back as root, `sudo sk back mN` | 15 | 10 | |
| A go-back of a home folder, `sudo sk back mN --only /home/dev` | 1 | 0 | The one row was the file dev made, /home/dev/r11/b.txt |
| A whole-disk go-back as the person, with no sudo, `sk back mN` | 0 | 0 | "10 changes by others were left alone (sudo includes them): /var/lib/dpkg/status-new, /var/lib/dpkg/status, ..." |

So in this run, only the go-back as root that is not limited to a folder reached the package database. R1, R3 and R4
were all whole-disk go-backs as root, and each had rows under /var/lib/dpkg: 16, 17, and 8 to 17. R4 also had 4,040
rows of the package's own files under /usr/share.

Two cases were not measured:
- **A rename into the folder.** When a go-back is limited to a folder with --only, it also takes a line that renames
  something *into* that folder: skd/daemon.py pick() keeps a line whose `to` is under the folder. dpkg does not rename
  into a person's home, so this was not met.
- **`sk undo N` of a package manager's own line in `sk list`.** That would touch /var/lib/dpkg, because the line's own
  files are what an undo puts back. Not measured.

## (b) The locks a dpkg or apt run holds, and whether the engine can see them cheaply

dpkg 1.22.22 holds a POSIX advisory write lock (fcntl) on two files for its whole run:
- `/var/lib/dpkg/lock-frontend`
- `/var/lib/dpkg/lock`

While a `dpkg -i` ran, `/proc/locks` showed both locks with its pid (vm119-facts.txt).

An outside look at the locks is cheap. The look was: open the file read-only, fcntl F_GETLK for a write lock, close.
Over 2,000 looks:

| File | Time per look | Answer |
|---|---|---|
| lock-frontend | 31.4 µs | The holder's pid (1105, `dpkg -i /root/sk-race-test.deb`) |
| lock | 25.6 µs | The same pid |

After the dpkg ended, both looks said "free". The same look can also be done as a single read of /proc/locks, matched
by inode.

What dpkg and apt do when another process holds both locks (vm119-facts.txt):

| Command | Exit | After | What it said |
|---|---|---|---|
| `dpkg -i` | 2 | 0.00 s | "dpkg frontend lock was locked by /usr/bin/python3.13 process with pid 1133" |
| `apt-get remove`, apt's default | 100 | 0.01 s | "E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 1133 (python3)" |
| `apt-get -o DPkg::Lock::Timeout=10 remove` | 0 | 9.55 s | "Waiting for cache lock ...", then went on once the locks were let go at about 8 s |

No apt.conf file on this VM sets a lock timeout.

unattended-upgrades was read, not measured. Its source, /usr/bin/unattended-upgrade, has a `class Unlocked` that
"unlocks the apt lock while cache.commit() is run" (pkgsystem_unlock_inner and pkgsystem_lock_inner, lines 789-806 as
printed in vm119-facts.txt). Three things about it are not known:
- whether it keeps lock-frontend for the whole run;
- what it does when it finds the locks taken;
- how long a real run of it holds them. Run 4's started at 08:21:39 and was still running dpkg at 08:22:15.

A look only before the go-back cannot see a dpkg that starts after the look. Between two separate dpkg runs both locks
were free: in the loop, 0.2 s between runs. In run 4, the dpkg that wrote the 790-byte status started during the
go-back.

## (c) What `sk back` says today when a package manager runs

It never says that a package manager is running, or that dpkg's files are being written right now. All measured
(vm119-race.txt, vm119-race2.txt).

**The preview (`--dry-run`):**
- It lists dpkg's files as places like any other, for example "put back: /var/lib/dpkg/status (SHA-256 ...)",
  "taken away: /var/lib/dpkg/updates/0000", and "already as it was: /var/lib/dpkg/info/sk-race-test.list (...)".
- When those files changed between the bookmark and the preview, it says "would NOT be put back:
  /var/lib/dpkg/status: something else is there now", and the same for status-old, status-new, updates/0000,
  updates/0001 and updates/tmp.i (R4.3: 19 such lines).
- Its one general line was printed in R1, R3 and every R4: "not tried here: a program has files open for writing
  right now; what it wrote into them since they were opened is looked at only when the go-back runs". That line names
  neither the program nor dpkg.
- With the 4,000-file package the preview had 4,049 to 12,138 rows. That is too many for a promise, so it gave none.

**The go-back's reply:**
- R4.2 and R4.3 exited 1 with "Could not put back: /var/lib/dpkg/updates/0005 something else is there now".
- R4.3 also said "/var/lib/dpkg/updates/tmp.i something else is at the old place now" and "a different file is there
  now".
- R4.1 and R4.3 said "These programs still have an old copy open and may need a restart: sk-race-big.pos (program
  number 2286) /var/lib/dpkg/info/sk-race-big.postinst". This is the only line that names the running package manager,
  and only by its postinst script.
- R1 said only "Put back 8 files (1.5 MB) and 2 folders in under 0.1 s. Cleared away 9 files that were not there yet."
  with exit 0, while the dpkg loop was running.

Not measured: a go-back run with no --as-tried at all, as a person types `sudo sk back 10m`. R4 used `--as-tried x`, as
run 4 did. Its reply then said "Not checked against the preview: that preview was not of this go-back ...".

## The races made on purpose: what happened to the package database

| Run | Go-back length | dpkg runs that overlapped it | What the dpkg runs did | Database after |
|---|---|---|---|---|
| R1 (1-file package) | 0.1 s | Not known: R1 did not print the go-back's own second | One `dpkg -i` (09:44:32-09:44:33) exited 2 with "dpkg: unrecoverable fatal error, aborting:". It ran about 20 s after the bookmark (09:44:13), in the stretch of the two previews and the go-back. Whether it overlapped the go-back or a preview is not known. The loop kept only the first line of its message, so the rest of it, and its cause, are not known. | `dpkg --audit` clean, 337 packages |
| R4.1 (4,000 files) | 4.6 s by the reply (6.4 s by the clock) | `dpkg -r`, `dpkg -i` | All exit 0 | `dpkg --audit` clean, 337 packages, `dpkg --verify sk-race-big` 0 lines |
| R4.2 (4,000 files) | 2.5 s (5.6 s) | `dpkg -i` (18 s long), `dpkg -r`, `dpkg -i` | All exit 0 | Right after the go-back: 336 packages, sk-race-big gone. After the loop: 337, clean. |
| R4.3 (4,000 files) | 6.1 s (11.7 s) | `dpkg -r`, `dpkg -i` | All exit 0 | Clean, 337 packages |

So in 4 tries the loss of run 4 (a status of 1 package) was **not** reproduced. The database ended consistent each
time. Two other things were seen:
- A dpkg run died in R1, during the previews or the go-back (which one is not known).
- What the database held after the go-back was whatever the last dpkg run made, not the bookmark's state. In R4.2 the
  go-back put the package database back to the bookmark: 336 packages. The dpkg -i that overlapped it then installed
  the package again.

How often a real unattended-upgrades run meets a go-back this way, and whether the loss in run 4 needs its longer,
many-package runs, is not known.

There is also a second issue that a lock alone does not cover: a bookmark can fall in the middle of a dpkg run. In R3
the bookmark was taken while the loop ran, and the go-back ran with the locks held. Right after the go-back,
`dpkg --audit` said "The following packages are only half configured ... sk-race-test", and `status` did not list the
package. The go-back had faithfully put the database back to that half-done moment. The next dpkg runs, once the locks
were let go, left `dpkg --audit` clean. dpkg's own journal (/var/lib/dpkg/updates) recovers from such a moment as from
a crash. That it always does is not known.

## (d) The options: what each would do, what it costs, its risk

None of these is chosen here.

### 1. Wait for the lock, with a bound, before the go-back starts

- **What it does:** looks at lock-frontend and lock (F_GETLK, about 30 µs a look, measured) and waits while either is
  held, up to a bound. Then it goes on, or refuses.
- **What it costs:** the wait. A single dpkg run of the lab packages held the locks for 1 to 18 s, the 18 s while a
  go-back ran. A real unattended-upgrades run lasts at least 36 s (run 4), and its whole length is not known.
- **Its risk:**
  - A dpkg that starts after the look, during the go-back, is not stopped. That is run 4's case, and the window is as
    long as the go-back: 0.1 to 12 s here.
  - A held lock does not show that the bookmark itself was taken mid-run (R3).
  - With no package manager running, it costs one look and nothing else.

### 2. Refuse while the lock is held, and say so

- **What it does:** the same look. When the lock is held, the go-back is not done, and the reply names the holder.
  F_GETLK gives the pid, and /proc/PID/cmdline gives the program, as measured: "dpkg -i /root/sk-race-test.deb".
- **What it costs:** the person must run the go-back again later.
- **Its risk:**
  - The same window after the look as option 1.
  - A package manager that hangs holding the lock blocks every whole-disk go-back until it is killed. That may be just
    when a go-back is wanted, after a package run broke something. How often that happens is not known.

### 3. Leave /var/lib/dpkg out of a whole-disk go-back, and say so

- **Already true:** /var/cache, which includes /var/cache/apt, and /var/lib/apt/lists are left out today.
- **What it does:** the package database is never written by a go-back, so a dpkg running at the same time cannot read
  a half-done one.
- **What it costs, measured (vm119-leaveout.txt):** a go-back that put back everything of an install except dpkg's own
  folder (`sk back mN --only /usr/share/sk-race-big`, after the 4,000-file package was installed with nothing else
  running) cleared away all 4,040 files. dpkg then still said "sk-race-big install ok installed", with 0 of its files
  on the disk.
  - `dpkg --audit` said nothing (rc 0).
  - `dpkg --verify` listed 4,040 "missing" lines.
- **Its risk:** the system's files and the package database disagree after every whole-disk go-back over a package
  run, and dpkg's own check does not notice. For an upgrade, as in run 4, the library files would go back while the
  database kept the new versions. That is inferred from this measurement, not measured for a real upgrade.
- **Not known:** whether leaving out a package's files along with dpkg's folder is possible. Which files are a
  package's is known only from the dpkg database.

### 4. Take the lock itself during the go-back

- **Measured, but only with a stand-in:** a separate process, not the engine, took both locks (F_SETLKW, as dpkg
  does) and held them across a whole-disk go-back (R3).
  - It waited 0.55 s for the running dpkg to finish.
  - While it held the locks, 17 dpkg runs of the loop failed at once with exit 2, "dpkg frontend lock was locked by
    ... python3". An apt-get would fail the same way with exit 100, or wait if DPkg::Lock::Timeout is set (measured
    in (b)).
  - The go-back itself said nothing about the locks: "Put back 15 files ... Moved 1 thing back". It took 0.1 s.
  - The database was consistent after the next dpkg runs, but it held the bookmark's half-done state until then
    (above).
- **What it costs:** package managers fail during the go-back, or wait if they were set up to. What unattended-upgrades
  does then is not known.
- **Its risk:**
  - The engine must not hold the lock when it hangs. POSIX record locks are let go when the holding process exits;
    that is how the kernel works, and it was not measured here.
  - Whether a dpkg the engine waits for can itself be waiting on the engine is not known. The engine pauses writers
    at its gate: gate_wait_seconds 5.0 in skd/daemon.py CFG.
  - It does not cover a bookmark taken mid-run.
  - It is the only option measured here that stops a dpkg from starting during the go-back.

### Things measured here that any choice may want

- The look costs about 30 µs.
- dpkg and apt fail at once when the frontend lock is held. apt waits only when it is set up to.
- A whole-disk go-back of one 4,000-file package run takes 2.5 to 6.1 s of engine time. Run 4's 8,842 files took
  about 4 s (08:22:14-08:22:18).
- A bookmark can fall mid-run whatever the go-back does.

## What was not measured

- A real unattended-upgrades run during a go-back, with a lock check or with the lock held.
- A Mac or Windows package manager.
- rpm or dnf.
- A go-back typed with no --as-tried.
- The rest of the R1 dpkg's error message.
- How often the run 4 loss happens.
