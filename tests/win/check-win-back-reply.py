#!/usr/bin/env python3
"""n22 (examiner finding 12, 16 Nov, run-6/n5-sk-back-reply.txt): the `sk back` reply on Windows put its counts line last, said
"left as made after: 1", never said it had put back a Windows file in AppData, and wrote the take-back line as "back m26".
Now one stream (Cli.say), counts first, plain words, the AppData put-back said, "to take this go-back back: sk back mN".
Real: skd/win.py Cli.back_to and its real put-back on the fake platform of check-win.py. NOT covered: a real Windows run.
Run: python3 tests/win/check-win-back-reply.py"""
import importlib.util
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
spec = importlib.util.spec_from_file_location('cwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, need, mk, wr, ev = cw.win, cw.need, cw.mk, cw.wr, cw.ev
OLD_COMMIT = '02f1274'


def reply(mod, case):
    """A go-back after: 6 Documents files changed, one AppData file (Edge) changed, one AppData file made. -> the lines said."""
    plat, k, cli, root, out, vol = mk(case)
    docs = [os.path.join(root, 'Documents', 'd%d.txt' % i) for i in range(6)]
    app = os.path.join(root, 'AppData', 'Local', 'Microsoft', 'Edge', 'StartupProfileData-NonInteractive')
    newapp = os.path.join(root, 'AppData', 'Local', 'Microsoft', 'Edge', 'made-after.dat')
    for p in docs + [app]:
        wr(p, b'0')
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    for p in docs + [app]:
        with open(p, 'r+b') as f:
            f.write(b'1')
    ev(plat, k, *[(win.MODIFIED, p) for p in docs + [app]])
    wr(newapp, b'n')
    ev(plat, k, (win.ADDED, newapp))
    plat.clock += 5
    said = []
    c = mod.Cli(k, say=said.append)
    c.back_to(t0)
    return said


def c_back_reply_counts_first_and_plain():
    said = reply(win, 'backreply')
    print('      new reply:\n        ' + '\n        '.join(said))
    need(said[0].startswith('put back: ') and 'files made after the go-back time: 1, left as they are' in said[0],
         'the counts line is not first / not plain: %r' % said[:2])
    text = '\n'.join(said)
    need('left as made after' not in text, 'old wording left')
    need("of Windows' own files in AppData was put back" in text, 'the AppData put-back is not said: %s' % text)
    need(any(x == 'to take this go-back back: sk back m%d' % int(x.rsplit('m', 1)[1]) for x in said if x.startswith('to take')),
         'take-back line: %s' % text)
    need(said[-1].startswith('to take this go-back back: sk back m'), 'take-back line is not last')
    need(said.index([x for x in said if 'AppData was put back' in x or 'AppData were put back' in x][0]) > 0, 'order')


def c_control_old_reply():
    t = subprocess.run(['git', '-C', ROOT, 'show', '%s:skd/win.py' % OLD_COMMIT], capture_output=True, text=True, timeout=30)
    need(t.returncode == 0, 'CONTROL could not read the old code')
    d = tempfile.mkdtemp(prefix='sk-oldwin-')
    p = os.path.join(d, 'win_old.py')
    open(p, 'w', encoding='utf-8').write(t.stdout)
    sp = importlib.util.spec_from_file_location('win_old', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    said = reply(m, 'backreplyold')
    print('      old reply:\n        ' + '\n        '.join(said))
    text = '\n'.join(said)
    need('left as made after: 1' in text and not said[0].startswith('put back: ') and 'back m' in text and 'sk back m' not in text
         and 'was put back' not in text, 'CONTROL: the old reply was not the one the examiner saw: %s' % said)


CHECKS = [('n22: the sk back reply puts the counts first and says it plainly (back_reply_counts_first_and_plain)',
           c_back_reply_counts_first_and_plain),
          ('CONTROL: the old reply has the counts last and the old words', c_control_old_reply)]

if __name__ == '__main__':
    ok = bad = 0
    for name, fn in CHECKS:
        try:
            fn()
            print('ok    ' + name)
            ok += 1
        except Exception as e:
            print('FAIL  %s: %s: %s' % (name, e.__class__.__name__, e))
            bad += 1
    print('%d ok, %d FAIL' % (ok, bad))
    sys.exit(1 if bad else 0)
