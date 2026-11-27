#!/usr/bin/env python3
"""Windows engine: the preview's words for a file moved away and back after the time (row 13; a checker on 195fba9,
point (c): the Windows words for a move that ends where it began were neither measured nor changed).

Measured on the Pi first (tests/move-chain-words-control-20261123.txt, the PARENT section): the Windows go-back does not
move things back; it puts each place's old version back from its kept copy and leaves what was made after the time.  For
d.txt renamed to e.txt and back to d.txt after T, `sk back T --dry-run` said "put back: d.txt (SHA-256 ...)" and the
window's preview "1 file put back" over a d.txt that held those very bytes; the go-back then wrote it again (a new file id,
the same SHA-256).  A second go-back to the same time said the same of d.txt again.  Now such a place is said "already as it
was: d.txt (SHA-256 ..., the bytes of its kept version; it is written again from it, and its bytes do not change)", and the
window's preview counts it as a place as it is now.  What is put back does not change: the go-back still writes it, and its
own report still counts it as put back (it is written: not changed here).

REAL: skd/win.py (Keeper, Views, Cli: back_to, _plan, dry_plan, _say_dry, _run), ui/server.py, ui/engine.py, ui/words.py.
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake: folders for a volume and for shadow copies, watcher events
handed in by the check).
Cases: there_and_back (d.txt -> e.txt -> d.txt after T; a.txt deleted after T, a real put-back beside it) and round2
(d.txt -> e.txt after T, a go-back, a.txt deleted again, then a second preview and go-back to the same time).
Checks as in tests/mac/check-mac-move-back.py.  CONTROL: the parent d7b88bf fails cli_dry_says_already and
window_preview_counts (tests/move-chain-words-control-20261123.txt)."""
import hashlib, importlib.util, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_win_ui', os.path.join(HERE, 'check-win-ui.py'))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
win, server, cw, mk, ev, Service, via_engine = ui.win, ui.server, ui.cw, ui.mk, ui.ev, ui.Service, ui.via_engine
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def files(d):
    return {n: hashlib.sha256(open(os.path.join(d, n), 'rb').read()).hexdigest() for n in sorted(os.listdir(d))
            if os.path.isfile(os.path.join(d, n))}


def run(case):
    plat, k, v, cli, pa, pb, folder = mk('moveback-' + case)
    docs = os.path.join(pa, 'docs')
    d, e, a = (os.path.join(docs, n) for n in ('d.txt', 'e.txt', 'a.txt'))
    cw.wr(d, b'D0' * 40)
    cw.wr(a, b'A0' * 50)
    k.scan()
    k.tick()
    at_t = files(docs)
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    os.rename(d, e)
    ev(plat, k, (win.RENAMED_OLD, d), (win.RENAMED_NEW, e))
    plat.clock += 5
    if case == 'there_and_back':
        os.rename(e, d)
        ev(plat, k, (win.RENAMED_OLD, e), (win.RENAMED_NEW, d))
        plat.clock += 5
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    v.pump(force=True)
    for rnd in range(1, (2 if case == 'round2' else 1) + 1):
        tag = '%s round %d' % (case, rnd)
        if rnd == 2:
            plat.clock += 30
            os.remove(a)                    # a second wreck: a.txt deleted again, so a real put-back stands beside d.txt
            ev(plat, k, (win.REMOVED, a))
            v.pump(force=True)
        out = []
        win.Cli(k, say=out.append).back_to(T0, dry=True)
        tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
        print('---- WIN %s: sk back T --dry-run' % tag)
        print('\n'.join(x.replace(docs + os.sep, '') for x in out if '--as-tried' not in x))
        app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
        with Service(v):
            pv = via_engine(folder, lambda: app.preview(T0))
        said = ' '.join(str(s.get('text')) for s in ((pv.get('preview') or {}).get('sentences') or []))
        print('window preview: ' + said)
        before = files(docs)
        if rnd == 2 or case == 'there_and_back':
            dl = [ln for ln in out if ln.startswith(('put back: ' + d, 'already as it was: ' + d))]
            check('%s.cli_dry_says_already: d.txt holds the bytes it is put back with: "already as it was", not "put back"' % tag,
                  len(dl) == 1 and dl[0].startswith('already as it was: %s (SHA-256 %s' % (d, before['d.txt'][:16])),
                  '%s' % [x.replace(docs + os.sep, '') for x in dl])
            check('%s.window_preview_counts: "1 file put back" (a.txt alone) and "1 place as it is now"' % tag,
                  '1 file put back' in said and '1 place as it is now' in said, said[:300])
        else:
            dl = [ln for ln in out if ln.startswith('put back: ' + d)]
            check('%s.cli_dry_says_put_back: d.txt is not there; it is put back' % tag, len(dl) == 1, '%s' % dl)
        check('%s.cli_dry_still_says_a_txt: a.txt (deleted after T) put back with its SHA-256 at T' % tag,
              ('put back: %s (SHA-256 %s)' % (a, at_t['a.txt'][:16])) in out, '')
        said2 = []
        rc = win.Cli(k, say=said2.append).back_to(T0, promise=tok)
        print('---- WIN %s: sk back T --as-tried <promise> (rc %s)' % (tag, rc))
        print('\n'.join(x.replace(docs + os.sep, '') for x in said2))
        now = files(docs)
        want = dict(at_t, **({'e.txt': at_t['d.txt']} if case == 'round2' else {}))
        check('%s.go_back_files_as_at_T: every file\'s SHA-256 after the go-back is its SHA-256 at T' % tag, now == want,
              'after %s' % {kk: vv[:12] for kk, vv in now.items()})
        check('%s.promise_kept: no NOT AS PREVIEWED' % tag, bool(tok) and not any('NOT AS PREVIEWED' in x for x in said2),
              'rc=%s' % rc)
        v.pump(force=True)


for c in ('there_and_back', 'round2'):
    run(c)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
