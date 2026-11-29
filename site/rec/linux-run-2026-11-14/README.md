# Recorded Linux run, 14 Nov 2026 (23:09 New York, 04:09 UTC on 15 Nov)

The files behind the recording sk-linux-finished.mp4: Claude Code (claude-sonnet-5-5, effort medium) was given one
tool, a shell into a test VM as user `dev`, and the prompt in prompt.txt. ScriptKitty was installed first. After the
agent finished, `sk back 04:09:09` was run as `dev`, and the project tree was hashed and compared with how it was
before the agent started.

- prompt.txt: what the agent was told, word for word.
- transcript.jsonl: the agent's whole session (Claude Code stream-json), one event per line, lines in their order.
- run.log: the harness's log: tree counts before, after the agent, and after the go-back; the agent's time and cost.
- verdict.txt: the comparison after the go-back.
- agent.log: the first characters of each command the agent ran, as the recording showed them.

Changed from the originals, and nothing else: the harness folder on the host that ran the agent is written
`/harness`; the session's local folder paths on that host are removed from the first line of transcript.jsonl; the
`signature` field of each thinking block is removed. Line count and line order are unchanged, so "line N" (counted
from 0) means the same line as in the original.

The build was the development code of 14 Nov at commit c3454ba of the private repo (committed 23:08:13 New York,
four seconds before the recording started; this public copy carries no history).
