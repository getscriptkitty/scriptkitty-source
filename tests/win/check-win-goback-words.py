#!/usr/bin/env python3
"""The words of a window go-back that lost nothing (real run 7 case 3, sandbox/winrec/README.md finding 73).

On the real screen (run-7/shots/c3-result-4s.png) the result of a go-back that put back gone1.txt and left new1.txt read
"Read the lines below: something was left alone or needs a second step." under an amber head, and then the raw text
"system_left: 9". Nothing was lost. Cause: the Windows engine's reply key `system_left` (skd/win.py Views.back_ask) was
not one ui/words.py knew, so report() showed it as given ("also said") and an "also said" made the outcome
back_with_notes with the warning verdict; notes.js drew every back_with_notes amber.

a) The reply of a real window go-back over the fake (a deleted file of hers, a new file of hers, three of Windows' own
   files changed): its words name no reply key (`system_left` or any other), carry no warning verdict, and say the
   system files in plain words; notes.js (run in node with a small page stand-in) draws the head calm, not amber.
b) A loss still warns: a not_restored row keeps "Not everything is back" and the amber head.
c) CONTROL: words.py without the fix (system_left unknown, the old _settle) fails a)."""
import importlib.util
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rd = load('check_win_real_diary', os.path.join(HERE, 'check-win-real-diary.py'))
win, words, server, cw, need, Service, via_engine, ev = rd.win, rd.words, rd.server, rd.cw, rd.need, rd.Service, rd.via_engine, rd.ev

# every key an engine reply can carry, Windows or Linux: none may reach a sentence a person reads
RAW_KEYS = sorted(words.KNOWN_REPLY_KEYS | {'system_left', 'not_restored', 'left_out', 'also_said', 'outcome'})


def texts(o):
    """Every sentence in a words.report result (S(...) dicts and strings), as a person could read it."""
    out = []
    if isinstance(o, dict):
        if isinstance(o.get('text'), str):
            out.append(o['text'])
        for k, v in o.items():
            if k not in ('from', 'raw', 'request', 'names', 'kind', 'outcome'):
                out += texts(v)
    elif isinstance(o, list):
        for v in o:
            out += texts(v)
    return out


def real_goback():
    """A window go-back over: her docs\\a.txt deleted, her new file made, three of Windows' own files changed. -> words, raw"""
    plat, k, v, pa, folder, a, sysf, ben, T0 = rd.system_world('gobackwords')
    new = os.path.join(pa, 'docs', 'new1.txt')
    cw.wr(new, b'new')
    ev(plat, k, (win.ADDED, new))
    v.pump(force=True)
    app = server.App(os.path.join(ROOT, 'ui', 'web'))
    with Service(v) as svc:
        res = via_engine(folder, lambda: app.back(t=T0, raw=True))
    need(svc.err is None, 'service raised %r' % svc.err)
    raw = res.get('raw', {}).get('back') or {}
    need(raw.get('restored') == 1 and raw.get('system_left', 0) >= 2 and not raw.get('not_restored'),
         'the go-back is not the run 7 shape (1 back, Windows\' files left, nothing lost): %s'
         % {x: y for x, y in raw.items() if x != 'steps'})
    need(cw.rd(new) == b'new', 'the new file was taken away')
    return res, raw


def node_tone(rep):
    """notes.js renderResult on `rep`, with a small stand-in for the page: -> (panel class, every text drawn)."""
    src = open(os.path.join(ROOT, 'ui', 'web', 'notes.js'), encoding='utf-8').read()
    m = re.search(r'\n  function renderResult\(box, id\) \{.*?\n  \}\n', src, re.S)
    need(m, 'notes.js: renderResult not found')
    js = r'''
function el(tag, cls, text) { return {tag: tag, className: cls || "", text: text || "", kids: [], appendChild: function (c) { this.kids.push(c); }}; }
function clear(n) { n.kids = []; }
function isArr(x) { return Object.prototype.toString.call(x) === "[object Array]"; }
function sayOf(x) { if (typeof x === "string") { return x; } if (x && typeof x.text === "string") { return x.text; } return ""; }
function button(label) { return el("button", "", label); }
function post() { return {then: function () {}}; }
function loadChanges() {}
var NO_SERVER = "x";
var results = {1: {rep: JSON.parse(process.argv[1])}};
''' + m.group(0) + r'''
var box = el("div"); renderResult(box, 1);
var all = []; (function walk(n) { if (n.text) { all.push(n.text); } n.kids.forEach(walk); })(box);
console.log(JSON.stringify({cls: box.kids[0].className, texts: all}));
'''
    p = subprocess.run(['node', '-e', js, json.dumps(rep)], capture_output=True, text=True, timeout=60)
    need(p.returncode == 0, 'node: %s' % p.stderr[-400:])
    o = json.loads(p.stdout)
    return o['cls'], o['texts']


