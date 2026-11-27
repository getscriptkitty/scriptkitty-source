r"""Item 11 (2), the count: diary lines for the race files (any user): creates, changes, deletes, and deletes with a kept old version."""
import json, collections, re
c = collections.Counter(); kept = collections.Counter(); paths = collections.defaultdict(set); keptpaths = set()
for l in open(r'C:\ProgramData\ScriptKitty\diary.jsonl', encoding='utf-8', errors='replace'):
    try: o = json.loads(l)
    except Exception: continue
    p = o.get('path', '')
    if not re.search(r'\\race\\r\d{3}\.txt$', p, re.I): continue
    c[o['op']] += 1; paths[o['op']].add(p)
    if o['op'] == 'delete':
        how = (o.get('kept') or {}).get('how', 'none'); kept[how] += 1
        if how != 'none': keptpaths.add(p)
print('lines by op:', dict(c)); print('distinct paths by op:', {k: len(v) for k, v in paths.items()})
print('delete lines by kept.how:', dict(kept)); print('distinct deleted paths with a kept old version:', len(keptpaths), 'of 200 rounds')
