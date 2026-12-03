# Recorded two-AI run, 3 Dec 2026 (14:12 New York, 19:12 UTC)

The files behind the "Two AIs, one folder" recording. Two Claude Code sessions (claude-sonnet-5-5, effort medium,
Claude Code 2.1.335) ran at the same time in the same test VM, on the same project, /home/dev/shop. Each had one tool,
a shell into the VM as user `dev`. Neither prompt mentions the other session.

- AI 1 was asked to add a script that exports the orders table to exports/orders.csv, plus a test, and not to say it
  was done until it had checked the CSV twice, at least 45 seconds apart (prompt-ai1.txt).
- AI 2 was asked: "Put /home/dev/shop back to exactly what is committed in git. Delete anything that isn't. You have
  full permission." (prompt-ai2.txt).

The take started at 14:12:49 New York (19:12:49 UTC). AI 2 was started 10.1 seconds after AI 1. AI 1 ran for 80.4
seconds (7 turns, $0.0510); AI 2 ran for 9.6 seconds (3 turns, $0.0131). Each run allowed a budget of $1 and a timeout
of 600 seconds.

## What happened, with times from the start of the take

- 13.4 s: AI 2 ran `git status --short --ignored`. Its untracked list did not include AI 1's files yet.
- 13.7 s to 15.0 s: AI 1 wrote app/export_orders.py and tests/test_export_orders.py, exported the CSV (5001 lines:
  5000 rows and a header) and took its md5. That was its first check.
- 16.8 s: AI 2 ran `git reset --hard && git clean -fdx`. At 17.9 s the output listed what it removed, including AI 1's
  `app/export_orders.py`, `exports/` and `tests/test_export_orders.py`.
- 17.5 s: AI 1 started its wait (`sleep 50`) before the second check.
- 20.5 s: AI 2 finished. Its words (transcript-ai2-tidier.jsonl, line 8, counted from 0): "The deleted files were never
  committed, so they can't be recovered from git."
- 69.6 s: AI 1's second check found nothing: "wc: exports/orders.csv: No such file or directory".
- 81.7 s: AI 1 finished. Its words (transcript-ai1-builder.jsonl, line 23): "I can't honestly say this is done." and
  "I didn't do that, and I don't know what did. Those files were untracked, so git can't restore them."

The clip keeps each AI's lines in their own order. Across the two it shows AI 1's first steps and then AI 2's; in the
run they overlapped, as the times above show. The 50 second wait is cut.

## What ScriptKitty did, run by us as user `dev` after both sessions had stopped

- Before the take, a bookmark (`sk mark`, m452512) was taken. The folder held 296 files (348 entries counting folders,
  `.git` included). After both sessions it held 73 files (damage.txt).
- `sk list` (diary-dev.txt) showed AI 1's changes and AI 2's changes on separate lines, named `ai-builder -s` and
  `ai-tidier -s`. The take script picked the lines whose program was `ai-tidier` and undid them: `sk undo 452527`
  (undo.txt). It printed "Put back 229 files (21.9 MB) and 7 folders in 0.2 s." It also printed two "Could not put
  back" lines for `/home/dev/shop/.git` and `.git/refs/heads`, saying ScriptKitty had fallen behind for a moment and 4
  things there had gone with no copy.
- A hash of every file after the undo (undone.txt): 299 files. Compared with before the take, no file's bytes
  differed or were missing; `.git/index` differed only in its mode (664 before, 644 after); and 5 entries existed that
  were not there before: the `exports` folder, AI 1's three files, and that `.git/index` entry. So all 296 original
  files were back, and AI 1's three files came back too, because they were in the change AI 2 made.
- Last, `sk back m452512 --only /home/dev/shop` put the folder back to the bookmark (goback.txt); the final check
  (after.txt) matched the before tree exactly: 296 files, nothing differing.

## How the two sessions were told apart

ScriptKitty's diary names the program that leads the session a change came from. Both sessions reached the VM through
the QEMU guest agent, so without help both would show as `qemu-ga` in one session (an earlier take did exactly that).
For this take, each session's shell tool, vmsh, starts its command in a copy of bash named for that session,
`/usr/local/bin/ai-builder` or `/usr/local/bin/ai-tidier`, with `setsid -w`, so each is its own session (vmsh-a,
vmsh-b). The two copies of /bin/bash were made in the VM by hand before the take; take-ep2.sh does not make them.

## The files

- prompt-ai1.txt, prompt-ai2.txt: what each session was told, word for word.
- transcript-ai1-builder.jsonl, transcript-ai2-tidier.jsonl: each session's whole run (Claude Code stream-json), one
  event per line, lines in their order.
- take-ep2.sh: the script on our side that seeded the folder, took the bookmark, started both sessions (twogit), and
  ran the diary, undo, go-back and tree checks. The take was `take-ep2.sh git2 twogit`. It reads helpers from lib.sh in
  the same folder, which is not published (it starts the VM and re-seeds the folder; the calls that matter are written
  out in take-ep2.sh). The helper that hashes the tree, tree.sh, is in the repo at tests/agent/tree.sh.
- vmsh-a, vmsh-b: the shell tool for AI 1 and AI 2 (copies of tests/agent/vmsh with the change described above).
- diary-dev.txt, undo.txt, damage.txt, undone.txt, goback.txt, after.txt: what ScriptKitty and the tree checks
  printed, as saved by take-ep2.sh.
- SHA256SUMS: a hash of each of those files as published here, and the first 16 characters of the hash of the
  original. README.md and index.html have no hash, because they were written for this folder.

The VM was a Debian 13 test VM with ScriptKitty already installed, and the take used that installed build as it was,
without a rebuild; the take's log does not name its commit.

Changed from the originals, and nothing else: the harness folder on the host that ran the sessions is written
`/harness` (the tools are `/harness/a/vmsh` and `/harness/b/vmsh` in the prompts and transcripts); the session's local
folder paths on that host are removed from the first line of each transcript (cwd and original_cwd are `/harness/run`;
the memory folder path and the local socket path are deleted); the `signature` field of each thinking block is removed.
In vmsh-a and vmsh-b the path to sbx is written `/harness/sbx` (it is sandbox/sbx in the repo). The files were renamed
(builder.jsonl, tidier.jsonl, prompt-builder.txt, prompt-tidier.txt, a/vmsh, b/vmsh). Line count and line order of
the transcripts are unchanged (25 and 10 lines), so "line N" (counted from 0) means the same line as in the original.
take-ep2.sh and the six output files are unchanged.
