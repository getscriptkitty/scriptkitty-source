#!/usr/bin/env python3
"""Row m4: a way into the Mac that Gatekeeper never blocks, and the pages that lead with it.

Gatekeeper refuses the downloaded unsigned .pkg ("Not Opened"; real Mac runs 4, 7, 11). A Developer ID is a purchase, which
is the owner's choice and is not made here. What code can do: macOS judges only files that carry com.apple.quarantine, which a
browser sets and curl in Terminal does not, so the one-line install (packaging/install-mac.sh) is the Mac's first way in.

Real: site/install.html, README.md, the Installer welcome page text in packaging/mac-pkg/build.sh, and the pins in
packaging/install-mac.sh (the launcher's SHA-256 against the committed file; the two Pythons' against the cached tarballs).
NOT shown here: that macOS lets the one-liner through (tests/mac/real/real-wayin.sh on GitHub's Mac does that).
The install script's own strip of the mark is checked in tests/install/check-installers.sh (with controls).

c_install_page_leads_with_the_one_liner: the Mac section shows the exact line, before any word of the .pkg, "Not Opened" or
  Open Anyway; says why (the mark; browser versus curl); says there is no address yet; keeps the "Not Opened" way past for a .pkg
  that was handed over; does not say it ran on a person's own Mac.
c_readme_leads_with_it, c_welcome_names_it: the same for the README and for the .pkg's welcome page.
the fold: the welcome page shows the whole one-liner without scrolling, by a layout model calibrated on the
  run-14 screenshot (shot-wayin-without-mark.png: the line was below the fold); the model is checked against that shot,
  and the page with the paragraph last (as then) FAILs the judge. SUBSTITUTED: a model of Installer's text box, not a
  rendering; the real check is a new screenshot on a Mac.
c_pins_match: LAUNCHSHA is the SHA-256 of packaging/mac-launcher/ScriptKitty; PYSHA of each arch is the SHA-256 of the cached tarball.
c_control_*: the same judges run on pages with the one-liner taken out (or moved below the "Not Opened" paragraph) and on an
  install-mac.sh with a wrong pin FAIL."""
import glob
import hashlib
import html
import os
import re
import sys

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
RELEASE = 'https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download'
LINE = 'curl -fsSL %s/install-mac.sh | sudo bash' % RELEASE


def read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def plain(h):
    h = re.sub(r'(?s)<(script|style)\b.*?</\1>', ' ', h)
    h = re.sub(r'<[^>]+>', ' ', h)
    return re.sub(r'\s+', ' ', html.unescape(h).replace('’', "'"))


def must(cond, msg):
    if not cond:
        raise AssertionError(msg)


def mac_section(h):
    i = h.find('<h2>Mac</h2>')
    must(i >= 0, 'no Mac section')
    j = h.find('</section>', i)
    return h[i:j]


def judge_page(h):
    sec = mac_section(h)
    # the line must be a code block a person can copy: entities decoded it reads exactly LINE
    blocks = [html.unescape(m) for m in re.findall(r'(?s)<pre><code>(.*?)</code></pre>', sec)]
    must(any(b.strip() == LINE for b in blocks), 'the Mac section has no code block holding exactly: ' + LINE)
    t = plain(sec)
    k = t.find(LINE)
    must(k >= 0, 'the line is not in the Mac section text')
    for later in ('.pkg', 'Not Opened', 'Open Anyway', 'Privacy & Security', 'Gatekeeper'):
        j = t.find(later)
        must(j < 0 or k < j, 'the one-liner comes after %r: the Mac section does not lead with it' % later)
    must('Terminal' in t[:k + 200], 'the line is not introduced as a Terminal step')
    must('curl' in t and 'mark' in t and 'browser' in t, 'it does not say why (a browser puts the mark, curl does not)')
    must('newest release' in t and 'SHA256SUMS' in t, 'it does not say where the file comes from (the newest release) and where its SHA-256 is')
    must('If you were given the .pkg' in t and 'Open Anyway' in t and 'not been seen working' in t,
         'the way past "Not Opened" for a .pkg (Open Anyway, unseen) is not kept')
    must("not run on a person's own Mac" in t, "it no longer says the Mac version has not run on a person's own Mac")


def judge_readme(r):
    i = r.find('## Install on a Mac: Terminal first')
    must(i >= 0, 'README has no "Install on a Mac: Terminal first" section')
    sec = r[i:r.find('\n## ', i + 5)]
    must(LINE in sec, 'README section lacks the line')
    must('com.apple.quarantine' in sec and 'curl' in sec and 'Not Opened' in sec, 'README does not say why')
    must('has not been measured' in sec, "README claims something about a person's own Mac")


