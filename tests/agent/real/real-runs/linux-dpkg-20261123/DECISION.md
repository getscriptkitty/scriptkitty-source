# A package manager running during a go-back: what was built

FACTS.md in this folder gathered the facts and decided nothing. The call was made as a build call (not a change of
direction) on 23 Nov 2026. This file says what was built from it and what the real runs on VM 119 measured.

## The call

- A root, whole-disk go-back takes dpkg's own locks (`/var/lib/dpkg/lock-frontend`, then `/var/lib/dpkg/lock`)
  for the length of the go-back, so no dpkg or apt can start in the middle of it.
- If a dpkg or apt already holds them, it waits up to 60 s and says so plainly while it waits.
- Past 60 s, it goes back over everything except `/var/lib/dpkg` and `/var/lib/apt`, and the result says which
  were left alone and why, the same way "changes by others were left alone" is said.
- Go-backs limited to a folder, and go-backs by an ordinary user, are unchanged. Nothing the agent does is
  refused. This only orders the restore (his 11-12 words: an undo button, never a judge).

## What was built (commits 4dbf4c8 and 7d5dd3c)

**Which go-backs:** `sudo sk back TIME|mN` with no `--only`, and not `--dry-run`, on a computer that has
`/var/lib/dpkg`. These are unchanged: `--only`, an ordinary user's go-back, the preview, and `sk undo N`. The
service's routing in `request()` decides this, and the Pi check tests each of those cases.

**Where the lock is held:** in the socket thread that answers `sk` (`pkg_back` in skd/daemon.py), around the whole
request the service's event loop runs. That covers the go-back's own bookmark, the walk and every put-back. The wait
happens in that thread, never in the event loop. If the event loop waited, it would stop answering its own gate, and a
dpkg that is being waited for could then be held at that gate.

**The lock kind:** an open-file-description lock (`F_OFD_SETLK`) on both files, taken in dpkg's order. It conflicts with
the fcntl record locks dpkg and apt take, as theirs conflict with each other. A plain record lock taken by the service
would be let go the first time the service closed any other descriptor of the same file, and the service opens and
closes files all day. The Pi check measures that trap (`plain_lock_control`: a plain lock is free on lock-frontend after
one open/close). If the computer has no OFD locks (a 32-bit Python), `lockf` is used instead. The lock goes when the
service lets go of it, or when the service's process ends. The kernel drops a process's locks when it exits, so a
service that dies or hangs mid-go-back does not leave dpkg locked behind it.

**Waiting, and saying it:** a running dpkg or apt is waited for up to `pkg_wait_seconds` (60, settable in the settings
file like `gate_wait_seconds`). While it waits, `sk` prints, once:

    A package install is running (dpkg -i /root/sk-race-test.deb, program number 1105); going back as soon as it finishes.

The holder is named from the lock (`F_OFD_GETLK` gives its process, `/proc/PID/cmdline` gives the command). This is an
interim line on the socket, sent only to a client that asks for it with `"notes": true`. `sk` asks. The window, and an
older `sk`, read only the first line and never ask, so they get the reply line alone. The reply also says it waited
(for the window): "A package install was running (...); this go-back waited 12 s for it to finish before it began."
With no package manager running, nothing about packages is said.

**Past the bound:** the locks are let go (none are held from that point), and the go-back is asked to leave out every
diary line whose place, or the place it was moved to, is under `/var/lib/dpkg` or `/var/lib/apt`. Only the service sets
that request field (`leave_pkg`), and `request()` drops it if a client sends it. `sk` says, as it happens:

    The package install is still running after 60 s; going back over everything except the package list (/var/lib/dpkg, /var/lib/apt).

and the reply's closing lines carry, where "changes by others were left alone" goes:

    3 changes to the package list were left alone (/var/lib/dpkg, /var/lib/apt): a package install (dpkg -i ..., program
    number N) was still running after 60 s, and putting the package list back while it writes can break it. Until it
    is put back, the package list may not match the files that were put back. Run the same go-back again when it has
    finished to put these back too: /var/lib/dpkg/status, /var/lib/apt/extended_states, /var/lib/dpkg/updates/0000.

The reply carries it as a `left` row of kind `packages` (count, names, say, holder) plus `pkg_left`. The window shows it
the way it shows the others' row. With `--as-tried`, each place left alone gets that reason in its "NOT AS PREVIEWED"
line, never "Why is not known". It does not change the exit code, the same as the others' row.

## The Pi check

