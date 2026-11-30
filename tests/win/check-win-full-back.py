#!/usr/bin/env python3
"""A go-back on a full disk leaves none of its own `.sk-back-<name>-<mark>` files behind (site/limits.html, Windows).

Cli._restore writes the old version to `.sk-back-<name>-<mark>` beside the file and renames it over the file. When the
disk is full that write stops part way: the copy fails with what it wrote so far left there. It is now removed, and
the go-back still names the file as not put back and ends with an error. A file of that name already there (left by an
earlier go-back to the same bookmark) is removed first, never put back: plat.link counts a name already there as done.
Fakes only (check-win.py's Fake platform); the full disk is a copy that writes half and fails."""
import errno
import glob
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, ev, need = cw.win, cw.mk, cw.wr, cw.rd, cw.ev, cw.need
FULL = 'There is not enough space on the disk'


def lines(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def left(root):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(root, '.sk-back-*')))


def full_disk(plat, cli):
    """Writes of a go-back's temporary file run out of room half way; nothing else does.

    Under a watched root the go-back writes through InProfile._copy (cli.plat is InRoots), not the Fake's copy/link,
    so the half-write goes there too; the Fake is patched as well for paths outside every root. Returns a list that
    gets one entry per half-write, so a row can show the full disk was really reached."""
    hits = []
    copy0, link0 = plat.copy, plat.link

    def copy(src, dst):
        if not os.path.basename(dst).startswith('.sk-back-'):
            return copy0(src, dst)
        hits.append(dst)
        with open(src, 'rb') as a:
            data = a.read()
        with open(dst, 'wb') as b:
            b.write(data[:max(1, len(data) // 2)])
        return False, FULL

    def link(existing, new):
        if not os.path.basename(new).startswith('.sk-back-'):
            return link0(existing, new)
        return False, FULL
    plat.copy, plat.link = copy, link

    cp = getattr(cli, 'plat', None)
    ins = [cp] if isinstance(cp, win.InProfile) else list(getattr(cp, '_ins', None) or [])
    for ip in ins:
        def _copy(src, dst, create, c0=ip._copy):
            if not os.path.basename(dst).startswith('.sk-back-'):
                return c0(src, dst, create)
            hits.append(dst)
            c0(src, dst, create)
            os.truncate(dst, max(1, os.path.getsize(dst) // 2))
            raise OSError(errno.ENOSPC, FULL)
        ip._copy = _copy
    return hits


def reached(hits, what):
    need(hits, '%s: the full disk was never reached (no .sk-back- write went through the patched copy)' % what)


def inplace(case):
    """b.txt edited in place after a shadow copy: the world and the change line's n."""
    plat, k, cli, root, out, vol = mk(case)
    b = os.path.join(root, 'b.txt')
    wr(b, b'B-ORIGINAL')
    k.scan()
    k.tick()
    plat.clock += 120
    with open(b, 'r+b') as f:
        f.write(b'B-CHANGED!')
    ev(plat, k, (win.MODIFIED, b))
    n = [x for x in lines(plat) if x['op'] == 'change' and x['path'] == b][-1]['n']
    plat.clock += 5
    return plat, k, cli, root, out, b, n


def deleted(case):
    """a.txt deleted after it was seen: the world and the delete line's n."""
    plat, k, cli, root, out, vol = mk(case)
    a = os.path.join(root, 'a.txt')
    wr(a, b'A-ORIGINAL')
    k.scan()
    k.tick()
    plat.clock += 120
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    n = [x for x in lines(plat) if x['op'] == 'delete' and x['path'] == a][-1]['n']
    plat.clock += 5
    return plat, k, cli, root, out, a, n


def run(cli, n):
    try:
        return cli.undo(n), None
    except Exception as ex:             # a raise is an error end too; what matters is what is left on disk
        return None, ex


def c_full_inplace():
    plat, k, cli, root, out, b, n = inplace('full-inplace')
    hits = full_disk(plat, cli)
    rc, ex = run(cli, n)
    reached(hits, 'full-inplace')
    need(rc != 0, 'the go-back on a full disk ended with success: %s' % out)
    need(rd(b) == b'B-CHANGED!', 'b.txt was changed by a go-back that could not write: %r' % rd(b))
    need(not left(root), 'temporary files left beside it: %s' % left(root))
    need(any('b.txt' in str(x) for x in out), 'b.txt is not named as not put back: %s' % out)


def c_full_deleted():
    plat, k, cli, root, out, a, n = deleted('full-deleted')
    hits = full_disk(plat, cli)
    rc, ex = run(cli, n)
    reached(hits, 'full-deleted')
    need(rc != 0, 'the go-back on a full disk ended with success: %s' % out)
    need(not left(root), 'temporary files left beside it: %s' % left(root))
    need(any('a.txt' in str(x) for x in out), 'a.txt is not named as not put back: %s' % out)


def c_diary_full():
    """The diary write before the rename fails (full disk): the temporary file is removed and the file is as it was."""
    plat, k, cli, root, out, b, n = inplace('full-diary')
    log0 = k._log

    def log(op, *a, **kw):
        if op == 'back':
            raise OSError(errno.ENOSPC, FULL)
        return log0(op, *a, **kw)
    k._log = log
    rc, ex = run(cli, n)
    need(rc != 0, 'the go-back ended with success with no diary line: %s' % out)
    need(rd(b) == b'B-CHANGED!', 'b.txt was put back with no back line in the diary: %r' % rd(b))
    need(not left(root), 'temporary files left beside it: %s' % left(root))


def c_stale_never_put_back():
    """Files of the temporary name already there (any mark), same size as the version wanted: none is put back."""
    for mkw, name, want in ((inplace, 'b.txt', b'B-ORIGINAL'), (deleted, 'a.txt', b'A-ORIGINAL')):
        plat, k, cli, root, out, p, n = mkw('stale-' + name)
        for m in range(0, 400):
            wr(os.path.join(root, '.sk-back-%s-%d' % (name, m)), b'STALE-JUNK')
        rc, ex = run(cli, n)
        need(ex is None and rc == 0, '%s: go-back exit %s %s: %s' % (name, rc, ex, out))
        need(rd(p) == want, '%s: a stale temporary file was put back: %r' % (name, rd(p)))
        need(len(left(root)) == 399, '%s: %d temporary files left, not 399' % (name, len(left(root))))


def c_control():
    """CONTROL: with the removal off, the full-disk go-back does leave its half-written file (the check can fail)."""
    plat, k, cli, root, out, b, n = inplace('full-control')
    hits = full_disk(plat, cli)
    cli._drop_tmp = lambda tmp, problems: True
    run(cli, n)
    reached(hits, 'control')
    need(left(root), 'control: with the removal off nothing was left, so this check proves nothing')


def raising_replace(cli):
    """The rename of a go-back's temporary file over the file raises (an error that is not an OSError), not False."""
    r0 = cli.plat.replace

    def replace(src, dst):
        if os.path.basename(src).startswith('.sk-back-'):
            raise RuntimeError('the rename failed with an error that is not an OSError')
        return r0(src, dst)
    cli.plat.replace = replace


def c_replace_raises():
    """plat.replace raises at the rename: no .sk-back- file left, the file as it was, an error end."""
    for mkw, name, before in ((inplace, 'b.txt', b'B-CHANGED!'), (deleted, 'a.txt', None)):
        plat, k, cli, root, out, p, n = mkw('replace-raises-' + name)
        raising_replace(cli)
        rc, ex = run(cli, n)
        need(ex is not None or rc != 0, '%s: the go-back ended with success though the rename raised: %s' % (name, out))
        need(not left(root), '%s: temporary files left beside it: %s' % (name, left(root)))
        if before is None:
            need(not os.path.exists(p), '%s: it is there though the rename raised' % name)
        else:
            need(rd(p) == before, '%s: changed though the rename raised: %r' % (name, rd(p)))


def c_replace_raises_control():
    """CONTROL: with the removal off, a rename that raises does leave the temporary file (the row above can fail)."""
    plat, k, cli, root, out, b, n = inplace('replace-raises-control')
    raising_replace(cli)
    cli._drop_tmp = lambda tmp, problems: True
    run(cli, n)
    need(left(root), 'control: with the removal off nothing was left, so the row above proves nothing')


CHECKS = [('full disk, file edited in place: no .sk-back- file left, named, error end', c_full_inplace),
          ('full disk, deleted file: no .sk-back- file left, named, error end', c_full_deleted),
          ('diary write fails before the rename: no .sk-back- file left, file as it was', c_diary_full),
          ('a .sk-back- file already there is never what is put back', c_stale_never_put_back),
          ('CONTROL: with the removal off the half-written file is left', c_control),
          ('the rename over the file raises: no .sk-back- file left, file as it was, error end', c_replace_raises),
          ('CONTROL: with the removal off a rename that raises leaves the temporary file', c_replace_raises_control)]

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
