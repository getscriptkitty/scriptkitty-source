#!/usr/bin/env python3
"""The true open list: defects 1-15 (HANDOFF-finish.md) and the Windows light-test gaps, re-checked against a tree.

One scripted pass, replayed for free after every merge (tests are scripts you replay). Each line says OPEN,
CLOSED or ONLY-ON-REAL-OS and its basis: a grep/check run now against this tree, or a recorded run's file (named).
Usage: python3 tests/open-list.py [REPO] [--md]   (--md prints the table for the top of HANDOFF-finish.md)"""
import os
import re
import subprocess
import sys

R = os.path.abspath(next((a for a in sys.argv[1:] if not a.startswith('--')),
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')))
MD = '--md' in sys.argv


def text(rel):
    try:
        with open(os.path.join(R, rel), encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return ''


def exists(rel):
    return os.path.exists(os.path.join(R, rel))


REAL_CLOUD = 'tests/agent/real/real-runs/'


def real_cloud(name, *parts):
    """Does tests/agent/real/real-runs/NAME/FILE hold every marker?  (parts: (file, marker), ...)"""
    return all(m in text(REAL_CLOUD + name + '/' + f) for f, m in parts)


def user_strings(src):
    """String literals a person reads: inside say(/print(/sys.exit(/Stop(/S(/Refused( calls and *_WORDS constants."""
    out = []
    for m in re.finditer(r'(?:say|print|exit|Stop|S|Refused|why)\(\s*((?:[rbuf]*"(?:[^"\\\n]|\\.)*"\s*|[rbuf]*\'(?:[^\'\\\n]|\\.)*\'\s*)+)',
                         src):
        out.append(m.group(1))
    for m in re.finditer(r'^[A-Z_]+_WORDS\s*=\s*\(?((?:\s*[rbuf]*\'(?:[^\'\\\n]|\\.)*\'|\s*[rbuf]*"(?:[^"\\\n]|\\.)*")+)', src, re.M):
        out.append(m.group(1))
    return out


def watch_words():
    hits = []
    for rel in ('skd/win.py', 'skd/daemon.py', 'skd/cli.py', 'skd/mac.py', 'skd/cloud.py', 'ui/server.py',
                'ui/words.py', 'ui/firstminute.py', 'ui/moments.py', 'ui/tray.py', 'ui/win_tray.py', 'ui/mac_tray.py'):
        for s in user_strings(text(rel)):
            if re.search(r'\b(un)?watch', s, re.I):
                hits.append('%s: %s' % (rel, s.strip()[:70]))
    for rel in ('ui/web/notes.js', 'ui/web/room.js', 'ui/web/notes.html', 'ui/web/room.html'):
        for m in re.finditer(r'(["\'`])((?:(?!\1).)*\bwatch(?:(?!\1).)*)\1', text(rel), re.I):
            hits.append('%s: %s' % (rel, m.group(2)[:70]))
    return hits


def inplace_runs():
    """Real-Mac runs of tests/mac/real/real-inplace.sh (row m1): [(run folder, ok, fail, text)], oldest first."""
    out = []
    d = os.path.join(R, 'tests/mac/real-runs')
    for run in sorted(os.listdir(d) if os.path.isdir(d) else [], key=lambda x: int(re.sub(r'\D', '', x) or 0)):
        t = text('tests/mac/real-runs/%s/inplace.txt' % run)
        m = re.search(r'^(\d+) ok, (\d+) FAIL$', t, re.M)
        if m:
            out.append((run, int(m.group(1)), int(m.group(2)), t))
    return out


def m1_code():
    """The fix in code: skd/mac.py keeps a copy-on-write copy of each file (Engine.shelve) and its Pi checks are there."""
    chk = text('tests/mac/check-mac-inplace-copies.py')
    return ('def shelve' in text('skd/mac.py') and 'fclonefileat' in text('skd/mac.py')
            and all(c in chk for c in ('c_f3_f4_back_to_the_bookmark_without_a_snapshot', 'c_f3_undo_by_its_number_and_take_back',
                                       'c_root_owned_file_hard_linked_in_comes_back_as_the_persons_own', 'c_words_stay_true')))


def m1_state():
    runs = inplace_runs()
    if not m1_code():
        return 'OPEN'
    if runs:
        return 'CLOSED' if runs[-1][2] == 0 else 'OPEN'
    return 'CLOSED (Pi)'


def m1_basis():
    if not m1_code():
        return ''
    b = ('. Fixed in code (night-m1): skd/mac.py keeps an APFS clone (fclonefileat) of each covered file in '
         '<store>/shelf (up to 1 GB until c28d6e1: a bigger file now gets its clone while the free room, less the floor, holds it whole; '
         'where it does not, its line says its size and the free room); when an edit inside it is noticed, that clone becomes the line\'s kept copy (owner on it) and a new one is '
         'made; a snapshot that covers the change stays first. tests/mac/check-mac-inplace-copies.py: %d checks against fakes '
         'under the Mac\'s code path (f3/f4 wrecked in place, `sk back mN` and `sk undo N` give equal SHA-256, row 8\'s restore '
         'half, words, size, skipped files, low room, pruning, restart); CONTROL: all of them fail on 115a278 '
         '(tests/mac/m1/pi-checks-20261122.txt). SUBSTITUTED on the Pi: the clone is a full copy'
         % len(re.findall(r'^def c_', text('tests/mac/check-mac-inplace-copies.py'), re.M)))
    runs = inplace_runs()
    if not runs:
        return b + '; real Mac: NOT yet run (tests/mac/real/real-inplace.sh is the step)'
    run, ok, bad, t = runs[-1]
    fails = [l[6:] for l in t.splitlines() if l.startswith('FAIL  ')]
    more = ''
    if bad == 0 and exists('tests/mac/real-runs/run-14/inplace.txt'):
        more = ('. Measured, real-inplace.sh in runs 14, 15, 16 and 17 (each 22 ok, 0 FAIL; run-NN/inplace.txt), on a Mac that took no snapshot: f3 and f4 edited in place (same inodes) came back by `sudo sk back mN` '
                'with every SHA-256 equal to the one before the wreck, f7 by `sudo sk undo N` and taken back, the person\'s own undo through the socket (no sudo) too, row 8\'s restore half too; '
                'the first look after a restart made about 24,100 copies of about 25,900 files in 5.2 to 7.6 s (6-9 s before the copies, runs 12-13); '
                'the room a clone takes is NOT settled: df went down by 300 MB for a 300 MB file and its copy in runs 14 and 15 but by 419 MB in run 17, and by 1 MB for 1 MB edited in the first two but 804 MB in run 17 '
                '(a shared runner writes other things meanwhile: the df numbers are noisy, a guess is that the clone itself is cheap)')
    if bad == 0 and exists('tests/mac/real-runs/run-18/inplace-huge-back.txt'):
        more += ('. Run 18 (45027175273, branch w30-macrun at c6d4434; run-18/inplace.txt 28 ok, 0 FAIL): a 1,572,864,000-byte file had its copy in shelf/ '
                 '(df went down 1535 MB for the file and its copy), 1 MB written inside it at 1200 MB (same inode, same size), `sudo sk back m201` gave SHA-256 d5b6d6e6855f... equal to before the edit; '
                 'two writes in place microseconds apart came as ONE change line (225) and `sudo sk undo 225` gave the text from before the first write, SHA-256 equal. '
                 'Pi checks a_file_over_1_gb_gets_a_copy_while_the_room_holds_it and ..._where_the_room_is_short_says_its_size_and_the_room: 17 ok; both FAIL on f11b664 (tests/mac/w30-pi-controls.txt). '
                 'Not shown on a Mac: the short-room words (that Mac had 70 GB free). Not shown: a person\'s own Mac (whether it takes snapshots is not known)')
    elif bad == 0:
        more += '. Not shown: a person\'s own Mac (whether it takes snapshots is not known), two writes inside one change notice, files over 1 GB'
    return b + '; real Mac %s (real-inplace.sh): %d ok, %d FAIL%s%s' % (run, ok, bad, (': ' + '; '.join(fails[:4])) if fails else '', more)


def n24_real_run():
    """The newest real-Mac run whose cloud.txt (tests/mac/real/real-cloud.sh) ends 'N ok, 0 FAIL' and whose cloud-uninstall.txt does too:
    the run folder name, else ''."""
    d = os.path.join(R, 'tests/mac/real-runs')
    best = ''
    for run in sorted(os.listdir(d) if os.path.isdir(d) else [], key=lambda x: int(re.sub(r'\D', '', x) or 0)):
        a, b = text('tests/mac/real-runs/%s/cloud.txt' % run), text('tests/mac/real-runs/%s/cloud-uninstall.txt' % run)
        if re.search(r'^\d+ ok, 0 FAIL$', a, re.M) and re.search(r'^\d+ ok, 0 FAIL$', b, re.M):
            best = run
    return best


def n24_real_text():
    r = n24_real_run()
    if not r:
        return '; real Mac: NOT yet run'
    t = text('tests/mac/real-runs/%s/cloud.txt' % r)
    return ('; REAL MAC, tests/mac/real/real-cloud.sh: run-14 (44992870511, repeated in run-15 and run-16): cloud.txt 27 ok, 0 FAIL, cloud-uninstall.txt 4 ok, 0 FAIL: '
            'the real lsof gave the owner (uid 501) on all 20 diary lines (slowest call 0.1 s), `sudo sk list` showed ONE cloud line "deleted 20 things on 127.0.0.1; sudo sk undo N puts back", '
            '`sudo sk undo N` put all 20 back (stand-in read back, 25 things, every SHA-256 equal), the window\'s Undo (no sudo) put the next 5 back the same way, no certificate went into the System keychain, '
            'the LaunchDaemon was running under launchd and gone after the uninstall. FOUND on the real Mac (the Pi had guessed the opposite): /etc/ssl/cert.pem as the upstream bundle did NOT verify example.com '
            '(run-15 and run-16: 502; the cause logged in run-16 only: SSLCertVerificationError "unable to get local issuer certificate"; the shipped Python with that bundle and no engine failed the same way; curl and openssl on that Mac were fine, run-17/cloud-tls-diag.txt). '
            'Fixed: the engine also loads Apple\'s own list of roots (`security find-certificate -a -p`, 154 roots against the bundle\'s 126); Pi check check-cloud-mac-extra.py 46 ok, and 44 ok with 2 FAIL on the commit before the fix; '
            'real Mac run-17: the same read through the engine answered (run-17/cloud.txt: GET 0 0.10s). One read of one host; other hosts and an administrator\'s own distrust settings are not covered')



def item(n, title, state, basis):
    return (str(n), title, state, basis)


def m6_fixed():
    """Row m6's fix and its Pi check with control: a put-back from a kept link makes a new file (skd/mac.py clone_out)."""
    c = text('tests/mac/back-edit-again-control-20261122.txt').split('==================== CONTROL', 1)
    return ('def clone_out(' in text('skd/mac.py') and 'p.clone_out(link, tmp)' in text('skd/mac.py')
            and exists('tests/mac/check-mac-back-edit-again-extra.sh') and len(c) == 2
            and bool(re.search(r'^17 ok, 0 FAIL\nexit 0$', c[0], re.M)) and bool(re.search(r'^6 ok, 11 FAIL\nexit 1$', c[1], re.M))
            and 'ONE file' in c[1] and 'ONE file' not in c[0])


def m6_real():
    """Real Mac run 24: the judge's m6 lines, or None when there is no run 24."""
    t = text('tests/mac/real-runs/run-24/promise.txt')
    if not t:
        return None
    need = ('m6_put_back_is_its_own_file', 'm6_kept_link_kept_after_edit', 'm6_edit_taken_back')
    got = {n: bool(re.search(r'^ok\s+%s:' % n, t, re.M)) for n in need}
    return all(got.values()), got, t


MAC_PY_AF1 = '4f16740ffea596af6d864cc20e18134077960f786f2c0f60a004c59e01c9268f  /Library/Application Support/ScriptKitty/mac.py'


def m6_tails_words():
    """Row m6's tails (runs 25-26): clone or copy said and measured; df around a 1 GiB put-back; a 0444 kept file by a
    person (the checker's nit), fixed with its Pi control and probed with macOS's own fclonefileat."""
    src = text('skd/mac.py')
    c = text('tests/mac/clone-readonly-control-20261122.txt').split('==================== CONTROL', 1)
    nit_ok = ('os.O_RDONLY | nf' in src and 'MADE_AS_WORDS' in src and exists('tests/mac/check-mac-clone-readonly-extra.sh')
              and len(c) == 2 and bool(re.search(r'^6 ok, 0 FAIL\nexit 0$', c[0], re.M))
              and bool(re.search(r'^1 ok, 5 FAIL\nexit 1$', c[1], re.M)) and 'Permission denied' in c[1])
    t25, t26 = text('tests/mac/real-runs/run-25/tails.txt'), text('tests/mac/real-runs/run-26/tails.txt')
    i25, i26 = text('tests/mac/real-runs/run-25/install.txt'), text('tests/mac/real-runs/run-26/install.txt')
    r25 = (MAC_PY_AF1 in i25 and 'big.bin (from the kept link, as a clone: it takes no new room' in t25
           and 'STEP back-wrecked -0.000 GiB' in t25 and 'STEP bytecopy-back -1.000 GiB' in t25 and 'STEP cpclone-bytecopy -0.000 GiB' in t25
           and bool(re.search(r'ro\.txt after: \d+ 2 444 1360 sha (\w{64}) \(bookmark \1\)', t25))
           and bool(re.search(r'big\.bin after: \d+ 2 644 1073741824 sha (\w{64}) \(bookmark \1\)', t25)))
    r26 = (MAC_PY_AF1 in i26
           and "PROBE person branch: euid 501; SRC mode 0o444 uid 501; clone_out -> 'clone'; new file mode 0o444" in t26
           and 'PROBE person parent: euid 501; SRC mode 0o444 uid 501; clone_out -> ERROR PermissionError: [Errno 13]' in t26
           and "PROBE root parent: euid 0; SRC mode 0o444 uid 501; clone_out -> 'clone'" in t26
           and "PROBE root branch: euid 0; SRC mode 0o444 uid 501; clone_out -> 'clone'" in t26
           and '7f6eeaecd2456512' in text('tests/mac/real-runs/run-26/tails-probe.txt'))
    w = ('. TAILS: the nit "clone_out reopened the clone O_WRONLY, so a 0444 kept file may fail for a caller who is not '
         'root": %s' % ('FIXED, skd/mac.py clone_out opens the new file O_RDONLY to set owner, mode and times (they need ownership, '
                        'not write permission); and the go-back now says how each new file was made ("as a clone: it takes no new '
                        'room until one of the two is changed" / "as a full copy: this disk cannot make clones"; made_as in the '
                        'reply). Pi check with control, in pi-suites (tests/mac/check-mac-clone-readonly-extra.sh, as uid 1000): this '
                        'tree 6 ok, the parent d7b88bf 1 ok 5 FAIL ("Permission denied" for a 0444 clone by the person, nothing '
                        'says clone or copy; tests/mac/clone-readonly-control-20261122.txt)' if nit_ok else 'NOT as required'))
    mc = text('tests/mac/made-as-words-control-20261123.txt').split('==================== CONTROL', 1)
    w += ('. The window knows made_as and does not say it: it is about room only, and `sudo sk back` says it on each line. '
          'Before that it showed made_as as "also said" with "There is more I can\'t show here". Check with control '
          '(tests/mac/check-mac-ui.py, pi-suites mac-ui): %s'
          % ('this tree 56 ok, the parent cef1970 54 ok 2 FAIL (tests/mac/made-as-words-control-20261123.txt)'
             if '"made_as"' in text('ui/words.py') and len(mc) == 2 and bool(re.search(r'^56 ok, 0 FAIL\nexit 0$', mc[0], re.M))
             and bool(re.search(r'^54 ok, 2 FAIL\nexit 1$', mc[1], re.M)) and 'made_a' in mc[1] else 'NOT as required'))
    if r25:
        w += ('. REAL MAC run 25 (45085614258, branch w30-tails-macrun af1afe5, installed mac.py 4f16740f... = the branch; '
              'tests/mac/real-runs/run-25/RUN.txt, tails-m6.txt): APFS; a 1 GiB big.bin written over by a rename, then `sudo sk '
              'back`: "put back: .../big.bin (from the kept link, as a clone: it takes no new room until one of the two is changed)", '
              'big.bin a new inode with the bookmark\'s SHA-256. df -k free room, 5 samples 1 s apart a step, medians: the put-back '
              '-0.000 GiB (4 KiB), against a dd byte copy of the same GiB -1.000 GiB and a `cp -c` clone -0.000 GiB, so it took a '
              'clone\'s room. df noise: the 5 samples spread 0.123 GiB at the start and 0.238 GiB at one step (one jump between two '
              'samples), the other steps at most 384 KiB: one reading can be off by about a quarter GiB, a 1 GiB step stands above '
              'it; what took that quarter GiB is not known. A 0444 ro.txt put back by root\'s go-back "as a clone", mode 444, the '
              'bookmark\'s SHA-256')
    else:
        w += '. Real Mac run 25: NOT as recorded'
    if r26:
        w += ('. REAL MAC run 26 (45086788448, branch 1f21e27, the same installed mac.py; tests/mac/real-runs/run-26/RUN.txt, '
              'tails-probe.txt): Platform.clone_out of a 0444 file owned by the person, with macOS\'s own fclonefileat: the branch '
              'as the person "clone", mode 0o444, SHA-256 equal; the PARENT d7b88bf (mac.py 7f6eeaec...) as the person "ERROR '
              'PermissionError: [Errno 13] Permission denied", nothing left; as root both "clone". So the nit was real on a real '
              'Mac for a caller who is not root only; the product\'s go-back runs as root (the service, sudo sk). Not measured: '
              'a disk that cannot clone on a real Mac (the copy words shown on the Pi only)')
    else:
        w += '. Real Mac run 26 (the parent\'s probe): NOT as recorded'
    return w


def m6_row():
    fixed, real = m6_fixed(), m6_real()
    state = ('CLOSED' if real and real[0] else 'CLOSED (Pi)') if fixed else 'OPEN'
    basis = ('real Mac run 23 (45042871562; tests/mac/real-runs/run-23/promise.txt, RUN.txt): over.txt, written over by a rename '
             'after bookmark m160, was put back by `sudo sk back m160` from its kept link (A1, SHA-256 equal to the bookmark\'s); A2 then '
             'edited it in place, and the dry run and the go-back both said "could not put back: over.txt: the kept file was changed in '
             'place after the copy from 16:19 and no older copy of it is kept"; a2, w1 and w2_files_as_at_the_bookmark FAIL on over.txt: '
             'the bookmark\'s version was lost. Cause, measured on the Pi through skd/mac.py\'s own go-back on the parent adb9e20 '
             '(inode numbers and link counts, tests/mac/check-mac-back-edit-again.py): after the put-back over.txt and its kept link '
             'were ONE file (the same inode, 2 names), so the edit in place wrote into the only kept version, and the second go-back '
             'said the very words run 23 said; root\'s go-back with and without clones and the person\'s own go-back alike')
    if fixed:
        basis += ('. FIXED: skd/mac.py _put_link no longer links the kept file back: it makes a NEW file from it '
                  '(Platform.clone_out: an APFS clone with fclonefileat where the disk can, else a copy; owner, mode and times '
                  'of the kept file; GuardedPlatform makes it in the folder opened without following a link, after the same '
                  'whose-file checks as before) and renames that over the place; verify_put compares its bytes with the kept '
                  'link\'s and refuses a place that is the kept file itself. Pi check with control, in pi-suites: this tree 17 ok '
                  '(over.txt and the kept link two inodes, the kept link still the bookmark\'s bytes after the edit, the second '
                  'go-back puts it back with the bookmark\'s SHA-256, no temp name), the parent adb9e20 6 ok 11 FAIL '
                  '(tests/mac/back-edit-again-control-20261122.txt). Not shown on the Pi: copy-on-write itself (the fake clone '
                  'is a full copy)')
    if real:
        ok, got, t = real
        lines = [l for l in t.splitlines() if re.match(r'^(ok|FAIL)\s+(m6_|tmp_|firstlook_)', l)]
        inl = [l.strip() for l in t.splitlines() if l.startswith(('over-at-bookmark', 'after-a1 ', 'after-a2-edit', 'after-a2-back'))]
        basis += ('. REAL MAC run 24 (45050084606; tests/mac/real-runs/run-24/RUN.txt, promise.txt; installed mac.py %s the '
                  'branch w30-promise-macrun at 9aee8e4): %s; measured: %s. Not known: whether the new file was an APFS clone or a byte '
                  'copy (not logged; the inodes show only that it is a new file; answered by run 25 below)'
                  % ('equal to' if '7f6eeaecd2456512d5d051e1c1e0bfec2b362f4783c7dc4f1c59a0aef5c8ac06  /Library/Application Support/ScriptKitty/mac.py'
                     in text('tests/mac/real-runs/run-24/install.txt') else 'NOT shown equal to',
                     ' / '.join(lines) or 'no m6 line', ' / '.join(inl) or 'no inode line'))
    else:
        basis += '. Not yet run on a real Mac'
    basis += m6_tails_words()
    return item('m6','Mac: a file put back from its kept link and then edited in place could not be put back again (the kept version was the file itself)',
                state, basis)


def wayin_runs():
    """Real-Mac runs of tests/mac/real/real-wayin.sh (row m4) that PASSed with their control: [(file, text)]."""
    import glob
    out = []
    for f in sorted(glob.glob(os.path.join(R, 'tests', 'mac', 'real-runs', '*', 'wayin.txt'))):
        t = text(os.path.relpath(f, R))
        if re.search(r'^WAYIN PASS', t, re.M) and 'CONTROL: the .pkg with the mark is rejected by spctl' in t \
                and 'CONTROL: the same scan finds the mark' in t:
            out.append((os.path.relpath(f, R), t))
    return out


def m4_pi_ok():
    """What the Pi can show without a Mac: the page and README lead with the Terminal line, the welcome page names it, the installer
    strips the mark, the Mac script and its workflow exist (checks with controls: tests/mac/check-mac-wayin*.{py,sh}, tests/install)."""
    return ('Terminal first' in text('README.md') and 'curl -fsSL https://github.com/getscriptkitty/scriptkitty-source/releases/latest/download/install-mac.sh | sudo bash' in text('site/install.html')
            and 'xattr -dr com.apple.quarantine' in text('packaging/install-mac.sh')
            and 'install-mac.sh | sudo bash' in text('packaging/mac-pkg/build.sh')
            and exists('tests/mac/real/real-wayin.sh') and exists('.github/workflows/mac-wayin.yml'))


def m5_fixed():
    """Row m5's fix: from the .pkg the pane waits for Installer to quit; the last page says it opens on Close; its Pi check is there."""
    im = text('packaging/install-mac.sh')
    return ('fda-pane.sh' in im and 'pgrep -x Installer' in im and 'SK_FROM_PKG=1' in text('packaging/mac-pkg/scripts/postinstall')
            and 'When you press <b>Close</b>, System Settings opens' in text('packaging/mac-pkg/build.sh')
            and exists('tests/install/check-mac-pane-after-extra.sh'))


def m5_tails_words():
    """Row m5's tails (run 25): the waiter's give-up with a test-only bound, and the detached fallback, on a real Mac."""
    im = text('packaging/install-mac.sh')
    c = text('tests/install/m5-tails-control-20261122.txt').split('==================== CONTROL', 1)
    pi_ok = ('SK_TEST_PANE_WAIT' in im and 'started detached, as' in im and len(c) == 2
             and bool(re.search(r'^13 ok, 0 FAIL\nexit 0$', c[0], re.M)) and bool(re.search(r'^11 ok, 2 FAIL\nexit 1$', c[1], re.M)))
    t = text('tests/mac/real-runs/run-25/tails.txt')
    i = text('tests/mac/real-runs/run-25/install.txt')
    r25 = ('e9be6dfe25ba4a1933d7984a4b9a6f1d9675d378827ba1fa2fe525a2c94fb55d  /Library/Application Support/ScriptKitty/fda-pane.sh' in i
           and 'probe bootstrap: Bootstrap failed: 5: Input/output error' in t
           and bool(re.search(r'job loaded: no; detached waiter: root +sudo -u #501 /bin/bash .*fda-pane\.sh --detached', t))
           and 'started detached, as runner: launchd did not take the job' in t
           and bool(re.search(r'SK_TEST_PANE_WAIT=20, Installer open: ended after 2\d s, rc 0, said: \S+ Installer still open after 20s: '
                              r'the pane is not opened; System Settings: not running', t))
           and bool(re.search(r'waiting for Installer to quit \(at most 1800s\)\|\S+ Installer has quit: opening Full Disk Access', t)))
    w = ('. TAILS: fda-pane.sh takes a test-only bound SK_TEST_PANE_WAIT (a number; anything else or unset is the shipped '
         '1800 s) and the detached waiter writes its own log (/private/tmp/scriptkitty-fda-pane.log; the job\'s log before). Pi check '
         'with control, in pi-suites (tests/install/check-mac-pane-after-extra.sh cases 8-9): %s'
         % ('this tree 13 ok, the parent d7b88bf 11 ok 2 FAIL (no bound: 15 s timeout; no log; tests/install/m5-tails-control-20261122.txt)'
            if pi_ok else 'NOT as required'))
    if r25:
        w += ('. REAL MAC run 25 (45085614258, af1afe5, installed fda-pane.sh e9be6dfe... = the branch; tests/mac/real-runs/run-25/'
              'RUN.txt, tails-m5.txt, shots read): launchd made to refuse the waiter (`launchctl disable gui/501/com.scriptkitty.fda-pane`; '
              'a probe of that label: "Bootstrap failed: 5: Input/output error"); the .pkg by Installer.app, left open on its last page: '
              'the waiter job not loaded, the detached waiter running (root\'s sudo -u #501 ... fda-pane.sh --detached, its child as '
              'runner), its log "started detached, as runner: launchd did not take the job", "waiting for Installer to quit (at most '
              '1800s)", no System Settings. The installed fda-pane.sh with SK_TEST_PANE_WAIT=20, Installer open: ended after 20 s, rc 0, '
              '"Installer still open after 20s: the pane is not opened", no System Settings (the 1800 s itself not waited out). Close '
              'pressed by AXPress FAILED (-1743, Apple events refused; why here and not in run 21: not known), so Installer was ended by '
              'pkill; the detached waiter then logged "Installer has quit: opening Full Disk Access" and System Settings started that '
              'second (23:57:12). So the fallback opens the pane when Installer quits; not seen: a Close press doing it in this run, '
              'the pane on screen after it, a person\'s own Mac')
    else:
        w += '. Real Mac run 25 (the bound and the fallback): NOT as recorded'
    return w


def m4_state():
    runs = wayin_runs()
    if runs and m4_pi_ok():
        return 'CLOSED (stated limit, way around measured)'
    return 'OPEN (way in built and checked on the Pi; the Mac run is not yet in the tree)' if m4_pi_ok() else 'OPEN'


def m4_basis():
    runs = wayin_runs()
    base = ('STATED LIMIT: the .pkg stays unsigned until the owner chooses to buy a Developer ID (a purchase, not made); '
            'real runs 4, 5, 7 and 11: spctl -a -t install on a quarantined copy: rejected, source=no usable signature (run-4/gatekeeper.txt); '
            'on screen (run 7 and 11, a double-click of the quarantined copy): "Not Opened", only Done and Move to Trash. '
            'THE WAY AROUND (no purchase): macOS judges only files carrying com.apple.quarantine, which a browser sets and curl in Terminal does not, '
            'so the one-liner `curl -fsSL <address>/install-mac.sh | sudo bash` (packaging/install-mac.sh, which also takes the mark off everything it '
            'installs, before launchd starts the service, and says if one stayed) is now the first thing the install page and the README say; the '
            'Installer welcome page names it, since 977389b as its first paragraph, seen without scrolling in real run 18 (shot-installer-welcome.png, shot-wayin-without-mark.png; '
            'in run 14 it came after the Open Anyway paragraph, below the fold, run-14/shot-wayin-without-mark.png; check-mac-wayin.py\'s fold judge FAILs on f11b664, tests/mac/w30-pi-controls.txt). Pi checks with controls: tests/mac/check-mac-wayin.py (page and README lead with the line, the welcome page names it; '
            'pins LAUNCHSHA and PYSHA match; each control fails), tests/install/check-installers.sh (the strip, its order before launchd, a leftover mark said; '
            'control: installer without the strip fails), tests/mac/check-mac-wayin-script-extra.sh (dry run of the Mac script on stand-ins; 3 controls); '
            'before the fix the same checks FAIL on the parent commit (tests/mac/wayin-pi-controls.txt). ')
    if runs:
        f, t = runs[-1]
        sc = re.search(r'^(\d+ ok, \d+ FAIL)', t, re.M)
        return base + ('REAL MAC, tests/mac/real/real-wayin.sh, %s: %s, WAYIN PASS; no com.apple.quarantine on any installed file (the same scan finds a planted mark), '
                       'launchd started the launcher, sk status answers, a delete undone with equal SHA-256, uninstall clean, and the .pkg WITH a mark rejected by spctl (the copy WITHOUT the mark was rejected by spctl too, wayin-spctl-nq.txt, so spctl alone does not tell them apart; the screenshots do). '
                       'On screen, run-14 (screenshots read): the same .pkg WITH the mark shows "sk-wayin-q.pkg Not Opened" with Done and Move to Trash (shot-wayin-with-mark.png); the copy WITHOUT it opens Installer\'s welcome page (shot-wayin-without-mark.png). '
                       'The script\'s own "Installer running" line said yes for the marked copy too (a process by that name was there while the dialog showed): the screenshot, not that line, is the evidence. '
                       'Run 18 (45027175273) repeated it: wayin.txt 23 ok, WAYIN PASS; the marked copy "sk-wayin-q.pkg Not Opened" with Done and Move to Trash again (shot-wayin-with-mark.png, read). '
                       'The built files were served from 127.0.0.1 by a local server and fetched by curl, not by a browser. '
                       'Not shown: a person\'s own Mac, and a download from a browser then run (the .pkg stays refused there).' % (f, sc.group(1) if sc else '?'))
    return base + ('NOT YET MEASURED ON A MAC: the real-Mac step (tests/mac/real/real-wayin.sh, workflow .github/workflows/mac-wayin.yml) is written and '
                   'dry-run on the Pi, and waits for the Mac run; when its wayin.txt with WAYIN PASS is in tests/mac/real-runs/*/ this row reads '
                   'CLOSED (stated limit, way around measured). Nothing is claimed about a person\'s own Mac.')


def check():
    rows = []
    w = text('ui/words.py') + text('skd/win.py')
    hit = 'administrator can run' in w
    rows.append(item(1, 'window go-back reply sends people to an administrator', 'OPEN' if hit else 'CLOSED',
                     'grep "administrator can run" in ui/words.py, skd/win.py: %s' % ('found' if hit else 'none')))
    wsrc = text('skd/win.py')
    own = re.search(r"^(LINK|NOT_FOLDER)_WORDS\s*=\s*'[^']*inside your own folder", wsrc, re.M) and 'def _whose' not in wsrc
    rows.append(item(2, '"inside your own folder" said for another person\'s folder', 'OPEN' if own else 'CLOSED (Pi)',
                     'skd/win.py: fixed "your own folder" words with no whose-folder swap' if own else
                     "skd/win.py InProfile._whose names the profile or disk for an administrator's go-back; "
                     'checked in tests/win/check-win-ui.py; not run on a real Windows'))
    ww = watch_words()
    rows.append(item(3, '"watch" in words a user reads', 'OPEN' if ww else 'CLOSED',
                     '%d user-facing strings with watch%s' % (len(ww), (': ' + '; '.join(ww[:3])) if ww else '')))
    lin = exists('dist/rec/linux-run/prompt.txt') and 'in place' in text('dist/rec/linux-run/prompt.txt')
    # round 6: an end-to-end use on a real Linux (VM 119), its record kept in this tree
    e2e = 'tests/agent/real/real-runs/linux-e2e-20261123/'
    e2e_ok = ('RESULT ALL: PASS (6 of 6 steps as said)' in text(e2e + 'vm119-probe-run2.txt')
              and 'LEFT OF THE SERVICE: 0' in text(e2e + 'vm119-uninstall-run2.txt')
              and 'installed *.py: all 9 the same' in text(e2e + 'vm119-install-run2.txt'))
    e2e_words = ('Real Linux 23 Nov, VM 119 sk-lin-fresh, end to end (round 6; %s): this branch at c8d6325 installed with '
                 'install.sh (the 9 installed *.py equal the branch\'s skd/*.py by SHA-256), `sk` in a terminal with its colour, '
                 'as dev a truncate (its own line) and an agent process deleting 2 files, writing one in place, renaming one, a '
                 'chmod, a folder with 3 files removed, a new file; `sudo sk` and `sudo sk list` named both lines; `sudo sk undo` '
                 'of the truncate alone put that file back and left the rest; `sudo sk back mN --dry-run` wrote nothing and said '
                 'each file with its SHA-256 from before (and "its permissions go from 0600 to 0755"); `--as-tried` said nothing '
                 'was other than previewed, and all 12 places equal before the wreck in SHA-256, permissions and owner, the 2 new '
                 'names gone: %s. Run 1 found the uninstall leaving /run/scriptkitty.sock and /run/scriptkitty; fixed (install.sh, '
                 'tests/install/check-uninstall-leaves-nothing-extra.sh, parent 10 ok 2 FAIL, tests/uninstall-run-control-20261123.txt); '
                 'run 2: nothing of the service left (units, program, sk, settings, socket, run folder, processes, covers), the kept '
                 'store left and named on purpose. Not measured there: a go-back as dev without sudo, Postgres, a reboot.'
                 % (e2e + 'README.txt', 'PASS' if e2e_ok else 'NOT as recorded'))
    rows.append(item(4, 'Linux content restore not shown', 'CLOSED' if lin or e2e_ok else 'OPEN',
                     ('Linux recorded run 14 Nov (dist/rec/linux-run): agent truncated, edited in place, emptied a table; '
                      'sk back, 296 files 0 diffs' if lin else 'no recorded Linux run with in-place edits in dist/rec') + '. ' + e2e_words))
    # exam 2026-11-16 finding 1: Windows reports our rename-over as a REMOVED of the file first; that REMOVED must write nothing too
    fx = ('_our_putback' in text('skd/win.py') and '_hold_removed' in text('skd/win.py')
          and 'def c_putback_removed_writes_nothing' in text('tests/win/check-win-putback.py'))
    rows.append(item(5, 'stray b.txt "change" line after an undo on Windows', 'CLOSED (Pi)' if fx else 'OPEN',
                     'cause: our put-back rename diaried as a change, and Windows\' REMOVED of the file before the rename diaried as a '
                     'change + delete (exam 2026-11-16 finding 1); fix + checks tests/win/check-win-putback.py '
                     '(putback_removed_writes_nothing, putback_removed_no_junk_undo); not re-run on a real Windows with the file in the way'
                     if fx else 'skd/win.py has no recognition of the REMOVED before our own put-back rename (exam 2026-11-16 finding 1)'))
    mac_run = exists('tests/mac/REAL-RUN.md')
    mac_ev = exists('tests/mac/real-runs/run-4/safety.txt')
    safety = text('tests/mac/check-mac-safety.py')
    for n, t, chk in ((6, 'Mac: store check by path, not held (volume swap between check and write)', 'store_swapped_after_check'),
                      (7, 'Mac: root puts back a kept link whoever owns it', 'link_back_only_into_its_owners_place'),
                      (8, "Mac: root may write in place into a root-owned home file", 'does_not_write_through_another_hard_link'),
                      (9, "Mac: old root-owned 'now' copies refused for a person's own undo", 'old_root_copy_refused_in_plain_words'),
                      (10, 'Mac: disks that ignore owners keep nothing', 'disk_that_keeps_no_owners_is_said')):
        fixed = chk in safety
        real = MAC_REAL.get(str(n)) if mac_ev else None
        rows.append(item(n, t, ('CLOSED' if real and real[0] else 'CLOSED (Pi)') if fixed else 'OPEN',
                         ('fixed against fakes, tests/mac/check-mac-safety.py %s (with a control); ' % chk if fixed else '')
                         + (('real Mac: ' + real[1]) if real else 'never run on a Mac' if not mac_run else 'see tests/mac/REAL-RUN.md')))
    rec5 = exists('dist/rec/win-hashes.txt')
    rows.append(item(11, 'Windows: watcher race window; FileIdInfo key == os.stat key not checked directly',
                     'ONLY-ON-REAL-OS',
                     'second-volume store: CLOSED by recorded run 5 (D: undo restored 5 of 5, dist/rec/win-hashes.txt %s); '
                     'the race and the key equality are not checked on Windows' % ('present' if rec5 else 'missing')))
    ins = text('install.sh')
    ui_default = re.search(r'^if \[ -f "\$HERE/ui/install-ui.sh" \]', ins, re.M) and 'SK_WINDOW' not in ins
    rows.append(item(12, 'Linux tray never run in a real login session (GNOME/KDE/Wayland)', 'OPEN' if ui_default else 'CLOSED',
                     'install.sh sets up the Linux window/tray by default: %s (decided: Linux is command line only)'
                     % ('yes' if ui_default else 'no')))
    readme = text('README.md')
    lim = '## Limits, said plainly' in readme
    db = text('tests/db-cli-20261116.txt')
    db_ok = bool(re.search(r'^Step 2 .*: PASS', db, re.M)) and bool(re.search(r'^Step 3 .*: PASS', db, re.M))   # lists AND undoes by number
    # row 13, 22 Nov: the preview is the engine's dry run of the go-back (6f03672); the database-lines half is moot
    dry_code = ('class DryUndoer(Undoer)' in text('skd/daemon.py') and 'def plan_back(' in text('skd/mac.py')
                and "'dry_back': True" in text('skd/win.py') and 'def back_plan(' in text('ui/words.py'))
    dctl = text('tests/dry-run-control-20261122.txt')
    dsec = dict((m.group(1), m.group(2)) for m in re.finditer(r'^=+ (.+?)\n(.*?)(?=^=+ |\Z)', dctl, re.M | re.S))
    def dpass(k):
        t = next((v for h, v in dsec.items() if h.startswith(k)), '')
        return bool(re.search(r'^(ok   all passed|\d+ ok, 0 FAIL)$', t, re.M))
    def dfail(k):
        t = next((v for h, v in dsec.items() if h.startswith(k)), '')
        return bool(re.search(r'^(FAIL \d+:|\d+ ok, [1-9]\d* FAIL)', t, re.M))
    dctl_ok = (
        dpass('Linux engine, tests/') and dpass('Windows code paths') and dpass('Mac code paths')
        and dfail('Linux engine, same check, PARENT') and dfail('Windows, same check, PARENT') and dfail('Mac, same check, PARENT'))
    dvm = text('tests/agent/real/real-runs/linux-dryrun-20261122/vm119-dryrun-vs-back.txt')
    dvm_ok = bool(re.search(r'^RESULT: (\d+) places in the preview, 0 differ from the go-back; not-put-back rows the same; '
                            r'preview wrote nothing: yes$', dvm, re.M)) and 'probe exit 0' in dvm
    lin_cli = not ui_default
    # round-1 finding 1 (22 Nov): sk asked a pre-row-13 service for a dry run without asking whether it can; that
    # service did the go-back. Now the Linux status says dry_back and sk asks status first (control on the parent 75b1b12).
    old_code = ('"dry_back": True' in text('skd/daemon.py') and 'st.get("dry_back") is not True' in text('skd/cli.py'))
    octl = text('tests/dry-run-old-service-control-20261122.txt')
    osec = octl.split('==================== CONTROL', 1)
    octl_ok = (len(osec) == 2 and bool(re.search(r'^ok   all passed$', osec[0], re.M))
               and bool(re.search(r'^FAIL \d+: old_disk_unchanged', osec[1], re.M))
               and exists('tests/dblines/check-back-dry-run-old-service-linux-extra.sh'))
    # real Windows, run 20 (VM 118): both judges PASS, the previews wrote nothing, and the preview's new-file words fixed
    def wjudge(part):
        return bool(re.search(r'^RESULT: PASS; .*preview wrote nothing: yes$', text('sandbox/winrec/run-20/judge-%s.txt' % part), re.M))
    wctl = text('tests/win/dry-run-words-control-20261122.txt')
    wfix = ('dry=True' in text('skd/win.py') and 'preview_says_new_files_will_be_left' in text('tests/win/check-win-dry-run.py')
            and 'FAIL preview_says_new_files_will_be_left' in wctl and '9 ok, 0 FAIL' in wctl)
    win20 = ('Real Windows, run 20 on VM 118 (sandbox/winrec/README.md findings 153-159, run-20/): 13 places in C:\\Users\\dev and D: '
             '(deletes up to 3 MB and a folder, truncate-overwrite, save-over by rename, edits in place on C: and D:, new files, '
             'one copy deleted by hand so x.txt cannot come back); `sk back mN --dry-run` as administrator and the window\'s preview '
             'through its api as dev, then the real go-back: part 1 `sk back m1` on 0.2.599 (judge-a.txt: %s), part 2 the window\'s '
             'own go-back as dev on 0.2.600 (judge-b.txt: %s): each place the previews named holds the said SHA-256 (equal to the '
             'bytes before the wreck), x.txt and the new files as the wreck left them; the previews wrote nothing (files, '
             'bookmarks, old diary lines, no diary line of the run, no go-back folder in the store; ScriptKitty\'s copy list lost '
             'nothing and gained only copies of its own schedule, each after changes in dev\'s profile; control with no preview: '
             'the same diary and store churn, run-20/ctl-b.txt); installed win.py/words.py/server.py SHA-256 equal to the branch both times; '
             'AppData places outside the run NOT measured. Found there: the preview said new files "were left" before anything '
             'was done; now "will be left" (skd/win.py _left_new dry; tests/win/dry-run-words-control-20261122.txt: parent 75b1b12 '
             '8 ok 1 FAIL, branch 9 ok: %s)'
             % ('PASS' if wjudge('a') else 'NOT PASS', 'PASS' if wjudge('b') else 'NOT PASS', 'present' if wfix else 'NOT as required'))
    # 22 Nov: the same on GitHub's real Mac, run 20 (45031795957), tests/mac/real/real-dryrun.sh; its judge's control on
    # the Pi's Mac stand-ins (tests/mac/dryrun-real-control-20261122.txt): this tree 14 ok / parent f11b664 9 FAIL
    dmac = text('tests/mac/real-runs/run-20/dryrun.txt')
    dmac_ok = bool(re.search(r'^14 ok, 0 FAIL$', dmac, re.M)) and 'ok    window_preview_is_the_plan' in dmac
    dmctl = text('tests/mac/dryrun-real-control-20261122.txt')
    dmctl_ok = bool(re.search(r'^14 ok, 0 FAIL\nexit 0$', dmctl, re.M)) and bool(re.search(r'^\d+ ok, [1-9]\d* FAIL\nexit 1$', dmctl, re.M))
    # row 13's tails: the press says where it was not what its preview said (Windows run 20 finding 154), and a gone
    # copy's reason names who only from evidence (finding 158); controls on the parent e992055; real Windows run 21
    pcode = all('def promise_differs(' in text(f) and 'def promise_token(' in text(f) for f in ('skd/daemon.py', 'skd/win.py', 'skd/mac.py')) \
        and '"differs"' in text('ui/words.py') and 'def shadow_gone_why(' in text('skd/win.py') and '--as-tried' in text('skd/cli.py')
    pctl = text('tests/preview-promise-control-20261122.txt')
    psec = dict((m.group(1), m.group(2)) for m in re.finditer(r'^=+ (.+?)\n(.*?)(?=^=+ |\Z)', pctl, re.M | re.S))
    def pres(k, parent):
        t = next((v for h, v in psec.items() if h.startswith(k) and (('PARENT' in h) == parent)), '')
        m = re.search(r'^(\d+) ok, (\d+) FAIL$', t, re.M)
        return (int(m.group(1)), int(m.group(2))) if m else None
    pkeys = ('Windows promise', 'Windows gone-why', 'Linux promise', 'Mac promise')
    pctl_ok = all(pres(k, False) and pres(k, False)[1] == 0 and pres(k, True) and pres(k, True)[1] > 0 for k in pkeys)
    pnums = '; '.join('%s %s ok / parent %s' % (k, (pres(k, False) or ('?',))[0], ('%d ok %d FAIL' % pres(k, True)) if pres(k, True) else '?')
                      for k in pkeys)
    def rj(n):
        return bool(re.search(r'^RESULT: PASS; 10 planned places, 1 not put back, 0 wrong$', text('sandbox/winrec/run-21/judge-%d.txt' % n), re.M))
    b1, b2 = text('sandbox/winrec/run-21/back-1-read.txt'), text('sandbox/winrec/run-21/back-2-read.txt')
    run21 = (rj(1) and rj(2) and 'engine restored=10 not_restored=1 differs=1' in b1 and 'line: c.txt changed at' in b1
             and 'engine restored=10 not_restored=1 differs=0' in b2 and 'preview' not in b2.split('head:', 1)[-1]
             and 'what removed it is not known' in text('sandbox/winrec/run-21/preview-1-read.txt'))
    # run 22: the window's asks waited for whole ticks of the service's loop (fix 165c0b5, control on the parent d341b17);
    # the as-tried reasons finding measured (it does not hold; guard check with a planted control)
    tctl = text('tests/win-ask-turn-control-20261122.txt').split('(CONTROL)')
    turn_ok = ('k.between = views.asks_now' in text('skd/win.py') and len(tctl) == 2
               and bool(re.search(r'^4 ok, 0 FAIL\nexit 0$', tctl[0], re.M)) and bool(re.search(r'^\d+ ok, [1-9] FAIL\nexit 1$', tctl[1], re.M)))
    actl = text('tests/win-astried-reasons-control-20261122.txt')
    astried_ok = bool(re.search(r'PLANTED.*?^2 ok, 1 FAIL$', actl, re.M | re.S)) and actl.count('3 ok, 0 FAIL') == 2
    def r22j(n):
        return bool(re.search(r'^RESULT: PASS; 10 planned places, 1 not put back, 0 wrong$', text('sandbox/winrec/run-22/b-judge-%d.txt' % n), re.M))
    r22 = text('sandbox/winrec/run-22/asks-all.txt')
    r22w = [float(x) for x in re.findall(r'"waited": ([0-9.]+)', r22.split('"pid": 5392')[-1])] if '"pid": 5392' in r22 else []
    run22 = (r22j(1) and r22j(2) and len(r22w) == 6 and max(r22w) < 5
             and 'installed files equal to the branch at 165c0b5: 18 of 18' in text('sandbox/winrec/run-22/b-sha-vs-branch.txt')
             and 'line: c.txt changed at' in text('sandbox/winrec/run-22/b-back-1-read.txt'))
    # the same kept-to promise on a real Linux (VM 119) and a real Mac (run 22): the as-tried go-back's words, file by file
    lp = text('tests/agent/real/real-runs/linux-promise-20261122/vm119-promise.txt')
    lin_p = (bool(re.search(r'^RESULT ROUND 1: PASS; 10 places in the preview, 0 not as expected file by file; 3 of 3 differences '
                            r'named rightly, nothing else named: yes; exit 1$', lp, re.M))
             and bool(re.search(r'^RESULT ROUND 2: PASS; \d+ places in the preview, 0 not as said file by file; nothing about the '
                                r'preview said: yes', lp, re.M)) and 'probe exit 0' in lp
             and '4b5a04fb1dc9d8bd1b04a93a7ca4be14146ed427f06954e5f7df217dfb140e45  /usr/local/lib/scriptkitty/daemon.py' in lp)
    mp = text('tests/mac/real-runs/run-23/promise.txt')
    mac_need = ('a1_names_inplace', 'a1_names_keepA', 'a1_names_nothing_else', 'a1_files_as_at_the_bookmark', 'a2_says_nothing_extra',
                'w1_names_keepB', 'w1_reply_lines_are_the_engines', 'w2_says_nothing_extra')
    mac_p = (bool(re.search(r'^18 ok, 5 FAIL$', mp, re.M)) and all(re.search(r'^ok    %s:' % n, mp, re.M) for n in mac_need)
             and 'over.txt changed at 16:19:35, after the preview; it was not put back, as the preview said.' in mp)
    # run 23 showed the go-back leaving PATH.sk-tmp-PID and then "File exists" (skd/mac.py _put_link); fixed, control on d1aad93
    tl = text('tests/mac/back-twice-link-control-20261122.txt').split('==================== CONTROL', 1)
    # (row m6 then replaced the put-back by a new file made from the kept link, which never meets the place as the same file)
    tl_ok = (('os.unlink(tmp)' in text('skd/mac.py') or 'p.clone_out(link, tmp)' in text('skd/mac.py')) and len(tl) == 2 and bool(re.search(r'^4 ok, 0 FAIL$', tl[0], re.M))
             and bool(re.search(r'^1 ok, 3 FAIL$', tl[1], re.M)) and 'File exists' in tl[1]
             and exists('tests/mac/check-mac-back-twice-link-extra.sh'))
    # Mac run 22 (broke on its job) showed root's `sk back` and the window's preview in the service's first look saying
    # nothing would be or was put back; fixed (skd/mac.py first_look_refusal, ui/server.py), control on the parent d341b17
    flk = text('tests/mac/back-first-look-control-20261122.txt').split('==================== CONTROL', 1)
    flk_ok = ('def first_look_refusal(' in text('skd/mac.py') and 'still taking its first look' in text('ui/server.py')
              and len(flk) == 2 and bool(re.search(r'^6 ok, 0 FAIL$', flk[0], re.M)) and bool(re.search(r'^2 ok, 4 FAIL$', flk[1], re.M))
              and exists('tests/mac/check-mac-back-first-look-extra.sh'))
    # run 24 (45050084606, branch w30-promise-macrun 9aee8e4): the same rounds with row m6's fix, ecb4791 and d1aad93 installed
    r24 = text('tests/mac/real-runs/run-24/promise.txt')
    r24_ok = (bool(re.search(r'^29 ok, 0 FAIL$', r24, re.M))
              and all(re.search(r'^ok\s+%s:' % n, r24, re.M) for n in ('tmp_no_names_left', 'tmp_no_file_exists', 'firstlook_refused',
                                                                       'w1_names_over', 'w2_says_nothing_extra'))
              and '7f6eeaecd2456512d5d051e1c1e0bfec2b362f4783c7dc4f1c59a0aef5c8ac06  /Library/Application Support/ScriptKitty/mac.py'
              in text('tests/mac/real-runs/run-24/install.txt'))
    r24_words = (('Real Mac run 24 (45050084606, tests/mac/real-runs/run-24/RUN.txt; mac.py 7f6eeaec... installed = the branch '
                  'w30-promise-macrun at 9aee8e4): the same four rounds, judge 29 ok 0 FAIL: no NAME.sk-tmp-* after any round and no '
                  '"File exists" (ecb4791 shown on a Mac); in the service\'s first look `sudo sk back 10m --dry-run` said rc 2 "ScriptKitty '
                  'is still taking its first look ... it was not tried. Nothing was changed." (d1aad93 shown on a Mac; the window\'s preview '
                  'in the first look not asked); the window\'s W1 named over.txt "put it back as the preview said" since its preview '
                  'planned it this time, the judge now reading what that preview said; every file at the bookmark\'s SHA-256 after every round')
                 if r24_ok else ('Real Mac run 24: NOT as recorded' if r24 else 'no run 24'))
    # runs 25-26: the window's go-back preview and its "changed after the preview" words, shot from a real Mac's screen
    rs = text('tests/mac/real-runs/run-26/room-shots.txt')
    r26_ok = (MAC_PY_AF1 in text('tests/mac/real-runs/run-26/install.txt')
              and 'e86f29a9bae27e387d34957bf34bb3995a3716fd437f610750d0ab1cda5c6c3d  /Library/Application Support/ScriptKitty/ui/web/room.js'
              in text('tests/mac/real-runs/run-26/install.txt')
              and 'SHOT 1 shot-room-preview.png taken' in rs and 'SHOT 2 shot-room-goback.png taken' in rs
              and bool(re.search(r'the preview card after .*Go back to yesterday 21:55\? I tried a go-back .* changing nothing\. It would leave '
                                 r'4 files put back\..*Buttons: Go back, Not now', rs))
              and 'b.txt changed at 00:09:02, after the preview; the go-back put it back as the preview said, so that later change was '
                  'undone too.' in rs
              and exists('tests/mac/real-runs/run-26/shot-room-preview.png') and exists('tests/mac/real-runs/run-26/shot-room-goback.png'))
    r24_words += ('; ' + ('REAL MAC runs 25-26 (45085614258, 45086788448; tests/mac/real-runs/run-25/RUN.txt, run-26/RUN.txt; mac.py and '
                          'ui/web/room.js installed = the branch): the room in Chrome as an --app window on the running window\'s own '
                          'address. Run 25 found no "Go back to here" sign by ArrowLeft (one moment: ui/moments.py merges changes under '
                          '600 s apart, its time the last one; my script\'s miss). Run 26: a click on the thread away from the knot '
                          'brought the sign, a click on it the preview card, READ on shot-room-preview.png: "Go back to yesterday 21:55? '
                          'I tried a go-back to yesterday 21:55 just now, changing nothing. It would leave 4 files put back. I keep a '
                          'bookmark first, so you can take it back." [Go back] [Not now]; b.txt then written in place, Go back clicked; '
                          'READ on shot-room-goback.png: "Put back 4 files in 0.3 s. This is not just what the preview said, in 1 place: '
                          'b.txt changed at 00:09:02, after the preview; the go-back put it back as the preview said, so that later '
                          'change was undone too. There is more I can\'t show here. The notebook has it." [Take it back] [Open the '
                          'notebook] [OK]; each as #said logged. Its last line "There is more I can\'t show here" came from row m6\'s new '
                          'reply key made_as, which ui/words.py did not know, so it was said as "also said". Shown on the Pi by '
                          'tests/mac/check-mac-ui.py with the same words.py: the parent cef1970 has 54 ok 2 FAIL with also_said '
                          'made_as, and this tree 56 ok once made_as is known (tests/mac/made-as-words-control-20261123.txt). The '
                          'Mac\'s reply itself was not logged. Not measured there: the files\' SHA-256 after that go-back, which 4 '
                          'files, a hand on the mouse (DevTools mouse events at the drawn boxes)'
                          if r26_ok else 'Real Mac run 26 (the room on screen): NOT as recorded'))
    # run 27 (45117043627): main 94c90fe end to end on a real Mac; the room still said "There is more ..." (the Mac's
    # take-back step); fixed (skd/mac.py sends it as `before`), control on 94c90fe
    r27 = text('tests/mac/real-runs/run-27/run27.txt')
    r27i = text('tests/mac/real-runs/run-27/install.txt')
    rm27 = text('tests/mac/room-more-control-20261123.txt').split('==================== CONTROL', 1)
    r27_ok = ('019228fb0b95ee637872e9455a9299aa94235eebf254ed499e7e41b03e9bbfde  /Library/Application Support/ScriptKitty/mac.py' in r27i
              and 'e56f134998ea4bc0fca9e222386db1286cc4fd21310e0f07992df379e582e2ec  /Library/Application Support/ScriptKitty/ui/words.py' in r27i
              and 'RESULT judge: 7 of 8 files the same in SHA-256 and mode as before the wreck' in r27
              and 'mode.txt: before 644' in r27 and 'SHA-256 SAME, mode DIFF' in r27
              and '1 file whose bytes stay and whose settings are put back' in r27
              and '"There is more I can\'t show here" PRESENT' in r27
              and exists('tests/mac/real-runs/run-27/shot-room-preview.png') and exists('tests/mac/real-runs/run-27/shot-room-goback.png')
              and exists('tests/mac/real-runs/run-27/RUN.txt'))
    rm27_ok = ('reply["before"] = mk' in text('skd/mac.py') and len(rm27) == 2 and bool(re.search(r'^3 ok, 0 FAIL$', rm27[0], re.M))
               and bool(re.search(r'^1 ok, 2 FAIL$', rm27[1], re.M)) and exists('tests/mac/check-mac-room-more-extra.sh'))
    r24_words += ('; ' + ('REAL MAC run 27 (45117043627, tests/mac/real-runs/run-27/RUN.txt; the installed mac.py 019228fb..., ui/words.py '
                          'e56f1349... and room.js e86f29a9... = main 94c90fe, with e9bc32c): the one-liner install, the cat in the menu '
                          'bar (shot-menubar.png read), a wreck of 8 files (2 deletes, an overwrite by rename, an edit in place, a folder '
                          'removed, a chmod), the person\'s own undo of that line through the window\'s api ("Put back 6 files in 0.8 s.", '
                          'all 6 the same SHA-256 and mode), then the room\'s go-back preview, READ on shot-room-preview.png: "... It would '
                          'leave 2 files put back, 1 file whose bytes stay and whose settings are put back and 6 places as they are now. ..." '
                          '(the settings words there, no 1 with a plural); the go-back, READ on shot-room-goback.png: "Put back 9 files in '
                          '0.1 s. This is not just what the preview said, in 1 place: inplace.txt changed at 05:22:25, after the preview; '
                          '... There is more I can\'t show here. The notebook has it."; judged by SHA-256 and mode against before the '
                          'wreck: 7 of 8 the same, mode.txt the same bytes but 600 against 644 (the Mac keeps no mode in its index, so a '
                          'chmod alone is not seen: a Mac limit). `sudo sk list` was not run (my script asked bare `sudo sk`, which '
                          'prints the help): whether it named the wreck there is not known. The "There is more" line came this time from '
                          'the Mac\'s reply step "To take this back: sudo sk back mN" (seen in run 27\'s undo reply), which room.js '
                          'saidMore() counts; e9bc32c fixed only made_as. Fixed: skd/mac.py sends that bookmark as `before`, which the '
                          'window shows as [Take it back]; tests/mac/check-mac-room-more.py (real engine, words.py, room.js saidMore '
                          'under node) this tree 3 ok, the parent 94c90fe 1 ok 2 FAIL (tests/mac/room-more-control-20261123.txt): %s. '
                          'Not on a real Mac yet (planned: tests/mac/NEXT-MAC-RUN.md P3, which logs the reply keys); whether anything else in that go-back reply also counted is not known (not logged)'
                          % ('present, passes, parent fails' if rm27_ok else 'NOT as required')
                          if r27_ok else 'Real Mac run 27: NOT as recorded'))
    # round 9: run 27's mode.txt (a chmod alone was not put back): the Mac index keeps (permissions, uid, gid) and a
    # chmod/chown alone is an attr line the go-back gives back; control on ff5c05f
    ch27 = text('tests/mac/chmod-alone-control-20261123.txt').split('==================== CONTROL', 1)
    chmod_ok = ('op="attr"' in text('skd/mac.py') and 'def set_settings(' in text('skd/mac.py') and len(ch27) == 2
                and bool(re.search(r'^8 ok, 0 FAIL$', ch27[0], re.M)) and bool(re.search(r'^0 ok, 8 FAIL$', ch27[1], re.M))
                and '+8.0 bytes per file' in ch27[1] and exists('tests/mac/check-mac-chmod-alone-extra.sh'))
    # the same round: a chmod under another name (moved away, chmodded, moved back), the limit check-mac-same-settings stated
    chr9 = text('tests/mac/chmod-renamed-control-20261123.txt').split('==================== CONTROL', 1)
    chren_ok = ('def _under_another_name(' in text('skd/mac.py') and len(chr9) == 2
                and bool(re.search(r'^4 ok, 0 FAIL$', chr9[0], re.M)) and bool(re.search(r'^1 ok, 3 FAIL$', chr9[1], re.M))
                and len(re.findall(r"^FAIL .*after the go-back {'perm': '0600'", chr9[1], re.M)) == 3 and exists('tests/mac/check-mac-chmod-renamed-extra.sh'))
    r24_words += ('; ' + ('Run 27\'s mode.txt (chmod 600, the same bytes, still 600 after the go-back), fixed on the Pi ('
                          'round 9): the cause, read in skd/mac.py at ff5c05f: the index held (dev, ino, size, mtime_ns) and '
                          'Engine._present returned when size and mtime were as last seen, so a chmod or chown alone wrote no line. '
                          'Now the index also holds (permissions, uid, gid), one shared tuple per distinct three (+8 bytes and about '
                          '+0.4 us per file, measured on the Pi over 94,248 real files with tests/mac/measure-mac-index-meta.py; no '
                          'extra system call), such a change is an attr line ("changed settings on 1 file") that keeps them, and a '
                          'go-back or undo gives them back after the bytes (set-id bits never; root gives an owner back only to the '
                          'person whose folder it is in; a person\'s own undo never gives a file away nor a group they are not in; '
                          'never through a second name, nor onto another file now at that place). tests/mac/check-mac-chmod-alone.py '
                          '(run 27\'s mode.txt: `sk list` names it, the preview says "its permissions go from 0600 to 0644", the '
                          'go-back gives 0644 with the same SHA-256 and its bookmark takes it back; undo by number; chgrp; a chmod then '
                          'an edit inside; both in one notice; another file now there; a second name; the person\'s own undo in the '
                          'window): this tree 8 ok, the parent ff5c05f 0 ok 8 FAIL (tests/mac/chmod-alone-control-20261123.txt): %s. '
                          'Not on a real Mac: whether FSEvents sends a notice for a chmod or chown alone is not known (FSEvents.h '
                          'documents ItemInodeMetaMod and ItemChangeOwner; the watcher takes any file path whatever its flags; no run '
                          'has logged one); the proof is planned in tests/mac/NEXT-MAC-RUN.md. A file renamed, chmodded under the new '
                          'name and renamed back (its kept link is that same file, so it came back 0600 and was "already as it was"): '
                          'fixed on the Pi the same round: the rename writes an attr line when the settings changed since the last '
                          'notice, and collect matches the kept link ("<dev>-<ino>") to the first chmod line of that inode under any '
                          'name (_under_another_name), so the go-back gives 0644 after the bytes and the preview says "settings put '
                          'back"; tests/mac/check-mac-chmod-renamed.py (the chmod in its own notice, in the rename\'s, left under the '
                          'other name, and a rename with no chmod saying no settings): this tree 4 ok, the parent e94955d 1 ok 3 FAIL, '
                          'each FAIL showing d.txt 0600 after the go-back (tests/mac/chmod-renamed-control-20261123.txt): %s. Not '
                          'covered: `sudo sk undo N` of that chmod line alone once the file has another name again (it says the file '
                          'is not there); a change of owner to another uid was not made on the Pi (root is the test user)'
                          % ('present, passes, parent fails' if chmod_ok else 'NOT as required',
                             'present, passes, parent fails' if chren_ok else 'NOT as required')))
    # VM 119 round 2 said a move that ended where it began as "moved back: d.txt (from d.txt)" and "Moved 2 things
    # back"; now said as left as it is, and the count is things that end elsewhere (Undoer.net_moved); control on adb9e20
    nm = text('tests/net-move-words-control-20261122.txt').split('===== FIX', 1)
    netmove_ok = ('def net_moved(' in text('skd/daemon.py') and 'left as it is' in text('skd/cli.py') and len(nm) == 2
                  and bool(re.search(r'^9 ok, 5 FAIL$', nm[0], re.M)) and bool(re.search(r'^14 ok, 0 FAIL$', nm[1], re.M))
                  and exists('tests/dblines/check-back-net-move-linux-extra.sh'))
    # a checker's three points on 195fba9, measured with the real engines and fixed (52b1765); control on d7b88bf
    mc = text('tests/move-chain-words-control-20261123.txt')
    msec = dict((m.group(1), m.group(2)) for m in re.finditer(r'^===== (.+?) =====\n(.*?)(?=^===== |\Z)', mc, re.M | re.S))
    def mres(name, parent):
        t = next((v for h, v in msec.items() if name in h and h.startswith('PARENT' if parent else 'FIX')), '')
        m = re.search(r'^(\d+) ok, (\d+) FAIL$', t, re.M)
        return (int(m.group(1)), int(m.group(2))) if m else None
    mnames = (('check-back-move-chain-linux', 'Linux'), ('check-mac-move-back', 'Mac'), ('check-win-move-back', 'Windows'))
    mctl_ok = all(mres(n, False) and mres(n, False)[1] == 0 and mres(n, True) and mres(n, True)[1] > 0 for n, _ in mnames)
    mnums = '; '.join('%s %s ok / parent %s' % (w, (mres(n, False) or ('?',))[0],
                                               ('%d ok %d FAIL' % mres(n, True)) if mres(n, True) else '?') for n, w in mnames)
    movechain_ok = (mctl_ok and 'def start_of(' in text('skd/daemon.py') and 'moved back with its folder' in text('skd/cli.py')
                    and 'already as it was' in text('skd/mac.py') and 'already as it was' in text('skd/win.py')
                    and all(exists('tests/%s/%s-extra.sh' % (d, n)) for d, n in (('dblines', 'check-back-move-chain-linux'),
                                                                               ('mac', 'check-mac-move-back'),
                                                                               ('win', 'check-win-move-back'))))
    lw = text('tests/agent/real/real-runs/linux-words-20261123/vm119-words.txt')
    lin_w = (bool(re.search(r'^RESULT ROUND 1: PASS; ', lw, re.M))
             and bool(re.search(r'^RESULT ROUND 2: PASS; .*the move words as expected: yes', lw, re.M))
             and bool(re.search(r'^RESULT ROUND 3: PASS; 7 printed places, 0 judged wrong or missing; 0 files not at the '
                                r"bookmark's SHA-256", lw, re.M)) and 'probe exit 0' in lw
             and '5c5703d21685051c5c65f6f83fb984af8f15fa2aaaac1747071c539e129ff3dc  /usr/local/lib/scriptkitty/daemon.py' in lw)
    # finding 173: tick's keep-time prune deletes and make_copy's look after a failed delete had no turn for the asks
    pr = text('tests/win-ask-turn-prune-control-20261122.txt').split('===== FIX', 1)
    wsrc = text('skd/win.py')
    prune_ok = ('each delete is a PowerShell call: the asks go first (finding 173)' in wsrc
                and 'the look after a failed delete is one more PowerShell call (finding 173)' in wsrc and len(pr) == 2
                and bool(re.search(r'^4 ok, 2 FAIL$', pr[0], re.M)) and bool(re.search(r'^6 ok, 0 FAIL$', pr[1], re.M)))
    # README findings 170 and 174-176: the copy-list look only when something can have changed (a minute apart, sooner
    # while a missing copy waits for its second look, one look for every disk); control in four parts, real run 23 on VM 118
    qc = dict((m.group(1).split(':')[0], m.group(2)) for m in re.finditer(r'^===== (.+?)\n(.*?)(?=^===== |\Z)',
                                                                         text('tests/win-quiet-looks-control-20261122.txt'), re.M | re.S))
    def qres(k):
        m = re.search(r'^(\d+) ok, (\d+) FAIL$', qc.get(k, ''), re.M)
        return (int(m.group(1)), int(m.group(2))) if m else None
    quiet_ok = ('LOOK_EVERY = 60.0' in text('skd/win.py') and 'def _look_due(' in text('skd/win.py')
                and qres('CONTROL') == (3, 3) and qres('CONTROL 2') == (5, 1) and qres('CONTROL 3') == (5, 1) and qres('FIX') == (6, 0)
                and exists('tests/win/check-win-quiet-looks-extra.sh'))
    r23 = 'sandbox/winrec/run-23/'
    run23 = ('PowerShell calls ended in the window: 14 ' in text(r23 + 'd-quiet-read.txt')
             and 'PowerShell calls ended in the window: 778 ' in text(r23 + 'a2-quiet-read.txt')
             and 'mean 1.35' in text(r23 + 'd-quiet.txt') and 'mean 13.85' in text(r23 + 'a2-quiet.txt')
             and 'installed files equal to the branch at 0dc7981: 18 of 18' in text(r23 + 'd-sha-vs-branch.txt')
             and text(r23 + 'a-judge.txt').startswith('ok') and 'RESULT: PASS;' in text(r23 + 'a-judge.txt')
             and 'RESULT: PASS;' in text(r23 + 'b-judge.txt')
             and 'NOT AS PREVIEWED: c.txt changed at 19:39:46, after the preview' in text(r23 + 'b-astried.txt')
             and all(exists(r23 + 'shots/%s.png' % n) for n in ('03-notebook-preview', '05-goback-answer-words')))
    w23 = (('Real Windows run 23 on VM 118 (README findings 174-180, run-23/): the cut look found two faults there, fixed with '
            'checks: fe720de died at the second disk (TypeError), c426ef6 looked once a minute for each disk; the branch 0dc7981 '
            '(0.2.637, installed files 18 of 18 SHA-256 equal to it) in a quiet 10 minutes: 14 PowerShell calls (12 the look) and '
            'the whole machine 1.35%% busy, against the parent d7b88bf measured again later in the same boot: 778 calls (all the '
            'look) and 13.85%% (its first window, soon after boot, 35.75%% with Windows likely busy too); Pi check '
            'tests/win/check-win-quiet-looks.py (at most 2 looks a disk a minute, one serving both disks) with control '
            '(tests/win-quiet-looks-control-20261122.txt: d7b88bf 3 FAIL, fe720de 1, c426ef6 1, branch 6 ok): %s. On screen, '
            'shots read: the notebook\'s preview, then after c.txt changed the go-back\'s "c.txt changed at 19:37:55, after '
            'the preview; the go-back put it back as the preview said, so that later change was undone too." and "Not back: '
            'C:\\Users\\dev\\r23\\x.txt: the shadow copy that held it is gone; what removed it is not known" (the preview says '
            'only that x.txt cannot come back, the reason after the press), files as said (a-judge.txt PASS); `sk back m5 '
            '--dry-run` then c.txt written then `sk back m5 --as-tried` as an administrator: "NOT AS PREVIEWED: c.txt changed at '
            '19:39:46, after the preview; ..." (exit 1), and the same line for a Windows-own file in AppData that PowerShell '
            'rewrote, 15 of 15 files at m5 (b-judge.txt PASS). Not done there: Windows clearing only a copy that is not ours '
            '(no restore point could be made, finding 179); a busy period\'s load.')
           % ('present, passes, parents fail' if quiet_ok else 'NOT as required')) if run23 else 'Real Windows run 23: not as recorded'
    # README finding 178: `sk back --as-tried` said PowerShell's own AppData file among the person's NOT AS PREVIEWED lines
    oc = text('tests/win-astried-own-control-20261122.txt').split('== the branch', 1)
    own_ok = ('def _say_differs(' in wsrc and "x['churn'] = kind" in wsrc and 'CHURN_WORDS' in text('ui/words.py')
              and 'differs_mine' in text('ui/words.py') and exists('tests/win/check-win-astried-own-extra.sh') and len(oc) == 2
              and bool(re.search(r'^3 ok, 5 FAIL$', oc[0], re.M)) and bool(re.search(r'^8 ok, 0 FAIL$', oc[1], re.M)))
    w23 += (' Finding 178 (that Windows-own line among the person\'s): `sk back --as-tried` now says Windows\' own files in one '
            'counted line, "NOT AS PREVIEWED: and 1 of Windows\' own files in AppData (they change by themselves; --all lists '
            'them)", each one listed under --all and --json; the window\'s words count them the same way (the window\'s own '
            'go-back leaves those files for an administrator, so its reply does not name them at all); Pi check '
            'tests/win/check-win-astried-own.py with control on the parent 7c929b9 (tests/win-astried-own-control-20261122.txt: '
            '8 ok / parent 3 ok 5 FAIL): %s.' % ('present, passes, parent fails' if own_ok else 'NOT as required'))
    # README findings 181-192: real Windows run 24, the whole path on the screen (Setup through UAC, the room from the cat,
    # a wreck and the plant's tap, the notebook's Undo, a go-back through the preview, Settings > Apps uninstall); four faults
    # of the tap and the put-back found there and fixed, each with a Pi check and a control
    def ctl_counts(path):
        return [(int(a), int(b)) for a, b in re.findall(r'^(\d+) ok, (\d+) FAIL$', text(path), re.M)]
    msrc = text('ui/moments.py')
    tap_ok = ('def same_burst(' in msrc and 'while grew:' in msrc and 'reversed(down)' in msrc
              and 'def same_write(' in wsrc and 'def set_owner(' in wsrc and 'k.dirty[plat.volume_of(path)] = True' in wsrc
              and exists('tests/win/check-win-tap-burst-extra.sh') and exists('tests/win/check-win-tap-again-extra.sh')
              and ctl_counts('tests/win-tap-burst-control-20261122.txt') == [(4, 2), (5, 1), (6, 0)]
              and ctl_counts('tests/win-tap-again-control-20261122.txt') == [(0, 6), (5, 1), (6, 0)])
    r24 = 'sandbox/winrec/run-24/'
    run24 = ('installed files equal to the branch at 23b854f: 18 of 18' in text(r24 + 'k-sha-vs-branch.txt')
             and 'a9f7df49671811264854a2c9f66ea0e46530fe7d97c87578670731dc4b43c1a2' in text(r24 + 'k-dl.txt')
             and all('RESULT: PASS;' in text(r24 + f) for f in ('m-judge-tap.txt', 'n-judge-undo.txt', 'o-judge-back.txt'))
             and 'C:\\Program Files\\ScriptKitty: gone' in text(r24 + 'q-unin.txt')
             and all(exists(r24 + 'shots/%s.png' % n) for n in ('19-room-from-the-cat-0.2.653', '21-plant-tipped-wreck6-0.2.653',
                                                               '22-plant-stood-up-wreck6', '24-notebook-undo-one-line',
                                                               '26-goback-preview', '28-after-the-goback', '35-uninstall-complete')))
    w23 += ((' Real Windows run 24 on VM 118 (README findings 181-192, run-24/), the whole path on the screen as dev on 0.2.653 '
             '(23b854f; installer SHA-256 a9f7df49... equal on the Pi and the VM, installed files 18 of 18 equal to it): Setup.exe '
             'from Downloads through SmartScreen and UAC, the room from the cat, a wreck of 8 files, the plant tipped and one tap '
             'stood it up with 12 of 12 files at their SHA-256 before (m-judge-tap.txt), the notebook\'s Undo of one line '
             '(n-judge-undo.txt), a go-back to bookmark m18 through the preview ("It would leave 5 files put back."; after: "Put '
             'back 5 files in 0.1 s. I left one of Windows\' own files as it was ...") with 12 of 12 at the bookmark '
             '(o-judge-back.txt), Settings > Apps uninstall with Program Files\\ScriptKitty gone (q-unin.txt); shots read: %s. '
             'Four faults of the tap and the put-back found on the way, fixed, each with a Pi check and a control that fails on '
             'the parent: a small line of the same burst left out of the tap (182), one write written down twice put back in the '
             'wrong order (183), a put-back file left owned by SYSTEM so her next change there was not hers (184), a slow '
             'burst\'s last line left out (185), no copy after a put-back so the next edit in place could not be put back (186) '
             '(tests/win/check-win-tap-burst.py, check-win-tap-again.py; controls tests/win-tap-burst-control-20261122.txt '
             '7c929b9 4 ok 2 FAIL, d03b161 5 ok 1 FAIL, branch 6 ok; tests/win-tap-again-control-20261122.txt 6802b52 0 ok 6 '
             'FAIL, 6bea283 5 ok 1 FAIL, branch 6 ok): %s. Seen there, not changed: a new big moment can take a thing already '
             'lying down for an older open moment, so nothing new falls (187: one tap still put all 12 back); the preview does '
             'not name Windows\' own file the go-back then leaves (189); the notebook showed new lines only after F5 (190, how '
             'often it reads them again not known).')
            % ('present (19, 21, 22, 24, 26, 28, 35)' if run24 else 'NOT as recorded',
               'present, passes, parents fail' if tap_ok else 'NOT as required'))
    # README findings 193-197: run 24's findings 189 and 190 fixed, a checker's bound on the chained burst and its nit
    # on Views.same_write, each with a Pi check and a control that fails on the parent; real Windows run 25 shows them
    nsrc, wosrc = text('ui/web/notes.js'), text('ui/words.py')
    r25fix = ('function every()' in nsrc and 'd.poll_seconds' in nsrc and 'def system_left_words(' in wosrc
              and "I would leave " in wosrc and 'BURST_SPAN' in msrc and 'STREAM_LINES' in msrc and 'def ctime(' in wsrc
              and "a.get('ct'), b.get('ct')" in wsrc
              and all(exists('tests/win/check-win-%s-extra.sh' % n) for n in ('notebook-fresh', 'preview-own', 'burst-bound',
                                                                            'same-write'))
              and ctl_counts('tests/win-notebook-fresh-control-20261123.txt') == [(3, 4), (7, 0)]
              and ctl_counts('tests/win-preview-own-control-20261123.txt') == [(0, 3), (3, 0)]
              and ctl_counts('tests/win-burst-bound-control-20261123.txt') == [(1, 4), (5, 0)]
              and ctl_counts('tests/win-same-write-control-20261123.txt') == [(1, 3), (4, 0)])
    r25 = 'sandbox/winrec/run-25/'
    run25 = ('installed files equal to the branch at 57bfac5: 18 of 18' in text(r25 + 'a-sha-vs-branch.txt')
             and 'ac7637f6c65436a3bbbb6c397e48969681fb352821bb6a0896046c38b3e5c71b' in text(r25 + 'a-setup.txt')
             and all('RESULT: PASS;' in text(r25 + f) for f in ('g-judge-back.txt', 'k-judge-tap.txt', 'n-judge-tap.txt'))
             and 'api/state ms: min 55, mean 148, max 1183' in text(r25 + 'h-statetime.txt')
             and all(exists(r25 + 'shots/%s.png' % n) for n in ('03-keep-line-by-itself', '05-answer-closed-w2-at-1795410183.5',
                                                               '06-w2-first-line-by-itself-1795410185.0',
                                                               '08-goback-preview-windows-own', '10-goback-answer',
                                                               '14-plant-tipped-w4-kept-time-copy', '15-plant-stood-up-w4')))
    w23 += ((' Run 24\'s 189 and 190 fixed, with a checker\'s two points on the tap (README 193-197, run-25/): the notebook '
             'reads its lines again by itself every poll_seconds (2 s), not over an open preview, panel or fold, and at once on '
             'Close (ui/web/notes.js); the go-back\'s preview counts Windows\' own files it would leave in one line, as its '
             'reply does (ui/words.py system_left_words); the chained burst takes no line further than BURST_SPAN (15 s) from '
             'the big lines and no file 3 or more small lines of the moment change, so an autosave or sync stream stays out '
             'of the tap while run 24\'s real bursts stay whole (ui/moments.py); a change line carries the file\'s change '
             'time ct and same_write needs it equal, so two copies that keep one last-write time and size are two writes '
             '(skd/win.py). Pi checks tests/win/check-win-notebook-fresh.py (headless, the room_smoke way), '
             'check-win-preview-own.py, check-win-burst-bound.py, check-win-same-write.py, controls on 94c90fe '
             '(tests/win-*-control-20261123.txt: parent 3 ok 4 FAIL / 0 ok 3 FAIL / 1 ok 4 FAIL / 1 ok 3 FAIL, branch 7 / 3 / '
             '5 / 4 ok): %s. Real Windows run 25 on VM 118, 0.2.665 (57bfac5; installer SHA-256 ac7637f6... on the Pi and the '
             'VM, installed files 18 of 18 equal to it), shots read: %s. A new line showed with no key pressed, 1.6 s after '
             'the wreck\'s time; api/state as dev 55 to 1183 ms (78 asks), so on that VM a line shows within 2 s plus up to '
             '1.2 s when nothing is open; the preview "I would leave 3 of Windows\' own files as they are" and the reply "I '
             'left 3 of Windows\' own files as they were", 11 of 11 files at the bookmark; a copy keeping x.txt\'s last-write '
             'time and size over it inside a wreck, then one tap: x.txt back to the bytes before (A), 11 of 11. Not fixed, '
             'measured there: NTFS gives a copy its SOURCE\'s change time, so two such copies from sources whose last-write '
             'time, change time and size are all equal still read as one write (how often that happens not known); an '
             'autosave under 2 s apart on the wreck\'s own drive folds into the wreck\'s line in the engine, before the room '
             'sees it; the notebook over an open panel was checked on the Pi only.')
            % ('present, passes, parents fail' if r25fix else 'NOT as required',
               'present (03, 05, 06, 08, 10, 14, 15)' if run25 else 'NOT as recorded'))
    # a checker on 52b1765 (round 6): "already as it was" compared bytes only; the go-back also puts owner, permissions
    # and time back (Mac clone_out, Windows the kept file itself, Linux an attr line's set_meta)
    sc = text('tests/same-settings-control-20261123.txt')
    ssec = dict((m.group(1), m.group(2)) for m in re.finditer(r'^===== (.+?) =====\n(.*?)(?=^===== |\Z)', sc, re.M | re.S))

    def sres(name, parent):
        t = next((v for h, v in ssec.items() if h.endswith(name) and (('PARENT' in h) == parent)), '')
        m = re.search(r'^(\d+) ok, (\d+) FAIL$', t, re.M)
        return (int(m.group(1)), int(m.group(2))) if m else None
    snames = (('check-back-settings-linux', 'Linux', 'dblines'), ('check-mac-same-settings', 'Mac', 'mac'),
              ('check-win-same-settings', 'Windows', 'win'))
    settings_ok = (all(sres(n, False) and sres(n, False)[1] == 0 and sres(n, True) and sres(n, True)[1] > 0 for n, _, _ in snames)
                   and 'def settings_change(' in text('skd/mac.py') and "row['settings']" in text('skd/win.py')
                   and 'def meta_change(' in text('skd/daemon.py') and 'settings put back' in text('skd/cli.py')
                   and all(exists('tests/%s/%s-extra.sh' % (d, n)) for n, _, d in snames))
    lin_set = real_cloud('linux-e2e-20261123',
                         ('vm119-probe-run2.txt', 'RESULT PREVIEW SAYS THE CHMOD: PASS (keep.sh: its permissions go from 0600 to 0755)'),
                         ('vm119-probe-run2.txt', 'settings put back: /home/dev/e2e/keep.sh (SHA-256 0620dc5597cafaf9; its bytes do '
                                                  'not change, its permissions go from 0600 to 0755)'),
                         ('vm119-probe-run2.txt', 'OK    keep.sh                before: 0620dc5597cafaf9 0755 1001:1001   now: '
                                                  '0620dc5597cafaf9 0755 1001:1001'),
                         ('vm119-install-run2.txt', '900c135ea85ed70db688bfe488d29bd6a7eb065fc82d92d3cce88ca847c0c4a5  daemon.py'))
    snums = '; '.join('%s %s ok / parent %s' % (w, (sres(n, False) or ('?',))[0],
                                               ('%d ok %d FAIL' % sres(n, True)) if sres(n, True) else '?') for n, w, _ in snames)
    settings13 = ('A checker on 52b1765 (round 6): the Mac and Windows preview said "already as it was" from size and '
                  'SHA-256 alone, and the Linux preview kept nothing of an owner/permissions line. Measured on the Pi with the real '
                  'engines (tests/same-settings-control-20261123.txt, the same checks in 7c929b9 and this tree; what is put back the '
                  'same in both): a Mac file put back by a first go-back and then chmod 0600 (or given another group) was "already as '
                  'it was" while the second go-back made it 0644 again (the kept link\'s settings, clone_out); a file with a kept COPY '
                  'stayed 0600 while called "already as it was"; on Windows a file saved again with the same bytes (a new file renamed '
                  'over it) was "already as it was" while the go-back set its last-write time back an hour; on Linux a file moved away '
                  'and back with a chmod between was "left as it is" and a chmod alone was not in the plan, while the go-back said '
                  '"Fixed settings on 1 file". Now the preview says it: "settings put back: d.txt (SHA-256 ..., ...: its bytes do not '
                  'change, its permissions go from 0600 to 0644)" (or "its owner and group go from ... to ...", "its last-write time goes '
                  'from ... to ..."), "bytes already as they were: f.txt (...: its permissions stay 0600 as they are now (0644 when it '
                  'was kept))" for a kept copy, and the window counts "1 file whose bytes stay and whose settings are put back" (or "1 '
                  'folder whose settings are put back"). Pi checks tests/dblines/check-back-settings-linux.py, '
                  'tests/mac/check-mac-same-settings.py, tests/win/check-win-same-settings.py (%s): %s. Shown on a real Linux: VM 119 run '
                  '2 (5682c11; tests/agent/real/real-runs/linux-e2e-20261123/vm119-probe-run2.txt, c8d6325\'s daemon.py and cli.py '
                  'installed, their SHA-256 matched to the branch on the Pi): keep.sh, chmod 600 by the agent with its bytes the same, '
                  'was said "settings put back: /home/dev/e2e/keep.sh (SHA-256 0620dc5597cafaf9; its bytes do not change, its '
                  'permissions go from 0600 to 0755)", and after the go-back ("Fixed settings on 1 file") it was 0755 with the same '
                  'SHA-256: %s. On a real Linux since round 9 (lane 823-1, below): an owner change to another user, a group change, a '
                  'folder\'s own settings line and a file moved away and back with a chmod between (that one needed a fix in '
                  'the watcher first). Not shown: a real Mac or Windows run of these words; on the Pi a change of OWNER to another '
                  'uid (needs root there: the group is changed instead); on '
                  'Windows the read-only and hidden attributes and who may open the file are not compared (not known); a Mac file '
                  'renamed, chmodded under its new name and renamed back: since round 9 its permissions come back and are said '
                  '(tests/mac/check-mac-chmod-renamed.py, below); a Linux extended-attribute line is not said in the plan.'
                  % (snums, 'present, passes, parent fails' if settings_ok else 'NOT as required',
                     'as recorded (RESULT PREVIEW SAYS THE CHMOD: PASS, keep.sh 0755 after)' if lin_set else 'NOT as recorded'))
    # round 6: "1 of these were made after that time" in the Mac window's preview; every count sentence searched
    cac = text('tests/count-agree-control-20261123.txt').split('===== FIX', 1)
    cnt_ok = (len(cac) == 2 and bool(re.search(r'^0 ok, 6 FAIL$', cac[0], re.M)) and bool(re.search(r'^6 ok, 0 FAIL$', cac[1], re.M))
              and 'def made_after_words(' in text('skd/mac.py') and exists('tests/words/check-count-agree-extra.sh'))
    cac2 = text('tests/count-agree-control2-20261123.txt').split('===== FIX', 1)
    cnt2_ok = (len(cac2) == 2 and bool(re.search(r'^26 ok, 5 FAIL$', cac2[0], re.M))
               and bool(re.search(r'^31 ok, 0 FAIL$', cac2[1], re.M)) and 'def scan_src(' in text('tests/words/check-count-agree.py'))
    lw2 = 'linux-words2-20261123'
    lin_w2 = real_cloud(lw2, ('vm119-probe.txt', 'RESULT COUNT WORDS: PASS'), ('vm119-probe.txt', 'RESULT ALL: PASS (8 of 8'),
                        ('vm119-probe.txt', "installed code, sk 1: ['1 file']"),
                        ('vm119-install.txt', '63c4f7800b7a6959f9e1ea321f176a29863b31f7997d9f980ea2e89d51c408e3  /opt/sk-e2e.tgz'),
                        ('vm119-install.txt', 'installed *.py: all 9 the same'))
    lin_pw2 = real_cloud(lw2, ('vm119-probe.txt', 'RESULT PREVIEW WORDS: PASS'),
                         ('vm119-probe.txt', 'already as it was: /home/dev/e2e/log.txt (SHA-256 8d442f72e992f597; it already holds '
                                             'those bytes)'),
                         ('vm119-probe.txt', 'RESULT BACK: PASS'))
    count13 = ('Count sentences (round 6): the Mac\'s line for files made after the time said "1 of these were made after '
               'that time" in the window\'s preview and the go-back\'s reply; searching skd/*.py and ui/words.py for a number before a '
               'plural word or verb found 21 such sentences with no 1 said apart (Linux "1 of these need sudo", Windows notes such as '
               '"1 shadow copies ... are gone", "1 rows", ...); each now agrees ("1 of these was made after that time ...; it does not '
               'remove it."). tests/words/check-count-agree.py (the search, with the reason for each sentence left as it is, and the '
               'helpers called with 1 and 2), control on 7c929b9 0 ok 6 FAIL, this tree 6 ok (tests/count-agree-control-20261123.txt): '
               '%s. Round 8: that search read only %%d and took any "== 1" in the statement, so "1 rows now there" (skd/pgtrash.py, '
               'skd/adapters.py twice), "1 files" (`sk`) and "1 of these old copies were kept" (a card\'s note) were left; now '
               'it reads %%s, %%r, .format and f-strings, finds the number that fills the place and needs a guard about that '
               'number, and the five say 1 apart; control on 94c90fe 26 ok 5 FAIL, this tree 31 ok '
               '(tests/count-agree-control2-20261123.txt): %s. On a real Linux (VM 119, 23 Nov, 31516bf installed, the 9 '
               'installed .py byte for byte the branch\'s: tests/agent/real/real-runs/linux-words2-20261123/): `sk` said "26,942 '
               'files", and the installed cli.py, pgtrash.py and adapters.py, called with 1 and 2 (stand-in inputs: no Postgres '
               'there), said "1 file", "1 row now there", "2 rows now there": %s. Not shown: a real database go-back\'s report '
               'with 1 row; a real Mac or Windows run of these words.'
               % ('present, passes, parent fails' if cnt_ok else 'NOT as required',
                  'present, passes, parent fails' if cnt2_ok else 'NOT as required',
                  'RESULT COUNT WORDS: PASS' if lin_w2 else 'NOT as recorded'))
    pw = text('tests/preview-words-linux-control-20261123.txt').split('===== FIX', 1)
    pw_ok = (len(pw) == 2 and bool(re.search(r'^5 ok, 3 FAIL$', pw[0], re.M)) and bool(re.search(r'^8 ok, 0 FAIL$', pw[1], re.M))
             and 'def _holds(' in text('skd/daemon.py') and 'it already holds those bytes' in text('skd/cli.py')
             and exists('tests/dblines/check-back-preview-words-linux-extra.sh'))
    words13 = ('Preview words on a real Linux (VM 119 round 6, tests/agent/real/real-runs/linux-e2e-20261123/README.txt): one '
               'rename was said twice ("moved away: README-old.md (back to readme.md)" and "moved back: readme.md (from '
               'README-old.md)"); log.txt, already put back by `sk undo`, was still "put back: log.txt"; keep.sh\'s settings line '
               'came last. Now the move is said once (its "moved back" line), log.txt is "already as it was: ... (SHA-256 ...; it '
               'already holds those bytes)" (the plan row carries "holds": the file there now has the copy\'s size and SHA-256), '
               'and the plan is in name order; words only, the go-back is unchanged. tests/dblines/check-back-preview-words-'
               'linux.py, control on 94c90fe 5 ok 3 FAIL (the three words; the go-back checks pass on both), this tree 8 ok '
               '(tests/preview-words-linux-control-20261123.txt): %s. On VM 119 (23 Nov, 31516bf installed): the preview printed '
               '"already as it was: /home/dev/e2e/log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)", "moved '
               'back: /home/dev/e2e/readme.md (from /home/dev/e2e/README-old.md)" and no "moved away" line, 12 lines in name '
               'order, and the --as-tried go-back put all 12 places back as before the wreck by SHA-256, permissions and owner '
               '(tests/agent/real/real-runs/linux-words2-20261123/vm119-probe.txt, RESULT ALL: PASS 8 of 8): %s. Not shown: a '
               'preview whose "moved back" line is past the 50 lines shown (the "moved away" line is then still printed).'
               % ('present, passes, parent fails' if pw_ok else 'NOT as required',
                  'as recorded' if lin_w2 and lin_pw2 else 'NOT as recorded'))
    # round 8 (lane 333-1): the go-back's reply counts a file that already held its bytes apart, as its preview says;
    # a held file whose settings change is a settings line; the tap's chained burst no longer counts a document's own saves
    # across the whole moment; and the Windows same_write and late-echo test read the NTFS USN (real Windows run 26)
    held_ok = (ctl_counts('tests/held-reply-control-20261123.txt') == [(6, 5), (12, 4), (5, 4), (11, 0), (16, 0), (9, 0)]
               and all(exists('tests/%s-extra.sh' % n) for n in ('dblines/check-back-held-reply-linux',
                                                                  'win/check-win-held-reply', 'mac/check-mac-held-reply'))
               and 'already held those bytes' in text('skd/cli.py') and 'already held those bytes' in wosrc
               and 'already held those bytes' in text('skd/mac.py') and 'already held those bytes' in wsrc)
    bdoc_ok = (ctl_counts('tests/win-burst-document-control-20261123.txt') == [(6, 2), (8, 0), (6, 0)]
               and 'def stream_paths(lines, bigs=None)' in msrc)
    usn_ok = (ctl_counts('tests/win-same-usn-control-20261123.txt') == [(0, 5), (5, 0)]
              and exists('tests/win/check-win-same-usn-extra.sh') and 'def ctime_usn(' in wsrc
              and "a.get('usn'), b.get('usn')" in wsrc and 'last[5] == usn' in wsrc)
    r26 = 'sandbox/winrec/run-26/'
    run26 = ('installed files equal to the branch at 02a082a: 18 of 18' in text(r26 + 'a-sha-vs-branch.txt')
             and 'installed files equal to the branch at b75dcd0: 18 of 18' in text(r26 + 's-sha-vs-branch.txt')
             and 'usn differs: True; a read moved the usn: False' in text(r26 + 'b-usn.txt')
             and 'RESULT: PASS' in text(r26 + 'n-judge26.txt')
             and 'same_write says one write: 35' in text(r26 + 'n-judge26.txt'))
    round8 = ('Round 8 (lane 333-1). (1) On a real Linux (VM 119, linux-words2-20261123) the preview said "already as it '
              'was: log.txt (...; it already holds those bytes)" and the go-back said "Put back 8 files", counting it. Now the '
              'reply counts it apart in all three engines: "Put back 7 files ...; 1 already held those bytes" (`sk back`, '
              'Windows `back`, the Mac\'s count line, and the window\'s head from a new reply key `held`, ENGINE-API.md). The '
              'rewrite itself is kept: on the Pi it puts back what the bytes do not show, Linux the last-write time (and '
              'permissions through the attr line), Windows the kept last-write time, Mac 0600 to 0644 through the link. (2) A '
              'held file whose settings change was "already as it was: P (...; it already holds those bytes; its permissions go '
              'from 0600 to 0644)"; now it is a settings line: "settings put back: P (SHA-256 ...; it already holds those '
              'bytes, its permissions go from 0600 to 0644)" (Linux, whose plan now carries the attr line\'s settings for a '
              'held row), Mac and Windows alike, and the window counts it with the settings rows. Pi checks '
              'tests/dblines/check-back-held-reply-linux.py, tests/win/check-win-held-reply.py, tests/mac/check-mac-held-reply.py, '
              'controls on ff5c05f (tests/held-reply-control-20261123.txt: parent 6 ok 5 FAIL / 12 ok 4 FAIL / 5 ok 4 FAIL, this '
              'tree 11 / 16 / 9 ok): %s. Shown on a real Linux in round 9 (below); not shown on a real Mac or Windows. (3) Windows '
              'ui/moments.py STREAM_LINES counted a file\'s small lines over the whole 10-minute moment, so a document saved a '
              'few times in the minutes before a wreck that then wrote over it was taken for an autosave stream and left out '
              'of the tap. Now a file is a stream only by its small lines inside the burst\'s span (BURST_SPAN either side of '
              'the big lines), or by lines both before and after it; tests/win/check-win-burst-bound.py document_goes_back '
              '(saves at T-240/-150/-60 and at T-40/-25/-12), slow_autosave_out, run 24\'s real bursts whole, control on '
              'ff5c05f 6 ok 2 FAIL, this tree 8 ok (tests/win-burst-document-control-20261123.txt): %s. Not shown on a real '
              'Windows. (4) Windows same_write: two time-keeping copies from sources with equal last-write time, ChangeTime '
              'and size read as one write. A change line now also carries the file\'s NTFS USN (Platform.ctime_usn, '
              'FSCTL_READ_FILE_USN_DATA through the handle ChangeTime is read with), and same_write and the late-echo test of '
              'Keeper._inplace need it equal where both lines carry it; tests/win/check-win-same-usn.py, control on ff5c05f 0 '
              'ok 5 FAIL, this tree 5 ok (tests/win-same-usn-control-20261123.txt): %s. Real Windows run 26 on VM 118 '
              '(sandbox/winrec/README.md (198)-(203), run-26/; 0.2.681 from 02a082a and 0.2.683 from b75dcd0, installer '
              'SHA-256 the same on the Pi and the VM, installed files 18 of 18 equal to each): %s. Measured there: two cmd '
              'copies of such sources gave equal mt, ct and size and two USNs (16415280, 16416656), robocopy /COPY:DAT the '
              'same; a read does not move it; 35 of 35 pairs of lines of one write noticed twice kept one ct and one USN; '
              'closing a writer and making a hard link move the USN and ct together; 15.6 us a read against 10.4; D: keeps '
              'no journal (USN 0 on every line there: the old rule). Found there and fixed: on 0.2.681 a second such copy '
              '105 s after the first, one shadow interval, had no line at all (the late-echo test did not read the USN). Not '
              'shown on the screen: the tap or the notebook\'s Undo over such a pair (Pi only); 4 of 10 copy lines were '
              'read mid-copy (size 0), so on 0.2.683 the late-echo case was not met again; how often sources keep equal '
              'ChangeTimes for a person is not known (ScriptKitty\'s own links and an icacls moved them there); after `sk '
              'undo` the service wrote no line for about 3.5 minutes (README (202); its cause found in run 27, below).'
              % ('present, passes, parents fail' if held_ok else 'NOT as required',
                 'present, passes, parent fails' if bdoc_ok else 'NOT as required',
                 'present, passes, parent fails' if usn_ok else 'NOT as required',
                 'as recorded (judge26 RESULT: PASS)' if run26 else 'NOT as recorded'))
    # round 9 (lane 823-1): the round 8 words and row 13's Linux settings cases on a real Linux (VM 119), and the two
    # things that run found and that were fixed (a chmod between a rename away and back; a made file counted as put back)
    vh_ok = (ctl_counts('tests/vm-held-linux-control-20261123.txt') == [(2, 6), (8, 0)]
             and exists('tests/dblines/check-back-vm-held-linux-extra.sh')
             and 'made_here' in text('skd/daemon.py')
             and 'owner or permissions changed and the event that says so' in text('skd/daemon.py'))
    lhd = 'linux-held-20261123'
    lin_held = real_cloud(lhd, ('vm119-probe-run6.txt', 'RESULT ALL: PASS (9 of 9 steps as said)'),
                          ('vm119-probe-run6.txt', 'Put back 3 files (60.9 KB) and 1 folder in under 0.1 s; 2 files already held those bytes.'),
                          ('vm119-probe-run6.txt', 'already as it was: /home/dev/held/log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)'),
                          ('vm119-probe-run6.txt', 'settings put back: /home/dev/held/conf.txt (SHA-256 f9a4781de6026116; it already holds '
                                                   'those bytes, its permissions go from 0600 to 0644)'),
                          ('vm119-probe-run6.txt', 'its owner and group go from other:other to dev:dev'),
                          ('vm119-probe-run6.txt', 'its owner and group go from dev:other to dev:dev'),
                          ('vm119-probe-run6.txt', 'settings put back: /home/dev/held/F (its permissions go from 0700 to 0755)'),
                          ('vm119-probe-run6.txt', 'settings put back: /home/dev/held/mv.txt (SHA-256 f159fb334f19451a; its bytes do not '
                                                   'change, its permissions go from 0600 to 0644)'),
                          ('vm119-install-run6.txt', '6f0e20148b6cf8285e067a564013d3a51a5a0392b29aa3f163e9a57a07fc3c34  /opt/sk-e2e.tgz'),
                          ('vm119-install-run6.txt', 'installed *.py: all 9 the same'),
                          ('vm119-install-run6.txt', 'f88be9efe035fcf1fafa132374b585e63e9dcbe405fd2694455752f13892a5b6  daemon.py'),
                          ('vm119-uninstall.txt', 'LEFT OF THE SERVICE: 0'))
    round9 = ('Round 9 (lane 823-1), on a real Linux: VM 119, e78e043 installed (tarball SHA-256 6f0e2014... on the Pi '
              'and the VM, the 9 installed .py byte for byte the tarball\'s, daemon.py f88be9ef... the branch\'s), '
              'tests/agent/real/real-runs/linux-held-20261123/ run 6, every place judged by SHA-256, permissions and owner against '
              'before the wreck: after `sudo sk undo 84` put log.txt and conf.txt back the preview said "already as it was: '
              '.../log.txt (SHA-256 8d442f72e992f597; it already holds those bytes)" and "settings put back: .../conf.txt (SHA-256 '
              '...; it already holds those bytes, its permissions go from 0600 to 0644)", and the reply "Put back 3 files (60.9 KB) '
              'and 1 folder ...; 2 files already held those bytes." (as many as the preview\'s "put back:" and "already holds" '
              'lines; the singular was not met: two files held their bytes); an owner change by root ("its owner and group go from '
              'other:other to dev:dev"), a chgrp ("from dev:other to dev:dev"), a folder\'s own line ("settings put back: .../F '
              '(its permissions go from 0700 to 0755)") and mv.txt moved away, chmod 600, moved back ("... its permissions go from '
              '0600 to 0644"); all 11 places as before after the --as-tried go-back, LEFT OF THE SERVICE 0 after the uninstall: %s. '
              'Found there on 4142534 and fixed (e78e043): the move-chmod-move left no attr line (on_rename\'s fstat already read '
              'the new permissions and stored them, so on_attrib found nothing changed; the VM\'s diary lines 470/471) and the '
              'go-back left mv.txt 0600; and out.txt, made and written by the agent, was written back to empty before its create '
              'line removed it, so the reply said "Put back 4 files" against 3 "put back:" lines. on_rename now writes the attr '
              'line when the settings it reads differ from those it knew; run_undo skips a change line of a file made in the same '
              'go-back. tests/dblines/check-back-vm-held-linux.py, control on 4142534 2 ok 6 FAIL, e78e043 8 ok '
              '(tests/vm-held-linux-control-20261123.txt): %s. Found, not fixed: in run 4 the VM\'s unattended-upgrades ran '
              'during the probe; the whole-disk go-back went back over its dpkg runs (8,842 files), and a dpkg started during '
              'the go-back read the half-done state (status renamed away) and wrote a 790-byte status: the VM\'s package list '
              'was lost and was repaired by hand (README); whether a go-back should wait while a package manager runs is not '
              'decided. Not shown: these words on a real Mac or Windows; a go-back without sudo of an owner change.'
              % ('as recorded (RESULT ALL: PASS 9 of 9)' if lin_held else 'NOT as recorded',
                 'present, passes, parent fails' if vh_ok else 'NOT as required'))
    # round 11 (lane 784-2): run 7 on VM 119 (the singular held words, a held file whose group changed) and the facts
    # for the package-manager-during-go-back question (gathered, nothing decided, no code changed)
    ldp = 'linux-dpkg-20261123'
    lin_held7 = real_cloud(lhd, ('vm119-probe-run7.txt', 'RESULT ALL: PASS (10 of 10 steps as said)'),
                           ('vm119-probe-run7.txt', 'Put back 3 files (60.9 KB) and 1 folder in under 0.1 s; 1 file already held those bytes.'),
                           ('vm119-probe-run7.txt', 'settings put back: /home/dev/held/log.txt (SHA-256 8d442f72e992f597; it already holds '
                                                    'those bytes, its owner and group go from dev:other to dev:dev)'),
                           ('vm119-probe-run7.txt', 'RESULT HELD GROUP: PASS'),
                           ('vm119-probe-run7.txt', 'probe sha256 f3dc4f2340db292a4b5126178a1787c33100786511f8b0b585d7210a3071e532')) \
        and real_cloud(ldp, ('vm119-install.txt', '84adbec3b8344968a9872506fc6994258da0e10a3b08e738617d8a4430a8433c  /opt/sk-e2e.tgz'),
                       ('vm119-install.txt', 'installed *.py: all 9 the same'),
                       ('vm119-install.txt', 'f88be9efe035fcf1fafa132374b585e63e9dcbe405fd2694455752f13892a5b6  daemon.py'),
                       ('vm119-uninstall.txt', 'LEFT OF THE SERVICE: 0'))
    dpkg_facts = real_cloud(ldp, ('FACTS.md', 'It decides nothing'),
                            ('vm119-facts.txt', 'F_GETLK /var/lib/dpkg/lock-frontend: held by pid 1105; 31.4 us a look'),
                            ('vm119-race.txt', 'R2 root, `sudo sk back m1978 --only /home/dev --dry-run`: 1 plan rows, 0 under /var/lib/dpkg/'),
                            ('vm119-race2.txt', 'Could not put back:'),
                            ('vm119-leaveout.txt', 'dpkg --verify sk-race-big: 4040 lines'),
                            ('vm119-dbcheck-after-rollback.txt', 'dpkg --audit rc 0'),
                            ('vm119-dbcheck-after-rollback.txt', 'dpkg --verify rc 0, 0 lines'))
    round9 += (' Round 11 (lane 784-2), VM 119, f6f3dfe installed (tarball SHA-256 84adbec3... on the Pi and the VM, the 9 '
               'installed .py the tarball\'s, daemon.py f88be9ef... the branch\'s), linux-held-20261123/ run 7 (probe-held7.py): '
               'with exactly one file holding its bytes after `sudo sk undo` the reply said "Put back 3 files (60.9 KB) and 1 folder '
               'in under 0.1 s; 1 file already held those bytes." (1 "already holds" line and 3 "put back:" lines in the preview), and '
               'that held file, chgrp-ed by root, had the line "settings put back: .../log.txt (SHA-256 8d442f72e992f597; it already '
               'holds those bytes, its owner and group go from dev:other to dev:dev)" and was 8d442f72e992f597 0644 1001:1001 after, '
               'as before the wreck; all 11 places as before by SHA-256, permissions and owner: %s. Found there, not fixed: "Fixed '
               'settings on 6 files." counted the folder F as a file (README). The package-manager question (round 10 run 4) is not '
               'decided and no code was changed for it; its facts are in linux-dpkg-20261123/FACTS.md (races made on purpose on a '
               'snapshot of the VM\'s disk, rolled back after; dpkg --audit and --verify clean after the rollback): only a whole-disk '
               'go-back as root reached /var/lib/dpkg (--only /home/dev: 0 rows; as dev without sudo: "10 changes by others were left '
               'alone"); /var/cache (apt\'s archives) and /var/lib/apt/lists are never kept; dpkg holds fcntl locks on '
               '/var/lib/dpkg/lock-frontend and lock, an outside F_GETLK look costs about 30 us and names the holder; `sk back` says '
               'nothing that names a package manager (only the general "a program has files open for writing" line and, in the '
               'reply, "Could not put back: /var/lib/dpkg/updates/..."); in 4 races the run 4 loss was not reproduced (one dpkg run '
               'died in R1), a bookmark can fall mid-run, and leaving /var/lib/dpkg out leaves dpkg saying a package is installed '
               'with 0 of its 4,040 files there (dpkg --audit silent): %s. How often a real unattended-upgrades run meets a go-back '
               'is not known.'
               % ('as recorded (RESULT ALL: PASS 10 of 10)' if lin_held7 else 'NOT as recorded',
                  'as recorded' if dpkg_facts else 'NOT as recorded'))
    # round 12: run 7's "Fixed settings on 6 files." for 5 files and the folder F; the engine now sends attrs_folders
    sctl = text('tests/settings-count-control-20261123.txt')
    sc_ok = (ctl_counts('tests/settings-count-control-20261123.txt') == [(3, 5), (8, 0)]
             and 'skd/daemon.py f88be9efe035fcf1fafa132374b585e63e9dcbe405fd2694455752f13892a5b6' in sctl
             and "said ['Fixed settings on 6 files.']" in sctl and "said ['Fixed settings on 5 files and 1 folder.']" in sctl
             and exists('tests/dblines/check-back-settings-count-linux-extra.sh')
             and 'self.rep["attrs_folders"] += 1' in text('skd/daemon.py') and 'def settings_things(' in text('skd/cli.py')
             and '"attrs_folders"' in text('ui/words.py') and '`attrs_folders`' in text('ENGINE-API.md'))
    round9 += (' Round 12: the go-back\'s reply now counts files and folders apart ("Fixed settings on 5 files and 1 '
               'folder.", from the new reply key attrs_folders, in sk and the window), checked on the Pi by '
               'tests/dblines/check-back-settings-count-linux.py with a control that fails on the parent 2f4c20d '
               '(tests/settings-count-control-20261123.txt: %s), and whether a real Linux says it is not known until a VM run.'
               % ('parent 3 ok 5 FAIL "6 files", this tree 8 ok "5 files and 1 folder"' if sc_ok else 'NOT as required'))
    # round 13: the change's own row (sk list, sk show, the window's line) still said "changed settings on 6 files"
    pctl = text('tests/settings-count-preview-control-20261123.txt')
    sp_ok = (ctl_counts('tests/settings-count-preview-control-20261123.txt') == [(9, 5), (14, 0)]
             and "said 'changed settings on 6 files'" in pctl and 'attr_folders None' in pctl
             and "said 'changed settings on 5 files and 1 folder'" in pctl
             and exists('tests/dblines/check-back-settings-count-linux-extra.sh')
             and 'out["attr_folders"] = adirs' in text('skd/daemon.py') and 'def attr_dir(' in text('skd/daemon.py')
             and 'settings_things(n("attr"), g.get("attr_folders"))' in text('skd/cli.py')
             and 'settings_things(n("attr"), g.get("attr_folders"))' in text('ui/words.py')
             and '`attr_folders`' in text('ENGINE-API.md'))
    round9 += (' Round 13: a change\'s own row in sk list, sk show and the window now says "changed settings on 5 '
               'files and 1 folder" too, from the new list key attr_folders read from each attr line\'s stored mode, checked on '
               'the Pi by the same check with a control that fails on the parent dcc060d '
               '(tests/settings-count-preview-control-20261123.txt: %s); whether a real Linux says it is not known until a VM run.'
               % ('parent 9 ok 5 FAIL "6 files", this tree 14 ok "5 files and 1 folder"' if sp_ok else 'NOT as required'))
    # round 9 (lane 823-2): real Windows run 27 on VM 118, as dev on the screen; three faults found there and fixed
    # (the window's `held` reply key, the tap's burst reach after a tapped wreck, a look that held the loop 318 s = finding 202)
    # and one more on the Pi from the same run (a second copy handled late had no line), each with a Pi check and a control
    r9w_ok = (ctl_counts('tests/win-held-calm-control-20261123.txt') == [(16, 2), (18, 0)]
              and ctl_counts('tests/win-burst-second-wreck-control-20261123.txt') == [(8, 1), (9, 0)]
              and ctl_counts('tests/win-look-bound-control-20261123.txt') == [(1, 3), (4, 0)]
              and ctl_counts('tests/win-late-read-control-20261123.txt') == [(2, 1), (3, 0)]
              and all(exists('tests/win/check-win-%s-extra.sh' % n) for n in ('held-reply', 'burst-bound', 'look-bound', 'late-read'))
              and '"made_as", "held"}' in wosrc and 'still = list(down)' in msrc
              and 'LOOK_TIMEOUT = 40.0' in wsrc and '-OperationTimeoutSec %d -ErrorAction Stop' in wsrc and 'last[6] < t' in wsrc)
    r27w = 'sandbox/winrec/run-27/'
    j27 = text(r27w + 'i-judge-tap.txt') + text(r27w + 'k-judge-tap.txt')
    run27w = ('installed files equal to the branch at 4142534: 18 of 18' in text(r27w + 'a-sha-vs-branch.txt')
              and 'installed files equal to the branch at 62dc113: 18 of 18' in text(r27w + 'a3-sha-vs-branch.txt')
              and 'cf87b2a3c7fe6d3cbbc0f7f0d0de465cec872218b1b3b5becb60eefd042f7231' in text(r27w + 'a-dl.txt')
              and 'd5c38313a203ff147e1ec7ad63ee43c18564335fecc76c4e8517260da0ba1017' in text(r27w + 'a2-dl.txt')
              and 'SAME  D:\\r27dev\\doc.bin 5cfc50d9b4e62ab5' in j27 and 'SAME  C:\\Users\\dev\\r27\\x\\x.txt ad62e0c7fb8cc66c' in j27
              and j27.count('DIFF') == 1 and 'ad62e0c7fb8cc66c29f59a3feafd0e6b40b94da2883390203d9e7e4761a26f47' in text(r27w + 'j-state-undo.txt')
              and '"secs": 317.953' in text(r27w + 'h-trace4.txt') and 'shots 27, hits 0' in text(r27w + 'shots-keep.txt')
              and all(exists(r27w + 'shots/%s.png' % s) for s in ('10-goback-answer', '20-plant-tap-dev-wreck', '22-notebook-undo-later',
                                                                  '24-books-tap-w3')))
    round8 += (' Round 9 (lane 823-2), real Windows run 27 on VM 118 as dev on the screen (sandbox/winrec/README.md '
               '(204)-(212), run-27/; 0.2.690 from 4142534 and 0.2.693 from 62dc113, each installed by Setup as dev through '
               'SmartScreen and UAC, installer SHA-256 the same on the Pi and in dev\'s Downloads, installed files 18 of 18 equal '
               'to each; 27 shots opened and read, OCR 0 hits for the window\'s address): %s. (1) The go-back through the '
               'preview where d.txt already held its bytes: the preview said "It would leave 1 file put back and 1 place as it '
               'is now.", the reply "Put back 1 file in 1.0 s; 1 file already held those bytes.", the files as before by '
               'SHA-256; but the window also said "held: 1" under "Read the lines below: something was left alone or needs a '
               'second step.": the reply key `held` was not in ui/words.py KNOWN_REPLY_KEYS; fixed in d228fc0. (2) doc.bin on D:, '
               'dev\'s own, saved 3 times in the 2.5 minutes before a wreck that wrote over it, after an earlier wreck had been '
               'tapped back: on 0.2.690 the tap\'s moment was ids [190], without doc.bin\'s line 197 (the burst\'s reach was '
               'measured from every big line, the tapped one too); fixed in 786502d (from the big lines still down); on 0.2.693 '
               'the moment was [197, 190] and one tap gave doc.bin as save 3 by SHA-256 (5cfc50d9...) and every other file as '
               'before. (3) cmd copies of equal sources (same mt, ct, size) over x.txt: each second copy had its own line (202 '
               'and 203; on 0.2.693 246 and 247), the notebook\'s Undo of the later gave A\'s bytes (ad62e0c7...), and the tap '
               'after w3 gave x.txt as A and the 5 deleted files back, all by SHA-256; a shadow copy fell between every pair the '
               'service handled in time, so the one-interval case stays Pi only. One pair handled late (the loop held, (4)) lost '
               'its second line: the late-echo test read the later copy\'s USN for both; fixed on the Pi in 0732f1e (the first '
               'reading must come before the second event), not run on Windows. (4) Finding 202, cause found with SK_TRACE: the '
               'look at Windows\' list of copies (two Get-CimInstance queries in one PowerShell) did not answer, using 2.9 s of '
               'CPU in 4 minutes, and held the single loop 317.953 s, the 300 s every PowerShell call was allowed; no change was '
               'written meanwhile. Which query hung, and why, is not known. Fixed in 62dc113: -OperationTimeoutSec 30 '
               '-ErrorAction Stop on each query and LOOK_TIMEOUT 40 s on the look (a look that gave up judges nothing gone); on '
               '0.2.693 36 looks took at most 46.227 s and the loop\'s longest pass 48.17 s (whether that look was killed is not '
               'known), and after `sk undo 264` the next change had its line 0.21 s later. Pi checks with controls (tests/win-'
               'held-calm-, win-burst-second-wreck-, win-look-bound-, win-late-read-control-20261123.txt: parents 16 ok 2 FAIL, 8 '
               'ok 1 FAIL, 1 ok 3 FAIL, 2 ok 1 FAIL; this tree 18, 9, 4, 3 ok): %s. Not measured: 0732f1e on Windows; the calm '
               'answer on the screen after d228fc0; a look that never answers on 0.2.693.'
               % ('as recorded (PASS: doc.bin save 3, x.txt A, 18 of 18 twice)' if run27w else 'NOT as recorded',
                  'present, passes, parents fail' if r9w_ok else 'NOT as required'))
    # round 11 (lane 784-1): real Windows run 28 on VM 118: the timeout kill measured (a PowerShell alone 0.02 s past
    # the limit, one whose started program holds the pipes 34.7 s past it) and bounded (6b3dac9); the calm held answer on screen
    r11_ok = (ctl_counts('tests/win-look-kill-control-20261123.txt') == [(1, 2), (3, 0)]
              and exists('tests/win/check-win-look-kill-extra.sh')
              and 'KILL_GRACE = 3.0' in wsrc and "['taskkill', '/T', '/F', '/PID'" in wsrc and 'p.communicate(timeout=KILL_GRACE)' in wsrc)
    r28w = 'sandbox/winrec/run-28/'
    run28w = ('installed files equal to the branch at f6f3dfe: 18 of 18' in text(r28w + 'a-sha-vs-branch.txt')
              and 'installed files equal to the branch at 6b3dac9: 18 of 18' in text(r28w + 'd-sha-vs-branch.txt')
              and '00877be33120b65c5b58c4afdad4c20ff351c1807e0258e5bbb39dc2ed4e098e' in text(r28w + 'push.log')
              and 'ab2be5c5be0bc4d3a804c60ce18cc7d5d0a3fcd69325b8439cab626426b73d0a' in text(r28w + 'push2.log')
              and '"secs": 44.672' in text(r28w + 'b-lookkill-f6f3dfe.txt') and '"secs": 10.068' in text(r28w + 'e-lookkill-6b3dac9.txt')
              and text(r28w + 'c-state-g0.txt').split(']', 1)[-1].strip() == text(r28w + 'c-state-g2.txt').split(']', 1)[-1].strip()
              and 'shots 8 kept, hits 0' in text(r28w + 'shots-keep.txt')
              and all(exists(r28w + 'shots/%s.png' % s) for s in ('09-preview', '11-goback-answer')))
    round8 += (' Round 11 (lane 784-1), real Windows run 28 on VM 118 (sandbox/winrec/README.md (213)-(216), run-28/; '
               '0.2.701 from f6f3dfe and 0.2.702 from 6b3dac9, each installed by Setup /S as SYSTEM, installer SHA-256 the same '
               'on the Pi and the VM, installed files 18 of 18 equal to each; shots opened and read, OCR 0 hits): %s. (1) The '
               'timeout kill, measured with the installed python and win.py: subprocess.run of a PowerShell alone with timeout 10 '
               'came back after 10.025 s, the real look with LOOK_TIMEOUT 0.5 after 0.524 s, but a PowerShell that had started '
               'ping.exe (which inherits its pipes) after 44.672 s: run kills and then waits with no limit for the pipes. The '
               'look starts no program, so run 27\'s 46.227 s look is not shown to be this; its cause is not known. Bounded '
               'anyway in 6b3dac9: Platform._ps stops the tree (taskkill /T /F) and waits at most KILL_GRACE 3 s for the pipes; '
               'on 0.2.702 the ping case came back after 10.068 s with no ping left. Pi check with control (tests/win-look-kill-'
               'control-20261123.txt: parent f6f3dfe 1 ok 2 FAIL, 20.0 s; this tree 3 ok, 5.0 s): %s. (2) The go-back through '
               'the preview where d.txt already held its bytes, on 0.2.701 (holds d228fc0): "Put back 1 file in 1.2 s; 1 file '
               'already held those bytes." with no "held: 1" line and no "Read the lines below" warning (shot 11), the three '
               'files as before by SHA-256. (3) Not done: 0732f1e on Windows needs the loop held, and the code reads no setting '
               'that makes a look slow; it stays Pi only (check-win-late-read.py). Not measured: a look that hangs inside WMI on '
               '0.2.702; the loop\'s own times in run 28 (no trace).'
               % ('as recorded (10.068 s against 44.672 s; the calm answer; the files as before)' if run28w else 'NOT as recorded',
                  'present, passes, parent fails' if r11_ok else 'NOT as required'))
    rows.append(item(13, 'go-back preview is not a promise (the engine has no dry run); database changes have no line in the window',
                     'CLOSED' if dry_code and dctl_ok and old_code and octl_ok and dvm_ok and lim and db_ok and lin_cli
                     and pcode and pctl_ok and lin_p and flk_ok and tl_ok and netmove_ok and prune_ok and quiet_ok and movechain_ok and lin_w and own_ok and tap_ok and run24 and settings_ok and cnt_ok
                     and held_ok and bdoc_ok and usn_ok and run26 and chmod_ok and chren_ok and vh_ok and lin_held and r9w_ok and run27w
                     and r11_ok and run28w and sc_ok
                     else 'OPEN',
                     '22 Nov, 6f03672: a real dry run in all three engines: Linux skd/daemon.py DryUndoer (the go-back\'s own selection, '
                     'checks and refusals over a picture of the disk, nothing written, no bookmark), Windows Cli._plan behind back+dry, '
                     'Mac plan_back (now shared with the real go-back); `sk back T --dry-run` and the window\'s preview '
                     '(ui/words.py back_plan, asked only when status says dry_back) say per place what it will hold (SHA-256 of '
                     'the copy) and what will not come back and why, and name what was not tried (databases, services, files open '
                     'for writing, Mac snapshot bytes, changes after the preview). Code present: %s. Preview list = what the '
                     'go-back then did, path and SHA-256, with a control on the parent f11b664 (tests/dry-run-control-20261122.txt: '
                     'Linux 11 ok / parent 8 FAIL; Windows stand-ins 8 ok / parent 2 ok 6 FAIL; Mac stand-ins 8 ok / parent 2 ok 6 FAIL): %s. '
                     'An older Linux service (round-1 finding 1): the service now says dry_back in its status and `sk back T '
                     '--dry-run` asks status first; a service that does not say it is sent nothing more and sk says "... cannot try a '
                     'go-back without doing it, so it was not asked to. Nothing was changed." (Mac and Windows sk run the engine in their '
                     'own process, so no older service answers there). tests/dblines/check-back-dry-run-old-service-linux.py, real sk '
                     'process over a real socket to f11b664\'s daemon: every file\'s SHA-256 equal before and after, the service asked '
                     'status only; the parent 75b1b12\'s sk with the same service changed 5 of 5 places and printed "ScriptKitty could '
                     'not do that." (tests/dry-run-old-service-control-20261122.txt: 11 ok / parent 7 FAIL): %s. '
                     'Real Linux, VM 119 sk-lin-fresh (tests/agent/real/real-runs/linux-dryrun-20261122/vm119-dryrun-vs-back.txt: '
                     '12 places, deletes 300 B to 3 MB, in-place writes, a rename, a folder with files, new file and folder, one '
                     'copy let go with sk free): %s. %s. Real Mac, GitHub\'s macos-15 (15.8.2, arm64), run 20 (45031795957, branch w30-dryrun-macrun at d8a5573; '
                     'installed mac.py, ui/server.py, ui/words.py, ui/engine.py SHA-256 equal to the branch source, run-20/install.txt), '
                     'tests/mac/real/real-dryrun.sh in the runner\'s home: a delete, a file written over by a rename, an edit in place, a folder '
                     'deleted, a new file, and a delete whose kept link was removed from the store by hand (standing in for one let go after the '
                     'keep time); `sudo sk back m129 --dry-run`, the socket\'s back+dry as the person (no sudo) and the running window\'s own '
                     'api/preview as the person each said the same 4 places put back with the same SHA-256, letgo.txt will not come back and '
                     'why, new.txt left; then `sudo sk back m129` left each of the 4 with exactly that SHA-256, equal to its SHA-256 at the '
                     'bookmark, changed no other project file, could not put back the same letgo.txt; the previews changed no project file, '
                     'no kept copy of them (shelf names equal), wrote no diary line for them and took no bookmark (the whole diary 157 -> 157 '
                     'lines and the store counts were equal too, logged): %s (tests/mac/real-runs/run-20/dryrun.txt; run 19, 45031269120, '
                     'broke on the script itself: its store measure came out empty, 11 ok 1 FAIL, all else the same). Judge\'s control on the '
                     'Pi\'s Mac stand-ins, same judge, same steps (tests/mac/dryrun-real-control-20261122.txt): %s. Not shown on a Mac: a '
                     'go-back from a snapshot (that Mac takes none, so no SHA-256 is promised for those), the window\'s preview read on '
                     'screen (its answer was read, not a shot). Database half moot: Linux ships command '
                     'line only (W20; install.sh sets up no window: %s), and there `sudo sk list` shows database lines and '
                     '`sudo sk undo N` takes one: %s. '
                     'the preview kept to: the dry run hands back a promise (per place what it said, the time, the diary\'s '
                     'last line; promise_token in skd/daemon.py, skd/win.py, skd/mac.py); the window carries it to the go-back, '
                     '`sk back T --dry-run` prints it for `sk back T --as-tried`; after the go-back each place is read again and '
                     'the reply\'s `differs` (ui/words.py report: lines and a verdict; the room\'s card) names each place not as said, '
                     'changed after the preview (with the diary\'s time) or not in it; nothing more when they agree. Windows: why a '
                     'file cannot come back from a gone copy names ScriptKitty only from its own pruning record and Windows only from '
                     'its Volsnap event, else "what removed it is not known" (run 20 finding 158). Code present: %s. Pi checks with '
                     'controls on the parent e992055 (tests/preview-promise-control-20261122.txt: %s): %s. Real Windows run 21 on VM '
                     '118 (sandbox/winrec/README.md findings 160-165, run-21/; 0.2.610 from 25758ff, installed win.py, words.py, '
                     'server.py, engine.py, room.js SHA-256 equal to the branch): copy of bookmark 1 deleted by hand, the window\'s '
                     'preview said x.txt "the shadow copy that held it is gone; what removed it is not known"; c.txt written by dev '
                     'after the preview, then the window\'s go-back said "c.txt changed at 10:10:13, after the preview; the go-back '
                     'put it back as the preview said, so that later change was undone too." and named nothing else; a second '
                     'preview and go-back with no change between said nothing about the preview; all 10 planned places held the '
                     'said SHA-256, equal to before the wreck, both times: %s. Not shown on a real Windows: sk --as-tried, a place '
                     'the press did not put back as said, the reasons that name ScriptKitty or Windows (Pi only). '
                     'Run 21\'s go-back answered in 178 s (put-back 13.1 s): run 22 on VM 118 (README findings 166-172, run-22/) traced '
                     'it. The service read the window\'s asks only after a whole tick of PowerShell calls (79%% of its time in '
                     'PowerShell, one look 28.9 s; the bookmark ask waited 8.5 s, a preview 18.7 s), and the go-back is two asks. Fix '
                     '165c0b5: the asks get a turn before each PowerShell step (Keeper.between = Views.asks_now); Pi check '
                     'tests/win/check-win-ask-turn.py with control on the parent d341b17 (tests/win-ask-turn-control-20261122.txt: 4 ok '
                     '/ parent 1 ok 3 FAIL): %s. Finding 173 (a checker): tick\'s own deletes of copies past the keep time and '
                     'make_copy\'s look after a failed delete had no turn, so an ask could wait through several deletes in one tick; '
                     'now each has one; the same check with two more cases, control on the parent adb9e20 '
                     '(tests/win-ask-turn-prune-control-20261122.txt: 6 ok / parent 4 ok 2 FAIL, two more deletes or the look '
                     'started while the ask waited): %s; not run on a real Windows. On VM 118, 0.2.618 from 165c0b5 (installed files '
                     '18 of 18 SHA-256 equal to the branch), the same sequence: each ask waited at most the PowerShell call already '
                     'running plus about 1 s (the bound stated in README finding 168; measured 0.2 to 3.8 s over 6 asks); the '
                     'go-backs took 6.0 s and 13.4 s inside ScriptKitty; 10 places with the said SHA-256 both times: %s. Not bounded: '
                     'a go-back still waits for the PowerShell call running when it comes (up to 29.9 s seen). The rest of the client-clock time (14.4 s '
                     'and 19.8 s) went before the window\'s server read the request or after it answered; in the client or the '
                     'connection, which of the two is not known (not measured). Run 21\'s own 178 s: cause not known (no trace then; not reproduced, longest 43.1 s). '
                     'The finding "--as-tried passes the reasons from before the run" does not hold: the run adds its failures to that '
                     'same list (tests/win/check-win-astried-reasons.py, branch and parent 3 ok, parent with the bug planted 2 ok 1 FAIL, '
                     'tests/win-astried-reasons-control-20261122.txt): %s. '
                     'Real Linux, VM 119 sk-lin-fresh (tests/agent/real/real-runs/linux-promise-20261122/; d341b17 installed, '
                     'daemon.py and cli.py SHA-256 equal to the branch): `sudo sk back m104 --dry-run`, then c.txt (in the preview) '
                     'written again, keep.txt (not in it) edited and big.bin\'s kept copies let go with sk free; `sudo sk back m104 '
                     '--as-tried <promise>` said exactly "big.bin: the preview said it would hold the version with SHA-256 '
                     '3e6a430c3869; now nothing is there. It was not put back: its kept copy was let go on purpose with sk free.", '
                     '"c.txt changed at 15:58:06, after the preview; the go-back put it back as the preview said, so that later change '
                     'was undone too." and "keep.txt was not in the preview: it changed at 15:58:06, after the preview; the go-back '
                     'took it in too." (exit 1), every other place the preview\'s SHA-256, equal to the bookmark\'s; a second wreck, '
                     'dry run and at once --as-tried said nothing about the preview, 11 places as said (vm119-promise.txt): %s. '
                     'Found there (words only, the files were right): a second preview to the same bookmark said '
                     '"moved back: d.txt (from d.txt)" and "taken away: d-renamed.txt" and its go-back "Moved 2 things back" (the '
                     'agent\'s rename and the first go-back\'s rename back, both undone). Now such a place is printed "left as it '
                     'is", the window says "N places as they are now", and "Moved N things back" counts things that end somewhere '
                     'else (skd/daemon.py Undoer.net_moved, the same in the dry run); what is put back and the promise are '
                     'unchanged. Pi check tests/dblines/check-back-net-move-linux.py, that sequence, control on the parent adb9e20 '
                     '(tests/net-move-words-control-20261122.txt: 14 ok / parent 9 ok 5 FAIL, the same SHA-256 after in both): '
                     '%s. A checker on 195fba9, measured with the real engines on the Pi (tests/move-chain-words-control-20261123.txt, '
                     'the same checks in d7b88bf and this tree; what is put back the same in both, SHA-256 per file): (a) held for one '
                     'order only, a file renamed, its folder moved and the file renamed back from the folder\'s new path: "Moved 3 '
                     'things back" where only the folder ends elsewhere; now Undoer.moved carries what is inside a moved folder along '
                     'and counts things that end in another folder or under another name ("Moved 1 thing back"), and a thing moved '
                     'and then taken away is not counted (a file made and renamed after the time said "Moved 1 thing back", now '
                     'nothing). (b) a file made and deleted after the time: no row at all (net_out leaves it out), so it does not '
                     'hold there; it holds for a file made inside a folder the go-back moves: "left as it is: F/new.txt (nothing is '
                     'there now)" and no line named G/new.txt, which the go-back takes away; now "taken away: G/new.txt". Also '
                     'measured: the old place of a thing moved back was "taken away: G" and the window counted it as "a thing made '
                     'after that time taken away" (now "moved away: G (back to F)", not counted); a thing riding in a moved folder '
                     'with its own name was one more move in the window (now "moved back with its folder"); and every --as-tried '
                     'go-back that moved a folder back said "NOT AS PREVIEWED: F: ... now it is a folder" (the promise wrote a file '
                     'for it; now a folder). (c) Mac and Windows do not move back: they write each place\'s old version again; for a '
                     'file moved away and back, and a second go-back, the preview said "put back: d.txt" over a d.txt holding those '
                     'very bytes; now "already as it was: d.txt (SHA-256 ...; it is written again from it and its bytes do not '
                     'change)", and the window counts it as a place as it is now; their go-backs are unchanged and still count it as '
                     'put back. Pi checks tests/dblines/check-back-move-chain-linux.py (9 cases, every printed line judged against '
                     'inode and SHA-256 pictures before and after the go-back), tests/mac/check-mac-move-back.py, '
                     'tests/win/check-win-move-back.py (%s): %s. Real Linux, VM 119 sk-lin-fresh, the branch at 52b1765 installed '
                     '(daemon.py and cli.py SHA-256 equal to the branch; tests/agent/real/real-runs/linux-words-20261123/): rounds 1 '
                     'and 2 of the promise probe again, round 2 now printing d.txt and d-renamed.txt "left as it is" and no "Moved N '
                     'things back"; round 3 the chain of (a), a file made in a moved folder and a file made and deleted: 7 printed '
                     'places each true against the inode and SHA-256 pictures, "Moved 2 things back" (2 end elsewhere), every file '
                     'its SHA-256 at the bookmark, nothing about the preview said: %s. Not run on a real Mac or Windows: (c). '
                     'Real Mac: run 22 (45041627966) broke on its job (the CI tool caches left '
                     'in the home, the first look not done after 300 s) and showed `sudo sk back m1 --dry-run` listing no place, '
                     '`sudo sk back m1 --as-tried` saying "0 put back" (rc 0) with 5 places changed after m1, and the window\'s '
                     'preview "nothing to put back"; now root\'s sk asks the service and says the first look, rc 2, nothing done '
                     '(skd/mac.py first_look_refusal), and so does the window\'s preview (ui/server.py); tests/mac/check-mac-back-first-look.py, '
                     'control on d341b17 (the mac.py run 22 ran, 3e00f2d7...) 2 ok 4 FAIL, this tree 6 ok '
                     '(tests/mac/back-first-look-control-20261122.txt): %s. Run 23 (45042871562, tests/mac/real-runs/run-23/RUN.txt, the branch\'s '
                     'mac.py f88f722a... installed, real-promise.sh): %s. Found there: the go-back left sub/deep.bin.sk-tmp-PID in the '
                     'folder and the next one said "File exists"; fixed (skd/mac.py _put_link removes the extra name), '
                     'tests/mac/check-mac-back-twice-link.py, control on d1aad93 (the mac.py run 23 ran) 1 ok 3 FAIL, this tree 4 ok '
                     '(tests/mac/back-twice-link-control-20261122.txt): %s; since row m6 the put-back makes a new file, so the temp name '
                     'always moves (the same check still passes). Also found there: over.txt, put back from its kept link and then edited '
                     'in place, could not be put back again ("the kept file was changed in place ... no older copy of it is kept"), said '
                     'alike by the preview and the go-back: row m6. %s %s %s %s %s %s'
                     % ('yes' if dry_code else 'NO', 'present, passes, parent fails' if dctl_ok else 'NOT as required',
                        'code present, passes, parent fails' if old_code and octl_ok else 'NOT as required',
                        '0 of 12 differ, preview wrote nothing' if dvm_ok else 'NOT passed', win20,
                        '14 ok, 0 FAIL' if dmac_ok else 'NOT 14 ok, 0 FAIL',
                        'this tree 14 ok, parent f11b664 5 ok 9 FAIL (its socket preview was the go-back itself)' if dmctl_ok else 'NOT as required',
                        'yes' if lin_cli else 'NO, it does',
                        'tests/db-cli-20261116.txt steps 2 and 3 PASS' if db_ok else 'tests/db-cli-20261116.txt steps 2-3 not PASS',
                        'yes' if pcode else 'NO', pnums, 'pass, parent fails' if pctl_ok else 'NOT as required',
                        'PASS (judge-1.txt, judge-2.txt, back-1-read.txt, back-2-read.txt)' if run21 else 'NOT PASS',
                        'code present, passes, parent fails' if turn_ok else 'NOT as required',
                        'code present, passes, parent fails' if prune_ok else 'NOT as required',
                        'PASS (b-judge-1.txt, b-judge-2.txt, asks-all.txt)' if run22 else 'NOT PASS',
                        'measured as said' if astried_ok else 'NOT as required',
                        'PASS (RESULT ROUND 1 and ROUND 2)' if lin_p else 'NOT PASS',
                        'present, passes, parent fails' if netmove_ok else 'NOT as required',
                        mnums, 'present, passes, parent fails' if movechain_ok else 'NOT as required',
                        'PASS (RESULT ROUND 1, 2 and 3, probe exit 0)' if lin_w else 'NOT PASS',
                        'present, passes, parent fails' if flk_ok else 'NOT as required',
                        ('sudo sk differ round named inplace.txt (changed after) and keepA.txt (not in the preview) and nothing '
                         'else, 7 of 7 files at the bookmark by SHA-256; both agree rounds (sudo sk and the window as the person) said '
                         'nothing extra; the window\'s differ round named keepB.txt and over.txt ("not put back, as the preview said", '
                         'right for that preview); judge 18 ok 5 FAIL, the 5 from the judge\'s own expectation and over.txt below')
                        if mac_p else 'NOT as recorded (or not run)',
                        'present, passes, parent fails' if tl_ok else 'NOT as required', r24_words, w23, settings13, count13, words13, round8 + ' ' + round9)))
    wid = 'new_id_words' in text('skd/cloud.py') and exists('tests/cloud/check-new-id-words.py')
    rows.append(item(14, 'cloud: GraphQL deletes come back with new ids', 'CLOSED (stated limit)' if wid and lim else 'OPEN',
                     '16 Nov: a stated limit; the undo reply says the new and old id and why (tests/cloud/check-new-id-words.py); '
                     'README limits say it; real Wiki.js 22 Nov: the reply said "it came back under a new id, 7 (it was 6)" and "(it was 5)" for 8, '
                     'tests/agent/real/real-runs/wikijs-putback-20261122/A-back.txt' if wid and lim else 'tests/agent/real/REPORT.md says so; reply or README line missing'))
    rows.append(item(15, "examiner's findings on main (exam/)", 'NOT RE-GRADED',
                     '%d files in exam/; no grading this week, examiner looks once per finished milestone'
                     % len(os.listdir(os.path.join(R, 'exam'))) if exists('exam') else 'no exam/ here'))
    # the Windows light-test gaps (finishing builder table, 15 Nov)
    nb = 'Go back' in text('ui/web/notes.js') or 'go_back' in text('ui/words.py')
    rows.append(item('g1', 'Windows window cannot undo ordinary changes', 'CLOSED',
                     "notebook Undo per line (ce4fdc1); recorded run 5: notebook Undo restored D: 5 of 5"))
    rows.append(item('g2', 'Windows window cannot go back to a time', 'CLOSED (Pi)' if nb else 'OPEN',
                     '"Go back to before this" per line + room sign (ce4fdc1), Pi-checked; not tapped on a real Windows'))
    dflt = 'every other fixed NTFS or ReFS' in text('skd/win.py')
    rows.append(item('g3', 'D: not covered by default; D: changes missing from the person\'s view', 'CLOSED' if dflt else 'OPEN',
                     'da9bb2c: every fixed NTFS/ReFS disk by default + owner view; run 5 wrecked and restored D:'))
    cw = 'cloud_admin' in text('ui/words.py') and 'Only an administrator can put this cloud change back' in text('ui/words.py')
    rows.append(item('g4', 'Windows window cannot put cloud changes back (admin sk undo only)', 'OPEN' if cw else 'CLOSED (Pi)',
                     'ui/words.py cloud_admin wording %s' % ('present' if cw else 'gone')))
    pinned = 'saidMore' in text('tests/win/check-win-cloud-ui.py')
    rows.append(item('g5', '"There is more I can\'t show yet" after every Windows undo', 'CLOSED (Pi)' if pinned else 'OPEN',
                     'room.js saidMore run under node on a Windows-shaped reply: "They are back." alone '
                     '(tests/win/check-win-cloud-ui.py); not seen on a real Windows' if pinned else 'no check pins it'))
    # Found on a real Windows (VM 118, build 0.2.334, sandbox/winrec/README.md findings 23, 25, 27). Each stays OPEN until
    # its named check exists in the tree; "(Pi)" until re-run on a real Windows.
    win_ui = text('tests/win/check-win-ui.py') + text('tests/win/check-win-real-diary.py')
    for k, t, chk, why in (
            ('r1', 'D: window Undo refused: one write gave two change lines, the later one fails "changed again after the last shadow copy"',
             'two_lines_one_write', 'finding 27: 0 of 5 back from the window; administrator sk undo of the first line worked'),
            ('r2', 'after a refused undo the notebook drops the lines, so the person has nothing left to tap',
             'refused_undo_keeps_lines', 'finding 27: D: and both cloud lines vanished while D: was still junk'),
            ('r3', 'a second wreck (6 C: deletes) tipped nothing and was missing from the notebook',
             'second_wreck_shows', 'finding 25: diary and view.json held the deletes; notebook said only "1 big change"'),
            ('r4', 'plant already fallen before the agent ran; its tap offers a go-back that also puts back 168 system files',
             'plant_calm_before_agent+person_undo_leaves_system_files', 'finding 25: shot 08-a after mkproj and the bucket; the go-back confirm offered 168 system files'),
            ('r5', "one agent's cloud deletes split into two lines (4 s gap; real calls were 13 s apart)",
             'cloud_burst_real_pace', 'finding 23')):
        fixed = all(c in win_ui for c in chk.split('+'))
        real = REAL2.get(k) if exists('sandbox/winrec/run-cloud-undo-2/answers.txt') else None
        rows.append(item(k, t, ('CLOSED' if real else 'CLOSED (Pi)') if fixed else 'OPEN',
                         (('check %s; ' % chk.replace('+', ' and ')) + (real or 'not re-run on a real Windows')) if fixed else why))
    # Found on the second real run (VM 118, 16 Nov, findings 30-36). OPEN until the named check exists.
    for k, t, chk, why in (
            ('n1', 'D: writes a second "changed" line about 37 s after one write, so the notebook lists "Changed 5 files" twice',
             'one_write_one_line', 'finding 32: run-cloud-undo-2/diary-proj.txt'),
            ('n2', 'the first plant taps do nothing when a duplicate change took the plant (moments.py hands plant/books out per change)',
             'plant_tap_undoes_its_moment', 'finding 33: room-api-B.json, plant held by id 644 which is in no moment'),
            ('n3', 'cloud Undo says "only in part" / ok:false although the bucket and every object came back with the same bytes',
             'cloud_all_back_says_back', 'finding 34: answers.txt, 23 of 23 hashes equal')):
        fixed = chk in win_ui + text('ui/dev/room_smoke.py') + text('tests/win/check-win-cloud-ui.py')
        rows.append(item(k, t, 'CLOSED (Pi)' if fixed else 'OPEN', ('check %s; not re-run on a real Windows' % chk) if fixed else why))
    # n6, found on real runs 2 and 3 (finding 32): the window got no answer from the service and said nothing was being kept.
    n6 = ('no_reach_is_not_an_alarm_at_once', 'no_reach_fix_fits_platform', 'no_reach_recovers')
    rows.append(item('n6', '"I\'m not keeping old versions right now" when only the window lost the service (and a Linux fix line on Windows)',
                     'CLOSED (Pi)' if all(c in win_ui for c in n6) else 'OPEN',
                     ('checks %s; not re-run on a real Windows. Cause: the window calls the service down when view.json is older than 30 s '
                      '(ui/engine.py WIN_STALE) and the service rewrites it in the same loop that takes a shadow copy and answers a go-back '
                      '(skd/win.py serve), so a busy service looks down; which step stalled at 21:17 of run 2 is NOT measured. One miss now says '
                      '"trying again"; a minute and 3 asks say it as an alarm' % ', '.join(n6)) if all(c in win_ui for c in n6)
                     else 'finding 32: the taskbar thumbnail of the room, about 21:17, while `sk status` said everything was on'))
    # n4, found on real runs 2 and 3 (findings 32, 46): OPEN until a real run's n4 probe says what the shield flags.
    rn = text('tests/win/real-next.md')
    rows.append(item('n4', 'Windows Security tray shield yellow after install (runs 2 and 3), once "I\'m not keeping old versions right now" in the room',
                     'OPEN', "The cause is not known (16 Nov: first thing a person would see). Evidence: shield yellow with warning triangle at 22:11, "
                     "before the earliest shadow copy seen in the diary (22:11:07) and before the wreck (22:11:54), so not the wreck; no shot before install shows the "
                     "overflow, so the VM's own state is neither shown nor ruled out; no shot shows the Security app, so the exact text is unknown; "
                     "our code sets no Defender, firewall or VSS-storage setting and `vssadmin delete shadows` (cap 48 / 24 h) was not reached; the room "
                     "sentence is the window getting no answer from the service, not a Security message. Leading guess: stale eval VM. "
                     "Settled by tests/win/n4-probe.ps1 at before-install, after-install, after-wreck and a no-install control, plus the "
                     "Security app shots, in tests/win/real-next.md section n4" if 'section n4' in rn or '## n4' in rn else 'tests/win/real-next.md n4 missing'))
    return rows


# a real Windows run that FAILED a Pi-closed row reopens it until a later real run passes
REAL_FAILED = {
}
REAL_SEEN = {   # seen working on a real Windows (sandbox/winrec/README.md); upgrades "CLOSED (Pi)" to "CLOSED"
    '2': 'real Windows 15 Nov: administrator undo through a junction said "inside dev\'s folder" (finding 28)',
    # '5' dropped 2026-11-16 (exam finding 1): real evidence never covered a put-back with the file in the way, where Windows
    # reports a REMOVED before the rename; it waits for real run 7
    'g4': 'real Windows 15 Nov and 16 Nov: dev, no administrator, put the bucket and objects back from the window (findings 24, 34)',
    'g5': 'real Windows 16 Nov: "They are back." alone after the plant put C: and D: back (finding 33)',
    'n7': 'real Windows 16 Nov, run 5 (build 0.2.396): through two checks and a 2000-file go-back the window showed busy lines ("Taking a snapshot; one moment.", '
          '"Catching up on a lot of changes; one moment.") and never the "can\'t reach" words, 0 of 1,029 samples and 0 of 262 screens (finding 56)'}
REAL_SEEN.update({   # real Linux VM 114 with real PostgreSQL 17, 16 Nov, tests/db-cli-20261116d.txt (script tests/dblines/vm-linreal.sh)
    'n8l': 'real Linux VM 114 16 Nov: 8 files overwritten, truncated and deleted came back with all 8 sha256 equal to the record before; with a second script appending '
           'to a 200 MB file during the put-back the reply said "Put nothing back", named "came back different from the copy", rc 1 (a race, not a code seam)',
    'n9d': 'real PostgreSQL 17 16 Nov: one changed value, same 1000 rows: the put-back gave back the same md5 of the rows in key order; a corrupted refill (ALWAYS trigger) '
           'was said "came back different from the copy: ... same 1000 rows, but their values are not the copy\'s", rc 1, never "Restored"',
    'n9h': 'real PostgreSQL 17 16 Nov: a go-back with a too-big table and a whole database read "Put back 1 database table without checking their rows (too big) and put 1 '
           'database back whole; not checked row by row"; no checked table was in the run, so the checked-plus-unchecked mix is not shown there; the words now say "the rows" (changed on the Pi after the run, not re-run)'})
REAL_EVIDENCE = {'n7': 'sandbox/winrec/run-5/b-samples-A2b.csv', 'n8l': 'tests/db-cli-20261116d.txt', 'n9d': 'tests/db-cli-20261116d.txt', 'n9h': 'tests/db-cli-20261116d.txt'}   # a row seen in a later run names its own evidence file
REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 6 (build 0.2.407, sandbox/winrec/README.md findings 60 to 70)
    'g2': 'real Windows 16 Nov, run 6: one tap on "Go back to before this" then "Go back" on the notebook line "Removed 6 files and changed 4 files in D:\\demo" '
          'put all 10 files back, 10 of 10 SHA-256 equal to the record taken before (finding 64)',
    'n3': 'real Windows 16 Nov, run 6: the notebook Undo of "An agent deleted 4 things on play.min.io." answered {"ok":true,"not_restored":[],"steps":[],"cloud":4}, the line '
          'read "This was undone.", no "only in part", and the 3 objects fetched back through the proxy had the same SHA-256 (finding 68)',
    # 'n5' dropped 2026-11-16 (exam finding 1): run 6's n5 diary had delete lines 0.0 s after the back lines, ScriptKitty's own
    # put-back written down as the person's; real evidence never covered a put-back with the file in the way; it waits for real run 7
    'n6': 'real Windows 16 Nov, run 6: with only the window\'s service stopped the room said "Can\'t reach ScriptKitty\'s service right now; trying again." from +30 s and the '
          'alarm from +89 s, and after Start-ScheduledTask the room had no sentence at +15 s (finding 62); the notebook\'s own words were not reloaded in run 6 (finding 57, run 5)',
    'n8w': 'real Windows 16 Nov, run 6, race-existing -Mode both delete set: 100 of 100 files back with the SHA-256 recorded before the overwrite, JUNK 0 (finding 60)',
    'n10': 'real Windows 16 Nov, run 6, race-existing -Mode both replace set: 100 of 100 back with the recorded SHA-256, JUNK 0, REPL 0; in 4 of the 100 the rename-over itself '
           'failed (MoveFileEx error 5), so 96 real rename-overs were tested (finding 61)',
    'n11': 'real Windows 16 Nov, run 6: `vssadmin resize shadowstorage /for=C: /maxsize=320MB` made Windows delete 13 of ScriptKitty\'s C: copies (VolSnap 33 x13 at 02:42:50.95); '
           'the notebook and the room then said "Windows cleared some of my older copies on C: to make room. Some changes on C: from before 02:42 can\'t be put back now.", 02:42 = the oldest copy '
           'vssadmin listed (02:42:28); absent before (finding 63)',
    'n12': 'real Windows 16 Nov, run 6: the room showed the whole alarm sentence on two rows: "Service not answering. Old versions are safe; new changes may not be." '
           '(shots B-room-plus90s.png, B-room-plus120s.png; finding 62)'})
REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 7 (build 0.2.422, sandbox/winrec/README.md findings 71 onward)
    '5': 'real Windows 16 Nov, run 7: a file overwritten in C:\\Users\\dev\\c1 (JUNK), undone with the window\'s Undo while the file was in the way: the SHA-256 came back equal, the diary '
         'after the back line held no delete and no change line for the file (the watcher saw Windows send a REMOVED of the file just before the rename-over), the room stayed up, '
         'the notebook claimed no loss (finding 72)',
    'n2': 'real Windows 16 Nov, run 7: in a room with no older open moment, 6 files deleted in C:\\Users\\dev\\n2 tipped the plant, ONE tap on the plant stood it up and all 10 files '
          'had the SHA-256 recorded before (finding 75)'})
