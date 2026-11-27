r"""Item 11 race, the diary side (run in an ADMINISTRATOR PowerShell after race-existing.ps1; the diary is administrators' only):
    "C:\Program Files\ScriptKitty\python\python.exe" C:\ProgramData\sk-test\race-diary.py [TAG ...] > C:\ProgramData\sk-test\race2-diary.txt
Optional: --diary PATH (default C:\ProgramData\ScriptKitty\diary.jsonl), --meta PATH (default C:\ProgramData\sk-test\<TAG>-meta.json).
Per volume and D (the d<DDD>_<NN>.txt files): how many files have a `change` line AFTER T0 (the time race-existing.ps1 wrote in
<TAG>-meta.json, just before the first overwrite), how many of those were found late at the delete (`late`, Keeper._late_check),
a `delete` line, a `delete` line kept (how link, copy or shadow), and how many have NO line at all; and the number of lines that
carry `mt`. Only lines after T0 say anything about the overwrite: the `change` line written 50 ms after a file was made is the
creating write, and counting it (this script did, real run 4, finding 49) reads as "every overwrite was seen" when none was."""
import collections
import json
import re
import sys

DS = (0, 3, 10, 30, 100)


def count(lines, tag, t0):
    """lines: the diary's records. -> {(vol, d): {what: set of file index}}, {(vol, d): set of every file index}, mt count.
    t0 None: no time filter (the old count, kept only for the check's control)."""
    rx = re.compile(r'^([A-Za-z]:)\\(?:Users\\dev\\)?' + re.escape(tag) + r'\\d(\d{3})_(\d\d)\.txt$', re.I)
    seen = collections.defaultdict(lambda: collections.defaultdict(set))
    allf = collections.defaultdict(set)
    mt = 0
    for o in lines:
        m = rx.match(str(o.get('path', '')))
        if not m:
            continue
        key, i = (m.group(1).upper(), int(m.group(2))), int(m.group(3))
        allf[key].add(i)
        op, how = o.get('op'), (o.get('kept') or {}).get('how', 'none')
        if 'mt' in o:
            mt += 1
        after = t0 is None or float(o.get('t') or 0) > t0
        if op == 'change' and after:
            seen[key]['change after T0'].add(i)
            if how == 'shadow':
                seen[key]['change after T0 (shadow)'].add(i)
            if o.get('late'):
                seen[key]['found late'].add(i)
        if op == 'change':
            seen[key]['change any time'].add(i)
        if op in ('create', 'delete', 'replace'):
            seen[key][op].add(i)
        if op == 'delete' and how in ('link', 'copy', 'shadow'):
            seen[key]['delete kept'].add(i)
        if op == 'replace' and how in ('link', 'copy', 'shadow'):
            seen[key]['replace kept'].add(i)           # -Mode replace: a rename over the file instead of a delete
    return seen, allf, mt


def table(seen, allf, mt, t0):
    out = ['T0 %s (lines after it only, for the change columns)' % t0,
           '%-4s %5s %6s %8s %8s %6s %8s %7s %12s %8s %8s' % ('vol', 'D ms', 'create', 'chg>T0', 'chg>T0sh', 'late', 'chg any', 'delete',
                                                              'delete kept', 'replace', 'no line')]
    for vol in ('C:', 'D:'):
        for d in DS:
            s = seen[(vol, d)]
            out.append('%-4s %5d %6d %8d %8d %6d %8d %7d %12d %8d %8d' % (
                vol, d, len(s['create']), len(s['change after T0']), len(s['change after T0 (shadow)']), len(s['found late']),
                len(s['change any time']), len(s['delete']), len(s['delete kept']), len(s['replace']), 10 - len(allf[(vol, d)])))
    out.append('lines for these files that carry mt: %d' % mt)
    return out


def read_jsonl(path):
    out = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for ln in f:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def main(argv):
    """Every tag named (default race2, the delete mode, and race2r, the replace mode), one table each."""
    args, tags, diary, meta = list(argv), [], r'C:\ProgramData\ScriptKitty\diary.jsonl', None
    while args:
        a = args.pop(0)
        if a == '--diary':
            diary = args.pop(0)
        elif a == '--meta':
            meta = args.pop(0)
        else:
            tags.append(a)
    lines, rc, shown = None, 0, 0
    for tag in tags or ['race2', 'race2r']:
        path = meta if (meta and len(tags) == 1) else r'C:\ProgramData\sk-test\%s-meta.json' % tag
        try:
            with open(path, encoding='utf-8-sig') as f:
                t0 = float(json.load(f)['t0'])
        except (OSError, ValueError, KeyError, TypeError) as e:
            print('%s: T0 could not be read from %s (%s): no count is printed, since a count without it says nothing about the '
                  'overwrites' % (tag, path, e))
            rc = 2 if tags else rc
            continue
        lines = lines if lines is not None else read_jsonl(diary)
        print('== %s' % tag)
        print('\n'.join(table(*count(lines, tag, t0), t0)))
        shown += 1
    return rc if shown or tags else 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
