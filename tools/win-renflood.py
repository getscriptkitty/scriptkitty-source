#!/usr/bin/env python3
"""A rename flood on Windows, as an ordinary user, in a folder of your own (limits.html, Windows row 7).

    python win-renflood.py SECONDS FOLDER [--min-free-mb 300]

Swaps a.txt and b.txt in FOLDER through t.tmp as fast as it can for SECONDS (three renames a swap), and stops early if
the computer's available memory falls under --min-free-mb. Prints one JSON line: renames, seconds, rate, lowest free
memory. Makes FOLDER, a.txt and b.txt if they are not there. Touches nothing outside FOLDER.
"""
import ctypes, json, os, sys, time


def free_mb():
    class MS(ctypes.Structure):
        _fields_ = [('len', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong),
                    ('avail', ctypes.c_ulonglong), ('pt', ctypes.c_ulonglong), ('pa', ctypes.c_ulonglong),
                    ('vt', ctypes.c_ulonglong), ('va', ctypes.c_ulonglong), ('ve', ctypes.c_ulonglong)]
    m = MS()
    m.len = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail // (1024 * 1024)


def main():
    secs, folder = float(sys.argv[1]), sys.argv[2]
    floor = int(sys.argv[sys.argv.index('--min-free-mb') + 1]) if '--min-free-mb' in sys.argv else 300
    os.makedirs(folder, exist_ok=True)
    a, b, t = (os.path.join(folder, n) for n in ('a.txt', 'b.txt', 't.tmp'))
    for p, data in ((a, b'AAAA'), (b, b'BBBBBBBB')):
        if not os.path.exists(p):
            with open(p, 'wb') as f:
                f.write(data)
    n, low, stop = 0, free_mb(), 'time'
    t0 = time.time()
    end = t0 + secs
    while time.time() < end:
        for _ in range(500):
            os.rename(a, t)
            os.rename(b, a)
            os.rename(t, b)
            n += 3
        fm = free_mb()
        low = min(low, fm)
        if fm < floor:
            stop = 'memory'
            break
    took = time.time() - t0
    print(json.dumps({'renames': n, 'secs': round(took, 1), 'per_s': round(n / took), 'lowest_free_mb': low,
                      'stopped_by': stop, 'end': time.strftime('%H:%M:%S')}))


if __name__ == '__main__':
    main()