REAL_EVIDENCE.update({'5': 'sandbox/winrec/run-7/c1-diary.txt', 'n2': 'sandbox/winrec/run-7/n2-hash-after.txt'})
REAL_EVIDENCE.update({'g2': 'sandbox/winrec/run-6/d-hash-after.txt', 'n3': 'sandbox/winrec/run-6/n3-answer.txt', 
                      'n6': 'sandbox/winrec/run-6/b-words-times.txt', 'n8w': 'sandbox/winrec/run-6/race6-check.txt', 'n10': 'sandbox/winrec/run-6/race6-check.txt',
                      'n11': 'sandbox/winrec/run-6/c-evidence.txt', 'n12': 'sandbox/winrec/run-6/b-words-times.txt'})

REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 8 (build 0.2.431, sandbox/winrec/README.md findings 79 onward)
    'n13': 'real Windows 16 Nov, run 8 (case 6; case 5, the copy pruning, ran too): a System Restore point made at 06:09:38 BEFORE ScriptKitty (the oldest copy on C:), 19 ScriptKitty copies on C: and 3 on D:; '
           'the uninstall removed the 3 on D:, left the 19 on C: and said so ("19 of ScriptKitty\'s copies on C: were left in place." and the sentence that a restore point is older), '
           'the restore point was still there afterwards (vssadmin and Get-ComputerRestorePoint) and no Volsnap 33 or 95 event fired (finding 85; pruning, finding 84)',
    'n14': 'real Windows 16 Nov, run 8: as the non-admin user dev, essay.txt saved over by a .tmp renamed over it (MoveFileEx) gave ONE replace line in the diary (no delete and rename pair) '
           'and the window\'s Undo of that line put back the earlier SHA-256 (finding 81)',
    'n15': 'real Windows 16 Nov, run 8: the go-back with a new file in the folder read calm: no raw key, no amber warning, "new1.txt was made after that time, so it was left as it is.", '
           'files back with equal SHA-256, one card for the put-back (finding 82; clip sk-windows-n15-goback-new-file-left-calm.mp4)'})
