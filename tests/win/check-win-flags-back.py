#!/usr/bin/env python3
"""A go-back gives a file back how it looked, not only its bytes (site/limits.html line 86, Windows: "Read-only and
hidden flags, deny rules and a protected folder's permissions do not come back, and a file whose permissions were only
reset can come back unreadable to its owner").

Cli._restore now reads the look of the version it puts back (Platform.look / InProfile.look: on Windows the read-only,
hidden, system, archive and not-indexed flags and the access rules as SDDL; on the Pi the mode bits stand in for both)
and sets it on the file once it is in place (put_look), then reads it again: what did not take is named and the go-back
ends with an error. A read-only file in the way, which Windows will not rename over, loses its flag for the rename only.
A copy kept in our store keeps the file's own rules, set on itself (protect_dacl), not the store's.
REAL: skd/win.py (Cli._restore, InRoots, InProfile.look/put_look/replace, _PosixAt.look/put_look, dacl_protected,
protect_dacl, own_aces, look_words). STAND-IN: Windows (check-win.py's Fake platform, mode bits for flags and rules; a
backend whose rename over a file with no write bit is refused with access denied, as Windows refuses one over a
READONLY file). NOT measured here: the ctypes calls (_NtAt.look_h/put_look_h, Platform._look_handle); the Windows VM
measures those.
CONTROL: with put_look turned off, the in-place row comes back 0644, not 0440 (the check can fail)."""
import importlib.util
import json
import os
import stat
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, mk, wr, rd, ev, need = cw.win, cw.mk, cw.wr, cw.rd, cw.ev, cw.need


def lines(plat):
    return [json.loads(x) for x in open(os.path.join(plat.state_dir(), 'diary.jsonl'))]


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def ins(cli):
    cp = getattr(cli, 'plat', None)
    return [cp] if isinstance(cp, win.InProfile) else list(getattr(cp, '_ins', None) or [])


class WinRenameAt(win._PosixAt):
    """Windows' refusal to rename over a read-only file: a target with no write bit refuses with access denied."""
    def __init__(self):
        super().__init__()
        self.off = []

    def rename(self, sfd, sname, dfd, dname):
        try:
            st = os.stat(dname, dir_fd=dfd, follow_symlinks=False)
            if not st.st_mode & 0o222:
                raise OSError(13, 'access was denied')
        except FileNotFoundError:
            pass
        return super().rename(sfd, sname, dfd, dname)

    def readonly_off(self, fd, name):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if st.st_mode & 0o222:
            return False
        os.chmod(name, stat.S_IMODE(st.st_mode) | 0o200, dir_fd=fd, follow_symlinks=False)
        self.off.append(name)
        return True

    def readonly_on(self, fd, name):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        os.chmod(name, stat.S_IMODE(st.st_mode) & ~0o222, dir_fd=fd, follow_symlinks=False)


def edited(case, was, now_mode=0o644):
    """n.txt, mode `was` when the shadow copy was taken, then made writable, edited in place and set to now_mode."""
    plat, k, cli, root, out, vol = mk(case)
    a = os.path.join(root, 'n.txt')
    wr(a, b'v0-ORIGINAL')
    os.chmod(a, was)
    k.scan()
    k.tick()
    plat.clock += 120
    os.chmod(a, 0o644)
    with open(a, 'r+b') as f:
        f.write(b'v1-CHANGED!')
    os.chmod(a, now_mode)
    ev(plat, k, (win.MODIFIED, a))
    n = [x for x in lines(plat) if x['op'] == 'change' and x['path'] == a][-1]
    need(n['kept']['how'] == 'shadow', 'the change is not on a shadow copy: %s' % n)
    plat.clock += 5
    return plat, k, cli, root, out, a, n['n']


def c_inplace_deny():
    plat, k, cli, root, out, a, n = edited('flags-inplace', 0o440)
    rc = cli.undo(n)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'v0-ORIGINAL', 'bytes not back: %r' % rd(a))
    need(mode(a) == 0o440, 'mode %o, not the 440 it had (its rules did not come back)' % mode(a))


def c_inplace_readonly():
    plat, k, cli, root, out, a, n = edited('flags-readonly', 0o444)
    rc = cli.undo(n)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(mode(a) == 0o444, 'mode %o, not read-only as it was' % mode(a))


