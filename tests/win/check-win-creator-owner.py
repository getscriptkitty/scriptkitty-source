#!/usr/bin/env python3
"""Row d of site/limits.html line 86 (gate on VM 121, Nov 30): a file a person made in a folder whose CREATOR OWNER rule is
its only access, edited in place and gone back as the service, came back unreadable and unwritable to that person, and
the go-back said nothing. Two causes, both fixed in Cli._restore:
 1. the file was given back to its owner AFTER its rules were set (put_look), and Windows binds a folder's CREATOR
    OWNER rule to whoever owns the file when its rules are set: the administrators, who wrote it. Now the owner comes
    first. (The gate measured this order on VM 121: d passes, a1-e1 kept.)
 2. look_words leaves out rules taken from the folder (ID), so an access lost there was never named. Now the access the
    version put back gave its owner is checked against the file as it is now (lost_access, sddl_rights): what is gone
    is named and the go-back ends with an error.
REAL: skd/win.py (Views.undo, Cli._restore, InRoots/InProfile, sddl_rights, lost_access, look_words).
STAND-IN: Windows' rules (an SDDL per file, by inode): a file the person wrote takes the folder's CREATOR OWNER rule as
hers; a file the service wrote (the put-back's own copy) as the administrators' (S-1-5-32-544); setting rules that take
their folder's (no P) binds that rule again to the file's owner at that moment, as SetSecurityInfo does. The ctypes calls
(look_h, put_look_h, set_owner) are NOT run here: the Windows VM row is the gate's (VM 121).
CONTROL: with set_owner turned off the put-back file stays the administrators', the person cannot open it, row 1's own
test fails on it, and the go-back names it (cause 2 is what catches it)."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, need = cw.win, cw.need
SID_A, BA = cw.SID_A, 'S-1-5-32-544'
ok_n, fail_n = [0], [0]


def check(name, fn):
    try:
        fn()
        print('ok   ' + name)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL %s: %s: %s' % (name, type(e).__name__, e))
        fail_n[0] += 1


class Rules:
    """Windows' access rules on the fake, per file (inode). The folder D:\\proj gives access only through CREATOR OWNER."""

    def __init__(self, plat, shadows, bind_to=None, shadow_who=None):
        self.plat, self.shadows, self.sd, self.owner, self.person, self.given = plat, shadows, {}, {}, set(), []
        self.bind_to = bind_to          # None: CREATOR OWNER binds to the owner; else always to this SID (row 2)
        self.shadow_who = shadow_who    # None: the shadow's version is hers by her SID; else by this group (row rg)

    def inherit(self, owner):
        return '(A;ID;FA;;;%s)(A;ID;FA;;;SY)' % (self.bind_to or owner)

    def owner_of_ino(self, ino):
        return self.owner.get(ino) or (SID_A if ino in self.person else BA)

    def look(self, path):
        if path.startswith(self.shadows):            # the version in the shadow copy: hers, as she made it
            return {'attrs': 0, 'dacl': 'D:AI(A;ID;FA;;;%s)(A;ID;FA;;;SY)' % (self.shadow_who or SID_A)}
        try:
            ino = os.stat(path).st_ino
        except OSError:
            return None
        return {'attrs': 0, 'dacl': self.sd.get(ino) or 'D:AI' + self.inherit(self.owner_of_ino(ino))}

    def put_look(self, path, look, protect=False):
        ino = os.stat(path).st_ino
        d = look.get('dacl')
        if protect:
            d = win.protect_dacl(d)
        if d and win.dacl_protected(d):
            self.sd[ino] = d
        elif d:
            self.sd[ino] = 'D:AI' + ''.join('(%s)' % a for a in win.own_aces(d)) + self.inherit(self.owner_of_ino(ino))
        return True, ''

    def set_owner(self, path, sid):
        self.owner[os.stat(path).st_ino] = sid
        self.given.append(sid)
        return True, ''