`tests/dblines/check-back-pkg-lock-linux.py` (run by `tests/pi-suites.sh` through its `-extra.sh`), 31 checks, no VM, no
root. It uses real child processes that take the locks with `lockf` (the record-lock kind dpkg uses), one of them a
program named `dpkg`. It also uses the real service code from the socket down to the put-backs and `sk`'s printing.
STAND-INS: the disk and the watcher (the harness of check-back-held-reply-linux.py); dpkg's lock files and folders are
temp paths. It checks: both locks taken and refused to another process; the lock survives the service closing another
descriptor (and the plain-lock control); it waits and says it once, naming the holder; the bound passes with nothing
held; the routing of the six kinds of request; a whole `sk back` as root with a dpkg running 1.5 s (said first,
everything back), with none running (nothing said), and past a 1 s bound (the package places left as the dpkg has them,
the rest back, said while it happens and in the reply, the reason against the preview); the socket's interim lines only
for a client that asks; `sk` reading them; no word of the "watch" family in anything printed.

Control: run against the parent d093cbf's tree, it stops at its first check, "0 ok, 1 FAIL"
(tests/pkg-lock-control-20261123.txt). 4dbf4c8 broke nine dblines checks that stand in for `cli.ask` and wrap
`daemon.request` with three arguments. The first full suite run caught it; 7d5dd3c keeps both call shapes. Every one of
those nine was run again and passes, and the full suite was run again on 7d5dd3c (see "The suite" below).

## The measured runs: VM 119 sk-lin-fresh, 23 Nov 2026

Debian 13.8, dpkg 1.22.22, driven from the Pi through sandbox/sbx (SK_VMID=119 SK_NAME=sk-lin-fresh). Both runs went
the same way:
- With the VM stopped, its disk got a Proxmox snapshot (w20pkgpre for run 1, w20pkgpre2 for run 2).
- The VM was started. On it: `vm-install.sh` installed the branch's `git archive`, `vm-debs.sh` built the two lab
  packages of round 11, and `vm-pkglock.py` ran (sha256 ceb2ef55...).
- The VM was stopped and the disk rolled back to the snapshot. The VM was then started for `vm-dbcheck.sh`, stopped
  again, and the snapshot deleted.
- At the end of each run: `qm status 119` stopped, no snapshot left, 7 VMs running on the host (the same 7 as before).