def judge(rep, drawn_cls, drawn):
    said = texts(rep) + drawn
    for t in said:
        for key in RAW_KEYS:
            pat = r'\b%s\b' % re.escape(key) if '_' in key else r'\b%s\b\s*:' % re.escape(key)   # "system_left" anywhere, "left:" as a label
            need(not re.search(pat, t), 'a raw reply key (%s) reaches the person: %r' % (key, t))
    need('system_left' not in ' '.join(said), 'system_left reaches the person: %r' % said)
    need(not rep.get('also_said'), 'shown as given: %r' % rep.get('also_said'))
    need(not rep.get('verdict') and not any('Read the lines below' in t for t in said),
         'a warning over a go-back that lost nothing: %r' % (rep.get('verdict'),))
    need(rep.get('nothing_lost') is True, 'words do not say nothing was lost: %r' % rep.get('outcome'))
    need('bad' not in drawn_cls.split() and 'good' in drawn_cls.split(), 'notes.js draws it as %r' % drawn_cls)
    need(any("of Windows' own files" in t and 'not your work' in t for t in said), 'the system files are not said plainly: %r' % said)
    need(any('new1.txt' in t for t in said), 'the new file left as it is is not said: %r' % said)
    need(not any('watch' in t.lower() for t in said), 'a forbidden word: %r' % said)


def c_goback_nothing_lost_reads_calm():
    res, raw = real_goback()
    rep = words.report(raw, 'back', before_mark=res.get('before', {}).get('mark'))
    cls, drawn = node_tone(rep)
    judge(rep, cls, drawn)
    cls2, drawn2 = node_tone(res)            # what the server really hands the window
    judge(res, cls2, drawn2)


def c_a_loss_still_warns():
    r = {'ok': False, 'restored': 1, 'system_left': 3,
         'not_restored': [{'path': 'C:\\Users\\dev\\c3\\gone2.txt', 'why': 'no old version was kept'}]}
    rep = words.report(r, 'back')
    cls, drawn = node_tone(rep)
    need(rep['outcome'] == 'partly' and 'Not everything is back' in ' '.join(texts(rep)), 'loss not said: %r' % rep)
    need('bad' in cls.split(), 'a loss is drawn calm: %r' % cls)
    need('system_left' not in ' '.join(texts(rep) + drawn), 'system_left in a partly result')


def c_control_old_words_fail():
    """CONTROL: words.py as it was (system_left unknown, back_with_notes always warned) fails the check above."""
    old_keys, old_settle = words.KNOWN_REPLY_KEYS, words._settle

    def settle(out):
        if out.get("outcome") in ("all_back", "nothing") and (
                out.get("left_alone") or out.get("say") or out.get("sudo") or out.get("also_said") or out.get("left_out")):
            out["outcome"] = "back_with_notes"
        out["looks_complete"] = out.get("outcome") == "all_back"
        if out.get("outcome") == "partly":
            out["verdict"] = words.S("Not everything is back. What was left out is listed here.", "ok", "not_restored")
        elif out.get("outcome") == "back_with_notes":
            out["verdict"] = words.S("Read the lines below: something was left alone or needs a second step.", "say", "left")
        return out
    for name, keys in (('old words', old_keys - {'system_left'}), ('old warning only', old_keys)):
        words.KNOWN_REPLY_KEYS, words._settle = keys, settle
        try:
            c_goback_nothing_lost_reads_calm()
        except AssertionError as e:
            print('      control (%s) failed as it should: %s' % (name, str(e)[:160]))
            continue
        finally:
            words.KNOWN_REPLY_KEYS, words._settle = old_keys, old_settle
        raise AssertionError('CONTROL: %s passed' % name)


CHECKS = [('run 7 finding 73: a window go-back that lost nothing names no reply key (system_left), has no warning, and notes.js draws it calm', c_goback_nothing_lost_reads_calm),
          ('run 7 finding 73: a go-back that did lose a file still says "Not everything is back" and is drawn amber', c_a_loss_still_warns),
          ('CONTROL: words.py before the fix fails the first check', c_control_old_words_fail)]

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