def world(case, bind_to=None, owner_off=False, shadow_who=None, groups=()):
    """Her file D:\\proj\\db.txt, made by her, edited in place (a change line kept from a shadow copy)."""
    plat, k, v, pa, pb, dd, folder = cw.person_world(case)
    f = os.path.join(dd, 'proj', 'db.txt')
    cw.wr(f, b'D-ORIGINAL-' * 20)
    r = Rules(plat, os.path.join(os.path.dirname(os.path.dirname(dd)), 'shadows'), bind_to, shadow_who)    # person_world's layout
    r.person.add(os.stat(f).st_ino)
    plat.look = r.look
    plat.put_look = r.put_look
    plat.set_owner = (lambda path, sid: (True, '')) if owner_off else r.set_owner
    plat.groups_of = lambda sid: tuple(groups) if sid == SID_A else ()
    k.scan()
    k.tick()
    plat.clock += 120
    with open(f, 'r+b') as h:
        h.write(b'WRECKED')
    cw.ev(plat, k, (win.MODIFIED, f))
    v.pump(force=True)
    n = [x for x in cw.diary(plat) if x['op'] == 'change' and x['path'] == f][-1]
    need(n['kept']['how'] == 'shadow' and n.get('owner') == SID_A, 'not a shadow-kept change line of hers: %s' % n)
    plat.clock += 5
    return plat, k, v, pa, f, n['n'], r


def undo(v, pa, n, r, plat):
    """The window's undo, with every InProfile under the roots given the fake's rules too."""
    orig = win.InRoots.__init__

    def init(self, p, roots, at=None):
        orig(self, p, roots, at)
        for ip in self._ins:
            ip.look, ip.put_look = r.look, r.put_look
    win.InRoots.__init__ = init
    try:
        return v.undo(pa, n)
    finally:
        win.InRoots.__init__ = orig


def says(res, f):
    return ' | '.join(str(x.get('why')) for x in res.get('not_restored') or [] if os.path.basename(f) in str(x)) or \
        ' | '.join(str(x) for x in (res.get('problems') or []))


def her_rights(r, f):
    return win.sddl_rights(r.look(f)['dacl'], (SID_A,) + win.PERSON_GROUPS) if hasattr(win, 'sddl_rights') else \
        frozenset(x for x in ('read', 'write') if ';;;%s)' % SID_A in r.look(f)['dacl'])


def c_owner_first():
    plat, k, v, pa, f, n, r = world('co-owner-first')
    res = undo(v, pa, n, r, plat)
    need(cw.rd(f) == b'D-ORIGINAL-' * 20, 'bytes not back: %r' % cw.rd(f)[:30])
    need(r.owner.get(os.stat(f).st_ino) == SID_A, 'not given back to her: %s' % r.owner)
    need(her_rights(r, f) == {'read', 'write'}, 'she cannot open or change it: rules %s' % r.look(f)['dacl'])
    need(res.get('ok') and not res.get('not_restored'), 'a clean put-back was not clean: %s' % res)


class no_regain:
    """The go-back as before the row rg follow-up: a lost access is only named, never given back (win.regain_dacl off)."""

    def __enter__(self):
        self.was = getattr(win, 'regain_dacl', None)
        win.regain_dacl = lambda *a, **kw: None

    def __exit__(self, *a):
        if self.was is None:
            del win.regain_dacl
        else:
            win.regain_dacl = self.was


def c_lost_given():
    """The put-back's rules give her nothing: the access the version put back gave her comes back on the file itself."""
    plat, k, v, pa, f, n, r = world('co-lost-given', bind_to=BA)
    res = undo(v, pa, n, r, plat)
    need(cw.rd(f) == b'D-ORIGINAL-' * 20, 'bytes not back: %r' % cw.rd(f)[:30])
    need(her_rights(r, f) == {'read', 'write'}, 'she cannot open or change it: rules %s' % r.look(f)['dacl'])
    need(res.get('ok') and not res.get('not_restored'), 'access given back, yet not clean: %s' % res)


