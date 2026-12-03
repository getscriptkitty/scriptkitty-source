#!/usr/bin/env python3
"""ScriptKitty for AI coding agents: a bookmark before the agent first touches your files.

  sk_agent.py hook claude                  Claude Code hook (SessionStart, PreToolUse). Reads the hook's JSON on stdin.
  sk_agent.py hook cursor                  Cursor hook (preToolUse, beforeShellExecution, beforeMCPExecution).
                                           Always answers allow.
  sk_agent.py hook codex                   Codex hook (PreToolUse on Bash and apply_patch).
  sk_agent.py mark                         one bookmark now, for any other agent:  sk_agent.py mark; aider
  sk_agent.py install claude|cursor|codex  add the hook to ~/.claude/settings.json, ~/.cursor/hooks.json or
                                           $CODEX_HOME/hooks.json (~/.codex/hooks.json)
  sk_agent.py uninstall claude|cursor|codex

One bookmark per session, then at most one every SK_AGENT_MARK_EVERY seconds (default 600). A bookmark may hold the
agent up for SK_AGENT_MARK_WAIT seconds at most (default 3). It fails open: whatever goes wrong (no service, a slow
service, a refusal, bad input), the agent's call goes through, and the person is told once per session. It never
exits 2 and never answers deny.
"""
import hashlib, json, os, shlex, shutil, socket, sys, time

TOOLS = "Bash|Write|Edit|MultiEdit|NotebookEdit"
CURSOR_TOOLS = "Shell|Write|Delete"                 # Cursor's preToolUse names its tools by type
CODEX_TOOLS = "Bash|apply_patch|Edit|Write"         # Codex: shell and file edits (Edit/Write are apply_patch aliases)
AGENTS = ("claude", "cursor", "codex")


def every():
    try:
        return max(0.0, float(os.environ.get("SK_AGENT_MARK_EVERY", "600")))
    except ValueError:
        return 600.0


def wait():
    try:
        return min(30.0, max(0.1, float(os.environ.get("SK_AGENT_MARK_WAIT", "3"))))
    except ValueError:
        return 3.0


def sock_path():
    if os.environ.get("SK_SOCK"):
        return os.environ["SK_SOCK"]
    return "/var/run/scriptkitty.sock" if sys.platform == "darwin" else "/run/scriptkitty.sock"


INSTALL_PAGE = "https://sk.scriptkitty.info/install"
NOT_INSTALLED = ("ScriptKitty is not running here, and it does not look installed: this computer has no sk command. "
                 "This hook only asks ScriptKitty for bookmarks and keeps no copies of its own, so nothing was saved. "
                 "Your agent was not held up. To install ScriptKitty: " + INSTALL_PAGE)


def sk_found():
    """Is ScriptKitty's sk command on this computer?  A plugin can be installed before the service is, and then the
    person must be told plainly that the plugin alone keeps nothing.  SK_AGENT_SK_BIN names the one place to look
    (for the checks)."""
    own = os.environ.get("SK_AGENT_SK_BIN")
    if own:
        return os.path.exists(own)
    return bool(shutil.which("sk")) or os.path.exists("/usr/local/bin/sk")


def state_dir():
    base = os.environ.get("SK_AGENT_STATE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "scriptkitty", "agent")
    os.makedirs(base, mode=0o700, exist_ok=True)
    return base


def key_for(ev, who):
    sid = ev.get("session_id") or ev.get("conversation_id") or ""
    if not isinstance(sid, str) or not sid:
        sid = "ppid-%d" % os.getppid()
    return hashlib.sha256(("%s:%s" % (who, sid)).encode()).hexdigest()[:24]


def load(path):
    try:
        with open(path) as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def save(path, st):
    try:
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, path)
    except Exception:
        pass


