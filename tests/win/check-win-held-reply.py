#!/usr/bin/env python3
"""Windows engine: the go-back's reply agrees with its preview about a place that already holds its bytes (round 8).

Found on a real Linux (VM 119, 23 Nov 2026): the preview said "already as it was: log.txt (...)" and the go-back said "Put
back 8 files", counting it.  The Windows engine has the same test in its preview (Cli.dry_plan: same size and SHA-256 as
the version it is put back from -> "already as it was", or "settings put back" when its last-write time changes) and its
reply counted every place it wrote: "put back: 2 file(s); ..." and the window's "Put back 2 files".
Now: "put back: 1 file(s); 1 already held those bytes; ..." and the window's "Put back 1 file ...; 1 file already held those
bytes." (reply key `held`).
DECIDED, with the evidence below: the go-back still writes such a place again (behaviour unchanged).  On Windows that write
is what puts the kept version's last-write time back (saved_again: d.txt holds its bytes with a last-write time an hour
later; after the go-back its time is the kept one's, and the preview said so as a settings line).  Skipping it would leave
the time as it is now, against the preview's own words.
The settings line (task 2 of round 8, all three engines): a place that holds its bytes and whose last-write time changes is
"settings put back: ...", never "already as it was ... goes from" (saved_again.settings_line; the same on the parent:
Windows already said it so).

REAL: skd/win.py (Keeper, Views, Cli: back_to, _plan, dry_plan, _say_dry, _do, _run, _put_back), ui/server.py, ui/engine.py,
ui/words.py (back_plan, report).  STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake on Linux), the world of
tests/win/check-win-same-settings.py (d.txt saved again with the same bytes, or renamed away and back; a.txt deleted).
CONTROL: the parent ff5c05f fails cli_counts_apart and window_counts_apart in both cases and passes the rest
(tests/held-reply-control-20261123.txt). window_calm (run 27): the parent 4142534 fails it in both cases ("held: 1" under
the warning) and d228fc0 passes (tests/win-held-calm-control-20261123.txt)."""
import hashlib, importlib.util, os, sys, time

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


def state(p):
    st = os.stat(p)
    return {'mt': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime_ns / 1e9)),
            'sha': hashlib.sha256(open(p, 'rb').read()).hexdigest()}


def world(case, name):
    plat, k, v, cli, pa, pb, folder = mk('heldreply-' + name)
    docs = os.path.join(pa, 'docs')
    d, a = os.path.join(docs, 'd.txt'), os.path.join(docs, 'a.txt')
    cw.wr(d, b'D0' * 40)
    old = time.time() - 3600
    os.utime(d, (old, old))
    cw.wr(a, b'A0' * 50)
    k.scan()
    k.tick()
    at_t = {'d': state(d), 'a': state(a)}
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    if case == 'saved_again':
        tmp = d + '.tmp'
        cw.wr(tmp, b'D0' * 40)
        os.replace(tmp, d)
        ev(plat, k, (win.ADDED, tmp), (win.MODIFIED, tmp), (win.RENAMED_OLD, tmp), (win.RENAMED_NEW, d))
    else:
        e = os.path.join(docs, 'e.txt')
        os.rename(d, e)
        ev(plat, k, (win.RENAMED_OLD, d), (win.RENAMED_NEW, e))
        plat.clock += 5
        os.rename(e, d)
        ev(plat, k, (win.RENAMED_OLD, e), (win.RENAMED_NEW, d))
    plat.clock += 5
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    v.pump(force=True)
    return plat, k, v, folder, docs, d, a, at_t, T0