def c_lost_named():
    plat, k, v, pa, f, n, r = world('co-lost-named', bind_to=BA)
    with no_regain():
        res = undo(v, pa, n, r, plat)
    need(cw.rd(f) == b'D-ORIGINAL-' * 20, 'bytes not back: %r' % cw.rd(f)[:30])
    w = says(res, f)
    need(not res.get('ok') and 'can no longer open or change' in w, 'her lost access was not named: %s' % res)


def c_words():
    S = win.sddl_rights
    need(S('D:AI(A;ID;FA;;;%s)' % SID_A, (SID_A,)) == {'read', 'write'}, 'FA')
    need(S('D:AI(A;OICIIO;FA;;;CO)(A;ID;FA;;;BA)', (SID_A,) + win.PERSON_GROUPS) == set(), 'IO or BA counted for her')
    need(S('D:P(D;;FW;;;%s)(A;;FA;;;%s)' % (SID_A, SID_A), (SID_A,)) == {'read'}, 'deny first')
    need(S('D:(A;;0x1200a9;;;BU)', (SID_A,) + win.PERSON_GROUPS) == {'read'}, 'hex mask through Users')
    need(win.lost_access({'dacl': 'D:AI(A;ID;FA;;;%s)' % SID_A}, {'dacl': 'D:AI(A;ID;FA;;;BA)'}, SID_A), 'not named')
    need(win.lost_access({'dacl': 'D:AI(A;ID;FA;;;%s)' % SID_A}, {'dacl': 'D:P(A;;FA;;;%s)' % SID_A}, SID_A) == '', 'same')
    need(win.lost_access({'dacl': 'D:AI(A;ID;FA;;;BA)'}, {'dacl': 'D:AI(A;ID;FA;;;SY)'}, SID_A) == '', 'none to lose')


SID_G = 'S-1-5-21-1111111111-2222222222-3333333333-1010'      # a local group she is in, like skgrp on VM 121


def c_group_given():
    """Row rg follow-up: her only access to the version put back was through her local group's folder rule, removed
    since (VM 121: skgrp's rule). The go-back gives that rule back on the file itself: she can open and change it, clean
    (on 845fa9a: named, rc 1, she stays shut out)."""
    plat, k, v, pa, f, n, r = world('co-group-given', bind_to=BA, shadow_who=SID_G, groups=(SID_G,))
    res = undo(v, pa, n, r, plat)
    need(cw.rd(f) == b'D-ORIGINAL-' * 20, 'bytes not back: %r' % cw.rd(f)[:30])
    d = r.look(f)['dacl']
    need(win.sddl_rights(d, win.person_sids(SID_A, (SID_G,))) == {'read', 'write'}, 'her group got nothing back: %s' % d)
    need('(A;;FA;;;%s)' % SID_G in d, 'not set on the file itself: %s' % d)
    need(res.get('ok') and not res.get('not_restored'), 'access given back, yet not clean: %s' % res)


def c_group_named():
    """Row rg with the giving back off: the go-back ends with an error that names it (on 6775c0d: rc 0, nothing named)."""
    plat, k, v, pa, f, n, r = world('co-group-named', bind_to=BA, shadow_who=SID_G, groups=(SID_G,))
    with no_regain():
        res = undo(v, pa, n, r, plat)
    need(cw.rd(f) == b'D-ORIGINAL-' * 20, 'bytes not back: %r' % cw.rd(f)[:30])
    w = says(res, f)
    need(not res.get('ok') and 'can no longer open or change' in w, 'her access through her group was not named: %s' % res)