def ask_mark(limit):
    """(bookmark number or None, words for the person or None)."""
    if not hasattr(socket, "AF_UNIX") or os.name == "nt":
        return None, ("On Windows this hook cannot save a bookmark yet (there it takes an administrator's sk mark). "
                      "Your agent was not held up; ScriptKitty still keeps a copy before each change, so sk back 10m works.")
    p = sock_path()
    if not os.path.exists(p):
        if not sk_found():
            return None, NOT_INSTALLED
        return None, "ScriptKitty is not running here, so no bookmark was saved. Your agent was not held up."
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    buf = b""
    try:
        s.settimeout(min(0.5, limit))
        try:
            s.connect(p)
        except PermissionError:
            return None, "ScriptKitty would not let this user ask for a bookmark, so none was saved."
        except OSError:
            return None, "ScriptKitty is not answering, so no bookmark was saved. Your agent was not held up."
        deadline = time.monotonic() + limit
        s.sendall(b'{"cmd": "mark"}\n')
        while b"\n" not in buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout()
            s.settimeout(left)
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except socket.timeout:
        return None, ("ScriptKitty took longer than %g s to save a bookmark, so your agent went on without waiting. "
                      "Going back to a clock time still works, like: sk back 10m" % limit)
    except OSError:
        return None, "ScriptKitty stopped answering, so no bookmark was saved. Your agent was not held up."
    finally:
        s.close()
    try:
        r = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))
    except ValueError:
        return None, "ScriptKitty's answer could not be read, so no bookmark was saved."
    m = r.get("mark") if isinstance(r, dict) else None
    if isinstance(r, dict) and r.get("ok") is True and isinstance(m, int) and not isinstance(m, bool):
        late = r.get("late") if isinstance(r.get("late"), str) else None
        return m, late
    say = r.get("say") if isinstance(r, dict) and isinstance(r.get("say"), str) else "it said no."
    return None, "No bookmark was saved. ScriptKitty said: " + say[:300]


def step(ev, who, now=None):
    """One hook event: returns the words for the person, or None. Never raises."""
    try:
        now = time.time() if now is None else now
        path = os.path.join(state_dir(), key_for(ev, who) + ".json")
        st = load(path)
        last = st.get("last")
        if isinstance(last, (int, float)) and now - last < every():
            return None
        st["last"] = now                      # a failed try counts too, so a stopped service costs one try per window
        m, words = ask_mark(wait())
        msg = None
        if m is not None:
            st.setdefault("marks", []).append(m)
            st["marks"] = st["marks"][-50:]
            if not st.get("told"):
                st["told"] = True
                msg = ("ScriptKitty saved bookmark m%d before this agent's changes. To put your files back the way they "
                       "are now: sk back m%d" % (m, m))
                if words:
                    msg += " (" + words + ")"
        elif not st.get("warned"):
            st["warned"] = True
            msg = words
        save(path, st)
        return msg
    except Exception as e:
        return "The ScriptKitty hook hit an error (%s) and let the agent go on." % e.__class__.__name__


def read_event():
    try:
        ev = json.loads(sys.stdin.read() or "{}")
        return ev if isinstance(ev, dict) else {}
    except Exception:
        return {}


def hook(who):
    ev = read_event()
    msg = step(ev, who)
    try:
        if who == "cursor":
            out = {"permission": "allow"}
            if msg:
                out["user_message"] = msg     # Cursor's own key; a key it does not know can make it block the call
                out["agent_message"] = msg    # Cursor's documented key for words the agent itself reads
            print(json.dumps(out))
        elif msg:
            out = {"systemMessage": msg}      # Claude Code shows this to the person only; the model never sees it
            event = ev.get("hook_event_name")
            if who == "claude" and event in ("SessionStart", "PreToolUse"):
                # The trial of 1 Dec (VM 116): told only by systemMessage, the agent said the files were "not
                # recoverable"; told the same sentence as additionalContext, it ran sk back itself and put all of
                # them back. So the model is told too.
                out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": msg}
            print(json.dumps(out))
    except Exception:
        pass
    return 0


def mark_now():
    m, words = ask_mark(wait())
    try:
        if m is not None:
            sys.stderr.write("ScriptKitty bookmark m%d. To put your files back to here: sk back m%d\n" % (m, m))
        elif words:
            sys.stderr.write(words + "\n")
    except Exception:
        pass
    return 0


# ---------------------------------------------------------------- install
# H1 (gate 28 Nov): the hook used to be installed as "python3 <this checkout>/sk_agent.py hook ...". Once that checkout
# moved, was deleted or was switched to a branch without this file, python3 exited 2, and Claude Code and Cursor take
# exit 2 as "block": every Write and Bash of the agent was refused. Now install puts a copy of this file in a place of
# its own and the hook command runs that copy itself (no interpreter in front of it), so a missing copy is "command not
# found" (127), which the agents count as a failed hook and let the call through, never as a block.
# H2: install and uninstall touch only our own hook objects, write through a symlinked settings file, keep its mode, keep
# the backup private, and refuse a file they cannot write instead of half-writing it.

