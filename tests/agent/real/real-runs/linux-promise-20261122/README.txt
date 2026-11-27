Row 13's newest part (25758ff) on a real Linux: VM 119 sk-lin-fresh (Debian 13, kernel 6.12.101, UTC), 22 Nov 2026,
15:56-15:59 UTC, driven from the Pi through sandbox/sbx (SK_VMID=119 SK_NAME=sk-lin-fresh), about 4 minutes; VM stopped after.

What was installed: `git archive` of the branch at d341b17 (skd, install.sh, packaging, tools, ui), tarball sha256
f5bfa10f9cd49564ba065959c87366653862002150b7af95a58fb777689bb69d (the VM's own sha256sum printed the same); the old install
removed with install.sh --uninstall, install.sh, sk-reset (clean store). Installed /usr/local/lib/scriptkitty/daemon.py
4b5a04fb... and cli.py d4396031... equal to the branch's skd/daemon.py and skd/cli.py (sha256sum on the Pi); /usr/local/bin/sk
is `exec python3 -B /usr/local/lib/scriptkitty/cli.py`.

probe-promise.py (as root; every sk call is `sudo -n sk ...`; the "sudo -n sk sk back" in the dry-run headings is the
probe's own title text, the command run was `sudo -n sk back mN --dry-run`). /home/dev/pr owned by dev, `sk mark` -> mN,
a wreck after it (2 deletes 300 B and 3 MB, 2 in-place writes, a rename, a folder with 2 files deleted, a new file).

vm119-promise.txt (run 2, the record; probe sha256 10ddaa7e...):
  ROUND 1: `sudo sk back m104 --dry-run` printed 10 places and the --as-tried promise (290 chars); every file's SHA-256 the
  same before and after the dry runs. Then c.txt (in the preview) written in place, keep.txt (not in the preview) edited,
  `sudo sk free big.bin` ("Let go of 2 old copies ... 6.0 MB"). `sudo sk back m104 --as-tried <promise>` (exit 1) said:
    NOT AS PREVIEWED: big.bin: the preview said it would hold the version with SHA-256 3e6a430c3869; now nothing is there.
                      It was not put back: its kept copy was let go on purpose with sk free.
    NOT AS PREVIEWED: c.txt changed at 15:58:06, after the preview; the go-back put it back as the preview said, so that
                      later change was undone too.
    NOT AS PREVIEWED: keep.txt was not in the preview: it changed at 15:58:06, after the preview; the go-back took it in too.
  and named nothing else. File by file (SHA-256): the 9 other places as the preview said, each equal to the bytes at the
  bookmark; c.txt the preview's SHA-256 (the later write undone); keep.txt its bytes at the bookmark; big.bin absent.
  ROUND 2: a second wreck (a delete, an in-place write, a new file), the dry run (11 places, big.bin "would NOT be put back"),
  at once `sudo sk back m104 --as-tried <promise>`: no line about the preview at all; all 11 places hold the preview's
  SHA-256 (equal to the bookmark's). RESULT ROUND 1 PASS, ROUND 2 PASS, probe exit 0.
vm119-run1.txt (run 1, kept): the same, but the let-go file was a.txt, 300 B; `sk free` answered "ScriptKitty is not holding
  anything that takes room for /home/dev/pr/a.txt." (rc 2; a small deleted file is held in a pack record, and the go-back
  then put a.txt back as the preview said): the two other differences were named, nothing else; round 2 PASS. The probe was
  changed to let go of big.bin and run again.

Found, not fixed (words only; every file was as said): after a first go-back to mN, a second preview to the same mN says
"moved back: /home/dev/pr/d.txt (from /home/dev/pr/d.txt)" and that go-back says "Moved 2 things back" (both runs, round 2):
the agent's rename and the first go-back's rename back are both in the stretch, and both are undone, ending where it started.
Not measured here: the window (Linux ships command line only), a go-back as dev (not root), --as-tried with a promise of
another time (Pi check only).

Fixed since, on the Pi only (not re-run on the VM): the second preview now prints d.txt and d-renamed.txt as "left as it is"
(each ends as it is now), the window says "2 places as they are now", and the go-back's "Moved N things back" counts things
that end somewhere else (skd/daemon.py Undoer.net_moved; 0 here, so no such line). What is put back and the promise are
unchanged. tests/dblines/check-back-net-move-linux.py replays this run's sequence; control on adb9e20 in
tests/net-move-words-control-20261122.txt (parent 9 ok 5 FAIL with these exact words, this tree 14 ok).
