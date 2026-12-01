#!/usr/bin/env python3
"""Row rg follow-up 2 of site/limits.html line 86: the go-back counts the owner's groups to name, and give back, an
access that came only through a group's rule. Those groups came from NetUserGetLocalGroups, which gives local groups
only, so an owner whose access came through a domain group (a rule for CORP\\Engineers on the folder) was neither named
nor given back. Now Authz (AuthzInitializeContextFromSid) is asked first: it gives every group as Windows works it out
for an access check, a domain group and a group reached through another one included. NetUserGetLocalGroups answers
when Authz cannot tell (a domain account with no domain controller in reach, any error).
REAL: skd/win.py (token_group_sids, Platform.groups_of, Platform._groups_of, person_sids, lost_access, and regain_dacl
where present).
STAND-IN: _groups_authz and _groups_net, the ctypes calls, are replaced by what they would return; they are NOT run here.
A standalone Windows such as the gate's VM 121 cannot hold either row for real: a local group cannot hold another local
group, so a group reached through another one is always a local group holding a domain group, and a domain group needs
a domain controller.
CONTROL: with Authz unable to tell (the groups as before this change), the domain group's lost access is not named."""
import importlib.util
import os
import sys
import types

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('checkwin', os.path.join(HERE, 'check-win.py'))
cw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cw)
win, need = cw.win, cw.need
P = win.Platform
ok_n, fail_n = [0], [0]

SID_A = 'S-1-5-21-1111111111-2222222222-3333333333-1001'       # her local account
DOM_A = 'S-1-5-21-7777777777-8888888888-9999999999-1105'       # her domain account
DOM_G = 'S-1-5-21-7777777777-8888888888-9999999999-1201'       # a domain group she is in (CORP\Engineers)
LOC_G = 'S-1-5-21-1111111111-2222222222-3333333333-1010'       # a local group that holds DOM_G, not her
EN, DENY_ONLY, LOGON = 0x7, 0x10, 0xC0000007


def check(name, fn):
    try:
        fn()
        print('ok   ' + name)
        ok_n[0] += 1
    except Exception as e:
        print('FAIL %s: %s: %s' % (name, type(e).__name__, e))
        fail_n[0] += 1


class answers:
    """_groups_authz and _groups_net give what they are told to (a callable for an error)."""

    def __init__(self, authz, net):
        self.authz, self.net, self.calls = authz, net, []

    def _one(self, which, v, sid):
        self.calls.append(which)
        return v(sid) if callable(v) else v

    def __enter__(self):
        self.was = P.__dict__['_groups_authz'], P.__dict__['_groups_net']
        P._groups_authz = staticmethod(lambda sid: self._one('authz', self.authz, sid))
        P._groups_net = staticmethod(lambda sid: self._one('net', self.net, sid))
        return self

    def __exit__(self, *a):
        P._groups_authz, P._groups_net = self.was


def boom(sid):
    raise OSError(1355, 'the domain controller cannot be reached')


def person(groups_of):
    return types.SimpleNamespace(is_windows=True, SERVICE_SIDS=P.SERVICE_SIDS, _groups_of=groups_of)


def c_token_words():
    T = win.token_group_sids
    pairs = [('S-1-1-0', EN), (DOM_G, EN), ('S-1-5-5-0-91234', LOGON), ('S-1-5-32-544', DENY_ONLY), (DOM_G, EN),
             ('S-1-5-32-545', 0x0), ('not a sid', EN), (LOC_G, 'x'), (None, EN)]
    need(T(pairs) == ['S-1-1-0', DOM_G], 'kept: %s' % T(pairs))
    need(T(None) == [] and T([]) == [], 'nothing given')


def c_authz_first():
    with answers([DOM_G, LOC_G, 'S-1-1-0'], [LOC_G]) as a:
        got = P._groups_of(DOM_A)
    need(got == [DOM_G, LOC_G, 'S-1-1-0'], 'not Authz\'s groups: %s' % got)
    need(a.calls == ['authz'], 'asked: %s' % a.calls)


