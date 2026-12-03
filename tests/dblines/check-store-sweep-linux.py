#!/usr/bin/env python3
"""Linux engine: the start-up tidy of a disk's store clears store files nothing refers to, and says so.

The tidy runs in the start path (daemon.tidy_store, before the disk is watched) inside a catch-all: a name it calls
that is not defined makes it fail on every start, quietly, with only 'could not tidy the store' in the log, and the
leftovers stay. No row covered it.

t1  three planted leftovers (shd, obj, cur with one link): all removed, the log says
    'cleared 3 leftover store files on <mnt>', and no 'could not tidy' line
t2  kept as they are: a cur file with a second link (the file it tracks is alive), a shd file of a thing known
    when last running, a store file the diary still names
t3  SK_DEBUG_NAMEBACK=1: the log also names each removed store file
t4  every plain name daemon.py calls is bound somewhere (module, builtins, an import, an argument, an assignment)

Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (tidy_store, sweep_store, nameback_debug, refs_of).
STAND-IN: the diary (read_journal returns the lines this row gives), the disk (a folder with the store's layout, no
mount).  CONTROL: on a build whose tidy calls an unbound name, t1 and t4 fail.
"""
import ast, builtins, os, sys, tempfile

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


LOG = []
daemon.log = lambda *a: LOG.append(" ".join(str(x) for x in a))


class Disk:
    pass


def make_disk(tag, journal):
    root = tempfile.mkdtemp(prefix="sweep.%s." % tag)
    for kind in ("shd", "obj", "cur"):
        for i in range(256):
            os.makedirs("%s/%s/%02x" % (root, kind, i))
    fs = Disk()
    fs.root, fs.mnt, fs.old = root, "/sweep-" + tag, None
    fs.sfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    daemon.read_journal = lambda: list(journal)
    return fs


def put(fs, rel, data=b"x"):
    with open(os.path.join(fs.root, rel), "wb") as f:
        f.write(data)
    return os.path.join(fs.root, rel)


def tidy(fs):
    del LOG[:]
    fn = getattr(daemon, "tidy_store", None)
    if fn is None:
        LOG.append("no tidy_store in this build")
        return
    fn(fs, fs.mnt)


os.environ.pop("SK_DEBUG_NAMEBACK", None)

# t1 + t2
KNOWN = "ab" * 16
fs = make_disk("t1", [{"op": "delete", "fs": "/sweep-t1", "obj": "o:" + "cd" * 16}])
fs.old = {"files": {b"\x01" + bytes.fromhex(KNOWN): None}}
left = [put(fs, "shd/00/" + "11" * 16), put(fs, "obj/01/" + "22" * 16), put(fs, "cur/02/" + "33" * 16)]
alive = put(fs, "cur/03/" + "44" * 16)
os.link(alive, os.path.join(fs.root, "alive-file"))
known = put(fs, "shd/04/" + KNOWN)
named = put(fs, "obj/05/" + "cd" * 16)
tidy(fs)
cleared = "cleared 3 leftover store files on %s" % fs.mnt
check("t1_leftovers_cleared: three leftovers removed, the cleared line written, no tidy failure",
      not any(os.path.exists(p) for p in left) and cleared in LOG and not any("could not tidy" in l for l in LOG),
      "left %s log %r" % ([p for p in left if os.path.exists(p)], LOG[:3]))
check("t2_kept: a live cur file, a known shd file and a file the diary names all stay",
      os.path.exists(alive) and os.path.exists(known) and os.path.exists(named),
      "alive %s known %s named %s" % (os.path.exists(alive), os.path.exists(known), os.path.exists(named)))

# t3
os.environ["SK_DEBUG_NAMEBACK"] = "1"
fs = make_disk("t3", [])
put(fs, "shd/10/" + "55" * 16)
put(fs, "obj/11/" + "66" * 16)
tidy(fs)
want = "nameback: sweep on %s removed: shd/10/%s obj/11/%s" % (fs.mnt, "55" * 16, "66" * 16)
check("t3_debug_names: with SK_DEBUG_NAMEBACK=1 the log names each removed store file",
      want in LOG and "cleared 2 leftover store files on %s" % fs.mnt in LOG, "log %r" % (LOG[:3],))
os.environ.pop("SK_DEBUG_NAMEBACK", None)

# t4
src = open(os.path.join(R, "skd", "daemon.py")).read()
tree = ast.parse(src)
bound = set(dir(builtins)) | set(dir(daemon))
for node in ast.walk(tree):
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        bound.add(node.id)
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        bound.add(node.name)
    elif isinstance(node, ast.arg):
        bound.add(node.arg)
    elif isinstance(node, ast.alias):
        bound.add((node.asname or node.name).split(".")[0])
    elif isinstance(node, ast.ExceptHandler) and node.name:
        bound.add(node.name)
    elif isinstance(node, (ast.Global, ast.Nonlocal)):
        bound.update(node.names)
unbound = sorted({n.func.id for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in bound})
check("t4_no_unbound_calls: every plain name daemon.py calls is bound", not unbound, "unbound %s" % unbound)

print("%d ok, %d FAIL%s" % (NOK[0], len(fails), (": " + " ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
