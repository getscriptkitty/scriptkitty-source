r"""n1 pair counter, usable on any diary (tests/win/dups.py, born from sandbox/winrec/dups.py of real run 3, finding 45).

A PAIR = two consecutive `change` lines for one path (case-folded), the later within GAP seconds (120) of the earlier, with equal
`size` and equal `kept`, AND, when BOTH lines carry `mt` (the file's last-write time in ns, written on every change line since
bld-n1n4), equal `mt`. Two lines with different `mt` are two real writes and are not a pair. A line without `mt` (a diary from a
build before it, or a file whose last-write time could not be read) falls back to the old rule: equal size and kept only.

Usage (on the VM with the installed Python, or on the Pi):
    python dups.py [DIARY] [--gap SECONDS]        DIARY defaults to C:\ProgramData\ScriptKitty\diary.jsonl
Prints: lines read, change lines, change lines with mt, PAIRS (the number n1 is judged by; 0 = no pair), how many of those were
decided by mt and how many by the old rule only, the pairs old-rule-equal that mt shows to be real rewrites (not counted), the first 3
pairs, the pairs by folder, and the pairs under a proj / race / race2 folder (the test files).
Exit code 0 when PAIRS is 0, 1 otherwise, 2 on a diary that cannot be read."""
import collections
import datetime
import json
import sys

DEFAULT_DIARY = r'C:\ProgramData\ScriptKitty\diary.jsonl'
GAP = 120.0


def read(path):
    rows = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for ln in f:
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            if isinstance(o, dict):
                rows.append(o)
    return rows


def count(rows, gap=GAP):
    """-> dict(lines, change, with_mt, pairs=[(a, b, decided)], not_pairs=[(a, b)]); decided is 'mt' when both lines carry mt (equal),
    'size+kept' when at least one does not. not_pairs: equal size and kept within gap but different mt (real second writes)."""
    last, pairs, notp, nchg, nmt = {}, [], [], 0, 0
    for o in sorted((o for o in rows if o.get('op') == 'change' and isinstance(o.get('n'), int)), key=lambda o: o['n']):
        nchg += 1
        if o.get('mt') is not None:
            nmt += 1
        p = str(o.get('path', '')).lower()
        q = last.get(p)
        if q and 0 <= o['t'] - q['t'] <= gap and o.get('size') == q.get('size') and o.get('kept') == q.get('kept'):
            if q.get('mt') is not None and o.get('mt') is not None:
                if q['mt'] == o['mt']:
                    pairs.append((q, o, 'mt'))
                else:
                    notp.append((q, o))
            else:
                pairs.append((q, o, 'size+kept'))
        last[p] = o
    return {'lines': len(rows), 'change': nchg, 'with_mt': nmt, 'pairs': pairs, 'not_pairs': notp}


def _fmt(o):
    return 'n=%s %s size=%s mt=%s kept=%s' % (o['n'], datetime.datetime.fromtimestamp(o['t']).strftime('%H:%M:%S.%f')[:-3], o.get('size'),
                                              o.get('mt', '-'), json.dumps(o.get('kept'), sort_keys=True))


def main(argv):
    gap, path, i = GAP, DEFAULT_DIARY, 0
    while i < len(argv):
        if argv[i] == '--gap' and i + 1 < len(argv):
            gap = float(argv[i + 1])
            i += 2
        else:
            path = argv[i]
            i += 1
    try:
        rows = read(path)
    except OSError as e:
        print('cannot read %s: %s' % (path, e))
        return 2
    r = count(rows, gap)
    pairs = r['pairs']
    by_mt = sum(1 for p in pairs if p[2] == 'mt')
    print('diary lines %d change lines %d with mt %d PAIRS %d' % (r['lines'], r['change'], r['with_mt'], len(pairs)))
    print('pairs decided by equal mt: %d; by size+kept only (a line has no mt): %d; equal size+kept but different mt (real rewrites, NOT pairs): %d'
          % (by_mt, len(pairs) - by_mt, len(r['not_pairs'])))
    for a, b, how in pairs[:3]:
        print('PAIR (%s) %s' % (how, a['path']))
        print('   ', _fmt(a))
        print('   ', _fmt(b), 'gap %.1fs' % (b['t'] - a['t']))
    print('pairs by folder:', dict(collections.Counter(a['path'].rsplit('\\', 1)[0] for a, b, _ in pairs)))
    mine = [(a, b) for a, b, _ in pairs if any(k in a['path'].lower() for k in ('\\proj\\', '\\race\\', '\\race2\\'))]
    print('PAIRS under a proj, race or race2 folder (the test files):', len(mine))
    for a, b in mine[:3]:
        print('MINE', a['path'])
        print('   ', _fmt(a))
        print('   ', _fmt(b), 'gap %.1fs' % (b['t'] - a['t']))
    return 0 if not pairs else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
