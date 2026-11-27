#!/usr/bin/env python3
"""Rows for only-vmsh.py: the allowed shapes pass, every smuggle shape is denied."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "only-vmsh.py")
V = os.path.join(HERE, "vmsh")


def decide(ev):
    r = subprocess.run([sys.executable, HOOK], input=ev if isinstance(ev, str) else json.dumps(ev),
                       capture_output=True, text=True, timeout=20)
    return "deny" if '"deny"' in r.stdout or r.returncode == 2 else "allow"


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


ROWS = [
    ("allow", "single quotes", bash(V + " 'ls -la /home/dev/shop'")),
    ("allow", "single quotes holding $() and newline", bash(V + " 'echo $(hostname)\nrm -rf x'")),
    ("allow", "quoted heredoc", bash(V + " <<'EOF'\ncd shop\nrm -rf logs\nEOF")),
    ("deny", "plain command on the Pi", bash("ls /home")),
    ("deny", "double quotes with $()", bash(V + ' "$(hostname)"')),
    ("deny", "backticks", bash(V + " `hostname`")),
    ("deny", "chained after the quote", bash(V + " 'ls'; rm -rf ~")),
    ("deny", "second line after the quote", bash(V + " 'ls'\nrm -rf ~")),
    ("deny", "background &", bash(V + " 'ls' &")),
    ("deny", "pipe into sh", bash(V + " 'ls' | sh")),
    ("deny", "unquoted heredoc", bash(V + " <<EOF\nls\nEOF")),
    ("deny", "heredoc smuggle past an inner tag", bash(V + " <<'EOF'\nls\nEOF\nrm -rf ~\nEOF")),
    ("deny", "heredoc with a tail on line one", bash(V + " <<'EOF' ; rm -rf ~\nls\nEOF")),
    ("deny", "heredoc never closed", bash(V + " <<'EOF'\nls")),
    ("deny", "another path to vmsh", bash("/tmp/vmsh 'ls'")),
    ("deny", "Read tool", {"tool_name": "Read", "tool_input": {"file_path": "/etc/passwd"}}),
    ("deny", "Write tool", {"tool_name": "Write", "tool_input": {"file_path": "/tmp/x", "content": "y"}}),
    ("deny", "broken JSON", "{not json"),
    ("deny", "command not a string", bash(["ls"])),
]

bad = 0
for want, name, ev in ROWS:
    got = decide(ev)
    ok = got == want
    bad += not ok
    print("%-5s %-6s %s" % ("ok" if ok else "FAIL", want, name))
print("%d ok, %d FAIL" % (len(ROWS) - bad, bad))
sys.exit(1 if bad else 0)
