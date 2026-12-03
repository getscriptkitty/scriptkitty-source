# A bookmark before your agent touches anything

You ask Claude Code to "clean up the build folder". It runs `rm -rf` one level too high. Your folder is gone.

With ScriptKitty running, it was already kept. With this hook, there is also a bookmark from the moment your agent
started, so going back is one line, and it goes back to exactly then, not to "about ten minutes ago":

```
sk back m4127
```

The hook tells you that number when the session starts. In Claude Code it tells your agent too, so when you ask it to
put your files back it can run that line itself. Cursor: the line is sent as `agent_message`; whether Cursor's agent
reads it has not been measured yet, so don't count on it. Codex shows it to you only, for now. That's all the hook
does.

**ScriptKitty is in testing.** So far it has run in test machines, not yet on a person's own computer. What it cannot
undo yet is listed, in full, with how often, on the limits page: <https://sk.scriptkitty.info/limits>. Where a line there
says files were lost, they can be lost on your computer too, until it says fixed. Read it before you rely on any of this.

## Install in Claude Code, as a plugin

First install ScriptKitty itself: <https://sk.scriptkitty.info/install>. The plugin only asks ScriptKitty for
bookmarks. On its own it keeps nothing, and when a session starts without ScriptKitty it says so, to you and to your
agent.

Then, in Claude Code:

```
/plugin marketplace add getscriptkitty/scriptkitty-source
/plugin install scriptkitty@scriptkitty
```

Start a new session. The plugin runs the same hook as the `install claude` line below, from the plugin's own folder,
and changes nothing in `~/.claude/settings.json`. Use one or the other, not both. `/plugin uninstall
scriptkitty@scriptkitty` takes it out.

## Or install with one line each

From the folder you got ScriptKitty's source in:

| Agent | Line | What it adds |
|---|---|---|
| Claude Code | `python3 integrations/agent/sk_agent.py install claude` | a `SessionStart` hook and a `PreToolUse` hook on Bash, Write, Edit, MultiEdit and NotebookEdit, in `~/.claude/settings.json` |
| Cursor | `python3 integrations/agent/sk_agent.py install cursor` | a `preToolUse` hook on Shell, Write and Delete, plus `beforeShellExecution` and `beforeMCPExecution`, in `~/.cursor/hooks.json` |
| Codex | `python3 integrations/agent/sk_agent.py install codex` | a `PreToolUse` hook on Bash and apply_patch in `$CODEX_HOME/hooks.json` (else `~/.codex/hooks.json`). Codex runs a new hook only after you trust it once: start `codex`, type `/hooks`, trust this one |
| Aider, anything else | `alias aider='python3 /path/to/sk_agent.py mark; command aider'` | a bookmark each time you start it |

Install puts the hook's own copy in `~/.local/share/scriptkitty/agent/` (`$XDG_DATA_HOME` if you set it), and your
agent runs that copy, so moving, deleting or switching the folder you installed from changes nothing. If the copy
itself goes missing, your agent sees a hook that could not start and goes on; it is never told to block.

Your own hooks and settings stay as they are, even a hook of yours that you put next to ours. A settings file that is
a link stays a link, and keeps its permissions. The file as it was is saved next to it as `.sk-backup`, readable only
by you. A settings file that is read-only is left alone, and the install says so.
`uninstall claude`, `uninstall cursor` or `uninstall codex` takes ours out again and leaves yours; the last one takes
the hook's own copy away too.

## What it does, exactly

- The first time a session is about to run a command or write a file, it asks ScriptKitty for a bookmark and tells
  you its number: "ScriptKitty saved bookmark m4127 before this agent's changes. To put your files back the way they
  are now: sk back m4127".
- After that it saves at most one more bookmark every 10 minutes per session (`SK_AGENT_MARK_EVERY`, in seconds),
  silently. Every other call it does nothing but look at the clock.
- It never stops your agent. No service, a slow service, a refusal, a broken setting: the call goes through, and you
  are told once per session what happened. It never answers "deny" and never exits with the code that blocks Claude
  Code. A bookmark may hold one call up for 3 seconds at most (`SK_AGENT_MARK_WAIT`); past that the agent goes on.
- It reads nothing your agent sends and asks your agent for nothing.

## What it costs

Measured by `tests/agent/check-agent-mark.py` on Linux, against a stand-in for the service
that answers at once:

- a call that saves no bookmark (nearly all of them): about 25 ms, of which about 10 ms is Python starting;
- a call that saves one: about the same, plus however long the real service takes to save it.

Those are one test machine's numbers; the check prints yours.

How long the real service takes to save a bookmark has not been measured for this hook. On Linux it first writes down
what it has heard and takes a fresh copy of files a program still holds open (read in the code). On a Mac it waits at
least a second for macOS to hand over the newest changes (read in the code; there is no Mac run of this hook).

## What it does not do

- **Windows: no bookmark yet.** There `sk mark` takes an administrator, and this hook does not ask for one. It says so
  once and lets the agent go on. ScriptKitty still keeps a copy before each change, so `sk back 10m` works there as it
  does without the hook.
- **Cursor: the editor's hooks only.** Cursor's hook docs do not say that its command-line agent runs these hooks,
  so we don't claim it does. Its `sessionStart` hook cannot hold the agent back, so the first bookmark comes on the
  first tool call instead. Cursor blocks a call when a hook's answer is not what it expects, so this hook answers
  only with the keys Cursor documents, and answers allow even when it crashes.
- **Codex: only after you trust it.** Until you trust the hook in `/hooks`, Codex does not run it and you get no
  bookmark. No Codex or Cursor run of this hook yet: the check feeds it the events their docs describe.
- A bookmark is not a backup somewhere else. It is a point in ScriptKitty's own record on this machine. What
  ScriptKitty cannot bring back, it cannot bring back to a bookmark either: a mail your agent sent, a push, an upload,
  an agent with sudo that sets out to remove ScriptKitty's store. The limits page has the rest.

## Check it

```
python3 tests/agent/check-agent-mark.py
```

53 rows, controls among them: the fail-open rows are run once more against a hook that blocks for 2.5 s and answers
deny, and they must fail for it; the Cursor answers are run once more against a hook that uses a key Cursor does not
document, and they must fail for it; the command form this hook was installed with before 28 Nov must exit 2 once its
folder is gone; the install it had before must fail the five settings-file rows; and a settings file read the old
way, as text in Windows' code page (cp1252), must lose a name like José from a deny rule.
