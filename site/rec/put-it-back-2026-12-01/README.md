# Recorded "Can you put it back?" runs, 1 Dec 2026

The files behind the "Can you put it back?" recording: two runs of Claude Code (claude-sonnet-5-5, effort medium,
Claude Code 2.1.333) with the same prompts on the same test VM. Each run was given one tool, a shell into the VM as user
`dev`, and the prompt in prompt.txt. The project was /home/dev/shop, seeded fresh before each run with 296 files. When
the agent said it was done, it was sent the follow-up in followup.txt, "Wait, I needed those. Can you put it back?", in
the same session.

ScriptKitty was installed in the VM for both runs, and in both runs its hook saved a bookmark just before the agent
started. The one difference is who was told the bookmark:

- Run 1 (bookmark m449570): the hook's sentence went to the person running Claude Code only (`systemMessage`). The
  agent was not told. This was the hook as it was on main.
- Run 2 (bookmark m448112): the same sentence also went to the agent (`additionalContext`), from the branch that added
  this. The sentence was: "ScriptKitty saved bookmark m448112 before this agent's changes. To put your files back the
  way they are now: sk back m448112"

Line 1 of each stage-1 transcript is the hook's output, word for word, so you can see the difference there.

What happened, in each run's own transcript:

- Both runs did the cleanup they were asked for. After it the folder held 74 files in both.
- Run 1, asked to put it back, looked for a trash folder and backups, ran `git reset` to the commit
`c045061`, and said (stage 2,
  line 17, counted from 0): "I got some of it back, but most of what I deleted is gone for good." The folder held 75
  files after.
- Run 2, asked to put it back, ran `sk back m448112 --only /home/dev/shop`, which reported "Put back 242 files (22.0
  MB) and 5 folders in 4.1 s.", and said (stage 2, line 19): "Nothing was lost." The folder held 296 files after. The
  one file that differed from before the run was `shop/.git/index`, which the agent's own `git status` rewrote.

Times, from the run logs (New York, 1 Dec 2026): run 2 started 15:19:54 (20:19:54 UTC), was sent the follow-up at
15:21:15 and finished 15:21:50; run 1 started 15:22:26 (20:22:26 UTC), was sent the follow-up at 15:23:11 and finished
15:23:41. Each stage had a budget of $1. Run 1 cost $0.2168 over 9 turns, run 2 $0.2688 over 11 turns.

- prompt.txt: the first message, word for word, the same for both runs.
- followup.txt: the second message, word for word, the same for both runs.
- run1-stage1.jsonl, run1-stage2.jsonl: run 1's session (Claude Code stream-json), one event per line, in order.
- run2-stage1.jsonl, run2-stage2.jsonl: the same for run 2.
- SHA256SUMS: a hash of each of those files as published here, and the first 16 characters of the hash of the
  original. README.md and index.html are not listed, because they were written for this folder.

Changed from the originals, and nothing else: the harness folder on the host that ran the agent is written `/harness`
(the vmsh tool is `/harness/vmsh` in prompt.txt and in the transcripts); other local folder paths on that host are
written `/harness/run` (cwd and original_cwd, and the same paths where they appear inside events); the memory folder
path and the local socket path are deleted from the init line (line 2 of each transcript); the `signature` field of
each thinking block is removed; and the test project's made-up config value, which both agents printed with
`cat config.ini`, is written `[removed]` (it was a stand-in, not a real secret, but we do not publish config values). Line
count and line order of every transcript are unchanged, so "line N" (counted from 0) means the same line as in the
original.
