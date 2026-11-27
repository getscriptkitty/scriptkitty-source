#!/usr/bin/env python3
"""The notebook shows a new line by itself (Windows run 24, README finding 190: after the notebook's Undo of
keep.txt and its answer was closed, the second wreck's lines did not show until F5; at 22:42 the keep.txt line still
said "31 s ago"; shot 25 after F5).

Measured in ui/web/notes.js at 94c90fe: the notebook asks api/state when it opens (init), after an Undo, a go-back or a
take-back answers (loadChanges in their .then), and on "Look again". No timer, no other read: closing an answer
(Close) only clears the panel. ui/server.py's api/state carries poll_seconds (POLL_SECONDS, 2) and notes.js never read
it (the room, ui/web/room.js, asks api/room every 2000 ms by setInterval). So the answer to "how often" was: never by
itself.

The fix (notes.js every()): every poll_seconds (2 s) it asks api/state, and draws again when the list changed (or
every 30 s to move the times on); not over an open preview or What changed panel, an undo on its way, a mouse press
held down or a hidden page; closing an answer reads at once. The bound checked here: a new line shows within
BOUND seconds (poll_seconds 2 + 3 s for api/state over the stand-in engine and the drawing), with nothing open.

REAL: ui/server.py (App, its api/state), ui/words.py, ui/web/notes.js and notes.html in a headless Chromium (the room_smoke
way: ui/dev/cdp.py). STAND-IN: the engine (ui/dev/fake_engine.py on the notebook scenario; a later-NAME.json in its
folder is a new line written down while the page is open).
Checks:
 new_line_after_close: Undo on a line, its answer comes, Close; then a new line is written: it shows within BOUND
   (the run 24 order).
 new_line_idle: the page opened and left alone; a new line shows within BOUND.
 open_panel_kept: with What changed open on a line, a new line written: the panel is not drawn over for 6 s (the same
   node, still open); once it is closed the new line shows within BOUND.
 open_fold_kept: the quiet fold opened by the person; a new line shows within BOUND and the fold is still open.
 asks_calmly: left alone for 10 s, the page asks list at most 6 times (one api/state each poll_seconds, no storm).
Usage: check-win-notebook-fresh.py [UI]   UI: the ui/ folder whose server.py, words.py and web/ are under test (default:
this tree's; the control runs it on a parent's). The stand-in engine and the browser driver are always this tree's."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
DEV = os.path.join(ROOT, 'ui', 'dev')
UI = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, 'ui')
sys.path.insert(0, DEV)
import leash  # noqa: E402
import cdp    # noqa: E402
sys.path.insert(0, UI)          # server, words, moments: the code under test, before this tree's
import server  # noqa: E402

BOUND = 5.0
ok_n, fail_n = [0], [0]


def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ') + name + ((': ' + detail) if detail else ''), flush=True)
    (ok_n if ok else fail_n)[0] += 1


def line(gid, name):
    """A new line of the person's: one file deleted just now (a major line, drawn on its own, not folded)."""
    return {"id": gid, "t0": -1, "t1": 0, "who": {"comm": "rm", "argv": ["rm", name]}, "by": ["rm"],
            "counts": {"delete": 1}, "bytes": 900, "where": "/home/sam/shop", "paths": ["/home/sam/shop/" + name], "n": 1,
            "destructive": True, "lost": 0, "undone": False, "by_sk": False}


