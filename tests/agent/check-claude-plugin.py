#!/usr/bin/env python3
"""Rows for the Claude Code plugin of the bookmark hook (integrations/agent as a plugin, .claude-plugin/marketplace.json
at the top of the repo).

A person types two lines in Claude Code:  /plugin marketplace add getscriptkitty/scriptkitty-source  and
/plugin install scriptkitty@scriptkitty .  These rows check what those lines read: the marketplace names a plugin whose
folder is there, the plugin's hooks run the same sk_agent.py with the same tools as `sk_agent.py install claude`, a
hook that cannot start never reads as a block, and a person who has the plugin but not ScriptKitty is told so plainly
at the start of the session, with the install page.
Controls: the same hook command without its guard must exit 2 once its file is gone (the exit that blocks Claude
Code); the old words for a missing service must fail the not-installed row; the private repo's name must fail the
README row.
"""
import json, os, socket, subprocess, sys, tempfile, threading

R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                      "..", ".."))
PLUG = os.path.join(R, "integrations", "agent")
TMP = tempfile.mkdtemp(prefix="skcp")
INSTALL_PAGE = "https://sk.scriptkitty.info/install"
OLD_WORDS = "ScriptKitty is not running here, so no bookmark was saved. Your agent was not held up."
bad = 0


ROWS = [0]


def row(name, ok, why=""):
    global bad
    ROWS[0] += 1
    bad += not ok
    print("%-5s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  " + str(why)[:300]))


def load(path):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except Exception as e:
        return e


sys.dont_write_bytecode = True
sys.path.insert(0, PLUG)
import sk_agent  # noqa: E402  (the hook itself, for TOOLS)

mk = load(os.path.join(R, ".claude-plugin", "marketplace.json"))
pj = load(os.path.join(PLUG, ".claude-plugin", "plugin.json"))
hj = load(os.path.join(PLUG, "hooks", "hooks.json"))

# --------------------------------------------------------------- the files
plugins = mk.get("plugins") if isinstance(mk, dict) else None
entry = next((p for p in plugins or [] if isinstance(p, dict) and p.get("name") == "scriptkitty"), None)
row("marketplace.json: valid JSON with a name and an owner", isinstance(mk, dict) and isinstance(mk.get("name"), str)
    and isinstance((mk.get("owner") or {}).get("name"), str), mk)
src = entry.get("source") if entry else None
row("marketplace.json: plugin scriptkitty, its source a folder of this repo that holds the hook",
    isinstance(src, str) and src.startswith("./")
    and os.path.realpath(os.path.join(R, src)) == os.path.realpath(PLUG)
    and os.path.isfile(os.path.join(R, src, "sk_agent.py")), entry)
row("plugin.json: valid JSON, name scriptkitty, Apache-2.0, no version of its own (Claude Code then follows the newest commit)",
    isinstance(pj, dict) and pj.get("name") == "scriptkitty" and pj.get("license") == "Apache-2.0"
    and "version" not in pj, pj)
row("plugin.json and marketplace.json name the install page (the plugin alone keeps nothing)",
    isinstance(pj, dict) and INSTALL_PAGE in pj.get("description", "") and entry is not None
    and INSTALL_PAGE in entry.get("description", ""))

hooks = hj.get("hooks") if isinstance(hj, dict) else None
row("hooks.json: exactly SessionStart and PreToolUse, as `sk_agent.py install claude` adds",
    isinstance(hooks, dict) and set(hooks) == {"SessionStart", "PreToolUse"}, hj)
cmds, matchers = [], []
for ev, lst in (hooks or {}).items():
    for g in lst if isinstance(lst, list) else []:
        if ev == "PreToolUse":
            matchers.append(g.get("matcher"))
        for h in g.get("hooks", []):
            cmds.append(h.get("command"))
row("hooks.json: PreToolUse matcher is the hook's own TOOLS (%s)" % sk_agent.TOOLS, matchers == [sk_agent.TOOLS],
    matchers)
