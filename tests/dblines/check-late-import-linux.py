#!/usr/bin/env python3
"""Linux engine: nothing the service runs after its start loads a module.  A module loaded after the kernel hook
exists opens its file on a disk the service may cover, and that open waits for the perm thread's answer.  A compiled
one (.so) is opened by dlopen, which Python runs without letting go of its global lock: the perm thread can never
answer, every open on the covered disks waits, and the watchdog kills the service 3 s later.

Measured on a real Linux PC, 6 Dec (lane sk-wholedisk; Python 3.14.4, where `import hmac` loads _hmac.so): the first
preview or go-back of every start stopped answering at _promise_mac's `import hmac` (main thread in
fanotify_get_response, every other thread waiting for the lock) and was killed, 13 times of 13.

l1 promise_loads_nothing: making and reading a preview's promise (promise_token, _promise_mac, promise_read: the
   events thread and the request thread of every preview and go-back) loads no module.
l2 goback_end_loads_nothing: a go-back's last step, adapters.undo_settle, loads no module.
l3 every_late_import_loaded: every `import` inside a function of daemon.py, adapters.py and sysx.py names a module
   already loaded once daemon is imported.
l4 no_late_so: nothing in l1-l3 loaded a compiled module (on 3.13 hmac is pure Python, so l1 fails on main without
   l4; on 3.14 both fail).

REAL: skd/daemon.py, skd/adapters.py, skd/sysx.py as the service imports them.  STAND-IN: none for l1-l3; the dlopen
deadlock itself is not run here (it needs a perm mark on the disk holding Python, see the lane report).
CONTROL: main ea1a283 fails l1, l2, l3 (and l4 on 3.14)."""
import ast, os, sys, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


LATE = []


def loads(fn):
    before = set(sys.modules)
    try:
        fn()
    except Exception as ex:
        print("     (%s raised %r)" % (getattr(fn, "__name__", "?"), ex))
    new = sorted(set(sys.modules) - before)
    LATE.extend(new)
    return new


def promise():
    tok = daemon.promise_token(time.time() - 60, None, daemon.S.seq if hasattr(daemon, "S") and daemon.S else 0,
                               [{"path": "/x/a", "after": "file", "sha256": "0" * 64}], ["/x/b"], [], uid=1000)
    assert tok, "no promise made"
    assert daemon.promise_read(tok, 1000) is not None, "own promise not read back"


new = loads(promise)
check("l1 promise_loads_nothing", not new, "loaded " + ", ".join(new) if new else "")

ad = daemon.adapters
if ad is None:
    check("l2 goback_end_loads_nothing", False, "adapters did not import: " + str(daemon.ADAPTER_ERR)[-200:])
else:
    new = loads(lambda: ad.undo_settle({"not_restored": []}))
    check("l2 goback_end_loads_nothing", not new, "loaded " + ", ".join(new) if new else "")

missing = []
for f in ("daemon.py", "adapters.py", "sysx.py"):
    tree = ast.parse(open(os.path.join(R, "skd", f)).read())
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for n in names:
                if n not in sys.modules:
                    missing.append("%s:%d %s (in %s)" % (f, node.lineno, n, fn.name))
check("l3 every_late_import_loaded", not missing, "; ".join(missing[:8]))

so = [n for n in LATE if str(getattr(sys.modules.get(n), "__file__", "") or "").endswith(".so")]
check("l4 no_late_so", not so, "compiled modules loaded late: " + ", ".join(so) + " (Python %s)" % sys.version.split()[0])

print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
