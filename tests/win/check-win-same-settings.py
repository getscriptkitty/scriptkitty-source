#!/usr/bin/env python3
"""Windows engine: the preview's "already as it was" and what the go-back does to the file's last-write time
(row 13; a checker on 52b1765, round 6).

The preview (Cli.dry_plan) called a place "already as it was" when it held the bytes it would be put back with: it compared
size (stat_file()[1]) and SHA-256 only.  The go-back puts the kept version's own file in the place (a hard link, or a copy
that keeps the last-write time: copy2 on the plain platform, the held-folder copy's times() in the window) and renames it
over the place.  So where the place is ANOTHER file with the same bytes (a program saved it again: a new file renamed over
it), the go-back changes its last-write time back to the kept one's while the preview said only "its bytes do not change".

Measured on the Pi first, on the parent 7c929b9 (tests/same-settings-control-20261123.txt, WINDOWS PARENT section): case
saved_again (d.txt last written an hour before T; after T a program writes d.txt.tmp with the very same bytes and renames
it over d.txt): `sk back T --dry-run` said "already as it was: d.txt (...)", the window "1 place as it is now", and the
go-back set d.txt's last-write time back by an hour.  Now: "settings put back: d.txt (SHA-256 ..., the bytes of its kept
version, which it already holds; the kept version is put in its place: its bytes do not change, its last-write time goes
from <now> to <then>)", and the window counts "1 file whose bytes stay and whose settings are put back".  Case
there_and_back (renamed away and back: the same file as its kept version) still says "already as it was" and the go-back
leaves its time.  What is put back does not change (the STATE lines, the same on the parent).

REAL: skd/win.py (Keeper, Views, Cli: back_to, _plan, dry_plan, _say_dry, _run), ui/server.py, ui/engine.py, ui/words.py.
STAND-IN: Windows itself (tests/win/check-win-ui.py's UiFake on Linux: os.link, os.replace, shutil.copy2).
NOT compared and NOT said (not known on the Pi): the read-only and hidden attributes and who may open the file (its owner
and access list) on a real NTFS; they come with the kept version's file too where it is a link, and a copy made by the
window's held-folder path is a new file.
CONTROL: the parent 7c929b9 fails saved_again's preview and window checks (tests/same-settings-control-20261123.txt)."""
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
    return {'ino': st.st_ino, 'mt': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime_ns / 1e9)),
            'sha': hashlib.sha256(open(p, 'rb').read()).hexdigest()}


def run(case):
    plat, k, v, cli, pa, pb, folder = mk('samesettings-' + case)
    docs = os.path.join(pa, 'docs')
    d, a = os.path.join(docs, 'd.txt'), os.path.join(docs, 'a.txt')
    cw.wr(d, b'D0' * 40)
    old = time.time() - 3600
    os.utime(d, (old, old))                 # last written an hour ago
    cw.wr(a, b'A0' * 50)
    k.scan()
    k.tick()
    at_t = state(d)
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    if case == 'saved_again':
        tmp = d + '.tmp'
        cw.wr(tmp, b'D0' * 40)              # the very same bytes, a new file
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
    out = []
    win.Cli(k, say=out.append).back_to(T0, dry=True)
    tok = next((ln.split('--as-tried ', 1)[1].strip() for ln in out if '--as-tried ' in ln), None)
    print('---- WIN %s: sk back T --dry-run' % case)
    print('\n'.join(x.replace(docs + os.sep, '') for x in out if '--as-tried' not in x))
    app = server.App(os.path.join(ui.ROOT, 'ui', 'web'))
    with Service(v):
        pv = via_engine(folder, lambda: app.preview(T0))
    said = ' '.join(str(s.get('text')) for s in ((pv.get('preview') or {}).get('sentences') or []))
    print('window preview: ' + said)
    before = state(d)
    said2 = []
    rc = win.Cli(k, say=said2.append).back_to(T0, promise=tok)
    print('---- WIN %s: sk back T --as-tried <promise> (rc %s)' % (case, rc))
    print('\n'.join(x.replace(docs + os.sep, '') for x in said2))
    after = state(d)
    print('STATE %s: at T %s; before the go-back %s; after it %s' % (
        case, dict(at_t, sha=at_t['sha'][:12]), dict(before, sha=before['sha'][:12]), dict(after, sha=after['sha'][:12])))
    ln = [x for x in out if x.split(': ', 1)[-1].startswith(d + ' ')]
    ln = ln[0] if len(ln) == 1 else '(%d lines for it)' % len(ln)
    short = ln.replace(docs + os.sep, '')
    check('%s.bytes_kept: d.txt\'s SHA-256 before and after the go-back is its SHA-256 at T' % case,
          before['sha'] == after['sha'] == at_t['sha'], '')
    if before['mt'] != after['mt']:
        want = 'its last-write time goes from %s to %s' % (before['mt'], after['mt'])
        check('%s.preview_names_the_time: the go-back moved its last-write time, so "settings put back" with "%s"' % (case, want),
              ln.startswith('settings put back: ' + d) and want in ln, short)
        check('%s.window_counts_it: "1 file whose bytes stay and whose settings are put back"' % case,
              '1 file whose bytes stay and whose settings are put back' in said and 'as it is now' not in said, said[:300])
    else:
        check('%s.preview_already: its time and bytes stay, so "already as it was" and no "goes from"' % case,
              ln.startswith('already as it was: ' + d) and 'goes from' not in ln, short)
        check('%s.window_counts_it: "1 place as it is now"' % case, '1 place as it is now' in said, said[:300])
    check('%s.promise_kept: no NOT AS PREVIEWED' % case, bool(tok) and not any('NOT AS PREVIEWED' in x for x in said2),
          'rc=%s' % rc)
    v.pump(force=True)


for c in ('saved_again', 'there_and_back'):
    run(c)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