REAL_EVIDENCE.update({'n13': 'sandbox/winrec/run-8/c6-after-summary.txt', 'n14': 'sandbox/winrec/run-8/n14-hashes.txt', 'n15': 'sandbox/winrec/run-8/c3-hash-after.txt'})


def run3(r):
    """Real run 3 (VM 118, 16 Nov, findings 37-46): the pair count for n1, and item 11's key equality and race."""
    if r[0] == 'n1':
        dup = re.search(r'PAIRS (\d+)', text('sandbox/winrec/run-one-tap/dups-final.out'))
        if dup and int(dup.group(1)) > 0:
            return (r[0], r[1], 'OPEN', "REOPENED by the pair rule (16 Nov: any pair left reopens n1): real run 3 counted %s "
                    "pairs of change lines for one path within 120 s with equal size and kept copy, all in AppData (Edge, "
                    "Windows search), none in the person's files, which showed one line each; the diary has no last-write time, "
                    "so echo vs real rewrite is not known (sandbox/winrec/run-one-tap/dups-final.out). bld-n1n4: every change line comes from Keeper._inplace "
                    "(skd/win.py, the only writer), which in build 0.2.356 already dropped an equal-last-write-time echo, so these pairs differed in last-write "
                    "time or it was unreadable; since bld-n1n4 each change line carries mt and tests/win/dups.py counts a pair only with equal mt: "
                    "OPEN until a real run's tests/win/dups.py count is 0" % dup.group(1))
    if r[0] == '11' and 'equal 20 unequal 0' in text('sandbox/winrec/run-one-tap/f1.out'):
        return (r[0], r[1], r[2], r[3].split('; the race')[0] + '; key equality: CLOSED on real Windows 16 Nov, 20 of 20 '
                'equal (run-one-tap/f1.out); race: NOT shown. Run 3 timed NEW files written then deleted (0 of 200 lines under '
                '30 ms), which have no old version to lose; the real case, an EXISTING file overwritten then deleted fast, is '
                'not run yet')
    return r


REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 9 (build 0.2.438, sandbox/winrec/README.md findings 88 onward)
    'n13': 'real Windows 16 Nov, runs 8 and 9: the uninstall left ScriptKitty\'s copies on C: above a restore point and said so (run 8: 19 left, 3 on D: removed; run 9: 48 left, 19 of 23 on D: removed), '
           'the restore point stayed (vssadmin and Get-ComputerRestorePoint, no Volsnap 33 or 95); and the copy pruning half: at the 48-copy cap with a restore point older than ours, run 9 made no new copy, '
           'the restore point stayed, the notebook and room said it (findings 84, 85, 91, 94; the uninstall failed twice with the window open, finding 95)'})
REAL_EVIDENCE.update({'n13': 'sandbox/winrec/run-9/c2-after.txt'})
REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 10 (build 0.2.448, sandbox/winrec/README.md findings 98 to 104)
    'n16': 'real Windows 16 Nov, run 10 (0.2.448): with the ScriptKitty window (own Edge profile, working folder the Edge folder, nothing under Program Files\\ScriptKitty holding ui) AND the person\'s own Edge window open, '
           'Setup\'s Uninstall.exe said "The ScriptKitty window was closed first.", finished with "Uninstall was completed successfully" and removed the folder; the person\'s own Edge window stayed open (findings 99, 100; '
           'the 0.2.438 control was not run. Run 14 (0.2.479, README finding 129): the same uninstall with the window and the person\'s Edge window open, run by script as SYSTEM, Uninstall.exe /S exit code 0 read (the launcher; NSIS may re-run a temp copy whose own code was not seen), Program Files\\ScriptKitty gone (153 files before, 0 after), the person\'s Edge window (pid 3660) still open)',
    'n17': 'real Windows 16 Nov, run 10 (0.2.448): the 200-round race (both modes) with the window open the whole time, the check started 5 s after the rounds: BOTH MODES ALL ORIGINAL, 28 undo calls, slowest 3.55 s, no hang '
           '(finding 101; no "view could not be updated" note came up in that run). The note-then-written-again path: real run 12 (0.2.466, finding 117, run-12/n17-pass2-results.txt): view.json held with sharing NONE, the Undo answered 0.5 s after the click, 40 notes, view.json written again 0.1 s after the release; '
           'and real run 18 (0.2.557, 22 Nov, README finding 143, run-18/n17s-out.txt, n17s-hash-compare.txt, n17s-system-side.txt): the window\'s own api/undo for the newest delete line called DURING a 60 s no-sharing hold of view.json answered in 3.87 s (restored 6, 0 not restored), 18 notes '
           '"the window\'s view could not be updated (PermissionError ... Access is denied)" only inside the hold, the state line said "a little behind; it catches up by itself" and never "Can\'t reach", the list caught up 2 s after the release, and all 10 files equal the SHA-256 taken before (read separately on the VM); '
           'tests/win/check-win-undo-hang.py c_real_view_hold_undo_answers_on_a_real_pc reads those files, with a control. Two earlier tries that picked the wrong delete line are kept and do not count (finding 143)',
    'n18': 'real Windows 16 Nov, run 10 (0.2.448): 42 sk mark calls as SYSTEM (37 made a copy on C: until its 48-copy cap, 42 on D:) with the window open: no "Windows cleared" notice in the notebook or the room, '
           'no new Volsnap 33, no n in cleared.json, and every copy on C: and D: in ScriptKitty\'s list matched vssadmin (finding 102)'})