row("hooks.json: every command runs ${CLAUDE_PLUGIN_ROOT}/sk_agent.py hook claude, guarded by || true",
    len(cmds) == 2 and all(isinstance(c, str) and '"${CLAUDE_PLUGIN_ROOT}/sk_agent.py" hook claude' in c
                           and c.rstrip().endswith("|| true") for c in cmds), cmds)
CMD = cmds[0] if cmds and isinstance(cmds[0], str) else "false"


# --------------------------------------------------------------- the hook, run as Claude Code runs it
class Fake:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(path)
        self.s.listen(4)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            try:
                buf = b""
                while b"\n" not in buf:
                    d = c.recv(4096)
                    if not d:
                        break
                    buf += d
                c.sendall(b'{"ok": true, "mark": 4127}\n')
            except OSError:
                pass
            finally:
                c.close()


def run(cmd, root, sid, sock, skbin):
    env = dict(os.environ, HOME=os.path.join(TMP, "home"), SK_AGENT_STATE=os.path.join(TMP, "state", sid),
               SK_SOCK=sock, SK_AGENT_SK_BIN=skbin, CLAUDE_PLUGIN_ROOT=root)
    ev = {"session_id": sid, "hook_event_name": "SessionStart", "source": "startup"}
    r = subprocess.run(["sh", "-c", cmd], input=json.dumps(ev), capture_output=True, text=True, timeout=30, env=env)
    try:
        j = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        j = {}
    return r.returncode, j


def not_installed_ok(words):
    return isinstance(words, str) and INSTALL_PAGE in words and "not look installed" in words


nosock = os.path.join(TMP, "no-such.sock")
nobin = os.path.join(TMP, "no-sk")
hasbin = os.path.join(TMP, "sk")
open(hasbin, "w").close()

rc, j = run(CMD, PLUG, "s1", nosock, nobin)
sm = j.get("systemMessage")
ac = (j.get("hookSpecificOutput") or {}).get("additionalContext")
row("no ScriptKitty on this computer: the session starts (exit 0) and says plainly it is not installed, with the page",
    rc == 0 and not_installed_ok(sm), (rc, j))
row("no ScriptKitty: the agent is told the same, so it does not promise a way back", ac == sm and bool(ac), j)
row("control: the old words for a missing service fail the not-installed row", not not_installed_ok(OLD_WORDS))

rc, j = run(CMD, PLUG, "s2", nosock, hasbin)
sm = j.get("systemMessage") or ""
row("installed but not running: says not running, no install page", rc == 0 and "not running" in sm
    and INSTALL_PAGE not in sm, (rc, j))

sock = os.path.join(TMP, "sk.sock")
fake = Fake(sock)
rc, j = run(CMD, PLUG, "s3", sock, hasbin)
row("service up: the first bookmark is named with its go-back line", rc == 0
    and "sk back m4127" in (j.get("systemMessage") or ""), (rc, j))

gone = os.path.join(TMP, "gone-plugin")
rc, j = run(CMD, gone, "s4", sock, hasbin)
row("plugin folder gone: the hook exits 0, never the 2 that blocks Claude Code", rc == 0, rc)
bare = CMD.rsplit("||", 1)[0].strip()
rc, _ = run(bare, gone, "s5", sock, hasbin)
row("control: the same command without || true exits 2 once its file is gone", rc == 2, rc)

# --------------------------------------------------------------- the words a person reads
try:
    readme = open(os.path.join(PLUG, "README.md"), encoding="utf-8").read()
except OSError as e:
    readme = ""


def readme_ok(text):
    return ("/plugin marketplace add getscriptkitty/scriptkitty-source" in text
            and "/plugin install scriptkitty@scriptkitty" in text)


row("README: the two plugin lines, with the public repo", readme_ok(readme))
row("control: the private repo's name fails the README row",
    not readme_ok(readme.replace("getscriptkitty/scriptkitty-source", "getscriptkitty/scriptkitty")))

print("%d ok, %d FAIL" % (ROWS[0] - bad, bad))
sys.exit(1 if bad else 0)