def home_dir():
    return os.environ.get("SK_AGENT_HOME") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
        "scriptkitty", "agent")


def copy_path():
    return os.path.join(home_dir(), "sk_agent.cmd" if os.name == "nt" else "sk_agent.py")


def put_copy():
    """Write the hook's own copy of this file (and on Windows a .cmd that always ends 0). Returns its path."""
    d = home_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    with open(os.path.abspath(__file__), "rb") as f:
        body = f.read()
    py = sys.executable or ""
    files = []
    if os.name == "nt":
        files.append((os.path.join(d, "sk_agent.py"), body, 0o600))
        # python3 exits 2 when its file is missing; the launcher's own "exit /b 0" makes that 0 (and a crash too)
        files.append((os.path.join(d, "sk_agent.cmd"),
                      ('@"%s" "%%~dp0sk_agent.py" %%*\r\n@exit /b 0\r\n' % (py or "python")).encode(), 0o700))
    else:
        if py and os.path.isabs(py) and not any(c.isspace() for c in py) and body.startswith(b"#!"):
            body = b"#!" + py.encode() + body[body.index(b"\n"):]      # the Python that installed it, by path
        files.append((os.path.join(d, "sk_agent.py"), body, 0o700))
    for dst, data, mode in files:
        write_new(dst, data, mode)
    return copy_path()


def command_line(who):
    p = copy_path()
    if os.name == "nt":                          # bare when it can be: PowerShell reads "x" args as a string, not a call
        return ('"%s" hook %s' if any(c.isspace() for c in p) else "%s hook %s") % (p, who)
    return "%s hook %s" % (shlex.quote(p), who)


def target(who):
    home = os.path.expanduser("~")
    if who == "claude":
        return os.path.join(home, ".claude", "settings.json")
    if who == "codex":
        return os.path.join(os.environ.get("CODEX_HOME") or os.path.join(home, ".codex"), "hooks.json")
    return os.path.join(home, ".cursor", "hooks.json")


def ours_cmd(cmd, who):
    """Is this hook command one this file wrote? Only the exact shapes: [<python>] <path>/sk_agent.py|cmd hook WHO."""
    if not isinstance(cmd, str):
        return False
    try:
        t = shlex.split(cmd, posix=os.name != "nt")
    except ValueError:
        return False
    t = [x.strip('"') for x in t]
    if len(t) == 4:                              # the form before 28 Nov: <python> <checkout>/sk_agent.py hook WHO
        t = t[1:]
    return (len(t) == 3 and t[1:] == ["hook", who]
            and os.path.basename(t[0].replace("\\", "/")) in ("sk_agent.py", "sk_agent.cmd"))


def strip_ours(lst, who):
    """The event's list without our own hook objects, every other object as it was. (list, how many taken out)"""
    out, n = [], 0
    for e in lst if isinstance(lst, list) else []:
        if isinstance(e, dict) and isinstance(e.get("hooks"), list):        # Claude Code / Codex: a group of hooks
            keep = [h for h in e["hooks"] if not (isinstance(h, dict) and ours_cmd(h.get("command"), who))]
            if len(keep) != len(e["hooks"]):
                n += len(e["hooks"]) - len(keep)
                if not keep:
                    continue                     # the group held only ours: it goes with it
                e = dict(e, hooks=keep)          # someone else's hook in that group stays, with the group's matcher
        elif isinstance(e, dict) and ours_cmd(e.get("command"), who):        # Cursor: one object per hook
            n += 1
            continue
        out.append(e)
    return out, n


def wanted(who):
    cmd = command_line(who)
    if who == "claude":
        return {"SessionStart": {"hooks": [{"type": "command", "command": cmd, "timeout": 10}]},
                "PreToolUse": {"matcher": TOOLS, "hooks": [{"type": "command", "command": cmd, "timeout": 10}]}}
    if who == "codex":
        return {"PreToolUse": {"matcher": CODEX_TOOLS, "hooks": [{"type": "command", "command": cmd, "timeout": 10}]}}
    return {"preToolUse": {"command": cmd, "matcher": CURSOR_TOOLS, "timeout": 10},
            "beforeShellExecution": {"command": cmd, "timeout": 10},
            "beforeMCPExecution": {"command": cmd, "timeout": 10}}