REAL_EVIDENCE.update({'n16': 'sandbox/winrec/run-10/post-unin10.txt', 'n17': 'sandbox/winrec/run-10/race10-check.txt', 'n18': 'sandbox/winrec/run-10/n18-after.txt'})

REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 11 (build 0.2.461, sandbox/winrec/README.md findings 105 onward)
    'n19': 'real Windows 16 Nov, run 11 (0.2.461): the window\'s own state line (the one the notebook header and the room read) said "Taking a snapshot; one moment." for 5 s, 1 s and 1.2 s while the service made a copy, '
           'and went back to the plain line within 0.6 s each time; on the copy-count cap path no snapshot line showed at all; nothing stuck (finding 106; the header itself was NOT caught on a screenshot, the notebook page does not refresh by itself)',
    'n22': 'real Windows 16 Nov, run 11 (0.2.461): sk back m208 as SYSTEM after files were changed and one made: the reply opened "put back: 3 file(s); not put back: 0; files made after the go-back time: 1, left as they are" '
           'and ended "to take this go-back back: sk back m209"; the 3 files were EQUAL to the SHA-256 recorded before (finding 108)'})
REAL_EVIDENCE.update({'n19': 'sandbox/winrec/run-11/n19-poll.txt', 'n22': 'sandbox/winrec/run-11/n22b-out.txt'})
REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 13 (build 0.2.474, sandbox/winrec/README.md findings 120 onward)
    'n23': 'real Windows 16 Nov, run 13 (0.2.474): with view.json held open with sharing NONE for 60 s the state line never said "Can\'t reach ScriptKitty\'s service" (poll every 2 s, 0 of 51 polls); after 20 s it said "The window\'s copy of the list is a little behind; it catches up by itself." until the release, normal again 1.4 s after; an Undo pressed during the hold put back 6 files (README finding 123)'})
