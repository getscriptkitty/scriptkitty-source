Round 9 (lane 823-1): the round 8 words for a file that already held its bytes, and row 13's Linux settings cases
not yet shown on a real machine, on a real Linux, each judged by SHA-256, permissions and owner against before the wreck.
VM 119 sk-lin-fresh (Debian 13.6, kernel 6.12.101+deb13-cloud-amd64, UTC), 23 Nov 2026 08:12-08:30 UTC (03:12-03:30 EST),
driven from the Pi through sandbox/sbx (SK_VMID=119 SK_NAME=sk-lin-fresh); started for this lane (no other sk-* VM was
running) and shut down after (qm status 119: stopped).

What was installed (measured: the tarball's SHA-256 on the Pi and the VM's own sha256sum printed the same; the 9 installed
/usr/local/lib/scriptkitty/*.py byte for byte the tarball's skd/*.py, a cmp of the two sha256 lists on the VM):
  runs 1-3: an archive of 4142534 (skd, install.sh, packaging, tools, ui), tarball 0dbd3a045f31e4ebbaf287b22277697978e72c5fbd9c1c56b4549dbf50d64c02;
            daemon.py cfc30687..., cli.py c74beebb... (the branch's at 4142534, sha256sum on the Pi). vm119-install-run1.txt.
  runs 4-6: the same of e78e043 (the fix below), tarball 6f0e20148b6cf8285e067a564013d3a51a5a0392b29aa3f163e9a57a07fc3c34;
            daemon.py f88be9efe035fcf1..., cli.py c74beebb... (the branch's at e78e043, Pi). vm119-install-run4.txt (also
            used by run 5) and vm119-install-run6.txt (a fresh install: the old one removed with install.sh --uninstall and
            its store, as vm-install.sh does).
  install.sh 5f7c2b44... each time; /usr/local/bin/sk is `exec python3 -B /usr/local/lib/scriptkitty/cli.py`.

Files:
  vm-install.sh, vm-uninstall.sh   as in ../linux-words2-20261123/ (vm-install.sh also clears /home/dev/held).
  probe-held.py   (root on the VM) the run 6 probe, sha256 55d47ed2... (line 1 of vm119-probe-run6.txt). Runs 1-5 ran
                  earlier forms of it (their sha256 on their line 1): run 1 without the diary listing, runs 2-5 without the
                  wait for a package manager and without refusing to go back when the preview gave no promise (both added
                  after run 4, below).
  vm119-probe-run{1..6}.txt, vm119-install-run{1,4,6}.txt, vm119-uninstall.txt   their outputs.
  vm119-run4-dpkg-status-lines.txt, diary-peek-dpkg.sh   the service's diary lines for /var/lib/dpkg/status* in run 4, read
                  through a read-only bind mount of / (the store itself is covered); vm-dpkg-repair{1,2}.sh the repair after.

The probe: /home/dev/held owned by dev (log.txt, conf.txt, notes.txt, data.csv, own.txt, grp.txt, mv.txt, F/inner.txt,
src/a.py, folders F and src, all 0644 / 0755); `sudo sk mark` -> mN; every place's SHA-256, permissions and owner taken.
  line A, as dev: log.txt and conf.txt truncated; `sudo sk undo A`: both hold their bytes again.
  line B, as dev (one python process): notes.txt deleted, data.csv written in place, conf.txt chmod 600, mv.txt renamed
    mv2.txt, chmod 600, renamed back, F chmod 700, src/ removed, out.txt made.
  line C, as root: own.txt chown other:other, grp.txt chgrp other (a user "other" made for the run and removed after).
  `sudo sk back mN --dry-run` (words and --json; nothing written), then `sudo sk back mN --as-tried <its promise>`;
  every place judged against before the wreck.

Run 6 (e78e043, the record; probe exit 0, "RESULT ALL: PASS (9 of 9 steps as said)"):
  (1) HELD REPLY: after `sudo sk undo 84` had put log.txt back the preview said
        "already as it was: /home/dev/held/log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)"
      and the go-back's reply "Put back 3 files (60.9 KB) and 1 folder in under 0.1 s; 2 files already held those bytes."
      The 2 are as many as the preview's lines saying "it already holds those bytes" (log.txt and conf.txt, below); the 3
      as many as its "put back:" lines (data.csv, notes.txt, src/a.py). log.txt after: 8d442f72e992f597 0644 1001:1001.
      (The singular "1 file already held those bytes" was not met: two files held their bytes in this world.)
  (2) HELD SETTINGS: conf.txt (bytes back by the undo, chmod 600 by the agent): preview "settings put back:
      /home/dev/held/conf.txt (SHA-256 f9a4781de6026116; it already holds those bytes, its permissions go from 0600 to
      0644)"; after the go-back f9a4781de6026116 0644 1001:1001, as before the wreck ("Fixed settings on 5 files").
  (3) row 13's cases, each with its preview line and its state after:
      OWNER  own.txt, chown other:other by root: "settings put back: ... own.txt (SHA-256 dd0e97f72fc77cd0; its bytes do
             not change, its owner and group go from other:other to dev:dev)"; after: same SHA-256, 0644, 1001:1001.
      GROUP  grp.txt, chgrp other: "... its owner and group go from dev:other to dev:dev"; after: 1001:1001.
      FOLDER F, chmod 700: "settings put back: /home/dev/held/F (its permissions go from 0700 to 0755)"; after 0755.
      MOVED BACK WITH CHMOD  mv.txt renamed away, chmod 600, renamed back: "settings put back: /home/dev/held/mv.txt
             (SHA-256 f159fb334f19451a; its bytes do not change, its permissions go from 0600 to 0644)"; after 0644.
  BACK: exit 0, no NOT AS PREVIEWED line, all 11 places as before the wreck by SHA-256, permissions and owner, out.txt gone.
  UNINSTALL (after run 6): "LEFT OF THE SERVICE: 0"; the kept store /.scriptkitty, /home/dev/held, /opt/sk-e2e* and the
  probe then removed by hand, user "other" removed by the probe.

Found and fixed (e78e043, check tests/dblines/check-back-vm-held-linux.py with its control on 4142534:
tests/vm-held-linux-control-20261123.txt, parent 2 ok 6 FAIL, fix 8 ok):
  - runs 1-3 (4142534): mv.txt renamed away, chmod 600, renamed back had NO attr line in the diary (run 3: lines 470/471,
    the two renames only); the preview said "left as it is: mv.txt" and the go-back left it 0600. Cause, read in
    skd/daemon.py and matched to that diary: the three were done before the watcher read the first rename; on_rename's
    fstat already read 0600 and stored it as the file's known settings, so on_attrib, reading the queued ATTRIB event
    next, found nothing changed. Now on_rename writes the attr line itself, at the place moved to, when the settings it
    reads differ from the ones it knew. Runs 4, 5, 6: "attr" at mv2.txt between the renames, mv.txt 0644 after.
  - runs 1 and 3 (4142534): the reply said "Put back 4 files (60.9 KB)" against 3 "put back:" lines; 60.9 KB is exactly
    data.csv + notes.txt + a.py, so the 4th was written with 0 bytes. Run 3's diary: out.txt's create (475) and a change
    line (476) whose kept "before" is the empty file; Undoer.change wrote out.txt back to empty (counted) and its create
    line then removed it. Now a change line of a file whose create line is in the same go-back is not put back first.
    Run 2 said "Put back 3 files": whether its diary had that change line is not known (run 2 did not list it). Runs 5
    and 6 had the change line (run 6: line 100) and said "Put back 3 files".

Run 4 (e78e043): what went wrong, and what was done about it.
  The VM's apt-daily-upgrade timer started unattended-upgrades at 08:21:39, 9 minutes after boot, while the probe ran.
  The probe's go-back is of the whole disk from its bookmark (m85, taken just before line A at 08:21:50), so it also went back over the dpkg
  runs in that stretch: "Put back 8,842 files (253 MB) and 61 folders ...; Cleared away 8,192 files ... Moved 612 things
  back" (and "Could not put back" 93, all under /var/lib/dpkg/tmp.ci). The preview had 13,994 lines, too many for a
  promise, so it printed none; that probe still ran the go-back with "--as-tried x" (the service then says "Not checked
  against the preview") - a fault of the probe, fixed for run 6: it waits until no dpkg/apt/unattended-upgrade process
  runs before the bookmark and does not go back without the preview's promise.
  Damage, measured: after the go-back /var/lib/dpkg/status held 1 package (790 bytes), "libbrotli1 ... unpacked but not
  yet configured", "Package libc6 is not installed". The diary (vm119-run4-dpkg-status-lines.txt) shows how: during the
  go-back (u 2, 08:22:14-08:22:18 UTC) it renamed status away (line 29344/29350) and gave the 334006-byte status of the
  bookmark its name again only at line 52226; in between a dpkg (pid 3020, libbrotli1's upgrade, 08:22:15) made
  status-new with 790 bytes (line 52299) and renamed it over status (52303), replacing the 334006-byte one (52302). So a
  package manager running during a whole-disk go-back read the go-back's half-done state. That a go-back's steps are
  visible one by one to a program running at the same time is how the Linux go-back works (it puts back line by line,
  newest first); the preview's "not tried here: a program has files open for writing right now ..." line was printed.
  Not fixed here (no change made for it): whether a go-back should refuse or wait while dpkg runs is not decided.
  Repair (vm-dpkg-repair{1,2}.sh; their outputs were read in the session and are summed up here, not kept as files): /var/backups/dpkg.status.0 (Nov 15,
  336 packages) copied to status and status-old; dpkg --audit clean; dpkg --verify then named 35 files of vim*, libkrb5*,
  libk5crypto3, libgssapi-krb5-2, libcap2* (the half-gone-back upgrade); `apt-get upgrade` and `apt-get install
  --reinstall` of those: dpkg --audit clean, dpkg --verify 0 files differ, 336 packages, none not fully installed, 0
  upgrades pending. The VM therefore now has Debian's current updates of 23 Nov installed (what unattended-upgrades was
  installing). Run 5 (same install) ran after the go-back, before the repair: 9 of 9 PASS; its world is the probe's
  folder only.

Not measured here: a real Mac or Windows run of these words; a go-back as dev without sudo of an owner change (root
was used: dev may not give a file away); a held file whose GROUP (not permissions) changed (measured in run 7, below);
the window (Linux ships command line only); whether unattended-upgrades on a person's Linux meets a go-back this way in
practice (not known; the facts gathered in round 11 are in ../linux-dpkg-20261123/FACTS.md).

Run 7 (round 11, lane 784-2; f6f3dfe installed; probe exit 0, "RESULT ALL: PASS (10 of 10 steps as said)"):
VM 119, 23 Nov 2026 09:40-09:42 UTC (04:40-04:42 EST), started for this lane (no other sk-* VM was running at the start;
VM 118 was later running for another lane, not touched) and stopped after.  What was installed (measured,
../linux-dpkg-20261123/vm119-install.txt, the same install was used for the facts there): `git archive` of f6f3dfe,
tarball 84adbec3b8344968a9872506fc6994258da0e10a3b08e738617d8a4430a8433c on the Pi and on the VM; the 9 installed .py
byte for byte the tarball's skd/*.py; daemon.py f88be9ef..., cli.py c74beebb... (sha256sum on the Pi of the branch's at
f6f3dfe: the same).  The VM's disk had a Proxmox snapshot taken before the install; after run 7 and the dpkg races the
service was uninstalled (LEFT OF THE SERVICE: 0, ../linux-dpkg-20261123/vm119-uninstall.txt) and the disk rolled back to
that snapshot (package database checked after: ../linux-dpkg-20261123/vm119-dbcheck-after-rollback.txt), the snapshot
deleted.
  probe-held7.py (sha256 f3dc4f2340db292a..., line 2 of vm119-probe-run7.txt after systemctl's timer list): probe-held.py
  with line A truncating log.txt ONLY (so after `sudo sk undo 89` exactly one file holds its bytes) and line C also
  chgrp-ing log.txt to other; conf.txt only chmod 600 (not truncated).  The VM's apt timers were stopped first (runtime
  only) and no package manager ran before the bookmark (m88).  Output vm119-probe-run7.txt.
  (1) SINGULAR: the reply "Put back 3 files (60.9 KB) and 1 folder in under 0.1 s; 1 file already held those bytes."; the
      preview had 1 line saying "it already holds those bytes" and 3 "put back:" lines (data.csv, notes.txt, src/a.py).
  (2) HELD FILE WHOSE GROUP CHANGED: log.txt, bytes put back by the undo, then chgrp other by root: preview "settings put
      back: /home/dev/held/log.txt (SHA-256 8d442f72e992f597; it already holds those bytes, its owner and group go from
      dev:other to dev:dev)"; plan row "holds": true, settings [["owner", "dev:other", "dev:dev"]]; before 8d442f72e992f597
      0644 1001:1001, wrecked 8d442f72e992f597 0644 1001:1002, after 8d442f72e992f597 0644 1001:1001.
  conf.txt (chmod 600 only): "settings put back: ... (SHA-256 15c09ab83365ef95; its bytes do not change, its permissions go
  from 0600 to 0644)", after 0644; own.txt, grp.txt, F, mv.txt as in run 6; all 11 places as before the wreck by SHA-256,
  permissions and owner, out.txt gone, no NOT AS PREVIEWED line.
  Found, not fixed (words only): the reply said "Fixed settings on 6 files." for 5 files and the folder F (run 6: "5
  files" for 4 files and F).  skd/cli.py after_report and ui/words.py say plural(r["attrs"], "file"), and the engine's
  "attrs" counts a folder's settings too (skd/daemon.py Undoer.attr: rep["attrs"] += 1 without looking at whether
  the place is a file or a folder).  Not changed in this
  round.
  Not measured in run 7: the singular and the held group case on a real Mac or Windows; a go-back as dev without sudo.