| Run | What was installed | Its record |
|---|---|---|
| 1 | 4dbf4c8, tarball 4595338692e4addd...; installed daemon.py a4dec6a4..., cli.py 3055c78c... (the Pi's) | vm119-w20-install.txt, vm119-w20-pkglock.txt, vm119-w20-dbcheck-after-rollback.txt |
| 2 | 7d5dd3c (pushed), tarball 0311c0880d79...; installed daemon.py 0ecdf402..., cli.py 9ef38bba... (the Pi's) | vm119-w20-install-run2.txt, vm119-w20-pkglock-run2.txt, vm119-w20-dbcheck-after-rollback-run2.txt |

In both, the 9 installed .py files are byte for byte the tarball's `skd/*.py`. Before run 1, the package database was
clean (vm119-w20-dbcheck-before.txt): 336 packages, `dpkg --audit` rc 0, `dpkg --verify` rc 0 with 0 lines,
`apt-get check` rc 0.

What each race is: R1 and R4 are round 11's races, run again. A dpkg loop (`dpkg -i` and `dpkg -r` of a lab package,
each run its own process, postinst sleeping 1 s) runs from before a bookmark through a whole-disk `sudo sk back mN`.
R1 uses the 1-file package and R4 the 4,000-file package, three times. R5 is new and tests the bound: one
`dpkg -i` whose postinst sleeps 90 s holds the locks across a whole-disk go-back, with the service's own 60 s. Then,
once that dpkg has finished, the same go-back runs again, as the reply says to.

After each race, once no dpkg was running, these were measured: `dpkg --audit`, `dpkg --verify` over all packages,
and `apt-get check`.

**Run 2 (7d5dd3c, the code that was pushed):**

| Race | Go-back | Said while waiting / in the reply | dpkg runs that met the go-back | After: `dpkg --audit` / `dpkg --verify` / `apt-get check` |
|---|---|---|---|---|
| R1 | 1.2 s, rc 1 (the --as-tried lines: the loop changed places after the preview) | "A package install is running (dpkg -i /root/sk-race-test.deb, program number 1279); going back as soon as it finishes." / "...this go-back waited 1 s for it to finish before it began." | 1, waited for, exit 0; loop 37 runs, all exit 0 | rc 0 clean / rc 0, 0 lines / rc 0; 337 packages |
| R4.1 | 2.9 s, rc 0 | nothing (no dpkg held the locks at that moment) | 3 refused at once, exit 2 | rc 0 clean / rc 0, 0 lines / rc 0 |
| R4.2 | 4.9 s, rc 0 | nothing | 3 refused, exit 2 | rc 0 clean / rc 0, 0 lines / rc 0 |
| R4.3 | 8.6 s, rc 0 | "A package install is running (dpkg -i /root/sk-race-big.deb, program number 1935); ..." / waited 1 s | 1 waited for, 6 refused, exit 2 | rc 0 clean / rc 0, 0 lines / rc 0 |
| R5 | 67.1 s, rc 0 | "A package install is running (dpkg -i /root/sk-race-test.deb, program number 2042); going back as soon as it finishes." then "The package install is still running after 60 s; going back over everything except the package list (/var/lib/dpkg, /var/lib/apt)." / "17 changes to the package list were left alone (/var/lib/dpkg, /var/lib/apt): a package install (dpkg -i /root/sk-race-test.deb, program number 2042) was still running after 60 s, ... Run the same go-back again when it has finished to put these back too: ..." | the holder, exit 0 after its 90 s | rc 0 clean / rc 0 with **4,043 "missing" lines** / rc 0; 338 packages |
| R5 again | 6.6 s, rc 0 (locks free) | nothing | none | rc 0 clean / rc 0, 0 lines / rc 0; 336 packages, the starting count |

Run 1 (4dbf4c8) matched run 2 row for row:
- The same rows refused and waited (R4.1 3, R4.2 3, R4.3 6).
- R1 waited "under a second". R4.3 waited 1 s.
- R5 took 67.3 s and left the same 17 places alone.
- After every race except R5's first go-back, `dpkg --audit`, `dpkg --verify` and `apt-get check` were all clean.

After each rollback (both dbcheck-after-rollback files): 336 packages, `dpkg --audit` rc 0, `dpkg --verify` rc 0 with 0
lines, `apt-get check` rc 0, "left of this round: 0".

**What this shows, and what it does not:**
- Run 4's loss (a status of one package) was not reproduced in round 11 either. So "clean after" here does not prove
  the lock stopped that loss. What these runs show is the mechanism:
  - every dpkg run that tried to start during a go-back was refused at once (24 in the two runs);
  - a dpkg already running was waited for and named;
  - no dpkg ran inside a go-back's put-backs except the R5 holder. That one ran because of the leave-out path, which
    by then did not touch the package folders.
- R5's 4,043 `dpkg --verify` lines are the fallback's measured cost, as FACTS.md option 3 said. sk-race-big's files
  were cleared away while the package list, left alone, still said it was installed. `dpkg --verify` exits 0 even so
  (only its lines show it), and `dpkg --audit` is silent. The reply's line says so in words ("Until it is put back,
  the package list may not match the files that were put back"). Running the same go-back once the dpkg had finished
  made everything consistent again.
- Every refused dpkg ran from the lab loop, not from a person. A real `apt-get` would exit 100 (or wait, if
  `DPkg::Lock::Timeout` is set), as measured in FACTS.md (b). What a real unattended-upgrades run does when refused is
  still not measured.

## Found, not fixed

- **dpkg cannot name who holds the lock.** dpkg's refusal reads "dpkg frontend lock was locked by <unknown> process
  with pid -1". That is because the lock is an open-file-description lock, and the kernel reports no pid for those.
  apt is expected to say the same ("held by process -1"; not measured here). A plain lock would let dpkg name
  ScriptKitty, but it would be let go behind the service's back (above). The way out is to hold the locks in a small
  child process: a plain lock in a process that opens nothing else. That was not built.
- **Bookmark taken mid-run.** A bookmark that falls in the middle of a dpkg run is still put back faithfully, as R3 in
  FACTS.md showed. The lock does not cover this.
- **The lock files.** A go-back that would take away or replace the lock files themselves would leave the service
  holding a lock on the old file. dpkg makes them once and never again, and no race here had a row for them.
- **Order of names.** The left-alone line names the first 5 places in diary order, so dpkg's temporary files
  (updates/tmp.i, tmp.ci) can come before `status`.
- **`sk undo N`.** An undo of a package manager's own line in `sk list` is not covered (the call named whole-disk
  go-backs). It is still not measured.

## The suite

`tests/pi-suites.sh` on 7d5dd3c, on the Pi, 23 Nov 2026: 110 lines, every one "ok", exit 0. That includes
"ok check-back-pkg-lock-linux-extra.sh: 31 ok, 0 FAIL" and the nine dblines checks 4dbf4c8 had broken. The first run,
on 4dbf4c8, had 9 FAIL lines, all of them that break.
