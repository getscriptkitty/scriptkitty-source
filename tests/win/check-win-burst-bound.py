#!/usr/bin/env python3
"""The plant's tap takes a burst, not a stream (a checker on 6bea283: ui/moments.py chains a burst, "while grew",
each small line within BURST_SECONDS (5 s) of a line already in it joins, with no upper bound inside the ten-minute
moment; a stream of small changes each under 5 s apart, an autosave or a sync tool, would all join the plant's tap and
be put back with the wreck, and the cat would say "They are back.").

Measured at 94c90fe: true, below (CONTROL). Fixed: the chain has two bounds, BURST_SPAN (15 s) from the big lines' own
time, and STREAM_LINES (a file changed by 3 or more small lines of the moment is a stream; its lines stay out).

REAL: skd/win.py (Views.fold and group_of_lines: the engine's own grouping of diary lines into list groups, GROUP_GAP 2 s
per drive), ui/moments.py (model: the moment's open line and its tap `ids`), run 24's real diary lines of its two
bursts (sandbox/winrec/run-24/c-diary-wrecked-r24.jsonl lines 110-117 and i-diary-tap.jsonl lines 280-291).
MADE HERE: the streams' diary lines (the same fields as the real ones: n, t, op, path, size, kept, mt).
Checks:
 real_bursts_whole: run 24's two real bursts give the same tap ids as on the branch before (112, 110 and 287, 286, 280, 282).
 autosave_out: the fourth wreck with an autosave of C:\\Users\\dev\\Documents\\notes.txt every 3 s from a minute before to a
   minute after: the tap's ids are the wreck's own, no notes.txt line.
 sync_bounded: the fourth wreck with a sync tool writing a NEW file every 3 s on E: for two minutes: no line of it further
   than BURST_SPAN from the wreck's big line joins (those nearer cannot be told from the wreck by time; said, not hidden).
 long_line_out: one long line on E: (a sync tool making a new file every second for two minutes, which the engine folds
   into ONE line two minutes long: lines under GROUP_GAP apart) overlapping the wreck: not in the tap.
 tap_line_counts_wreck: the moment's line still counts the wreck alone with the autosave there: '5 files were deleted and
   3 changed.' as without it.
 document_goes_back (round 8, a verifier on 7a33b2e): D:\\r24\\db.bin saved by the person three times before the
   fourth wreck (at T - 240/-150/-60 s, and at T - 40/-25/-12 s), then written over by the wreck in its own small line 287:
   the tap holds 287 and none of the saves.  STREAM_LINES used to count a file's small lines across the whole ten-minute
   moment, so db.bin read as a stream and stayed wrecked.  Now (moments.stream_paths with the big lines) a file is a stream
   when 3 of its small lines fall inside BURST_SPAN of the wreck, or when it has 3 lines in the moment on both sides of it.
 slow_autosave_out: an autosave every 20 s through the moment (only 1-2 lines near the wreck), one save 3.3 s into it: out.
CONTROL: tests/win-burst-bound-control-20261123.txt (this check in a tree of the parent 94c90fe and on the branch);
round 8: tests/win-burst-document-control-20261123.txt (the parent ff5c05f fails both document_goes_back cases);
second_wreck_after_tap (run 27): tests/win-burst-second-wreck-control-20261123.txt (a tree of 4142534, whose ui/moments.py
is 786502d^'s, fails it with ids [190]; 786502d gives [197, 190], as VM 118's api/room did on 0.2.693, run-27/i-api-room.json)."""
import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ui = load('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
win, moments = ui.win, ui.moments
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def real(fn, lo, hi):
    p = os.path.join(ROOT, 'sandbox', 'winrec', 'run-24', fn)
    return [x for x in (json.loads(ln) for ln in open(p, encoding='utf-8-sig') if ln.strip().startswith('{'))
            if lo <= x['n'] <= hi]


def tap(lines, now=None):
    gs = [win.Views.group_of_lines(run, False) for run in win.Views.fold(lines)]
    m = moments.model({'ok': True, 'groups': gs}, now or max(g['t1'] for g in gs) + 20)
    opn = [o for mm in m['moments'] for o in mm['open']]
    return gs, (opn[0]['ids'] if opn else []), (opn[0]['line']['text'] if opn else '')


def made(n0, path, times, size=4096):
    """Change lines of one path (or one path each, when path has a %d) at these times, as the engine writes them."""
    out = []
    for i, t in enumerate(times):
        p = path % i if '%d' in path else path
        out.append({'n': n0 + i, 't': t, 'op': 'change', 'path': p, 'size': size,
                    'kept': {'how': 'shadow', 'id': '{S}', 'vol': p[:3], 'st': t - 30}, 'mt': int(t * 1e9)})
    return out


w1 = real('c-diary-wrecked-r24.jsonl', 110, 117)
w4 = real('i-diary-tap.jsonl', 280, 291)
_, ids1, _ = tap(w1)
g4, ids4, line4 = tap(w4)
check('real_bursts_whole: run 24\'s two real bursts keep their whole tap', sorted(ids1) == [110, 112]
      and sorted(ids4) == [280, 282, 286, 287], 'first wreck ids %s, fourth wreck ids %s' % (ids1, ids4))

T = min(x['t'] for x in w4)                      # the fourth wreck's first line (C: big line 280-285 starts here)
wreck_t = sorted(x['t'] for x in w4)


def clear_of_wreck(times, gap=2.1):
    """Times that are not within the engine's GROUP_GAP of a wreck line on the same drive (else the engine itself folds
    the stream's line into the wreck's line: a different question, see the README)."""
    return [t for t in times if all(abs(t - w) > gap for w in wreck_t)]


auto = made(5000, 'C:\\Users\\dev\\Documents\\notes.txt', clear_of_wreck([T - 60 + 3 * i for i in range(41)]))
_, ids_a, line_a = tap(w4 + auto)
auto_ids = {x['n'] for x in auto}
joined = [i for i in ids_a if i in auto_ids]
check('autosave_out: an autosave every 3 s around the fourth wreck: the tap holds the wreck\'s own lines and no notes.txt line',
      sorted(ids_a) == [280, 282, 286, 287] and not joined,
      '%d autosave lines; tap ids %d, of them autosave %d (first %s)' % (len(auto), len(ids_a), len(joined), ids_a[:6]))
check('tap_line_counts_wreck: the moment\'s line counts the wreck alone with the autosave there', line_a == line4,
      'with autosave %r, without %r' % (line_a, line4))

sync = made(6000, 'E:\\sync\\f%d.dat', [T - 60 + 3 * i for i in range(41)])
_, ids_s, _ = tap(w4 + sync)
tsync = {x['n']: x['t'] for x in sync}
SPAN = getattr(moments, 'BURST_SPAN', 15)        # the bound this tree claims (15 s), measured on a parent too
far = [i for i in ids_s if i in tsync and not (T - SPAN - 1 <= tsync[i] <= max(wreck_t) + SPAN + 1)]
near = [i for i in ids_s if i in tsync]
check('sync_bounded: a sync tool writing a new file every 3 s on E: for 2 minutes: no line further than BURST_SPAN joins',
      not far and set([280, 282, 286, 287]) <= set(ids_s) and len(near) <= 12,
      'sync lines in the tap %d (further than %ss: %d), wreck lines in the tap %s'
      % (len(near), SPAN, len(far), sorted(i for i in ids_s if i < 1000)))

# round 8 (verifier on 7a33b2e): STREAM_LINES counted a file's small lines across the whole ten-minute moment, so a
# document the person saved three times in the minutes before a wreck, that the wreck then wrote over in a small line of its
# own, read as a stream: its wreck line left the plant's tap and the document stayed wrecked under a standing plant.
# Run 24's fourth wreck wrote D:\r24\db.bin in its own line 287 (T + 5.6 s); here the person saved db.bin at T - 240, - 150
# and - 60 s first (the same moment: under MERGE_SECONDS apart).  And the same saves at T - 40, - 25 and - 12 s (the last one
# inside BURST_SPAN of the wreck).
for tag, ago in (('saved_before', (240, 150, 60)), ('saved_just_before', (40, 25, 12))):
    saves = made(8000, 'D:\\r24\\db.bin', clear_of_wreck([T - a for a in ago]), size=1048576)
    _, ids_d, line_d = tap(w4 + saves)
    check('document_goes_back.%s: db.bin saved by the person at T - %s s, then written over by the wreck (line 287): the tap '
          'holds 287 (db.bin goes back to the last save) and none of the person\'s saves' % (tag, ', -'.join(map(str, ago))),
          287 in ids_d and not [i for i in ids_d if i >= 8000] and sorted(ids_d) == [280, 282, 286, 287],
          'tap ids %s; line %r' % (ids_d, line_d))

# An autosave that writes every 20 s: under STREAM_LINES of its lines fall inside BURST_SPAN of the wreck, but its lines stand
# on both sides of the wreck through the moment: a stream all the same, its line near the wreck stays out
slow = made(9000, 'C:\\Users\\dev\\Documents\\slow.txt', clear_of_wreck([T - 180 + 20 * i for i in range(19)]))
slow += made(9100, 'C:\\Users\\dev\\Documents\\slow.txt', [T + 3.3])          # one save right in the burst (3.3 s after 280)
_, ids_w, _ = tap(w4 + slow)
check('slow_autosave_out: an autosave every 20 s through the moment, one save 3.3 s into the wreck: none of its lines in the tap',
      sorted(ids_w) == [280, 282, 286, 287], 'tap ids %s' % ids_w)

longl = [dict(x, op='create', kept={'how': 'new'}) for x in made(7000, 'E:\\sync\\new%d.dat', [T - 60 + i for i in range(121)])]
gl, ids_l, _ = tap(w4 + longl)
lid = [g['id'] for g in gl if str(g.get('where') or '').startswith('E:')]
check('long_line_out: one long E: line (a new file each second for 2 minutes, one line of the engine) is not in the tap',
      len(lid) == 1 and lid[0] not in ids_l and sorted(ids_l) == [280, 282, 286, 287],
      'E: lines %s, tap ids %s' % (lid, ids_l))

# round 9, real Windows run 27 (VM 118, 0.2.690 from 4142534; sandbox/winrec/run-27/g-diary-all.jsonl, the diary as
# written). A first wreck at 03:30:53 (big line 162) was tapped back (lines 172-178 undid it). dev made D:\r27dev\doc.bin
# (181), saved it three times (184, 186, 188: 135, 115 and 80 s before the next wreck), and a second wreck at 03:37:30, in
# the same ten minutes, deleted 5 files in C:\Users\dev\r27\w (190-194), wrote c.txt and e.bin (195, 196) and wrote over
# doc.bin in place (197, 8 ms after 196). The window's api/room gave open ids [190] (g-api-room.json): the reach of the burst
# was measured from BOTH big lines, 162's too, already put back, so it ran from 03:30:38 to 03:37:45, the saves counted as
# near the wreck, doc.bin read as a stream and 197 was left out. Now the reach is the big lines still down.
R27 = os.path.join(ROOT, 'sandbox', 'winrec', 'run-27', 'g-diary-all.jsonl')
DEV = 'S-1-5-21-1058359373-2028807748-4039867851-1001'
r27 = [json.loads(ln) for ln in open(R27, encoding='utf-8-sig') if ln.strip().startswith('{')]
r27 = [x for x in r27 if x['n'] <= 199 and x.get('op') != 'note'
       and (str(x.get('path', '')).lower().startswith('c:\\users\\dev\\') or x.get('owner') == DEV)]     # dev's view (mine_of)
und = {x['undid'] for x in r27 if x.get('op') == 'back' and isinstance(x.get('undid'), int)}
gs27 = [win.Views.group_of_lines(run, und) for run in win.Views.fold(r27)]
m27 = moments.model({'ok': True, 'groups': gs27}, max(g['t1'] for g in gs27) + 20)
open27 = [o for mm in m27['moments'] for o in mm['open']]
ids27 = open27[0]['ids'] if open27 else []
g197 = next((g['id'] for g in gs27 if any(str(p).lower() == 'd:\\r27dev\\doc.bin' for p in g.get('paths') or [])
             and g['t1'] > 1795423050), None)
check('second_wreck_after_tap: run 27\'s real lines, a wreck tapped back and a second wreck in the same moment that wrote '
      'over a document dev saved 3 times before it: the tap holds the document\'s wreck line (%s) and the second wreck\'s '
      'big line, none of the saves, nothing of the first wreck' % g197,
      len(open27) == 1 and g197 is not None and g197 in ids27 and 190 in ids27
      and not [i for i in ids27 if i in (162, 181, 184, 186, 188)],
      'open %d; tap ids %s' % (len(open27), ids27))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
