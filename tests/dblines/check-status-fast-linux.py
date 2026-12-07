#!/usr/bin/env python3
"""sk status answers in under a second over a big diary, with the same answer as before.
Why: a person types `sk status` first, and ten seconds of nothing reads as broken.  The goback-hang gate
(3 Dec) measured sk status at 7.5 to 13.5 s over a 111 MB / 633,000-line diary with no go-back running, the real PC
at 18 s, the pair gate 9.25 s during heavy writes: kept_view, kept_measured, low_view, in_the_way and the
first reads of noroom_map, thin_rows and swap_gone each went through the whole diary on the request's thread.
Runs on Linux, no VM, no root.  REAL: skd/daemon.py (request "status" and everything it calls, journal, DIDX).
STAND-IN: the disk (a tiny FS object over a temp folder, as tests/dblines/check-copy-rate-cap-linux.py), the start
(S.seq from the diary's last line; on main the start's own pass is not timed either), and the diary and the store,
made here: SK_STATUS_LINES lines (600,000 by default, about 150 MB) of creates, changes and deletes naming kept copies
(about 140,000 of them in the store, some missing, some a live file's second name, some a standing picture), renames,
attribute changes, no-room lines, let-go lines, a bookmark every 2,500 lines and fold gaps.
Each tree runs in fresh processes ("lives"): life A starts, waits for its index (main has none), then sk status
(s1), writes three lines (s2), finds half a line at the end of the diary (s3), writes a line after it (s4); life B
starts again over the same diary (s5).  The control is main 014add2 (git archive of skd/; or SK_STATUS_CONTROL=tree).
Checks: s1 to s5 each under 1 s on this tree; each the same as the control's on every field the control emits, at
every depth (keys sorted, "since" left out: it is the start time; a field newer than the control is not compared,
the control is older than them); s5 the same as s4 (a restart); the events thread (this process's main thread) never
held more than 0.2 s while the index was read at the start.  NOT covered: a real fanotify service and socket (sk
status is called in-process, timed around request()), a disk filling while status runs, the sk space command
(kept_view with its five biggest still goes through the diary)."""
import json, os, random, resource, shutil, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.abspath(os.path.join(HERE, "..", ".."))
BASE = "014add2"
LIMIT = 1.0
fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    sys.stdout.flush()
    if not ok:
        fails.append(name)


def control_part(x, y):
    """x cut to what the control's y holds: the keys of each dict y has, at every depth; lists element by element.
    A key y has and x lacks stays a difference."""
    if isinstance(x, dict) and isinstance(y, dict):
        return {q: control_part(x[q], y[q]) if q in x else "(not in this tree)" for q in y}
    if isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        return [control_part(a, b) for a, b in zip(x, y)]
    return x


# ------------------------------------------------------------------ the diary and the store
def make(W, N):
    random.seed(7)
    MNT = W + "/disk"
    for d in ("obj", "cur", "shd", "packs"):
        for i in range(256):
            os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
    os.makedirs(MNT + "/home/u", exist_ok=True)
    now = time.time()
    t0 = now - 20 * 3600
    data = os.urandom(4096)
    made, live_ns, n = [0], [], [0]
    out = open(W + "/journal.jsonl", "wb")

    def obj(kind, hx):
        rel = {"c": "cur", "s": "shd", "o": "obj"}[kind] + "/%s/%s" % (hx[-2:], hx)
        p = MNT + "/.sk/" + rel
        r = random.random()
        if r < 0.85 and not os.path.exists(p):
            with open(p, "wb") as f:
                f.write(data[:random.choice((512, 2048, 4096))])
            made[0] += 1
            if kind == "c" and r < 0.25:
                os.link(p, MNT + "/home/u/live-" + hx)     # a tracker whose file is alive: not counted
        return kind + ":" + hx

    def line(op, path=None, **kw):
        n[0] += 1
        e = {"n": n[0], "t": round(t0 + (now - 60 - t0) * n[0] / N, 4), "op": op}
        if path is not None:
            e["path"] = path
        e.update(kw)
        out.write((json.dumps(e, separators=(",", ":")) + "\n").encode())
        return n[0]

    line("start", disks=[MNT], version="0.2")
    while n[0] < N:
        r = random.random()
        i = random.randrange(120000)
        hx = "%016x%08x" % (i * 2654435761 % (1 << 64), i)
        path = "%s/home/u/d%03d/file-%06d.txt" % (MNT, i % 997, i)
        if n[0] % 2500 == 0:
            line("mark")
        elif r < 0.28:
            line("create", path, fs=MNT, h=hx, uid=1000, size=random.randrange(1, 9000), w=1234)
        elif r < 0.55:
            k = random.choice("ccos")
            o = obj(k, hx if k != "o" else "%040x" % random.getrandbits(160))
            live_ns.append(line("change", path, fs=MNT, h=hx, before=o, bs=random.randrange(1, 9000), bm=1,
                                size=random.randrange(1, 9000), uid=1000, w=1234))
        elif r < 0.65:
            live_ns.append(line("delete", path, fs=MNT, h=hx, obj=obj("c", hx), size=random.randrange(1, 9000),
                                uid=1000, meta=[33188, 1000, 1000]))
        elif r < 0.80:
            line("rename", path, to=path + ".new", fs=MNT, h=hx, dir=False, uid=1000)
        elif r < 0.90:
            line("attr", path, fs=MNT, h=hx, mode=33188, uid=1000)
        elif r < 0.95:
            line("unprotected", path, fs=MNT, h=hx, noroom=1, size=random.randrange(1, 1 << 20), why="no room")
        elif r < 0.955:
            line("held", path, fs=MNT, h=hx, again=1)
        elif r < 0.965 and live_ns:
            ref = live_ns.pop(random.randrange(len(live_ns)))
            line("released", path, ref=ref, bytes=4096, fs=MNT, thin=True, frm=t0, upto=t0 + 5)
        elif r < 0.967:
            line("gap", path, kind="fold", frm=t0, to=t0 + 1, count=12)
        else:
            line("xattr", path, fs=MNT, h=hx, uid=1000)
    out.close()
    return made[0]