def write_new(path, data, mode, like=None, sync=False):
    """Write data to path by a new file beside it and a rename, with this mode (and like's owner when root).  The new
    file goes away again whatever fails.  Windows has no os.fchmod: there the mode is set by name once the file is
    closed (it sets only read-only there).  (The second gate, 28 Nov, VM 121: install stopped on AttributeError
    os.fchmod with exit 1 and no words, and left sk_agent.py.<pid>.tmp behind.)"""
    tmp = "%s.sk-tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            if hasattr(os, "fchmod"):
                os.fchmod(fd, mode)
            if like is not None and hasattr(os, "geteuid") and hasattr(os, "fchown") and os.geteuid() == 0:
                os.fchown(fd, like.st_uid, like.st_gid)
            if sync:
                os.fsync(fd)
        finally:
            os.close(fd)
        if not hasattr(os, "fchmod"):
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def why(e):
    """An error in a few words for the person: the system's own words for a file error, else its kind and text."""
    if isinstance(e, OSError) and e.strerror:
        return e.strerror
    return ("%s: %s" % (e.__class__.__name__, e))[:200]


class NotJson(ValueError):
    """A value in the person's file that JSON cannot hold, though Python's reader takes it: NaN, Infinity, or a number
    too big for a float (1e400 is read as infinity).  Written back it would read Infinity or NaN, which is not JSON,
    and Claude Code then drops the whole settings file (the second gate, 28 Nov)."""


def _no_const(word):
    raise NotJson(word)


def _float(text):
    v = float(text)
    if v != v or v in (float("inf"), float("-inf")):
        raise NotJson(text)
    return v


def read_json(text):
    """The person's file, read only as strict JSON can be written back: NaN, Infinity and 1e400 raise NotJson."""
    return json.loads(text, parse_float=_float, parse_constant=_no_const)


def still_used():
    """Does any agent's file still hold our hook? (Then uninstall keeps the copy.)"""
    for who in AGENTS:
        try:
            with open(target(who), "rb") as f:     # as bytes: see install (the third gate)
                conf = json.loads(f.read().decode("utf-8").lstrip("﻿"))
        except Exception:
            continue
        for lst in (conf.get("hooks") or {}).values() if isinstance(conf, dict) and isinstance(conf.get("hooks"), dict) else ():
            if strip_ours(lst, who)[1]:
                return True
    return False


