"""Where a check that makes a loop disk image or a fill file puts it (one answer for every such check).

The Pi's boot disk is a flash drive with a rated write life. Every write a loop disk takes lands on the disk that holds
its image file, so a gate that fills and punches a 64 MiB image a thousand times writes gigabytes to that disk (30 Nov:
973 GB in a day, the NVMe's whole attributed share was these images).  So:

  1. SK_SCRATCH_DIR, when set and NOT on the boot disk, is the answer: it is what ~/bin/sk-scratch chose on the Pi (a
     size-capped tmpfs, or the Passport HDD when RAM is short).  One on the boot disk is refused with a line naming it
     (1 Dec: a gate ran `sudo env SK_SCRATCH_DIR=~/.cache/sk-er3sf2/h/tmp ...`, which this used as given, and one
     loop image wrote 516 GB to the NVMe in a day), and the choice below is made instead.
  2. Otherwise TMPDIR (or /tmp), but ONLY if that is a tmpfs.  An implicit folder on a real disk (a gate script that
     sets TMPDIR=~/.cache/..., which is how the NVMe got hit on 30 Nov) is not used: the answer is /run/skscratch if
     that is a tmpfs, else the Passport HDD folder /mnt/eternal/sk-scratch if it is there and off the boot disk, else
     /tmp if that is a tmpfs, else the given folder with a NOTE when it is NOT on the boot disk (or that cannot be told,
     e.g. a sandbox with no /sys).  A folder on the boot disk is never the answer: then it FAILs (SystemExit).
"On the boot disk" is the same whole-disk test as `~/bin/sk-scratch on-flash`: the path's whole disk (from
/sys/dev/block) is the one / is on.  tmpfs is RAM, never on it.
Run as a program it prints the folder.  The note goes to stderr so a shell caller can use $(...).
"""
import os, sys


def fstype(path):
    """The type of the filesystem path is on: the longest mount point in mountinfo that is a prefix of the real path."""
    p = os.path.realpath(path)
    best, kind = -1, None
    try:
        lines = open("/proc/self/mountinfo").read().splitlines()
    except OSError:
        return None
    for ln in lines:
        left, _, right = ln.partition(" - ")
        mp = left.split()[4].replace("\\040", " ")
        if (p == mp or p.startswith(mp.rstrip("/") + "/")) and len(mp) > best:
            best, kind = len(mp), right.split()[0]
    return kind


ETERNAL = "/mnt/eternal/sk-scratch"


def whole_disk_of(st_dev):
    """The whole-disk name ('nvme0n1', 'sda') under a device number, or None if it is not a block device."""
    p = "/sys/dev/block/%d:%d" % (os.major(st_dev), os.minor(st_dev))
    if not os.path.exists(p):
        return None
    rp = os.path.realpath(p)
    if os.path.exists(os.path.join(rp, "partition")):
        rp = os.path.dirname(rp)
    return os.path.basename(rp)


def on_flash(path, kind=fstype):
    """True if path lives on the same whole disk as / (the Pi's boot NVMe); False if elsewhere or a tmpfs; None if it
    cannot be told (no /sys, a non-block filesystem that is not tmpfs).  Same test as ~/bin/sk-scratch on-flash."""
    p = os.path.realpath(path)
    while not os.path.exists(p) and p != "/":
        p = os.path.dirname(p)
    if kind(p) == "tmpfs":
        return False
    try:
        d, b = whole_disk_of(os.stat(p).st_dev), whole_disk_of(os.stat("/").st_dev)
    except OSError:
        return None
    if d is None or b is None:
        return None
    return d == b


def scratch_base(env=None, kind=fstype, say=None, flash=None, isdir=os.path.isdir):
    """-> the folder to make loop images / fill files in.  Never one on the boot disk: SystemExit instead.
    env, kind, say, flash (path -> True/False/None) and isdir are injectable for the test."""
    env = os.environ if env is None else env
    say = say or (lambda m: print("sk_scratch: " + m, file=sys.stderr))
    flash = flash or (lambda p: on_flash(p, kind))
    given = env.get("SK_SCRATCH_DIR")
    if given:
        if flash(given) is not True:
            return given
        say("SK_SCRATCH_DIR=%s is on the boot disk's flash: not used (use eval $(sk-scratch env --mb N))" % given)
    t = env.get("TMPDIR") or "/tmp"
    if kind(t) == "tmpfs":
        return t
    for alt in ("/run/skscratch", ETERNAL, "/tmp"):
        if not isdir(alt):
            continue
        if (kind(alt) == "tmpfs") if alt != ETERNAL else (flash(alt) is False):
            say("%s is not RAM (%s): loop images go to %s instead (set SK_SCRATCH_DIR=$(sk-scratch base) to choose)"
                % (t, kind(t), alt))
            return alt
    if flash(t) is True:
        say("FAIL: no scratch place off the boot disk's flash (%s is on it; no tmpfs, no %s)" % (t, ETERNAL))
        raise SystemExit(1)
    say("NOTE: no tmpfs here, using %s (%s)" % (t, kind(t)))
    return t


def vet(given):
    """A folder a check was handed (argv, its own env var): kept unless it is on the boot disk; then scratch_base()."""
    if given:
        return scratch_base(dict(os.environ, SK_SCRATCH_DIR=given))
    return scratch_base()


if __name__ == "__main__":
    print(scratch_base())
