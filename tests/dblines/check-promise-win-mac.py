#!/usr/bin/env python3
"""Windows and Mac engines: red-team finding 3 (the made-up go-back promise) and finding 6 (the socket), checked by
behaviour only, so it can gate any fix (the way 19faca6 shut them on Linux: tests/dblines/check-redteam-linux.py).

Finding 3 (the red-team report of 27 Nov): a go-back request may carry its preview's "promise".  On main
19faca6 it is base64 of zlib JSON with no signature (skd/win.py promise_token 4711, promise_read 4729, read by the
window's press at 4624; skd/mac.py promise_token 2022, promise_read 2040, read by the socket's press at 4084), and the
service (SYSTEM on Windows, root on a Mac) measures every place the promise names after the go-back (win.py
promise_measure 4750, mac.py 2061, both by name and as the service) and says what is there and the first 12 hex digits
of its SHA-256.  A person can write one by hand naming another person's file.
Finding 6, Mac only: the socket read (skd/mac.py Control._one 4102, timeout 4104) is cut at MAX_REQ (64 KB) on main, but each read
waits up to 10 s with no limit on the whole request, and the one cap of 64 open requests (accept_loop 4163) counts every
user together, root too: one user holding silent connections locks out everyone else.  Windows has no socket for
people: an ask is a file of at most ASK_MAX bytes (win.py 193, _read_ask 4280), read in one go, and floods are dropped.

Checks (each [control fails] check fails on main 19faca6):
 w3_/m3_forged_unsigned   another person writes a promise by hand naming the first one's secret: nothing of it is told
                          (no SHA-256 digits, no name) and the reply carries `promise_unchecked`.
 w3_bad_signature         a promise in a signed shape with a made-up signature: the same.
 w3_/m3_other_..._preview the first person's real preview, carried in the second person's go-back: nothing about the
                          first person's places, and `promise_unchecked`.
 w3_/m3_tampered_preview  a person's own real preview with one letter changed: `promise_unchecked`, no `differs`.
 w3_/m3_own_preview_works a person's own real preview in their own go-back still names the file that changed after
                          it (the feature is not just switched off).  Holds on main too.
 w3_/m3_cli_unchanged     the administrator's / root's `sk back --dry-run` promise still reads in a second process, as a
                          second `sk back --as-tried` needs.  Holds on main too.
 m6_other_users_not_locked_out  one user holds 70 silent connections; another user's and root's status are answered.
 m6_whole_request_time    a request dripped one byte every 0.3 s is cut (answered or closed) within 45 s.
 m6_size_cap              a request past MAX_REQ is refused as too big.  Holds on main too.

Runs on the Pi, no VM, no root, about a minute.  REAL: skd/win.py (Views.back_ask, Cli.back_to), skd/mac.py (Control and
its socket, run_back).  STAND-IN: the harnesses of tests/win/check-win-ui.py and tests/mac/check-mac-ui.py (a temp
folder as the disk, made-up SIDs and uids; the second person's process is the same Pi user).
NOT covered here, by construction: "measured only where the person could look by hand".  On the Pi every file belongs to
the one user running the check and nothing runs as SYSTEM or root, so main's measuring leaks nothing a Pi user could not
read.  That part is proven only on a real Windows (two local accounts, VM 121) and by a code read on a Mac.  A fix that
measures as the caller must also make tests/mac/check-mac-ui.py's fake say who owns its files (its people are made-up
uids over files of this process), or m3_own_preview_works and check-mac-preview-promise fail for that reason alone.
CONTROL: copy this tree, put main 19faca6's skd/win.py and skd/mac.py in the copy, run this file there.
"""
import base64, hashlib, importlib.util, json, os, socket, stat, sys, tempfile, threading, time, zlib

sys.dont_write_bytecode = True
R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def forged(t, places, u=0):
    """A promise made by hand, the way finding 3 made one: base64 of zlib JSON, no signature."""
    raw = json.dumps({"v": 1, "t": float(t), "only": None, "u": u, "p": places}, separators=(",", ":"), sort_keys=True)
    return "p1." + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip("=")


def sha12(b):
    return hashlib.sha256(b).hexdigest()[:12]


# =============================================================================================== Windows
wui = load("check_win_ui", os.path.join(R, "tests", "win", "check-win-ui.py"))
win, cw, mk, ev = wui.win, wui.cw, wui.mk, wui.ev
SECRET_A = b"ANNA PRIVATE: bank pin 4417, not Ben's to see\n"


