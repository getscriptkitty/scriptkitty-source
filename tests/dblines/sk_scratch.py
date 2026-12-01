"""Where a check that makes a loop disk image or a fill file puts it (one answer for every such check).

The Pi's boot disk is a flash drive with a rated write life. Every write a loop disk takes lands on the disk that holds
its image file, so a gate that fills and punches a 64 MiB image a thousand times writes gigabytes to that disk (30 Nov:
973 GB in a day, the NVMe's whole attributed share was these images).  So:

  1. SK_SCRATCH_DIR, when set, is the answer: it is what ~/bin/sk-scratch chose on the Pi (a size-capped tmpfs, or the
     Passport HDD when RAM is short).  Used as given.
  2. Otherwise TMPDIR (or /tmp), but ONLY if that is a tmpfs.  An implicit folder on a real disk (a gate script that
     sets TMPDIR=~/.cache/..., which is how the NVMe got hit) is not used: the answer is /run/skscratch if that is a
     tmpfs, else /tmp if that is one, else the given folder with a NOTE (a machine with no tmpfs at all, e.g. a VM).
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


def scratch_base(env=None, kind=fstype, say=None):
    """-> the folder to make loop images / fill files in.  env, kind and say are injectable for the test."""
    env = os.environ if env is None else env
    say = say or (lambda m: print("sk_scratch: " + m, file=sys.stderr))
    given = env.get("SK_SCRATCH_DIR")
    if given:
        return given
    t = env.get("TMPDIR") or "/tmp"
    if kind(t) == "tmpfs":
        return t
    for alt in ("/run/skscratch", "/tmp"):
        if os.path.isdir(alt) and kind(alt) == "tmpfs":
            say("%s is not RAM (%s): loop images go to %s instead (set SK_SCRATCH_DIR=$(sk-scratch base) to choose)"
                % (t, kind(t), alt))
            return alt
    say("NOTE: no tmpfs here, using %s (%s)" % (t, kind(t)))
    return t


if __name__ == "__main__":
    print(scratch_base())