def c_net_after():
    for authz in (None, [], boom):
        with answers(authz, [LOC_G]) as a:
            got = P._groups_of(SID_A)
        need(got == [LOC_G], 'Authz %r: not the local groups: %s' % (authz, got))
        need(a.calls == ['authz', 'net'], 'Authz %r: asked %s' % (authz, a.calls))


def c_once():
    n, t = [0], [1000.0]

    def g(sid):
        n[0] += 1
        return [DOM_G]
    was = win.time
    win.time = types.SimpleNamespace(monotonic=lambda: t[0])
    try:
        p = person(g)
        need(P.groups_of(p, DOM_A) == (DOM_G,) and P.groups_of(p, DOM_A) == (DOM_G,) and n[0] == 1,
             'asked %d times in a row' % n[0])
        t[0] += 601
        need(P.groups_of(p, DOM_A) == (DOM_G,) and n[0] == 2, 'not asked again after ten minutes: %d' % n[0])
        need(P.groups_of(p, next(iter(P.SERVICE_SIDS))) == () and n[0] == 2, 'a service asked')
        need(P.groups_of(p, 'nobody') == () and n[0] == 2, 'a non-SID asked')
        q = person(boom)
        need(P.groups_of(q, DOM_A) == () and P.groups_of(q, DOM_A) == (), 'an error not read as no groups')
    finally:
        win.time = was


def rule(sid):
    return {'dacl': 'D:AI(A;ID;FA;;;%s)(A;ID;FA;;;SY)' % sid}


NOW = {'dacl': 'D:AI(A;ID;FA;;;BA)(A;ID;FA;;;SY)'}          # the folder's rule for her group removed since


def c_domain_group():
    with answers([DOM_G, 'S-1-1-0'], []):
        gs = P._groups_of(DOM_A)
    need(win.lost_access(rule(DOM_G), NOW, DOM_A, gs), 'her access through a domain group, lost, not named')
    R = getattr(win, 'regain_dacl', None)
    if R:
        d = R(rule(DOM_G), NOW, DOM_A, gs) or ''
        need('(A;;FA;;;%s)' % DOM_G in d, 'not given back on the file itself: %s' % d)


def c_through_group():
    with answers([DOM_G, LOC_G, 'S-1-1-0'], [LOC_G]):
        gs = P._groups_of(DOM_A)
    need(win.lost_access(rule(LOC_G), NOW, DOM_A, gs), 'her access through a local group that holds her domain group, '
         'lost, not named')
    need(win.lost_access(rule(LOC_G), rule(LOC_G), DOM_A, gs) == '', 'named while still there')


def c_never_admins():
    with answers([DOM_G, 'S-1-5-32-544'], []):
        gs = P._groups_of(DOM_A)
    need(win.lost_access(rule('BA'), {'dacl': 'D:AI(A;ID;FA;;;SY)'}, DOM_A, gs) == '',
         'Administrators counted as her access')


def c_control():
    with answers(None, [LOC_G]):
        gs = P._groups_of(DOM_A)
    need(win.lost_access(rule(DOM_G), NOW, DOM_A, gs) == '',
         'CONTROL: with the local groups alone the domain group\'s loss was named anyway, gs5 proves nothing')


check('gs1 words: token_group_sids keeps enabled groups, never deny-only, a logon SID, a disabled group or a non-SID', c_token_words)
check('gs2 authz_first: Authz\'s groups, domain ones included, and nothing else asked', c_authz_first)
check('gs3 net_after: Authz cannot tell, empty, or an error: the local groups, as before', c_net_after)
check('gs4 once: a person\'s groups asked once per ten minutes, an error read as none, never for a service', c_once)
check('gs5 domain_group: her only access was through a domain group\'s removed folder rule: named (and given back)', c_domain_group)
check('gs6 through_group: through a local group that holds her domain group: named; still there: not named', c_through_group)
check('gs7 never_admins: Authz gives the Administrators: never counted as her access', c_never_admins)
check('CONTROL: Authz cannot tell, local groups only: the domain group\'s loss is not named', c_control)
print('%d ok, %d FAIL' % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
