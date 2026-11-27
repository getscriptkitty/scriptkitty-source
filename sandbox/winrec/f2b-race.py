r"""Item 11 (2), follow-up: how long must a file live before the diary has it? 30 rounds per delay (0, 3, 10, 30, 100, 300 ms
between the write finishing and the delete), alternating C:\Users\dev\race and D:\race (folders that already exist). Run as dev."""
import os, time
roots = [r'C:\Users\dev\race', r'D:\race']
for r in roots: os.makedirs(r, exist_ok=True)
for ms in (0, 3, 10, 30, 100, 300):
    for i in range(30):
        p = os.path.join(roots[i % 2], 'd%03d_%02d.txt' % (ms, i))
        with open(p, 'w') as f: f.write('race %d %d\r\n' % (ms, i) * 20)
        time.sleep(ms / 1000.0); os.remove(p)
    time.sleep(1)
print('done')
