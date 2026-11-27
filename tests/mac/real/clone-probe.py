#!/usr/bin/env python3
"""Row m6's nit on a REAL Mac (run 25): Platform.clone_out of a read-only (0444) kept file, with macOS's own
fclonefileat, by whoever runs this (the person, not root; or root through sudo).
  clone-probe.py MACPY SRC DST     MACPY: a skd/mac.py to load (the installed branch's, or the parent's from git)
Prints one line: who ran it, clone_out's answer or its error, and the new file's mode, owner, SHA-256 against SRC's, and
whether anything was left at DST after an error. Measures only; exit 0."""
import hashlib
import importlib.util
import os
import stat
import sys

macpy, src, dst = sys.argv[1:4]
spec = importlib.util.spec_from_file_location("mac_probe", macpy)
mac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac)


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


st = os.lstat(src)
try:
    how, err = mac.Platform().clone_out(src, dst), None
except OSError as e:
    how, err = None, "%s: %s" % (type(e).__name__, e)
if os.path.lexists(dst):
    d = os.lstat(dst)
    new = "new file mode %s, uid %d, SHA-256 %s SRC's, %s inode than SRC" % (
        oct(stat.S_IMODE(d.st_mode)), d.st_uid, "equal to" if sha(dst) == sha(src) else "NOT equal to",
        "another" if d.st_ino != st.st_ino else "the SAME")
else:
    new = "nothing at DST"
print("euid %d; SRC mode %s uid %d; clone_out -> %s; %s" % (os.geteuid(), oct(stat.S_IMODE(st.st_mode)), st.st_uid,
                                                             repr(how) if err is None else "ERROR " + err, new))
