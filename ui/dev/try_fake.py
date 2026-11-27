#!/usr/bin/env python3
"""Self-check for fake_engine.py: wreck scenario walk-through, then load every scenario."""
import json, os, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fake_engine.py")


def start(sock, scn, delay="0.05"):
    p = subprocess.Popen([sys.executable, FAKE, "--sock", sock, "--scenario", scn, "--delay", delay])
    for _ in range(100):
        if os.path.exists(sock):
            return p
        time.sleep(0.05)
    p.kill()
    raise RuntimeError("fake engine did not start")


def ask(sock, req, raw=False):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(sock)
    s.sendall(req if raw else (json.dumps(req) + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        c = s.recv(65536)
        if not c:
            break
        buf += c
    s.close()
    return json.loads(buf)


def stop(p, sock):
    p.terminate()
    p.wait(5)
    return not os.path.exists(sock)


def main():
    res = []

    def check(name, ok, info=""):
        res.append(ok)
        print("%s  %s  %s" % ("PASS" if ok else "FAIL", name, info))

    tmp = tempfile.mkdtemp(prefix="fakeeng-")
    sock = os.path.join(tmp, "e.sock")
    p = start(sock, os.path.join(HERE, "scenarios", "wreck"))
    try:
        now = time.time()
        st = ask(sock, {"cmd": "status"})
        check("status", st["ok"] and st["watching"] and st["keep_hours"] == 24 and abs(st["oldest"] - (now - 80000)) < 30
              and len(st["filesystems"]) == 2 and st["held"] == [], "oldest %.0fs ago" % (now - st["oldest"]))
        l1 = ask(sock, {"cmd": "list", "all": False})
        ids1 = [g["id"] for g in l1["groups"]]
        check("list all=false", ids1 == [1060, 1305, 1360, 1410, 1460, 1510], str(ids1))
        l2 = ask(sock, {"cmd": "list", "all": True})
        ids2 = [g["id"] for g in l2["groups"]]
        check("list all=true", ids2 == [1012, 1060, 1305, 1360, 1410, 1460, 1510, 1530], str(ids2))
        l3 = ask(sock, {"cmd": "list", "all": True, "limit": 3, "since": now - 12000})
        check("list limit+since", [g["id"] for g in l3["groups"]] == [1460, 1510, 1530], str([g["id"] for g in l3["groups"]]))
        sh = ask(sock, {"cmd": "show", "id": 1060})
        check("show 1060", sh["ok"] and sh["summary"]["n"] == 243 and 8 <= len(sh["entries"]) <= 12, "%d entries" % len(sh["entries"]))
        check("show unknown", ask(sock, {"cmd": "show", "id": 5}) == {"ok": False, "say": "There is no change with that number."})
        u = ask(sock, {"cmd": "undo", "id": 1060})
        check("undo b", u["ok"] and u["restored"] == 212 and u["mark"] == 1900, "restored %s" % u.get("restored"))
        l4 = ask(sock, {"cmd": "list", "all": True})["groups"]
        b = [g for g in l4 if g["id"] == 1060][0]
        new = l4[-1]
        check("list after undo", b["undone"] and len(l4) == 9 and new["by_sk"] and new["id"] == 1540
              and new["counts"] == {"create": 212} and new["who"]["argv"] == ["sk", "undo", "1060"], "new id %s" % new["id"])
        u2 = ask(sock, {"cmd": "undo", "id": 1060})
        check("undo b again refused", u2 == {"ok": False, "say": "That one was already undone."})
        ul = ask(sock, {"cmd": "undo", "last": True})
        check("undo last (f, partial)", ul["ok"] is False and ul["restored"] == 3, "mark %s" % ul.get("mark"))
        check("back without time", ask(sock, {"cmd": "back"}) == {"ok": False, "say": "Go back to when?"})
        bk = ask(sock, {"cmd": "back", "t": now - 23000})
        l5 = ask(sock, {"cmd": "list", "all": True})["groups"]
        marked = [g["id"] for g in l5 if g["undone"]]
        check("back t", bk["ok"] and bk["restored"] == 220 and 1360 in marked and 1305 in marked and 1012 not in marked, "undone: %s" % marked)
        check("unknown cmd", ask(sock, {"cmd": "frobnicate"}) == {"ok": False, "say": "ScriptKitty does not know that request."})
        check("garbage", ask(sock, b"this is not json\n", raw=True) == {"ok": False, "say": "That did not work."})
        check("keep read / set", ask(sock, {"cmd": "keep"}) == {"ok": True, "keep_hours": 24.0}
              and ask(sock, {"cmd": "keep", "hours": 3})["denied"] is True)
        m1, m2 = ask(sock, {"cmd": "mark"}), ask(sock, {"cmd": "mark"})
        check("mark counter", m1["mark"] == 9000 and m2["mark"] == 9001 and ask(sock, {"cmd": "wait"})["caught_up"])
    finally:
        check("socket removed on SIGTERM", stop(p, sock))

    for name in sorted(os.listdir(os.path.join(HERE, "scenarios"))):
        d = os.path.join(HERE, "scenarios", name)
        if not os.path.isdir(d):
            continue
        sock = os.path.join(tmp, name + ".sock")
        p = start(sock, d)
        try:
            st = ask(sock, {"cmd": "status"})
            lst = ask(sock, {"cmd": "list", "all": True})
            check("scenario %s loads" % name, st["ok"] and "ok" in lst,
                  "watching=%s scanning=%s list ok=%s groups=%s" % (st["watching"], st["scanning"], lst["ok"], len(lst.get("groups", []))))
        finally:
            stop(p, sock)
    print("ALL PASS" if all(res) else "SOME FAILED")
    return 0 if all(res) else 1


sys.exit(main())