def run(case, by_window):
    plat, k, v, folder, docs, d, a, at_t, T0 = world(case, case + ('-w' if by_window else '-c'))
    tag = '%s.%s' % (case, 'window' if by_window else 'cli')
    out = []
    win.Cli(k, say=out.append).back_to(T0, dry=True)
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
    print('---- WIN %s: sk back T --dry-run' % tag)
    print('\n'.join(x.replace(docs + os.sep, '') for x in out if '--as-tried' not in x))
    pv_put = [x for x in out if x.startswith('put back: ')]
    pv_held = [x for x in out if x.startswith(('already as it was: ', 'settings put back: '))]
    before = state(d)
    if not by_window:
        said = []
        rc = win.Cli(k, say=said.append).back_to(T0, promise=tok)
        print('---- WIN %s: sk back T --as-tried <promise> (rc %s)' % (tag, rc))
        print('\n'.join(x.replace(docs + os.sep, '') for x in said))
        head = next((x for x in said if x.startswith('put back: ')), '')
        check('%s.cli_counts_apart: the count line says 1 put back and 1 that already held its bytes, as the preview said '
              '(%d put back, %d already)' % (tag, len(pv_put), len(pv_held)),
              len(pv_put) == 1 and len(pv_held) == 1 and head.startswith('put back: 1 file(s); 1 already held those bytes; not put back: 0'),
              head)
        check('%s.promise_kept: no NOT AS PREVIEWED' % tag, bool(tok) and not any('NOT AS PREVIEWED' in x for x in said), 'rc=%s' % rc)
    else:
        app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
        with Service(v):
            pw = via_engine(folder, lambda: app.preview(T0))
            r = via_engine(folder, lambda: app.back(T0, raw=True))
        ptext = ' '.join(str(s.get('text')) for s in ((pw.get('preview') or {}).get('sentences') or []))
        head = (r.get('head') or {}).get('text', '')
        raw = (r.get('raw') or {}).get('back') or {}
        print('window preview: %s\nwindow answer: %s (restored %s, held %s)' % (ptext, head, raw.get('restored'), raw.get('held')))
        check('%s.window_counts_apart: the window\'s answer says "Put back 1 file ...; 1 file already held those bytes." '
              '(`restored` 1, `held` 1)' % tag, raw.get('restored') == 1 and raw.get('held') == 1
              and head.startswith('Put back 1 file') and head.endswith('; 1 file already held those bytes.'), head)
        # round 9 (real Windows run 27, VM 118, run-27/shots/10-goback-answer.png): the window said that head AND
        # "held: 1" as an "also said" line under "Read the lines below: something was left alone or needs a second step."
        also = [str(s.get('text')) for s in (r.get('also_said') or [])]
        verdict = (r.get('verdict') or {}).get('text', '')
        check('%s.window_calm: no "held: 1" line and no "left alone or needs a second step" over a go-back that lost '
              'nothing (also said %s; verdict %r)' % (tag, also, verdict),
              not any(a.startswith('held') for a in also) and 'left alone' not in verdict, '')
    after = state(d)
    check('%s.bytes_kept: d.txt and a.txt hold their SHA-256 at T after the go-back' % tag,
          after['sha'] == at_t['d']['sha'] and state(a)['sha'] == at_t['a']['sha'], '')
    ln = [x for x in out if x.split(': ', 1)[-1].startswith(d + ' ')]
    short = (ln[0] if ln else '').replace(docs + os.sep, '')
    if case == 'saved_again':
        check('%s.evidence_time: d.txt held its bytes with a later last-write time (%s); the go-back\'s write put the kept time '
              'back (%s, as at T %s): skipping it would leave the time against the preview' % (tag, before['mt'], after['mt'], at_t['d']['mt']),
              before['mt'] != at_t['d']['mt'] and after['mt'] == at_t['d']['mt'], '')
        check('%s.settings_line: its preview line is "settings put back: ... its last-write time goes from ..." and never '
              '"already as it was"' % tag, len(ln) == 1 and ln[0].startswith('settings put back: ') and 'goes from' in ln[0],
              short)
    else:
        check('%s.already_line: renamed away and back (the same file): "already as it was", no "goes from"' % tag,
              len(ln) == 1 and ln[0].startswith('already as it was: ') and 'goes from' not in ln[0], short)
    v.pump(force=True)


for c in ('saved_again', 'there_and_back'):
    run(c, False)
    run(c, True)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
