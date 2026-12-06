# Try ScriptKitty in this codespace

This codespace is the same throwaway box as [README.md](README.md), running on GitHub's machine instead of yours. ScriptKitty is already installed and running over `~/shop`, a sample project on the box's own small disk.

Open a terminal (Terminal, then New Terminal). It starts in `~/shop` and prints the two steps:

1. `fake-agent`: a pretend agent deletes `app/`, `db/` and `uploads/` and rewrites `README.md`. Look: `ls`, `cat README.md`.
2. `sk back 2m`: then look again. `shop-check` compares every file byte for byte.

`sk back 2m` goes back two minutes; if more time has passed since the agent ran, use a bigger number.

What it runs with: the box's service holds the same powers as the `docker run` line in README.md (SYS_ADMIN, DAC_READ_SEARCH, AppArmor off, loop devices). Your terminal does not hold them. Nothing touches your own computer.

The codespace uses your own GitHub account's Codespaces hours. Delete it at github.com/codespaces when you are done.