def welcome_text(b):
    m = re.search(r'(?s)welcome\.html" <<HTML\n(.*?)\nHTML\n', b)
    must(m, 'no welcome.html heredoc in build.sh')
    return plain(m.group(1))


def judge_welcome(w):
    must('not signed' in w and 'Open Anyway' in w, 'the welcome page lost the Not Opened words')
    k = w.find('curl -fsSL <address>/install-mac.sh | sudo bash')
    must(k >= 0, 'the welcome page does not name the Terminal line')
    must('never meets' in w and 'Not Opened' in w and 'mark' in w, 'it does not say the line is the way that avoids "Not Opened", and why')


# Installer's welcome page, as the run-14 screenshot shows it (tests/mac/real-runs/run-14/shot-wayin-without-mark.png, read:
# macOS 15.8.2, the window Installer opens): the heading's line at y 197, a paragraph's first line 28 px below the heading,
# its lines 18.9 px apart, 31.5 px from a paragraph's last line to the next one's first (read off the shot: 225, 243, 262,
# 281, 300, 319, then 351), and the last line seen without
# scrolling at y 490 (the box ends at about 500). Line breaks: about 62 characters of the 13 px text (the shot's first
# paragraph breaks into 6 lines, its "not signed" paragraph into 4); Menlo 12 px in <code> is counted 1.2 a character.
FOLD_Y, WRAP = 492, 62


def welcome_html(b):
    m = re.search(r'(?s)welcome\.html" <<HTML\n(.*?)\nHTML\n', b)
    must(m, 'no welcome.html heredoc in build.sh')
    return m.group(1)


def welcome_lines(h):
    """[(y, text of the line)] as the welcome page lays out in Installer's box (the model above)"""
    out, y = [], None
    for tag, body in re.findall(r'(?s)<(h2|p)>(.*?)</\1>', h):
        if tag == 'h2':
            y = 197
            out.append((y, plain(body).strip()))
            continue
        y = (y + 28) if len(out) == 1 else (y + 31.5)
        words = []
        for part in re.split(r'(?s)(<code>.*?</code>)', body):
            w = 1.2 if part.startswith('<code>') else 1.0
            words += [(t, w) for t in plain(part).split()]
        line, width = [], 0.0
        for t, w in words:
            add = len(t) * w + (1 if line else 0)
            if line and width + add > WRAP:
                out.append((y, ' '.join(line)))
                y += 18.9
                line, width = [], 0.0
                add = len(t) * w
            line.append(t)
            width += add
        if line:
            out.append((y, ' '.join(line)))
    return out


def judge_welcome_fold(h):
    """the whole one-liner is on lines Installer shows without scrolling"""
    lines = welcome_lines(h)
    last = [y for y, t in lines if 'bash' in t and any('curl' in t2 for y2, t2 in lines if y2 <= y)]
    must(last, 'the one-liner is not on the welcome page')
    must(last[0] <= FOLD_Y, 'the one-liner ends at y %.0f, below what Installer shows without scrolling (%d)' % (last[0], FOLD_Y))


def judge_fold_model(h):
    """the model reproduces the run-14 shot of the page as it was then: 6 lines, 2, 1, 4, the last of them
    ("until it is signed.") at y 490, and the one-liner's paragraph after it, below the fold"""
    lines = welcome_lines(h)
    ys = [y for y, t in lines]
    must(len(lines) >= 15, 'too few lines: %r' % lines)
    seen = [t for y, t in lines if y <= FOLD_Y]
    must(seen[-1].endswith('until it is signed.') and round(ys[len(seen) - 1]) == 490, 'the last line seen is not "...until it is signed." at 490: %r' % lines[:len(seen) + 1])
    must(any('curl' in t for y, t in lines if y > FOLD_Y), 'the one-liner is not below the fold in the page as it was')


def run14_page(build):
    """the welcome page as run 14 showed it: the one-liner paragraph last"""
    h = welcome_html(build)
    m = re.search(r'(?s)<p>A way that never meets.*?</p>\n?', h)
    must(m, 'no one-liner paragraph to move')
    return h.replace(m.group(0), '').replace('</body>', m.group(0).rstrip('\n') + '</body>')


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def judge_pins(script_text, launcher_path, cache):
    pins = dict(re.findall(r'^(LAUNCHSHA)=([0-9a-f]{64})\s*$', script_text, re.M))
    must('LAUNCHSHA' in pins, 'install-mac.sh has no 64-hex LAUNCHSHA')
    must(pins['LAUNCHSHA'] == sha(launcher_path), 'LAUNCHSHA %s... is not the SHA-256 of %s (%s...)' % (pins['LAUNCHSHA'][:12], launcher_path, sha(launcher_path)[:12]))
    tag = re.search(r'^PYTAG=(\d+)', script_text, re.M).group(1)
    ver = re.search(r'^PYVER=([\d.]+)', script_text, re.M).group(1)
    for arch, pat in (('aarch64', r'aarch64\)\s+PYSHA=([0-9a-f]{64})'), ('x86_64', r'x86_64\)\s+PYSHA=([0-9a-f]{64})')):
        m = re.search(pat, script_text)
        must(m, 'no 64-hex PYSHA for ' + arch)
        tar = os.path.join(cache, 'cpython-%s+%s-%s-apple-darwin-install_only.tar.gz' % (ver, tag, arch))
        must(os.path.exists(tar), 'the cached Python tarball is not there to compare: %s (run packaging/mac-pkg/build.sh once)' % tar)
        must(m.group(1) == sha(tar), 'PYSHA for %s is not the SHA-256 of %s' % (arch, tar))


