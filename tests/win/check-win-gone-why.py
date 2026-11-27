#!/usr/bin/env python3
"""Windows: why a file cannot come back from a shadow copy that is gone names who removed it only from evidence
(row 13's tail, real run 20 finding 158).

Run 20 on VM 118: the copy that held x.txt was deleted BY HAND (`vssadmin delete shadows /shadow={id}`); the go-back and its
preview said "the shadow copy that held it is gone (past the keep time, or Windows removed it)": a guess, and both guesses
wrong. Now (skd/win.py shadow_gone_why, Registry.note_gone) the reason names ScriptKitty only from its own pruning record
(past the keep time; to make room under its cap), Windows only from its own log (Volsnap, windows_took, the n28 rule), and
otherwise says the copy is gone without naming who.

REAL: skd/win.py Keeper (tick's pruning, _reconcile, windows_took), Registry, Cli._plan.
STAND-IN: Windows (tests/win/check-win-copies.py's rig: a fake volume and shadow copies; the System log as a list).
Checks:
 hand_deleted_names_nobody: a copy of ours removed with no Volsnap event: the reason says it is gone, and names neither
   Windows nor the keep time.
 windows_named_with_its_event: a copy removed with Windows' Volsnap 33: the reason names Windows, by its own log.
 pruned_named_as_keep_time: ScriptKitty's own pruning after the keep time: the reason says so.
CONTROL: the parent (one sentence for all three: "past the keep time, or Windows removed it") fails hand_deleted and
windows_named. NOT covered: real Windows (run 21)."""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


wc = _load('cwwc', os.path.join(HERE, 'check-win-who-cleared.py'))
cc, win = wc.cc, wc.win
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def reason(k, sid):
    """Cli._plan's reason for a file kept in shadow copy sid (as the go-back and its preview say it)."""
    p = os.path.join(os.path.dirname(k.reg.f), 'x.txt')
    e = {'path': p, 'kind': 'shadow', 'kept': {'how': 'shadow', 'id': sid, 'st': 1.0}, 'n': 1, 't': 2.0}
    actions, problems, left = win.Cli(k, say=lambda *a: None)._plan([e], [e])
    return problems[0][1] if problems else 'NO PROBLEM: %r' % (actions,)


def case(name, act):
    plat, k, v, folder, vol, ours, restore = cc.rig(name)
    wc._log(plat)
    cc.look(k, v, plat, vol)
    act(plat, k, ours)
    cc.look(k, v, plat, vol)
    return k, ours


k, ours = case('gone-why-hand', lambda p, k, o: wc.by_hand(p, o[0]))
r = reason(k, ours[0])
check('hand_deleted_names_nobody: a copy of ours removed with no Volsnap event: said gone, neither Windows nor the keep '
      'time named', 'gone' in r and 'Windows' not in r and 'keep time' not in r and 'not known' in r, repr(r))

k, ours = case('gone-why-win', lambda p, k, o: wc.by_windows(p, o[0]))
r = reason(k, ours[0])
check('windows_named_with_its_event: a copy removed with Windows\' Volsnap 33: Windows named, by its own log',
      'Windows removed it, by its own log' in r and 'keep time' not in r, repr(r))


def prune(p, k, o):
    p.clock += k.cfg.keep + 60
    k.tick()


k, ours = case('gone-why-kept', prune)
gone = [i for i in ours if not k.reg.get(i)]
r = reason(k, gone[0]) if gone else 'nothing was pruned'
check('pruned_named_as_keep_time: a copy ScriptKitty let go after the keep time: said so, Windows not named',
      bool(gone) and 'after the keep time' in r and 'Windows' not in r, '%d pruned; %r' % (len(gone), r))
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
