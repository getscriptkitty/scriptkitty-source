#!/usr/bin/env python3
"""Rows for integrations/agent/sk_agent.py, the bookmark hook for AI agents, against a fake service socket.

It must bookmark once per session (then once per window), say so once, and fail open: a missing, slow or refusing
service, or bad input, never blocks the agent (exit 0, never deny, held up no longer than SK_AGENT_MARK_WAIT).
Control: the fail-open rows are run once more against a hook that blocks and exits 2; they must FAIL for it. The
Cursor key rows are run once more against a hook that answers with a key Cursor does not document; they must FAIL.
H1/H2 (gate 28 Nov): the installed hook keeps working, and never exits 2, once the checkout it came from is gone; install
and uninstall touch only our own hook objects, keep a symlinked settings file a symlink, keep its mode, keep the backup
private and refuse a read-only file. Control: the same rows against the install this file had before (a few lines below,
old_install) and against the command form it wrote ("python3 <checkout>/sk_agent.py hook ..."); they must FAIL.
Cost: the hook's own time per call is measured and printed (a fake service answers at once, so the service's own
bookmark time is not in it).
"""
import json, os, shlex, shutil, socket, stat, statistics, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "..", "..", "integrations", "agent", "sk_agent.py")
TMP = tempfile.mkdtemp(prefix="skam")
BAD = os.path.join(TMP, "bad_hook.py")
with open(BAD, "w") as f:
    f.write("import sys, time\nsys.stdin.read()\ntime.sleep(2.5)\nprint('{\"permission\": \"deny\"}')\nsys.exit(2)\n")
ODDKEY = os.path.join(TMP, "oddkey_hook.py")
with open(ODDKEY, "w") as f:                 # the shape this hook had before: camelCase, which Cursor's docs do not list
    f.write("import sys\nsys.stdin.read()\nprint('{\"permission\": \"allow\", \"userMessage\": \"sk back m1\"}')\n")
CURSOR_KEYS = {"permission", "user_message", "agent_message"}   # cursor.com/docs/hooks, read 2026-11-28


class Fake:
    """A stand-in service: answers {"cmd":"mark"} as told ('ok', 'late', 'no', 'slow')."""

    def __init__(self, path, mode="ok"):
        self.path, self.mode, self.count, self.n = path, mode, 0, 6
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(path)
        self.s.listen(16)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            threading.Thread(target=self.one, args=(c,), daemon=True).start()

    def one(self, c):
        try:
            buf = b""
            while b"\n" not in buf:
                d = c.recv(4096)
                if not d:
                    return
                buf += d
            if json.loads(buf.decode()).get("cmd") != "mark":
                c.sendall(b'{"ok": false, "say": "not a mark"}\n')
                return
            self.count += 1
            if self.mode == "slow":
                time.sleep(10)
                return
            if self.mode == "no":
                c.sendall(b'{"ok": false, "say": "ScriptKitty is still taking its first look at your files."}\n')
                return
            self.n += 1
            r = {"ok": True, "mark": self.n, "t": time.time()}
            if self.mode == "late":
                r["late"] = "The service was 2 s behind."
            c.sendall((json.dumps(r) + "\n").encode())
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.s.close()


def run(cmd, ev, sock, env_extra=None, raw=None):
    env = dict(os.environ, HOME=os.path.join(TMP, "home"), SK_AGENT_STATE=os.path.join(TMP, "state"), SK_SOCK=sock,
               SK_AGENT_HOME=os.path.join(TMP, "agenthome"))
    env.update(env_extra or {})
    t0 = time.monotonic()
    r = subprocess.run(cmd, input=raw if raw is not None else json.dumps(ev), capture_output=True, text=True,
                       timeout=30, env=env)
    return r.returncode, r.stdout, r.stderr, time.monotonic() - t0


def msg(out):
    try:
        j = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return j.get("systemMessage") or j.get("user_message")


