#!/usr/bin/env python3
"""What a person on a Mac reads before and while installing, checked against what was measured (exam 21 Nov,
MAC-20261121.md). Real: the .pkg built by packaging/mac-pkg/build.sh, unpacked with xar (its Installer pages,
welcome.html and conclusion.html), and site/install.html. Not shown: how Installer.app draws the pages.
Run: python3 tests/mac/check-mac-pages.py   (needs xar, and build.sh's cached Pythons)"""
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))


def text(raw):
    raw = re.sub(r'(?s)<style>.*?</style>', ' ', raw)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', raw))).strip()


def pages():
    d = tempfile.mkdtemp(prefix='sk-pages-')
    b = subprocess.run(['bash', os.path.join(ROOT, 'packaging/mac-pkg/build.sh'), '--out', d, '--version', '9.8.7'],
                       capture_output=True, text=True, timeout=300)
    if b.returncode:
        raise SystemExit('FAIL  build.sh: ' + (b.stdout + b.stderr)[-300:])
    x = os.path.join(d, 'x')
    os.makedirs(x)
    subprocess.run(['xar', '-xf', os.path.join(d, 'ScriptKitty-9.8.7.pkg')], cwd=x, check=True, timeout=120)
    lp = os.path.join(x, 'Resources', 'en.lproj')
    try:
        return {n: text(open(os.path.join(lp, n + '.html')).read()) for n in ('welcome', 'conclusion')}
    finally:
        shutil.rmtree(d, ignore_errors=True)   # the built .pkg is about 97 MB, and /tmp is a small tmpfs on the Pi


def site(name):
    return text(open(os.path.join(ROOT, 'site', name)).read())


def mac_section(t):
    i = t.find('Mac: run in the cloud only')
    return t[i:i + 4500] if i >= 0 else ''


def main():
    pg = pages()
    inst = mac_section(site('install.html'))
    res = []
    # finding 1: the way past "Not Opened" (macOS 15: System Settings > Privacy & Security > Open Anyway)
    way = 'Privacy & Security'
    res.append(('install page: says macOS answers "Not Opened" and the way past it (Privacy & Security > Open Anyway)',
                '“Not Opened”' in inst and way in inst and 'Open Anyway' in inst, inst[:400]))
    res.append(('Installer welcome page: says the package is not signed and names Open Anyway',
                'not signed' in pg['welcome'] and 'Open Anyway' in pg['welcome'], pg['welcome']))
    # finding 2: the pages promise only what the room will say (no snapshot on the measured Mac: edits not undone)
    res.append(('Installer pages: no promise that any change can be undone; edits inside files are tied to snapshots or copies',
                'so a change can be undone' not in pg['welcome'] and 'keeping old versions of your files' not in pg['conclusion']
                and 'snapshots' in pg['welcome'] and 'snapshots' in pg['conclusion'], pg))
    # finding 12: the home page's Mac row, and a Mac section on the limits page built from findings 1-3, 5 and 13
    home = site('index.html')
    res.append(('home page: the Mac is not said to be "not run on a Mac", nor Windows "not run on Windows"',
                'not run on a Mac' not in home and 'not run on Windows' not in home and 'have not run yet' not in home
                and "GitHub's cloud" in home, home[:300]))
    # the Mac section is the one under its own heading, so a stray "On a Mac" in another section can't move the window
    raw = open(os.path.join(ROOT, 'site', 'limits.html')).read()
    m = re.search(r'(?s)<h2>On a Mac</h2>.*?</section>', raw)
    mac = text(m.group(0)) if m else ''
    res.append(('limits page: a Mac section names Gatekeeper, snapshots, Full Disk Access (held by ScriptKitty\'s own '
                'launcher, not the Python; row x13), Chrome and ~/Library',
                all(w in mac for w in ('Not Opened', 'snapshot', 'Full Disk Access', 'launcher', 'not to the Python', 'Chrome', '~/Library'))
                and 'Full Disk Access is given to the Python' not in mac, mac[:300]))
    # row x13, real Mac runs 12 and 13: nothing was guarded there even with no grant, so the guard itself is said unseen
    res.append(('limits page: says the launcher\'s guard was not seen (GitHub\'s Mac guarded nothing), and the list line after uninstall',
                'have not been seen' in mac and 'press −' in mac, mac[:300]))
    # real Mac run 10 (finding 3): a ~/Documents file came back BEFORE the grant, so "nothing ... is kept" is not said
    inst_out = open(os.path.join(ROOT, 'packaging', 'install-mac.sh')).read()
    res.append(('Installer last page and install-mac.sh: no "nothing in Documents ... is kept" without the grant',
                'nothing in Documents' not in pg['conclusion'] and 'or nothing in Documents' not in inst_out
                and 'Full Disk Access' in pg['conclusion'], pg['conclusion']))
    # real Mac run 11: after "Not Opened", the Security section showed no Open Anyway line; the pages say it is unseen
    res.append(('install and limits pages: the way past is not said to have been seen working',
                'not been seen working' in inst and 'not been seen working' in mac, inst[:600]))
    # row m1: a Mac with no snapshot keeps a copy of each file for edits inside it, so "only if snapshots" is not said;
    # the copies brought edits back on GitHub's Mac (runs 14-17), not tried on a person's own Mac: the pages say both
    res.append(('row m1: Installer pages tie edits inside files to snapshots or copies (not "only if snapshots"); '
                'install and limits pages say the copies brought edits back on GitHub\'s Mac and have not been tried on a person\'s own',
                'only if your Mac lets it take disk snapshots' not in pg['welcome'] and 'copy of each file' in pg['welcome']
                and 'neither snapshots nor copies' in pg['conclusion']
                and 'it brought edits made inside files back' in inst and 'came back from these copies' in mac and "not been tried on a person's own Mac" in mac and 'A file over 1 GB gets a copy only while the disk has as much free room as the file' in mac
                and 'come back only from a disk snapshot' not in mac, (pg, inst[:600], mac[:900])))
    ok = bad = 0
    for name, good, seen in res:
        print(('ok    ' if good else 'FAIL  ') + name + ('' if good else ': %r' % (seen,)))
        ok, bad = ok + bool(good), bad + (not good)
    print('%d ok, %d FAIL' % (ok, bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
