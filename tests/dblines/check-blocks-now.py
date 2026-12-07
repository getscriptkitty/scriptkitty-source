#!/usr/bin/env python3
"""blocks_now.base(): the scratch folder the stand-in disk rows (check-relieve-*-linux.py) use.
Rows:
  b1  a folder here that counts a 1 MiB write in st_blocks at once is found
  b2  a folder whose st_blocks lag behind the write (ZFS, 6 Dec: seconds) is passed over
  b3  a folder that compresses the file of one repeated byte (and only that one) is passed over too
  b4  base() skips such a folder given as SK_SCRATCH and gives the next one that counts at once
CONTROL: with the real os.stat the same new folder counts at once, so the stand-in is what makes b2 and b3 say no.
STAND-IN: blocks_now.STAT, reporting 8 blocks (lag) or a tenth of the size (compression, the \"same\" file only) for
files under one folder.  Runs anywhere, no root.
"""
import os
import shutil
import sys
import tempfile
import types

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import blocks_now                              # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


said = []
here = blocks_now.base(say=said.append)
check("b1 a folder that counts a file's blocks as it is written is found", here is not None, "; ".join(said) or "none")
if here is None:
    print("FAIL 1: b1")
    sys.exit(1)
REAL = blocks_now.STAT


def stand_in(kind, under):
    def st(p, *a, **k):
        s = REAL(p, *a, **k)
        if not os.path.abspath(p).startswith(under + os.sep):
            return s
        if kind == "lag":
            return types.SimpleNamespace(st_size=s.st_size, st_blocks=8)
        if os.path.basename(p) == "same":
            return types.SimpleNamespace(st_size=s.st_size, st_blocks=s.st_size // 5120)
        return s
    return st


bad = tempfile.mkdtemp(prefix="blockslag.", dir=here)
old = os.environ.get("SK_SCRATCH")
try:
    check("CONTROL with the real stat the new folder counts blocks at once", blocks_now.counts_now(bad))
    blocks_now.STAT = stand_in("lag", bad)
    check("b2 a folder whose blocks lag behind the write is passed over", not blocks_now.counts_now(bad))
    blocks_now.STAT = stand_in("zip", bad)
    check("b3 a folder that compresses one repeated byte is passed over", not blocks_now.counts_now(bad))
    blocks_now.STAT = stand_in("lag", bad)
    os.environ["SK_SCRATCH"] = bad
    got = blocks_now.base(say=lambda s: None)
    check("b4 base() skips the lagging SK_SCRATCH and gives the next folder", got is not None and got != bad, str(got))
finally:
    blocks_now.STAT = REAL
    if old is None:
        os.environ.pop("SK_SCRATCH", None)
    else:
        os.environ["SK_SCRATCH"] = old
    shutil.rmtree(bad, True)
print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
