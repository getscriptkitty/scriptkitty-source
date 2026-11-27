r"""Item 11 (2) follow-up count: per delay, lines in the diary for d<ms>_NN.txt files: creates, changes, deletes, deletes with a kept old version."""
import json, collections, re
c = collections.defaultdict(collections.Counter); kept = collections.defaultdict(set); dele = collections.defaultdict(set)
for l in open(r'C:\ProgramData\ScriptKitty\diary.jsonl', encoding='utf-8', errors='replace'):
    try: o = json.loads(l)
    except Exception: continue
    m = re.search(r'\\race\\d(\d{3})_(\d\d)\.txt$', o.get('path', ''), re.I)
    if not m: continue
    ms = int(m.group(1)); c[ms][o['op']] += 1
    if o['op'] == 'delete':
        dele[ms].add(o['path'])
        if (o.get('kept') or {}).get('how', 'none') != 'none': kept[ms].add(o['path'])
for ms in (0, 3, 10, 30, 100, 300):
    print('delay %3d ms: 30 rounds; lines %s; distinct deletes recorded %d; with a kept old version %d' % (ms, dict(c[ms]), len(dele[ms]), len(kept[ms])))
