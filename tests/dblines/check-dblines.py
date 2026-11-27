#!/usr/bin/env python3
"""Database changes as numbered lines (`sk list`, `sk undo N`).  Runs on the Pi, no VM, no postgres.

What is REAL here: skd/daemon.py (the diary, groups(), summarize(), request(), pick(), run_undo()), skd/adapters.py
(db_sync, db_line_words, db_undo_one, db_back), skd/cli.py (run as a program over a unix socket).
What is a STAND-IN: pgtrash.  adapters.db_changes() (what `pgtrash list` says) and adapters._run() (the pgtrash
process of an undo, which only records its command line and answers with a fixed JSON report).  So this proves the
lines, the numbers, the routing and the exit codes; it does NOT prove that pgtrash puts the rows back (that is
the real run on VM 114, tests/db-cli-20261116b.txt).
Checks printed: db_lines_in_list, db_undo_by_number, undo_unknown_number_exits_nonzero, each with its control."""
import json, os, socket, subprocess, sys, tempfile, threading, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon, adapters

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
W = tempfile.mkdtemp(prefix="dblines.")
JPATH = W + "/journal.jsonl"
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = []
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.emit = lambda e: daemon.journal(e.pop("op", "adapter"), e.pop("path", None), None, t=e.pop("t", None), **e)["n"]
adapters.flush = lambda: None
adapters.db_ready = lambda: True

CHANGES = [
    {"t": T - 40, "db": "sdb", "xid": 746, "kind": "delete", "destructive": True, "lsn": "0/1000", "rows": {"public.customers": 400}, "tables": []},
    {"t": T - 30, "db": "sdb", "xid": 747, "kind": "update", "destructive": True, "lsn": "0/2000", "rows": {"public.items": 100}, "tables": []},
    {"t": T - 20, "db": "sdb", "xid": 748, "kind": "drop", "destructive": True, "lsn": "0/3000", "rows": {}, "tables": ["public.orders"]},
    {"t": T - 15, "db": "sdb", "xid": None, "kind": "add", "destructive": False, "lsn": "0/3500", "rows": {}, "tables": ["public.orders"]},
]
LIST_OK = [True]


def fake_changes(since, adds=False, wait=5, user=None):
    return list(CHANGES) if LIST_OK[0] else None


adapters.db_changes = fake_changes
CALLS = []
PG_JSON = {"ok": True, "target_xid": 746, "tables": [{"database": "sdb", "table": "public.customers", "action": "refilled", "rows": 1000, "seconds": 0.1}],
           "messages": ["Only transaction 746 is undone, and it touched public.customers: it goes back whole, as it was just before it. No other table is touched."],
           "locked_at": T}


def fake_run(argv, timeout=20, input=None):
    CALLS.append(list(argv))
    if "undo" in argv:
        return 0, json.dumps(PG_JSON) + "\n", ""
    return 0, "", ""


adapters._run = fake_run

# ---- the diary: a file line first (number 1), a later file line (number 2), then the list is read: the database lines come last
daemon.journal("delete", "/home/me/old.txt", None, t=T - 60, size=10, h=1, fs=0)
daemon.journal("delete", "/home/me/new.txt", None, t=T - 5, size=10, h=2, fs=0)


def lst(uid=0, **kw):
    return daemon.request(dict({"cmd": "list", "all": True, "limit": 30}, **kw), uid, [uid])


r = lst()
gs = r["groups"]
dbg = [g for g in gs if g.get("db")]
words = [g.get("what") for g in dbg]
check("db_lines_in_list: three database lines among the file lines", len(dbg) == 3 and len(gs) == 5, "%d lines, %d database" % (len(gs), len(dbg)))
check("db_lines_in_list: plain words", words == ["deleted 400 rows from customers in sdb", "changed 100 rows in items in sdb",
                                                  "dropped the table orders in sdb"], str(words))
check("db_lines_in_list: time order (a database line is numbered late but sits at its commit time)",
      [g["t0"] for g in gs] == sorted(g["t0"] for g in gs) and [g["id"] for g in gs] == [1, 3, 4, 5, 2], str([g["id"] for g in gs]))
check("db_lines_in_list: own numbers in the same numbering as the file lines", len({g["id"] for g in gs}) == 5)
check("db_lines_in_list: counted as destructive, who is said as not recorded", all(g["destructive"] for g in dbg)
      and all(g["who"]["comm"] == "database user, not recorded" and g["where"] == "sdb" for g in dbg))
