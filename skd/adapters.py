"""ScriptKitty adapters: make Docker and systemd KNOW about a thing again after its files are back.

The file layer brings back files and folders.  This module records what existed (Docker containers and
volumes, systemd units kept in /etc/systemd/system), notices when it goes away, writes one diary entry
for it through emit(), and, on undo(), re-registers the thing once its files are on disk again.
It also wraps pgtrash.py (PostgreSQL) for the daemon.

It runs inside a process that must answer the kernel within milliseconds, so: every import is at the
top, no shell, every child process has a timeout (docker events is the one long-lived child), and every
thread loop catches everything.
"""
import ctypes
import http.client
import json
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PGTRASH = os.path.join(HERE, "pgtrash.py")
PG_META = "/var/lib/scriptkitty/pg/main/meta.json"
STORE = "/var/lib/scriptkitty/adapters/docker"
DOCKER_SOCK = "/var/run/docker.sock"
SD_DIR = "/etc/systemd/system"
SD_EVERY = 3.0     # the regular look at systemd; a service starting or stopping brings a look within SD_SETTLE
SD_SETTLE = 0.03   # after the kernel reports a start or stop, give systemd this long to write its state down
CG_ROOT = "/sys/fs/cgroup"
STOP_WINDOW = 5.0  # a die/kill/stop this close before a destroy means "removed while running" (docker rm -f)
ASK_WINDOW = 900.0  # a program that ends this long after somebody asked it to stop was stopped, however slow it was
END_SIGNALS = ("15", "9", "2", "3", "SIGTERM", "SIGKILL", "SIGINT", "SIGQUIT", "")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

_emit = None
_log = None
_started = False
_start_lock = threading.Lock()
_docker = None  # path of the docker program, or None

_events_proc = None           # the one long-lived child (docker events)
_store_lock = threading.Lock()  # one writer at a time on the cache folder
_dk_lock = threading.Lock()   # guards _containers / _cid / _volumes
_containers = {}              # name -> {"inspect", "running", "stop_t", "run_before_stop"}
_cid = {}                     # full container id -> name
_volumes = {}                 # name -> inspect dict

_sd_lock = threading.Lock()   # held by the sampler while it samples+compares, and by undo for its whole run
_sd_last = {}                 # unit -> last sample
_sd_out_lock = threading.Lock()  # see _sd_look; never taken by undo
_sd_kick = threading.Event()  # set when the kernel reports that some service's process group appeared or went
_sd_gone = {}                 # service -> when the kernel said its process group was removed (newest only)
_sd_on = False                # the first look at systemd is done
_sd_events = False            # the kernel is telling us about starts and stops (otherwise only the regular look)
_sd_reloaded = False          # this undo run already asked systemd to read its unit files again
_sd_done = set()              # units this undo run has already dealt with (several lines can name one unit)
_journalctl = None
try:
    _libc = ctypes.CDLL(None, use_errno=True)
except Exception:
    _libc = None


def _L(msg):
    try:
        if _log is not None:
            _log("adapters: " + str(msg))
    except Exception:
        pass


def _E(entry):
    try:
        return _emit(entry)
    except Exception as e:
        _L("emit failed: %s: %s" % (type(e).__name__, e))
        return 0


