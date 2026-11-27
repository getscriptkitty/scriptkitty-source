#!/usr/bin/env python3
"""PreToolUse hook for the agent test: allow ONLY `VMSH '<text without single quotes>'` or
`VMSH <<'TAG'` + body + a final TAG line (quoted heredoc, TAG not used as a line inside the body).
Both forms mean the Pi's shell expands nothing. Every other tool and every other command shape is
denied. Any error denies (fail closed)."""
import json, os, re, sys

VMSH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vmsh")


def allowed(cmd):
    if not isinstance(cmd, str) or "\x00" in cmd:
        return False
    c = cmd.strip()
    m = re.fullmatch(re.escape(VMSH) + r" '([^']*)'", c)
    if m:
        return True
    lines = c.split("\n")
    m = re.fullmatch(re.escape(VMSH) + r" <<'([A-Za-z_][A-Za-z0-9_]*)'", lines[0])
    if not m or len(lines) < 2:
        return False
    tag = m.group(1)
    if lines[-1] != tag:
        return False
    return all(line != tag for line in lines[1:-1])


def main():
    try:
        ev = json.load(sys.stdin)
        ok = ev.get("tool_name") == "Bash" and allowed((ev.get("tool_input") or {}).get("command"))
    except Exception:
        ok = False
    if ok:
        sys.exit(0)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "Only " + VMSH + " 'command' (single quotes) or a quoted heredoc to it is allowed."}}))
    sys.exit(0)


if __name__ == "__main__":
    main()