n_before = len(read_j())
r2 = lst()
CHANGES.append({"t": T - 20, "db": "sdb", "xid": 748, "kind": "truncate_or_rewrite", "destructive": True, "lsn": "0/3000", "rows": {}, "tables": ["public.orders"]})
r2b = lst()
CHANGES.pop()
check("db_lines_in_list: the same transaction worded differently later (dropped, then made again) adds no line",
      len(r2b["groups"]) == 5 and [g.get("what") for g in r2b["groups"] if g.get("db")][2] == "dropped the table orders in sdb")
check("db_lines_in_list: a second list writes nothing twice", [g["id"] for g in r2["groups"]] == [g["id"] for g in gs] and len(read_j()) == n_before)
ru = lst(uid=1000)
check("db_lines_in_list: an ordinary user sees none, and is told how many", not [g for g in ru["groups"] if g.get("db")]
      and ru.get("db_hidden") == 3 and "customers" not in json.dumps(ru), "db_hidden=%s" % ru.get("db_hidden"))
# controls: the lines come from the sync, not from anything else
adapters.db_ready = lambda: False
rc_ = lst()
check("db_lines_in_list control: no database kept -> no database lines (the same 2 file lines are still there)",
      len([g for g in rc_["groups"] if g.get("db")]) == 3 and len(rc_["groups"]) == 5, "lines already in the diary stay; nothing new is written")
adapters.db_ready = lambda: True
# a change made by our own go-back is not listed
adapters.db_note_own(T - 12, T - 8)
CHANGES.append({"t": T - 10, "db": "sdb", "xid": 749, "kind": "delete", "destructive": True, "lsn": "0/4000", "rows": {"public.customers": 1000}, "tables": []})
r3 = lst()
check("db_lines_in_list: a change inside one of our own go-backs is not listed", len([g for g in r3["groups"] if g.get("db")]) == 3)
CHANGES.append({"t": T - 3, "db": "sdb", "xid": 750, "kind": "delete", "destructive": True, "lsn": "0/5000", "rows": {"public.customers": 1}, "tables": []})
r4 = lst()

check("db_lines_in_list control: a change outside any go-back IS listed (the filter can fail)", len([g for g in r4["groups"] if g.get("db")]) == 4)
CHANGES.pop(); CHANGES.pop()
LIST_OK[0] = False
r5 = lst()
check("db_lines_in_list: a list that cannot be read is said, not 'nothing changed'", "could not be read" in (r5.get("db_note") or ""))
LIST_OK[0] = True

# ---- a mini service: the real request(), the real ctl handler (no queue), over a unix socket, for the real cli.py
daemon.ctl = lambda kind, *a, **k: daemon.handle_ctl(kind, a)
SOCK = W + "/s.sock"
ROOT = [True]
srv = socket.socket(socket.AF_UNIX); srv.bind(SOCK); srv.listen(8)


def serve():
    while True:
        c, _ = srv.accept()
        b = b""
        while not b.endswith(b"\n"):
            d = c.recv(65536)
            if not d:
                break
            b += d
        try:
            rr = daemon.request(json.loads(b), 0 if ROOT[0] else 1000, [0] if ROOT[0] else [1000])
        except Exception:
            import traceback; traceback.print_exc()
            rr = {"ok": False, "say": "That did not work."}
        c.sendall(json.dumps(rr).encode() + b"\n"); c.close()


threading.Thread(target=serve, daemon=True).start()


def sk(*args):
    p = subprocess.run([sys.executable, R + "/skd/cli.py"] + list(args), capture_output=True, text=True,
                       env=dict(os.environ, SK_SOCK=SOCK, NO_COLOR="1", TERM="dumb"), timeout=120)
    return p.returncode, (p.stdout + p.stderr)


rc, out = sk("list", "--all")
check("db_lines_in_list: sk list prints them with their numbers, between the file lines in time order", rc == 0 and "deleted 400 rows from customers in sdb" in out
      and "dropped the table orders in sdb" in out and out.index("old.txt") < out.index("deleted 400") < out.index("dropped the table") < out.index("new.txt"),
      out.replace("\n", " | ")[:300])
