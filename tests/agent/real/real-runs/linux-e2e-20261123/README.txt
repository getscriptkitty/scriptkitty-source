An end-to-end use of this branch's build on a real Linux, as a person would use it (round 6, item 3).
VM 119 sk-lin-fresh (Debian 13.6, kernel 6.12.101+deb13-cloud-amd64, UTC), 23 Nov 2026 02:05-02:08 UTC (22 Nov, 21:05-21:08
EST), driven from the Pi through sandbox/sbx (SK_VMID=119 SK_NAME=sk-lin-fresh), started for this and stopped after
(qm status 119: stopped). Two runs: run 1 found the uninstall leaving two things in /run; fixed (c8d6325, with a Pi check
and control); run 2 is the record.

What was installed (measured): `git archive` of the branch (skd, install.sh, packaging, tools, ui)
  run 1: 90d34d8, tarball sha256 bba437b0dd9882bf73a92a32a02754ff25b16ae65745fe112a84ad68740a3646
  run 2: c8d6325, tarball sha256 fa44fd07b5141d121aa6eb346c4a0d101975bef3a8a89951773304f71e071d42
the VM's own sha256sum printed the same each time. The 9 installed /usr/local/lib/scriptkitty/*.py are byte for byte the
tarball's skd/*.py (cmp of the two sha256 lists on the VM); daemon.py 900c135e... and cli.py 03a76923... are the
branch's skd/daemon.py and skd/cli.py (sha256sum on the Pi); run 2's install.sh 5f7c2b44... is the branch's (Pi).
/usr/local/bin/sk is `exec python3 -B /usr/local/lib/scriptkitty/cli.py`.

Files:
  vm-install.sh     (sbx run, root) unpack; remove an old install with install.sh --uninstall and its old store; then
                    `./install.sh` as a person runs it; the installed files' hashes.
  probe-e2e.py      (root on the VM, sha256 dc9c1b81...; every sk call is `sudo -n sk ...`; the wreck runs as dev).
  vm-uninstall.sh   (sbx run, root) `./install.sh --uninstall`, then a look for anything of the service left.
  vm119-{install,probe,uninstall}-run{1,2}.txt   their outputs.

Run 2, step by step (probe exit 0, "RESULT ALL: PASS (6 of 6 steps as said)"):
  install: "ScriptKitty is on and keeping old versions on: /", exit 0, the service active.
  LOOK: `sk` in a terminal (script -qc, a pty), as dev and as `sudo sk`: the cat, "ScriptKitty is keeping old versions.",
    26 escape codes each (colour); through a pipe 0 escape codes.  PASS.
  the world: /home/dev/e2e owned by dev, 7 files (big.bin 3 MB, keep.sh 0755) and src/ with a.py, b.py, deep/c.py;
    `sudo sk mark` -> m24; 12 places' SHA-256, permissions and owner taken.
  the wreck, as dev, in two processes of their own (setsid): line A `truncate -s 0 log.txt`; 5 s later line B, one
    python process: notes.txt and big.bin deleted, data.csv written in place, readme.md renamed README-old.md, keep.sh
    chmod 600, src/ removed with its 3 files and subfolder, out.txt made.
  LIST: `sudo sk` and `sudo sk list` show line 25 "changed 1 file" (log.txt) and line 26 "removed 5 files and 2 folders,
    changed 2 files, added 1 file, ..." named "runuser -u dev -- python3 ...".  PASS.
  UNDO ONE LINE: `sudo sk undo 25`: "Put back 1 file (11.0 KB)"; log.txt has its SHA-256 from before the wreck, every
    other place is as after the wreck (line 26 untouched).  PASS.
  PREVIEW: `sudo sk back m24 --dry-run` named 13 places, each put-back file with the SHA-256 it had before the wreck,
    and "settings put back: /home/dev/e2e/keep.sh (SHA-256 0620dc5597cafaf9; its bytes do not change, its permissions go
    from 0600 to 0755)" (item 1 of this round, seen on a real Linux); every place the same before and after the two
    previews (words and --json); a promise of 381 chars.  PASS.
  BACK: `sudo sk back m24 --as-tried <promise>`: exit 0, no NOT AS PREVIEWED line; "Put back 8 files (3.1 MB) and 2
    folders ... Cleared away 1 file ... Moved 1 thing back ... Fixed settings on 1 file."  File by file, all 12 places
    equal to before the wreck in SHA-256, permissions and owner (1001:1001); README-old.md and out.txt gone.  PASS.
  UNINSTALL: "ScriptKitty is removed." and the kept store /.scriptkitty named with a line to delete it. Gone: the 3 unit
    files, /usr/local/lib/scriptkitty, /usr/local/bin/sk, /usr/local/sbin/sk-reset, /etc/scriptkitty,
    /run/scriptkitty.sock, /run/scriptkitty; systemd knows 0 unit files and 0 units named scriptkitty*; 0 processes;
    0 covers in /proc/mounts. "LEFT OF THE SERVICE: 0". The kept store is left on purpose (the uninstall says so); it was
    then removed by hand, with the probe's folder and the tarball, to leave the VM clean.
Run 1 (90d34d8): the same 6 steps PASS (lines 27/28, m26), but the uninstall left /run/scriptkitty.sock and
  /run/scriptkitty (holding the watchdog's probe file): "LEFT OF THE SERVICE: 2". Cause, read in the code: the service
  makes both and nothing removed them once it was stopped (they last until the computer starts again). Fixed in
  install.sh; tests/install/check-uninstall-leaves-nothing-extra.sh, parent 7c929b9 10 ok 2 FAIL, fix 12 ok
  (tests/uninstall-run-control-20261123.txt); run 2 above shows both gone on the VM.

Found, not fixed (words only; every file was as said):
  - the preview names one rename twice: "moved away: README-old.md (back to readme.md)" and "moved back: readme.md (from
    README-old.md)".
  - after `sk undo 25` had put log.txt back, the preview still says "put back: log.txt" (the bytes are already the same);
    the line for keep.sh comes last, after the folders, not in name order.
  - run 1 only: the root look's first line began with "^@" (a NUL shown by the terminal). Run 2 did not show it, and on
    the VM `script -qc "sudo -n echo hi" < /dev/null` printed no NUL. In the probe, `script` read the guest agent's stdin;
    whether that or sudo made it is not known.
Not measured here: the window (Linux ships command line only), a go-back as dev without sudo, Postgres (not on this VM),
a reboot after the uninstall.
