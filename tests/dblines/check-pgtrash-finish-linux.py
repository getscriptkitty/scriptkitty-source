#!/usr/bin/env python3
"""Linux engine: a database go-back stopped half-way is finished only when asked.

A go-back that puts a database back whole writes its steps first (PUTBACK).  If it is killed half-way, the
housekeeping (tend, once a minute) used to finish it by itself: it renamed databases and cut off the programs
connected to them, with nobody having asked.  Now tend only says that one waits (`putback_stuck`, which `sk status`
shows), and `sudo sk back --finish` (pgtrash finish) or the next go-back finishes it.

f1  tend leaves it alone: no database renamed, the steps kept, and putback_stuck names `sudo sk back --finish`
f2  pgtrash finish() finishes it: the database has its own name again, the steps are gone, it says what it found
f3  a go-back that is still at work (its process is alive): tend says nothing and renames nothing
f3b its pid now belongs to a later program started after it (a reused pid, even one named pgtrash): tend still says
    one waits
f4  finish() while a go-back holds the folder: refused in words, nothing renamed
f5  `pgtrash finish` on the command line prints the JSON
f6  sk: `sk back --finish` asks {"cmd": "back", "finish": true}; `sk back` alone still asks "Go back to when?";
    `sk back 1h --finish` is refused
f7  the service: back+finish from an ordinary user is denied; from root it is handed to adapters.db_finish()
f8  adapters.db_finish(): says what was done and drops putback_stuck; a pgtrash refusal comes back as plain words

Runs on the Pi, no VM, no root, no PostgreSQL.  REAL: skd/pgtrash.py (tend, finish, _mend_putback, _putback_waiting,
main), skd/cli.py (build_parser, cmd_back), skd/daemon.py (request), skd/adapters.py (db_finish).
STAND-IN: psql (a small catalog of database names), the server being up, systemctl, the base copies, euid 0.
CONTROL: on main before this commit f1, f2, f3, f4, f5, f6, f7 and f8 fail (tend renames at once; there is no finish).
"""
import contextlib, fcntl, io, json, os, re, subprocess, sys, tempfile, threading, time, shutil, types

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import pgtrash as pg

fails, NOK = [], [0]


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    (NOK.__setitem__(0, NOK[0] + 1) if ok else fails.append(name))


W = tempfile.mkdtemp(prefix="pgfin.")
pg.MAIN = W + "/main"
os.makedirs(pg.MAIN)
pg.META = pg.MAIN + "/meta.json"
pg.PUTBACK = pg.MAIN + "/putback.json"
pg.SAVED = pg.MAIN + "/undo-saved"
pg.NAMES = pg.MAIN + "/relnames.json"
os.geteuid = lambda: 0

DBS = {}          # name -> allows connections
SQL = []


def fake_psql(sql, db="postgres", host=None, port=None, what="a database query", fs="|"):
    SQL.append(sql)
    m = re.match(r"select count\(\*\) from pg_database where datname = '((?:[^']|'')*)'$", sql)
    if m:
        return "1" if m.group(1).replace("''", "'") in DBS else "0"
    m = re.match(r'alter database "((?:[^"]|"")*)" rename to "((?:[^"]|"")*)"$', sql)
    if m:
        old, new = m.group(1), m.group(2)
        if old not in DBS:
            raise pg.PgTrashError("database %s does not exist" % old)
        DBS[new] = DBS.pop(old)
        return ""
    m = re.match(r'alter database "((?:[^"]|"")*)" allow_connections (true|false)$', sql)
    if m:
        if m.group(1) in DBS:
            DBS[m.group(1)] = m.group(2) == "true"
        return ""
    if sql.startswith("select count(*) from pg_stat_activity"):
        return "0"
    return ""


class Done:
    stdout, stderr, returncode = "inactive\n", "", 3


pg.psql = fake_psql
pg._server_up = lambda: True
pg.sh = lambda *a, **k: Done()
pg._gens = lambda meta=None, root=None: [{"t1": time.time(), "t0": time.time() - 60}]
pg._gap_now = lambda meta=None: None
pg._note_dbs = lambda: None
pg._prune = lambda meta, horizon, did: None
pg._slot_there = lambda: False
pg._chown_pg = lambda path: None
pg.held_view = lambda meta=None: {}


