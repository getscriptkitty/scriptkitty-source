#!/usr/bin/env python3
"""Loop images and fill files never land on a real disk by accident (tests/dblines/sk_scratch.py).

Rows: a SK_SCRATCH_DIR is used as given; a TMPDIR that is a tmpfs is kept; a TMPDIR on a real disk (the 30 Nov case:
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
r = sk_scratch.scratch_base({"SK_SCRATCH_DIR": "/mnt/eternal/sk-scratch", "TMPDIR": REAL}, kinds({}), say)
check("given_wins", r == "/mnt/eternal/sk-scratch" and not NOTES, r)
r = sk_scratch.scratch_base({"TMPDIR": "/tmp"}, kinds({"/tmp": "tmpfs"}), say)
check("tmpfs_tmpdir_kept", r == "/tmp" and not NOTES, r)
r = sk_scratch.scratch_base({}, kinds({"/tmp": "tmpfs"}), say)
check("no_tmpdir_means_tmp", r == "/tmp" and not NOTES, r)
r = sk_scratch.scratch_base({"TMPDIR": REAL}, kinds({"/tmp": "tmpfs", "/run/skscratch": "tmpfs"}), say)
check("real_disk_tmpdir_replaced", r in ("/run/skscratch", "/tmp") and r != REAL and len(NOTES) == 1 and REAL in NOTES[0], "%s %s" % (r, NOTES))
NOTES.clear()
r = sk_scratch.scratch_base({"TMPDIR": REAL}, kinds({}), say)
check("no_tmpfs_keeps_folder_with_note", r == REAL and len(NOTES) == 1 and "NOTE" in NOTES[0], "%s %s" % (r, NOTES))
# CONTROL: the real-disk row's own test, run on the old way (the folder TMPDIR named, as given), must come out FALSE
old = lambda env: env.get("TMPDIR") or "/tmp"          # noqa: E731
row = lambda got: got in ("/run/skscratch", "/tmp") and got != REAL      # noqa: E731
check("control_old_way_fails_the_real_disk_row", not row(old({"TMPDIR": REAL})) and row("/run/skscratch"), "old way gives " + old({"TMPDIR": REAL}))
# the program form
p = subprocess.run([sys.executable, os.path.join(HERE, "sk_scratch.py")], env=dict(os.environ, SK_SCRATCH_DIR="/x/y"),
                   capture_output=True, text=True)
check("program_prints_given", p.stdout.strip() == "/x/y", p.stdout.strip())
# the real fstype lookup: /proc is proc, never tmpfs; the folder of this file is a real folder with some type
check("fstype_reads_mountinfo", sk_scratch.fstype("/proc") == "proc", str(sk_scratch.fstype("/proc")))
for f in ("check-change-fits-linux.py", "check-ext4-extent-edge-linux-extra.sh", "check-ext4-extent-room-linux-extra.sh"):
    check("uses_sk_scratch_" + f, "sk_scratch" in open(os.path.join(HERE, f)).read())
print("all passed" if not fails else "%d FAIL" % len(fails))
sys.exit(1 if fails else 0)