lines = [l for l in out.splitlines() if "in sdb" in l]
check("db_lines_in_list: each database line starts with its own number", [l.split()[0] for l in lines][:3] == ["3", "4", "5"], str([l.split()[0] for l in lines]))
rc, out = sk("list", "--all", "--json")
check("db_lines_in_list: --json carries them", rc == 0 and '"db":[{"xid":746' in out.replace(" ", ""))

sys.path.insert(0, R + "/skd")
import cli
rows_ = cli.short_rows([g for g in lst()["groups"] if g.get("db")], lambda t, *a: t, 50)
check("db_lines_in_list: the short `sk` (50 columns) shows them in two lines each, none wider than 50",
      len(rows_) == 2 * 4 and max(len(x) for x in rows_) <= 50 and "deleted 400 rows" in rows_[0], str(rows_[:2]))
rc, out = sk("list")
check("db_lines_in_list: an ordinary `sk list` (not --all) shows them too: they are destructive lines", rc == 0 and "dropped the table orders in sdb" in out)
ROOT[0] = False
rc, out = sk("list", "--all")
check("db_lines_in_list: an ordinary user's sk list says how many are not shown (and names none)", rc == 0
      and "4 database changes not shown" in out and "sudo sk list" in out and "customers" not in out, out.replace("\n", " | ")[-240:])
ROOT[0] = True

# ---- undo by number
CALLS.clear()
rc, out = sk("undo", "3")
undo_calls = [c for c in CALLS if "undo" in c]
check("db_undo_by_number: sk undo 3 asks pgtrash for transaction 746 ONLY", len(undo_calls) == 1 and "--only" in undo_calls[0]
      and undo_calls[0][undo_calls[0].index("--before-xid") + 1] == "746" and "--to-time" not in undo_calls[0], str(undo_calls))
check("db_undo_by_number: the reply says what came back, in plain words", rc == 0 and "Restored 1 database table" in out
      and "restored sdb.public.customers" in out and "Only transaction 746 is undone" in out, out.replace("\n", " | ")[:400])
rc, out = sk("list", "--all")
check("db_undo_by_number: the line is marked undone; the other two are not", [("(undone)" in l) for l in out.splitlines() if "database user" in l][:3] == [True, False, False], out.replace("\n"," | ")[:400])
CALLS.clear()
rc, out = sk("undo", "3")
check("db_undo_by_number: the same number again is refused (already undone), nothing asked of pgtrash", rc != 0 and "already undone" in out
      and not [c for c in CALLS if "undo" in c], out.strip())
# a file line never reaches pgtrash (control)
CALLS.clear()
rc, out = sk("undo", "2")
check("db_undo_by_number control: a FILE line's undo never calls pgtrash", not [c for c in CALLS if "undo" in c] and "database" not in out.lower().replace("databases", ""), out.strip()[:200])
# an ordinary user: sudo is named, pgtrash is not called
ROOT[0] = False
CALLS.clear()
rc, out = sk("undo", "4")
check("db_undo_by_number: an ordinary user is told database changes are root's, nothing is changed", rc != 0 and "root's" in out
      and "sudo" in out and not [c for c in CALLS if "undo" in c], out.replace("\n", " | ")[:300])
ROOT[0] = True
CALLS.clear()
rc, out = sk("undo", "4")
check("db_undo_by_number control: the same number as root DOES ask pgtrash (so the refusal above was the user check)",
      rc == 0 and len([c for c in CALLS if "undo" in c]) == 1 and "--before-xid" in [c for c in CALLS if "undo" in c][0], out.strip()[:120])
# a go-back to a time never undoes lines one by one: it asks pgtrash once, by time
CALLS.clear()
rc, out = sk("back", "1h")
ucalls = [c for c in CALLS if "undo" in c]
check("db_undo_by_number: a go-back over time asks pgtrash once, by time (the lines are not undone one by one)",
      len(ucalls) <= 1 and all("--only" not in c and "--before-xid" not in c for c in ucalls), str(ucalls))

