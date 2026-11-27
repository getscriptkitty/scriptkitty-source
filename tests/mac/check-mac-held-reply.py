#!/usr/bin/env python3
"""Mac engine: the go-back's reply agrees with its preview about a place that already holds its bytes (round 8).

Found on a real Linux (VM 119, 23 Nov 2026): the preview said "already as it was: log.txt (...)" and the go-back said "Put
back 8 files", counting it.  The Mac preview has the same test (dry_back: same size and SHA-256 as the kept link or copy ->
"already as it was", "settings put back" or "bytes already as they were") and its go-back said "put back: d.txt (from the
kept link)" and "2 put back, 0 left, ...", and the window "Put back 2 files".
Now: "already as it was: d.txt (from the kept link, written again from it...: it already held those bytes)", "1 put back,
1 already held those bytes, 0 left, ...", and the window's "Put back 1 file ...; 1 file already held those bytes."
(reply key `held`).
DECIDED, with the evidence below: the go-back still writes such a place again (behaviour unchanged).  From the kept link
that write makes a new file with the kept file's owner, permissions and modified time: link_perm_round2's d.txt holds its
bytes at 0600 and after the go-back it is 0644, as the preview's settings line said.  Skipping it would leave 0600.
The settings line (task 2 of round 8): a place that holds its bytes and whose permissions change is "settings put back:
...", never "already as it was ... go from" (the same on the parent: the Mac already said it so).

REAL: skd/mac.py (Engine, dry_back, say_dry, _back_core, Control._do_undo over its socket), ui/words.py report.
STAND-IN: tests/mac/check-mac-inplace-copies.py's World (clones as full copies) for the terminal, tests/mac/check-mac-ui.py's
World (FakePlatform) for the window.
CONTROL: the parent ff5c05f fails cli_counts_apart (both cases), reply_settings_line and window_counts_apart, and passes the rest
(tests/held-reply-control-20261123.txt)."""
import hashlib, importlib.util, io, os, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ic = load("check_mac_inplace", "check-mac-inplace-copies.py")
mac = ic.mac
ok_n, fail_n = [0], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    (ok_n if ok else fail_n)[0] += 1


def state(p):
    st = os.stat(p)
    return {"perm": "%04o" % (st.st_mode & 0o7777), "sha": hashlib.sha256(open(p, "rb").read()).hexdigest()}


