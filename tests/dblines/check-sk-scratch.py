#!/usr/bin/env python3
"""Loop images and fill files never land on a real disk by accident (tests/dblines/sk_scratch.py).

Rows: a SK_SCRATCH_DIR off the boot disk is used as given, one on it (1 Dec: ~/.cache, 516 GB in a day) is refused
and the tmpfs / Passport choice made instead, and with nothing left it FAILs rather than use the flash; a TMPDIR that is a tmpfs is kept; a TMPDIR on a real disk (the 30 Nov case:
TMPDIR=~/.cache/..., 973 GB in a day on the Pi's NVMe) is replaced by a tmpfs folder with a note; no tmpfs at all keeps
the folder with a NOTE.  CONTROL: the old way (TMPDIR as given) fails the same real-disk row, so the row can fail.
Last row: the three checks that make loop disks all call sk_scratch.
Run: python3 tests/dblines/check-sk-scratch.py"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sk_scratch  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


def kinds(table):
    return lambda p: table.get(p, "ext4")


NOTES = []
say = NOTES.append
REAL = "/home/dev/.cache/sk-x/h/tmp"
FLASH = ("/home", "/var", "/root")                       # stand-in for "the boot disk": paths under these are on it


def flash(p):
    return True if p.startswith(FLASH) else False


def none_dirs(p):                                        # no /run/skscratch, no Passport folder, unless a row says so
    return False


def run(env, table, dirs=none_dirs, fl=flash):
    NOTES.clear()
    try:
        try:
            return sk_scratch.scratch_base(env, kinds(table), say, fl, dirs)
        except TypeError:                                # the code before 1 Dec (no flash test): so the rows can judge it
            return sk_scratch.scratch_base(env, kinds(table), say)
    except SystemExit:
        return "EXIT"


r = run({"SK_SCRATCH_DIR": "/mnt/eternal/sk-scratch", "TMPDIR": REAL}, {})
check("given_off_flash_wins", r == "/mnt/eternal/sk-scratch" and not NOTES, r)
r = run({"SK_SCRATCH_DIR": "/run/skscratch/x"}, {"/run/skscratch/x": "tmpfs"}, fl=lambda p: False)
check("given_tmpfs_wins", r == "/run/skscratch/x" and not NOTES, r)
r = run({"TMPDIR": "/tmp"}, {"/tmp": "tmpfs"})
check("tmpfs_tmpdir_kept", r == "/tmp" and not NOTES, r)
r = run({}, {"/tmp": "tmpfs"})
check("no_tmpdir_means_tmp", r == "/tmp" and not NOTES, r)
r = run({"TMPDIR": REAL}, {"/tmp": "tmpfs", "/run/skscratch": "tmpfs"}, dirs=lambda p: True)
check("real_disk_tmpdir_replaced", r == "/run/skscratch" and len(NOTES) == 1 and REAL in NOTES[0], "%s %s" % (r, NOTES))
# 1 Dec: SK_SCRATCH_DIR under ~/.cache (on the boot flash) was used as given; 516 GB to the NVMe in a day
CACHE = "/home/dev/.cache/sk-gate/h/tmp"
r = run({"SK_SCRATCH_DIR": CACHE, "TMPDIR": "/tmp"}, {"/tmp": "tmpfs"})
check("given_on_flash_refused", r == "/tmp" and len(NOTES) == 1 and CACHE in NOTES[0], "%s %s" % (r, NOTES))
r = run({"SK_SCRATCH_DIR": CACHE, "TMPDIR": CACHE}, {"/run/skscratch": "tmpfs"}, dirs=lambda p: p == "/run/skscratch")
check("given_on_flash_goes_to_skscratch", r == "/run/skscratch", "%s %s" % (r, NOTES))
r = run({"SK_SCRATCH_DIR": CACHE, "TMPDIR": CACHE}, {}, dirs=lambda p: p == "/mnt/eternal/sk-scratch")
check("given_on_flash_goes_to_passport", r == "/mnt/eternal/sk-scratch", "%s %s" % (r, NOTES))
r = run({"SK_SCRATCH_DIR": CACHE, "TMPDIR": CACHE}, {})
check("nothing_left_fails_never_flash", r == "EXIT" and any("FAIL" in n for n in NOTES), "%s %s" % (r, NOTES))
r = run({"SK_SCRATCH_DIR": "/mnt/eternal/sk-scratch", "TMPDIR": CACHE}, {}, fl=lambda p: True if p.startswith(("/home", "/mnt")) else False)
check("passport_on_flash_refused_too", r == "EXIT", "%s %s" % (r, NOTES))
r = run({"TMPDIR": "/scratch/x"}, {}, fl=lambda p: None)
check("cannot_tell_keeps_folder_with_note", r == "/scratch/x" and len(NOTES) == 1 and "NOTE" in NOTES[0], "%s %s" % (r, NOTES))
# CONTROL: the 1 Dec row's own test, run on the old way (SK_SCRATCH_DIR as given), must come out FALSE
old = lambda env: env.get("SK_SCRATCH_DIR") or env.get("TMPDIR") or "/tmp"          # noqa: E731
row = lambda got: not flash(got)                                                      # noqa: E731
check("control_old_way_fails_the_flash_row", not row(old({"SK_SCRATCH_DIR": CACHE})) and row("/run/skscratch")
      and row("/mnt/eternal/sk-scratch"), "old way gives " + old({"SK_SCRATCH_DIR": CACHE}))
# the real whole-disk test, where /sys is there (the Pi): ~/.cache is on the boot disk, /run is not
if os.path.exists("/sys/dev/block"):
    home = os.path.expanduser("~")
    check("real_on_flash_home", sk_scratch.on_flash(home) in (True, None), str(sk_scratch.on_flash(home)))
    check("real_on_flash_run_is_ram", sk_scratch.on_flash("/run") is False, str(sk_scratch.on_flash("/run")))
# the program form: a RAM folder handed in is printed; where /sys can tell, a ~/.cache one is not
p = subprocess.run([sys.executable, os.path.join(HERE, "sk_scratch.py")], env=dict(os.environ, SK_SCRATCH_DIR="/dev/shm/sk-x"),
                   capture_output=True, text=True)
check("program_prints_given", p.stdout.strip() == "/dev/shm/sk-x", p.stdout.strip())
if sk_scratch.on_flash(os.path.expanduser("~")) is True:
    c = os.path.expanduser("~/.cache/sk-scratch-row")
    p = subprocess.run([sys.executable, os.path.join(HERE, "sk_scratch.py")], env=dict(os.environ, SK_SCRATCH_DIR=c),
                       capture_output=True, text=True)
    check("program_refuses_cache", p.stdout.strip() != c and "boot disk" in p.stderr, "%r %r" % (p.stdout.strip(), p.stderr.strip()[:120]))
# the real fstype lookup: /proc is proc, never tmpfs; the folder of this file is a real folder with some type
check("fstype_reads_mountinfo", sk_scratch.fstype("/proc") == "proc", str(sk_scratch.fstype("/proc")))
for f in ("check-change-fits-linux.py", "check-ext4-extent-edge-linux-extra.sh", "check-ext4-extent-room-linux-extra.sh",
          "check-ext4-extent-edge-linux.py", "check-ext4-extent-room-linux.py"):
    check("uses_sk_scratch_" + f, "sk_scratch" in open(os.path.join(HERE, f)).read())
print("all passed" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
