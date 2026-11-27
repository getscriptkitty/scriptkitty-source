#!/usr/bin/env python3
"""Every sentence the room can be given must fit two rows of its pixel letters at the room's width, whole or by a short choice.

Real Windows run 5 (README finding 57) showed "ScriptKitty's service hasn't answered for a minute. Old versions kept before now
are safe; new changes may not be" stopped mid-sentence: ui/web/room.js wraps a sentence and cuts it at two rows.

What this runs: the room's OWN wrap and pickLine functions, cut out of ui/web/room.js and run in node with the room's own font
(ui/web/room/room.json), at both widths (wide 240 px, tall 135 px, minus the 6 px margin the room keeps). The sentences are the
ones the room is given as its headline (ui/server.py room()): words.no_reach (waiting and alarm, every platform), the "still
starting" and "first look" headline, the Windows "cleared old copies" line in its worst clock forms, and the room's own fixed
"I can't reach ScriptKitty." in room.js. A sentence is CUT when what the room says (rows joined) is not the sentence.
NOT covered: the moment lines of ui/moments.py (they carry their own short form and are not words.py sentences), the cat's own
speech, and the notebook page (it scrolls). Needs node; without it the check says so and fails (a missing result is not a pass).
Usage: python3 tests/words/check-room-fit.py [REPO]. SK_UI_DIR=<a copy of ui/> runs it against that copy (to see it fail on the
old tree). Last line: "N ok, M FAIL"."""
import json
import os
import re
import subprocess
import sys

R = os.path.abspath(next((a for a in sys.argv[1:] if not a.startswith('--')),
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')))
UI = os.environ.get('SK_UI_DIR') or os.path.join(R, 'ui')
sys.dont_write_bytecode = True
sys.path.insert(0, UI)
import words  # noqa: E402

ROOM_JS = open(os.path.join(UI, 'web', 'room.js'), encoding='utf-8').read()
D = json.load(open(os.path.join(UI, 'web', 'room', 'room.json'), encoding='utf-8'))


def func(name):
    """The source of `function name(...) {...}` in room.js, by counting braces; None when it is not there."""
    m = re.search(r'^  function %s\(' % name, ROOM_JS, re.M)
    if not m:
        return None
    i = ROOM_JS.index('{', m.start())
    depth, j = 0, i
    while j < len(ROOM_JS):
        depth += {'{': 1, '}': -1}.get(ROOM_JS[j], 0)
        if depth == 0:
            return ROOM_JS[m.start():j + 1]
        j += 1
    return None


def say(choices, width):
    """What the room puts on screen for one sentence given as `choices` (full, then short): the rows. Runs room.js's own code."""
    src = ['var D = %s, W = %d;' % (json.dumps({'font': D['font']}), width)]
    for n in ('glyph', 'widthOf', 'wrap'):
        src.append(func(n))
    src.append(func('pickLine') or 'function pickLine(c) { return wrap(c.join(" "), W - 6).slice(0, 2); }')   # before pickLine: the old cut
    src.append('process.stdout.write(JSON.stringify(pickLine(%s)));' % json.dumps(choices))
    out = subprocess.run(['node', '-e', '\n'.join(src)], capture_output=True, text=True, timeout=30)
    if out.returncode:
        raise RuntimeError('node failed: ' + out.stderr[:300])
    return json.loads(out.stdout)


def sentences():
    """[(label, [full, short?])] for everything the room is given."""
    out = []
    for plat in ('win32', 'darwin', 'linux'):
        for label, kw in (('wait', dict(down_for=None, tries=None)), ('alarm', dict(down_for=120, tries=10))):
            r = words.no_reach(platform=plat, **kw)
            out.append(('no_reach %s (%s)' % (label, plat), [r['sentence']['text']] + ([r['short']] if r.get('short') else [])))
    for label, st in (('starting', {'watching': False}), ('first look', {'watching': False, 'scanning': True})):
        r = words.headline(st, [], [], reach=True)
        out.append(('headline %s' % label, [r['sentence']['text']] + ([r['short']] if r.get('short') else [])))
    import time
    now = time.time()
    for label, oldest in (('today', now - 600), ('yesterday', now - 86400), ('another day', now - 5 * 86400), ('another year', now - 400 * 86400),
                          ('no copy left', None)):
        for vol in ('C:\\', 'D:\\'):
            for c in getattr(words, 'cleared_notices', lambda *a: [])({'cleared': [{'vol': vol, 'n': 3, 't': now - 60, 'oldest': oldest}]}, now):
                out.append(('cleared %s %s' % (vol[:2], label), [c['text'], c['short']]))
    for vol in ('C:\\', 'D:\\'):
        for c in getattr(words, 'cleared_notices', lambda *a: [])({'cleared': [{'vol': vol, 'n': 0, 't': now - 60, 'oldest': None, 'skipped': now - 60}]}, now):
            out.append(('skipped copy %s' % vol[:2], [c['text'], c['short']]))
    if 'no_snapshots' in getattr(words, 'ROOM_SHORT', {}):      # a Mac that refuses snapshots (exam 21 Nov, finding 2)
        out.append(('Mac no snapshots', [words.ROOM_SHORT['no_snapshots']]))
    m = re.search(r'M\.headline = \{ text: "([^"]+)" \}', ROOM_JS)
    if m:
        out.append(('room.js fixed line', [m.group(1)]))
    return out


def main():
    ok = bad = 0
    if subprocess.run(['which', 'node'], capture_output=True).returncode:
        print('FAIL  node is not installed: the room\'s own code cannot be run, so nothing was checked')
        print('0 ok, 1 FAIL')
        return 1
    for label, choices in sentences():
        for width in (240, 135):
            rows = say(choices, width)
            cut = ' '.join(rows) not in choices
            if cut or len(rows) > 2:
                bad += 1
                print('FAIL  %s at %d px would be cut: the room says %r of %r' % (label, width, ' / '.join(rows), choices[0]))
            else:
                ok += 1
                print('ok    %s at %d px: %d row(s)%s' % (label, width, len(rows), '' if ' '.join(rows) == choices[0] else ' (short form)'))
    # control: the check can fail. The old alarm sentence, with no short form, at the wide width, is cut in the room.
    old = "ScriptKitty's service hasn't answered for a minute. Old versions kept before now are safe; new changes may not be kept until it's back."
    rows = say([old], 240)
    if ' '.join(rows) != old:
        ok += 1
        print('ok    control: the old long alarm sentence IS cut (the room says %r)' % ' / '.join(rows))
    else:
        bad += 1
        print('FAIL  control: the old long alarm sentence was not cut, so this check cannot fail')
    print('%d ok, %d FAIL' % (ok, bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
