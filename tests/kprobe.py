#!/usr/bin/env python3
"""kprobe: does THIS kernel behave the way the design assumes? Run as root inside the sandbox only.
Each line prints PASS/FAIL/INFO. These are the load-bearing assumptions in DESIGN.md §2."""
import os, sys, threading, time, signal, subprocess, json, ctypes, stat, fcntl, struct, shutil
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skd"))
import sysx as X

if not os.uname().nodename.startswith("sk-") or os.geteuid() != 0:
    sys.exit("refusing: sandbox root only")
# Spawning a child the fast way (vfork/posix_spawn) parks this thread, HOLDING Python's global lock, until the
# child has opened its program. That open waits for our answer, and the answering thread needs the lock:
# a deadlock that freezes every open on the filesystem (met 2026-11-11, first run of this probe). Use fork.
subprocess._USE_VFORK = False
subprocess._USE_POSIX_SPAWN = False
signal.signal(signal.SIGIO, signal.SIG_IGN)       # a broken lease sends SIGIO; its default action kills the process
signal.alarm(240)                                  # never hang the box: the kernel releases every held open when we die
BASE = sys.argv[1] if len(sys.argv) > 1 else "/root/skprobe"
subprocess.run(["rm", "-rf", BASE]); os.makedirs(BASE + "/data"); os.makedirs(BASE + "/store", mode=0o700)
res = {}
def say(k, ok, note=""):
    res[k] = ok
    print(f"{'PASS' if ok is True else 'FAIL' if ok is False else 'INFO'}  {k}: {note}", flush=True)

me = os.getpid()
seen = []          # (path, content_at_event, lease_ok, pid)
selfev = [0]
perm = X.fanotify_init(X.FAN_CLASS_CONTENT | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE)
X.fanotify_mark(perm, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM, X.FAN_OPEN_PERM, BASE)
stop = False
def responder():
    while not stop:
        try:
            buf = os.read(perm, 65536)
        except OSError:
            return
        for mask, fd, pid, _ in X.parse_events(buf):
            try:
                if pid == me:
                    selfev[0] += 1
                else:
                    try:
                        p = os.readlink(f"/proc/self/fd/{fd}")
                    except OSError:
                        p = "?"
                    if p.startswith(BASE + "/data") or "/overlay2/" in p:
                        st = os.fstat(fd)
                        isdir = stat.S_ISDIR(st.st_mode)
                        isreg = stat.S_ISREG(st.st_mode)
                        content = os.pread(fd, 64, 0) if isreg else b""
                        lease = X.no_writers_lease(fd) if isreg else None
                        if lease:
                            X.drop_lease(fd)
                        h = X.handle_of(fd=fd)
                        try:
                            comm = open(f"/proc/{pid}/comm").read().strip()
                        except OSError:
                            comm = "?"
                        seen.append({"path": p, "content": content, "lease_ok": lease, "size": st.st_size, "h": h,
                                     "fd_link": None, "isdir": isdir, "comm": comm, "mask": mask})
                        if p.endswith("linkme.bin"):
                            try:
                                X.linkat_fd(fd, store_fd, "obj-linkme"); seen[-1]["fd_link"] = True
                            except OSError as e:
                                seen[-1]["fd_link"] = str(e)
            finally:
                os.write(perm, X.RESP.pack(fd, X.FAN_ALLOW)); os.close(fd)
store_fd = os.open(BASE + "/store", os.O_RDONLY | os.O_DIRECTORY)
threading.Thread(target=responder, daemon=True).start()

def child(code):
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    return r.stdout.strip() + r.stderr.strip()

f = BASE + "/data/a.txt"
open(f, "w").write("OLD-CONTENT")           # own open: self event
time.sleep(0.2)
say("P7 own opens raise events to ourselves (so the answering thread must never open files)", selfev[0] > 0, f"{selfev[0]} self events")

seen.clear(); child(f"open({f!r}).read()"); time.sleep(0.2)
r = [s for s in seen if s["path"] == f]
say("P2a read-only open: lease succeeds (= no writer)", bool(r) and r[-1]["lease_ok"] is True, str(r[-1:] and r[-1]["lease_ok"]))