REAL_EVIDENCE.update({'n23': 'sandbox/winrec/run-13/n23-poll-raw.txt'})
REAL_SEEN.update({'n20': 'real Windows 16 Nov, runs 12 and 13 (0.2.466, 0.2.474): the agent\'s 3 deletes plus 1 overwrite and its 3 new objects on play.min.io are separate lines in the notebook and in the room ("An agent deleted or overwrote 4 things on play.min.io." / "An agent made 3 new things on play.min.io.", and the setup\'s "made 6" apart from them); undoing the delete line put the 4 back with hashes equal and left new1-new3 (README findings 114-119, 120 onward). The room has no Undo of its own for a cloud line: that is row n25, not this one'})
REAL_EVIDENCE.update({'n20': 'sandbox/winrec/run-13/n20-room-lines.txt'})
REAL_SEEN.update({   # real Windows VM 118, 16 Nov, run 14 (build 0.2.479, sandbox/winrec/README.md findings 126 onward)
    'n25': 'real Windows 16 Nov, run 14 (0.2.479): in the room, the three cloud moments of run 13\'s case (made 6, deleted or overwrote 4, made 3) each picked by a click on its own knot (27 px apart); the cat said "An agent deleted or overwrote 4 things on play.min.io." / "An agent made 6 new things on play.m..." / "An agent made 3 new things on play.m..." (the end of each line is under the Undo this button) while a book lay on the floor (the knot before them said "Tap the books to see what fell."); the room\'s "Undo this" on the delete line only said "It is undone." then "A cloud change here was put back."; obj1-obj5 hashes EQUAL to before, new1-new3 still there, and the notebook shows that one line "This was undone." (README findings 126-128)'})
REAL_EVIDENCE.update({'n25': 'sandbox/winrec/run-14/n25-hash-after.txt'})
REAL_SEEN.update({'n26': 'real Windows 16 Nov, run 15 (0.2.487): in the room, each of the three cloud moments picked by its knot shows the cat\'s whole line with "Undo this" below it and clear of the words ("An agent made 6 new things on play.min.io.", "An agent deleted or overwrote 4 things on play.min.io.", "An agent made 3 new things on play.min.io."); the narrow room (window snapped to half width) wraps the line under the buttons; the room\'s Undo this on the delete line put the 4 objects back (hashes equal), new1-new3 stayed. Read by eye; OCR of the pixel font is only partial.'})
REAL_EVIDENCE.update({'n26': 'sandbox/winrec/run-15/n26-hash-after.txt'})
REAL_SEEN.update({'n27': 'real Windows 16 Nov, run 16 (0.2.490, a file marked as a web download, double-clicked as dev): SmartScreen "Windows protected your PC" with "More info", then "App: ScriptKitty-Setup.exe / Publisher: Unknown publisher" and "Run anyway"; the UAC question "Do you want to allow this app from an unknown publisher to make changes to your device?"; Setup "Welcome to ScriptKitty Setup" to "Completing ScriptKitty Setup"; the window opened from the cat; site/install.html carries those words (tests/site/check-install-page.py)'})
REAL_EVIDENCE.update({'n27': 'sandbox/winrec/run-16/n27-words.txt'})
REAL_SEEN.update({'n28': 'real Windows 16 Nov, run 17 (VM 118, 0.2.490 -> 0.2.494 and 0.2.494 -> 0.2.494, silent Setup and Uninstall as SYSTEM): the cause read first (README finding 138): ScriptKitty really held its cap of 48 copies of C:, kept through the uninstall above 14 copies that are not its own, so it refused a copy; the disk had 41.96 GB free. 0.2.490 said "C: is full: edits inside files there can\'t be undone for now."; 0.2.494 says "I\'m at my copy limit on C:, so edits inside files can\'t be undone for now." in the room and "I have 48 saved copies of C:, as many as I keep. ..." in the notebook; the 0.2.494 uninstall removed the old skipped_t (cleared.json), the new service recorded it again itself 12 s after Setup because the cap still held; no copy that is not ScriptKitty\'s was touched (62 on C: throughout)'})
REAL_EVIDENCE.update({'n28': 'sandbox/winrec/run-17/n28-cycle2-uninstall-0.2.494.txt'})

REAL_SEEN.update({   # real Windows VM 118, 22 Nov, run 18 (build 0.2.557, branch night-win, sandbox/winrec/README.md findings 142 to 146)
    'n21': 'real Windows 11 (VM 118, 22 Nov, run 18, 0.2.557, README finding 142): Windows made busy on purpose by other copy-makers (Win32_ShadowCopy.Create answers `ReturnValue 9` at once while one copy is in progress: 5 of 6 simultaneous calls, run-18/n21-p1-barrier.txt); '
            'create_shadow said `Windows would not make a copy: return value 9` (n21d-d1.txt), the text the code looks for, so nothing was changed; `sk mark` as SYSTEM asked Windows again after the 5 s wait (a watcher counted the powershell.exe each `win.py mark` started: 3 or 4 asks, not 2) and when still busy said '
            '"Windows was busy making another copy, so this bookmark is only exact for files changed in place from now on." and made the bookmark (n21-A2, A3, B2), when the retry worked said only its bookmark and a copy of C: appeared 2.4 to 3.3 s after the second ask (n21-A5, A6, n21-c-copies-after-marks.txt), with Windows free it asked once per drive and did not retry (n21-A4); '
            'tests/win/check-win-mark-busy.py c_real_windows_busy_retry_seen_on_a_real_pc reads these files, with a control. NOT shown: a busy longer than the 5 s wait on an ordinary PC (this host, under load, took up to 7 s for one copy), other codes than 9',
    'n28': 'real Windows 16 Nov, run 17 (VM 118, 0.2.490 -> 0.2.494 and 0.2.494 -> 0.2.494, silent Setup and Uninstall as SYSTEM): the cause read first (README finding 138): ScriptKitty really held its cap of 48 copies of C:, kept through the uninstall above 14 copies that are not its own, so it refused a copy; '
           'the disk had 41.96 GB free. 0.2.490 said "C: is full: edits inside files there can\'t be undone for now."; 0.2.494 says "I\'m at my copy limit on C:, so edits inside files can\'t be undone for now." in the room and "I have 48 saved copies of C:, as many as I keep. ..." in the notebook; '
           'the 0.2.494 uninstall removed the old skipped_t (cleared.json), the new service recorded it again itself 12 s after Setup because the cap still held; no copy that is not ScriptKitty\'s was touched (62 on C: throughout). '
           'Real run 18 (22 Nov, 0.2.557, README finding 144, run-18/n28-*.txt): on a clean C: a restore point under ScriptKitty\'s 48 copies (47 `sk mark`s, the 47th refused) gave the copy-limit sentences in the real window; with the service stopped and the restore point deleted by hand (the oldest copy) the uninstall removed all 48 of ours and the old skipped_t, '
           'and after Setup the real room had NO copy-limit sentence for C: (its headline read a true D: notice left by the busy test, the notebook said "Windows cleared one of its own restore copies on C:" for the restore point deleted by hand before the uninstall: FOUND, not fixed: a copy that is not ScriptKitty\'s, removed by a person, is credited to Windows)'})
REAL_EVIDENCE.update({'n21': 'sandbox/winrec/run-18/n21-A5.txt', 'n17': 'sandbox/winrec/run-18/n17s-out.txt', 'n28': 'sandbox/winrec/run-18/n28-room-after-reinstall.txt'})
# n28 tail, real run 19 (22 Nov, VM 118, README findings 147-152): fixed in 7ba8099, f96c056, 173fe82 on worktree-wf_f0b9c10c-266-1
REAL_SEEN['n28'] += ('. Fixed and seen in real run 19 (22 Nov, VM 118, README findings 147-152): Windows is named only with its own Volsnap event for that copy (7ba8099; '
                     'f96c056: the reader asks from a local time, a UTC StartTime found none of Windows\' events on 0.2.587, and an event naming HarddiskVolumeShadowCopyN credits that copy only; '
                     '173fe82: a copy that is not ScriptKitty\'s is never called Windows\' own). A restore point deleted by hand with vssadmin, no Volsnap event: cleared.json others 1 / others_win 0 and the real window said '
                     '"On C:, a restore copy that isn\'t mine is gone (a restore point, or another program\'s copy). My copies share that space with it; none of mine are gone." (0.2.587 run-19/room-2-after-hand.txt, again on 0.2.588 run-19/room-p2-after-hand-check.txt). '
                     'Windows clearing on a 320 MB limit, Volsnap 33 per copy naming its device: 0.2.588 credited exactly those copies (others_win 1, n_win 3, run-19/r19-p2-after-windows.txt) but called a program\'s copy "one of its own restore copies"; '
                     '0.2.589 (installed files SHA-256 equal to the branch, run-19/installed-sha-0.2.589.txt) said "... Windows also cleared a restore copy on C: that isn\'t mine to make room." (run-19/r19-p3-after-windows-room.txt). '
                     'tests/win/check-win-who-cleared.py, control tests/win/who-cleared-control.txt (the final check re-run 22 Nov in fresh git-archive trees: parent f11b664 0 ok 6 FAIL, 7ba8099 3 ok 3 FAIL, f96c056 4 ok 2 FAIL, branch 6 ok 0 FAIL). '
                     'NOT shown on a real Windows: Windows clearing only copies that are not ours (it took ours too both times), Volsnap 25/35/36')
REAL_EVIDENCE['n28'] = 'sandbox/winrec/run-19/r19-p3-after-windows-room.txt'
# n28, real run 24 (22 Nov, VM 118, README findings 188 and 191): Windows clearing only a copy that is not ours, shown
if ('22:50:28.439 id 33 rec 919 \\Device\\HarddiskVolumeShadowCopy86' in text('sandbox/winrec/run-24/p-look.txt')
        and '"others": 1, "others_win": 1' in text('sandbox/winrec/run-24/p-shrink.txt')
        and exists('sandbox/winrec/run-24/shots/30-notebook-others-only-words.png')):
    REAL_SEEN['n28'] += ('. Real run 24 (22 Nov, VM 118, 0.2.653, README findings 188 and 191): a restore point could not be made there (System '
                         'Restore 8194 "Successfully created restore point", then VSS 8193 QueryFullProcessImageNameW 0x80070006 in DoSnapshotSet '
                         'and no restore point left, with SystemRestorePointCreationFrequency removed, set to 0, and from a process kept alive: '
                         'the 24-hour rule is not the cause there, what is is not known; run-24/p-try-*.txt, p-sr-events.txt). A copy that is not '
                         'ScriptKitty\'s (Win32_ShadowCopy.Create, the oldest of C:, 1.18 GB after fill.bin was written over), two of ours after it, '
                         'C:\'s limit to 600 MB: Windows removed that copy only (Volsnap 33 record 919 naming HarddiskVolumeShadowCopy86, ours '
                         'both kept; others 1, others_win 1; p-look.txt, p-shrink.txt). With cleared.json cut by hand to that record alone (as a '
                         'fresh machine would have it) the real notebook said "Windows cleared a restore copy on C: that isn\'t mine to make room '
                         '(a restore point, or another program\'s copy). My copies share that space with it; none of mine were cleared." and the '
                         'room had no standing line (shots 30, 31); with this run\'s own record (32 copies of ours cleared by Windows, Volsnap 33 '
                         'records 882-915, and 27 deleted by hand) "... Windows also cleared a restore copy on C: that isn\'t mine to make room." '
                         '(shot 29). Still not shown: a real restore point cleared by Windows, Volsnap 25/35/36')
    REAL_EVIDENCE['n28'] = 'sandbox/winrec/run-24/p-look.txt'

def race_checks(P):
    """[(t0, tag, check text)] of every race*-check.txt in run dir P that has a result (MODE lines, or run 4's single ALL ORIGINAL / LOSS
    line), oldest first. t0 is the T0 in <TAG>-meta.json (a replace tag's meta carries its delete tag's T0, and its check file is the delete
    tag's, so the pair is read as one); a file with no readable meta sorts first (t0 0)."""
    out = []
    try:
        names = sorted(os.listdir(os.path.join(R, P)))
    except OSError:
        return out
    for nm in names:
        m = re.fullmatch(r'(race\w*)-check\.txt', nm)
        if not m:
            continue
        c = text(P + nm)
        if not race_modes(c):
            continue
        try:
            t0 = float(re.search(r'"t0"\s*:\s*([0-9.]+)', text(P + m.group(1) + '-meta.json')).group(1))
        except (AttributeError, ValueError):
            t0 = 0.0
        out.append((t0, m.group(1), c))
    return sorted(out, key=lambda x: (x[0], x[1]))


def newest_race():
    """(run number, 'sandbox/winrec/run-N/') of the HIGHEST run that has a race*-check.txt with a result, else None. Row 11 reads only this
    run: a newer run's result replaces an older one, whatever the older one said. Inside the run it reads the NEWEST check by T0 (race_checks)."""
    try:
        runs = [int(m.group(1)) for d in os.listdir(os.path.join(R, 'sandbox/winrec')) for m in [re.fullmatch(r'run-(\d+)', d)]
                if m and race_checks('sandbox/winrec/%s/' % d)]
    except OSError:
        return None
    return (max(runs), 'sandbox/winrec/run-%d/' % max(runs)) if runs else None


def race_modes(c):
    """{mode: (all original?, 'ALL ORIGINAL' or 'LOSS n of m')} from a race2-check.txt: a `MODE delete:` / `MODE replace:` line each (run 5
    on), or the single ALL ORIGINAL / LOSS line of the delete-only script (run 4)."""
    out = {}
    for m in re.finditer(r'^MODE (delete|replace): (ALL ORIGINAL|LOSS: (\d+) of (\d+))', c, re.M):
        out[m.group(1)] = (m.group(2) == 'ALL ORIGINAL', m.group(2) if m.group(3) is None else 'LOSS %s of %s' % (m.group(3), m.group(4)))
    if not out:
        if re.search(r'^ALL ORIGINAL', c, re.M):
            out['delete'] = (True, 'ALL ORIGINAL')
        else:
            m = re.search(r'^LOSS: (\d+) of (\d+)', c, re.M)
            if m:
                out['delete'] = (False, 'LOSS %s of %s' % m.groups())
    return out