def c_deleted_link():
    plat, k, cli, root, out, vol = mk('flags-deleted')
    a = os.path.join(root, 'd.txt')
    wr(a, b'D-ORIGINAL')
    os.chmod(a, 0o400)
    k.scan()
    k.tick()
    plat.clock += 120
    os.remove(a)
    ev(plat, k, (win.REMOVED, a))
    n = [x for x in lines(plat) if x['op'] == 'delete' and x['path'] == a][-1]['n']
    plat.clock += 5
    rc = cli.undo(n)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'D-ORIGINAL' and mode(a) == 0o400, 'bytes %r mode %o' % (rd(a), mode(a)))


def c_readonly_in_way():
    plat, k, cli, root, out, a, n = edited('flags-in-way', 0o644, now_mode=0o444)
    ats = []
    for ip in ins(cli):
        ip._at = WinRenameAt()
        ats.append(ip._at)
    need(ats, 'no InProfile to give the Windows rename to')
    rc = cli.undo(n)
    need(rc == 0, 'exit %s: %s' % (rc, out))
    need(rd(a) == b'v0-ORIGINAL', 'a read-only file in the way was not replaced: %r %s' % (rd(a), out))
    need(mode(a) == 0o644, 'mode %o, not the 644 its old version had' % mode(a))
    need(any(at.off for at in ats), 'the read-only flag was never taken off (the refusal was not reached)')


def c_look_not_set_named():
    plat, k, cli, root, out, a, n = edited('flags-not-set', 0o440)
    for ip in ins(cli):
        def bad(path, look, protect=False, ip=ip):
            return False, 'who may open it could not be set back (Windows error 5)'
        ip.put_look = bad
    rc = cli.undo(n)
    need(rc != 0, 'a put-back whose rules did not take ended with success: %s' % out)
    need(rd(a) == b'v0-ORIGINAL', 'bytes not back: %r' % rd(a))
    need(any('n.txt' in str(x) and 'not how it looked' in str(x) for x in out), 'not named: %s' % out)


def c_words():
    need(win.dacl_protected('O:BAD:PAI(A;;FA;;;SY)') and not win.dacl_protected('D:AI(A;ID;FA;;;SY)'), 'P flag')
    need(win.protect_dacl('D:AI(A;OICIID;FA;;;SY)(A;ID;0x1200a9;;;S-1-5-21-9)')
         == 'D:PAI(A;OICI;FA;;;SY)(A;;0x1200a9;;;S-1-5-21-9)', 'protect_dacl: %s' % win.protect_dacl('D:AI(A;ID;FA;;;SY)'))
    need(win.own_aces('D:AI(D;;FW;;;S-1-5-21-9)(A;ID;FA;;;SY)') == ['D;;FW;;;S-1-5-21-9'], 'own_aces')
    w = win.look_words({'attrs': 3, 'dacl': 'D:AI(D;;FW;;;S-1-5-21-9)(A;ID;FA;;;SY)'},
                       {'attrs': 0, 'dacl': 'D:AI(A;ID;FA;;;SY)'})
    need('read-only flag is off' in w and 'hidden flag is off' in w and 'access rules are not' in w, 'words: %s' % w)
    need(win.look_words({'attrs': 1, 'dacl': 'D:AI(A;ID;FA;;;SY)'}, {'attrs': 1, 'dacl': 'D:AI(A;ID;FA;;;BA)'}) == '',
         "rules taken from the folder are the folder's business")


def c_control():
    plat, k, cli, root, out, a, n = edited('flags-control', 0o440)
    for ip in ins(cli):
        ip.put_look = lambda path, look, protect=False: (True, '')
    cli.undo(n)
    need(mode(a) != 0o440, 'control: with put_look off the mode still came back, so this check proves nothing')


CHECKS = [('in-place edit put back from a shadow copy keeps its old rules (mode 440)', c_inplace_deny),
          ('in-place edit put back from a shadow copy is read-only again', c_inplace_readonly),
          ('deleted file put back from its kept link keeps mode 400', c_deleted_link),
          ('a read-only file in the way is replaced (flag off for the rename only)', c_readonly_in_way),
          ('rules that do not take are named, error end, bytes still back', c_look_not_set_named),
          ('SDDL words: protected, explicit ACEs, what differs', c_words),
          ('CONTROL: with put_look off the old rules do not come back', c_control)]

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