seen.clear(); child(f"f=open({f!r},'w'); f.write('NEW'); f.close()"); time.sleep(0.2)
r = [s for s in seen if s["path"] == f]
say("P1 the hook fires BEFORE truncation (old content still readable)", bool(r) and r[0]["content"] == b"OLD-CONTENT", str(r[:1] and r[0]["content"]))
say("P2b write open: lease refused (= writer present) at hook time", bool(r) and r[0]["lease_ok"] is False, str(r[:1] and r[0]["lease_ok"]))

open(f, "w").write("OLD-CONTENT2"); time.sleep(0.1)
seen.clear(); child(f"import os; fd=os.open({f!r},os.O_RDWR); os.pwrite(fd,b'X',0); os.close(fd)"); time.sleep(0.2)
r = [s for s in seen if s["path"] == f]
say("P2c O_RDWR open: lease refused", bool(r) and r[0]["lease_ok"] is False and r[0]["content"] == b"OLD-CONTENT2")

seen.clear(); child(f"import os; os.truncate({f!r}, 0)"); time.sleep(0.2)
r = [s for s in seen if s["path"] == f]
say("P6 truncate(2) by path raises NO open event on this kernel (known hole; expect True here)", None, f"events seen: {len(r)}  kernel {os.uname().release}")

# P3: second name via the event fd, then delete the original
g = BASE + "/data/linkme.bin"; open(g, "wb").write(os.urandom(4096)); want = open(g, "rb").read()
seen.clear(); child(f"open({g!r},'rb').read(1)"); time.sleep(0.2)
r = [s for s in seen if s["path"] == g]
say("P3a second name made from the open file itself (linkat AT_EMPTY_PATH)", bool(r) and r[0]["fd_link"] is True, str(r[:1] and r[0]["fd_link"]))
os.unlink(g)
try:
    fd = os.open("obj-linkme", os.O_RDONLY, dir_fd=store_fd); got = os.read(fd, 8192); os.close(fd)
except OSError as e:
    got = str(e)
say("P3b after the original is deleted, the bytes are still there under our name", got == want)

# P4: name events with handles
nfd = X.fanotify_init(X.FAN_CLASS_NOTIF | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_REPORT_DFID_NAME_TARGET)
X.fanotify_mark(nfd, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM,
                X.FAN_CREATE | X.FAN_DELETE | X.FAN_RENAME | X.FAN_CLOSE_WRITE | X.FAN_ATTRIB | X.FAN_ONDIR, BASE)
dh = X.handle_of(path=BASE + "/data")
child(f"import os; p={BASE!r}+'/data/';open(p+'n1','w').write('hello'); os.rename(p+'n1',p+'n2'); os.mkdir(p+'d1'); os.chmod(p+'n2',0o600); os.unlink(p+'n2'); os.rmdir(p+'d1')")
time.sleep(0.3)
os.set_blocking(nfd, False)
evs = []
try:
    while True:
        evs += list(X.parse_events(os.read(nfd, 65536)))
except BlockingIOError:
    pass
names = [(hex(m), [(t, n) for t, _, _, n in infos]) for m, _, _, infos in evs]
kinds = {"create": 0, "delete": 0, "rename": 0, "closew": 0, "attrib": 0}
ok_parent = True; child_fids = 0
for m, fd, pid, infos in evs:
    for k, bit in (("create", X.FAN_CREATE), ("delete", X.FAN_DELETE), ("rename", X.FAN_RENAME), ("closew", X.FAN_CLOSE_WRITE), ("attrib", X.FAN_ATTRIB)):
        if m & bit: kinds[k] += 1
    for t, fsid, h, n in infos:
        if t in (X.INFO_DFID_NAME, X.INFO_OLD_DFID_NAME, X.INFO_NEW_DFID_NAME) and n in ("n1", "n2", "d1") and h != dh:
            ok_parent = False
        if t == X.INFO_FID: child_fids += 1
say("P4a name events arrive for create/delete/rename/close-after-write/attrib", all(v > 0 for v in kinds.values()), json.dumps(kinds))
say("P4b the parent handle in events equals name_to_handle_at() of the directory", ok_parent)
say("P4c events carry the child's own handle (so we know WHICH file a deleted name was)", child_fids >= 4, f"{child_fids} child handles; pid in events: {sorted(set(p for _,_,p,_ in evs))[:3]}")
say("P4d fsid in events equals statfs f_fsid", all(fsid == X.fsid_of(BASE) for _, _, _, infos in evs for _, fsid, _, _ in infos))
os.close(nfd)

