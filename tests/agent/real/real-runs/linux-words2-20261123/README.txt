Round 8: the count words and the preview words fixed in this round, on a real Linux.
VM 119 sk-lin-fresh (Debian 13.6, kernel 6.12.101+deb13-cloud-amd64, UTC), 23 Nov 2026 04:48-04:50 UTC (22 Nov, 23:48-23:50
EST), driven from the Pi through sandbox/sbx (SK_VMID=119 SK_NAME=sk-lin-fresh); started for this run (no other sk-* VM was
running) and shut down after (qm status 119: stopped).

What was installed (measured): `git archive` of the branch at 31516bf (skd, install.sh, packaging, tools, ui), tarball
sha256 63c4f7800b7a6959f9e1ea321f176a29863b31f7997d9f980ea2e89d51c408e3; the VM's own sha256sum printed the same
(vm119-install.txt). The 9 installed /usr/local/lib/scriptkitty/*.py are byte for byte the tarball's skd/*.py (cmp of the two
sha256 lists on the VM); daemon.py 05f1ce82..., cli.py 8498a8b4..., pgtrash.py 2a97419c..., adapters.py 8d6e3bcb... and
install.sh 5f7c2b44... are the branch's (sha256sum on the Pi of the same files at 31516bf). No old install was on the VM
(the round 6 run had removed it). /usr/local/bin/sk is `exec python3 -B /usr/local/lib/scriptkitty/cli.py`.

Files:
  vm-install.sh, vm-uninstall.sh   as in ../linux-e2e-20261123/ (the install prints pgtrash.py and adapters.py hashes too).
  probe-words2.py   (root on the VM, sha256 6be35fc0..., printed on line 1 of vm119-probe.txt): ../linux-e2e-20261123/
                    probe-e2e.py, the same steps, with two more results, COUNT WORDS and PREVIEW WORDS.
  vm119-{install,probe,uninstall}.txt   their outputs.

The run (probe exit 0, "RESULT ALL: PASS (8 of 8 steps as said)"):
  LOOK, LIST, UNDO ONE LINE, PREVIEW, PREVIEW SAYS THE CHMOD, BACK: as in round 6 (lines 28/29, bookmark m27): `sudo sk undo
    28` put log.txt back; the --as-tried go-back put all 12 places back as before the wreck (SHA-256, permissions, owner
    1001:1001), README-old.md and out.txt gone, no NOT AS PREVIEWED line.
  PREVIEW WORDS (item 2 of this round): `sudo sk back m27 --dry-run` printed
      "already as it was: /home/dev/e2e/log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)"
    (log.txt was put back by `sudo sk undo 28` just before; round 6 printed "put back: log.txt" here),
      "moved back: /home/dev/e2e/readme.md (from /home/dev/e2e/README-old.md)" and no "moved away" line (round 6 printed
    the rename twice), and its 12 place lines in name order with keep.sh's "settings put back: ... its permissions go from
    0600 to 0755" third, between data.csv and log.txt (round 6: last). The go-back that followed put log.txt at the same
    SHA-256 8d442f72e992f597 and keep.sh at 0755: what is put back is as before.
  COUNT WORDS (item 1): `sk` as dev printed "26,942 files" from the service's own count (plural() in the installed cli.py).
    The service's count on a whole disk is never 1, so "1 file" was shown by calling the installed cli.py's cmd_default
    with a status reply of 1 and of 2 files ("1 file", "2 files"), and the installed pgtrash._plain and
    adapters._db_report with a table of 1 and of 2 rows ("rows restored, 1 row now there.", "restored shop.t in database
    shop (1 row now there)", "put back shop.u ... (1 row now there; its rows were not checked: x)", and 2 rows), on the
    VM's own python3 (-I). Those inputs are stand-ins, not a real database go-back: there is no Postgres on this VM.
  UNINSTALL: "LEFT OF THE SERVICE: 0" (units, program, commands, settings, socket, run folder, processes, covers). The
    kept store /.scriptkitty (left on purpose, the uninstall names it), /home/dev/e2e, /opt/sk-e2e*, and the probe were
    then removed by hand to leave the VM clean.
Not measured here: a real database go-back's "1 row now there" (Postgres is not on this VM); the window's admin-only note
(ui/words.py; Linux ships command line only); a preview where the moved-back line is cut off by the 50-line limit (then the
"moved away" line is still printed, by design).