def moved_below(h):
    """the old page's order: the one-liner block after the Not Opened paragraph"""
    sec = mac_section(h)
    m = re.search(r'(?s)<p><b>Start with Terminal.*?</pre>\n', sec)
    blk = m.group(0)
    sec2 = sec.replace(blk, '')
    return h.replace(sec, sec2 + blk)


def main():
    page, readme, build = read('site/install.html'), read('README.md'), read('packaging/mac-pkg/build.sh')
    inst = read('packaging/install-mac.sh')
    cache = os.environ.get('SK_BUILD_CACHE', os.path.expanduser('~/.cache/scriptkitty-build'))
    launcher = os.path.join(ROOT, 'packaging', 'mac-launcher', 'ScriptKitty')
    sec = mac_section(page)
    old_page = page.replace(sec, re.sub(r'(?s)<p><b>Start with Terminal.*?</pre>\n<p>The file comes from.*?</p>\n<p>Why Terminal first.*?</p>\n', '', sec))
    cases = [
        ('install page: the Mac section leads with the exact one-liner and says why', lambda: judge_page(page), True),
        ('CONTROL install page without the one-liner (as before row m4): the same judge fails', lambda: judge_page(old_page), False),
        ('CONTROL install page with the one-liner moved below the "Not Opened" paragraph: the same judge fails', lambda: judge_page(moved_below(page)), False),
        ('README: a Mac section leads with the line, says why, claims nothing about a person\'s Mac', lambda: judge_readme(readme), True),
        ('CONTROL README without the section: the same judge fails', lambda: judge_readme(readme.replace('## Install on a Mac: Terminal first', '## Something else')), False),
        ('the .pkg\'s welcome page (build.sh) names the Terminal line as the way that avoids "Not Opened"', lambda: judge_welcome(welcome_text(build)), True),
        ('CONTROL welcome page without that paragraph: the same judge fails',
         lambda: judge_welcome(welcome_text(re.sub(r'<p>A way that never meets.*?</p>', '', build, flags=re.S))), False),
        ('the welcome page shows the whole one-liner without scrolling (the layout of the run-14 shot)',
         lambda: judge_welcome_fold(welcome_html(build)), True),
        ('the layout model, on the page as run 14 showed it, puts the last line seen at "...until it is signed." (y 490) and the one-liner below it, as the shot does',
         lambda: judge_fold_model(run14_page(build)), True),
        ('CONTROL the welcome page with the one-liner paragraph last (as run 14 showed it): the same fold judge fails',
         lambda: judge_welcome_fold(run14_page(build)), False),
        ('install-mac.sh pins: LAUNCHSHA is the committed launcher\'s SHA-256, both PYSHA the cached Pythons\'', lambda: judge_pins(inst, launcher, cache), True),
        ('CONTROL install-mac.sh with LAUNCHSHA changed by one digit: the same judge fails',
         lambda: judge_pins(re.sub(r'^(LAUNCHSHA=)[0-9a-f]', lambda m: m.group(1) + ('0' if inst[inst.index('LAUNCHSHA=') + 10] != '0' else '1'), inst, count=1, flags=re.M), launcher, cache), False),
        ('CONTROL install-mac.sh with a PYSHA changed: the same judge fails',
         lambda: judge_pins(re.sub(r'(aarch64\)\s+PYSHA=)[0-9a-f]{2}', r'\g<1>00', inst, count=1), launcher, cache), False),
    ]
    ok = bad = 0
    for name, fn, want_ok in cases:
        try:
            fn()
            good, why = want_ok, 'passed'
        except AssertionError as e:
            good, why = (not want_ok), str(e)
        except Exception as e:   # a control that could not even be built proves nothing
            good, why = False, 'could not run: %s: %s' % (type(e).__name__, e)
        print(('ok    ' if good else 'FAIL  ') + name + ('' if good else ': ' + why))
        ok, bad = ok + good, bad + (not good)
    print('%d ok, %d FAIL' % (ok, bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
