# sk back @TIME (or an ISO date) ahead of the clock is refused in plain words, exit 2, before the service is asked
# (break test sk-break-1126 XB1B: the clock set back 2 h after the moment, then "Put nothing back", exit 0).
# REAL: skd/cli.py parse_time and cmd_back.  STAND-IN: none for the parse; for cmd_back, ask() is replaced so the test
# can see the service was never asked.  NOT RUN here: a machine whose clock was really moved back (that is XB1B on VM 115).
import sys, os, time, datetime as dt, argparse
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import cli as K
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, extra), flush=True)
def stop_of(s):
    try:
        return None, K.parse_time(s)
    except K.Stop as e:
        return e, None
now = time.time()
e, _ = stop_of("@%.3f" % (now + 7200))
chk("XB1B: @time two hours ahead of the clock: refused, exit 2, says the clock and points at a bookmark",
    e is not None and e.code == 2 and "ahead of this computer's clock" in e.message and "bookmark" in e.message
    and "Nothing was changed" in e.message, e and e.message)
e, _ = stop_of((dt.datetime.now() + dt.timedelta(hours=3)).replace(microsecond=0).isoformat())
chk("an ISO date and time ahead of the clock: refused the same way", e is not None and e.code == 2 and "ahead" in e.message, e and e.message)
e, v = stop_of("@%.3f" % (now - 60))
chk("CONTROL: @time a minute ago is taken as typed", e is None and v[0] == "t" and abs(v[1] - (now - 60)) < 0.01, str(v))
e, v = stop_of("@%.3f" % (now + 2))
chk("CONTROL: two seconds ahead (inside the slack for clocks a little apart) is taken", e is None and v[0] == "t", str(v))
e, v = stop_of("23:59:59")
chk("CONTROL: a clock time later than now today still means yesterday, as before", e is None and v[1] <= now, str(v))
e, v = stop_of("10m")
chk("CONTROL: 10m and m12 are unchanged", e is None and abs(v[1] - (now - 600)) < 2 and stop_of("m12")[1] == ("mark", 12), str(v))
asked = []
K.ask = lambda ctx, req, timeout=600.0: asked.append(req) or {"ok": True}
try:
    K.cmd_back(argparse.Namespace(json=False), argparse.Namespace(time="@%.3f" % (now + 7200), only=None, dry_run=False, as_tried=None))
    rc = None
except K.Stop as e:
    rc = e.code
chk("cmd_back with a time ahead: stops with exit 2 and never asks the service", rc == 2 and not asked, "rc=%s asked=%s" % (rc, asked))
print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