def _run(argv, timeout=20, input=None):
    """subprocess.run with a list argv and a timeout. Returns (returncode, stdout, stderr); rc -1 = could not run."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd="/", input=input)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timed out after %ss" % timeout
    except OSError as e:
        return -1, "", "%s: %s" % (type(e).__name__, e)


def _short(s, n=300):
    s = (s or "").strip().replace("\n", " ")
    return s if len(s) <= n else s[:n] + "..."


# ============================================================================ docker: cache on disk

def _safe(name):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:200]


def _store_dir(kind):
    d = os.path.join(STORE, kind)
    os.makedirs(d, exist_ok=True)
    for p in (os.path.dirname(STORE), STORE, d):
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return d


def _store_write(kind, name, obj):
    try:
        with _store_lock:
            d = _store_dir(kind)
            path = os.path.join(d, _safe(name) + ".json")
            tmp = path + ".new"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(obj, f)
            os.replace(tmp, path)
    except Exception as e:
        _L("could not save %s %s: %s" % (kind, name, e))


def _store_delete(kind, name):
    try:
        with _store_lock:
            os.unlink(os.path.join(STORE, kind, _safe(name) + ".json"))
    except OSError:
        pass


# ============================================================================ docker: inspect + cache

def _inspect_many(kind, refs):
    """docker inspect / docker volume inspect for several refs. Returns a list of dicts (possibly empty)."""
    if not refs:
        return []
    argv = [_docker] + (["volume", "inspect"] if kind == "volume" else ["inspect", "--type", "container"]) + list(refs)
    rc, out, err = _run(argv, timeout=20)
    try:
        data = json.loads(out) if out.strip() else []
    except ValueError:
        data = []
    return data if isinstance(data, list) else []


def _upper_of(insp):
    return (((insp or {}).get("GraphDriver") or {}).get("Data") or {}).get("UpperDir")


def _put_container(insp):
    name = (insp.get("Name") or "").lstrip("/")
    if not name:
        return None
    st = insp.get("State") or {}
    running = bool(st.get("Running"))
    with _dk_lock:
        ent = _containers.get(name)
        if ent is None:
            ent = {"stop_t": None, "run_before_stop": running}
            _containers[name] = ent
        old = ent.get("inspect")
        if (old and insp.get("Id") and old.get("Id") == insp.get("Id")
                and _upper_of(old) and not _upper_of(insp)):
            # Docker answers an inspect of a container it is removing without the folder of the container's
            # own files.  That folder does not change in a container's life: keep the one already known.
            insp = dict(insp)
            insp["GraphDriver"] = old.get("GraphDriver")
            _L("container %s: kept the known folder of its own files (Docker's answer came without one)" % name)
        ent["inspect"] = insp
        ent["running"] = running
        if insp.get("Id"):
            _cid[insp["Id"]] = name
    _store_write("container", name, insp)
    return name


def _refresh_container(ref):
    data = _inspect_many("container", [ref])
    if data:
        return _put_container(data[0])
    return None


def _refresh_volume(name):
    data = _inspect_many("volume", [name])
    if data:
        with _dk_lock:
            _volumes[name] = data[0]
        _store_write("volume", name, data[0])


def _prune_store(kind, live):
    """Drop cache files of things docker no longer has (removed while we were not watching)."""
    try:
        keep = set(_safe(n) + ".json" for n in live)
        d = os.path.join(STORE, kind)
        for f in os.listdir(d):
            if f.endswith(".json") and f not in keep:
                _store_delete(kind, f[:-5])
    except OSError:
        pass


def _docker_snapshot():
    """List everything docker has now and cache it. Safe to call again after the event stream restarted."""
    rc, out, err = _run([_docker, "ps", "-a", "--no-trunc", "--format", "{{.ID}}"])
    if rc != 0:
        return False
    ids = [x for x in out.split() if x]
    live_c = set()
    for i in range(0, len(ids), 50):
        for insp in _inspect_many("container", ids[i:i + 50]):
            n = _put_container(insp)
            if n:
                live_c.add(n)
    if live_c or not ids:
        _prune_store("container", live_c)
    rc, out, err = _run([_docker, "volume", "ls", "-q"])
    if rc == 0:
        names = [x for x in out.split() if x]
        _prune_store("volume", set(names))
        for i in range(0, len(names), 50):
            for insp in _inspect_many("volume", names[i:i + 50]):
                n = insp.get("Name")
                if n:
                    with _dk_lock:
                        _volumes[n] = insp
                    _store_write("volume", n, insp)
    return True


# ============================================================================ docker: events

def _handle_container_event(act, cid, attrs, t):
    name = attrs.get("name") or ""
    with _dk_lock:
        if not name:
            name = _cid.get(cid, "")
    if not name:
        return
    if act == "rename":
        old = (attrs.get("oldName") or "").lstrip("/")
        with _dk_lock:
            if old and old in _containers and name not in _containers:
                _containers[name] = _containers.pop(old)
        if old:
            _store_delete("container", old)
        _refresh_container(cid or name)
        return
    if act in ("kill", "stop", "oom"):
        with _dk_lock:
            ent = _containers.get(name)
            if ent is not None and (ent["stop_t"] is None or t - ent["stop_t"] > STOP_WINDOW):
                ent["stop_t"] = t
                ent["run_before_stop"] = ent["running"]  # the state from BEFORE this kill, saved ahead of the refresh
            if ent is not None and (act != "kill" or str(attrs.get("signal", "")) in END_SIGNALS):
                ent["asked_t"] = t             # somebody asked it to end (a reload signal does not count)
        _refresh_container(cid or name)
        return
    if act == "die":
        with _dk_lock:
            ent = _containers.get(name)
            asked = ent.get("asked_t") if ent is not None else None
            if asked is not None and 0 <= t - asked <= ASK_WINDOW:
                # Stopped by somebody, however long its program took to go (docker stop waits 10 s by default, a
                # database can need longer): a removal right after this is still "removed while running".
                if ent["stop_t"] is None or t - ent["stop_t"] > STOP_WINDOW:
                    ent["stop_t"] = t
            elif ent is not None and (ent["stop_t"] is None or t - ent["stop_t"] > STOP_WINDOW):
                # Nobody stopped it: its program ended on its own.  It is not "running" for whatever comes next, and
                # an undo must never run a finished program a second time (it would repeat whatever that program did).
                ent["stop_t"] = t
                ent["run_before_stop"] = False
                ent["running"] = False
                ent["ended"] = True
        _refresh_container(cid or name)
        return
    if act == "start" or act == "restart":
        with _dk_lock:
            ent = _containers.get(name)
            if ent is not None:
                ent["stop_t"] = None
                ent["asked_t"] = None
                ent["ended"] = False
        _refresh_container(cid or name)
        return
    if act in ("create", "update", "pause", "unpause", "mount"):
        _refresh_container(cid or name)
        return
    if act == "destroy":
        with _dk_lock:
            ent = _containers.pop(name, None)
            if ent is None and cid in _cid:
                ent = _containers.pop(_cid[cid], None)
            _cid.pop(cid, None)
        _container_destroyed(name, ent, t)


def _container_destroyed(name, ent, t):
    _store_delete("container", name)  # the diary entry now carries the details; the cache holds only what exists
    if ent is None:
        _E({"op": "adapter", "kind": "docker.container", "key": name, "t": t, "path": "container " + name,
            "what": "removed container %s (it was not seen before, so nothing is saved to bring it back)" % name,
            "destructive": False, "before": None, "after": None})
        return
    insp = ent["inspect"]
    hc = insp.get("HostConfig") or {}
    if ent["stop_t"] is not None and 0 <= t - ent["stop_t"] <= STOP_WINDOW:
        was_running = bool(ent["run_before_stop"])
    else:
        was_running = bool(ent["running"])
    upper = _upper_of(insp)
    before = {"inspect": insp, "was_running": was_running, "upper_dir": upper, "ended": bool(ent.get("ended"))}
    if hc.get("AutoRemove"):
        # docker run --rm: removal after exit is the design, not damage. Logged, not alarming.
        _E({"op": "adapter", "kind": "docker.container", "key": name, "t": t, "path": "container " + name,
            "what": "container %s was removed automatically when it stopped (docker run --rm)" % name,
            "destructive": False, "before": before, "after": None})
        return
    _E({"op": "adapter", "kind": "docker.container", "key": name, "t": t, "path": "container " + name,
        "what": "removed container %s%s" % (name, " while it was running" if was_running else ""),
        "destructive": True, "before": before, "after": None})


def _handle_volume_event(act, vname, t):
    if not vname:
        return
    if act == "create" or act == "update":
        _refresh_volume(vname)
    elif act == "mount":
        with _dk_lock:
            known = vname in _volumes
        if not known:
            _refresh_volume(vname)
    elif act == "destroy":
        with _dk_lock:
            insp = _volumes.pop(vname, None)
        _store_delete("volume", vname)
        _E({"op": "adapter", "kind": "docker.volume", "key": vname, "t": t, "path": "volume " + vname,
            "what": "removed volume %s%s" % (vname, "" if insp else " (no saved details, so only its folder can come back)"),
            "destructive": True, "before": {"inspect": insp} if insp else None, "after": None})


def _docker_events_loop():
    global _events_proc
    last_nano = 0
    seen = {}
    while True:
        started = time.time()
        proc = None
        try:
            ok = _docker_snapshot()
            if ok:
                argv = [_docker, "events", "--format", "{{json .}}", "--filter", "type=container", "--filter", "type=volume"]
                # from the last event seen, or (the first time) from just before the look above, so nothing that
                # happens between that look and docker starting to tell us is missed
                argv += ["--since", "%.3f" % ((last_nano / 1e9 - 1.0) if last_nano else started)]
                proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd="/")
                _events_proc = proc
            _dk_ready.set()
            if ok:
                for line in proc.stdout:
                    try:
                        ev = json.loads(line)
                        nano = int(ev.get("timeNano") or 0)
                        typ = ev.get("Type") or ev.get("type") or ""
                        act = str(ev.get("Action") or ev.get("status") or "").split(":")[0].strip()
                        actor = ev.get("Actor") or {}
                        key = (nano, typ, act, actor.get("ID"))
                        if key in seen:
                            continue
                        seen[key] = nano
                        if len(seen) > 2000:
                            cut = nano - 30 * 10 ** 9
                            for k in [k for k, v in seen.items() if v < cut]:
                                del seen[k]
                        last_nano = max(last_nano, nano)
                        t = nano / 1e9 if nano else time.time()
                        if typ == "container":
                            _handle_container_event(act, actor.get("ID") or "", actor.get("Attributes") or {}, t)
                        elif typ == "volume":
                            _handle_volume_event(act, actor.get("ID") or "", t)
                    except Exception as e:
                        _L("docker event skipped: %s: %s" % (type(e).__name__, e))
        except Exception as e:
            _L("docker events loop: %s: %s" % (type(e).__name__, e))
        finally:
            _dk_ready.set()
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
        if time.time() - started > 10:
            _L("docker events stream ended; restarting in 2 s")
        time.sleep(2)


# ============================================================================ docker: Engine API

class _UnixConn(http.client.HTTPConnection):
    def __init__(self, path, timeout=20):
        http.client.HTTPConnection.__init__(self, "localhost", timeout=timeout)
        self._upath = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._upath)
        self.sock = s


def _api(method, path, body=None, timeout=20):
    """One Docker Engine API call. Returns (status, parsed JSON or text)."""
    c = _UnixConn(DOCKER_SOCK, timeout)
    try:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        raw = r.read().decode("utf-8", "replace")
        try:
            return r.status, (json.loads(raw) if raw.strip() else None)
        except ValueError:
            return r.status, raw
    finally:
        c.close()


def _api_msg(res):
    if isinstance(res, dict):
        return _short(res.get("message") or json.dumps(res))
    return _short(str(res))


def _build_create_body(insp, image):
    body = dict(insp.get("Config") or {})
    body["Image"] = image
    hc = dict(insp.get("HostConfig") or {})
    # reattach named / anonymous volumes the container used (docker would otherwise make fresh anonymous ones)
    have = set()
    for b in hc.get("Binds") or []:
        parts = b.split(":")
        if len(parts) >= 2:
            have.add(parts[1])
    for m in hc.get("Mounts") or []:
        if m.get("Target"):
            have.add(m["Target"])
    binds = list(hc.get("Binds") or [])
    for m in insp.get("Mounts") or []:
        if m.get("Type") == "volume" and m.get("Name") and m.get("Destination") and m["Destination"] not in have:
            binds.append("%s:%s%s" % (m["Name"], m["Destination"], "" if m.get("RW", True) else ":ro"))
            have.add(m["Destination"])
    if binds:
        hc["Binds"] = binds
    body["HostConfig"] = hc
    nets = (insp.get("NetworkSettings") or {}).get("Networks") or {}
    mode = hc.get("NetworkMode") or "default"
    primary = "bridge" if mode == "default" else mode
    if primary in nets:
        body["NetworkingConfig"] = {"EndpointsConfig": {primary: _endpoint(nets[primary])}}
    return body, primary, nets


def _endpoint(n):
    return {k: n[k] for k in ("IPAMConfig", "Links", "Aliases", "DriverOpts") if n.get(k)}


def _undo_container(entry, rep):
    name = entry.get("key") or ""
    b = entry.get("before") or {}
    insp = b.get("inspect")
    if not insp:
        rep["not_restored"].append({"path": "container " + name, "why": "no details of this container were saved, so it cannot be made again"})
        return
    if not NAME_OK.match(name):
        rep["not_restored"].append({"path": "container " + name, "why": "the container name has characters I will not pass to docker"})
        return
    made = _iso_to_epoch(insp.get("Created") or "")
    if _undo_moment is not None and made is not None and made > _undo_moment:
        # It was made after the moment we are going back to: at that moment there was no such container.
        if entry.get("destructive"):
            rep["steps"].append("container %s was made after that moment, so it stays removed" % name)
        return
    st, res = _api("GET", "/containers/%s/json" % name)
    if st == 200:
        rep["steps"].append("container %s already exists, so I left it alone" % name)
        return
    if st != 404:
        rep["not_restored"].append({"path": "container " + name, "why": "docker did not answer properly (%s %s)" % (st, _api_msg(res))})
        return
    image = (insp.get("Config") or {}).get("Image") or insp.get("Image")
    body, primary, nets = _build_create_body(insp, image)
    st, res = _api("POST", "/containers/create?name=" + name, body)
    if st == 404 and "mage" in _api_msg(res) and insp.get("Image") and insp.get("Image") != image:
        body["Image"] = insp["Image"]  # the tag may be gone while the image id is still there
        st, res = _api("POST", "/containers/create?name=" + name, body)
    if st != 201 or not isinstance(res, dict) or not res.get("Id"):
        why = _api_msg(res)
        if st == 404 and "mage" in why:
            _L("container %s could not be made again; Docker said: %s" % (name, _short(why, 400)))
            lost = "image " + str(image)
            if not any(x.get("path") == lost for x in rep["not_restored"]):
                rep["not_restored"].append({"path": lost, "why": "it was removed and is not back: ScriptKitty does not "
                                            "keep images. Build it again or pull it again"})
            why = "it cannot be made again until its image %s is on this machine again" % image
        rep["not_restored"].append({"path": "container " + name, "why": why})
        return
    new_id = res["Id"]
    rep["steps"].append("made container %s again (it has a new id, %s, the old one was %s)" % (name, new_id[:12], (insp.get("Id") or "?")[:12]))
    rep["containers"] = rep.get("containers", 0) + 1
    for net, n in nets.items():
        if net == primary:
            continue
        st, res = _api("POST", "/networks/%s/connect" % net, {"Container": new_id, "EndpointConfig": _endpoint(n)})
        if st == 200:
            rep["steps"].append("connected %s to network %s" % (name, net))
        else:
            rep["not_restored"].append({"path": "container %s network %s" % (name, net), "why": _api_msg(res)})
    old_upper = b.get("upper_dir")
    if old_upper:
        new_upper = None
        st, res = _api("GET", "/containers/%s/json" % new_id)
        if st == 200 and isinstance(res, dict):
            new_upper = ((res.get("GraphDriver") or {}).get("Data") or {}).get("UpperDir")
        if not os.path.isdir(old_upper):
            rep["not_restored"].append({"path": "container %s files" % name,
                                        "why": "the folder with the container's own files (%s) is not on disk, so it starts clean" % old_upper})
        elif not new_upper or not os.path.isdir(new_upper):
            rep["not_restored"].append({"path": "container %s files" % name, "why": "I could not find the new container's file folder to copy into"})
        elif os.path.realpath(old_upper) == os.path.realpath(new_upper):
            rep["steps"].append("the container's own files were already in place")
        else:
            rc, out, err = _run(["cp", "-a", "--reflink=auto", old_upper + "/.", new_upper + "/"], timeout=900)
            if rc == 0:
                rep["steps"].append("copied the container's own files (its writable layer) from the old folder into the new one")
            else:
                rep["not_restored"].append({"path": "container %s files" % name, "why": "copying the old files failed: " + _short(err)})
    else:
        rep["not_restored"].append({"path": "container %s files" % name,
                                    "why": "where the container kept its own files was not known when it was removed, "
                                           "so files it had written inside itself are not back (it starts as its image has it)"})
    if b.get("was_running"):
        st, res = _api("POST", "/containers/%s/start" % new_id, timeout=60)
        if st in (204, 304):
            rep["steps"].append("started container %s (it was running before)" % name)
        else:
            rep["not_restored"].append({"path": "container %s running" % name, "why": "it was made but would not start: " + _api_msg(res)})
    elif b.get("ended"):
        rep["steps"].append("did not start container %s: its program had finished on its own (start it with: docker start %s)" % (name, name))
    # keep the cache in step with the new container
    _refresh_container(new_id)


def _undo_volume(entry, rep):
    name = entry.get("key") or ""
    b = entry.get("before") or {}
    insp = b.get("inspect")
    rc, out, err = _run([_docker, "volume", "inspect", name])
    if rc == 0:
        rep["steps"].append("volume %s is already known to docker" % name)
        return
    if not insp:
        rep["not_restored"].append({"path": "volume " + name, "why": "no details of this volume were saved, so docker cannot be told about it again (its folder is back on disk)"})
        return
    made = _iso_to_epoch(insp.get("CreatedAt") or "")
    if _undo_moment is not None and made is not None and made > _undo_moment + 1:
        return                                 # made after the moment we are going back to (docker writes whole seconds)
    argv = [_docker, "volume", "create", "--driver", insp.get("Driver") or "local"]
    for k, v in (insp.get("Labels") or {}).items():
        argv += ["--label", "%s=%s" % (k, v)]
    for k, v in (insp.get("Options") or {}).items():
        argv += ["--opt", "%s=%s" % (k, v)]
    argv.append(name)
    rc, out, err = _run(argv)
    if rc == 0:
        rep["steps"].append("told docker about volume %s again (same driver, labels and options; its data folder was already back)" % name)
        _refresh_volume(name)
    else:
        rep["not_restored"].append({"path": "volume " + name, "why": _short(err or out)})


# ============================================================================ systemd

def _sd_unit_files():
    names = []
    try:
        with os.scandir(SD_DIR) as it:
            for e in it:
                n = e.name
                if n.endswith((".service", ".timer", ".socket")) and "@." not in n:
                    try:
                        if e.is_file(follow_symlinks=False):
                            names.append(n)
                    except OSError:
                        pass
    except OSError:
        pass
    return sorted(names)


def _sd_sample(units):
    """One systemctl call for the given units. Returns {unit: {"unit","active","file_state","triggered","load","result","t"}}."""
    out = {}
    if not units:
        return out
    rc, text, err = _run(["systemctl", "show", "-p", "Id,ActiveState,UnitFileState,TriggeredBy,LoadState,Result"] + list(units), timeout=20)
    if rc != 0:
        return out
    now = time.time()
    blocks = []
    for blk in re.split(r"\n\s*\n", text.strip("\n")):
        kv = {}
        for line in blk.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k] = v
        if kv:
            blocks.append(kv)
    for i, kv in enumerate(blocks):
        unit = kv.get("Id") or (units[i] if i < len(units) else None)
        if len(blocks) == len(units):
            unit = units[i]
        if unit:
            out[unit] = {"unit": unit, "active": kv.get("ActiveState", ""), "file_state": kv.get("UnitFileState", ""),
                         "triggered": bool(kv.get("TriggeredBy", "").strip()), "load": kv.get("LoadState", ""),
                         "result": kv.get("Result", ""), "t": now}
    return out


def _sd_listed():
    """-> {unit: running state} for every service, socket and timer systemd has loaded, wherever its unit file lives.
    One cheap call (about 5 ms for 150 units). None = systemd did not answer."""
    rc, text, err = _run(["systemctl", "list-units", "--all", "--plain", "--no-legend", "--no-pager",
                          "--type=service,socket,timer"], timeout=20)
    if rc != 0:
        return None
    out = {}
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 3 and p[0].endswith((".service", ".socket", ".timer")):
            out[p[0]] = p[2]
    return out


def _sd_stop_asked(unit, since):
    """Did somebody ASK systemd to stop this unit after `since`?  -> (True, when) / (False, None) / (None, None) = cannot tell.
    systemd writes a "stop job" line in its own log when it is asked (systemctl stop, disable --now, a dependency);
    a program that simply ends, or is killed, leaves none.  This reads systemd's record, never anybody's command."""
    if not _journalctl:
        return None, None
    for attempt in (0, 1):
        rc, text, err = _run([_journalctl, "-o", "json", "--no-pager", "--since", "@%d" % int(since - 1),
                              "UNIT=" + unit, "JOB_TYPE=stop"], timeout=10)
        if rc not in (0, 1):
            return None, None
        for line in text.splitlines():
            try:
                ts = int(json.loads(line).get("__REALTIME_TIMESTAMP")) / 1e6
            except Exception:
                continue
            if ts >= since - 0.05:
                return True, ts
        if attempt == 0:
            _run([_journalctl, "--sync"], timeout=10)   # make sure the log is written up to now, then look once more
    return False, None


_OWN_COPIER = "scriptkitty-pg.service"
_OWN_TOUCH = "/run/scriptkitty-pg.own"


def _own_touched(now, within=45.0):
    """True when the database housekeeping itself has just stopped or started its copier (pgtrash._own_touch)."""
    try:
        return now - os.stat(_OWN_TOUCH).st_mtime < within
    except OSError:
        return False


def _sd_pass():
    """One look at systemd.  Called with _sd_lock held.  Returns the diary lines to write; the caller writes them
    AFTER letting go of the lock (writing waits for the main thread, and the main thread may be waiting for this lock)."""
    out = []
    names = _sd_unit_files()
    listed = _sd_listed()
    cur = _sd_sample(names)                 # the unit files kept in /etc/systemd/system: running AND enabled state
    now = time.time()
    for u in names:
        if u in cur:
            cur[u]["file"] = True
    for u, act in (listed or {}).items():
        if u not in cur:
            cur[u] = {"unit": u, "active": act, "t": now}
    for u in sorted(_sd_last):
        old = _sd_last[u]
        new = cur.get(u)
        if old.get("file") and u not in names:
            # its unit file in /etc/systemd/system is gone.  The file layer brings the file back; this line carries
            # what the unit was doing, so undo can make it do that again.
            _sd_last.pop(u, None)
            out.append({"op": "adapter", "kind": "systemd.unit", "key": u, "t": now, "path": "unit " + u,
                        "what": "the unit file for %s was deleted" % u, "destructive": True, "before": old,
                        "after": {"unit": u, "active": (new or {}).get("active", "inactive"), "file_state": "not-found",
                                  "file_present": False, "t": now}})
            continue
        if new is None and (listed is None or old.get("file")):
            continue                        # systemd did not answer this time: nothing learned, nothing forgotten
        act = new["active"] if new else "inactive"   # not loaded any more = not running
        if old.get("active") == "active" and act in ("deactivating", "reloading", "activating"):
            # on its way somewhere: remember that it WAS running (and since when) until it lands
            cur[u] = dict(new, active="active", t=old["t"])
        stopped = old.get("active") == "active" and act in ("inactive", "failed")
        disabled = old.get("file_state") == "enabled" and new is not None and new.get("file_state") in ("disabled", "not-found")
        if stopped and not disabled and u == _OWN_COPIER and _own_touched(now):
            continue            # our own housekeeping stopped its copier: that is not somebody's change
        when, how = now, ""
        if stopped:
            asked, ts = _sd_stop_asked(u, old["t"])
            gone = _sd_gone.get(u)
            if asked:
                when = min(now, ts)
            else:
                d = new if (new and "triggered" in new) else (_sd_sample([u]).get(u) or {})
                trig = bool(old.get("triggered") or d.get("triggered"))
                if gone and gone >= old["t"]:
                    when = min(now, gone)
                if asked is None:
                    stopped = not trig                       # systemd's log cannot be read: the old, coarser rule
                elif trig:
                    stopped = False                          # started by a timer or a socket, and it finished
                elif act == "failed" or d.get("active") == "failed":
                    how = " (it was killed or it crashed)"
                elif (old.get("file_state") or d.get("file_state")) == "enabled":
                    how = " (its program ended; nobody asked systemd to stop it)"
                else:
                    stopped = False                          # a job somebody started that ran to its end
        if stopped or disabled:
            what = ("stopped and disabled %s" if stopped and disabled else "stopped %s" if stopped else "disabled %s") % u
            before = dict(old) if stopped else dict(old, active=act)   # only "disabled": undo must not start it
            out.append({"op": "adapter", "kind": "systemd.unit", "key": u, "t": when, "path": "unit " + u,
                        "what": what + how, "destructive": True, "before": before,
                        "after": new or {"unit": u, "active": "inactive", "t": now}})
    if listed is not None:
        for u in [u for u in _sd_last if u not in cur]:
            _sd_last.pop(u, None)
    for u, new in cur.items():
        _sd_last[u] = new
    for u in [u for u, t in list(_sd_gone.items()) if now - t > 600]:
        _sd_gone.pop(u, None)
    return out


def _sd_look():
    """Look once and write down what changed.  Never raises."""
    try:
        with _sd_out_lock:                  # one looker at a time, held until its lines are in the diary:
            with _sd_lock:                  # a flush that finds nothing new can then trust the diary is complete
                out = _sd_pass()
            for e in out:
                _E(e)
    except Exception as e:
        _L("systemd look: %s: %s" % (type(e).__name__, e))


def flush():
    """For the daemon, before it lists, marks or undoes: look at systemd NOW, so a stop from a moment ago is in the diary."""
    if _sd_on:
        _sd_look()


def _sd_loop():
    again = 0
    while True:
        kicked = _sd_kick.wait(0.5 if again else SD_EVERY)
        if kicked:
            _sd_kick.clear()
            time.sleep(SD_SETTLE)
            again = 2                       # and twice more, half a second apart: a slow start or stop finishes late
        elif again:
            again -= 1
        _sd_look()


def _sd_cg_loop():
    """The kernel says the moment any service's process group appears or goes: that is a start or a stop.
    Watch the folders that hold them (every *.slice under /sys/fs/cgroup except people's login sessions) and
    wake the sampler.  Without this the sampler still looks every SD_EVERY seconds."""
    global _sd_events
    IN_CREATE, IN_DELETE = 0x100, 0x200
    try:
        if _libc is None:
            _cg_ready.set()
            return
        fd = _libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            _cg_ready.set()
            return
        wds = {}

        def add(path, depth=0):
            wd = _libc.inotify_add_watch(fd, path.encode(), IN_CREATE | IN_DELETE)
            if wd < 0:
                return
            wds[wd] = path
            if depth > 6:
                return
            try:
                with os.scandir(path) as it:
                    subs = [e.name for e in it if e.name.endswith(".slice") and e.name != "user.slice" and e.is_dir(follow_symlinks=False)]
            except OSError:
                subs = []
            for n in subs:
                add(os.path.join(path, n), depth + 1)
        add(CG_ROOT)
        if not wds:
            os.close(fd)
            _cg_ready.set()
            return
        _sd_events = True
        _cg_ready.set()
        while True:
            try:
                pl = select.poll()             # never select: it fails on descriptor numbers past 1023
                pl.register(fd, select.POLLIN)
                if not pl.poll(60000):
                    continue
                buf = os.read(fd, 65536)
            except (BlockingIOError, InterruptedError):
                continue
            off, now, kick = 0, time.time(), False
            while off + 16 <= len(buf):
                wd, mask, cookie, ln = struct.unpack_from("iIII", buf, off)
                name = buf[off + 16: off + 16 + ln].split(b"\0")[0].decode("utf-8", "replace")
                off += 16 + ln
                if name.endswith(".slice") and mask & IN_CREATE and name != "user.slice" and wd in wds:
                    add(os.path.join(wds[wd], name))
                elif name.endswith(".service"):
                    if mask & IN_DELETE:
                        _sd_gone[name] = now
                    kick = True
            if kick:
                _sd_kick.set()
    except Exception as e:
        _sd_events = False
        _cg_ready.set()
        _L("systemd start/stop events ended: %s: %s" % (type(e).__name__, e))


def _undo_unit(entry, rep):
    global _sd_reloaded
    unit = entry.get("key") or ""
    b = entry.get("before") or {}
    if not unit or not b:
        rep["not_restored"].append({"path": "unit " + unit, "why": "no details of this unit were saved"})
        return
    with _sd_lock:  # the sampler waits; nothing the undo does is recorded as new damage
        try:
            if not _sd_reloaded:               # once per undo run, not once per unit
                _run(["systemctl", "daemon-reload"], timeout=60)
                _sd_reloaded = True
                rep["steps"].append("asked systemd to read its unit files again")
            cur = _sd_sample([unit]).get(unit) or {}
            present = cur.get("load") not in (None, "", "not-found") or os.path.isfile(os.path.join(SD_DIR, unit))
            want_enable = b.get("file_state") == "enabled" and cur.get("file_state") != "enabled"
            want_start = b.get("active") == "active" and cur.get("active") != "active"
            if (want_enable or want_start) and not present:
                rep["not_restored"].append({"path": "unit " + unit, "why": "its unit file is not back on disk, so I could not enable or start it"})
            else:
                if want_enable:
                    rc, out, err = _run(["systemctl", "enable", unit], timeout=60)
                    if rc == 0:
                        rep["steps"].append("enabled %s again" % unit)
                    else:
                        rep["not_restored"].append({"path": "unit " + unit, "why": "enable failed: " + _short(err or out)})
                if want_start:
                    rc, out, err = _run(["systemctl", "start", unit], timeout=60)
                    now = _sd_sample([unit]).get(unit) or {}
                    if rc != 0 and now.get("result") == "start-limit-hit":
                        # systemd refuses after several starts in a few seconds.  That guard is against a program
                        # that keeps crashing; this start is one a person asked for, so clear the count and try once.
                        _run(["systemctl", "reset-failed", unit], timeout=20)
                        rc, out, err = _run(["systemctl", "start", unit], timeout=60)
                        now = _sd_sample([unit]).get(unit) or {}
                    if rc == 0 and now.get("active") in ("active", "activating", "reloading"):
                        rep["steps"].append("started %s again" % unit)
                        rep["services"] = rep.get("services", 0) + 1
                    elif rc == 0:
                        rep["not_restored"].append({"path": "unit " + unit, "why": "I started it, but it is not running (systemd says it is %s). To see why: systemctl status %s" % (now.get("active") or "unknown", unit)})
                    else:
                        rep["not_restored"].append({"path": "unit " + unit, "why": _unit_start_why(unit, err or out)})
                if not (want_enable or want_start) and unit not in _sd_done:
                    rep["steps"].append("%s needed nothing more (it is already %s%s)" % (unit, cur.get("active") or "?", (" and " + cur["file_state"]) if cur.get("file_state") else ""))
        finally:
            _sd_done.add(unit)
            fresh = _sd_sample([unit]).get(unit)
            if fresh is not None and fresh.get("load") not in ("", "not-found"):
                if os.path.isfile(os.path.join(SD_DIR, unit)) and "@." not in unit:
                    fresh["file"] = True
                _sd_last[unit] = fresh
            else:
                _sd_last.pop(unit, None)


# ============================================================================ the interface

_dk_ready, _sd_ready, _cg_ready = threading.Event(), threading.Event(), threading.Event()


def start(emit, log, wait=0.0):
    """Start the Docker and systemd watchers on their own daemon threads.
    wait: how long to stay here until each has had its first look (so the caller can say "watching" and mean it)."""
    global _emit, _log, _started, _docker
    with _start_lock:
        if _started:
            return
        _started = True
        _emit, _log = emit, log
        threading.Thread(target=_db_tend_loop, name="adp-pgtend", daemon=True).start()
    waits = []
    try:
        _docker = shutil.which("docker")
        if _docker:  # installed; if the daemon is not up yet the loop just retries every 2 s
            threading.Thread(target=_docker_events_loop, name="adp-docker", daemon=True).start()
            waits.append(_dk_ready)
        if shutil.which("systemctl") and os.path.isdir(SD_DIR):
            threading.Thread(target=_sd_start, name="adp-systemd", daemon=True).start()
            waits.append(_sd_ready)
    except Exception as e:
        _L("start: %s: %s" % (type(e).__name__, e))
    end = time.time() + wait
    for ev in waits:
        left = end - time.time()
        if left <= 0 or not ev.wait(left):
            if wait:
                _L("a helper was not ready in %.0f s; going on without waiting for it" % wait)
            break


def _sd_start():
    global _sd_on, _journalctl
    try:
        _journalctl = shutil.which("journalctl")
        threading.Thread(target=_sd_cg_loop, name="adp-cgroup", daemon=True).start()
        _cg_ready.wait(3)                   # starts and stops are being reported before the first look is taken
        with _sd_lock:
            _sd_pass()                      # the first look: nothing to compare with yet, so nothing is written
    except Exception as e:
        _L("systemd first sample: %s: %s" % (type(e).__name__, e))
    _sd_on = True
    _sd_ready.set()
    _sd_loop()


def stop():
    """Kill the docker events child (tests and orderly shutdown). The threads are daemon threads and end with the process."""
    p = _events_proc
    if p is not None:
        try:
            p.kill()
        except Exception:
            pass


_undo_moment = None


def undo_begin(moment=None):
    """The daemon calls this once before it hands over the entries of one undo run.
    moment: for a go-back, the time gone back to; None when single things are being undone."""
    global _sd_reloaded, _undo_moment
    _sd_reloaded = False
    _undo_moment = moment
    _sd_done.clear()
    _db_done.clear()


def _pg_names():
    """The databases the database trash can last saw (its own notes), without the server's own three."""
    try:
        with open("/var/lib/scriptkitty/pg/main/relnames.json") as f:
            dbs = (json.load(f).get("dbs") or {}).values()
        return sorted({n for n in dbs if n and n not in ("template0", "template1", "postgres")})
    except (OSError, ValueError, AttributeError):
        return []


def _pg_datadir(ver, cluster):
    try:
        with open("/etc/postgresql/%s/%s/postgresql.conf" % (ver, cluster)) as f:
            for line in f:
                m = re.match(r"\s*data_directory\s*=\s*'([^']+)'", line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return "/var/lib/postgresql/%s/%s" % (ver, cluster)


def _unit_start_why(unit, raw):
    """A unit that is back in place and will not start: what happened and what state that leaves, in plain
    words.  The system's own error text goes to the service's log, not into the reply."""
    _L("unit %s would not start; the system said: %s" % (unit, _short(raw or "", 600)))
    m = re.match(r"^postgresql@(\d+)-(.+)\.service$", unit)
    if m:
        data = _pg_datadir(m.group(1), m.group(2))
        if not os.path.exists(os.path.join(data, "PG_VERSION")):
            names = _pg_names()
            if not names:
                gone = "every database it held is gone"
            elif len(names) == 1:
                gone = "its database %s is gone" % names[0]
            else:
                gone = "its databases are gone (%s%s)" % (", ".join(names[:12]),
                                                         " and %d more" % (len(names) - 12) if len(names) > 12 else "")
            return ("the database server's own files (%s) were removed and are not back, so the server cannot start "
                    "and %s. ScriptKitty does not keep a database server's files: its database trash can works "
                    "inside a running server and cannot bring back a server that was removed whole. The server's "
                    "settings are back; its data is not" % (data, gone))
    return ("it is back in place but would not start, so it is not running now. To see why: systemctl status %s"
            % unit)


def undo_settle(rep):
    """After the last entry of a go-back: cloud.settle (a bucket whose every object came back is whole). Never raises."""
    try:
        import cloud
        return cloud.settle(rep)
    except Exception:
        return []


def undo(entry, rep):
    """Reverse ONE entry this module emitted. Never raises."""
    try:
        rep.setdefault("steps", [])
        rep.setdefault("not_restored", [])
        kind = entry.get("kind")
        if kind == "docker.container":
            if not _docker:
                rep["not_restored"].append({"path": entry.get("path") or "container", "why": "docker is not installed on this machine"})
            else:
                _undo_container(entry, rep)
        elif kind == "docker.volume":
            if not _docker:
                rep["not_restored"].append({"path": entry.get("path") or "volume", "why": "docker is not installed on this machine"})
            else:
                _undo_volume(entry, rep)
        elif kind == "systemd.unit":
            _undo_unit(entry, rep)
        elif kind == DB_LINE:
            db_undo_one(entry, rep)
        elif str(kind or "").startswith("cloud."):
            import cloud
            cloud.undo(entry, rep)
        else:
            rep["not_restored"].append({"path": entry.get("path") or str(kind), "why": "I do not know how to undo a '%s' entry" % kind})
    except Exception as e:
        _L("undo failed: %s: %s" % (type(e).__name__, e))
        try:
            rep["not_restored"].append({"path": entry.get("path") or "?", "why": "undo stopped on an unexpected error (%s: %s)" % (type(e).__name__, _short(str(e), 160))})
        except Exception:
            pass


# ============================================================================ PostgreSQL (wraps pgtrash.py)

def db_ready():
    return os.path.exists(PG_META)


KEEP_HOURS = lambda: 24.0       # the service sets these two: its keep time, and an optional ceiling in MB
DB_HOLD_MAX_MB = lambda: None
_db_state = {}                  # what the last housekeeping run of the database trash can reported
_db_state_lock = threading.Lock()
_db_kick = threading.Event()    # set by db_tend_now(): do the housekeeping run now, not at the next minute
_db_asked = [0]                 # how many times it was asked for
_db_served = [0]                # the count a finished run had seen when it began
DB_RENEW_FLOOR_HOURS = 1.0      # pgtrash.RENEW_FLOOR, in hours: a fresh base copy is never taken more often


def db_tend_now():
    """The keep time was changed: do the housekeeping run now, so that a base copy that is due under the new keep
    time is taken at once and not at some moment in the next minute (the examiner's E4)."""
    _db_asked[0] += 1
    _db_kick.set()


def db_tend_idle():
    """False while a housekeeping run that was asked for with db_tend_now() has not finished (`sk wait`)."""
    return (not db_ready()) or _db_served[0] >= _db_asked[0]


def db_keep_hours():
    """The longest a database change is kept, in hours, or None when no database is kept.  The change log is
    let go by whole stretches, from one base copy to the next, and a fresh base copy is taken once per keep time
    and at most once an hour: so a change stays for the keep time and then until the next base copy is as old
    as the keep time."""
    if not db_ready():
        return None
    k = float(KEEP_HOURS())
    return k + max(k, DB_RENEW_FLOOR_HOURS)


def _db_tend_loop():
    """About once a minute: let go of what the keep time no longer needs, take a fresh base copy when one is due,
    and make sure our hold on the live server's change log cannot fill that server's disk (pgtrash.tend)."""
    _db_kick.wait(20)
    while True:
        _db_kick.clear()
        asked = _db_asked[0]
        try:
            if db_ready():
                argv = ["python3", PGTRASH, "tend", "--keep-hours", "%g" % float(KEEP_HOURS())]
                m = DB_HOLD_MAX_MB()
                if m:
                    argv += ["--hold-max-mb", "%g" % float(m)]
                rc, out, err = _run(argv, timeout=7200)
                js = None
                for line in reversed(out.splitlines()):
                    if line.strip().startswith("{"):
                        try:
                            js = json.loads(line)
                            break
                        except ValueError:
                            pass
                if js is not None:
                    with _db_state_lock:
                        _db_state.clear()
                        _db_state.update(js)
                        _db_state["t"] = time.time()
                    for d in js.get("did") or []:
                        _L("database trash can: " + str(d))
                elif rc != 0:
                    _L("pgtrash tend failed: " + _short(err))
        except Exception as e:
            _L("db tend: %s: %s" % (type(e).__name__, e))
        _db_served[0] = max(_db_served[0], asked)
        _db_kick.wait(60)


def db_space():
    """What the database trash can holds and whether it is copying (None before its first housekeeping run)."""
    with _db_state_lock:
        return dict(_db_state) if _db_state else None


_ISO = re.compile(r"^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?$")


def _days_from_civil(y, m, d):
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _iso_to_epoch(s):
    """'2026-11-11T14:05:00.5+00:00' -> epoch seconds. No datetime / locale / calendar module."""
    m = _ISO.match(s or "")
    if not m:
        return None
    y, mo, d, h, mi, se = (int(m.group(i)) for i in range(1, 7))
    frac = float(m.group(7)) if m.group(7) else 0.0
    off = 0
    z = m.group(8)
    if z and z != "Z":
        sign = -1 if z[0] == "-" else 1
        digits = z[1:].replace(":", "")
        off = sign * (int(digits[:2]) * 3600 + int(digits[2:4]) * 60)
    return _days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + se + frac - off


def _epoch_to_iso(t):
    g = time.gmtime(t)
    return "%04d-%02d-%02dT%02d:%02d:%02d.%06d+00:00" % (g.tm_year, g.tm_mon, g.tm_mday, g.tm_hour, g.tm_min, g.tm_sec, int((t - int(t)) * 1e6))


def _db_what(r):
    k = r.get("kind")
    if k == "add":
        parts = ", ".join("%d row(s) to %s" % (n, t) for t, n in sorted((r.get("rows_added") or {}).items()))
        return "added %s in database %s" % (parts, r.get("database"))
    if k == "shape":
        return "may have changed the shape of database %s (a table, column, index or view made, changed or dropped)" % r.get("database")
    if k == "dbdrop":
        return "dropped database %s" % r.get("database")
    if k == "counter":
        return "moved the counter %s in database %s" % (", ".join(r.get("counters") or []), r.get("database"))
    if k == "unlogged":
        return "%s in database %s keeps no change log" % (", ".join(r.get("tables") or []), r.get("database"))
    if k == "delete":
        parts = ", ".join("%d row(s) from %s" % (n, t) for t, n in (r.get("rows_deleted") or {}).items())
        return "deleted %s in database %s" % (parts, r.get("database"))
    if k == "update":
        parts = ", ".join("%d row(s) in %s" % (n, t) for t, n in (r.get("rows_changed") or {}).items())
        return "overwrote %s in database %s" % (parts, r.get("database"))
    if k == "drop":
        return "dropped %s in database %s" % (", ".join(r.get("tables") or []), r.get("database"))
    return "emptied or rewrote %s in database %s" % (", ".join(r.get("tables") or []), r.get("database"))


def _unlogged_label(db, tabs):
    return "database %s, %s" % (db, "table " + tabs[0] if len(tabs) == 1 else
                                "%d tables (%s%s)" % (len(tabs), ", ".join(tabs[:3]),
                                                      "" if len(tabs) <= 3 else " and %d more" % (len(tabs) - 3)))


def db_changes(since_epoch, adds=False, wait=5, user=None):
    """Destructive PostgreSQL transactions since a time, oldest first.  [] when there is no database trash can.
    None when the list could not be read: that is NOT "nothing changed", and the caller must not treat it so.
    With adds=True also one entry per database whose tables only had rows ADDED since then ("destructive": False,
    "tables": their names): nothing to list one by one, but a go-back to a time must take them out or say so."""
    try:
        if not db_ready():
            return []
        # wait: the list is asked before a go-back, by an ordinary user's only for a notice and by root's before
        # the go-back reads the log itself (which waits as long as it takes).  Nobody waits a minute for the list:
        # a list that is not there in time is "could not be read" (None), never "nothing changed".
        argv = ["python3", PGTRASH, "list"] + (["--adds"] if adds else []) + (["--wait", "%g" % wait] if wait else [])
        if since_epoch is not None:
            argv += ["--since", "%.3f" % float(since_epoch)]
        if user:
            # each change comes back marked "mine": could the person logged in under this name have made it by hand?
            argv += ["--for-user", user]
        rc, out, err = _run(argv, timeout=300)
        if rc != 0:
            _L("pgtrash list failed: " + _short(err))
            return None
        res = []
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") == "note":
                continue
            if r.get("kind") == "gap":
                # not a change: from that time on nothing was recorded.  A go-back has to say so.
                res.append({"t": r.get("from"), "db": None, "what": r.get("text"), "xid": None, "destructive": False,
                            "kind": "gap", "text": r.get("text"), "mine": r.get("mine")})
                continue
            t = _iso_to_epoch(r.get("commit_time"))
            if r.get("kind") == "unlogged":
                # not a change: a table nobody can see into.  A go-back to a time has to name it.
                res.append({"t": None, "db": r.get("database"), "what": _db_what(r), "xid": None, "destructive": False,
                            "kind": "unlogged", "tables": list(r.get("tables") or []), "mine": r.get("mine")})
                continue
            if r.get("kind") == "add":
                res.append({"t": t, "db": r.get("database"), "what": _db_what(r), "xid": None, "destructive": False,
                            "kind": "add", "tables": sorted(r.get("rows_added") or {}), "mine": r.get("mine")})
                continue
            if r.get("kind") == "counter":
                # a counter (sequence) was moved since then: by rows being added, or by hand.  A go-back to a time
                # has to look: one that was set back hands out numbers that are in use.
                res.append({"t": t, "db": r.get("database"), "what": _db_what(r), "xid": None, "destructive": False,
                            "kind": "counter", "counters": list(r.get("counters") or []), "mine": r.get("mine")})
                continue
            res.append({"t": t, "db": r.get("database"), "what": _db_what(r), "xid": r.get("xid"), "destructive": True,
                        "kind": r.get("kind"), "mine": r.get("mine"), "lsn": r.get("lsn"),
                        "rows": r.get("rows_deleted") or r.get("rows_changed") or {}, "tables": list(r.get("tables") or [])})
        return res
    except Exception as e:
        _L("db_changes: %s: %s" % (type(e).__name__, e))
        return []


def _db_report(rc, out, err, rep, label):
    """Translate a pgtrash undo --json result into steps / not_restored."""
    js = None
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                js = json.loads(line)
                break
            except ValueError:
                pass
    if js is not None and js.get("locked_at"):
        # the moment every table this go-back refilled was locked: where a take-back of it goes back to, in the
        # databases.  Several runs in one go-back: the earliest.
        try:
            la = float(js["locked_at"])
            rep["db_locked_at"] = min(la, rep.get("db_locked_at") or la)
        except (TypeError, ValueError):
            pass
    if rc != 0 and js is None and "I found no added, deleted, overwritten or dropped data" in (err or out or ""):
        # asked without a readable list (the list failed), and the log holds no change since that moment
        rep["steps"].append("database note: nothing changed in the databases since that moment")
        return
    if rc != 0 or js is None:
        why = (err or out or "").strip() or "the database trash can gave no answer"
        if why.startswith("pgtrash: "):
            why = why[len("pgtrash: "):]
        cut = " What that program said: "
        if cut in why:
            # another program's own error text: into the service's log, and the reply says where it is
            _L("database go-back stopped: " + _short(why, 900))
            why = why.split(cut, 1)[0].rstrip()
        why = _short(why, 400).rstrip(".")
        if "The go-back did not start on the databases" in why:
            # refused before anything was changed (a table was held past the lock wait, pgtrash._lock_refusal).  The
            # sentence says it all; the tail below ("stopped there ... not all back") would only blur it.  When an
            # earlier run of the tool in this same undo did put tables back, say that those stay.
            if rep.get("tables") or rep.get("tables_unchecked") or rep.get("db_locked_at"):
                why = why.replace("The go-back did not start on the databases: nothing in them was changed",
                                  "This part of the go-back did not start and changed nothing; the tables named "
                                  "above as restored stay restored")
            rep["not_restored"].append({"path": label, "why": why + "."})
            rep["db_refused"] = True
            return
        rep["db_stopped"] = True
        rep["not_restored"].append({"path": label, "why": (
            "%s. The database part of this go-back stopped there, so what was deleted, changed or dropped in the "
            "databases since that moment is not all back: whatever it had not reached is as it is now. The details "
            "are in the service's log: journalctl -u scriptkitty" % why)})
        return
    for t in js.get("tables") or []:
        if t.get("mismatch"):
            # written, and not the copy it was made from (pgtrash.rows_differ): not counted as restored, named
            rep["not_restored"].append({"path": "database %s, table %s" % (t.get("database"), t.get("table")),
                                        "why": _short(t["mismatch"], 400)})
            continue
        if str(t.get("action") or "").startswith("skipped"):
            # the table was looked at and left alone: that is not "restored", and it is said by name
            rep["not_restored"].append({"path": "database %s, table %s" % (t.get("database"), t.get("table")),
                                        "why": "its columns changed since that moment, so the old rows would not fit; "
                                               "it was left as it is"})
            continue
        if t.get("unchecked"):
            # put back, and its rows were not compared with the copy: counted apart, never as "restored"
            rep["steps"].append("put back %s.%s in database %s (%s now there; its rows were not checked: %s)" % (
                t.get("database"), t.get("table"), t.get("database"), _rows(t.get("rows")), _short(t["unchecked"], 200)))
            rep["tables_unchecked"] = rep.get("tables_unchecked", 0) + 1
            continue
        rep["steps"].append("restored %s.%s in database %s (%s now there)" % (t.get("database"), t.get("table"), t.get("database"),
                                                                             _rows(t.get("rows"))))
        rep["tables"] = rep.get("tables", 0) + 1
    for m in js.get("messages") or []:
        rep["steps"].append("database note: " + _short(m, 1200))     # long enough for a loading command to stay whole
    for x in js.get("loose") or []:
        # the rows are back, and something about them is not as it was: said by name, never a quiet success
        rep["not_restored"].append({"path": "database %s, table %s" % (x.get("database"), x.get("table")),
                                    "why": _short(x.get("why") or "", 500)})
    for x in js.get("rebuilt") or []:
        if x.get("was_gone"):
            rep["steps"].append("made database %s again, as it was at that moment (it was dropped since)" % x.get("database"))
        else:
            rep["steps"].append("put database %s back whole, as it was at that moment (%s); programs connected to it were "
                                "disconnected and can connect again; how it was just now is saved in %s (to see it "
                                "again, this makes a database beside it and loads the copy: %s)%s"
                                % (x.get("database"), _short(x.get("what") or "", 300), x.get("saved"),
                                   x.get("how") or "sudo -u postgres createdb NAME && sudo -u postgres pg_restore -d NAME %s"
                                   % x.get("saved"),
                                   # what became of rows saved while the go-back ran (pgtrash._rows_notes); an older
                                   # helper says nothing, and then the safe sentence stands
                                   ". " + (x.get("rows_note") or "Rows that programs saved in it while this go-back ran are "
                                           "only in that file: taking this go-back back will not return them.")))
        rep["databases"] = rep.get("databases", 0) + 1
    for x in js.get("counters") or []:
        cs = x.get("counters") or []
        # A counter that is only ahead, never behind a number in use, is the database's own behaviour (it comes
        # back from a crash the same way) and not a failure of the go-back: one plain line, and the exit code
        # stays 0.  Decided 12 Nov: exit 1 has to keep meaning "something of yours is not back".
        rep["steps"].append("database %s, %s: %s" % (
            x.get("database"), ("counter " + cs[0]) if len(cs) == 1 else
            "%d counters (%s%s)" % (len(cs), ", ".join(cs[:3]), "" if len(cs) <= 3 else " and %d more" % (len(cs) - 3)),
            _short(x.get("why") or "", 400)))
    for x in js.get("unlogged") or []:
        rep["not_restored"].append({"path": _unlogged_label(x.get("database"), x.get("tables") or []),
                                    "why": _short(x.get("why") or "", 400)})
    for x in js.get("shape") or []:
        rep["not_restored"].append({"path": "database %s" % x.get("database"), "why": _short(x.get("why") or "", 600)})
    if js.get("gap"):
        # what happened while nothing was recorded was not looked at: said, and never an exit 0
        rep["not_restored"].append({"path": "databases", "why": _short(js["gap"].get("say") or "", 500)})
    for x in js.get("made_since") or []:
        # a go-back means "as it was"; a table that was not there then and is still here is said, not passed over
        rep["not_restored"].append({"path": ("database %s, table %s" % (x.get("database"), x.get("table"))) if x.get("table")
                                    else "database %s" % x.get("database"),
                                    "why": _short(x.get("why") or "", 300)})
    if not js.get("tables") and not js.get("messages") and not js.get("made_since") and not js.get("rebuilt") \
            and not js.get("shape") and not js.get("unlogged") and not js.get("counters") and not js.get("gap"):
        rep["steps"].append("the database copy had nothing to restore")


# ---- database changes as lines of the diary (`sk list`, `sk undo N`) ---------------------------------------------
DB_LINE = "db.change"     # the diary line of one change one transaction made in one database
DB_OWN = "db.own"         # a change our own go-back made: written down so it is not listed twice, and never shown
_db_own = []              # (from, to) epoch seconds of our own runs in the live databases
_db_sync_lock = threading.Lock()
_db_done = set()          # transactions this undo run has already put back
_db_last_sync = [0.0]


def _tname(t):
    """A table as people say it: 'public.customers' -> 'customers'."""
    return t[len("public."):] if isinstance(t, str) and t.startswith("public.") else t


def _rows(n):
    return "1 row" if n == 1 else "%d rows" % n


def db_line_words(c):
    """One change of one transaction, in plain words: 'deleted 400 rows from customers in sdb'.  c is an entry of
    db_changes() (kind delete, update, drop or truncate_or_rewrite)."""
    k, d = c.get("kind"), c.get("db") or "a database"
    rows = c.get("rows") or {}

    def parts(prep):
        return " and ".join("%s %s %s" % (_rows(n), prep, _tname(t) if t != PG_GONE else "a table that is gone")
                            for t, n in sorted(rows.items()))
    named = [_tname(t) for t in (c.get("tables") or []) if t != PG_GONE]
    if k == "delete":
        return "deleted %s in %s" % (parts("from"), d)
    if k == "update":
        return "changed %s in %s" % (parts("in"), d)
    if k == "drop":
        if not named:
            return "dropped a table in %s (its name was not known when it went)" % d
        return "dropped the table%s %s in %s" % ("" if len(named) == 1 else "s", " and ".join(named), d)
    if not named:
        return "emptied or rewrote a table in %s" % d
    return "emptied or rewrote the table%s %s in %s" % ("" if len(named) == 1 else "s", " and ".join(named), d)


PG_GONE = "a table that no longer exists"       # pgtrash.GONE


def db_note_own(t0, t1=None):
    """A run of ours in the live databases (a go-back) took from t0 to now: what the databases wrote then is ours."""
    now = time.time()
    _db_own.append((float(t0) - 1.0, float(t1 if t1 is not None else now) + 2.0))
    del _db_own[:-50]


def _own(t):
    return t is not None and any(a <= t <= b for a, b in _db_own)


def db_sync(have, emit, wait=5):
    """Write the destructive changes the database trash can holds, and the diary does not have yet, into the diary:
    one line each (kind db.change), stamped with the moment the transaction committed, so that `sk list` shows
    them among the file lines and `sk undo N` can take them.  have: the keys already in the diary (updated here).
    -> True when the list was read (nothing new is also True); False when it could not be read; None when there
    is no database trash can."""
    if not db_ready():
        return None
    if not _db_sync_lock.acquire(timeout=20):
        return None                      # another sync is at it (or waits for an undo to end): do not queue behind it
    try:
        chg = db_changes(None, adds=False, wait=wait)
        if chg is None:
            return False
        seen = set(have)       # a transaction is written ONCE, all its kinds together: pgtrash words the same transaction
        for c in chg:          # differently later (a table dropped and then made again by an undo reads as "rewritten")
            if not c.get("destructive") or c.get("xid") is None or c.get("kind") not in ("delete", "update", "drop", "truncate_or_rewrite"):
                continue
            key = "%s|%s|%s" % (c["xid"], c.get("db"), c.get("lsn"))
            if key in seen:
                continue
            own = _own(c.get("t"))
            emit({"op": "adapter", "kind": DB_OWN if own else DB_LINE, "t": c.get("t"), "xid": c["xid"], "db": c.get("db"),
                "lsn": c.get("lsn"), "dk": c.get("kind"), "what": db_line_words(c), "destructive": not own,
                "tables": sorted(c.get("tables") or c.get("rows") or [])})
            have.add(key)
        _db_last_sync[0] = time.time()
        return True
    finally:
        _db_sync_lock.release()


def db_keys(entries):
    """The keys of what the diary already holds of database changes."""
    return {"%s|%s|%s" % (e.get("xid"), e.get("db"), e.get("lsn")) for e in entries
            if e.get("op") == "adapter" and e.get("kind") in (DB_LINE, DB_OWN)}


def db_undo_one(entry, rep):
    """Put back ONE transaction's change (the diary line `entry`), and nothing else: pgtrash undo --only."""
    xid = entry.get("xid")
    if xid is None:
        rep["not_restored"].append({"path": "database change", "why": "its transaction number is not in the diary line"})
        return
    if xid in _db_done:
        return                              # one transaction can have several lines (rows deleted and a table dropped)
    _db_done.add(xid)
    t0 = time.time()
    rc, out, err = _run(["python3", PGTRASH, "undo", "--before-xid", str(int(xid)), "--only", "--json"], timeout=3600)
    _db_report(rc, out, err, rep, "database transaction %s" % xid)
    db_note_own(rep.get("db_locked_at") or t0)


def db_up():
    """Does the database server answer right now?  Asked once as root's go-back over a time starts: when it does,
    the database side goes first, so that its refusal comes before any file has moved; when it does not, the
    files and services go first, because they are what brings a server back."""
    try:
        if not db_ready():
            return False
        rc, _out, _err = _run(["python3", PGTRASH, "up"], timeout=20)
        return rc == 0
    except Exception as e:
        _L("db_up: %s: %s" % (type(e).__name__, e))
        return False


def db_back(t_epoch, rep):
    """Put every database back to how it was at t_epoch.  How it ended is left in rep for the caller to take out:
    rep["db_refused"] (refused before anything was changed) or rep["db_stopped"] (stopped part-way or failed)."""
    try:
        rep.setdefault("steps", [])
        rep.setdefault("not_restored", [])
        t0 = time.time()
        rc, out, err = _run(["python3", PGTRASH, "undo", "--to-time", _epoch_to_iso(float(t_epoch)), "--json"], timeout=3600)
        _db_report(rc, out, err, rep, "databases")
        db_note_own(rep.get("db_locked_at") or t0)
    except Exception as e:
        _L("db_back: %s: %s" % (type(e).__name__, e))
        rep["db_stopped"] = True
        rep["not_restored"].append({"path": "databases", "why": "undo stopped on an unexpected error (%s)" % type(e).__name__})


def db_finish():
    """`sudo sk back --finish` (W50, 28 Nov): finish, on the person's word, a go-back that was stopped half-way while
    it put a database back whole (pgtrash finish).  The housekeeping only says that one waits."""
    rc, out, err = _run(["python3", PGTRASH, "finish"], timeout=900)
    js = None
    for line in reversed((out or "").splitlines()):
        if line.strip().startswith("{"):
            try:
                js = json.loads(line)
                break
            except ValueError:
                pass
    db_tend_now()                  # `sk status` reads the state again at once (sk wait waits for it)
    if rc != 0 or not isinstance(js, dict):
        s = _short(err)
        return {"ok": False, "say": (s[len("pgtrash: "):] if s.startswith("pgtrash: ") else s)
                or "The database trash can could not finish it (pgtrash ended with code %s)." % rc}
    did = [str(x) for x in js.get("did") or []]
    if js.get("had"):
        with _db_state_lock:
            _db_state.pop("putback_stuck", None)
    for x in did:
        _L("database trash can: " + x)
    if did:
        return {"ok": True, "finished": did, "say": " ".join(did)}
    if js.get("had"):
        return {"ok": True, "finished": [], "say": "The go-back that was stopped half-way had left nothing more to do: "
                                                   "it is finished."}
    return {"ok": True, "nothing": True, "say": "No go-back of a database was waiting to be finished."}


def db_undo(xid, rep):
    """Reverse the destructive transaction xid (and anything after it)."""
    try:
        rep.setdefault("steps", [])
        rep.setdefault("not_restored", [])
        rc, out, err = _run(["python3", PGTRASH, "undo", "--before-xid", str(int(xid)), "--json"], timeout=3600)
        _db_report(rc, out, err, rep, "database transaction %s" % xid)
    except Exception as e:
        _L("db_undo: %s: %s" % (type(e).__name__, e))
        rep["not_restored"].append({"path": "database transaction %s" % xid, "why": "undo stopped on an unexpected error (%s)" % type(e).__name__})
