#!/usr/bin/env python3
"""Mac engine, a second person on the same Mac (limits.html line 30, 6 Dec).

Three ways another account got at ScriptKitty through its own go-back or preview, found by reading skd/mac.py and tried on
a hosted Mac with a second real user (tests/mac/real/real-worst.sh twouser, on its own test branch):
  fifo     the person swaps a fifo in at one of their own file names during their go-back. The service opened the name
           with no O_NONBLOCK (GuardedPlatform._open for digest and the copy's source, _open_target for the write,
           Platform.digest), so the open waited for the fifo's other end for as long as the person liked, holding the one
           go-back lock: every other person's undo was refused ("Another undo is still running").
  oracle   the person hard-links another person's private file into their home over a name whose kept version is a guess
           of its bytes. The preview hashed the file at the name (GuardedPlatform.digest, no owner check) and said "already
           as it was" for a right guess only; a kept version that is a hard link to another's file got its SHA-256 shown.
  swapin   during a put-back from a kept link the service makes NAME.sk-tmp-PID in the person's folder and reopens it by
           name to give it its owner and mode (Platform.clone_out). A hard link to another person's file renamed over that
           name in between got the kept file's owner and mode (fchown, fchmod) instead.
REAL: skd/mac.py GuardedPlatform (digest, write_in_place, _open_target, _open), Platform (digest, write_in_place,
clone_out), Store, StorePath.  STAND-IN: Linux; this test user is both the person and "the other person" (the other
owner is made by telling the guard the home is another uid's, _owner), so a CHANGE OF OWNER is not shown here, a change of
MODE is; clone_out copies (no APFS clone on Linux) and the swap is done by a stub of _copy_fd at the moment after the copy.
Each case runs in its own process with a 6 s limit: a hang is a FAIL, not a stuck row.
CONTROL: on main 65be4aa the fifo cases hang (FAIL), the oracle cases differ (FAIL), swapin changes the victim's mode
(FAIL); tests/mac-shared-fifo-control-20261206.txt.
Run: python3 tests/mac/check-mac-shared-fifo.py"""
import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))