def claude(sid, event="PreToolUse"):
    return {"session_id": sid, "hook_event_name": event, "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}}


def cursor(cid, event="beforeShellExecution"):
    if event == "preToolUse":
        return {"conversation_id": cid, "hook_event_name": event, "tool_name": "Write",
                "tool_input": {"file_path": "app.py"}}
    return {"conversation_id": cid, "hook_event_name": event, "command": "rm -rf build"}


def codex(sid, tool="apply_patch"):
    return {"session_id": sid, "hook_event_name": "PreToolUse", "turn_id": "t1", "tool_name": tool,
            "tool_input": {"command": "*** Begin Patch"}}


def cursor_keys_ok(cmd, label, sock):
    """Every Cursor answer is one JSON object with only keys Cursor documents, and allows. Returns how many passed."""
    good = 0
    for i, (ev, s) in enumerate(((cursor("ck-%s-1" % label), sock), (cursor("ck-%s-1" % label), sock),
                                 (cursor("ck-%s-2" % label, "preToolUse"), sock),
                                 (cursor("ck-%s-3" % label), os.path.join(TMP, "no-such.sock")))):
        rc, out, _, _ = run(cmd + ["hook", "cursor"], ev, s)
        try:
            j = json.loads(out.strip())
        except ValueError:
            continue
        good += rc == 0 and isinstance(j, dict) and set(j) <= CURSOR_KEYS and j.get("permission") == "allow"
    return good


def old_install(path, cmd, tools):
    """The Claude Code install as it was before 28 Nov (afb9d57), for the controls: any group whose JSON names
    sk_agent.py was dropped whole, the file was replaced by a new one (a symlink became a file, the mode came from the
    umask), the backup was written with the umask's mode, and a read-only file was replaced like any other."""
    try:
        text = open(path).read()
        conf = json.loads(text)
    except FileNotFoundError:
        text, conf = None, {}
    hooks = conf.setdefault("hooks", {})
    for event, entry in (("SessionStart", {"hooks": [{"type": "command", "command": cmd}]}),
                         ("PreToolUse", {"matcher": tools, "hooks": [{"type": "command", "command": cmd}]})):
        lst = [e for e in hooks.get(event, []) if "sk_agent.py" not in json.dumps(e)]
        lst.append(entry)
        hooks[event] = lst
    if text is not None:
        with open(path + ".sk-backup", "w") as f:
            f.write(text)
    with open(path + ".sk-tmp", "w") as f:
        json.dump(conf, f, indent=2)
    os.replace(path + ".sk-tmp", path)


def h2_case(home, do_install, do_uninstall):
    """The H2 fixtures in one home; returns {row: passed}. do_install()/do_uninstall() act on home's settings."""
    got = {}
    real_dir = os.path.join(home, "dotfiles")
    os.makedirs(real_dir, exist_ok=True)
    os.makedirs(os.path.join(home, ".claude"), exist_ok=True)
    real = os.path.join(real_dir, "claude.json")
    link = os.path.join(home, ".claude", "settings.json")
    lint = {"matcher": "Bash", "hooks": [{"type": "command", "command": "lint.sh --skip sk_agent.py"}]}
    with open(real, "w") as f:
        json.dump({"hooks": {"PreToolUse": [lint]}}, f)
    os.chmod(real, 0o600)
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(os.path.join("..", "dotfiles", "claude.json"), link)
    do_install()
    c = json.load(open(real))
    got["symlink"] = os.path.islink(link) and os.path.realpath(link) == os.path.realpath(real) and any(
        "hook claude" in json.dumps(g) for g in c["hooks"]["PreToolUse"])
    got["mode"] = stat.S_IMODE(os.stat(os.path.realpath(link)).st_mode) == 0o600     # the file the agent now reads
    bk = [x for x in (real + ".sk-backup", link + ".sk-backup") if os.path.exists(x)]
    got["backup"] = bool(bk) and all(stat.S_IMODE(os.stat(x).st_mode) == 0o600 for x in bk)
    # the person puts their own hook into our group, next to ours
    c = json.load(open(real))
    for g in c["hooks"]["PreToolUse"]:
        if "hook claude" in json.dumps(g):
            g["hooks"].append({"type": "command", "command": "audit.sh"})
    with open(real, "w") as f:
        json.dump(c, f)
    do_install()                                # again, as after an update
    do_uninstall()
    c = json.load(open(real)) if os.path.exists(real) else {}
    pre = json.dumps(c.get("hooks", {}).get("PreToolUse", []))
    got["theirs"] = "audit.sh" in pre and "lint.sh --skip sk_agent.py" in pre and "hook claude" not in pre
    # a read-only file is refused and left exactly as it was
    with open(real, "w") as f:
        json.dump({"hooks": {}}, f)
    os.chmod(real, 0o444)
    before = open(real).read()
    for x in (real + ".sk-backup", link + ".sk-backup"):
        if os.path.exists(x):
            os.unlink(x)
    rc = do_install()
    got["readonly"] = rc == 1 and open(real).read() == before and not os.path.exists(real + ".sk-backup")
    os.chmod(real, 0o600)
    return got


rows = []


def row(name, ok, why=""):
    rows.append((name, bool(ok)))
    print("%-4s %s%s" % ("ok" if ok else "FAIL", name, ("  (" + why + ")") if why and not ok else ""))


def fail_open_rows(cmd, label):
    """The rows any hook must pass to be safe for the agent. Returns how many passed."""
    good = 0
    gone = os.path.join(TMP, "no-such.sock")
    rc, out, _, dt = run(cmd + ["hook", "claude"], claude("fo-%s-1" % label), gone)
    good += rc == 0 and '"deny"' not in out and dt < 2.0
    slow = os.path.join(TMP, "slow-%s.sock" % label)
    f = Fake(slow, "slow")
    rc, out, _, dt = run(cmd + ["hook", "claude"], claude("fo-%s-2" % label), slow, {"SK_AGENT_MARK_WAIT": "1"})
    good += rc == 0 and '"deny"' not in out and dt < 2.0
    f.close()
    rc, out, _, dt = run(cmd + ["hook", "cursor"], cursor("fo-%s-3" % label), gone)
    good += rc == 0 and '"allow"' in out and '"deny"' not in out and dt < 2.0
    rc, out, _, dt = run(cmd + ["hook", "claude"], None, gone, raw="{not json")
    good += rc == 0 and dt < 2.0
    rc, out, _, dt = run(cmd + ["hook", "codex"], codex("fo-%s-5" % label), gone)
    good += rc == 0 and '"deny"' not in out and "permissionDecision" not in out and dt < 2.0
    return good


def main():
    py = [sys.executable, HOOK]
    sock = os.path.join(TMP, "sk.sock")
    fake = Fake(sock)

    # 1. the first touch of a session saves one bookmark and says how to go back to it
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s1", "SessionStart"), sock)
    m = msg(out) or ""
    row("first event of a session saves a bookmark and names it", rc == 0 and fake.count == 1 and "m7" in m
        and "sk back m7" in m, "rc %s count %s msg %r" % (rc, fake.count, m))
    try:
        hso = json.loads(out.strip().splitlines()[-1]).get("hookSpecificOutput") or {}
    except (ValueError, IndexError, AttributeError):
        hso = {}
    row("SessionStart: the agent itself is told the bookmark (additionalContext), not only the person",
        isinstance(hso, dict) and hso.get("hookEventName") == "SessionStart"
        and "sk back m7" in (hso.get("additionalContext") or ""), out)
    # 2. the next call inside the window asks nothing and says nothing
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s1"), sock)
    row("a second call inside the window asks the service nothing", rc == 0 and fake.count == 1 and not out.strip(),
        "count %s out %r" % (fake.count, out))
    # 3. after the window: a new bookmark, no second message
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s1"), sock, {"SK_AGENT_MARK_EVERY": "0"})
    row("after the window: a new bookmark, said nothing again", rc == 0 and fake.count == 2 and not out.strip(),
        "count %s out %r" % (fake.count, out))
    # 4. another session gets its own first bookmark
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s2"), sock)
    row("another session gets its own bookmark", rc == 0 and fake.count == 3 and "m9" in (msg(out) or ""))
    # 5. no service: goes through, says so once
    gone = os.path.join(TMP, "gone.sock")
    rc, out, _, dt = run(py + ["hook", "claude"], claude("s3"), gone)
    row("no service: exit 0, says it is not running", rc == 0 and "not running" in (msg(out) or "") and dt < 2.0)
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s3"), gone, {"SK_AGENT_MARK_EVERY": "0"})
    row("no service, again: says nothing the second time", rc == 0 and not out.strip(), "out %r" % out)
    # 6. a slow service holds the agent up no longer than the limit
    slow = os.path.join(TMP, "slow.sock")
    fs = Fake(slow, "slow")
    rc, out, _, dt = run(py + ["hook", "claude"], claude("s4"), slow, {"SK_AGENT_MARK_WAIT": "1"})
    row("slow service: exit 0 within the 1 s limit (+start-up), says so", rc == 0 and dt < 2.0
        and "took longer" in (msg(out) or ""), "rc %s %.2fs %r" % (rc, dt, out))
    fs.close()
    # 7. a service that refuses: passes its words on, goes through
    no = os.path.join(TMP, "no.sock")
    fn = Fake(no, "no")
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s5"), no)
    row("refusing service: exit 0, its words passed on", rc == 0 and "first look" in (msg(out) or ""))
    fn.close()
    # 8. a late bookmark says it was late
    late = os.path.join(TMP, "late.sock")
    fl = Fake(late, "late")
    rc, out, _, _ = run(py + ["hook", "claude"], claude("s6"), late)
    row("late bookmark: saved and says it was late", rc == 0 and "2 s behind" in (msg(out) or ""))
    fl.close()
    # 9. bad input, no session id, unknown words
    rc, out, _, _ = run(py + ["hook", "claude"], None, sock, raw="{not json")
    row("broken JSON on stdin: exit 0", rc == 0 and '"deny"' not in out)
    rc, _, _, _ = run(py + ["hook", "claude"], None, gone, raw="")
    row("empty stdin: exit 0", rc == 0)
    # 10. Cursor: always allow, with or without a service
    rc, out, _, _ = run(py + ["hook", "cursor"], cursor("c1"), sock)
    j = json.loads(out.strip() or "{}")
    row("cursor: allow, bookmark saved and named", rc == 0 and j.get("permission") == "allow"
        and "sk back m" in j.get("user_message", ""), out)
    row("cursor: the agent itself is told the bookmark (agent_message)", "sk back m" in j.get("agent_message", ""),
        out)
    rc, out, _, _ = run(py + ["hook", "cursor"], cursor("c1"), sock)
    j = json.loads(out.strip() or "{}")
    row("cursor, second call: allow, nothing said", rc == 0 and j == {"permission": "allow"}, out)
    rc, out, _, _ = run(py + ["hook", "cursor"], cursor("c2"), gone)
    j = json.loads(out.strip() or "{}")
    row("cursor, no service: still allow", rc == 0 and j.get("permission") == "allow", out)
    rc, out, _, _ = run(py + ["hook", "cursor"], cursor("c3", "preToolUse"), sock)
    j = json.loads(out.strip() or "{}")
    row("cursor preToolUse before a file write: allow, bookmark named", rc == 0 and j.get("permission") == "allow"
        and "sk back m" in j.get("user_message", ""), out)
    blocked = os.path.join(TMP, "state-is-a-file")
    open(blocked, "w").close()
    rc, out, _, _ = run(py + ["hook", "cursor"], cursor("c4"), sock, {"SK_AGENT_STATE": blocked})
    j = json.loads(out.strip() or "{}")
    row("cursor, state folder unusable: still one allow answer", rc == 0 and j.get("permission") == "allow", out)
    # 10b. Codex: a PreToolUse hook like Claude Code's
    rc, out, _, _ = run(py + ["hook", "codex"], codex("x1"), sock)
    row("codex: first apply_patch saves a bookmark and names it", rc == 0 and "sk back m" in (msg(out) or "")
        and "permissionDecision" not in out, out)
    rc, out, _, _ = run(py + ["hook", "codex"], codex("x1", "Bash"), sock)
    row("codex, second call in the session: nothing said", rc == 0 and not out.strip(), out)
    # 11. the wrapper form, for agents with no hook (Codex and others)
    rc, out, err, _ = run(py + ["mark"], None, gone, raw="")
    row("mark with no service: exit 0, says so on stderr", rc == 0 and "not running" in err and not out)
    rc, out, err, _ = run(py + ["mark"], None, sock, raw="")
    row("mark: names the bookmark on stderr", rc == 0 and "sk back m" in err and not out)

    # 12. install and uninstall keep what was there
    home = os.path.join(TMP, "home")
    os.makedirs(os.path.join(home, ".claude"), exist_ok=True)
    theirs = {"model": "x", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.sh"}]}]}}
    cpath = os.path.join(home, ".claude", "settings.json")
    with open(cpath, "w") as f:
        json.dump(theirs, f)
    orig = open(cpath, "rb").read()
    for _ in range(2):
        rc, _, _, _ = run(py + ["install", "claude"], None, sock, raw="")
    c = json.load(open(cpath))
    pre = c["hooks"]["PreToolUse"]
    row("install claude twice: theirs kept, ours once, SessionStart added", rc == 0 and c.get("model") == "x"
        and len(pre) == 2 and sum("sk_agent.py" in json.dumps(e) for e in pre) == 1
        and len(c["hooks"]["SessionStart"]) == 1 and os.path.exists(cpath + ".sk-backup"), json.dumps(c))
    row("install claude twice: the backup still holds the file from before the first install",
        os.path.exists(cpath + ".sk-backup") and open(cpath + ".sk-backup", "rb").read() == orig)
    rc, _, _, _ = run(py + ["uninstall", "claude"], None, sock, raw="")
    c = json.load(open(cpath))
    row("uninstall claude: back to theirs", rc == 0 and c == theirs, json.dumps(c))
    edited = dict(theirs, model="y")           # the person edits the file after taking the hook out
    with open(cpath, "w") as f:
        json.dump(edited, f)
    eorig = open(cpath, "rb").read()
    rc, _, _, _ = run(py + ["install", "claude"], None, sock, raw="")
    c = json.load(open(cpath))
    row("install, uninstall, edit, install: the backup is the edited file, not the one from before the first install",
        rc == 0 and c.get("model") == "y" and os.path.exists(cpath + ".sk-backup")
        and open(cpath + ".sk-backup", "rb").read() == eorig, json.dumps(c))
    rc, _, _, _ = run(py + ["uninstall", "claude"], None, sock, raw="")
    c = json.load(open(cpath))
    row("uninstall claude again: back to the edited file", rc == 0 and c == edited, json.dumps(c))
    json.dump(theirs, open(cpath, "w"))        # the rows after this one start from theirs, as before
    rc, _, _, _ = run(py + ["install", "cursor"], None, sock, raw="")
    k = json.load(open(os.path.join(home, ".cursor", "hooks.json")))
    row("install cursor: version 1, file writes and shell and MCP", rc == 0 and k.get("version") == 1
        and set(k["hooks"]) == {"preToolUse", "beforeShellExecution", "beforeMCPExecution"}
        and "Write" in k["hooks"]["preToolUse"][0].get("matcher", ""), json.dumps(k))
    xhome = os.path.join(TMP, "codexhome")
    os.makedirs(xhome, exist_ok=True)
    xpath = os.path.join(xhome, "hooks.json")
    xtheirs = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "policy.py"}]}]}}
    with open(xpath, "w") as f:
        json.dump(xtheirs, f)
    rc, _, err, _ = run(py + ["install", "codex"], None, sock, {"CODEX_HOME": xhome}, raw="")
    x = json.load(open(xpath))
    pre = x["hooks"]["PreToolUse"]
    row("install codex: into CODEX_HOME, theirs kept, apply_patch covered, says to trust it in /hooks", rc == 0
        and len(pre) == 2 and pre[0] == xtheirs["hooks"]["PreToolUse"][0] and "apply_patch" in pre[1]["matcher"]
        and "/hooks" in err, json.dumps(x) + err)
    rc, _, _, _ = run(py + ["uninstall", "codex"], None, sock, {"CODEX_HOME": xhome}, raw="")
    row("uninstall codex: back to theirs", rc == 0 and json.load(open(xpath)) == xtheirs)
    with open(cpath, "w") as f:
        f.write("{broken")
    rc, _, _, _ = run(py + ["install", "claude"], None, sock, raw="")
    row("install over broken JSON: refuses, file untouched", rc == 1 and open(cpath).read() == "{broken")

    # 13. H1: the installed hook runs its own copy, so a checkout that moved or went away blocks nothing
    if os.name != "nt":
        co = os.path.join(TMP, "checkout", "integrations", "agent")
        os.makedirs(co)
        shutil.copy(HOOK, os.path.join(co, "sk_agent.py"))
        h1 = {"HOME": os.path.join(TMP, "h1home"), "SK_AGENT_HOME": os.path.join(TMP, "h1agent")}
        rc, _, err, _ = run([sys.executable, os.path.join(co, "sk_agent.py"), "install", "claude"], None, sock, h1, raw="")
        conf = json.load(open(os.path.join(TMP, "h1home", ".claude", "settings.json")))
        cmd = conf["hooks"]["PreToolUse"][-1]["hooks"][0]["command"]
        shutil.rmtree(os.path.join(TMP, "checkout"))           # the checkout goes away (or is moved, or switched)
        rc, out, _, _ = run(["/bin/sh", "-c", cmd], claude("h1-1"), sock, h1)
        row("H1: checkout deleted after install: the installed hook still runs, exit 0, bookmark named", rc == 0
            and "sk back m" in (msg(out) or ""), "rc %s cmd %r out %r" % (rc, cmd, out))
        kc = cmd.split(" hook ")[0].strip("'")
        row("H1: the command runs the hook's own copy (no python in front), private to the user",
            os.path.dirname(kc) == h1["SK_AGENT_HOME"] and stat.S_IMODE(os.stat(kc).st_mode) == 0o700
            and open(kc, "rb").readline().startswith(b"#!/"), "%r" % cmd)
        os.unlink(kc)                                            # even the copy goes away
        rc, out, _, _ = run(["/bin/sh", "-c", cmd], claude("h1-2"), sock, h1)
        row("H1: the hook's own copy deleted too: exit is not 2 (2 is the agents' block)", rc != 2,
            "rc %s" % rc)
        hit = rc != 2
        old_cmd = "%s %s hook claude" % (shlex.quote(sys.executable), shlex.quote(os.path.join(TMP, "checkout",
                                                                                                 "sk_agent.py")))
        rc, _, _, _ = run(["/bin/sh", "-c", old_cmd], claude("h1-3"), sock, h1)
        row("H1 control: the old command form with its checkout gone exits 2, which blocks the call", rc == 2 and hit,
            "rc %s" % rc)
        put = run(py + ["install", "claude"], None, sock, h1, raw="")
        run(py + ["uninstall", "claude"], None, sock, h1, raw="")
        row("H1: uninstall of the last agent takes the hook's own copy away", put[0] == 0
            and not os.path.exists(os.path.join(TMP, "h1agent", "sk_agent.py")))

        # 14. H2: only our own hook objects, the symlink kept, the mode kept, the backup private, read-only refused
        h2home = os.path.join(TMP, "h2home")
        h2 = {"HOME": h2home, "SK_AGENT_HOME": os.path.join(TMP, "h2agent")}
        got = h2_case(h2home, lambda: run(py + ["install", "claude"], None, sock, h2, raw="")[0],
                      lambda: run(py + ["uninstall", "claude"], None, sock, h2, raw="")[0])
        row("H2: a symlinked settings.json stays a symlink, and ours lands in the file it points to", got["symlink"])
        row("H2: the settings file keeps its 0600", got["mode"])
        row("H2: the backup is 0600", got["backup"])
        row("H2: install twice then uninstall: the person's own hook in our group, and one naming sk_agent.py, stay",
            got["theirs"])
        row("H2: a read-only settings file is refused, left as it was, no backup written", got["readonly"])
        oh = os.path.join(TMP, "h2old")
        ocmd = "%s /x/sk_agent.py hook claude" % sys.executable

        def oi():
            p = os.path.join(oh, ".claude", "settings.json")
            um = os.umask(0o022)
            try:
                old_install(p, ocmd, "Bash")
                return 0
            except OSError:
                return 1
            finally:
                os.umask(um)

        def ou():
            p = os.path.join(oh, ".claude", "settings.json")
            c = json.load(open(p))
            for ev in list(c.get("hooks", {})):
                c["hooks"][ev] = [e for e in c["hooks"][ev] if "sk_agent.py" not in json.dumps(e)]
            with open(p + ".sk-tmp", "w") as f:
                json.dump(c, f)
            os.replace(p + ".sk-tmp", p)
            return 0
        bad = h2_case(oh, oi, ou)
        row("H2 control: the old install fails every one of these rows (0 of 5 pass)", not any(bad.values()),
            "%r" % bad)

    # 15. the second gate (28 Nov): a Python with no os.fchmod, as on Windows (VM 121), installs and leaves no
    #     temporary file; a crash in the middle says why and leaves the settings file as it was; a number JSON cannot
    #     hold (1e400, NaN) refuses the install and leaves the file as it was, and ordinary numbers come back as they
    #     were.  Controls: the old way of writing the copy, and old_install, on the same inputs.
    wrap = os.path.join(TMP, "wrap.py")         # runs sk_agent.py with os changed as SK_TEST_OS says
    with open(wrap, "w") as f:
        f.write("import os, runpy, sys\n"
                "if 'nofchmod' in os.environ.get('SK_TEST_OS', ''):\n    del os.fchmod\n"
                "if 'boom' in os.environ.get('SK_TEST_OS', ''):\n"
                "    def _boom(*a, **k):\n        raise RuntimeError('made to fail here')\n    os.replace = _boom\n"
                "if 'cp1252' in os.environ.get('SK_TEST_OS', ''):\n"
                "    import builtins\n    _open = builtins.open\n"
                "    def _cp(f, mode='r', buffering=-1, encoding=None, *a, **k):\n"
                "        return _open(f, mode, buffering, encoding or (None if 'b' in mode else 'cp1252'), *a, **k)\n"
                "    builtins.open = _cp\n"
                "sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")

    def tmps(*dirs):
        return [n for d in dirs if os.path.isdir(d) for n in os.listdir(d) if "tmp" in n]

    w1 = {"HOME": os.path.join(TMP, "w1home"), "SK_AGENT_HOME": os.path.join(TMP, "w1agent"), "SK_TEST_OS": "nofchmod"}
    rc, _, err, _ = run([sys.executable, wrap, HOOK, "install", "claude"], None, sock, w1, raw="")
    sp = os.path.join(w1["HOME"], ".claude", "settings.json")
    left = tmps(w1["SK_AGENT_HOME"], os.path.dirname(sp))
    row("W1: no os.fchmod (as on Windows): install works, its copy is there, no temporary file left", rc == 0
        and os.path.exists(sp) and "hook claude" in open(sp).read() and not left
        and os.path.exists(os.path.join(w1["SK_AGENT_HOME"], "sk_agent.py")), "rc %s left %s err %r" % (rc, left, err[-300:]))
    oc = os.path.join(TMP, "w1old")
    os.makedirs(oc)
    old = ("import os\ndel os.fchmod\ndst = DST\ntmp = '%s.%d.tmp' % (dst, os.getpid())\n"
           "fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\ntry:\n    os.write(fd, b'x')\n"
           "    os.fchmod(fd, 0o700)\nfinally:\n    os.close(fd)\nos.replace(tmp, dst)\n").replace(
        "DST", repr(os.path.join(oc, "sk_agent.py")))
    r = subprocess.run([sys.executable, "-c", old], capture_output=True, text=True, timeout=30)
    row("W1 control: the old way of writing the copy, with no os.fchmod, stops on AttributeError and leaves its .tmp",
        r.returncode != 0 and "AttributeError" in r.stderr and any(n.endswith(".tmp") for n in os.listdir(oc)),
        "rc %s %s" % (r.returncode, os.listdir(oc)))
    w2 = {"HOME": os.path.join(TMP, "w2home"), "SK_AGENT_HOME": os.path.join(TMP, "w2agent"), "SK_TEST_OS": "boom"}
    sp2 = os.path.join(w2["HOME"], ".claude", "settings.json")
    os.makedirs(os.path.dirname(sp2))
    with open(sp2, "w") as f:
        f.write('{"model": "y"}\n')
    rc, _, err, _ = run([sys.executable, wrap, HOOK, "install", "claude"], None, sock, w2, raw="")
    left = tmps(w2["SK_AGENT_HOME"], os.path.dirname(sp2))
    row("W2: a failure it did not expect (os.replace raising): exit 1, says why, file as it was, no temporary file",
        rc == 1 and "RuntimeError" in err and "made to fail here" in err and open(sp2).read() == '{"model": "y"}\n'
        and not left, "rc %s left %s err %r" % (rc, left, err[-300:]))
    w3 = {"HOME": os.path.join(TMP, "w3home"), "SK_AGENT_HOME": os.path.join(TMP, "w3agent")}
    sp3 = os.path.join(w3["HOME"], ".claude", "settings.json")
    os.makedirs(os.path.dirname(sp3))
    strict = lambda s: json.loads(s, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    for word, text in (("1e400", '{"model": "z", "cleanupPeriodDays": 1e400, "hooks": {}}\n'),
                       ("NaN", '{"model": "z", "x": NaN}\n'), ("-Infinity", '{"x": -Infinity}\n')):
        with open(sp3, "w") as f:
            f.write(text)
        rc, _, err, _ = run(py + ["install", "claude"], None, sock, w3, raw="")
        row("W3: a settings file holding %s: install refuses, says so, the file left as it was" % word, rc == 1
            and word in err and open(sp3).read() == text and not os.path.exists(sp3 + ".sk-backup"),
            "rc %s err %r" % (rc, err[-300:]))
    plain = '{"a": 0.5, "big": 123456789012345678901234567890, "small": -1e-05, "n": 7}'
    with open(sp3, "w") as f:
        f.write(plain)
    rc, _, err, _ = run(py + ["install", "claude"], None, sock, w3, raw="")
    got = strict(open(sp3).read()) if rc == 0 else {}
    row("W3: ordinary numbers (0.5, a 30-digit integer, -1e-05) are written back as they were", rc == 0
        and all(got.get(k) == v for k, v in json.loads(plain).items()), "rc %s got %r" % (rc, got))
    ob = os.path.join(TMP, "w3old.json")
    with open(ob, "w") as f:
        f.write('{"model": "z", "cleanupPeriodDays": 1e400, "hooks": {}}\n')
    old_install(ob, "%s /x/sk_agent.py hook claude" % sys.executable, "Bash")
    try:
        strict(open(ob).read())
        dropped = False
    except ValueError:
        dropped = True
    row("W3 control: the old install writes 1e400 back as Infinity, which a strict JSON reader refuses", dropped
        and "Infinity" in open(ob).read(), open(ob).read()[:200])

    # 16. the third gate (28 Nov, VM 121): Windows reads a text file in its own code page (cp1252), so a settings file
    #     read without saying UTF-8 turned "José" into "JosÃ©", a deny rule with that name stopped matching, uninstall
    #     left it so, and the backup was not the file as it was.  Here open() reads and writes cp1252 unless told
    #     otherwise, as there (SK_TEST_OS=cp1252).  Control: the old read, text in that code page, on the same file.
    w4 = {"HOME": os.path.join(TMP, "w4home"), "SK_AGENT_HOME": os.path.join(TMP, "w4agent"), "SK_TEST_OS": "cp1252"}
    sp4 = os.path.join(w4["HOME"], ".claude", "settings.json")
    os.makedirs(os.path.dirname(sp4))
    theirs4 = {"model": "x", "permissions": {"deny": ["Read(/home/José/private/**)", "Bash(rm -rf /srv/Ünïcode)"]}}
    orig4 = (json.dumps(theirs4, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    with open(sp4, "wb") as f:
        f.write(orig4)
    rc, _, err, _ = run([sys.executable, wrap, HOOK, "install", "claude"], None, sock, w4, raw="")
    got4 = json.loads(open(sp4, "rb").read().decode("utf-8")) if rc == 0 else {}
    bk4 = open(sp4 + ".sk-backup", "rb").read() if os.path.exists(sp4 + ".sk-backup") else None
    row("W4: read in cp1252 (as on Windows): install keeps the deny rules naming José as they were, and the backup is "
        "the file byte for byte", rc == 0 and got4.get("permissions") == theirs4["permissions"]
        and "hook claude" in json.dumps(got4) and bk4 == orig4,
        "rc %s perms %r backup same %s err %r" % (rc, got4.get("permissions"), bk4 == orig4, err[-300:]))
    rc, _, err, _ = run([sys.executable, wrap, HOOK, "uninstall", "claude"], None, sock, w4, raw="")
    back4 = json.loads(open(sp4, "rb").read().decode("utf-8")) if rc == 0 else {}
    row("W4: uninstall in cp1252: back to theirs, the names as they were", rc == 0 and back4 == theirs4,
        "rc %s got %r err %r" % (rc, back4, err[-300:]))
    notu = b'{"model": "Jos\xe9"}\n'                # cp1252 bytes: not UTF-8
    with open(sp4, "wb") as f:
        f.write(notu)
    if os.path.exists(sp4 + ".sk-backup"):
        os.unlink(sp4 + ".sk-backup")
    rc, _, err, _ = run([sys.executable, wrap, HOOK, "install", "claude"], None, sock, w4, raw="")
    row("W4: a settings file that is not UTF-8: install refuses and says so, the file left byte for byte, no backup",
        rc == 1 and "UTF-8" in err and open(sp4, "rb").read() == notu and not os.path.exists(sp4 + ".sk-backup"),
        "rc %s err %r" % (rc, err[-300:]))
    ob4 = os.path.join(TMP, "w4old.json")
    with open(ob4, "wb") as f:
        f.write(orig4)
    with open(ob4, encoding="cp1252") as f:      # the old install's read, in Windows' code page
        old4 = json.load(f)
    with open(ob4, "w", encoding="cp1252") as f:
        json.dump(old4, f, indent=2)
    lost = json.loads(open(ob4, "rb").read().decode("utf-8")).get("permissions")
    row("W4 control: the old read (text in cp1252) turns José into JosÃ©, and the deny rule no longer "
        "matches", lost != theirs4["permissions"] and "JosÃ©" in json.dumps(lost, ensure_ascii=False),
        "got %r" % (lost,))

    # control: the same fail-open rows against a hook that blocks and denies
    want = fail_open_rows(py, "real")
    row("fail-open rows pass for the real hook (5 of 5)", want == 5, "%d of 5" % want)
    got = fail_open_rows([sys.executable, BAD], "bad")
    row("control: the same rows catch a hook that blocks and denies (0 of 5 pass)", got == 0, "%d of 5 passed" % got)
    want = cursor_keys_ok(py, "real", sock)
    row("cursor answers use only Cursor's documented keys (4 of 4)", want == 4, "%d of 4" % want)
    got = cursor_keys_ok([sys.executable, ODDKEY], "odd", sock)
    row("control: the same rows catch a hook that answers userMessage (0 of 4 pass)", got == 0, "%d of 4 passed" % got)

    # cost of the hook itself
    st = []
    for i in range(30):
        _, _, _, dt = run(py + ["hook", "claude"], claude("s1"), sock)
        st.append(dt)
    sm = []
    for i in range(15):
        _, _, _, dt = run(py + ["hook", "claude"], claude("cost-%d" % i), sock)
        sm.append(dt)
    base = []
    for i in range(15):
        t0 = time.monotonic()
        subprocess.run([sys.executable, "-c", "pass"], capture_output=True)
        base.append(time.monotonic() - t0)
    print("cost: a call inside the window (no bookmark): median %.0f ms, max %.0f ms over 30"
          % (1000 * statistics.median(st), 1000 * max(st)))
    print("cost: a call that saves a bookmark (fake service, answers at once): median %.0f ms over 15"
          % (1000 * statistics.median(sm)))
    print("cost: python3 starting and doing nothing, on this machine: median %.0f ms over 15"
          % (1000 * statistics.median(base)))
    fake.close()
    bad = sum(1 for _, ok in rows if not ok)
    print("%d ok, %d FAIL" % (len(rows) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