def stopped_half_way(pid=999999, start=None):
    """What a go-back leaves when it is killed after setting the user's database aside and before making it again."""
    DBS.clear()
    DBS["shop__sk_was_1"] = False
    mark = {"db": "shop", "was": "shop__sk_was_1", "ts": None, "step": "aside", "pid": pid}
    if start is not None:
        mark["start"] = start
    with open(pg.PUTBACK, "w") as f:
        json.dump(mark, f)
    del SQL[:]


def renames():
    return [s for s in SQL if " rename to " in s]


# f1: tend leaves it alone
stopped_half_way()
try:
    out = pg.tend()
except Exception as e:
    out = {"err": "%s: %s" % (type(e).__name__, e)}
check("f1_tend_renames_nothing: the housekeeping gives no database another name",
      not renames() and "shop__sk_was_1" in DBS and "shop" not in DBS, "renames %s dbs %s" % (renames(), sorted(DBS)))
check("f1_steps_kept: the steps of the stopped go-back are still there", os.path.exists(pg.PUTBACK))
check("f1_said: putback_stuck says one waits and names sudo sk back --finish",
      "sudo sk back --finish" in str(out.get("putback_stuck") or "") and "shop" in str(out.get("putback_stuck") or ""),
      "%r" % (out.get("putback_stuck") or out.get("err"),))

# f2: finish() finishes it
try:
    r = pg.finish()
except Exception as e:
    r = {"err": "%s: %s" % (type(e).__name__, e)}
check("f2_finish_names_it_again: finish() gives the database its own name again, open to programs",
      DBS.get("shop") is True and "shop__sk_was_1" not in DBS, "dbs %s r %s" % (DBS, r.get("err")))
check("f2_steps_gone: the steps are gone", not os.path.exists(pg.PUTBACK))
check("f2_says_what: it says what it found", r.get("had") is True and any("own name again" in x for x in r.get("did") or []),
      "%r" % (r,))
r2 = None
try:
    r2 = pg.finish()
except Exception as e:
    r2 = {"err": "%s: %s" % (type(e).__name__, e)}
check("f2_nothing_after: finish() again finds nothing waiting", r2 == {"did": [], "had": False}, "%r" % (r2,))
try:
    out = pg.tend()
except Exception as e:
    out = {"err": str(e)}
check("f2_status_quiet: and the housekeeping then says nothing", not out.get("putback_stuck"), "%r" % (out.get("putback_stuck"),))

# f3: a go-back still at work
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "pgtrash-stand-in"])
try:
    stopped_half_way(pid=child.pid)
    try:
        out = pg.tend()
    except Exception as e:
        out = {"err": str(e)}
    check("f3_running_left_alone: while that go-back is alive tend says nothing and renames nothing",
          not out.get("putback_stuck") and not renames() and "shop__sk_was_1" in DBS,
          "said %r renames %s" % (out.get("putback_stuck"), renames()))
    started = pg._proc_start(child.pid)
    stopped_half_way(pid=child.pid, start=started)
    try:
        out = pg.tend()
    except Exception as e:
        out = {"err": str(e)}
    check("f3_same_start_left_alone: steps that name the live go-back's own start time: tend says nothing",
          started is not None and not out.get("putback_stuck") and not renames(), "start %r said %r" % (started, out.get("putback_stuck")))
    stopped_half_way(pid=child.pid, start=(started or 0) - 1)
    try:
        out = pg.tend()
    except Exception as e:
        out = {"err": str(e)}
    check("f3b_reused_pid_said: the pid now belongs to a later program, even one named pgtrash: tend says one waits",
          "sudo sk back --finish" in str(out.get("putback_stuck") or "") and not renames() and "shop__sk_was_1" in DBS,
          "said %r renames %s" % (out.get("putback_stuck") or out.get("err"), renames()))
finally:
    child.kill()
    child.wait()

# f4: finish() while a go-back holds the folder (a reader's shared lock, as `pgtrash undo` holds it)
stopped_half_way()
fd = os.open(pg.MAIN, os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_SH)
try:
    try:
        pg.finish()
        msg = "no refusal"
    except pg.PgTrashError as e:
        msg = str(e)
    except Exception as e:
        msg = "%s: %s" % (type(e).__name__, e)
finally:
    os.close(fd)
check("f4_busy_refused: finish() while a go-back runs is refused in words, nothing renamed",
      "running right now" in msg and "sudo sk back --finish" in msg and not renames() and os.path.exists(pg.PUTBACK),
      "%r renames %s" % (msg, renames()))