def race_row(r):
    """Item 11's race: the NEWEST real run's race2-check.txt. Closes only when every D, in the delete mode and in the replace mode, gave
    every original back. The other parts of the row (key equality, second volume) are as run3 left them."""
    base = r[3].split('; race:')[0]
    nr = newest_race()
    if not nr:
        return r
    n, P = nr
    checks = race_checks(P)
    t0, tag, c = checks[-1]
    modes = race_modes(c)
    seen = '; '.join('%s: %s' % (m, modes[m][1]) if m in modes else '%s: NOT RUN' % m for m in ('delete', 'replace'))
    where = 'real Windows run %d (%s%s-check.txt, the newest check of the run by T0 %s)' % (n, P, tag, t0)
    lost = []
    for t, tg, cc in checks[:-1]:
        md = race_modes(cc)
        bad = [(m, md[m][1]) for m in ('delete', 'replace') if m in md and not md[m][0]]
        if bad:
            lost.append('%s%s-check.txt (T0 %s): %s' % (P, tg, t, '; '.join('%s %s' % b for b in bad)))
    if all(m in modes and modes[m][0] for m in ('delete', 'replace')):
        note = ''
        if lost:
            note = ('. An EARLIER check in the same run LOST files and stays on the list: %s. That loss is not a race: Windows deleted its own old C: shadow '
                    'copies; it is tracked as row n11 (the person is not told), README finding 54' % ' | '.join(lost))
        return (r[0], r[1], 'CLOSED', base + '; race: the newest real run (%d) gave every original back in both modes, an overwrite then a delete and an overwrite then a '
                'rename-over, 100 rounds each, 0 to 100 ms: %s%s' % (n, where, note))
    if 'delete' not in modes:
        why = 'the check file has no result line for the delete mode: see the file'
    else:
        why = ''
    out = base + '; race: OPEN on the newest real run, %s: %s. A row closes only when both modes give every original back on the newest run' % (where, seen)
    if n == 4 and not modes.get('delete', (True,))[0]:
        out += ('. Run 4 (16 Nov, delete mode only): an existing file overwritten in place then deleted within 0 to 100 ms came back as the OVERWRITE (junk), by the window\'s line undo, '
                'and also by a go-back to before it that ran after the line undo had put the junk back, though the originals were in a shadow copy (sandbox/winrec/run-4/race2-analysis.txt, '
                'race2-shadow-has-originals.txt); the window\'s answers said ok=True, restored 100, not_restored 0. See README finding 48. Fixed on the Pi (Keeper._late_check, '
                'overwrite_then_delete_gives_original); the replace mode has not run on Windows; the next run runs both (tests/win/real-next.md, Standing cases)')
    return (r[0], r[1], 'OPEN', out + (' (' + why + ')' if why else ''))


def run4(r):
    """Real run 4 (VM 118, 16 Nov, findings 47-): reads sandbox/winrec/run-4/ for n1 (the pair count), n4 (the control before
    install) and item 11's race (an EXISTING file overwritten, then deleted within D ms). Each row closes only on its stated condition."""
    P = 'sandbox/winrec/run-4/'
    if r[0] == 'n1' and exists(P + 'dups-final.out'):
        fin, mid = (re.search(r'diary lines (\d+) change lines (\d+) with mt (\d+) PAIRS (\d+)', text(P + f)) for f in ('dups-final.out', 'dups-2min.out'))
        if fin and mid:
            pairs = (int(mid.group(4)), int(fin.group(4)))
            ev = ('real run 4 (build 0.2.378), tests/win/dups.py on the VM diary about 2 min after the wreck and again just before uninstall '
                  '(%s, %s): %d change lines, %d with mt, pairs %d then %d' % ('dups-2min.out', 'dups-final.out', int(fin.group(2)), int(fin.group(3)), pairs[0], pairs[1]))
            if pairs == (0, 0) and int(fin.group(3)) > 0:
                return (r[0], r[1], 'CLOSED', "the pair rule met on a real Windows: " + ev + '; the old size+kept rule would have counted the pairs whose mt differs '
                        '(real rewrites), see notpairs in dups-final.out. Not shown: a diary of a long-lived install, or a program that rewrites a file with the same last-write time')
            return (r[0], r[1], 'OPEN', "REOPENED/kept open by the pair rule (any pair left keeps n1 open): " + ev)
    if r[0] == 'n4' and exists(P + 'n4-conclusion.txt'):
        c = text(P + 'n4-conclusion.txt')
        ok = all(re.search(k, c, re.M) for k in (r'^CONCLUSION: not ours', r'^YELLOW-BEFORE-INSTALL: yes', r'^SAME-TEXT: yes'))
        have = all(exists(P + 'n4-%s.txt' % st) for st in ('before-install', 'after-install', 'after-wreck'))
        first = next((ln for ln in c.splitlines() if ln.startswith('EVIDENCE:')), 'EVIDENCE: see n4-conclusion.txt')
        if ok and have:
            return (r[0], r[1], 'CLOSED', 'NOT OURS (16 Nov rule: yellow before install, same text): ' + first[len('EVIDENCE:'):].strip() +
                    ' (sandbox/winrec/run-4/n4-conclusion.txt, n4-before-install.txt, n4-after-install.txt, n4-after-wreck.txt). The room sentence '
                    '"I\'m not keeping old versions right now" was NOT looked at in run 4 (the room stayed closed): by code it is the window getting no answer '
                    '(ui/words.py:433), not a Security message; not re-measured')
        return (r[0], r[1], 'OPEN', 'real run 4 probe files %s; conclusion file does not say "not ours" with yellow-before-install and same-text: see n4-conclusion.txt'
                % ('present' if have else 'missing'))
    if r[0] == '11':
        return race_row(r)
    return r


