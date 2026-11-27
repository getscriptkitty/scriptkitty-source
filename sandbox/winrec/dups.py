r"""n1 head count: every pair of consecutive 'change' lines for the same path within 120 s with equal size and equal kept
snapshot, in the whole C:\ProgramData\ScriptKitty\diary.jsonl. Run on the VM with the installed Python. Prints the count
of lines read, of change lines, of pairs, and the first 3 pairs with n, time and fields."""
import json, collections, datetime
rows = []
for l in open(r'C:\ProgramData\ScriptKitty\diary.jsonl', encoding='utf-8', errors='replace'):
    try: rows.append(json.loads(l))
    except Exception: pass
last = {}; pairs = []; nchg = 0
for o in sorted((o for o in rows if o.get('op') == 'change'), key=lambda o: o['n']):
    nchg += 1
    p = o['path'].lower(); q = last.get(p)
    if q and o['t'] - q['t'] <= 120 and o.get('size') == q.get('size') and o.get('kept') == q.get('kept'):
        pairs.append((q, o))
    last[p] = o
print('diary lines', len(rows), 'change lines', nchg, 'PAIRS', len(pairs))
fmt = lambda o: 'n=%s %s size=%s kept=%s' % (o['n'], datetime.datetime.fromtimestamp(o['t']).strftime('%H:%M:%S.%f')[:-3], o.get('size'), json.dumps(o.get('kept'), sort_keys=True))
for a, b in pairs[:3]:
    print('PAIR', a['path']); print('   ', fmt(a)); print('   ', fmt(b), 'gap %.1fs' % (b['t'] - a['t']))
print('pairs by folder:', dict(collections.Counter(a['path'].rsplit('\\', 1)[0] for a, b in pairs)))
mine = [(a, b) for a, b in pairs if '\\proj\\' in a['path'].lower() or '\\race\\' in a['path'].lower()]
print('PAIRS under a proj or race folder (the test files):', len(mine))
for a, b in mine[:3]:
    print('MINE', a['path']); print('   ', fmt(a)); print('   ', fmt(b), 'gap %.1fs' % (b['t'] - a['t']))
