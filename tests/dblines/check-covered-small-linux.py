#!/usr/bin/env python3
"""Linux engine, walk-skips: the process covered_dirs starts to read the folders under mount points must be small,
and must not grow the service's memory while it lives.  A forked copy of a large service shares its pages only
until the service touches its objects again (every reference count is a write); then each touched page is copied,
and the service plus its copy count twice against a memory limit.

c1  child_small: while the child lives, its RSS is under 60 MB (the stand-in service holds ~500 MB of objects)
c2  pss_growth_small: the summed PSS of this process and its children, with the child alive and the service's
    objects touched again, grows by under 100 MB over the same process with no child
c3  child_reaped: when covered_dirs returns, no child of this process is left
c4  same_answer (root, where a mount namespace can be made): for a folder with a bind mount over it, the answer
    carries the folder underneath (its handle, inode and extended attribute), as read before the mount went on
c5  friends (where covered_dirs takes a friends set): the child's pid is in the set while it runs, and gone after

REAL: skd/sysx.py covered_dirs.  STAND-IN: the service (this process, ~500 MB of live bytes objects); the child is
held open by _covered_child_hook (waits on a named pipe) so it can be measured.
CONTROL: on main d9816d1 (os.fork in covered_dirs) c1 and c2 fail: the child's RSS is the size of the service, and
touching the objects copies the shared pages.
"""
import inspect, os, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import sysx as X

fails, NOK = [], [0]
MB = 1 << 20


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def children_of(pid):
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % d) as f:
                s = f.read()
        except OSError:
            continue
        if int(s[s.rindex(")") + 2:].split()[1]) == pid:
            out.append(int(d))
    return out


def tree(pid):
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(children_of(p))
    return out


def pss(pid):
    try:
        with open("/proc/%d/smaps_rollup" % pid) as f:
            for line in f:
                if line.startswith("Pss:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def rss(pid):
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def children_left():
    try:
        pid, _ = os.waitpid(-1, os.WNOHANG)
    except ChildProcessError:
        return False
    return True


TEXT_HOOK = hasattr(X, "_covered_child")          # the hook is source text the child runs (else a callable)
TAKES_FRIENDS = "friends" in inspect.signature(X.covered_dirs).parameters
W = tempfile.mkdtemp(prefix="covsmall.")
READY, GO = W + "/ready", W + "/go"
os.mkfifo(READY)
os.mkfifo(GO)
HOOK = ("import os\n"
        "os.write(os.open(%r, os.O_WRONLY), b'r')\n"
        "os.read(os.open(%r, os.O_RDONLY), 1)\n" % (READY, GO))

objs = [bytes(100) for _ in range(3600000)]      # the stand-in service's live objects (~500 MB)
me = os.getpid()


def touch():
    n = 0
    for o in objs:                               # a reference count write on every object's page
        n += 1
    return n


touch()
base = pss(me)
print("stand-in: RSS %.0f MB, PSS %.0f MB, objects %d" % (rss(me) / MB, base / MB, len(objs)), flush=True)

seen = {}
friends = set()


def watcher():
    try:
        fd = os.open(READY, os.O_RDONLY)          # opens when the child opens the other end
        os.read(fd, 1)
        os.close(fd)
        kids = children_of(me)
        seen["kids"] = kids
        seen["child_rss"] = max([rss(k) for k in kids] or [0])
        seen["in_friends"] = bool(kids) and all(k in friends for k in kids)
        touch()
        touch()
        time.sleep(0.5)
        seen["pss"] = sum(pss(p) for p in tree(me))
        seen["rss_after"] = max([rss(k) for k in children_of(me)] or [0])
    finally:
        fd = os.open(GO, os.O_WRONLY)
        os.write(fd, b"g")
        os.close(fd)


X.COVERED_WAIT, X._covered_stuck_until = 60.0, 0.0
X._covered_child_hook = HOOK if TEXT_HOOK else (lambda: exec(HOOK, {}))
th = threading.Thread(target=watcher, daemon=True)
th.start()
t0 = time.monotonic()
try:
    got = X.covered_dirs([W + "/nothing-mounted-here"], friends) if TAKES_FRIENDS else \
        X.covered_dirs([W + "/nothing-mounted-here"])
finally:
    X._covered_child_hook = None
took = time.monotonic() - t0
th.join(5)
crss = max(seen.get("child_rss", 0), seen.get("rss_after", 0))
growth = seen.get("pss", 0) - base
print("child pids %s, child RSS %.1f MB (at start %.1f), summed PSS %.0f MB (base %.0f), covered_dirs %.2f s"
      % (seen.get("kids"), crss / MB, seen.get("child_rss", 0) / MB, seen.get("pss", 0) / MB, base / MB, took),
      flush=True)
check("c1_child_small: the child's RSS stays under 60 MB beside a ~500 MB service",
      bool(seen.get("kids")) and crss < 60 * MB, "child RSS %.1f MB" % (crss / MB))
check("c2_pss_growth_small: summed PSS with the child alive grows by under 100 MB",
      bool(seen.get("kids")) and growth < 100 * MB, "growth %.1f MB" % (growth / MB))
check("c3_child_reaped: no child left when covered_dirs returns", not children_left())
if TAKES_FRIENDS:
    check("c5_friends: the child is in friends while it runs, and out after",
          seen.get("in_friends") is True and not friends, "in while running %s, after %r" % (seen.get("in_friends"),
                                                                                        friends))
else:
    print("NOT COVERED c5_friends: covered_dirs takes no friends set here", flush=True)

# c4: a real bind mount, read through covered_dirs (root only)
under, top = W + "/under", W + "/top"
os.mkdir(under)
os.mkdir(top)
open(under + "/kept", "w").close()
open(top + "/on-top", "w").close()
xa_ok = True
try:
    os.setxattr(under, "user.covsmall", b"under-it")
except OSError:
    xa_ok = False
st0, h0 = os.stat(under), X.handle_of(path=under)
mounted = os.geteuid() == 0 and X.libc.mount(top.encode(), under.encode(), None, 4096, None) == 0   # MS_BIND
if not mounted:
    print("NOT COVERED c4_same_answer: no bind mount here (uid %d)" % os.geteuid(), flush=True)
else:
    try:
        X._covered_stuck_until = 0.0
        ans = X.covered_dirs([under])
        if not ans:
            print("NOT COVERED c4_same_answer: no mount namespace could be made here (answer {})", flush=True)
        else:
            h, st, xa = ans.get(under, (None, None, {}))
            ok = (h == h0 and st is not None and st.st_ino == st0.st_ino and st.st_dev == st0.st_dev
                  and (not xa_ok or xa.get("user.covsmall") == b"under-it") and os.path.exists(under + "/on-top"))
            check("c4_same_answer: the folder under the bind mount, as read before the mount", ok,
                  "inode %s vs %s, handle same %s, xattr %r (set: %s)"
                  % (st and st.st_ino, st0.st_ino, h == h0, xa.get("user.covsmall"), xa_ok))
    finally:
        X.libc.umount2(under.encode(), 2)

for p in (under + "/kept", top + "/on-top", READY, GO):
    try:
        os.unlink(p)
    except OSError:
        pass
for p in (under, top, W):
    try:
        os.rmdir(p)
    except OSError:
        pass
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