def cli_case(case):
    w = ic.World()
    p = w.path("d.txt")
    w.write("d.txt", "d.txt " * 300)
    os.chmod(p, 0o644)
    w.write("other.txt", "other " * 50)
    w.eng.walk_all()
    at_t = state(p)
    w.adv(10)
    mk, _ = w.eng.mark()
    w.adv(5)
    if case == "link_perm_round2":
        os.rename(p, w.path("e.txt"))
        w.ev("d.txt", "e.txt")
        w.adv(5)
        w.back("m%d" % mk)                      # the first go-back: d.txt made again from its kept link
        w.ev("d.txt", "e.txt")
        w.adv(5)
        os.chmod(p, 0o600)
        w.ev("d.txt")
    else:                                       # link_same_file: moved away and back, the same file as its kept link
        os.rename(p, w.path("e.txt"))
        w.ev("d.txt", "e.txt")
        os.rename(w.path("e.txt"), p)
        w.ev("d.txt", "e.txt")
    os.unlink(w.path("other.txt"))
    w.ev("other.txt")
    w.adv(30)
    out = io.StringIO()
    mac.run_back(w.eng, "m%d" % mk, out, dry=True)
    dry = out.getvalue()
    print("---- %s: sudo sk back m%d --dry-run" % (case, mk))
    print("\n".join(ln.replace(w.home + "/", "") for ln in dry.splitlines() if "--as-tried" not in ln))
    before = state(p)
    rc, outb = w.back("m%d" % mk)
    after = state(p)
    print("---- %s: sudo sk back m%d (rc %s)" % (case, mk, rc))
    print("\n".join(ln.replace(w.home + "/", "") for ln in outb.splitlines()[:8]))
    dl = [x for x in dry.splitlines() if x.split(": ", 1)[-1].startswith(p + " ")]
    bl = [x for x in outb.splitlines() if x.split(": ", 1)[-1].startswith(p + " ")]
    count = next((x for x in outb.splitlines() if " put back" in x and " left, " in x), "")
    check("%s.cli_counts_apart: d.txt (the preview: it already holds its bytes) is said \"already as it was ... it already held "
          "those bytes\" and counted apart: \"1 put back, 1 already held those bytes, 0 left\"" % case,
          len(dl) == 1 and dl[0].startswith(("already as it was: ", "settings put back: ")) and len(bl) == 1
          and bl[0].startswith(("already as it was: ", "settings put back: ")) and "it already held those bytes" in bl[0]
          and count.startswith("1 put back, 1 already held those bytes, ") and ", 0 could not be put back." in count,
          "%s | %s" % (bl[0].replace(w.home + "/", "") if bl else bl, count))
    check("%s.bytes_kept: d.txt holds its SHA-256 at the bookmark; other.txt is back" % case,
          after["sha"] == at_t["sha"] and os.path.exists(w.path("other.txt")), "")
    if case == "link_perm_round2":
        check("%s.settings_line: the preview says it as a settings line, \"settings put back: ... its permissions go from 0600 "
              "to 0644\", never \"already as it was\"" % case, len(dl) == 1 and dl[0].startswith("settings put back: ")
              and "its permissions go from 0600 to 0644" in dl[0], "%s" % dl)
        check("%s.reply_settings_line: the go-back's own line for it says the same: \"settings put back: d.txt (from the kept "
              "link, written again ...: it already held those bytes, its permissions go from 0600 to 0644)\"" % case,
              len(bl) == 1 and bl[0].startswith("settings put back: ") and "it already held those bytes, its permissions go "
              "from 0600 to 0644" in bl[0], "%s" % [x.replace(w.home + "/", "") for x in bl])
        check("%s.evidence_perm: d.txt held its bytes at %s; the go-back's write (a new file from the kept link) made it %s, as "
              "at the bookmark (%s): skipping it would leave %s" % (case, before["perm"], after["perm"], at_t["perm"], before["perm"]),
              before["perm"] == "0600" and after["perm"] == at_t["perm"] == "0644", "")
    else:
        check("%s.already_line: the preview says \"already as it was\" with no \"go from\"" % case,
              len(dl) == 1 and dl[0].startswith("already as it was: ") and " go from " not in dl[0], "")


def window_case():
    ui = load("check_mac_ui", "check-mac-ui.py")
    w = ui.World()
    a1, a2 = os.path.join(w.alice, "a1.txt"), os.path.join(w.alice, "a2.txt")
    w.write(a1, "alice one " * 20)
    w.write(a2, "alice two " * 20)
    w.walk()
    w.p.clock += 60
    os.rename(a1, a1 + ".x")
    w.eng.reconcile_paths([a1, a1 + ".x"])
    w.p.clock += 5
    os.rename(a1 + ".x", a1)
    w.eng.reconcile_paths([a1, a1 + ".x"])
    w.gone(a2)
    w.p.clock += 600
    w.up()
    t = w.p.now() - 100000
    d = w.ask(ui.ALICE, {"cmd": "back", "t": t, "dry": True})
    m = w.ask(ui.ALICE, {"cmd": "mark"})
    req = {"cmd": "back", "t": t}
    r = w.ask(ui.ALICE, req)
    rep = ui.words.report(r, "back", before_mark=m.get("mark"), request=req)
    head = (rep.get("head") or {}).get("text", "")
    same = [x["path"] for x in d.get("plan") or [] if x.get("same")]
    print("---- window: preview rows %s\n     answer %r (restored %s, held %s)" % (
        [(os.path.basename(x["path"]), "same" if x.get("same") else x.get("after")) for x in d.get("plan") or []],
        head, r.get("restored"), r.get("held")))
    check("window_counts_apart: a1.txt (moved away and back; the preview: as it is) is counted apart in the window's answer: "
          "\"Put back 1 file ...; 1 file already held those bytes.\" (`restored` 1, `held` 1)",
          same == [a1] and r.get("restored") == 1 and r.get("held") == 1 and head.startswith("Put back 1 file")
          and head.endswith("; 1 file already held those bytes."), head)
    if w.srv is not None and hasattr(w.srv, "shutdown"):
        try:
            w.srv.shutdown()
        except Exception:
            pass


for c in ("link_perm_round2", "link_same_file"):
    cli_case(c)
window_case()
print("%d ok, %d FAIL" % (ok_n[0], fail_n[0]))
sys.exit(1 if fail_n[0] else 0)
