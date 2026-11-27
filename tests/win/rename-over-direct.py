"""rename-over-direct.py (sk-renameover, 2026-11-24): skd/win.py's own look at a file (_NtAt.meta, guarded), against a real rename-over, on Windows.
Run on Windows with ScriptKitty's embedded Python: python rename-over-direct.py <folder holding win.py> <work folder>. Needs no service.
First run (VM 118, Windows 11 24H2, 11-24): meta held 20 of 20 moved and let go; control (old unguarded handle) 10 of 10 error 5."""
import ctypes, os, sys, time, threading
sys.path.insert(0, sys.argv[1])
import win  # noqa: E402

work = sys.argv[2]
os.makedirs(work, exist_ok=True)
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.MoveFileExW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
k.MoveFileExW.restype = ctypes.c_bool
print('skd from', win.__file__)


def mk(name, data):
    p = os.path.join(work, name)
    with open(p, 'wb') as f:
        f.write(data)
    return p


def move_over(src, dst):
    t = time.perf_counter()
    ok = k.MoveFileExW(src, dst, 1)
    err = 0 if ok else ctypes.get_last_error()
    return ok, err, (time.perf_counter() - t) * 1000


at = win._NtAt()
root = at.root(work)
res = {}
# 1. the watcher's look (meta) held while an agent renames over the file: must succeed, and the guard must have let go
for i in range(20):
    p = mk('a%02d.txt' % i, b'orig %d\r\n' % i)
    mk('a%02d.txt.new' % i, b'repl %d\r\n' % i)
    kind, m = at.meta(root, 'a%02d.txt' % i)
    key, size = at.key(m)
    b = at.basic(m)
    u = at.usn(m)
    st = os.stat(p)
    same_mt = b is not None and b[0] == st.st_mtime_ns
    ok, err, ms = move_over(p + '.new', p)
    time.sleep(0.01)
    try:
        at.key(m)
        after = 'still-usable'
    except OSError:
        after = 'let-go'
    at.close(m)
    r = 'guarded=%s move=%s err=%d %s mt-match=%s usn=%s' % (m.ev is not None, ok, err, after, same_mt, u is not None)
    res[r] = res.get(r, 0) + 1
    if i == 0:
        print('  first: %s %.3f ms' % (r, ms))
print('meta held, rename-over:', res)

# 2. control: the old way (a synchronous handle, no oplock) must still be denied, or the test proves nothing
res = {}
for i in range(10):
    p = mk('c%02d.txt' % i, b'orig\r\n')
    mk('c%02d.txt.new' % i, b'repl\r\n')
    raw = at._open(root, 'c%02d.txt' % i, at.FILE_READ_ATTRIBUTES | at.FILE_WRITE_ATTRIBUTES | at.SYNCHRONIZE, 7, at.FILE_OPEN, 0)
    ok, err, ms = move_over(p + '.new', p)
    at.close(raw)
    r = 'old-handle move=%s err=%d' % (ok, err)
    res[r] = res.get(r, 0) + 1
print('control, old unguarded handle:', res)

# 3. the hard link made from a guarded handle still works, and a link held in the store does not block
links = os.path.join(work, 'links')
os.makedirs(links, exist_ok=True)
lroot = at.root(links)
p = mk('l.txt', b'linked orig\r\n')
mk('l.txt.new', b'linked repl\r\n')
kind, m = at.meta(root, 'l.txt')
at.link(m, lroot, 'l-link')
at.close(m)
ok, err, ms = move_over(p + '.new', p)
with open(os.path.join(links, 'l-link'), 'rb') as f:
    kept = f.read()
print('link from guarded handle: move=%s err=%d, link holds the old file: %s' % (ok, err, kept == b'linked orig\r\n'))
os.remove(os.path.join(links, 'l-link'))

# 4. a writer still has the file open when we look (no oplock for us): meta waits for it; the rename after the writer closes
res = {}
for i in range(10):
    p = mk('w%02d.txt' % i, b'orig\r\n')
    mk('w%02d.txt.new' % i, b'repl\r\n')
    fh = open(p, 'r+b')

    def close_soon(fh=fh):
        time.sleep(0.02)
        fh.close()
    th = threading.Thread(target=close_soon)
    th.start()
    t = time.perf_counter()
    kind, m = at.meta(root, 'w%02d.txt' % i)
    waited = (time.perf_counter() - t) * 1000
    th.join()
    ok, err, ms = move_over(p + '.new', p)
    at.close(m)
    r = 'guarded=%s move=%s err=%d' % (m.ev is not None, ok, err)
    res[r] = res.get(r, 0) + 1
    if i == 0:
        print('  first writer case: meta waited %.1f ms' % waited)
print('writer open while we look:', res)
time.sleep(0.2)
print('guard stats', win._oplock_guard().stats, 'live', len(win._oplock_guard().live))
at.close(root)
at.close(lroot)
