#!/usr/bin/env python3
"""Linux: `sk back T --dry-run` against a service from before row 13 changes nothing and says true words (round-1 finding 1).

A service from before row 13 (f11b664's skd/daemon.py) does not know `dry`: it takes `{"cmd": "back", "dry": true}` as a
go-back and does it.  sk used to send that without asking, then print "This ScriptKitty service cannot try a go-back
without doing it. Nothing was changed." after the files had been put back.  Now the service says `dry_back` in its status
(as win.py and mac.py do) and sk asks status first; a service that does not say it gets nothing more and sk says so.

Runs on the Pi, no VM, no root.  REAL: the CLI as a process (python3 <skd>/cli.py back @T --dry-run) over a real Unix
socket to a service process running that tree's skd/daemon.py request(), serve_one and handle_ctl ("undo" = what back
asks), DryUndoer where the tree has it, the diary.  STAND-IN: the disk (a temp folder; FakeFS; no fanotify; the diary lines
are written the way the watcher writes them), ctl runs handle_ctl at once instead of on the main loop.
The world: an in-place change (copy in the pack), a delete (kept file), a new file, a rename, all after T.
Pairings (the service is the one that answers; the CLI is always this tree's skd/cli.py):
  old service f11b664 + this sk:  old_disk_unchanged (every file's SHA-256 under the place equal before and after),
                                  old_back_not_sent (the service was asked status only), old_words_true (no plan is
                                  claimed; "Nothing was changed" only when nothing was), old_go_back_is_real (a real
                                  `back` sent to that same service afterwards does change the files: the world was live)
                                  old_window_counts_changes_nothing (this tree's window, ui/server.py preview: the count)
  this service + this sk:         this_status_says_dry_back, this_dry_back_sent, this_disk_unchanged, this_plan_named,
                                  this_window_plan (the window now gets the Linux engine's dry run, files unchanged)
CONTROL: the check copied into a tree of the parent 75b1b12 (that tree's sk sends `dry` without asking; its service does not
say dry_back), SK_REPO naming a clone to take f11b664 from, fails old_disk_unchanged, old_back_not_sent, old_words_true,
this_status_says_dry_back, this_dry_back_sent and this_window_plan (and old_go_back_is_real: the "preview" had already done the go-back).
Both outputs: tests/dry-run-old-service-control-20261122.txt.
NOT covered: a real systemd service over fanotify (the old-service case cannot happen on one install unless the service was
not restarted after an update), root's go-back with databases."""
import hashlib, json, os, shutil, socket, subprocess, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OLD = "f11b664"          # the parent of row 13 (6f03672): its service has no dry run
ME = os.path.abspath(__file__)