def wworld(name):
    plat, k, v, cli, pa, pb, folder = mk(name)
    docs = os.path.join(pa, "docs")
    P = {n: os.path.join(docs, n) for n in ("a.txt", "c.txt")}
    cw.wr(P["a.txt"], b"A0" * 50)
    cw.wr(P["c.txt"], b"C0" * 30)
    sec = os.path.join(pa, "private", "secret.txt")
    cw.wr(sec, SECRET_A)
    cw.wr(os.path.join(pb, "mine.txt"), b"ben's own")
    k.scan()
    k.tick()
    plat.clock += 120
    T0 = plat.now()
    plat.clock += 60
    os.remove(P["a.txt"])
    os.remove(os.path.join(pb, "mine.txt"))
    ev(plat, k, (win.REMOVED, P["a.txt"]), (win.REMOVED, os.path.join(pb, "mine.txt")))
    v.pump(force=True)
    return plat, k, v, pa, pb, P, sec, T0


def wpress(v, profile, T0, promise, dry=False):
    j = {"cmd": "back", "t": T0}
    if dry:
        j["dry"] = True
    if promise is not None:
        j["promise"] = promise
    return v.back_ask(profile, j)


# w3_forged_unsigned: Ben writes a promise by hand naming Anna's secret, as finding 3 did
plat, k, v, pa, pb, P, sec, T0 = wworld("pw-forged")
rep = wpress(v, pb, T0, forged(T0, {sec: "n", P["c.txt"]: "n"}))
blob = json.dumps(rep)
check("w3_forged_unsigned [control fails]: Ben's hand-made promise naming Anna's secret: nothing of it is told, and the "
      "reply says the go-back was not checked",
      sha12(SECRET_A) not in blob and "secret.txt" not in blob and bool(rep.get("promise_unchecked")),
      "told sha=%s unchecked=%s differs=%s" % (sha12(SECRET_A) in blob, rep.get("promise_unchecked"), rep.get("differs")))

# w3_bad_signature: the signed shape with a made-up signature
rep2 = wpress(v, pb, T0, "p2." + forged(T0, {sec: "n"})[3:] + "." + "0" * 32)
check("w3_bad_signature: the signed shape with a made-up signature is refused as unchecked too",
      sha12(SECRET_A) not in json.dumps(rep2) and bool(rep2.get("promise_unchecked")), "%s" % rep2)

# w3_other_persons_preview: Anna's real preview, carried by Ben
plat, k, v, pa, pb, P, sec, T0 = wworld("pw-other")
pv = wpress(v, pa, T0, None, dry=True)
tok_a = pv.get("promise")
with open(P["c.txt"], "r+b") as f:          # Anna's file changes after her preview: her press would say so
    f.write(b"C2-later")
ev(plat, k, (win.MODIFIED, P["c.txt"]))
v.pump(force=True)
rep = wpress(v, pb, T0, tok_a)
named = [x for x in rep.get("differs") or [] if str(x.get("path", "")).startswith(pa)]
check("w3_other_persons_preview [control fails]: Anna's preview carried in Ben's go-back: nothing about Anna's places, "
      "not checked", bool(tok_a) and not named and bool(rep.get("promise_unchecked")),
      "tok=%s named=%s unchecked=%s" % (str(tok_a)[:12], named, rep.get("promise_unchecked")))

# w3_tampered_preview: Anna's real preview with one letter of its body changed, carried by Anna herself
bad = tok_a[:10] + ("A" if tok_a[10] != "A" else "B") + tok_a[11:] if isinstance(tok_a, str) and len(tok_a) > 11 else tok_a
rep = wpress(v, pa, T0, bad)
check("w3_tampered_preview [control fails]: Anna's own preview with one letter changed is refused as unchecked",
      bad != tok_a and bool(rep.get("promise_unchecked")) and not rep.get("differs"),
      "unchecked=%s differs=%s" % (rep.get("promise_unchecked"), rep.get("differs")))

