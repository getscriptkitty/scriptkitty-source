r"""Item 11 (2): 200 rounds, each writes a file and deletes it within a few milliseconds, alternating C:\Users\dev\race and
D:\race. Run as dev with the installed Python. Prints the per-round gap (write close to delete done, ms) summary."""
import os, time
roots = [r'C:\Users\dev\race', r'D:\race']
for r in roots: os.makedirs(r, exist_ok=True)
time.sleep(2)
gaps = []
for i in range(200):
    p = os.path.join(roots[i % 2], 'r%03d.txt' % i)
    with open(p, 'w') as f: f.write('race %d\r\n' % i * 20)
    t = time.perf_counter(); os.remove(p); gaps.append((time.perf_counter() - t) * 1000)
print('rounds 200; delete call ms: min %.2f median %.2f max %.2f' % (min(gaps), sorted(gaps)[100], max(gaps)))