def extra(rows):
    """Found 16 Nov on VM 114 (tests/db-cli-20261116b.txt): a go-back put back a __pycache__ file our own undo had written."""
    fixed = 'own_files_not_put_back' in text('tests/dblines/check-dblines.py') + text('tests/check.py')
    rows.append(item('n5', 'sk back says "Put back 1 file (218 KB)": a __pycache__ file ScriptKitty itself wrote during an undo',
                     'CLOSED (Pi)' if fixed else 'OPEN', 'tests/db-cli-20261116b.txt step 4; check own_files_not_put_back %s'
                     % ('present' if fixed else 'missing')))
    ui = text('tests/win/check-win-ui.py')
    names = ('busy_service_is_not_down', 'stuck_service_still_shows_down', 'view_json_never_torn')
    have = all(('def c_' + n) in ui for n in names)
    rows.append(item('n7', 'Windows service looks stopped while busy (view.json goes stale during a long step)',
                     'CLOSED (Pi)' if have else 'OPEN', 'skd/win.py Beat + Views.heartbeat; checks %s %s'
                     % (', '.join(names), 'present' if have else 'missing')))
    race = text('tests/win/check-win-race.py')
    ver = 'def c_putback_verifies_what_it_wrote' in race
    rows.append(item('n8w', 'put-back says "back" when the bytes it wrote are not the chosen version (race run 4: 99 junk reported '
                            'as restored)', 'CLOSED (Pi)' if ver else 'OPEN',
                     'Windows: skd/win.py Cli._chosen + Cli._verify; check putback_verifies_what_it_wrote %s (tests/win/check-win-race.py)'
                     % ('present' if ver else 'missing')))
    have10 = 'def c_overwrite_then_replace_gives_original' in race
    rows.append(item('n10', 'replace kept by link can bring back an overwrite (a file overwritten in place, then moved over or moved away within ms)',
                     'CLOSED (Pi)' if have10 else 'OPEN',
                     'Windows: skd/win.py Keeper._kept_late (replace and rename lines, as the delete already had); check overwrite_then_replace_gives_original, '
                     'with a control per kind and per way of undoing %s (tests/win/check-win-race.py); not run on a real Windows: the replace mode of race-existing.ps1 is '
                     'a standing case from run 5 (tests/win/real-next.md)' % ('present' if have10 else 'missing')))
    have11 = 'def c_windows_clearing_copies_is_told' in ui and 'def cleared_notices' in text('ui/words.py') and "st['cleared']" in text('skd/win.py')
    rows.append(item('n11', 'Windows can delete ScriptKitty\'s old C: copies to stay under its shadow-storage cap, and the person is not told',
                     'CLOSED (Pi)' if have11 else 'OPEN',
                     'evidence: README finding 54, real run 5 (VolSnap 33 five times in 25 min, C: cap 5.92 GB = 10 percent of the disk); skd/win.py Keeper._reconcile '
                     'records it (Registry.note_cleared), Views._cleared_status puts it in the status, ui/words.py cleared_notices says it in the notebook '
                     '("Windows cleared some of my older copies on C: to make room. Some changes on C: from before HH:MM can\'t be put back now.", HH:MM the oldest copy '
                     'still kept) and as the room\'s standing line; check windows_clearing_copies_is_told with a control (nothing removed, nothing said) and the recording '
                     'cut out %s (tests/win/check-win-ui.py). NOT run on a real Windows. The shadow-storage size is not changed (a decision)'
                     % ('present' if have11 else 'missing')))
    fit = text('tests/words/check-room-fit.py')
    have12 = 'def say(' in fit and 'ROOM_SHORT' in text('ui/words.py') and 'function pickLine' in text('ui/web/room.js')
    rows.append(item('n12', 'the room cut the alarm sentence at two rows ("...new changes may not be" and no more)',
                     'CLOSED (Pi)' if have12 else 'OPEN',
                     'evidence: README finding 57, real run 5 (C-room-125s-alarm-cut.png); ui/words.py ROOM_SHORT short forms, ui/web/room.js pickLine, '
                     'ui/server.py room(); tests/words/check-room-fit.py runs the room\'s own wrap code in node over every room sentence at both widths and has a control '
                     'that the old sentence IS cut %s. NOT seen on a real Windows screen. The alarm still comes about 90 s after a stop (30 s stale view + 60 s '
                     'DOWN_ESCALATE), unchanged: see README finding 57' % ('present' if have12 else 'missing')))
    # run 7 (real Windows, 16 Nov, README findings 71 to 78): three defects found on a real PC, fixed on the Pi (merge bld-run7fix); run 8 proves them
    for rid, title, rel, nms, real in (
            ('n13', 'uninstall (and the copy pruning) deleted a restore point: Windows deletes every older copy on a drive when a newer one is deleted (Volsnap 95)',
             'tests/win/check-win-copies.py', ('c_uninstall_run7_restore_points_stay', 'c_control_run7_old_rule_loses_restore_points', 'c_uninstall_ours_above_restore_points_left'),
             'real run 7 case 6: 43 copies before uninstall, 0 after, a restore point made first among the 2 lost (README findings 71-78)'),
            ('n14', 'an editor\'s save (a .tmp renamed over the file) became a delete plus a rename, not one replace line with an Undo',
             'tests/win/check-win-saverename.py', ('c_save_real_order_is_one_replace', 'c_real_delete_is_still_a_delete', 'c_control_without_fold'),
             'real run 7 case 4: Windows sent Created .tmp, Changed, Deleted essay.txt, Renamed .tmp'),
            ('n15', 'the go-back result showed the raw key "system_left: N" and an amber "Read the lines below" when nothing was lost',
             'tests/win/check-win-goback-words.py', ('c_goback_nothing_lost_reads_calm', 'c_a_loss_still_warns', 'c_control_old_words_fail'),
             'real run 7 case 3 (sk-windows-c3-goback-new-file-left.mp4)')):
        have = all(nm in text(rel) for nm in nms)
        rows.append(item(rid, title, 'CLOSED (Pi)' if have else 'OPEN',
                         'evidence: %s; %s: checks %s %s; NOT yet run on a real Windows (run 8)' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # run 9 (real Windows, 16 Nov, README findings 90, 92, 95): found on a real PC, open until a Pi check names the fix and a real run shows it
    for rid, title, rel, nms, real in (
            ('n16', 'uninstall fails ("could not be removed completely", exit 1) while the ScriptKitty window is open: the ui folder is in use',
             'tests/win/check-win-uninstall.py', ('c_uninstall_closes_the_window_first',), 'real run 9 case 3, README finding 95: failed twice with the window open'),
            ('n17', 'an Undo call can hang 10 minutes after its put-back is done (the window\'s view write hit "Access is denied" on .view.tmp)',
             'tests/win/check-win-undo-hang.py', ('c_undo_answers_after_view_write_fails',), 'real run 9 case 1, README finding 90 (and run 7, finding 72: 9m50s busy); real run 11 held view.json (README finding 112): the window said the service could not be reached, the Undo path itself was not shown'),
            ('n18', 'the notebook said Windows cleared ScriptKitty\'s copies when none was cleared, and ScriptKitty lost track of copies it had made',
             'tests/win/check-win-copies.py', ('c_no_cleared_notice_while_copies_still_listed',), 'real run 9 case 2, README finding 92: no Volsnap 33, every copy still listed')):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        rows.append(item(rid, title, 'CLOSED (Pi)' if have else 'OPEN',
                         'evidence: %s; %s: checks %s %s; NOT yet run on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # runs 8 and 10 (real Windows, README findings 80s and 98-104): the notebook header can sit on "Taking a snapshot; one moment." long after the snapshot is done
    for rid, title, rel, nms, real in (
            ('n19', 'the notebook header stays on "Taking a snapshot; one moment." long after the snapshot is done',
             'tests/win/check-win-busy-line.py', ('c_busy_line_clears_when_snapshot_done',), 'real runs 8 (case 3) and 10 (clip frame at 08:14 VM)'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        rows.append(item(rid, title, 'CLOSED (Pi)' if have else 'OPEN',
                         'evidence: %s; %s: checks %s %s; NOT yet run on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # examiner verdict 16 Nov, findings 9, 11, 12 (left for later then; Pi fixes now)
    for rid, title, rel, nms, real in (
            ('n20', 'a cloud line can mix an agent\'s creates with its deletes, so its one Undo also takes away what the agent made',
             'tests/win/check-win-cloud-split.py', ('c_cloud_creates_and_deletes_are_separate_lines',), 'examiner finding 9 (run-6 n3 screen: "changed 12 things"); REAL RUN 11 FAILED it (README finding 109): the agent\'s deletes and its new objects were ONE line "An agent deleted or overwrote 6 things"'),
            ('n21', 'sk mark on C: says "return value 9" in jargon and does not retry when Windows is busy making another copy',
             'tests/win/check-win-mark-busy.py', ('c_mark_retries_once_when_windows_busy',), 'examiner finding 11 (run 6); real run 11 could not make Windows busy (README finding 110): not shown'),
            ('n22', 'the sk back reply on Windows reads out of order and unclear ("left as made after: 1", "back m26")',
             'tests/win/check-win-back-reply.py', ('c_back_reply_counts_first_and_plain',), 'examiner finding 12 (run-6/n5-sk-back-reply.txt)')):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         ('FAILED on a real Windows: %s; ' % failed if failed else '') +
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # run 12 (real Windows, README finding 117): view.json held by another program with no sharing
    for rid, title, rel, nms, real in (
            ('n23', 'while another program locks the window\'s view file, the window says "Can\'t reach ScriptKitty\'s service" though the service is fine',
             'tests/win/check-win-view-locked.py', ('c_window_calm_while_view_locked',), 'real run 12 case 2: 34 s of the line during a 60 s hold'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # found on the Pi 16 Nov (bld-roomfold): the Mac notebook does not fold cloud calls; 20 deletes would be 20 separate major lines
    for rid, title, rel, nms, real in (
            ('n24', 'Mac notebook: an agent\'s cloud deletes are not folded, so 20 deletes show as 20 separate lines; and the Mac install shipped no cloud engine and no `sk cloud`, so no Mac could write cloud lines at all',
             'tests/cloud/check-cloud-mac-extra.py', ('n24: `sk list` shows the 20 deletes as ONE line', 'CONTROL: the same diary through mac.py before n24', 'peer_uid_mac', 'the window of person 501 puts its own 20 back', 'sudo sk back <time>'),
             'fold: Pi measurement 16 Nov, built 21 Nov (skd/mac.py cloud_runs, 9e4e349), checks tests/mac/check-mac-notebook-cloud.py (8 ok; its CONTROL, the tree before the fold, is kept); engine shipped 22 Nov: skd/cloud.py runs on the Mac path (LaunchDaemon com.scriptkitty.cloud, owner by lsof, certs by cloudcert.py, the CA only in env vars, never the keychain), `sk cloud` and the window/CLI undo by owner in skd/mac.py, carried by build.sh, bundle.sh, install-mac.sh (and removed by its uninstall); Pi: tests/cloud/check-cloud-mac-extra.py 43 ok (20 deletes by a real agent subprocess as uid 501 through the engine, ONE `sk list` line, owner in the diary, window of 501 refused for 502\'s burst, every put-back read back by SHA-256; the same check copied into a tree at the parent 115a278 gives 1 ok, 3 FAIL and stops: no cloud engine for the Mac there), tests/install/check-installers.sh 33 ok, tests/install/check-mac-pkg-extra.sh 14 ok (control: nocloud), tests/mac/check-mac-uninstall-extra.sh 9 ok (control: 8 ok, 1 FAIL on the parent installer); the real Mac script tests/mac/real/real-cloud.sh (20 deletes against a stand-in service on 127.0.0.1, ONE `sudo sk list` line, `sudo sk undo` and the window\'s Undo read back by SHA-256) is written; what the Pi could only guess (lsof on a Mac, /etc/ssl/cert.pem as the upstream bundle, launchd) is measured there'+ n24_real_text()),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        n24r = n24_real_run()
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else ('CLOSED' if n24r else 'CLOSED (Pi)'),
                         'evidence: %s; %s: checks %s %s; %s' % (real, rel, ', '.join(nms), 'present' if have else 'missing',
                                                                'real Mac: see above' if n24r else 'NOT yet passed on a real Mac')))
    # run 13 (real Windows, README findings 120 onward): the room and cloud lines
    for rid, title, rel, nms, real in (
            ('n25', 'room: a cloud line cannot be acted on from the room (no Undo of its own, only "Go back to here"); close cloud moments sit about 1 pixel apart on the thread; with a plant or books down the cat says "Tap the plant" instead of the cloud line',
             'tests/win/check-win-room-cloud.py', ('c_room_cloud_line_has_its_own_undo', 'c_room_close_moments_can_be_picked', 'c_room_cloud_line_is_said'), 'real run 13 case 1 (run-13/n20-room-lines.txt, the clip)'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # run 14 (real Windows, README findings 126-130): the room's cloud line on screen
    for rid, title, rel, nms, real in (
            ('n26', 'room: the "Undo this" button covers the end of the cat\'s cloud line, so the words are cut off ("An agent deleted or overwrote 4 things on p...")',
             'tests/win/check-win-room-cloud.py', ('c_room_cloud_line_not_covered',), 'real run 14 case 1 (run-14/shots/pick-*.png)'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # examiner finding 8: the install page is out of date for Windows and SmartScreen was never seen
    for rid, title, rel, nms, real in (
            ('n27', 'install page: says Windows never ran and gives no Windows steps; what SmartScreen and UAC show for the unsigned installer was never seen or explained',
             'tests/site/check-install-page.py', ('c_install_page_has_windows_steps',), 'examiner finding 8 (site/install.html:100-104)'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    # real run 16 (finding 137): a fresh install says the drive is full of copies, with 42 GB free
    for rid, title, rel, nms, real in (
            ('n28', 'room says "C: is full: edits inside files there can\'t be undone for now." right after a fresh install, with 42 GB free on C:',
             'tests/win/check-win-full-notice.py', ('c_fresh_install_no_full_notice', 'c_full_notice_says_copies_not_disk'), 'real run 16 (sandbox/winrec/README.md finding 137)'),):
        have = all(nm in text(rel) for nm in nms) if exists(rel) else False
        failed = REAL_FAILED.get(rid)
        rows.append(item(rid, title, 'OPEN' if (failed or not have) else 'CLOSED (Pi)',
                         'evidence: %s; %s: checks %s %s; NOT yet passed on a real Windows' % (real, rel, ', '.join(nms), 'present' if have else 'missing')))
    for rid, eng, rel, nm in (('n8l', 'Linux', 'tests/dblines/check-putback-linux.py', 'putback_verifies_linux'),
                              ('n8m', 'Mac', 'tests/mac/check-mac-safety.py', 'putback_verifies_mac'),
                              ('n8c', 'cloud', 'tests/cloud/check-cloud.py', 'putback_verifies_cloud')):
        have = nm in text(rel)
        real = MAC_REAL.get(rid) if exists('tests/mac/real-runs/run-4/safety.txt') else None
        if rid == 'n8c':
            # real services, 22 Nov (night-lin; tests/agent/real/REPORT.md "22 Nov"): PocketBase 0.30 (REST) and SeaweedFS (S3), VM 116
            pb = real_cloud('pocketbase-putback-20261122', ('A-back.txt', 'read again: the same bytes'), ('A-verdict.txt', '0 gone, 0 new, 0 changed'),
                            ('B-back.txt', 'came back different from the copy'), ('B-back.txt', 'sk back exit 1'), ('B-verdict.txt', '4 changed'))
            s3 = real_cloud('s3-putback-20261122', ('A-back.txt', 'read again: the same bytes'), ('A-verdict.txt', '0 gone, 0 new, 0 changed'),
                            ('B-verdict.txt', '0 gone, 0 new, 0 changed'))
            if have and pb and s3:
                real = (True, 'real services, VM 116, 22 Nov: (REST) PocketBase 0.30: 4 deleted records put back and read again "the same bytes" (A-back.txt), then the same service made to store titles lower-cased on create by a pb_hooks file: '
                        'the put-back answered 2xx and was NOT counted as back: "came back different from the copy: title", exit 1, and the service\'s own state afterwards agreed (4 records changed, "Task 8 Alpha" -> "task 8 alpha"; '
                        'tests/agent/real/real-runs/pocketbase-putback-20261122/); (S3) SeaweedFS S3 (MinIO no longer publishes images or binaries): 6 objects and their bucket deleted, then one object overwritten and one deleted: each put-back read again '
                        '"the same bytes", every object SHA-256, content-type and x-amz-meta equal to before (real-runs/s3-putback-20261122/). A wrong write was NOT provoked on a real S3 service (only on the REST one); the Pi check\'s control (rule cut out) stands for S3')
        rows.append(item(rid, 'put-back says "back" without checking what it wrote: %s' % eng,
                         ('CLOSED' if real and real[0] else 'CLOSED (Pi)') if have else 'OPEN',
                         '%s: check %s %s' % (rel, nm, 'present' if have else 'missing') + (('; real Mac: ' if rid == 'n8m' else '; ') + real[1] if real else '')))
    # found on real Linux by night round 1 (VM 116, probe1/probe2) and rooted on VM 119 in round 2: `sk back @T` with T read in the
    # same breath as a change missed it, for every size
    l1_dir = 'tests/agent/real/real-runs/linux-subsec-20261122/'
    l1_check = 'back_at_time_linux' in text('tests/dblines/check-back-at-time-linux.py') and 'ev_t(st)' in text('skd/daemon.py')
    l1_real = (exists(l1_dir + 'back-fixed-night2-lin.txt') and 'pre gap 0ms size 3000000: 5 of 5' in text(l1_dir + 'back-fixed-night2-lin.txt')
               and 'pre gap 0ms size 3000000: 1 of 3' in text(l1_dir + 'back-parent-a333932.txt')
               and 'lines stamped at or before T: 0 of 40' in text(l1_dir + 'stamp-fixed-night2-lin.txt'))
    rows.append(item('l1', '`sk back @T` put nothing back for a change made just after T (T read in the same breath as the delete, or a few ms before): 20 KB and 100 KB files missed, 3 KB sometimes not',
                     ('CLOSED' if l1_real else 'CLOSED (Pi)') if l1_check else 'OPEN',
                     'cause measured on real Linux (VM 119, kernel 6.12, HZ=250, clock_getres 4 ms), not size: the diary stamped a change with the file\'s own time, which the kernel reads from its coarse clock, '
                     '0.4 to 5.3 ms BEFORE the real moment in 24 of 24 deletes (3 KB to 3 MB, both ways the service holds a deleted file) and 60 of 60 in a second run, so a T read just before the change was later than the line; '
                     'size only chose which time source the line had (a pack record or a second name), both were coarse; 3 KB "came back" in round 1 by luck of the tick. '
                     'fix: skd/daemon.py SLACK = two ticks (8 ms), ev_t for in-place changes; check tests/dblines/check-back-at-time-linux.py back_at_time_linux (control: 5 FAIL on a333932, 0 FAIL after). '
                     'real run, same probe as before the fix (tests/agent/real/real-runs/linux-subsec-20261122/, probe-back.py): on the parent a333932, `sk back @T` with T read just before the unlink gave equal SHA-256 for 9 of 24 '
                     '(same breath 2 of 12, T 4 ms before 7 of 12; 3 KB, 20 KB, 100 KB, 3 MB all lost some); with the fix 40 of 40 equal (5 each of the four sizes, T in the same breath and T 4 ms before), '
                     'and the stamps: 0 of 40 at or before T (earliest +0.26 ms). The other side, measured: a file deleted 1, 3, 6, 10 or 100 ms BEFORE T was correctly left alone (all 5 of 5 each); '
                     'a T read right after the unlink returns (under a millisecond) puts the file back (0 of 5 left alone per size), which the parent did not (3 of 3 each); the limit is stated in DESIGN.md section 2.6'))
    # round 2 (22 Nov), found by round 1's skeptic: Pi checks left helper processes behind (parent 1) and disturbed the next run
    _k1 = (all(exists(f) for f in ('tests/cloud/procguard.py', 'ui/dev/leash.py', 'tests/cloud/check-cloud-leftovers-extra.py'))
           and 'procguard.start_engine' in text('tests/cloud/check-cloud-win-extra.py') and 'start_engine(' in text('tests/cloud/check-cloud-mac-extra.py')
           and text('ui/dev/cdp.py').count('leash.popen') == 1 and 'leash.popen' in text('ui/dev/room_smoke.py') and 'leash' in text('tests/win/check-win-room-cloud.py'))
    rows.append(item('k1', 'Pi checks leave processes behind: the cloud engine (check-cloud-mac-extra, check-cloud-win-extra) and the stand-in engine + headless Chromium '
                     '(room_smoke, check-win-room-cloud) outlive a check that dies, is timed out or is killed; the Mac check also died with an IndexError without its work-dir argument',
                     'CLOSED (Pi)' if _k1 else 'OPEN',
                     'measured 22 Nov on the tree before the fix (a333932): tests/cloud/check-cloud-leftovers-extra.py runs each check as a real child process from a copy of the tree under its own path and counts the '
                     'processes whose command line holds that path afterwards: 4 ok, 12 FAIL (cloud engine left, ppid 1, after an exception half way, SIGTERM and SIGKILL, for both the Mac and the Windows check; '
                     'stand-in engine + Chromium tree, 11 processes, after SIGTERM and SIGKILL of room_smoke and of check-win-room-cloud; IndexError on the Mac and Windows checks without the argument); after the fix 16 ok, 0 FAIL '
                     '(every helper is tracked and stopped by tests/cloud/procguard.py / ui/dev/leash.py on the end, an exception, SIGTERM/SIGINT/SIGHUP, and, for SIGKILL, PR_SET_PDEATHSIG). '
                     'A full pi-suites run on the old tree left 0 processes of its own tree behind (ps before/after): the leak was only on the ways out that are not "ran to the end". '
                     'Found, not mine to kill: fake_engine.py (parent 1) from the scriptkitty-ui checkout, started 12 Nov and still running'))
    # found on the real Mac (GitHub's macos-15, 21 Nov, runs 2-6; tests/mac/REAL-RUN.md)
    ev = exists('tests/mac/real-runs/run-4/safety.txt')
    for rid, title, state_fn, basis in (
            ('m1', 'Mac: no APFS snapshot on GitHub\'s hosted Mac, so edits inside a file (and row 8\'s restore) cannot be shown there',
             lambda: m1_state(),
             'runs 2-7: `tmutil localsnapshot` fails even from root\'s own shell with SIP off, Full Disk Access granted and Time Machine on '
             '(backupd: TM_MSG_CREATE_LOCAL_SNAPSHOTS message failed!, run-4/snap-before-fda.txt); a delete, an undo and a go-back of '
             'deleted files all came back with equal SHA-256; f3/f4 (edited in place) did not. Whether a person\'s own Mac takes them is not known (not measured)'
             + m1_basis()),
            ('m2', 'Mac: a person\'s own change was one group with macOS\'s ~/Library databases written in the same seconds, so their undo reached into those',
             lambda: ('CLOSED' if ev else 'CLOSED (Pi)') if 'in_library' in text('skd/mac.py') else 'OPEN',
             'real run 3 group 340 (mine.txt with Biome, Trial, StatusKit); fixed 1849b05: tests/mac/check-mac-library-apart.py (with a control); '
             'real Mac run 4: row 9 control "runner\'s own undo of their own delete through the socket puts it back, same SHA-256" (run-4/safety.txt)'),
            ('m3', 'Mac: after `sudo diskutil enableOwnership`, a person\'s own disk met "its top folder could be changed by someone other than an administrator" with no way on',
             lambda: ('CLOSED' if exists('tests/mac/real-runs/run-7/r10-after-chown.txt') else 'CLOSED (Pi)') if 'its top folder belongs to a person' in text('skd/mac.py') else 'OPEN',
             'real run 3 r10-after-enable.txt; fixed 1849b05: the words name `sudo chown root:wheel VOL && sudo chmod 1777 VOL`, check '
             'disk_whose_top_folder_is_a_persons_names_the_way_on (with a control); real Mac run 4 shows the new words (run-4/r10-after-enable.txt); '
             'real Mac run 7: after that command, `sk status` no longer names the disk (run-7/r10-after-chown.txt, run-7/safety.txt)'),
            ('m4', 'Mac: Gatekeeper rejects the downloaded .pkg ("no usable signature"); a Developer ID to sign it is a purchase',
             lambda: m4_state(),
             m4_basis()),
            ('m5', 'Mac: the .pkg said nothing in Installer about Full Disk Access, and the pane did not open (no SUDO_USER under Installer.app)',
             lambda: (('CLOSED' if exists('tests/mac/real-runs/run-21/shot-after-close.png') else 'CLOSED (Pi)')
                      if m5_fixed() else 'OPEN (System Settings covers Installer\'s last page: runs 18-20)')
             if 'conclusion.html' in text('packaging/mac-pkg/build.sh') else 'OPEN',
             'real run 2 screenshot after install: no pane; fixed 0ec05c3 (Installer welcome and last pages; the pane opens for the console user); '
             'real Mac run 4: the Full Disk Access pane was open on screen after the install (shot-window.png); '
             + ('REAL MAC run 18 (45027175273): Installer.app opened the .pkg (no mark) and was driven page by page through System Events (AXPress on Continue, Continue, Install; '
                'tests/mac/real/real-installer.sh, installer-drive.js); no password box showed because the runner\'s install right system.install.software had been set to allow first (logged, run-18/installer.txt). '
                'The last page, read on the shots: with Installer brought to the front (shot-installer-last-front.png) "The installation was completed successfully." and the Summary page '
                '"ScriptKitty is on.", the Full Disk Access step in bold, steps 1-2 with the launcher\'s path, the cat in the menu bar; the rest of the page (sudo sk restart, uninstall) is below the fold, not seen. '
                'As it was when the install ended (shot-installer-last.png), System Settings at Full Disk Access was in FRONT and covered Installer (it had been open behind since the one-liner\'s install earlier in that job), '
                'and ScriptKitty was not in its list (no grant). The receipt was there afterwards (run-18/install.txt: "installed by Installer.app"). Not seen: a person pressing the buttons, the password box'
                + ('. From a clean start, REAL MAC runs 19 and 20 (45031269120, 45031795957; job mac-dryrun): System Settings closed first, the .pkg installed by Installer.app alone '
                   '(real-installer.sh: Continue, Continue, Install; receipt there). At the end (shot-installer-last.png, both runs, read) System Settings at Full Disk Access is in FRONT '
                   '(its name in the menu bar) and covers Installer\'s last page completely; ScriptKitty is not in its list. Its process started DURING the install (14:12:25 in run 19, '
                   '14:17:55 in run 20, Installer driven 14:11:38-14:12:34 and 14:17:09-14:18:04; m5-clean.txt): the .pkg\'s own postinstall opened it (packaging/install-mac.sh, the '
                   'open x-apple.systempreferences line). So the last page with the Full Disk Access steps is hidden behind the pane it tells the person to use; Installer brought to the front '
                   'shows it (shot-installer-last-front.png). Not measured: the frontmost app by System Events (it errored, -1719); a person\'s own Mac'
                   if exists('tests/mac/real-runs/run-20/shot-installer-last.png') else '')
                + ('. FIXED 1046c90: under Installer (the postinstall sets SK_FROM_PKG) install-mac.sh no longer opens the pane; it loads a launchd job '
                   'for the person at the screen (fda-pane.plist, fda-pane.sh) that waits for Installer to quit, at most 1800 s, then opens it, and gives up without a word '
                   'after that; if launchd refuses the job the same waiter runs detached as the person. The one-line install opens the pane at once, as before. '
                   'The last page says "When you press Close, System Settings opens at Privacy & Security > Full Disk Access". Pi check with control: '
                   'tests/install/check-mac-pane-after-extra.sh (in pi-suites), 11 ok on 1046c90, 2 ok 9 FAIL on the parent e992055 (tests/install/m5-pane-after-controls.txt)'
                   if m5_fixed() else '')
                + ('. REAL MAC run 21 (45035248919, job mac-m5, branch w30-m5-close cbf5cee; tests/mac/real-runs/run-21/RUN.txt): installed files\' SHA-256 '
                   'equal to the branch (mac.py, ui/server.py, ui/words.py, and fda-pane.sh / fda-pane.plist to what the branch\'s install-mac.sh writes on the Pi). '
                   'From a clean start (no System Settings process, logged), the .pkg by Installer.app: at the end, as it was (shot-installer-last.png, read), '
                   'Installer is in FRONT with the last page (its first screen; step 3 and the rest are below the fold, not scrolled) and step 1 "Read this first. When you press Close, System Settings opens ..."; no System Settings '
                   'process before Close; the waiter running as a job of uid 501 (its log: waiting since 14:55:52). Close pressed (AXPress) 14:56:08, Installer gone 14:56:09, '
                   'System Settings started 14:56:08 (ps lstart; waiter log "Installer has quit: opening Full Disk Access"); after it (shot-after-close.png, read) '
                   'System Settings in FRONT at Full Disk Access, ScriptKitty not in its list (no grant made). Uninstall: the waiter job gone. Not measured: a hand on '
                   'Close (it was AXPress), the password box, the 1800 s give-up and the no-launchd fallback on a real Mac (Pi only); a person\'s own Mac'
                   if m5_fixed() and exists('tests/mac/real-runs/run-21/shot-after-close.png') else '')
                if exists('tests/mac/real-runs/run-18/shot-installer-last-front.png') else 'the last page itself not yet seen on screen'))):
        rows.append(item(rid, title, state_fn(), basis + (m5_tails_words() if rid == 'm5' else '')))
    rows.append(m6_row())
    # the examiner's one look at the Mac milestone (exam/MAC-20261121.md, 21 Nov), fixed in the order a person meets them;
    # real Mac run 10 (44945816187, main 0aedafa): tests/mac/real-runs/run-10/
    r10 = lambda rel: text('tests/mac/real-runs/run-10/' + rel) if exists('tests/mac/real-runs/run-10/' + rel) else ''
    x5_script = exists('tests/mac/real/real-x5.sh') and exists('tests/mac/check-mac-x5-extra.sh')
    x5_opened = ''
    for d in sorted(os.listdir(os.path.join(R, 'tests/mac/real-runs'))) if exists('tests/mac/real-runs') else []:
        t = text('tests/mac/real-runs/%s/results-x5.txt' % d)
        m = re.search(r'^RESULT x5 OPENED: .*', t, re.M)
        if m and 'shot-x5-' in ''.join(os.listdir(os.path.join(R, 'tests/mac/real-runs', d))):
            x5_opened = '%s/results-x5.txt: %s' % (d, m.group(0)[:160])
    r11 = lambda rel: text('tests/mac/real-runs/run-11/' + rel) if exists('tests/mac/real-runs/run-11/' + rel) else ''
    mac, pages = text('skd/mac.py'), text('tests/mac/check-mac-pages.py')
    for rid, title, state, basis in (
            ('x1', 'Mac exam 1 (HIGH): the unsigned .pkg is "Not Opened" and nobody tells the person the way past',
             'CLOSED (words; way past unseen)' if 'Open Anyway' in text('packaging/mac-pkg/build.sh') and 'not been seen working' in text('site/install.html') else 'OPEN',
             'fbbee5a: install page and the Installer welcome page name System Settings > Privacy & Security > Open Anyway; check-mac-pages; '
             'real run 10: the welcome page seen on screen with those words (shot-installer-welcome.png); real run 11: after "Not Opened" the Security section showed no Open Anyway line, so 1649d1b says the way past has not been seen working. '
             'Signing stays a purchase, for the owner to choose (m4: stated limit); the Terminal one-liner is the way around, and the page and README lead with it, the welcome page names it'
             + (' 977389b: the one-liner is now the welcome page\'s FIRST paragraph (run-14\'s shot had it below the fold); check-mac-wayin.py judges it with a layout model read off that shot (13 ok; FAILs on f11b664, tests/mac/w30-pi-controls.txt); '
                'real run 18: shot-installer-welcome.png and shot-wayin-without-mark.png, read, show the line "curl -fsSL <address>/install-mac.sh | sudo bash" in the first paragraph without scrolling'
                if exists('tests/mac/real-runs/run-18/shot-installer-welcome.png') else '')),
            ('x2', 'Mac exam 2 (HIGH): the installer promised undo of edits inside files; nothing said up front that this Mac takes no snapshots',
             ('CLOSED' if "isn't letting me take snapshots" in r10('status-before.txt') else 'CLOSED (Pi)') if 'snapshots_failing' in mac else 'OPEN',
             'ce383f6: status, notebook and the room\'s standing line say it from the first look until a snapshot is taken; Installer pages promise only that; '
             'check no_snapshots_said_up_front_until_one_works (control); real run 10: sk status said it before any edit (status-before.txt), the room showed it (shot-window.png)'),
            ('x3', 'Mac exam 3 (MEDIUM): Full Disk Access never seen to matter or to work',
             'CLOSED (words)' if 'nothing in Documents' not in text('packaging/mac-pkg/build.sh') else 'OPEN',
             'real run 10: a file deleted in ~/Documents came back, same SHA-256, both BEFORE and after the grant (results-fda.txt): on GitHub\'s Mac it made no '
             'difference; c9a8f23: the installer no longer says "nothing ... is kept" without it, the limits page says what was measured. '
             'Pressing the grant by hand on a person\'s Mac: not tried (needs a Mac that is not GitHub\'s)'),
            ('x4', 'Mac exam 4 (LOW): a grant did nothing until `sudo sk restart` (denied folders never tried again)',
             'CLOSED (Pi)' if 'def retry_denied' in mac else 'OPEN',
             '84972bf: tried again each minute; check denied_folder_tried_again_without_a_restart (control). Not shown on a real Mac: GitHub\'s Mac denied nothing (x3), '
             'so the Installer\'s last page keeps its restart step'),
            ('x5', 'Mac exam 5 (MEDIUM): the window seen only in Chrome started by `sk window`',
             ('CLOSED' if x5_opened else 'CLOSED (Safari seen; from the cat\'s menu unseen; click script written and Pi-checked, not yet run on a Mac)'
              if x5_script else 'CLOSED (Safari seen; from the cat\'s menu unseen)') if exists('tests/mac/real-runs/run-10/window-probes.txt') else 'OPEN',
             'real run 10: with Chrome moved aside `sk window` opened the room in Safari, whole, with the standing line (shot-window-nochrome.png); '
             'the cat\'s menu could not be clicked by a script (runs 10 and 11, window-probes.txt: System Events had no menu bar 2 in the cat\'s process): opening from the cat not seen. '
             + ('night build: tests/mac/real/real-x5.sh writes Accessibility and PostEvent grants into the system TCC.db (SIP is off on GitHub\'s Mac), then clicks the cat by System Events, '
                'by the cat\'s own AXExtrasMenuBar, by a real mouse event where CGWindowList puts its status item, and by keyboard, each bounded, with a before-shot (no window) and a shot of the open menu '
                'and of the window; tests/mac/real/cat-click.c is the click tool; tests/mac/check-mac-x5-extra.sh (Pi, fakes, 25 checks with controls) shows the script\'s logic and that the C compiles against '
                'remembered declarations. ' + ('' if x5_opened else 'NOT run on a Mac yet: no result of a click is claimed. ') if x5_script else '')
             + ('REAL MAC: %s. Seen, run-14 (44992870511) and again run-15 (44993437821): before any click 0 Chrome app processes and the screen without a ScriptKitty window (shot-x5-before.png); '
                'the cat\'s menu open in the menu bar with "Open ScriptKitty", the status line and "Quit" (shot-x5-ax-menu.png); then the room window titled ScriptKitty in Chrome (shot-x5-ax-window.png); '
                'the screenshots were read, they show what the RESULT lines say. HOW: the cat\'s own menu was activated through the Accessibility API (AXPress on its status item, then on "Open ScriptKitty"), '
                'not by a real mouse click: the System Events way failed again (no menu seen) and the mouse and keyboard ways were not needed. '
                'The grants were written into TCC.db with SIP off, as GitHub\'s Mac allows' % x5_opened if x5_opened else '')
             + ('. BY A REAL MOUSE CLICK, run 18 (45027175273; real-x5.sh now tries the mouse first, check-mac-x5-extra.sh 26 ok, its new check FAILs on f11b664): a CGEvent click at 788,12, the middle of the cat\'s status item '
                '(CGWindowList: 771 0 34 24), opened the menu (read on shot-x5-mouse-menu.png: "Open ScriptKitty", "Keeping. Changes are happening right now.", "Quit"); a second CGEvent click at 872,41 '
                '(the item\'s place read through Accessibility, not pressed through it) opened the room in a Chrome app window titled ScriptKitty (shot-x5-mouse-window.png), where shot-x5-before.png showed none and 0 Chrome app processes. '
                'Synthetic mouse events from a program with PostEvent and Accessibility written into TCC.db, not a hand: a person\'s own click on a person\'s own Mac is still not seen'
                if 'by way mouse' in x5_opened else '')),
            ('x6', 'Mac exam 6 (LOW): `sudo sk list` mostly macOS talking to itself',
             'CLOSED (Pi)' if 'def cmd_list' in mac else 'OPEN', 'a344a15, 9935a8f: ~/Library and Photos library lines folded into one; `--all` shows each; check list_folds_library_lines (control)'),
            ('x7', 'Mac exam 7 (HIGH): a go-back reached into macOS\'s own files in ~/Library (and could write an old -shm in place)',
             ('CLOSED' if "own files in ~/Library changed after that time too" in r10('back.txt') else 'CLOSED (Pi)') if 'set_library_apart' in mac else 'OPEN',
             'bd5ec9e: left alone unless --library; -shm/-wal never written in place; checks goback_leaves_library_alone, goback_never_writes_a_shm_or_wal_in_place, '
             'window_goback_leaves_library_alone (controls); real run 10: "10 of macOS\'s and apps\' own files in ~/Library ... left as they are" (back.txt). Run 10 also showed x15'),
            ('x8', 'Mac exam 8 (MEDIUM): main disk\'s store failing said only in a diary note',
             ('CLOSED' if 'Nothing on this Mac can be undone' in r10('r6-status.txt') else 'CLOSED (Pi)') if 'def main_disk_words' in mac else 'OPEN',
             'f552c5e: status names it (cat not protecting, notebook), `sk status` checks and says it; check main_disk_store_failing_is_said (control); '
             'real run 10 row 6: both said it (r6-status.txt, safety.txt)'),
            ('x9', 'Mac exam 9 (LOW): covering a person\'s disk took two commands, the second shown only after the first',
             ('CLOSED' if 'both commands that cover the disk are named at once' in r10('safety.txt') else 'CLOSED (Pi)') if 'top_admins' in mac else 'OPEN',
             'ae74301: both in one sentence when the top folder is not an administrator\'s; check with a control; real run 10 row 10 PASS (safety.txt)'),
            ('x10', 'Mac exam 10 (LOW): an undo called itself a go-back',
             ('CLOSED' if 'To take this back: sudo sk back m' in r10('undo.txt') else 'CLOSED (Pi)') if 'To take this go-back back' not in mac else 'OPEN',
             '95ca918 (check back_reply_names_sk_not_mac_py); real run 10 undo.txt: "To take this back: sudo sk back mN"'),
            ('x11', 'Mac exam 11 (LOW): after uninstall the cat stayed, and the leftovers came with no command',
             ('CLOSED' if 'no cat process left' in r11('uninstall.txt') else 'CLOSED (Pi)') if 'To remove them when sure' in text('packaging/install-mac.sh') else 'OPEN',
             '8a01182: every user\'s cat stopped, sizes and the exact `sudo rm -rf` line; tests/mac/check-mac-uninstall-extra.sh (control); real run 11: "its cat is gone from the menu bar", no cat process left, menu bar screenshot without the cat; '
             'its size (du, 3.5G of links to files still in folders) replaced by what removal frees: 838bf51; '
             + (('real Mac run 27 (45117043627, run-27/uninstall.txt, main 94c90fe): rc 0, the service, the cat\'s agent, sk, the '
                 'program, both plists and every process gone, and /var/run/scriptkitty.sock LEFT (srw-rw-rw- root daemon); fixed '
                 '(install-mac.sh\'s uninstall.sh removes it), tests/mac/check-mac-uninstall-leaves-nothing-extra.sh runs that '
                 'uninstall.sh with a real socket: this tree 10 ok, the parent 94c90fe 9 ok 1 FAIL '
                 '(tests/mac/uninstall-sock-control-20261123.txt); not on a real Mac yet (planned: tests/mac/NEXT-MAC-RUN.md P4, with the cloud plist)')
                if ('rm -f /var/run/scriptkitty.sock' in text('packaging/install-mac.sh')
                    and re.search(r'^10 ok, 0 FAIL$', text('tests/mac/uninstall-sock-control-20261123.txt').split('==================== CONTROL', 1)[0], re.M)
                    and re.search(r'^9 ok, 1 FAIL$', (text('tests/mac/uninstall-sock-control-20261123.txt').split('==================== CONTROL', 1) + [''])[1], re.M)
                    and exists('tests/mac/check-mac-uninstall-leaves-nothing-extra.sh'))
                else 'real Mac run 27 left /var/run/scriptkitty.sock after the uninstall: NOT fixed as required')),
            ('x12', 'Mac exam 12 (MEDIUM): the home page said the Mac was never run; the limits page had no Mac limits',
             'CLOSED' if 'home page' in pages else 'OPEN', '4db54e5: home page rows, an "On a Mac" section on limits.html; check-mac-pages'),
            ('x13', 'Mac exam 13 (MEDIUM): Full Disk Access is held by the shipped Python, not by ScriptKitty',
             ('CLOSED (built and wired; the guard itself unseen)' if exists('tests/mac/real-runs/run-13/results-x13.txt') else 'CLOSED (Pi)')
             if exists('packaging/mac-launcher/ScriptKitty') and '<string>$REAL_LIB/ScriptKitty</string>' in text('packaging/install-mac.sh') else
             ('OPEN (said)' if 'Python that ScriptKitty brings' in text('site/limits.html') else 'OPEN'),
             '1294c67: the service is started by ScriptKitty\'s own launcher (packaging/mac-launcher; built on GitHub macos-15, run 44949959137; universal, ad-hoc signed, hardened runtime, '
             'sha256 c216d21a pinned in install-mac.sh); the installer, the Installer\'s last page and the README name it, not Python; check-mac-launcher, check-installers, check-mac-pkg-extra (controls). '
             'Real Mac runs 12 (44950588197) and 13 (44951332430): launchd started the launcher (parent 1) and the service as its child; deleted files in ~/Documents and ~/Library/Safari came back with '
             'the grant on the launcher only. NOT seen: the guard itself: there, python3 run directly as a root LaunchDaemon or as the person\'s LaunchAgent read Safari, Mail, Messages and both TCC.db '
             'with no grant at all (control), so neither "the launcher\'s grant lets the service in" nor "the Python is kept out" could show; the launcher\'s name on the Full Disk Access page '
             '(rows written into TCC.db were not drawn); `tccutil reset` cannot remove it (-10814), so 3c68dc8 tells the person. Needs a Mac with SIP on (a person\'s own)'),
            ('x14', 'Mac exam 14 (LOW, tests): a group-writable TMPDIR failed the Mac checks in bulk with no cause named',
             'CLOSED' if exists('tests/mac/scratch_ok.py') else 'OPEN', 'f77e8bb: one line names the folder; tests/mac/check-mac-scratch-extra.sh (control)'),
            ('x15', 'Mac (real run 10): a go-back put back a file inside ~/Pictures/Photos Library.photoslibrary while macOS\'s Photos service was writing it, and tried its -shm and .lock',
             ('CLOSED' if 'Photos library alone' in r11('results.txt') else 'CLOSED (Pi)') if '.photoslibrary' in mac else 'OPEN',
             'run-10/back.txt; 9935a8f: a Photos library is set apart like ~/Library; checks extended; real run 11: nothing there put back or tried (results.txt, back.txt)')):
        rows.append(item(rid, title, state, basis))
    have = 'putback_verifies_db_content' in text('tests/dblines/check-dblines.py')
    vm = exists('tests/db-cli-20261116c.txt')
    rows.append(item('n9d', 'database put-back said "restored" after a row-count check only: one changed value with the same count passed',
                     'CLOSED (Pi)' if have else 'OPEN', 'tests/dblines/check-dblines.py: check putback_verifies_db_content %s (md5 of the rows in key order, '
                     'in pgtrash._swap_one before the commit; too big to hash is said); real PostgreSQL: tests/db-cli-20261116c.txt %s'
                     % ('present' if have else 'missing', 'present' if vm else 'not yet')))
    have = 'putback_verifies_graphql' in text('tests/cloud/check-cloud.py') and 'graphql_unreadable_says_sent_not_back' in text('tests/cloud/check-cloud.py')
    wk = real_cloud('wikijs-putback-20261122', ('A-back.txt', 'read again: every field it put back is the same'), ('A-verdict.txt', '0 gone, 0 new, 0 changed'),
                    ('B-read-refused.txt', 'Forbidden'), ('B-back.txt', "sent back; the service didn't let us check"), ('B-back.txt', 'sk back exit 1'),
                    ('B-verdict.txt', '0 gone, 0 new, 0 changed'))
    wk_note = ('real Wiki.js 2 (GraphQL only, self-hosted, VM 116, 22 Nov, tests/agent/real/real-runs/wikijs-putback-20261122/): two pages deleted with pages{delete(id)}, one `sk back`: both made again under new ids (6->7, 5->8), each '
               '"read again: every field it put back is the same", and the pages read with the admin login equal to before (A-verdict.txt: 0 gone, 0 new, 0 changed); then the key\'s group lost read:pages (the real key\'s own read answers Forbidden, '
               'B-read-refused.txt) and the same delete was undone: "pages create sent back; the service didn\'t let us check" twice, `Put nothing back`, exit 1, never "back"; the service had in fact made both pages (admin read: 0 gone), '
               'so the words say what the engine could verify, not what happened. A real defect the run showed, fixed: the line said the address twice ("POST http://h/graphql  POST http://h/graphql: ..."; '
               'control-before-fix-B-back.txt); check graphql_not_back_line_names_the_address_once with a control. A wrong write caught on a real GraphQL service was not provoked (Wiki.js stores what it is given)') if wk else ''
    rows.append(item('n9g', 'GraphQL put-back compared only the mutation\'s own answer, never read the thing again',
                     ('CLOSED' if (have and wk) else 'CLOSED (Pi)') if have else 'OPEN', 'tests/cloud/check-cloud.py: checks putback_verifies_graphql and graphql_unreadable_says_sent_not_back %s; %s' % (
                         'present' if have else 'missing', wk_note or '(stand-in service; a real GraphQL service not run)')))
    have = 'db_headline_counts_only_checked' in text('tests/dblines/check-dblines.py')
    rows.append(item('n9h', 'database headline counts unchecked tables',
                     'CLOSED (Pi)' if have else 'OPEN', 'tests/dblines/check-dblines.py: check db_headline_counts_only_checked %s (CLI line and window words; '
                     'unchecked tables are their own clause; whole databases say "not checked row by row")' % ('present' if have else 'missing')))
    return rows


def upgrade(rows):
    rows = extra(rows)
    out = []
    for r in map(run4, map(run3, rows)):
        if r[0] in REAL_SEEN and r[2] == 'CLOSED (Pi)' and exists(REAL_EVIDENCE.get(r[0], 'sandbox/winrec/run-cloud-undo-2/answers.txt')):
            r = (r[0], r[1], 'CLOSED', r[3].replace('; NOT yet passed on a real Windows', '') + '; ' + REAL_SEEN[r[0]])
        out.append(r)
    out = [(r[0], r[1], r[2], r[3] + '; ' + HIS_STEPS[r[0]]) if r[0] in HIS_STEPS and exists(MAC_HIS) else r for r in out]
    return out


# The rows only a Mac that is not GitHub's can show, and where the plain step list for the owner's hand try puts each.
# The state does not change: nothing was run; no Mac run was made for this list.
MAC_HIS = 'tests/his-try-20261121/MAC-HIS-STEPS.md'
_HS = 'steps written for his try (not run): ' + MAC_HIS + ' '
HIS_STEPS = {
    'm1': _HS + 'steps 1, 7, 9, 9b (a 1.5 GB file): tmutil localsnapshot, sudo sk mark, then an in-place edit put back with the SHA-256 compared; check tests/his-try-20261121/check-mac-his-steps.py (control)',
    'm4': _HS + "steps 2 to 4: download, the Not Opened refusal, Open Anyway; the file says what GitHub's Mac showed and what no Mac has shown",
    'm5': _HS + 'step 5c: install by the .pkg, read the last page, press Close, see the Full Disk Access pane open',
    'x1': _HS + 'steps 2 to 4: the way past, with a line to note whether Open Anyway shows; step 5b: the one-liner first on the welcome page',
    'x3': _HS + 'steps 6 and 11: the grant pressed by hand, then taken off and the wreck repeated',
    'x5': _HS + "step 10: the window opened from the cat's menu",
    'x13': _HS + 'steps 1 and 6: SIP status and the launcher drawn on the Full Disk Access page; the guard itself has no hand step',
    '8': _HS + 'steps 7 to 9: the restore half through an in-place edit',
}


# Mac rows on a real Mac (GitHub's hosted macos-15, macOS 15.8.2 arm64, 21 Nov; tests/mac/REAL-RUN.md, evidence
# tests/mac/real-runs/run-4/). (passed?, the line)
MAC_REAL = {
    '6': (True, 'run 4 PASS: the store swapped for a folder the runner owns while the service held it: nothing written into it, '
                'the diary says "its store folder changed after it was checked", an undo did not read through it (run-4/safety.txt)'),
    '7': (True, 'run 4 PASS with a second real user (skother, uid 5011): root\'s go-back did not put skother\'s file into runner\'s '
                'folder and said whose it is; control: skother\'s file in skother\'s home came back, same SHA-256, still skother\'s'),
    '8': (False, 'run 4: the safety half PASS (root\'s /Users/Shared file hard-linked into runner\'s home was not written into, links 3); '
                 'the restore half NOT shown: no APFS snapshot can be taken on that Mac (row m1)'),
    '9': (True, 'run 4 PASS through the real socket and uid: the person\'s undo refused the owner-less old copy in plain words and named '
                '`sudo sk undo N`; that command put it back (fixed 9e4e349 after run 2 refused it); control: their own delete came back, same SHA-256'),
    '10': (True, 'run 4 PASS on real APFS disk images: owners off and person-mounted both said plainly with the command, nothing made on '
                 'either; control: a system-mounted disk with owners on and a root top folder not named. The follow-up after that command is row m3'),
    'n8m': (True, 'runs 2-4: each put-back measured afterwards with SHA-256 equal (sk undo of f6, row 7 control, row 9 control); '
                  'a put-back that wrote wrong bytes was not provoked on the real Mac'),
}

# row 8's restore half comes from row m1's real run (real-inplace.sh section 5), when there is one
for _run, _ok, _bad, _t in inplace_runs()[-1:]:
    _r8 = [l for l in _t.splitlines() if 'row 8 restore half' in l or l.startswith(('ok    row 8:', 'FAIL  row 8'))]
    if _r8 and all(l.startswith('ok    ') for l in _r8):
        MAC_REAL['8'] = (True, MAC_REAL['8'][1].split('; the restore half NOT shown')[0]
                         + '; the restore half PASS on real Mac %s with no snapshot, from row m1\'s copies (%s/inplace.txt: %s)'
                         % (_run, _run, ' / '.join(l[6:] for l in _r8)))
    elif _r8:
        MAC_REAL['8'] = (False, MAC_REAL['8'][1] + '; real Mac %s (real-inplace.sh): %s' % (_run, ' / '.join(_r8)))
if m1_code() and not MAC_REAL['8'][0] and not inplace_runs():
    MAC_REAL['8'] = (False, MAC_REAL['8'][1] + '; the copies (row m1) built for it: tests/mac/check-mac-inplace-copies.py '
                     'root_owned_file_hard_linked_in_comes_back_as_the_persons_own (with its control); its real-Mac step is '
                     'tests/mac/real/real-inplace.sh section 5, NOT yet run')

REAL2 = {'r1': 'real Windows 16 Nov: D: 5 files back, 20 of 20 C:+D: hashes equal (finding 33)',
         'r2': 'real Windows 16 Nov: the notebook kept every line and showed the second wreck (finding 35)',
         'r3': 'real Windows 16 Nov: second wreck listed, its Undo restored 6, 23 of 23 hashes equal (finding 35)',
         'r4': 'real Windows 16 Nov: plant standing before the agent, no system files offered (findings 31, 33); the go-back button itself not tapped',
         'r5': 'real Windows 16 Nov: one line "An agent deleted 4 things on play.min.io." (finding 32)'}


rows = upgrade(check())
if MD:
    print('| # | Defect | State | Basis |')
    print('|---|---|---|---|')
    for r in rows:
        print('| %s | %s | %s | %s |' % tuple(x.replace('|', '/') for x in r))
else:
    for r in rows:
        print('%-4s %-16s %s\n      %s' % (r[0], r[2], r[1], r[3]))
    print('open: %d of %d' % (sum(1 for r in rows if r[2].startswith('OPEN') or r[2] == 'ONLY-ON-REAL-OS'), len(rows)))