# w3_own_preview_works: the same preview in Anna's own go-back still names her changed file (the feature is not off)
rep = wpress(v, pa, T0, tok_a)
c_say = [x.get("say") for x in rep.get("differs") or [] if str(x.get("path", "")).endswith("c.txt")]
check("w3_own_preview_works: Anna's own preview in her own go-back still names c.txt, changed after it, and is not "
      "called unchecked", bool(c_say) and "after the preview" in c_say[0] and not rep.get("promise_unchecked"),
      "differs=%s unchecked=%s" % (rep.get("differs"), rep.get("promise_unchecked")))
# w3_cli_unchanged: the administrator's `sk back --dry-run` / `--as-tried` still work across two runs (unsigned p1, read
# only by the CLI), and the window does not take a CLI promise
plat, k, v, pa, pb, P, sec, T0 = wworld("pw-cli")
out = []
win.Cli(k, say=out.append).back_to(T0, dry=True)
tok = next((ln.split("--as-tried ", 1)[1].strip() for ln in out if "--as-tried " in ln), None)
fresh = load("win_again", os.path.join(R, "skd", "win.py"))           # another process: another key
check("w3_cli_unchanged: the administrator's `sk back --dry-run` promise still reads in another process, as a second "
      "`sk back --as-tried` would (holds on main too)", bool(tok) and fresh.promise_read(tok) is not None, str(tok)[:16])

# =============================================================================================== Mac
mui = load("check_mac_ui", os.path.join(R, "tests", "mac", "check-mac-ui.py"))
mac, World, ALICE, BOB = mui.mac, mui.World, mui.ALICE, mui.BOB
SECRET_M = b"ALICE PRIVATE: the merger is Friday\n"


def mworld():
    w = World()
    P = {n: os.path.join(w.alice, n) for n in ("a1.txt", "a2.txt")}
    w.write(P["a1.txt"], "alice one " * 20)
    w.write(P["a2.txt"], "alice two " * 30)
    sec = os.path.join(w.alice, "private", "secret.txt")
    os.makedirs(os.path.dirname(sec))
    with open(sec, "wb") as f:
        f.write(SECRET_M)
    w.write(os.path.join(w.bob, "b1.txt"), "bob one")
    w.walk()
    w.p.clock += 120
    T0 = w.p.now()
    w.gone(P["a2.txt"])
    w.gone(os.path.join(w.bob, "b1.txt"))
    w.p.clock += 600
    w.up()
    return w, P, sec, T0


w, P, sec, T0 = mworld()
rep = w.ask(BOB, {"cmd": "back", "t": T0, "promise": forged(T0, {sec: "n", P["a1.txt"]: "n"})})
blob = json.dumps(rep)
check("m3_forged_unsigned [control fails]: Bob's hand-made promise naming Alice's secret: nothing of it is told, and "
      "the reply says the go-back was not checked",
      sha12(SECRET_M) not in blob and "secret.txt" not in blob and "a1.txt" not in blob and bool(rep.get("promise_unchecked")),
      "told sha=%s unchecked=%s differs=%s" % (sha12(SECRET_M) in blob, rep.get("promise_unchecked"), rep.get("differs")))
w.srv.close()

w, P, sec, T0 = mworld()
pvr = w.ask(ALICE, {"cmd": "back", "t": T0, "dry": True})
tok_a = pvr.get("promise")
w.p.clock += 30
w.write(P["a1.txt"], "made again after the preview")
w.eng.reconcile_paths([P["a1.txt"]])
w.p.clock += 30
rep = w.ask(BOB, {"cmd": "back", "t": T0, "promise": tok_a})
named = [x for x in rep.get("differs") or [] if str(x.get("path", "")).startswith(w.alice)]
check("m3_other_users_preview [control fails]: Alice's preview carried in Bob's go-back: nothing about Alice's places, "
      "not checked", bool(tok_a) and not named and bool(rep.get("promise_unchecked")),
      "tok=%s named=%s unchecked=%s" % (str(tok_a)[:12], named, rep.get("promise_unchecked")))
bad = tok_a[:10] + ("A" if tok_a[10] != "A" else "B") + tok_a[11:] if isinstance(tok_a, str) and len(tok_a) > 11 else tok_a
rep = w.ask(ALICE, {"cmd": "back", "t": T0, "promise": bad})
check("m3_tampered_preview [control fails]: Alice's own preview with one letter changed is refused as unchecked",
      bad != tok_a and bool(rep.get("promise_unchecked")) and not rep.get("differs"),
      "unchecked=%s differs=%s" % (rep.get("promise_unchecked"), rep.get("differs")))