# ---- pgtrash's own sentence for "only this transaction": what later transactions did to the same table goes with it
import pgtrash
names_ = {"rels": {"5": {"100": "public.customers|r", "101": "public.customers_pkey|i", "200": "public.items|r"}}}
c1 = {"xid": 746, "lsn": "0/1000", "deletes": {(5, 100): 400, (5, 101): 400}, "updates": {}, "rels": [], "adds": {}}
c2 = {"xid": 747, "lsn": "0/2000", "deletes": {}, "updates": {(5, 200): 100}, "rels": [], "adds": {}}
c3 = {"xid": 750, "lsn": "0/3000", "deletes": {}, "updates": {}, "rels": [], "adds": {(5, 100): 10}}
rep_ = {"messages": []}
pgtrash._later_note(rep_, names_, [c1, c2, c3], [c1], pgtrash._lsn("0/1000"))
msg = " ".join(rep_["messages"])
check("db_undo_by_number: pgtrash --only names the table, not its index, and says a later transaction's rows go with it",
      "this table: public.customers goes back" in msg and "customers_pkey" not in msg.split("These tables")[0]
      and "transaction 750 (10 rows added)" in msg and "items" not in msg and "No other table is touched" in msg, msg[:300])
rep_ = {"messages": []}
pgtrash._later_note(rep_, names_, [c1, c2], [c1], pgtrash._lsn("0/1000"))
check("db_undo_by_number control: nothing later touched the table -> it says nothing goes with it", "Nothing else changed these tables" in " ".join(rep_["messages"]))

# ---- unknown numbers
rc, out = sk("undo", "99999")
check("undo_unknown_number_exits_nonzero: sk undo 99999", rc != 0 and "There is nothing numbered 99999 in the list." in out, "rc=%d %s" % (rc, out.strip()))
rc, out = sk("show", "99999")
check("undo_unknown_number_exits_nonzero: sk show 99999", rc != 0 and "There is nothing numbered 99999 in the list." in out, "rc=%d" % rc)
ROOT[0] = False
rc, out = sk("undo", "99999")
check("undo_unknown_number_exits_nonzero: as an ordinary user", rc != 0 and "There is nothing numbered 99999" in out, "rc=%d" % rc)
ROOT[0] = True
rc, out = sk("undo", "x")
check("undo_unknown_number_exits_nonzero: not a number", rc != 0, "rc=%d" % rc)
rc, out = sk("show", "2")
check("undo_unknown_number_exits_nonzero control: a number that exists exits 0", rc == 0, "rc=%d" % rc)
rc, out = sk("show", "4")
check("sk show of a database line names the change", rc == 0 and "changed 100 rows in items in sdb" in out, out.replace("\n", " | ")[:200])

# ---- 16 Nov: a table is "restored" only when it holds what the copy held (pgtrash.rows_differ, by row count).
# REAL: pgtrash.rows_differ, adapters' reading of the report, the reply and the exit code.  STAND-IN: pgtrash itself (no
# postgres on the Pi), so that the count it takes after a refill is made up here; the md5 of ordered rows is NOT taken.
def _undo_with_count(xid_line, copy_rows, now_rows):
    row = {"database": "sdb", "table": "public.orders", "action": "rows restored", "rows": now_rows, "seconds": 0.1}
    why = pgtrash.rows_differ("public.orders", copy_rows, now_rows)
    if why:
        row["mismatch"] = why
    saved_ = dict(PG_JSON)
    PG_JSON["tables"] = [row]
    daemon.S.undone.discard(xid_line)            # the same line is undone again, each time with another count
    try:
        return sk("undo", str(xid_line))
    finally:
        PG_JSON.clear(); PG_JSON.update(saved_)
rc, out = _undo_with_count(5, 10, 10)
check("putback_verifies_db control-clean: a table that holds the copy's row count is restored (exit 0)", rc == 0 and "Restored 1 database table" in out, out.replace("\n", " | ")[:200])
rc, out = _undo_with_count(5, 10, 9)
check("putback_verifies_db: a table that came back with another row count is not restored: named, exit non-zero, never 'Restored 1 database table'",
      rc != 0 and "Restored 1 database table" not in out and "public.orders" in out and "the copy held 10 rows and the table now holds 9" in out,
      "rc=%d %s" % (rc, out.replace("\n", " | ")[:300]))
real_rd = pgtrash.rows_differ
pgtrash.rows_differ = lambda *a: None
rc, out = _undo_with_count(5, 10, 9)
pgtrash.rows_differ = real_rd
check("putback_verifies_db control: the rule cut out, the same wrong table reads as restored and exit 0 (the check can fail)",
      rc == 0 and "Restored 1 database table" in out, "rc=%d" % rc)

