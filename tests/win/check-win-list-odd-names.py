#!/usr/bin/env python3
"""Windows `sk list`: a file name with unusual characters is shown escaped, and the list does not stop when its output
goes to a file (two-account Windows 10 run, 1 Dec: names holding U+009B, U+0085, U+2028 and U+202E were shown raw, and
the administrator's `sk list > file` stopped with a UnicodeEncodeError under cp1252).

REAL: skd/win.py Cli.list, Cli's default say (say_out), shown_text.
STAND-IN: Windows (tests/win/check-win.py's Fake); the diary's lines are given; stdout is a cp1252 text stream over bytes,
as Python makes it when the output is sent to a file on a Western-European Windows.
Checks:
 list_to_cp1252_file_does_not_stop: Cli.list with the default say writes every line, exit 0, no error.
 odd_characters_escaped: none of the odd characters is written raw; each name shows \\uXXXX; one line per diary line.
 plain_names_unchanged: a name with only ordinary letters (accents included) is written as it is.
 CONTROL_print_stops: a raw name through plain print (the old default say) on the same stream raises
   UnicodeEncodeError.  On main, list_to_cp1252_file_does_not_stop and odd_characters_escaped fail.
Last line: "N ok, M FAIL".
"""
import importlib.util, io, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_win_list_odd_names_cw', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win = cw.win
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        detail = fn()
        print('ok   %s%s' % (name, (': ' + detail) if detail else ''), flush=True)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL %s: %s%s' % (name, '' if isinstance(e, AssertionError) else e.__class__.__name__ + ': ', e), flush=True)
        fail_n[0] += 1


ODD = ['\u009b', '\u0085', '\u2028', '\u202e', '\x1b', '\n']
NAMES = ['C:\\Users\\dev\\a%sb.txt' % c for c in ODD] + ['C:\\Users\\dev\\caf\u00e9.txt']
LINES = [{'n': i + 1, 't': 1764590000.0 + i, 'op': 'delete', 'path': p, 'kept': {'how': 'copy'}} for i, p in enumerate(NAMES)]


def run_list(say=None):
    plat, k, _cli, _root, _out, _vol = cw.mk('oddnames')
    k.diary.read = lambda: list(LINES)
    raw = io.BytesIO()
    w = io.TextIOWrapper(raw, encoding='cp1252', newline='\n')
    was = sys.stdout
    sys.stdout = w
    try:
        c = win.Cli(k) if say is None else win.Cli(k, say=say)
        rc = c.list()
        w.flush()
    finally:
        sys.stdout = was
    return rc, raw.getvalue().decode('cp1252')


R = {}


def t1():
    rc, text = run_list()
    R['text'] = text
    assert rc == 0, 'exit %r' % rc
    return '%d lines written' % len(text.splitlines())


def t2():
    text = R.get('text') or run_list()[1]
    lines = text.splitlines()
    assert len(lines) == len(LINES), '%d lines for %d diary lines' % (len(lines), len(LINES))
    body = text.replace('\n', '')               # the line ends are the list's own; the count above shows no name split a line
    for c in ODD:
        if c != '\n':
            assert c not in body, 'raw U+%04X written' % ord(c)
    for c, ln in zip(ODD, lines):
        assert '\\u%04x' % ord(c) in ln, 'no \\u%04x in %r' % (ord(c), ln)
    return ''


def t3():
    text = R.get('text') or run_list()[1]
    assert 'caf\u00e9.txt' in text, 'accented name changed'
    return ''


def t4():
    # The stand-in is real: the old default say, plain print of a raw name, stops on this stream.  (Cli.list on the
    # fix escapes names before say, so it cannot show this; on main t1 and t2 fail instead.)
    raw = io.BytesIO()
    w = io.TextIOWrapper(raw, encoding='cp1252', newline='\n')
    try:
        print(LINES[0]['path'], file=w)
        w.flush()
    except UnicodeEncodeError:
        return 'plain print of a raw name stops on a cp1252 file, as main did'
    raise AssertionError('plain print did not stop: the stand-in does not show the 1 Dec failure')


check('list_to_cp1252_file_does_not_stop', t1)
check('odd_characters_escaped', t2)
check('plain_names_unchanged', t3)
check('CONTROL_print_stops', t4)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
