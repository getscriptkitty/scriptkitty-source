#!/usr/bin/env python3
"""The install page tells the truth about Windows (open-list row n27, examiner finding 8).

The page said "Neither is available yet" and "It has never run on a real Windows PC". Both were false once Windows ran on a
real Windows 11 VM (sandbox/winrec/README.md, runs 7 to 15). The unsigned Setup file also meets two Windows screens that the
page never explained. Run 16 saw them with a file that carried the web's mark: sandbox/winrec/run-16/n27-words.txt.

c_install_page_has_windows_steps:
  a) the two false lines are gone, and the Mac line stays honest (run in GitHub's cloud only, in-file edits not shown, not on a person's own Mac);
  b) a Windows section holds every sentence read off the real screens (SmartScreen, More info, Run anyway, the UAC question,
     the Setup pages), taken from the evidence file, not typed twice;
  c) it says what to click (More info, then Run anyway; Yes), where the cat shows up, how to remove it, how to check the SHA-256;
  d) every picture it shows exists, and the site's own fence (site/check.py) passes;
  e) no "watch" word, no em dash.
c_control_old_page_fails: the same check run on the old page (Windows section removed, the false Mac and Windows lines back) FAILS."""
import html
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
SITE = os.path.join(ROOT, 'site')
EVIDENCE = os.path.join(ROOT, 'sandbox', 'winrec', 'his-try-20261121', 'words.txt')   # run 16's file had been renamed by hand; this one kept its download name

OLD_MAC_WINDOWS = ('<section class="row"><div class="rh"><h2>Mac and Windows</h2></div><div class="rb">\n'
                   '<p>Neither is available yet, and both are coming.</p>\n<ul>\n'
                   '  <li><span class="tag t-no">Mac: built, not run</span> The code is written and passes 25 checks against a stand-in platform. It has never run on a real Mac.</li>\n'
                   '  <li><span class="tag t-no">Windows: built, not run</span> The code is written and passes 9 checks against a stand-in. It has never run on a real Windows PC.</li>\n'
                   '</ul>\n</div></section>\n')


def page_html():
    with open(os.path.join(SITE, 'install.html'), encoding='utf-8') as f:
        return f.read()


def plain(h):
    """What a person reads: tags gone, entities decoded, the <q> marks dropped, one space between words."""
    h = re.sub(r'(?s)<(script|style)\b.*?</\1>', ' ', h)
    h = re.sub(r'<[^>]+>', ' ', h)
    h = html.unescape(h).replace('’', "'")
    return re.sub(r'\s+', ' ', h)


def recorded_lines():
    """The sentences recorded on the real screens: plain lines of the evidence file's screen blocks, minus the notes."""
    out = []
    with open(EVIDENCE, encoding='utf-8') as f:
        text = f.read()
    for block in re.split(r'\n(?=\[)', text)[1:]:
        for ln in block.split('\n\n')[0].splitlines()[1:]:
            ln = ln.strip()
            if not ln or ln.startswith('(') or ln.startswith('Show more details') or 'To continue, enter' in ln:
                continue
            if ln in ('ScriptKitty Setup (title bar)', 'User Account Control'):
                continue
            out.append(ln)
    return out


def must(cond, msg):
    if not cond:
        raise AssertionError(msg)


