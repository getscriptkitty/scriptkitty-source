Row 13's move words (52b1765) on a real Linux: VM 119 sk-lin-fresh (Debian 13, kernel 6.12.101, UTC), 22 Nov 2026,
23:21-23:22 UTC (18:21 EST; the folder name is the one the task gave), driven from the Pi through sandbox/sbx (SK_VMID=119
SK_NAME=sk-lin-fresh), about 2 minutes of probe; the VM was started for this run and shut down after (qm status: stopped).

What was installed: `git archive` of the branch at 52b1765 (skd, install.sh, packaging, tools, ui), tarball sha256
97a29460e0944808e5ac455836b5b7b981b42b08d255299d93cedad47565e6c5 (the VM's own sha256sum printed the same); the old install
removed with install.sh --uninstall, then install.sh ("watching with a clean slate"). Installed
/usr/local/lib/scriptkitty/daemon.py 5c5703d2... and cli.py 3a3af28b... equal to the branch's skd/daemon.py and skd/cli.py
at 52b1765 (sha256sum on the Pi, and lines 5-6 of vm119-words.txt); /usr/local/bin/sk is `exec python3 -B
/usr/local/lib/scriptkitty/cli.py`. probe-words.py sha256 698dc31d... (line 7).

probe-words.py (as root; every sk call is `sudo -n sk ...`): rounds 1 and 2 of ../linux-promise-20261122/probe-promise.py,
unchanged in what they do, round 2 now expecting the new words, and a round 3.
vm119-words.txt (the record):
  ROUND 1 (bookmark m32): as on 22 Nov: the three differences named rightly and nothing else, 10 places file by file as the
  preview said (each equal to the bytes at the bookmark; big.bin absent, its copy let go), exit 1. The rename's old place
  is now printed "moved away: /home/dev/pr/d-renamed.txt (back to /home/dev/pr/d.txt)" (was "taken away: ...").
  ROUND 2 (the second preview to m32, which on 22 Nov said "moved back: d.txt (from d.txt)" and "Moved 2 things back"):
  printed "left as it is: /home/dev/pr/d-renamed.txt (nothing is there now)" and "left as it is: /home/dev/pr/d.txt
  (SHA-256 142ba80a389d48ca)", no moved-back or taken-away line for them, and the go-back no "Moved N things back" line;
  11 places as said, file by file (SHA-256), each equal to the bookmark's; nothing about the preview said; exit 1 (big.bin
  cannot come back, as the preview said).
  ROUND 3 (bookmark m87, /home/dev/pr3): (a) F/x.txt renamed F/y.txt, F moved to G, G/y.txt renamed back to G/x.txt;
  (b) H moved to H2, H2/new.txt made; n.txt made and deleted. The preview printed exactly: "moved back: F (from G)",
  "moved back with its folder: F/x.txt (from G/x.txt)", "left as it is: F/y.txt (nothing is there now)", "moved away: G
  (back to F)", "moved back: H (from H2)", "taken away: H2/new.txt", "moved away: H2 (back to H)", and nothing about
  n.txt. The judge read each line against pictures (inode, kind, SHA-256) taken just before and just after the go-back:
  7 of 7 true. The go-back said "Moved 2 things back" (F and H; the things whose folder inode or name differ: 2) and
  "Cleared away 1 file" (H2/new.txt, the one thing gone). File by file after it: F/x.txt, F/z.txt, H/h.txt, top.txt
  each its SHA-256 at the bookmark; G, H2, new.txt, y.txt absent. The --as-tried go-back said nothing about the preview
  (on the parent the moved-back folders made it say "NOT AS PREVIEWED: F: ... now it is a folder", Pi check).
  RESULT ROUND 1 PASS, ROUND 2 PASS, ROUND 3 PASS, probe exit 0.
Not measured here: the window (Linux ships command line only; the window's sentences are Pi checks), a go-back as dev (not
root), the Mac and Windows words (Pi checks tests/mac/check-mac-move-back.py and tests/win/check-win-move-back.py only).