def load():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("mac", os.path.join(REPO, "skd", "mac.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def case(name, td):
    """One case in this process; prints RESULT <text> and exits 0 (good) or 1 (bad)."""
    mac = load()
    home = os.path.join(td, "home")
    os.mkdir(home, 0o755)
    me = os.getuid()
    if name == "fifo-digest":            # the preview's and verify's read of a place
        os.mkfifo(os.path.join(home, "f"))
        g = mac.GuardedPlatform(mac.Platform(), home)
        d = g.digest(os.path.join(home, "f"))
        print("RESULT answered: sha %s" % (d or {}).get("sha"))
        return 0
    if name == "fifo-plain-digest":      # root's own path outside a guarded home
        os.mkfifo(os.path.join(home, "f"))
        d = mac.Platform().digest(os.path.join(home, "f"))
        print("RESULT answered: sha %s" % (d or {}).get("sha"))
        return 0
    if name == "fifo-write":             # a go-back writing a kept copy into the place (_open_target)
        src = os.path.join(td, "kept")
        with open(src, "w") as f:
            f.write("v1\n")
        os.mkfifo(os.path.join(home, "f"))
        g = mac.GuardedPlatform(mac.Platform(), home)
        try:
            g.write_in_place(src, os.path.join(home, "f"))
            print("RESULT wrote into a fifo")
            return 1
        except PermissionError as e:
            print("RESULT refused: %s" % e)
            return 0
    if name == "fifo-copy-src":          # the go-back keeping how the place is now (copy_into, source in the home)
        os.mkfifo(os.path.join(home, "f"))
        g = mac.GuardedPlatform(mac.Platform(), home)
        try:
            g.copy_into(os.path.join(home, "f"), os.path.join(td, "kept-now"))
            print("RESULT copied a fifo")
            return 1
        except PermissionError as e:
            print("RESULT refused: %s" % e)
            return 0
    if name in ("oracle-place", "oracle-kept"):
        secret = os.path.join(home, "secret.txt")      # stands for another person's file hard-linked into the home
        with open(secret, "w") as f:
            f.write("owner secret 123\n")
        want = hashlib.sha256(b"owner secret 123\n").hexdigest()
        g = mac.GuardedPlatform(mac.Platform(), home)
        if name == "oracle-place":
            path = secret
        else:
            sd = os.path.join(td, "store")
            os.mkdir(sd, 0o700)
            os.link(secret, os.path.join(sd, "k1"))
            st = mac.Store(sd, os.open(sd, os.O_RDONLY | os.O_DIRECTORY), [me])
            path = mac.StorePath(st, "k1")
        own = g.digest(path)                           # control: the home is this user's, so the file is theirs
        g._owner = lambda: (me + 1, os.getgid())       # now the home is another uid's: the file is not theirs
        other = g.digest(path)
        print("RESULT own sha %s; not theirs sha %s" % ((own or {}).get("sha", "")[:12], (other or {}).get("sha")))
        return 0 if (own or {}).get("sha") == want and (other or {}).get("sha") is None else 1
    if name == "swapin":
        victim = os.path.join(td, "victim.txt")        # another person's file, mode 0600
        with open(victim, "w") as f:
            f.write("victim\n")
        os.chmod(victim, 0o600)
        kept = os.path.join(td, "kept.txt")            # the person's kept version, mode 0644
        with open(kept, "w") as f:
            f.write("kept\n")
        os.chmod(kept, 0o644)
        dst = os.path.join(home, "w.txt.sk-tmp-1")
        real = mac._copy_fd

        def copy_then_swap(rf, wf):
            real(rf, wf)
            os.link(victim, dst + ".l")
            os.rename(dst + ".l", dst)                 # the person's rename over the name just made
        mac._copy_fd = copy_then_swap
        try:
            mac.Platform().clone_out(kept, dst)
            how = "made"
        except (PermissionError, OSError) as e:
            how = "refused: %s" % e
        mode = os.stat(victim).st_mode & 0o777
        print("RESULT %s; the victim's mode is now %04o (was 0600)" % (how, mode))
        return 0 if mode == 0o600 else 1
    print("RESULT unknown case")
    return 2


CASES = [("fifo-digest", "a person's preview or verify reading a fifo swapped in at a place of theirs is answered, not held"),
         ("fifo-plain-digest", "root's own read of a place that is a fifo is answered, not held"),
         ("fifo-write", "a go-back writing a kept copy into a place that is now a fifo refuses at once, not held"),
         ("fifo-copy-src", "keeping how a place is now, when it is a fifo, refuses at once, not held"),
         ("oracle-place", "a person's preview gets no SHA-256 of a file at their place that is not theirs (a guess of its "
                          "bytes can no longer be told right or wrong)"),
         ("oracle-kept", "a person's preview gets no SHA-256 of a kept version that is not theirs"),
         ("swapin", "a hard link to another person's file renamed over a new file's name while it is made does not get "
                    "the kept file's mode")]


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--case":
        with tempfile.TemporaryDirectory(dir=os.environ.get("SK_SCRATCH")) as td:
            sys.exit(case(sys.argv[2], td))
    ok = bad = 0
    for name, what in CASES:
        try:
            p = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--case", name], capture_output=True,
                               text=True, timeout=6)
            res = (p.stdout.strip().splitlines() or ["(no output) " + p.stderr.strip()[-200:]])[-1]
            good = p.returncode == 0
        except subprocess.TimeoutExpired:
            res, good = "held for 6 s (the open waited on the fifo)", False
        print(("ok    " if good else "FAIL  ") + what + ": " + res.replace("RESULT ", ""))
        ok, bad = ok + good, bad + (not good)
    print("%d ok, %d FAIL" % (ok, bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