def judge(h):
    """Raise AssertionError for the first thing the page gets wrong. h = the page's HTML."""
    t = plain(h)
    for bad in ('never run on a real Windows', 'Neither is available yet', 'Windows: built, not run', 'Mac and Windows'):
        must(bad not in t, 'the page still says %r' % bad)
    must(re.search(r'<h2>Windows</h2>', h), 'no Windows section (an h2 "Windows")')
    # real Mac runs 2-7 (21 Nov, GitHub's macOS 15): run in the cloud only, edits inside files not shown there, no person's Mac
    must('Mac: run in the cloud only' in t and "not run on a person's own Mac" in t and 'Edits made inside a file did not come back there' in t,
         'the Mac status is not kept honest (run in the cloud only, in-file edits not shown, not on a person\'s own Mac)')
    lines = recorded_lines()
    must(len(lines) >= 12, 'the evidence file gave only %d recorded lines: %s' % (len(lines), EVIDENCE))
    missing = [ln for ln in lines if ln not in t]
    must(not missing, 'words seen on the real screen are not on the page: %s' % missing[:4])
    for need, why in (('More info', 'the More info click'), ('Run anyway', 'the Run anyway click'), ("Don't run", "the Don't run choice"),
                      ('Windows protected your PC', 'the SmartScreen title'), ('Unknown publisher', 'the SmartScreen publisher'),
                      ('Do you want to allow this app from an unknown publisher to make changes to your device?', 'the UAC question'),
                      ('Yes', 'the UAC Yes step'), ('Install', 'the Install click'), ('Finish', 'the Finish click'),
                      ('Uninstall', 'the removal step'), ('Installed apps', 'where Windows lists it for removal'),
                      ('notification area', 'where ScriptKitty shows up'), ('Start menu', 'where ScriptKitty shows up (Start menu)'),
                      ('Get-FileHash', 'the SHA-256 check'), ('SHA-256', 'the SHA-256 check'), ('not signed', 'that the file is not signed yet')):
        must(need in t, 'the page lacks %s (%r)' % (why, need))
    must(re.search(r'[0-9.]+ MB', t), 'the page does not say the size of the .exe')
    # the hand rehearsal (21 Nov): the real file name carries the version; a page naming only ScriptKitty-Setup.exe told people
    # to click Don't run on the real file
    must('ScriptKitty-Setup.exe' not in t, 'the page names the Setup file without its version (ScriptKitty-Setup.exe)')
    must('ScriptKitty-Setup-*.exe' in t, 'the SHA-256 line does not match the versioned file name')
    must('That case was not tried' not in t, 'the page still says the administrator case was not tried (seen 21 Nov)')
    must(re.search(r'(?i)\bwatch', t) is None, 'the word "watch" is on the page')
    must('—' not in h and '&mdash;' not in h, 'an em dash is on the page')
    # More info comes before Run anyway, and the UAC step after both
    i1, i2, i3 = t.index('More info'), t.index('Run anyway'), t.index('Do you want to allow this app')
    must(i1 < i2 < i3, 'the steps are not in the order Windows shows them (More info, Run anyway, UAC)')


def c_install_page_has_windows_steps():
    h = page_html()
    judge(h)
    for src in re.findall(r'<img[^>]+src="(img/win-[^"]+)"', h):
        must(os.path.isfile(os.path.join(SITE, src)), 'picture missing: %s' % src)
    must(len(re.findall(r'<img[^>]+src="img/win-', h)) >= 3, 'fewer than three Windows pictures (SmartScreen twice, UAC)')
    r = subprocess.run([sys.executable, os.path.join(SITE, 'check.py')], capture_output=True, text=True)
    must(r.returncode == 0, "site/check.py failed: %s" % (r.stdout + r.stderr)[-200:])


def c_control_old_page_fails():
    """The old page: the Windows sections are cut out and the two false lines are back. judge() must refuse it."""
    h = page_html()
    h = re.sub(r'(?s)<section class="row"><div class="rh"><h2>Windows[^<]*</h2>.*?</section>\n', '', h)
    h = re.sub(r'(?s)<section class="row"><div class="rh"><h2>Mac</h2>.*?</section>\n', OLD_MAC_WINDOWS, h)
    try:
        judge(h)
    except AssertionError as e:
        print('      control (the old page) failed as it should: %s' % str(e)[:140])
        return
    raise AssertionError('CONTROL: the old page passed')


def c_control_missing_screen_word_fails():
    """A page that drops one recorded SmartScreen word fails: 'Run anyway' removed from the Windows steps."""
    h = page_html().replace('Run anyway', 'Continue')
    try:
        judge(h)
    except AssertionError as e:
        print('      control (a changed SmartScreen word) failed as it should: %s' % str(e)[:140])
        return
    raise AssertionError('CONTROL: a page without "Run anyway" passed')


CHECKS = [('n27: the install page has no false Windows lines, has the SmartScreen, More info, Run anyway, UAC and Setup words seen on a real Windows 11 (run 16), the removal and the SHA-256 steps, and keeps the Mac honest',
           c_install_page_has_windows_steps),
          ('CONTROL: the old page (false lines, no Windows steps) fails the same judge', c_control_old_page_fails),
          ('CONTROL: a page with a SmartScreen word changed fails the same judge', c_control_missing_screen_word_fails)]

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