def c_regain_words():
    R = win.regain_dacl
    old, now = {'dacl': 'D:AI(A;ID;FA;;;%s)(A;ID;FA;;;SY)' % SID_G}, {'dacl': 'D:AI(A;ID;FA;;;BA)(A;ID;FA;;;SY)'}
    need(R(old, now, SID_A, (SID_G,)) == 'D:AI(A;;FA;;;%s)' % SID_G, 'group rule not given on the file: %s' % (
        R(old, now, SID_A, (SID_G,)),))
    need(R(old, now, SID_A) is None, 'no groups known: given anyway')
    need(R(old, {'dacl': 'D:AI(A;ID;FA;;;%s)' % SID_G}, SID_A, (SID_G,)) is None, 'nothing lost: given anyway')
    need(R({'dacl': 'D:AI(A;OICIIO;FA;;;%s)' % SID_G}, now, SID_A, (SID_G,)) is None, 'an IO rule given')
    need(R({'dacl': 'D:AI(A;ID;FA;;;BA)'}, {'dacl': 'D:AI(A;ID;FA;;;SY)'}, SID_A, (BA,)) is None, 'Administrators given')
    p = R({'dacl': 'D:AI(A;ID;FA;;;%s)' % SID_A}, {'dacl': 'D:PAI(D;;FW;;;BG)(A;;FA;;;SY)'}, SID_A)
    need(p == 'D:P(D;;FW;;;BG)(A;;FA;;;SY)(A;;FA;;;%s)' % SID_A, 'protected file: own rules, deny first, kept: %s' % p)


def c_group_kept():
    """The same file, the put-back's rules still give her group access: a clean put-back, nothing named."""
    plat, k, v, pa, f, n, r = world('co-group-kept', bind_to=SID_G, shadow_who=SID_G, groups=(SID_G,))
    res = undo(v, pa, n, r, plat)
    need(res.get('ok') and not res.get('not_restored'), 'a clean put-back through her group was not clean: %s' % res)


def c_group_words():
    L = win.lost_access
    old, now = {'dacl': 'D:AI(A;ID;FA;;;%s)' % SID_G}, {'dacl': 'D:AI(A;ID;FA;;;BA)'}
    need(L(old, now, SID_A, (SID_G,)), 'group access lost, not named')
    need(L(old, now, SID_A) == '', 'no groups known: named anyway')
    need(L({'dacl': 'D:AI(A;ID;FA;;;PU)'}, now, SID_A, ('S-1-5-32-547',)), 'built-in group by its SDDL letters not seen')
    need(L({'dacl': 'D:AI(A;ID;FA;;;BA)'}, {'dacl': 'D:AI(A;ID;FA;;;SY)'}, SID_A, ('S-1-5-32-544',)) == '',
         'Administrators counted as her access')


def c_group_control():
    plat, k, v, pa, f, n, r = world('co-group-control', bind_to=BA, shadow_who=SID_G, groups=())
    res = undo(v, pa, n, r, plat)
    need(res.get('ok') and 'can no longer' not in says(res, f), 'CONTROL: with her groups unknown the loss was named anyway')


def c_control():
    plat, k, v, pa, f, n, r = world('co-control', owner_off=True)
    with no_regain():
        res = undo(v, pa, n, r, plat)
    need(her_rights(r, f) != {'read', 'write'}, 'CONTROL: with set_owner off she can still open it, the check proves nothing')
    need(not res.get('ok') and 'can no longer' in says(res, f), 'CONTROL: her lost access was not named: %s' % res)


check('d1 owner_first: her file in a CREATOR OWNER-only folder, edited in place, put back: hers, and she can open and change it', c_owner_first)
check('d2 lost_named: with the giving back off, an access she had through the folder\'s rules and has no more is named, error end, bytes back', c_lost_named)
check('d4 lost_given: that access is given back on the file itself: she can open and change it, clean, bytes back', c_lost_given)
check('d3 words: sddl_rights (order, deny first, IO, groups, hex) and lost_access', c_words)
check('CONTROL: set_owner off, giving back off: she is shut out, d1\'s test fails on it, and the go-back names it', c_control)
check('rg1 group_named: with the giving back off, her only access was through her local group and did not come back: named, error end', c_group_named)
check('rg4 group_given: her group\'s removed folder rule comes back on the file itself: she can open and change it, clean', c_group_given)
check('rg2 group_kept: the put-back still gives her group access: clean', c_group_kept)
check('rg3 words: lost_access with her groups (SID and built-in SDDL letters), never the Administrators', c_group_words)
check('rg5 words: regain_dacl (own rules first, group and own SID, never IO or the Administrators, protected kept)', c_regain_words)
check('CONTROL rg: with her groups unknown (as on 6775c0d) the same loss is not named, rg1\'s check fails', c_group_control)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
