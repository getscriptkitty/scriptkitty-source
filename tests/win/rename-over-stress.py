"""rename-over-stress.py (sk-renameover, 2026-11-24): (A) how often the watcher's look (meta) still denies a rename-over when an agent renames over
the same file as fast as it can; (B/C) does FILE_OPEN_REQUIRING_OPLOCK cover the moment between our open and the oplock.
python rename-over-stress.py <folder holding win.py> <work folder> [seconds]"""
import ctypes, os, sys, time, threading
sys.path.insert(0, sys.argv[1])
import win  # noqa: E402
work = sys.argv[2]; secs = float(sys.argv[3]) if len(sys.argv) > 3 else 5
os.makedirs(work, exist_ok=True)
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
k.MoveFileExW.restype = ctypes.c_bool
at = win._NtAt(); root = at.root(work)
REQ = 0x00010000

def mover(tgt, stop, out):
    i = 0
    while not stop.is_set():
        src = tgt + '.n%d' % (i % 2); i += 1
        with open(src, 'wb') as f:
            f.write(b'x%d' % i)
        ok = k.MoveFileExW(src, tgt, 1)
        e = 0 if ok else ctypes.get_last_error()
        out[e] = out.get(e, 0) + 1
        if not ok:
            try: os.remove(src)
            except OSError: pass

# A. stress: one file, an agent renaming over it in a loop, the watcher looking at it in a loop
tgt = os.path.join(work, 'stress.txt'); open(tgt, 'wb').write(b'0')
stop, out = threading.Event(), {}
th = threading.Thread(target=mover, args=(tgt, stop, out)); th.start()
looks, lerr = 0, {}
t_end = time.time() + secs
while time.time() < t_end:
    try:
        kind, m = at.meta(root, 'stress.txt'); looks += 1
        try: at.key(m)
        except OSError: pass
        at.close(m)
    except OSError as e:
        lerr[type(e).__name__] = lerr.get(type(e).__name__, 0) + 1
stop.set(); th.join()
print('A stress %.0f s: renames %s (0 = ok, 5 = denied); looks %d, look errors %s; guard %s' % (secs, out, looks, lerr, win._oplock_guard().stats))

# B/C. our handle open, the oplock asked 30 ms later; an agent's rename-over at 10 ms
def one(opts):
    p = os.path.join(work, 'bc.txt'); open(p, 'wb').write(b'orig'); open(p + '.new', 'wb').write(b'repl')
    raw = at._open(root, 'bc.txt', at.FILE_READ_ATTRIBUTES | at.SYNCHRONIZE, 7, at.FILE_OPEN, opts, sync=False)
    res = {}
    def mv():
        time.sleep(0.01); t = time.perf_counter()
        ok = k.MoveFileExW(p + '.new', p, 1); res['mv'] = (ok, 0 if ok else ctypes.get_last_error(), (time.perf_counter() - t) * 1000)
    th = threading.Thread(target=mv); th.start(); time.sleep(0.03)
    g = win._oplock_guard().guard(raw)
    th.join(5)
    alive = th.is_alive()
    at.close(g); th.join(5)
    return 'rename %s, oplock asked after it: %s%s' % (res.get('mv'), 'granted' if g.ev is not None else 'not granted', ' (rename was still waiting)' if alive else '')
for name, o in (('C control, plain open', 0), ('B FILE_OPEN_REQUIRING_OPLOCK', REQ)):
    r = {}
    for i in range(5):
        x = one(o); x2 = x.split(', ', 1)[0].rsplit(',', 1)[0] + ')' if False else x
        r[x] = r.get(x, 0) + 1
    print(name + ':', r)
