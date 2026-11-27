#!/usr/bin/env python3
"""Item 14 (a stated limit): a GraphQL thing put back under a new id is said in plain words, with why, in the undo
reply. Checks the sentence and that gql_restore really uses it (AST), with a control."""
import ast, os, sys
R = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, R)
from skd import cloud as C
ok = bad = 0
def chk(name, cond, why=''):
    global ok, bad
    print(('ok    ' if cond else 'FAIL  ') + name + ('' if cond else '  ' + why)); ok += cond; bad += not cond
w = C.new_id_words(8, 6)
chk('new id said with the new and the old id and why', '8' in w and '6' in w and 'because the service gives a new id' in w
    and 'will not find it' in w, w)
chk('same id or unknown id: nothing said', C.new_id_words(6, 6) == '' and C.new_id_words(None, 6) == '' and C.new_id_words(7, None) == '')
src = open(os.path.join(R, 'skd', 'cloud.py')).read()
fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == 'gql_restore')
calls = {getattr(x.func, 'id', None) for x in ast.walk(fn) if isinstance(x, ast.Call)}
chk('gql_restore builds its reply with new_id_words', 'new_id_words' in calls)
old = lambda n, o: "" if n is None or o is None or str(n) == str(o) else " (it came back under a new id, %s; it was %s)" % (n, o)
chk('CONTROL: the old wording does not say why', 'because' not in old(8, 6))
words = ' '.join(open(os.path.join(R, p)).read() for p in ('README.md',))
chk('README limits say it', 'new id' in words and 'GraphQL' in words)
print('%d ok, %d FAIL' % (ok, bad)); sys.exit(1 if bad else 0)