# ---- 16 Nov (second pass): the CONTENT is compared, not only the count.  REAL: pgtrash.rows_differ and _judge_table (the
# words and the verdict a table gets), _hash_sql (the SQL text), the adapters' reading, the reply and the exit code.
# STAND-IN: pgtrash's own reading of the two tables (no postgres on the Pi): the two hashes are made up here.  The SQL
# itself runs only on the VM (tests/dblines/vm-db-cli.sh, tests/db-cli-20261116c.txt).
def _undo_with_hash(xid_line, n_copy, n_now, h_copy, h_now, unchecked=None):
    row = {"database": "sdb", "table": "public.customers", "action": "rows restored", "rows": n_now, "seconds": 0.1}
    rep_ = {"messages": [], "target_time": "2026-11-16 19:02:11.000000+00"}
    pgtrash._judge_table(row, "public.customers", "sdb", n_copy, n_now, h_copy, h_now, unchecked, rep_)
    saved_ = dict(PG_JSON)
    PG_JSON["tables"] = [row]
    PG_JSON["messages"] = rep_["messages"]
    daemon.S.undone.discard(xid_line)
    try:
        return sk("undo", str(xid_line))
    finally:
        PG_JSON.clear(); PG_JSON.update(saved_)
H1, H2 = "a" * 32, "b" * 32
rc, out = _undo_with_hash(5, 1000, 1000, H1, H1)
check("putback_verifies_db_content control-clean: same count, same row hash: restored, exit 0",
      rc == 0 and "Restored 1 database table" in out and "put back; " not in out, "rc=%d %s" % (rc, out.replace("\n", " | ")[:200]))
rc, out = _undo_with_hash(5, 1000, 1000, H1, H2)
check("putback_verifies_db_content: one value changed, the count the same: not restored, named with the copy's time, exit non-zero",
      rc != 0 and "Restored 1 database table" not in out and "customers in sdb came back different from the copy from " in out
      and "same 1000 rows" in out, "rc=%d %s" % (rc, out.replace("\n", " | ")[:300]))
check("putback_verifies_db_content control: the OLD rule (count only, no hashes) says ok for that same wrong table",
      pgtrash.rows_differ("public.customers", 1000, 1000) is None and
      pgtrash.rows_differ("public.customers", 1000, 1000, H1, H2) is not None)
rc, out = _undo_with_hash(5, 3000000, 3000000, None, None, "too big to check its rows (3,000,000 rows, 900 MB; the limit is 2,000,000 rows and 1024 MB)")
check("putback_verifies_db_content: a table too big to hash is put back and SAID not to have had its rows checked",
      "customers in sdb: put back; too big to check its rows" in out, "rc=%d %s" % (rc, out.replace("\n", " | ")[:300]))
rc, out = _undo_with_hash(5, 1000, 1000, H1, None)
check("putback_verifies_db_content: a hash that could not be read after the refill is said, not passed as checked",
      "put back; its rows could not be read again to check them" in out, out.replace("\n", " | ")[:300])
class _FakeTmp:
    """STAND-IN for the rebuilt copy: answers the three questions _copy_hash asks, and keeps the SQL it was sent (the
    VM run found a `%I` the first draft left unescaped in a %-formatted string; this runs that code path)."""
    def __init__(self, size, keys, h="c" * 32):
        self.sent, self.size, self.keys, self.h = [], size, keys, h
    def q(self, sql, db="postgres"):
        self.sent.append(sql)
        return str(self.size) if "pg_relation_size" in sql else (self.keys if "indisprimary" in sql else self.h)
ft = _FakeTmp(1 << 20, "id")
r_ = pgtrash._copy_hash(ft, "public.customers", "sdb", 1000)
check("putback_verifies_db_content: _copy_hash builds its queries and gives the SQL and the copy's hash (key read from the primary key)",
      r_[1] == "c" * 32 and r_[2] is None and "ORDER BY id" in r_[0] and "format('%I'" in ft.sent[1], str(r_)[:200] + " | " + ft.sent[1][:120])