def serve(skd, world, sock, info, reqlog):
    """The service: that tree's daemon.py over a real socket, on a stand-in disk."""
    sys.path.insert(0, skd)
    import daemon
    import sysx as X
    jpath, mnt = world + "/journal.jsonl", world + "/disk"
    os.makedirs(mnt + "/.sk/tmp")
    for d in ("obj", "cur", "shd", "packs"):
        for i in range(256):
            os.makedirs("%s/.sk/%s/%02x" % (mnt, d, i), exist_ok=True)
    H = mnt + "/home"
    os.makedirs(H)

    class FakeFS:
        tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
        root, hidden, idx, size = mnt + "/.sk", False, 0, 1 << 40
        packs = {}

        def __init__(self):
            self.mnt = mnt
            self.dev = os.stat(mnt).st_dev
            self.sfd = os.open(mnt + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
            self.mfd = os.open(mnt, os.O_RDONLY | os.O_DIRECTORY)

        def tmp(self):
            self.tmpn += 1
            return "tmp/t%d" % self.tmpn

        def free(self):
            return 1 << 40

        def pack_put(self, data):
            pid = "P0.%d.%d" % (len(self.packs), len(data))
            self.packs[pid] = bytes(data)
            return pid

        def pack_get(self, pid):
            return self.packs[pid]

        def write_all(self, fd, data):
            os.write(fd, data)

    FS = FakeFS()
    daemon.S = daemon.State()
    daemon.WHO = daemon.ProcTable()
    S = daemon.S
    S.fss = [FS]
    S.by_dev = {FS.dev: FS}
    S.jfd = os.open(jpath, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    S.watching = True
    S.idle_at = time.time() - 100000

    def read_j():
        out = []
        for ln in open(jpath, "rb"):
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    daemon.read_journal = read_j
    for name in ("drain", "lease_want", "lease_drop", "left_out_view", "open_check", "mod_drain"):
        setattr(daemon, name, lambda *a, **k: None)
    daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
    daemon.ctl = lambda kind, *a, wait=True, timeout=600, **k: daemon.handle_ctl(kind, a)
    real_request = daemon.request

    def logged(req, uid, gids):
        with open(reqlog, "a") as f:
            f.write(json.dumps(req) + "\n")
        return real_request(req, uid, gids)

    daemon.request = logged
    uid = os.getuid()
    clock = [time.time() - 600]

    def line(op, path, **kw):
        clock[0] += 1.0
        return daemon.journal(op, path, None, t=clock[0], fs=mnt, **kw)

    def wr(p, data):
        with open(p, "wb") as f:
            f.write(data)

    files = {"a.txt": os.urandom(100), "b.bin": os.urandom(6000), "d.txt": os.urandom(300)}
    for n, b in files.items():
        wr(H + "/" + n, b)
    clock[0] += 5
    T = clock[0]
    clock[0] += 1
    ab = FS.pack_put(files["a.txt"])
    with open(H + "/a.txt", "r+b") as f:
        f.write(os.urandom(100))                       # in place: same file, other bytes
    line("change", H + "/a.txt", h=X.handle_of(path=H + "/a.txt").hex(), before=ab, uid=uid, size=100)
    p = H + "/b.bin"
    st = os.lstat(p)
    h = X.handle_of(path=p).hex()
    wr("%s/.sk/obj/%s/%s" % (mnt, "01", "k01"), files["b.bin"])
    os.unlink(p)
    line("delete", p, h=h, obj="o:k01", meta=[st.st_mode, st.st_uid, st.st_gid], size=6000)
    wr(H + "/new.txt", b"made by the agent")
    line("create", H + "/new.txt", h=X.handle_of(path=H + "/new.txt").hex(), uid=uid)
    h = X.handle_of(path=H + "/d.txt").hex()
    os.rename(H + "/d.txt", H + "/e.txt")
    line("rename", H + "/d.txt", to=H + "/e.txt", h=h, uid=uid)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock)
    srv.listen(8)
    with open(info + ".tmp", "w") as f:
        json.dump({"H": H, "T": T}, f)
    os.rename(info + ".tmp", info)
    while True:
        c, _ = srv.accept()
        daemon.serve_one(c)


def snap(H):
    out = {}
    for root, dirs, fl in os.walk(H):
        for d in dirs:
            out[os.path.join(root, d)] = ("folder",)
        for n in fl:
            p = os.path.join(root, n)
            out[p] = ("file", hashlib.sha256(open(p, "rb").read()).hexdigest())
    return out


def ask(sock, req):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(60)
    s.connect(sock)
    s.sendall((json.dumps(req) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        d = s.recv(1 << 16)
        if not d:
            break
        buf += d
    s.close()
    return json.loads(buf.split(b"\n", 1)[0] or b"{}")


fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


def pairing(label, skd, tmp):
    """Start that service, run this tree's `sk back @T --dry-run` against it. Returns what was seen."""
    world, sock, info, reqlog = tmp + "/" + label, tmp + "/" + label + ".sock", tmp + "/" + label + ".info", tmp + "/" + label + ".req"
    os.makedirs(world)
    child = subprocess.Popen([sys.executable, ME, "--serve", skd, world, sock, info, reqlog],
                             stdout=subprocess.DEVNULL, stderr=open(tmp + "/" + label + ".err", "w"))
    try:
        end = time.time() + 60
        while not os.path.exists(info) and time.time() < end and child.poll() is None:
            time.sleep(0.1)
        if not os.path.exists(info):
            return {"err": "the service did not start: " + open(tmp + "/" + label + ".err").read()[-400:]}
        w = json.load(open(info))
        H, T = w["H"], w["T"]
        before = snap(H)
        env = dict(os.environ, SK_SOCK=sock, NO_COLOR="1")
        p = subprocess.run([sys.executable, R + "/skd/cli.py", "back", "@%.4f" % T, "--dry-run"], env=env,
                           capture_output=True, text=True, timeout=300)
        after = snap(H)
        sent = [json.loads(x) for x in open(reqlog)] if os.path.exists(reqlog) else []
        # the window's preview (ui/server.py App.preview), this tree's ui, against the same service
        wp = subprocess.run([sys.executable, "-c", "import json, sys; sys.path.insert(0, sys.argv[1]); import server; "
                             "print(json.dumps(server.App(sys.argv[1]).preview(float(sys.argv[2]))))", R + "/ui", repr(T)],
                            env=env, capture_output=True, text=True, timeout=300)
        try:
            win = json.loads(wp.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            win = {"err": (wp.stdout + wp.stderr)[-300:]}
        after_win = snap(H)
        status = ask(sock, {"cmd": "status"})
        real = None
        if label == "old":
            real = ask(sock, {"cmd": "back", "t": T})             # the world was live: a real go-back changes it
        final = snap(H)
        return {"H": H, "before": before, "after": after, "after_win": after_win, "win": win, "final": final, "rc": p.returncode,
                "out": (p.stdout + p.stderr), "sent": sent, "status": status, "real": real}
    finally:
        child.kill()
        child.wait()


def differ(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def main():
    tmp = tempfile.mkdtemp(prefix="dryold.")
    try:
        old = tmp + "/tree-" + OLD
        os.makedirs(old)
        git = os.environ.get("SK_REPO") or R
        g = subprocess.run("git -C '%s' archive %s skd | tar -x -C '%s'" % (git, OLD, old), shell=True,
                           capture_output=True, text=True)
        have_old = g.returncode == 0 and os.path.exists(old + "/skd/daemon.py")
        check("old_service_found: %s's skd/daemon.py, from git archive" % OLD, have_old, g.stderr.strip()[-200:])
        if not have_old:
            return
        o = pairing("old", old + "/skd", tmp)
        if o.get("err"):
            check("old_service_started", False, o["err"])
        else:
            ch = differ(o["before"], o["after"])
            check("old_disk_unchanged: every file under the place holds the same SHA-256 after `sk back @T --dry-run` as before",
                  not ch, "%d places, %d differ%s" % (len(o["before"]), len(ch),
                                                     (": " + ", ".join(os.path.relpath(x, o["H"]) for x in ch)) if ch else ""))
            backs = [x for x in o["sent"] if x.get("cmd") in ("back", "undo")]
            check("old_back_not_sent: the old service was asked status only, never back",
                  not backs, "asked: %s" % [(x.get("cmd"), x.get("dry")) for x in o["sent"]])
            out = o["out"]
            claims_plan = "would do this" in out
            claims_nothing = "Nothing was changed" in out
            check("old_words_true: no plan is claimed, it says it could not try, and 'Nothing was changed' only if nothing was",
                  o["rc"] != 0 and not claims_plan and "cannot try a go-back" in out and (not claims_nothing or not ch),
                  "rc=%s, says a plan: %s, says nothing changed: %s, places that changed: %d; words: %s"
                  % (o["rc"], claims_plan, claims_nothing, len(ch), " ".join(out.split())[:300]))
            wch, wpv = differ(o["after"], o["after_win"]), (o["win"].get("preview") or {})
            check("old_window_counts_changes_nothing: the window's preview with the old service is the count, files unchanged",
                  o["win"].get("ok") is True and wpv.get("dry") is not True and not wch,
                  "ok=%s, dry=%s, %d places differ%s" % (o["win"].get("ok"), wpv.get("dry"), len(wch),
                                                         (", " + o["win"]["err"]) if o["win"].get("err") else ""))
            moved = differ(o["after_win"], o["final"])
            check("old_go_back_is_real: a real `back` to that same service then changes the files (the world was live)",
                  bool(moved), "%d places changed by it" % len(moved))
        n = pairing("this", R + "/skd", tmp)
        if n.get("err"):
            check("this_service_started", False, n["err"])
            return
        check("this_status_says_dry_back: this tree's service says dry_back in its status",
              n["status"].get("dry_back") is True, "dry_back=%r" % n["status"].get("dry_back"))
        dries = [x for x in n["sent"] if x.get("cmd") == "back" and x.get("dry") is True]
        check("this_dry_back_sent: sk asked status, then back with dry", [x.get("cmd") for x in n["sent"]][:1] == ["status"]
              and len(dries) == 1, "asked: %s" % [(x.get("cmd"), x.get("dry")) for x in n["sent"]])
        ch = differ(n["before"], n["after"])
        check("this_disk_unchanged: every file holds the same SHA-256 after the preview as before", not ch,
              "%d places, %d differ" % (len(n["before"]), len(ch)))
        want = [n["H"] + "/" + x for x in ("a.txt", "b.bin", "d.txt", "e.txt", "new.txt")]
        miss = [x for x in want if x not in n["out"]]
        check("this_plan_named: sk printed a plan naming every changed place", n["rc"] == 0 and "would do this" in n["out"]
              and not miss, "rc=%s, missing: %s" % (n["rc"], [os.path.basename(x) for x in miss]))
        wch, wpv = differ(n["after"], n["after_win"]), (n["win"].get("preview") or {})
        check("this_window_plan: on Linux the window's preview is now the engine's dry run (dry, 5 places), files unchanged",
              n["win"].get("ok") is True and wpv.get("dry") is True and len(wpv.get("plan") or []) == 5 and not wch,
              "ok=%s, dry=%s, %s places in its plan, %d places differ%s" % (n["win"].get("ok"), wpv.get("dry"), len(wpv.get("plan") or []), len(wch),
                                                               (", " + n["win"]["err"]) if n["win"].get("err") else ""))
        print(n["out"].rstrip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(*sys.argv[2:7])
        sys.exit(0)
    main()
    print("ok   all passed" if not fails else "FAIL %d: %s" % (len(fails), ", ".join(fails)))
    sys.exit(1 if fails else 0)
