#!/usr/bin/env python3
"""The first minute: right after install, what ScriptKitty keeps on this machine and what it does not, and what an
AI helper running as this user could reach that would be gone for good. Read-only, as the user, no root, no model;
it opens no file it finds (only names), and it never reads a key's value.

    python3 ui/firstminute.py            # plain words
    python3 ui/firstminute.py --json     # what the window shows

The engine's `status` says which disks are watched and which places are left out; the rest is looked up here.
"""
import glob, json, os, pwd, shutil, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

AGENTS_FILE = os.path.join(HERE, "agents.json")
KEYS = [  # (where, what it opens) : names only, never contents
    ("~/.aws/credentials", "an AWS account"), ("~/.aws/config", "an AWS account"),
    ("~/.config/gcloud/credentials.db", "a Google Cloud account"), ("~/.azure/msal_token_cache.json", "an Azure account"),
    ("~/.kube/config", "Kubernetes clusters"), ("~/.docker/config.json", "a container registry"),
    ("~/.config/gh/hosts.yml", "GitHub"), ("~/.git-credentials", "git hosting"), ("~/.netrc", "web logins"),
    ("~/.npmrc", "the npm registry"), ("~/.pypirc", "the Python package index"),
    ("~/.config/doctl/config.yaml", "a DigitalOcean account"), ("~/.config/hcloud/cli.toml", "a Hetzner Cloud account"),
]
# database servers that are not covered yet, by their usual socket file or port
OTHER_DBS = [("MySQL or MariaDB", ["/run/mysqld/mysqld.sock", "/var/run/mysqld/mysqld.sock"], 3306),
             ("Redis", ["/run/redis/redis-server.sock", "/var/run/redis/redis.sock"], 6379),
             ("MongoDB", ["/tmp/mongodb-27017.sock"], 27017)]
SCAN_DEPTH = 2           # project folders with a git remote: home and one level under it
SCAN_LIMIT = 4000        # folders looked at, at most, so the scan stays well under a minute


def _home():
    return os.path.expanduser("~")


def _x(p):
    return os.path.expanduser(p)


def _short(p):
    h = _home()
    return "~" + p[len(h):] if p == h or p.startswith(h + "/") else p


def _listening(port):
    """True when something on this machine listens on that TCP port (read from /proc, nothing is opened)."""
    want = ":%04X" % port
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name) as f:
                next(f)
                for line in f:
                    parts = line.split()
                    if len(parts) > 3 and parts[1].endswith(want) and parts[3] == "0A":
                        return True
        except OSError:
            pass
    return False


def _my_processes():
    uid, out = os.getuid(), set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.stat("/proc/" + pid).st_uid != uid:
                continue
            with open("/proc/%s/comm" % pid) as f:
                out.add(f.read().strip())
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                argv = f.read().split(b"\0")
            for a in argv[:2]:
                if a:
                    out.add(os.path.basename(a.decode("utf-8", "replace")))
        except OSError:
            pass
    return out


def find_agents():
    try:
        with open(AGENTS_FILE) as f:
            known = json.load(f)["agents"]
    except (OSError, ValueError, KeyError):
        return []
    procs = _my_processes()
    found = []
    for a in known:
        how, running = [], False
        for d in a.get("dirs", []):
            if os.path.isdir(_x(d)):
                how.append("its folder " + d)
        for f in a.get("files", []):
            if os.path.isfile(_x(f)):
                how.append("its settings file " + f)
        for g in a.get("globs", []):
            if glob.glob(_x(g)):
                how.append("its editor extension")
                break
        for c in a.get("commands", []):
            if shutil.which(c):
                how.append("the command " + c)
                break
        if any(p in procs for p in a.get("procs", [])):
            running = True
        if how or running:
            found.append({"name": a["name"], "found": how, "running": running})
    return found


def _watched_disk(path, disks):
    """The watched disk a path lies on (longest mount prefix), or None."""
    best = None
    for d in disks:
        m = d.get("mnt") or ""
        if path == m or path.startswith(m.rstrip("/") + "/"):
            if best is None or len(m) > len(best.get("mnt") or ""):
                best = d
    return best


def _left_out(path, not_kept):
    for nk in not_kept:
        p = nk.get("path") or ""
        if p and (path == p or path.startswith(p.rstrip("/") + "/")):
            return nk
    return None


def _places():
    """Places an agent running as this user can change: home, the scratch folders, and writable disks
    mounted under /mnt, /media and /run/media."""
    user = pwd.getpwuid(os.getuid()).pw_name
    cand = [_home(), "/tmp", "/var/tmp", "/dev/shm", "/srv", "/opt"]
    for base in ("/mnt", "/media", "/media/" + user, "/run/media/" + user):
        try:
            cand += [os.path.join(base, n) for n in sorted(os.listdir(base))]
        except OSError:
            pass
    seen, out = set(), []
    for p in cand:
        if p in seen or not os.path.isdir(p) or not os.access(p, os.W_OK | os.X_OK):
            continue
        seen.add(p)
        out.append(p)
    return out


def _projects_with_remotes():
    n, looked, stack = 0, 0, [(_home(), 0)]
    while stack and looked < SCAN_LIMIT:
        d, depth = stack.pop()
        looked += 1
        try:
            with os.scandir(d) as it:
                for e in it:
                    if not e.is_dir(follow_symlinks=False) or e.name in ("node_modules", ".cache", ".local"):
                        continue
                    if e.name == ".git":
                        try:
                            with open(os.path.join(e.path, "config"), errors="replace") as f:
                                if '[remote "' in f.read():
                                    n += 1
                        except OSError:
                            pass
                    elif not e.name.startswith(".") and depth < SCAN_DEPTH:
                        stack.append((e.path, depth + 1))
        except OSError:
            pass
    return n