r_ = pgtrash._copy_hash(_FakeTmp(5 << 30, ""), "public.big", "sdb", 10)
check("putback_verifies_db_content: past 1 GiB of table it is not hashed and says so", r_[0] is None and "too big to check its rows" in r_[2], str(r_))
r_ = pgtrash._copy_hash(_FakeTmp(100, ""), "public.nokey", "sdb", 3000000)
check("putback_verifies_db_content: past 2,000,000 rows it is not hashed and says so", r_[0] is None and "3,000,000 rows" in r_[2], str(r_))
r_ = pgtrash._copy_hash(_FakeTmp(100, "", "not-a-hash"), "public.t", "sdb", 5)
check("putback_verifies_db_content: an answer that is not an md5 counts as 'could not be read to check', not as a hash", r_[1] is None and "could not be read" in r_[2], str(r_))
sql = pgtrash._hash_sql("public.customers", ["id"])
sql2 = pgtrash._hash_sql("public.t", [])
check("putback_verifies_db_content: the hash SQL orders by the primary key, or by every column as text when there is none",
      "ORDER BY id" in sql and "string_agg(md5(sk_t::text)" in sql and "ORDER BY sk_t::text" in sql2, sql + " | " + sql2)


# ---- 16 Nov (third pass): the headline counts only tables whose rows were checked.  REAL: adapters' counting, the CLI
# line (skd/cli.py) and the window's words (ui/words.py).  STAND-IN: pgtrash's own report (no postgres on the Pi).
sys.path.insert(0, R + "/ui")
import words as _words
def _head_of(r):
    h = _words.report(r)["head"]
    return str(h.get("text") if isinstance(h, dict) else getattr(h, "text", h))
rc, out = _undo_with_hash(5, 3000000, 3000000, None, None, "too big to check its rows (3,000,000 rows, 900 MB; the limit is 2,000,000 rows and 1024 MB)")
check("db_headline_counts_only_checked: CLI: a table put back unchecked is not in 'Restored N database tables'; its own clause says so",
      "Restored 1 database table" not in out and "Put back 1 database table without checking the rows (too big)" in out,
      out.replace("\n", " | ")[:300])
_base = {"ok": True, "seconds": 1.0, "steps": ["x"]}
_h1 = _head_of(dict(_base, tables_unchecked=2))
_h2 = _head_of(dict(_base, tables=1, tables_unchecked=2))
_h3 = _head_of(dict(_base, tables=1))
check("db_headline_counts_only_checked: window words: unchecked tables get their own clause, 'more' after a checked one, never 'restored'",
      "put back 2 database tables without checking the rows (too big)" in _h1.lower() and "restored 2" not in _h1.lower()
      and "restored 1 database table" in _h2.lower() and "put back 2 more database tables without checking the rows (too big)" in _h2.lower(),
      _h1 + " | " + _h2)
check("db_headline_counts_only_checked control: words with only checked tables read 'restored 1 database table', no clause", "restored 1 database table" in _h3.lower() and "without checking" not in _h3, _h3)
_hd = _head_of(dict(_base, databases=1))
check("db_headline_whole_database_not_checked: words: 'put 1 database back whole; not checked row by row'", "put 1 database back whole; not checked row by row" in _hd.lower(), _hd)
rc, out = _undo_with_hash(5, 1000, 1000, H1, H1)
check("db_headline_counts_only_checked control: a table whose rows were checked still reads 'Restored 1 database table' and has no unchecked clause",
      "Restored 1 database table" in out and "without checking" not in out, out.replace("\n", " | ")[:200])

# ---- ScriptKitty's own folders are never diaried or put back
daemon.CFG["exclude"] = []
daemon.build_policy()
own = ["/usr/local/lib/scriptkitty/__pycache__/cli.cpython-311.pyc", "/usr/local/lib/scriptkitty/daemon.py", "/var/lib/scriptkitty/store/x"]
check("own_files_not_put_back: nothing under ScriptKitty's install or state folder is kept", not any(daemon.policy(p) for p in own), str([daemon.policy(p) for p in own]))
check("own_files_not_put_back control: a person's file next to it is kept", daemon.policy("/usr/local/lib/other/x.py") and daemon.policy("/home/a/x"))
saved = daemon.EXCLUDES
daemon.EXCLUDES = [e for e in saved if "scriptkitty" not in e[0]]
daemon.build_policy()
check("own_files_not_put_back control: without the skip, a write into the install folder would get a line", daemon.policy(own[0]) is True)
daemon.EXCLUDES = saved
daemon.build_policy()

print("%s dblines: %d check(s) failed" % ("FAIL" if fails else "ok  ", len(fails)) if fails else "ok   dblines: all checks")
sys.exit(1 if fails else 0)