# ------------------------------------------------------------------ one life of the service (a child process)
def life(tree, W, J, name):
    sys.path.insert(0, tree + "/skd")
    import daemon
    sys.setswitchinterval(0.0005)              # as main() sets it
    MNT = W + "/disk"

    class FakeFS:
        tag, cow, type, floor, idx, hidden, size, old = b"\x00", False, "ext4", 0, 0, True, 1 << 41, None
        mnt, root = MNT, J

        def __init__(self):
            self.dev = os.stat(MNT).st_dev
            self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
            self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

        def free(self):
            return 1 << 40

        def write_all(self, fd, data):
            os.write(fd, data)

    FS = FakeFS()
    D = daemon
    D.S = S = D.State()
    S.fss, S.all_fs, S.by_dev = [FS], [FS], {FS.dev: FS}
    S.jfd = os.open(J + "/journal.jsonl", os.O_WRONLY | os.O_APPEND)
    S.watching, S.scanning = True, False
    D.log = lambda *a, **k: None
    # three standing pictures: their s: lines are not counted while they stand
    for hx in sorted(x[2:] for x in os.listdir(MNT + "/.sk/shd/07"))[:3]:
        S.shadow[FS.tag + bytes.fromhex(hx)] = (1, 2, 3)
    with open(J + "/journal.jsonl", "rb") as f:   # the start: the newest line's number (main's own pass not timed)
        f.seek(max(0, os.fstat(f.fileno()).st_size - 65536))
        last = [x for x in f.read().split(b"\n") if x.strip()]
        for x in reversed(last):
            try:
                S.seq = json.loads(x)["n"]
                break
            except ValueError:
                continue
    S.jtorn = not open(J + "/journal.jsonl", "rb").read()[-1:] == b"\n"
    res = {"name": name}
    idx = getattr(D, "DIDX", None)
    if idx is not None:
        gaps, stop = [0.0], [False]
        th = threading.Thread(target=idx.loop, daemon=True, name="diaryidx")
        t0 = time.monotonic()
        th.start()
        last = time.monotonic()
        while time.monotonic() - t0 < 120:     # this thread stands in for the events thread
            now = time.monotonic()
            gaps[0] = max(gaps[0], now - last)
            last = now
            if idx.end_n >= S.seq and not idx.cold:
                break
            time.sleep(0.001)
        res["warm_s"] = round(time.monotonic() - t0, 3)
        res["main_gap_s"] = round(gaps[0], 3)

    def status():
        t = time.perf_counter()
        r = D.request({"cmd": "status"}, 0, [0])
        dt = time.perf_counter() - t
        r = dict(r)
        r.pop("since", None)
        return round(dt, 3), json.dumps(r, sort_keys=True, default=str)

    def say(k, v):
        res[k] = v

    if name == "A":
        say("s1", status())
        some = [k for k in sorted(os.listdir(MNT + "/.sk/obj/3c"))][:2]
        D.journal("change", MNT + "/home/u/new-1", None, fs=MNT, h="ab" * 12, before="o:" + some[0], bs=4096,
                  size=10, uid=1000)
        D.journal("delete", MNT + "/home/u/new-2", None, fs=MNT, h="cd" * 12, obj="o:" + some[1], size=10, uid=1000)
        D.journal("mark", None, None)
        say("s2", status())
        with open(J + "/journal.jsonl", "ab") as f:
            f.write(b'{"n":%d,"t":%.4f,"op":"change","path":"%s/home/u/half' % (S.seq + 1, time.time(), MNT.encode()))
        S.jtorn = True                          # as a start after a stop mid-line finds it
        say("s3", status())
        D.journal("change", MNT + "/home/u/new-3", None, fs=MNT, h="ef" * 12, before="o:" + some[0], bs=8192,
                  size=10, uid=1000)
        say("s4", status())
    else:
        say("s5", status())
    res["rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    print("LIFE " + json.dumps(res))


def run_life(tree, W, J, name):
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--life", tree, W, J, name],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800)
    for ln in p.stdout.decode(errors="replace").splitlines():
        if ln.startswith("LIFE "):
            return json.loads(ln[5:])
    print(p.stdout.decode(errors="replace")[-2000:], p.stderr.decode(errors="replace")[-3000:])
    return None


def settle(W):
    """Wait until the store's block counts stop moving (ZFS changed st_blocks for a while after the write, even after
    sync, in this row's first runs): both trees must measure the same store."""
    def total():
        n = 0
        for d in ("obj", "cur", "shd"):
            for root, _ds, fs_ in os.walk(W + "/disk/.sk/" + d):
                for f in fs_:
                    n += os.stat(os.path.join(root, f), follow_symlinks=False).st_blocks
        return n
    t0, last, same = time.time(), None, 0
    while time.time() - t0 < 300 and same < 2:
        os.sync()
        now = total()
        same = same + 1 if now == last else 0
        last = now
        if same < 2:
            time.sleep(5)
    return round(time.time() - t0)


def control_tree(T):
    c = os.environ.get("SK_STATUS_CONTROL")
    if c:
        return c
    try:
        d = T + "/ctl"
        os.makedirs(d)
        a = subprocess.run(["git", "-C", R, "archive", BASE, "skd"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           check=True).stdout
        subprocess.run(["tar", "-x", "-C", d], input=a, check=True)
        return d
    except Exception:
        return None


def main():
    N = int(os.environ.get("SK_STATUS_LINES") or 600000)
    T = tempfile.mkdtemp(prefix="stfast.")
    try:
        t = time.time()
        made = make(T, N)
        made_at = time.time()
        waited = settle(T)
        print("the store's block counts settled in %d s" % waited)
        print("diary: %d lines, %.0f MB, %d kept copies in the store (%.0f s to make)"
              % (N, os.path.getsize(T + "/journal.jsonl") / 1e6, made, time.time() - t))
        ctl = control_tree(T)
        trees = ([("main " + BASE, ctl)] if ctl else []) + [("this", R)]
        got = {}
        for label, tree in trees:
            if time.time() - made_at < 65:   # both trees, control too: every copy older than OBJ_SETTLE, as a store
                time.sleep(65 - (time.time() - made_at))   # mostly is
            J = T + "/j-" + label.split()[0]
            os.makedirs(J + "/packs")
            shutil.copyfile(T + "/journal.jsonl", J + "/journal.jsonl")
            a = run_life(tree, T, J, "A")
            b = run_life(tree, T, J, "B")
            if a is None or b is None:
                check("%s: both lives ran" % label, False)
                continue
            got[label] = dict(a, **{"s5": b["s5"], "rss_b": b["rss_mb"]})
            g = got[label]
            print("%s: status s1 %.3f s, s2 %.3f s, s3 %.3f s, s4 %.3f s, after a restart s5 %.3f s; index ready in %s s"
                  " (events thread longest held %s s); peak RSS %s MB / %s MB"
                  % (label, g["s1"][0], g["s2"][0], g["s3"][0], g["s4"][0], g["s5"][0], g.get("warm_s", "-"),
                     g.get("main_gap_s", "-"), g["rss_mb"], g["rss_b"]))
        me = got.get("this")
        if me:
            for k, what in (("s1", "status"), ("s2", "status after new lines"), ("s3", "status with half a line at "
                            "the end"), ("s4", "status after a line written after half a line"),
                            ("s5", "status after a restart")):
                check("fast: %s under %.0f s at %d lines" % (what, LIMIT, N), me[k][0] < LIMIT, "%.3f s" % me[k][0])
            check("restart: the same status after a restart", me["s5"][1] == me["s4"][1])
            if "main_gap_s" in me:
                check("start: the events thread never held while the index read the diary", me["main_gap_s"] < 0.2,
                      "longest %.3f s, index ready in %.1f s" % (me["main_gap_s"], me["warm_s"]))
            check("content: status names the kept copies", '"things": 0' not in me["s1"][1]
                  and '"noroom"' in me["s1"][1] and '"low": [{' in me["s1"][1], me["s1"][1][:300])
            o = got.get("main " + BASE)
            if o is None:
                print("skip same-as-main: no control tree (no .git and no SK_STATUS_CONTROL)")
            else:
                for k in ("s1", "s2", "s3", "s4", "s5"):
                    x, y = json.loads(me[k][1]), json.loads(o[k][1])
                    same = control_part(x, y) == y
                    detail = ""
                    if not same:
                        detail = "differs at " + ", ".join(sorted(q for q in y if control_part(x.get(q), y[q]) != y[q]))
                    newer = sorted(set(x) - set(y))
                    check("same: %s as main %s on every field it emits" % (k, BASE), same,
                          detail or ("fields newer than the control, not compared: " + ", ".join(newer) if newer else ""))
    finally:
        shutil.rmtree(T, ignore_errors=True)
    print("FAILS: %d" % len(fails) if fails else "all ok")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--life":
        life(*sys.argv[2:6])
    else:
        main()