def _ssh_hosts():
    hosts = set()
    try:
        with open(_x("~/.ssh/config"), errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) > 1 and parts[0].lower() == "host":
                    hosts.update(h for h in parts[1:] if "*" not in h and "?" not in h)
    except OSError:
        pass
    keys = [os.path.basename(p) for p in glob.glob(_x("~/.ssh/id_*")) if not p.endswith(".pub")]
    return sorted(hosts), keys


def scan(status=None, reach=True):
    """One report. `status` is the engine's `status` answer (None when the service could not be reached)."""
    t0 = time.time()
    st = status if isinstance(status, dict) else {}
    disks = [d for d in (st.get("filesystems") or []) if isinstance(d, dict)]
    not_kept = [x for x in (st.get("not_kept") or []) if isinstance(x, dict)]
    out = {"ok": True, "t": t0, "reach": bool(reach and status is not None), "watching": bool(st.get("watching")),
           "keep_hours": st.get("keep_hours"), "watched": [], "not_watched": [], "agents": find_agents(),
           "places": [], "keys": [], "gone": []}

    for d in disks:
        out["watched"].append({"path": d.get("mnt"), "type": d.get("type")})
    for nk in not_kept:
        out["not_watched"].append({"path": _short(nk.get("path") or "?"), "why": nk.get("why") or ""})

    gone = out["gone"]
    if not out["reach"]:
        gone.append("ScriptKitty's service could not be reached, so nothing on this machine is being kept right now.")
    elif not out["watching"]:
        gone.append("ScriptKitty is not keeping old versions yet, so changes made now may not be kept.")

    bare = {}
    for p in _places():
        disk = _watched_disk(p, disks) if out["reach"] else None
        lo = _left_out(p, not_kept)
        if disk and not lo:
            out["places"].append({"path": _short(p), "kept": True, "why": "on a disk ScriptKitty keeps"})
        else:
            why = (lo or {}).get("why") or ("not on a disk ScriptKitty keeps" if out["reach"] else "the service is not running")
            out["places"].append({"path": _short(p), "kept": False, "why": why})
            if out["reach"]:                     # when the service is down, the first line already says it all
                bare.setdefault(why, []).append(_short(p))

    for why, ps in bare.items():                 # one line per reason: "in /tmp, /var/tmp and /dev/shm (...)"
        gone.append("Anything an agent deletes or changes in %s (%s)."
                    % (", ".join(ps[:-1]) + " and " + ps[-1] if len(ps) > 1 else ps[0], why))
    for path, what in KEYS:
        if os.path.exists(_x(path)):
            out["keys"].append({"name": path, "opens": what})
    if out["keys"]:
        opens = sorted(set(k["opens"] for k in out["keys"]))
        gone.append("What an agent does to %s with the keys in %s. ScriptKitty sees a web or cloud call only when "
                    "the agent goes through its cloud engine with a stand-in key (sk cloud)."
                    % (", ".join(opens[:-1]) + " and " + opens[-1] if len(opens) > 1 else opens[0],
                       ", ".join(k["name"] for k in out["keys"][:4]) + (" and more" if len(out["keys"]) > 4 else "")))
    hosts, idkeys = _ssh_hosts()
    if hosts or idkeys:
        out["ssh"] = {"hosts": len(hosts), "keys": idkeys}
        gone.append("Changes an agent makes on other machines over ssh (%s). Only this machine is kept."
                    % ("%d named in ~/.ssh/config" % len(hosts) if hosts else "keys in ~/.ssh"))
    remotes = _projects_with_remotes()
    if remotes:
        out["git_remotes"] = remotes
        gone.append("A git push from %s. What leaves this machine is out of reach."
                    % ("one project with a remote" if remotes == 1 else "%d projects with a remote" % remotes))
    for name, socks, port in OTHER_DBS:
        if any(os.path.exists(s) for s in socks) or _listening(port):
            gone.append("Changes to the %s database on this machine: only PostgreSQL has a trash can so far." % name)
    if os.access("/var/run/docker.sock", os.W_OK):
        out["docker"] = True
    gone.append("Anything already sent out: a mail, a message, a payment, an upload.")
    out["seconds"] = round(time.time() - t0, 2)
    return out


def text(r):
    lines = []
    if r["agents"]:
        lines.append("AI helpers on this machine: " + ", ".join(a["name"] + (" (running)" if a["running"] else "") for a in r["agents"]) + ".")
    else:
        lines.append("No AI helper I know of was found for this user.")
    if r["watched"]:
        lines.append("Kept: " + ", ".join("%s (%s)" % (d["path"], d["type"]) for d in r["watched"]) + ".")
    for p in r["places"]:
        lines.append("  %s %s: %s" % ("kept    " if p["kept"] else "NOT kept", p["path"], p["why"]))
    if r["not_watched"]:
        lines.append("Left out:")
        lines += ["  %s: %s" % (x["path"], x["why"]) for x in r["not_watched"]]
    lines.append("Gone for good if an agent got it wrong:")
    lines += ["  - " + g for g in r["gone"]]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    import engine
    st = engine.ask({"cmd": "status"}, 20)
    r = scan(st)
    print(json.dumps(r, indent=1) if "--json" in argv else text(r))


if __name__ == "__main__":
    main()
