#!/usr/bin/env python3
"""Mac engine: the preview's words for a file moved away and back after the time (row 13; a checker on 195fba9,
point (c): the Mac words for a move that ends where it began were neither measured nor changed).

Measured on the Pi first (tests/move-chain-words-control-20261123.txt, the PARENT section): the Mac go-back does not move
things back; it puts each place's old version back from its kept link (a new file, row m6) and leaves what was made after
the time.  For d.txt renamed to e.txt and back to d.txt after T, `sudo sk back T --dry-run` said "put back: d.txt (from the
kept link, SHA-256 ...)" and the window's preview "1 file put back" over a d.txt that held those very bytes; the go-back
then wrote it again (a new inode, the same SHA-256).  A second go-back to the same time said the same of d.txt again.
Now such a place is said "already as it was: d.txt (SHA-256 ..., the bytes of the kept link; it is written again from it
and its bytes do not change)", and the window's preview counts it as a place as it is now.  What is put back does not change:
the go-back still writes it, and its own report still counts it as put back (it is written: not changed here).

REAL: skd/mac.py (Engine, run_back, dry_core/dry_back, back_core, Control and its socket), ui/server.py, ui/words.py.
STAND-IN: macOS (tests/mac/check-mac-ui.py's World and FakePlatform; the check tells the engine what changed with
reconcile_paths, as the other Mac checks do).
Cases: there_and_back (d.txt -> e.txt -> d.txt after T; a.txt deleted after T, a real put-back beside it) and round2
(d.txt -> e.txt after T, a go-back, then a second preview and go-back to the same time).
Checks per case: cli_dry_says_already (no "put back: d.txt" line; an "already as it was: d.txt" line with the SHA-256 that
d.txt holds before the go-back), cli_dry_still_says_a_txt (a.txt put back, with its SHA-256 at T), window_preview_counts
(the window's preview: "1 file put back" for a.txt alone and "1 place as it is now"), go_back_files_as_at_T (every file's
SHA-256 after the go-back is its SHA-256 at T; e.txt left in round2, as the Mac leaves what was made after the time),
promise_kept (the --as-tried go-back says no NOT AS PREVIEWED).
CONTROL: the parent d7b88bf fails cli_dry_says_already and window_preview_counts (tests/move-chain-words-control-20261123.txt)."""
import hashlib, importlib.util, io, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_mac_ui', os.path.join(HERE, 'check-mac-ui.py'))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
mac, World, ALICE = ui.mac, ui.World, ui.ALICE
sys.path.insert(0, os.path.join(ui.ROOT, 'ui'))
import server  # noqa: E402

ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''))
    (ok_n if ok else fail_n)[0] += 1


def sha(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()


def files(d):
    return {n: sha(os.path.join(d, n)) for n in sorted(os.listdir(d)) if os.path.isfile(os.path.join(d, n))}


def run(case):
    w = World()
    d, e, a = (os.path.join(w.alice, n) for n in ('d.txt', 'e.txt', 'a.txt'))
    w.write(d, 'dee ' * 50)
    w.write(a, 'aaa ' * 20)
    w.walk()
    at_t = files(w.alice)
    w.p.clock += 120
    T0 = w.p.now()
    w.p.clock += 60
    os.rename(d, e)
    w.eng.reconcile_paths([d, e])
    w.p.clock += 5
    if case == 'there_and_back':
        os.rename(e, d)
        w.eng.reconcile_paths([e, d])
        w.p.clock += 5
    w.gone(a)
    w.p.clock += 600
    w.up()
    os.environ['SK_SOCK'] = w.sock
    eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
    rounds = 2 if case == 'round2' else 1
    for rnd in range(1, rounds + 1):
        tag = '%s round %d' % (case, rnd)
        if rnd == 2:
            w.p.clock += 30
            os.unlink(a)                    # a second wreck: a.txt deleted again, so a real put-back stands beside d.txt
            eng.reconcile_paths([a])
            w.p.clock += 30
        spec_ = '%ds' % round(w.p.now() - T0)
        w.p.uid = 0
        out = io.StringIO()
        mac.run_back(eng, spec_, out, dry=True)
        dry = out.getvalue()
        tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in dry.splitlines() if '--as-tried ' in ln), None)
        print('---- MAC %s: sudo sk back %s --dry-run' % (tag, spec_))
        print('\n'.join(ln.replace(w.alice + '/', '') for ln in dry.splitlines() if '--as-tried' not in ln))
        w.p.uid = ALICE
        app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
        pv = app.preview(T0)
        said = ' '.join(str(s.get('text')) for s in ((pv.get('preview') or {}).get('sentences') or []))
        print('window preview: ' + said)
        before = files(w.alice)
        if rnd == 2 or case == 'there_and_back':
            dl = [ln for ln in dry.splitlines() if ln.startswith(('put back: ' + d, 'already as it was: ' + d))]
            check('%s.cli_dry_says_already: d.txt holds the bytes it is put back with: "already as it was", not "put back"' % tag,
                  len(dl) == 1 and dl[0].startswith('already as it was: ' + d + ' (SHA-256 %s' % before['d.txt'][:16]),
                  '%s' % [x.replace(w.alice + '/', '') for x in dl])
            check('%s.window_preview_counts: "1 file put back" (a.txt alone) and "1 place as it is now"' % tag,
                  '1 file put back' in said and '1 place as it is now' in said, said[:300])
        else:
            dl = [ln for ln in dry.splitlines() if ln.startswith('put back: ' + d)]
            check('%s.cli_dry_says_put_back: d.txt is not there; it is put back' % tag, len(dl) == 1, '%s' % dl)
        check('%s.cli_dry_still_says_a_txt: a.txt (deleted after T) put back with its SHA-256 at T' % tag,
              ('put back: %s (from the kept link, SHA-256 %s)' % (a, at_t['a.txt'][:16])) in dry, '')
        w.p.uid = 0
        out = io.StringIO()
        rc = mac.run_back(eng, spec_, out, promise=tok)
        print('---- MAC %s: sudo sk back %s --as-tried <promise> (rc %s)' % (tag, spec_, rc))
        print(out.getvalue().replace(w.alice + '/', '').rstrip())
        now = files(w.alice)
        want = dict(at_t, **({'e.txt': at_t['d.txt']} if case == 'round2' else {}))
        check('%s.go_back_files_as_at_T: every file\'s SHA-256 after the go-back is its SHA-256 at T' % tag, now == want,
              'after %s' % {k: v[:12] for k, v in now.items()})
        check('%s.promise_kept: no NOT AS PREVIEWED' % tag, bool(tok) and 'NOT AS PREVIEWED' not in out.getvalue(), 'rc=%s' % rc)
        eng.reconcile_paths([d, e, a])
    eng.close_stores()
    try:
        w.srv.close()
    except Exception:
        pass


for c in ('there_and_back', 'round2'):
    run(c)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