def main():
    work = tempfile.mkdtemp(prefix='sk-fresh-')
    scn = os.path.join(work, 'scn')
    shutil.copytree(os.path.join(DEV, 'scenarios', 'notebook'), scn)
    sock = os.path.join(work, 'sk.sock')
    log = os.path.join(work, 'requests.log')
    os.environ.update({'SK_SOCK': sock, 'XDG_RUNTIME_DIR': work, 'XDG_STATE_HOME': work})
    os.makedirs(os.path.join(work, 'scriptkitty'), exist_ok=True)
    open(os.path.join(work, 'scriptkitty', 'first-minute-seen'), 'a').close()
    eng = leash.popen([sys.executable, os.path.join(DEV, 'fake_engine.py'), '--sock', sock, '--scenario', scn,
                       '--delay', '0.05', '--log', log], stdin=subprocess.DEVNULL)
    httpd = None
    try:
        end = time.time() + 10
        while not os.path.exists(sock):
            if time.time() > end:
                raise SystemExit('the stand-in engine did not start')
            time.sleep(0.05)
        httpd, app, url = server.serve(0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        print('      code under test: %s (server.py %s)' % (UI, os.path.abspath(server.__file__)), flush=True)

        def write_line(gid, name):
            tmp = os.path.join(scn, '.later-%d.tmp' % gid)
            with open(tmp, 'w') as f:
                json.dump({"groups": [line(gid, name)]}, f)
            os.replace(tmp, os.path.join(scn, 'later-%d.json' % gid))
            return time.time()

        def lists():
            try:
                return sum(1 for x in open(log).read().splitlines() if x.strip() and json.loads(x).get('cmd') == 'list')
            except OSError:
                return 0

        with cdp.Browser(os.path.join(work, 'b')) as b:
            b.send('Emulation.setDeviceMetricsOverride', {'width': 1280, 'height': 900, 'deviceScaleFactor': 1, 'mobile': False})
            b.navigate(url + 'notes.html')
            has = "!!document.querySelector('.entry[data-id=\"%d\"]')"

            def shows(gid, t0, limit=BOUND + 5):
                got = b.wait_for(has % gid, limit, 0.1)
                return got, time.time() - t0

            started = b.wait_for("document.querySelectorAll('.entry').length>=6", 15)
            check('page_opens: the notebook draws its lines', bool(started),
                  '%s entries' % b.evaluate("document.querySelectorAll('.entry').length"))

            # 1. the run 24 order: Undo, its answer, Close, then a new line
            b.evaluate("document.querySelector('[data-id=\"2001\"] button.primary').click()")
            answered = b.wait_for("/Put back/.test((document.querySelector('[data-id=\"2001\"] .result .head')||{}).textContent||'')", 15)
            b.evaluate("[...document.querySelectorAll('[data-id=\"2001\"] .result button')].filter(x=>x.textContent==='Close')[0].click()")
            closed = b.evaluate("!document.querySelector('[data-id=\"2001\"] .result').firstChild")
            got, took = shows(3001, write_line(3001, 'after-close.txt'))
            check('new_line_after_close: Undo, its answer, Close, then a new line: it shows within %.0f s' % BOUND,
                  bool(answered and closed and got and took <= BOUND),
                  'answer %s, closed %s, new line shown %s after %.1f s' % (bool(answered), closed, bool(got), took))

            # 2. left alone
            b.pump(1.0)
            got, took = shows(3002, write_line(3002, 'idle.txt'))
            check('new_line_idle: the page left alone, a new line shows within %.0f s' % BOUND, bool(got and took <= BOUND),
                  'shown %s after %.1f s' % (bool(got), took))

            # 3. an open What changed panel is not drawn over; closed, the new line comes
            b.evaluate("window.__sub = document.querySelector('[data-id=\"2001\"] .sub');"
                       "[...document.querySelectorAll('[data-id=\"2001\"] .acts button')].filter(x=>x.textContent==='What changed')[0].click()")
            opened = b.wait_for("!!window.__sub.firstChild", 10)
            t3 = write_line(3003, 'while-open.txt')
            b.pump(6.0)
            kept = b.evaluate("document.contains(window.__sub) && !!window.__sub.firstChild")
            early = b.evaluate(has % 3003)
            b.evaluate("[...window.__sub.parentNode.querySelectorAll('.acts button')].filter(x=>x.textContent==='What changed')[0].click()")
            t3c = time.time()
            got, took = shows(3003, t3c)
            check('open_panel_kept: What changed open, a new line written: the panel stays 6 s, then closed the line '
                  'shows within %.0f s' % BOUND, bool(opened and kept and not early and got and took <= BOUND),
                  'panel opened %s, still there after 6 s %s, drawn while open %s, shown %s %.1f s after the close '
                  '(%.1f s after it was written)' % (bool(opened), kept, early, bool(got), took, time.time() - t3))

            # 4. a fold the person opened stays open
            b.evaluate("document.querySelector('details.quiet').open = true")
            got, took = shows(3004, write_line(3004, 'fold.txt'))
            still = b.evaluate("(document.querySelector('details.quiet')||{}).open === true")
            check('open_fold_kept: the quiet fold opened, a new line shows within %.0f s and the fold stays open' % BOUND,
                  bool(got and took <= BOUND and still), 'shown %s after %.1f s, fold open %s' % (bool(got), took, still))

            # 5. calm: one read each poll_seconds
            n0 = lists()
            b.pump(10.0)
            n = lists() - n0
            check('asks_calmly: left alone 10 s, the page asks list at most 6 times', n <= 6, '%d list asks in 10 s' % n)
            check('console_clean: no error in the page\'s console', not b.console, str([str(x)[:160] for x in b.console]))
    finally:
        if httpd:
            try:
                httpd.shutdown()
            except Exception:
                pass
        eng.terminate()
        try:
            eng.wait(5)
        except Exception:
            eng.kill()
        shutil.rmtree(work, ignore_errors=True)
    print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
    sys.exit(1 if fail_n[0] else 0)


if __name__ == '__main__':
    main()
