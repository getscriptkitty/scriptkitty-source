#!/usr/bin/env python3
"""A stand-in for the Mac's `lsof` for the Pi checks (the Pi has none): answers `lsof -nP -iTCP:<port> -Fpun` from what
this Linux really holds open (/proc/net/tcp and each process's file descriptors), in lsof's field format:
    p<pid> / u<uid> / f<fd> / n127.0.0.1:<local port>-><remote address>:<remote port>
The uid is the process's real one, unless its environment carries FAKE_UID (how a check plays "another person" on a
machine with one user). SUBSTITUTED: the program, never the sockets: the connection it reports is a real one."""
import os
import re
import sys

port = None
for a in sys.argv[1:]:
    m = re.fullmatch(r"-iTCP:(\d+)", a)
    if m:
        port = int(m.group(1))
if port is None:
    sys.exit(1)


def addr(h):
    ip, p = h.split(":")
    return ".".join(str(int(ip[i:i + 2], 16)) for i in (6, 4, 2, 0)), int(p, 16)


socks = {}
for line in open("/proc/net/tcp").read().splitlines()[1:]:
    f = line.split()
    (la, lp), (ra, rp) = addr(f[1]), addr(f[2])
    if lp == port or rp == port:
        socks[f[9]] = (la, lp, ra, rp)
for pid in sorted((d for d in os.listdir("/proc") if d.isdigit()), key=int):
    try:
        fds = os.listdir("/proc/%s/fd" % pid)
    except OSError:
        continue
    names = []
    for fd in fds:
        try:
            t = os.readlink("/proc/%s/fd/%s" % (pid, fd))
        except OSError:
            continue
        m = re.fullmatch(r"socket:\[(\d+)\]", t)
        if m and m.group(1) in socks:
            la, lp, ra, rp = socks[m.group(1)]
            names.append((fd, "%s:%d->%s:%d" % (la, lp, ra, rp)))
    if not names:
        continue
    uid = None
    try:
        for e in open("/proc/%s/environ" % pid, "rb").read().split(b"\0"):
            if e.startswith(b"FAKE_UID="):
                uid = int(e[9:])
        if uid is None:
            uid = os.stat("/proc/%s" % pid).st_uid
    except OSError:
        continue
    print("p%s\nu%d" % (pid, uid))
    for fd, n in names:
        print("f%s\nn%s" % (fd, n))