# P5: hide the store under an empty mount; keep working through the directory fd we already hold
h2 = BASE + "/data/hid.bin"; open(h2, "wb").write(b"hidden-test")
X.mount_tmpfs_over(BASE + "/store", fd=store_fd)
visible = os.listdir(BASE + "/store")
try:
    X.linkat(X.AT_FDCWD, h2, store_fd, "obj-hidden"); ok = True
except OSError as e:
    ok = str(e)
inside = sorted(os.listdir(store_fd))
say("P5a store covered by an empty mount: nothing visible by path", visible == [], str(visible))
say("P5b still writable through the held directory fd (second name made across the cover)", ok is True and "obj-hidden" in inside, f"{ok} {inside}")
r = subprocess.run(["rm", "-rf", BASE + "/store"], capture_output=True, text=True)
say("P5c 'rm -rf' of the store path as root does not reach it", "obj-hidden" in os.listdir(store_fd), (r.stderr.strip() or "rm said nothing")[:80])
X.umount(BASE + "/store", fd=store_fd)

# P8: clone support per filesystem
for mnt in ("/", "/vol/btrfs", "/vol/xfs"):
    d = (BASE if mnt == "/" else mnt + "/skprobe")
    os.makedirs(d, exist_ok=True)
    s = os.open(d + "/c-src", os.O_RDWR | os.O_CREAT, 0o600); os.write(s, os.urandom(1 << 20))
    t = os.open(d + "/c-dst", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        X.clone_file(s, t); c = True
    except OSError as e:
        c = e.strerror
    os.close(s); os.close(t)
    say(f"P8 clone (copy-on-write) on {mnt}", None, f"{c}  [{subprocess.run(['findmnt','-no','FSTYPE','-T',d],capture_output=True,text=True).stdout.strip()}]")

# P9: do folder opens come through the ask-first hook, and can we count what is still queued?
X.fanotify_mark(perm, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM, X.FAN_OPEN_PERM | X.FAN_ONDIR, BASE)
seen.clear(); child(f"import os; os.listdir({BASE + '/data'!r})"); time.sleep(0.2)
r = [s_ for s_ in seen if s_["path"] == BASE + "/data"]
say("P9a opening a FOLDER raises an ask-first event when FAN_ONDIR is in the mark", bool(r) and r[0]["isdir"], f"{len(r)} events, mask {hex(r[0]['mask']) if r else '-'}")
seen.clear(); subprocess.run(["rm", "-rf", BASE + "/data/nothing-here"]); subprocess.run(["bash", "-c", f"rm -rf {BASE}/data/sub; mkdir -p {BASE}/data/sub/a; touch {BASE}/data/sub/a/f; rm -rf {BASE}/data/sub"]); time.sleep(0.2)
r = [s_ for s_ in seen if s_["isdir"] and s_["comm"] == "rm"]
say("P9b 'rm -rf DIR' opens the folder (so a gate on folder opens stands in front of it)", len(r) >= 2, f"folder opens by rm: {[s_['path'].replace(BASE,'') for s_ in r]}")
nfd2 = X.fanotify_init(X.FAN_CLASS_NOTIF | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_REPORT_DFID_NAME_TARGET)
X.fanotify_mark(nfd2, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM, X.FAN_CREATE | X.FAN_DELETE | X.FAN_ONDIR, BASE)
def queued(fd):
    b = bytearray(4); fcntl.ioctl(fd, 0x541B, b); return struct.unpack("i", b)[0]
q0 = queued(nfd2)
child(f"import os; p={BASE!r}+'/data/';[open(p+'q%d'%i,'w').close() for i in range(5)]"); time.sleep(0.2)
q1 = queued(nfd2)
os.set_blocking(nfd2, False)
got = 0
try:
    while True:
        got += len(os.read(nfd2, 65536))
except BlockingIOError:
    pass
q2 = queued(nfd2)
say("P9c FIONREAD on the event queue = bytes waiting (0 when empty, exact when not)", q0 == 0 and q1 > 0 and q1 == got and q2 == 0, f"before {q0}, after 5 creates {q1}, read {got}, after read {q2}")
os.close(nfd2)

# P10: file creation time is kept by the filesystem (used to date diary lines)
for mnt in ("/", "/vol/btrfs", "/vol/xfs"):
    d = (BASE if mnt == "/" else mnt + "/skprobe"); os.makedirs(d, exist_ok=True)
    t0 = time.time(); open(d + "/born", "w").close()
    w = subprocess.run(["stat", "-c", "%.9W %.9Y", d + "/born"], capture_output=True, text=True).stdout.split()
    say(f"P10 birth time on {mnt}", None, f"birth-now = {float(w[0]) - t0:+.4f}s, mtime-now = {float(w[1]) - t0:+.4f}s" if len(w) == 2 else str(w))

# P11: same-size rewrite inside one clock tick: does the modified-time move?
tk = BASE + "/data/tick"; fdw = os.open(tk, os.O_WRONLY | os.O_CREAT, 0o600); same = 0
for i in range(200):
    os.pwrite(fdw, b"A", 0); a = os.stat(tk).st_mtime_ns; os.pwrite(fdw, b"B", 0); b = os.stat(tk).st_mtime_ns
    same += (a == b)
os.close(fdw)
say("P11 two writes in a row leave the SAME modified-time (so size+time cannot prove 'unchanged')", None, f"{same}/200 pairs identical")

# P12: a container's writable layer (overlayfs upper dir on the root filesystem)
if shutil.which("docker") and subprocess.run(["docker", "image", "inspect", "alpine:3.20"], capture_output=True).returncode == 0:
    ofd = X.fanotify_init(X.FAN_CLASS_NOTIF | X.FAN_CLOEXEC | X.FAN_UNLIMITED_QUEUE | X.FAN_REPORT_DFID_NAME_TARGET)
    X.fanotify_mark(ofd, X.FAN_MARK_ADD | X.FAN_MARK_FILESYSTEM,
                    X.FAN_CREATE | X.FAN_DELETE | X.FAN_RENAME | X.FAN_CLOSE_WRITE | X.FAN_ATTRIB | X.FAN_ONDIR, "/var/lib/docker")
    seen.clear()
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "alpine:3.20", "sh", "-c",
                        "echo hello > /made.txt; cat /made.txt > /dev/null; echo more >> /made.txt; echo x >> /etc/passwd; ls / > /dev/null; rm /made.txt; echo kept > /kept.txt"],
                       capture_output=True, text=True, timeout=120)
    time.sleep(0.5); os.set_blocking(ofd, False); evs = []
    try:
        while True:
            evs += list(X.parse_events(os.read(ofd, 1 << 20)))
    except BlockingIOError:
        pass
    os.close(ofd)
    cnt = {}
    for m, _fd, pid, infos in evs:
        for t, _fsid, _h, n in infos:
            if n in ("made.txt", "passwd", "kept.txt"):
                for k, bit in (("create", X.FAN_CREATE), ("delete", X.FAN_DELETE), ("rename", X.FAN_RENAME), ("closew", X.FAN_CLOSE_WRITE), ("attrib", X.FAN_ATTRIB)):
                    if m & bit:
                        cnt[f"{n}:{k}"] = cnt.get(f"{n}:{k}", 0) + 1
    ov = [(s_["comm"], os.path.basename(s_["path"]), "dir" if s_["isdir"] else ("writer" if s_["lease_ok"] is False else "reader")) for s_ in seen
          if "/overlay2/" in s_["path"] and os.path.basename(s_["path"]) in ("made.txt", "passwd", "kept.txt", "diff", "merged")]
    say("P12a name events for files made/removed INSIDE a container (on the layer's real folder)", None, f"docker rc={r.returncode} {json.dumps(cnt, sort_keys=True)}")
    say("P12b ask-first events for opens made inside a container", None, f"{len(ov)}: {sorted(set(ov))[:12]}")
else:
    say("P12 container layer", None, "docker or the alpine image is not there: NOT RUN")

stop = True
os.close(perm)
print(json.dumps({k: v for k, v in res.items()}, indent=0)[:0], end="")
print("kernel", os.uname().release, "| fails:", [k for k, v in res.items() if v is False])