# f5: the command line
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        rc = pg.main(["finish"])
except SystemExit as e:
    rc = "exit %s" % e.code
js = None
for ln in buf.getvalue().splitlines():
    try:
        js = json.loads(ln)
    except ValueError:
        pass
check("f5_cli_json: `pgtrash finish` prints its JSON and ends 0",
      rc == 0 and isinstance(js, dict) and js.get("had") is True and DBS.get("shop") is True,
      "rc %s out %r" % (rc, buf.getvalue()[-200:]))

# f6: sk
import cli
asked = []
cli.ask = lambda ctx, req, timeout=600.0: (asked.append(req), {"ok": True, "say": "finished it"})[1]
P = cli.build_parser()


def sk(argv):
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            a = P.parse_args(argv)
            return cli.cmd_back(cli.Ctx(False), a), out.getvalue()
    except cli.Stop as e:
        return "stop %s: %s" % (e.code, e.message), out.getvalue()
    except BaseException as e:
        return "%s: %s" % (type(e).__name__, e), out.getvalue()


rc, txt = sk(["back", "--finish"])
check("f6_sk_finish_asks: sk back --finish asks the service to finish, and says its answer",
      rc == 0 and asked == [{"cmd": "back", "finish": True}] and "finished it" in txt, "rc %r asked %s out %r" % (rc, asked, txt))
del asked[:]
rc, txt = sk(["back"])
check("f6_sk_back_alone: sk back with no time still asks \"Go back to when?\"",
      isinstance(rc, str) and "Go back to when?" in rc and not asked, "%r" % (rc,))
rc, txt = sk(["back", "1h", "--finish"])
check("f6_sk_finish_alone: sk back 1h --finish is refused, nothing asked",
      isinstance(rc, str) and rc.startswith("stop 2") and "--finish" in rc and not asked, "%r" % (rc,))

# f7: the service
import daemon
daemon.S = daemon.State()
stub = types.SimpleNamespace(db_ready=lambda: True, db_finish=lambda: {"ok": True, "finished": ["x"], "say": "stub said"})
daemon.adapters = stub


def req(uid):
    box = []
    t = threading.Thread(target=lambda: box.append(daemon.request({"cmd": "back", "finish": True}, uid, [uid])),
                         daemon=True)
    t.start()
    t.join(10)
    return box[0] if box else "no answer in 10 s"


try:
    r_user = req(1000)
except Exception as e:
    r_user = "%s: %s" % (type(e).__name__, e)
check("f7_user_denied: an ordinary user's back+finish is denied", isinstance(r_user, dict) and r_user.get("denied") is True,
      "%r" % (r_user,))
try:
    r_root = req(0)
except Exception as e:
    r_root = "%s: %s" % (type(e).__name__, e)
check("f7_root_finishes: root's back+finish goes to adapters.db_finish()",
      isinstance(r_root, dict) and r_root.get("say") == "stub said", "%r" % (r_root,))

# f8: adapters.db_finish()
import adapters
adapters._L = lambda msg: None
with adapters._db_state_lock:
    adapters._db_state["putback_stuck"] = "one waits"
adapters._run = lambda argv, timeout=20, input=None: (0, json.dumps({"did": ["Database shop has its own name again."],
                                                                     "had": True}) + "\n", "")
try:
    a1 = adapters.db_finish()
except Exception as e:
    a1 = "%s: %s" % (type(e).__name__, e)
check("f8_done_said: db_finish says what was done and drops putback_stuck",
      isinstance(a1, dict) and a1.get("ok") and a1.get("finished") == ["Database shop has its own name again."]
      and "putback_stuck" not in adapters._db_state, "%r" % (a1,))
adapters._run = lambda argv, timeout=20, input=None: (1, "", "pgtrash: A go-back of the databases is running right now. "
                                                              "Run this again when it has ended: sudo sk back --finish\n")
try:
    a2 = adapters.db_finish()
except Exception as e:
    a2 = "%s: %s" % (type(e).__name__, e)
check("f8_refusal_words: a pgtrash refusal comes back as its plain words",
      isinstance(a2, dict) and a2.get("ok") is False and str(a2.get("say", "")).startswith("A go-back of the databases"),
      "%r" % (a2,))

shutil.rmtree(W, ignore_errors=True)
print("%d ok, %d FAIL" % (NOK[0], len(fails)))
sys.exit(1 if fails else 0)
