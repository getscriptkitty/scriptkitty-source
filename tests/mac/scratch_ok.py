"""The Mac checks keep files under a scratch folder, and the engine rightly keeps nothing under a folder that someone
other than an administrator may change (skd/mac.py Platform._open_trusted). With a group-writable TMPDIR the checks
failed in bulk and named no cause (exam 21 Nov, finding 14; real Mac run 4's 42 FAILs had the same shape). So before
the first check, every folder down to the scratch folder is tested by the same rule, and one line names the one that
fails."""
import os
import stat
import sys


def folder_others_may_change(path, me=None):
    """The first folder from / down to path that the engine would refuse, as (folder, why), or None."""
    me = os.geteuid() if me is None else me
    parts = os.path.realpath(path).split("/")[1:]
    for i in range(len(parts) + 1):
        d = "/" + "/".join(parts[:i])
        st = os.lstat(d)
        m = st.st_mode
        if (st.st_uid not in (0, me) or (m & stat.S_IWOTH and not m & stat.S_ISVTX)
                or (m & stat.S_IWGRP and st.st_gid not in (0, 80) and not m & stat.S_ISVTX)):
            return d, "mode %o, owner uid %d, group gid %d" % (stat.S_IMODE(m), st.st_uid, st.st_gid)
    return None


def stop_if_scratch_unsafe(scratch):
    bad = folder_others_may_change(scratch)
    if bad:
        print("FAIL  the folder %s (%s), above the scratch folder %s, may be changed by someone other than an "
              "administrator, so ScriptKitty rightly keeps nothing under it and every check would fail. Run with "
              "TMPDIR or SK_SCRATCH set to a folder only you and root can change." % (bad[0], bad[1], scratch))
        print("0 ok, 1 FAIL")
        sys.exit(1)