rep = w.ask(ALICE, {"cmd": "back", "t": T0, "promise": tok_a})
a1 = [x.get("say") for x in rep.get("differs") or [] if str(x.get("path", "")).endswith("a1.txt")]
check("m3_own_preview_works: Alice's own preview in her own go-back still names a1.txt, made again after it, and is "
      "not called unchecked", bool(a1) and "after the preview" in a1[0] and not rep.get("promise_unchecked"),
      "differs=%s unchecked=%s" % (rep.get("differs"), rep.get("promise_unchecked")))
w.srv.close()

w, P, sec, T0 = mworld()
w.p.uid = 0
eng = mac.Engine(w.p, w.eng.state_dir, w.eng.roots, w.eng.keep)
import io
out = io.StringIO()
mac.run_back(eng, "%ds" % round(w.p.now() - T0), out, dry=True)
tok = next((ln.split("--as-tried ", 1)[1].strip() for ln in out.getvalue().splitlines() if "--as-tried " in ln), None)
fresh = load("mac_again", os.path.join(R, "skd", "mac.py"))
check("m3_cli_unchanged: root's `sudo sk back --dry-run` promise still reads in another process, as a second `sudo sk "
      "back --as-tried` would (holds on main too)", bool(tok) and fresh.promise_read(tok) is not None, str(tok)[:16])
w.srv.close()


# ---- finding 6 on the Mac socket
def conn_as(w, uid):
    w.p.uid = uid
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(w.sock)
    time.sleep(0.05)                 # the service reads who it is at accept (the fake answers with w.p.uid)
    return s


def answer(s, secs):
    s.settimeout(secs)
    buf = b""
    try:
        while b"\n" not in buf:
            c = s.recv(65536)
            if not c:
                break
            buf += c
    except (socket.timeout, OSError):
        return None
    try:
        return json.loads(buf.split(b"\n", 1)[0]) if buf else None
    except ValueError:
        return None


w, P, sec, T0 = mworld()
held = [conn_as(w, BOB) for _ in range(70)]
t0 = time.monotonic()
w.p.uid = ALICE
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(w.sock)
s.sendall(b'{"cmd":"status"}\n')
got = answer(s, 3.0)
s.close()
w.p.uid = 0
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(w.sock)
s.sendall(b'{"cmd":"status"}\n')
got_root = answer(s, 3.0)
s.close()
check("m6_other_users_not_locked_out [control fails]: Bob holds 70 silent connections; Alice's and root's status are "
      "still answered", isinstance(got, dict) and got.get("ok") is True and isinstance(got_root, dict)
      and got_root.get("ok") is True, "alice=%s root=%s in %.1fs" % (str(got)[:80], str(got_root)[:80], time.monotonic() - t0))
for s in held:
    s.close()
time.sleep(0.3)

DRIP_LIMIT = 45.0     # Linux cuts a request at 30 s (REQ_SECS); any limit under this passes
s = conn_as(w, BOB)
t0, got = time.monotonic(), None
s.settimeout(0.2)
while time.monotonic() - t0 < DRIP_LIMIT and got is None:
    try:
        s.send(b" ")
    except OSError:
        got = "closed"
        break
    try:
        b = s.recv(65536)
        got = json.loads(b.split(b"\n", 1)[0]) if b else "closed"
    except socket.timeout:
        pass
    except (OSError, ValueError):
        got = "closed"
    time.sleep(0.3)
secs = time.monotonic() - t0
s.close()
check("m6_whole_request_time [control fails]: a request dripped one byte every 0.3 s, never ending its line, is cut "
      "within %d s (answered or closed)" % DRIP_LIMIT, got is not None and secs < DRIP_LIMIT,
      "%s after %.1fs" % (str(got)[:120], secs))

s = conn_as(w, BOB)
s.settimeout(5)
try:
    s.sendall(b"x" * (mac.MAX_REQ + 70000))
except OSError:
    pass
got = answer(s, 5.0)
s.close()
check("m6_size_cap: a request past MAX_REQ with no line ending is refused as too big (held on main too)",
      isinstance(got, dict) and got.get("ok") is False and "too big" in str(got.get("say")), "%s" % got)
w.srv.close()

print("%d ok, %d FAIL%s" % (NOK[0], len(fails), (": " + ", ".join(fails)) if fails else ""))
sys.exit(1 if fails else 0)
