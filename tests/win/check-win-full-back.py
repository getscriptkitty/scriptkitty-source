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
        # since lane goback-tmp-stray (4 Dec): a go-back also removes every one of its own leftover names beside the
        # places it touches (no other go-back running): 399 of the 400 go, where they all stayed before; mark 0 is never
        # one ScriptKitty writes (bookmarks start at 1), so `.sk-back-<name>-0` is a person's look-alike and stays
        need(left(root) == ['.sk-back-%s-0' % name], '%s: temporary files left: %s' % (name, left(root)[:5]))
        need(any("removed 399 temporary files of ScriptKitty's own" in str(x) for x in out),
             '%s: the reply does not say the 399 were removed: %s' % (name, [x for x in out if 'temporary' in str(x)]))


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


def three(case):
    """a.txt, b.txt and c.txt edited in place after a shadow copy: the world and the go-back time before the edits."""
    plat, k, cli, root, out, vol = mk(case)
    ps = [os.path.join(root, n) for n in ('a.txt', 'b.txt', 'c.txt')]
    for p in ps:
        wr(p, b'OLD-' + os.path.basename(p).encode())
    k.scan()
    k.tick()
    plat.clock += 120
    t0 = plat.now()
    plat.clock += 5
    for p in ps:
        with open(p, 'r+b') as f:
            f.write(b'NEW!')
    ev(plat, k, *[(win.MODIFIED, p) for p in ps])
    plat.clock += 5
    return plat, k, cli, root, out, ps, t0


class Stop(BaseException):
    """A stop from outside the go-back (as Ctrl+C is): never taken for one file's problem."""


def raise_on(cli, name, what, err):
    """cli.plat.<what> ('replace' or 'overwrite') raises err for the go-back's temporary file of `name` only; for
    'overwrite', the rename of that file says False first (a file open in another program), so the write in place is
    tried."""
    r0, o0 = cli.plat.replace, cli.plat.overwrite

    def mine(src):
        return os.path.basename(src).startswith('.sk-back-%s-' % name)

    def replace(src, dst):
        if mine(src):
            if what == 'replace':
                raise err
            return False, 'The process cannot access the file because it is being used by another process'
        return r0(src, dst)

    def overwrite(src, dst):
        if mine(src) and what == 'overwrite':
            raise err
        return o0(src, dst)
    cli.plat.replace, cli.plat.overwrite = replace, overwrite


def c_one_raises_others_back():
    """One of three renames (or writes in place) raises: that file is named as not put back with the error, the other
    two come back, no .sk-back- file is left, and the go-back ends with an error, not a raise."""
    for what in ('replace', 'overwrite'):
        plat, k, cli, root, out, ps, t0 = three('one-raises-' + what)
        raise_on(cli, 'b.txt', what, RuntimeError('injected'))
        try:
            rc, ex = cli.back_to(t0), None
        except Exception as e:
            rc, ex = None, e
        need(ex is None, '%s: the go-back raised %r instead of naming the file: %s' % (what, ex, out))
        need(rc not in (0, None), '%s: the go-back ended with %r though b.txt was not put back: %s' % (what, rc, out))
        need(rd(ps[0]) == b'OLD-a.txt' and rd(ps[2]) == b'OLD-c.txt',
             '%s: the other two did not come back: a=%r c=%r' % (what, rd(ps[0]), rd(ps[2])))
        if what == 'replace':
            need(rd(ps[1]) == b'NEW!b.txt', '%s: b.txt changed though its rename raised: %r' % (what, rd(ps[1])))
        text = '\n'.join(map(str, out))
        need('b.txt' in text and 'unexpected error (RuntimeError: injected)' in text,
             '%s: b.txt is not named with the error: %s' % (what, text))
        need(not left(root), '%s: temporary files left beside them: %s' % (what, left(root)))


def c_one_raises_control():
    """CONTROL: a stop from outside (not an Exception) at b.txt still stops the go-back, so c.txt does not come back
    (the row above can fail: a raise that ends the go-back leaves c.txt as it is), and leaves no .sk-back- file."""
    plat, k, cli, root, out, ps, t0 = three('one-raises-control')
    raise_on(cli, 'b.txt', 'replace', Stop())
    try:
        cli.back_to(t0)
        stopped = False
    except Stop:
        stopped = True
    need(stopped, 'control: a stop from outside was swallowed: %s' % out)
    need(rd(ps[2]) == b'NEW!c.txt', 'control: c.txt came back though the go-back stopped at b.txt: %r' % rd(ps[2]))
    need(not left(root), 'control: temporary files left beside them: %s' % left(root))


CHECKS = [('full disk, file edited in place: no .sk-back- file left, named, error end', c_full_inplace),
          ('full disk, deleted file: no .sk-back- file left, named, error end', c_full_deleted),
          ('diary write fails before the rename: no .sk-back- file left, file as it was', c_diary_full),
          ('a .sk-back- file already there is never what is put back', c_stale_never_put_back),
          ('CONTROL: with the removal off the half-written file is left', c_control),
          ('the rename over the file raises: no .sk-back- file left, file as it was, error end', c_replace_raises),
          ('CONTROL: with the removal off a rename that raises leaves the temporary file', c_replace_raises_control),
          ('one of three renames or writes in place raises: named, the other two come back, error end', c_one_raises_others_back),
          ('CONTROL: a stop from outside at the second file still stops the go-back', c_one_raises_control)]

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
