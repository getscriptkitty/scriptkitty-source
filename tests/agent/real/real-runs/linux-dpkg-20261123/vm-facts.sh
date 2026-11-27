#!/bin/bash
# On the VM, as root (sbx run), ScriptKitty installed: facts for the package-manager-during-go-back question (
# round 11, lane 784-2).  Writes nothing of ScriptKitty's; builds a tiny local package sk-race-test (no network) whose
# postinst sleeps, so a dpkg run holds its locks for a known time.
set -u
date -u +%FT%TZ; head -n1 /etc/debian_version; dpkg --version | head -n1; apt-get --version | head -n1
echo "---- (a) what ScriptKitty leaves out of its watch (sk status), and the dpkg/apt folders"
sk status 2>&1 | grep -iE 'var/(cache|lib/apt|lib/dpkg)|left out|not kept' | head -20
ls -la /var/lib/dpkg/lock /var/lib/dpkg/lock-frontend /var/cache/apt/archives/lock /var/lib/apt/lists/lock 2>&1
echo "---- the tiny package"
rm -rf /root/skrt && mkdir -p /root/skrt/DEBIAN /root/skrt/usr/share/sk-race-test
printf 'Package: sk-race-test\nVersion: 1.0\nArchitecture: all\nMaintainer: lab <lab@localhost>\nDescription: lab package for a race test\n' > /root/skrt/DEBIAN/control
printf '#!/bin/sh\nsleep "${SKRT_SLEEP:-3}"\nexit 0\n' > /root/skrt/DEBIAN/postinst; chmod 755 /root/skrt/DEBIAN/postinst
head -c 200000 /dev/urandom > /root/skrt/usr/share/sk-race-test/blob
dpkg-deb --build /root/skrt /root/sk-race-test.deb 2>&1 | tail -1
echo "---- (b) the locks while a dpkg runs: who holds what (/proc/locks), and an fcntl F_GETLK from outside, timed"
SKRT_SLEEP=6 dpkg -i /root/sk-race-test.deb > /root/dpkg1.out 2>&1 &
sleep 2
for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock; do
  ino=$(stat -c %i "$f"); echo "$f inode $ino:"; grep ":$ino " /proc/locks | sed 's/^/  \/proc\/locks: /'
done
python3 -I - <<'PY'
import fcntl, os, struct, time
def held(path):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        r = fcntl.fcntl(fd, fcntl.F_GETLK, struct.pack("hhqqi", fcntl.F_WRLCK, 0, 0, 0, 0))
        typ, wh, st, ln, pid = struct.unpack("hhqqi", r)
        return None if typ == fcntl.F_UNLCK else pid
    finally:
        os.close(fd)
for p in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
    t = time.perf_counter(); n = 2000
    for i in range(n):
        h = held(p)
    dt = (time.perf_counter() - t) / n
    print("F_GETLK %s: held by pid %s; %.1f us a look (open, F_GETLK, close; %d looks)" % (p, h, dt * 1e6, n))
    try:
        print("  pid %s is: %s" % (h, open("/proc/%d/cmdline" % h, "rb").read().replace(b"\0", b" ").decode().strip()))
    except Exception as e:
        print("  pid: %s" % e)
PY
wait; echo "dpkg -i exit (in the background): $(tail -n1 /root/dpkg1.out)"
python3 -I - <<'PY'
import fcntl, os, struct, time
for p in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
    fd = os.open(p, os.O_RDONLY); r = fcntl.fcntl(fd, fcntl.F_GETLK, struct.pack("hhqqi", fcntl.F_WRLCK, 0, 0, 0, 0)); os.close(fd)
    print("after the dpkg ended, F_GETLK %s: %s" % (p, "free" if struct.unpack("hhqqi", r)[0] == fcntl.F_UNLCK else "HELD"))
PY
echo "---- (d) taking the lock ourselves: a process holds lock-frontend and lock (F_SETLK, as dpkg does) for 8 s"
python3 -I -c '
import fcntl, os, struct, time, sys
fds = []
for p in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"):
    fd = os.open(p, os.O_RDWR); fcntl.fcntl(fd, fcntl.F_SETLK, struct.pack("hhqqi", fcntl.F_WRLCK, 0, 0, 0, 0)); fds.append(fd)
print("holder: both locks taken", flush=True); time.sleep(8)' &
sleep 1
t0=$(date +%s.%N); SKRT_SLEEP=0 dpkg -i /root/sk-race-test.deb > /root/dpkg2.out 2>&1; rc=$?; t1=$(date +%s.%N)
echo "dpkg -i while the locks are held: exit $rc after $(python3 -c "print('%.2f s' % ($t1-$t0))"):"; sed 's/^/  /' /root/dpkg2.out
t0=$(date +%s.%N); apt-get -y remove sk-race-test > /root/apt2.out 2>&1; rc=$?; t1=$(date +%s.%N)
echo "apt-get remove (default DPkg::Lock::Timeout) while the locks are held: exit $rc after $(python3 -c "print('%.2f s' % ($t1-$t0))"):"; sed 's/^/  /' /root/apt2.out | tail -4
t0=$(date +%s.%N); apt-get -o DPkg::Lock::Timeout=10 -y remove sk-race-test > /root/apt3.out 2>&1; rc=$?; t1=$(date +%s.%N)
echo "apt-get -o DPkg::Lock::Timeout=10 remove while the locks are held (released at about 8 s): exit $rc after $(python3 -c "print('%.2f s' % ($t1-$t0))"):"; sed 's/^/  /' /root/apt3.out | grep -iE 'lock|Removing|wait' | head -4
wait
grep -h -E 'Unattended-Upgrade::|Lock' /etc/apt/apt.conf.d/* 2>/dev/null | grep -i lock | head; echo "(apt.conf lines naming a lock above; none means apt's default)"
grep -n -iE 'lock' /usr/bin/unattended-upgrade 2>/dev/null | head -12
dpkg -s sk-race-test 2>&1 | grep -E '^Status' ; echo "sk-race-test state after (d) above"