def install(who, remove=False):
    path = target(who)
    real = os.path.realpath(path)                # a symlinked settings file is written where it points (H2)
    try:
        st = os.stat(real)
        # As bytes, read as UTF-8 (the third gate, 28 Nov, VM 121): open() in text mode reads in the system's code
        # page, cp1252 on Windows, so "José" came back as "JosÃ©", was written so, and a deny rule with that name stopped
        # matching.  The agents read this file as UTF-8, and the backup is the bytes as they were.
        with open(real, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8")
        bom = text.startswith("﻿")          # kept as it was: some Windows editors put one in front
        conf = read_json(text[1:] if bom else text) if text.lstrip("﻿").strip() else {}
    except FileNotFoundError:
        st, raw, text, bom, conf = None, None, None, False, {}
    except UnicodeDecodeError:
        sys.stderr.write("%s is not UTF-8 text, and the agent reads it as UTF-8, so it was left alone. Save it as "
                         "UTF-8, then run this again.\n" % path)
        return 1
    except NotJson as e:
        sys.stderr.write("%s holds %s, which JSON cannot hold as a number: written back it would read Infinity or NaN, "
                         "and the agent would then drop the whole file. So it was left alone. Change that value, then "
                         "run this again.\n" % (path, str(e)[:40]))
        return 1
    except ValueError:
        sys.stderr.write("%s is not valid JSON, so it was left alone. Fix it, then run this again.\n" % path)
        return 1
    except OSError as e:
        sys.stderr.write("%s could not be read (%s), so it was left alone.\n" % (path, e.strerror or e))
        return 1
    if not isinstance(conf, dict) or not isinstance(conf.get("hooks", {}), dict):
        sys.stderr.write("%s does not hold the JSON object this agent reads, so it was left alone.\n" % path)
        return 1
    folder = os.path.dirname(real)
    if st is not None and (not st.st_mode & 0o200 or not os.access(real, os.W_OK) or not os.access(folder, os.W_OK)):
        sys.stderr.write("%s is read-only, so nothing was changed. Make it writable, then run this again.\n" % path)
        return 1
    hooks = conf.get("hooks", {})
    odd = [ev for ev in wanted(who) if ev in hooks and not isinstance(hooks[ev], list)]
    if odd:
        sys.stderr.write("%s has %s in a shape this file does not know, so it was left alone.\n" % (path, odd[0]))
        return 1
    taken = 0
    for event in wanted(who):
        lst, n = strip_ours(hooks.get(event, []), who)
        taken += n
        hooks[event] = lst
    if not remove:
        try:
            put_copy()
        except Exception as e:
            sys.stderr.write("The hook's own copy could not be written in %s (%s), so nothing was changed.\n"
                             % (home_dir(), why(e)))
            return 1
        for event, entry in wanted(who).items():
            hooks[event].append(entry)
        if who == "cursor":
            conf.setdefault("version", 1)
    for event in list(wanted(who)):
        if not hooks.get(event):
            hooks.pop(event, None)
    if hooks:
        conf["hooks"] = hooks
    else:
        conf.pop("hooks", None)
    if remove and not taken:
        sys.stderr.write("The ScriptKitty bookmark hook was not in %s; nothing was changed.\n" % path)
        return 0
    try:
        body = (("﻿" if bom else "") + json.dumps(conf, indent=2, allow_nan=False) + "\n").encode("utf-8")   # never Infinity or NaN (gate 2)
    except ValueError as e:
        sys.stderr.write("%s could not be written back as JSON (%s), so it was left alone.\n" % (path, e))
        return 1
    # The first backup is kept only while the file still carries our hook: then it is the file from before that hook
    # went in.  A file without it (installed, taken out, then edited by the person) is theirs as it is now, so its
    # backup is made again (gate 29 Nov: install, uninstall, edit, install kept the stale pre-first-install backup).
    kept_first = raw is not None and taken > 0 and os.path.lexists(real + ".sk-backup")
    try:
        os.makedirs(folder, exist_ok=True)
        if raw is not None and not kept_first:
            write_new(real + ".sk-backup", raw, 0o600, st, sync=True)    # the bytes as they were; private, whatever they held
        write_new(real, body, (st.st_mode & 0o7777) if st else 0o600, st, sync=True)
    except Exception as e:
        sys.stderr.write("%s could not be written (%s); it is as it was.\n" % (path, why(e)))
        return 1
    if remove and not still_used():
        for name in ("sk_agent.py", "sk_agent.cmd"):
            try:
                os.unlink(os.path.join(home_dir(), name))
            except OSError:
                pass
    sys.stderr.write("%s the ScriptKitty bookmark hook %s %s.%s\n" % (
        "Took" if remove else "Added", "out of" if remove else "to", path,
        "" if text is None else
        (" The file as it was before the first change is still in %s.sk-backup; it was not replaced." % real
         if kept_first else " The file as it was is in %s.sk-backup." % real)))
    if who == "codex" and not remove:
        sys.stderr.write("Codex runs a new hook only after you trust it: start codex, type /hooks, and trust this one.\n")
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "hook" and argv[2] in AGENTS:
        return hook(argv[2])
    if len(argv) == 2 and argv[1] == "mark":
        return mark_now()
    if len(argv) == 3 and argv[1] in ("install", "uninstall") and argv[2] in AGENTS:
        return install(argv[2], remove=argv[1] == "uninstall")
    sys.stderr.write(__doc__)
    return 0 if len(argv) > 1 and argv[1] == "hook" else 2


if __name__ == "__main__":
    try:
        rc = main(sys.argv)
    except Exception as e:
        rc = 0 if len(sys.argv) > 1 and sys.argv[1] in ("hook", "mark") else 1
        if sys.argv[1:] == ["hook", "cursor"]:
            try:
                print(json.dumps({"permission": "allow"}))   # Cursor may block a call whose hook printed nothing
            except Exception:
                pass
        elif rc:
            try:                                         # a crash says why (the second gate: exit 1 and no words)
                sys.stderr.write("The ScriptKitty agent hook stopped on an error it did not expect (%s). The agent's "
                                 "settings file was not changed by this run.\n" % why(e))
            except Exception:
                pass
    sys.exit(rc)
