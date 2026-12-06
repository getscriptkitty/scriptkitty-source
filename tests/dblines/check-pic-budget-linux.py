#!/usr/bin/env python3
"""Linux engine: a copy budget per file for files under PIC_BIG (slice 3 of the disk-burn fix, on top of the copy cap
and coalescing).  Files under PIC_BIG were never capped: one rewritten in place every 2 s got a whole copy at every
change (a 60 MB one would come to about 1.8 GB a minute; computed, not measured).  Now the whole copies of one such
file come to at most PIC_BUDGET bytes per PIC_BUDGET_SECS (a leaky bucket per file); its first copy is never capped;
a change past the budget goes through named and owed, and its newest bytes get one copy when the bucket allows it,
and at a bookmark at once.
Rows:
  a  a hot file rewritten in place every 2 s for 15 minutes: copies after the first burst stay within the budget
     rate; the check says the steady rate (bytes per minute after the first burst), and what it comes to at the
     shipped budget (CONTROL on the cap and coalescing alone: one copy per rewrite, FAIL)
  b  a file's first copy is made even while another file's budget is spent (the budget is per file)
  c  edits made by hand (a 2 MiB document every 10 s, shipped budget): every version gets its copy, none capped
  d  a file at or over PIC_BIG keeps the PIC_GAP rule: capped by the gap, never by the budget
  e  a budget-capped change writes an unkept line with the budget's reason and is owed; while the bucket is full
     room_back neither copies it nor ends its row; once the bucket allows, one copy of the newest bytes is made and
     the row ends with one kept-again line.  The words say "covered", never "watch"
  f  a budget-capped file, then a bookmark, then a later change: the copy made at the bookmark is what the change
     line's before-copy holds, by sha (what a go-back to that bookmark puts back)
  g  the kept-again words and diary line give why the copies stopped: a budget-capped file names the budget, a
     gap-capped file the 10-minute rule, and neither says "no room"; a file short of room keeps the no-room
     sentence (cli.print_noroom, REAL)
  h  a file saved by writing a new file and renaming it over the old one every 2 s (a new file id at each save):
     its copies after the first burst stay within the same budget, because the bucket goes by the file's place,
     not its id (CONTROL on a bucket keyed by file id: every save is a first copy, never capped, FAIL)
Runs on the Pi, no VM, no root.  REAL: skd/daemon.py (make_shadow, pic_budget_*, pic_capped, pic_owed_sweep,
room_back, noroom_note, noroom_map, kept_again, take_shadow, journal).  STAND-IN: the disk (a tiny FS object over a
temp folder), the clock (daemon._now), opening by handle (oread/open_handle open the path), the open (the steps heavy()
takes) and, in row a, a smaller budget and file (2 MiB per 600 s, 256 KiB; the same ratio of budget to file as
128 MB to 16 MB).  NOT covered: the real bookmark call and the real go-back (the VM row), a real fanotify open, a
copy-on-write disk (never capped)."""
import hashlib, json, os, sys, tempfile, time

R = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, R + "/skd")
import daemon
import sysx as X

fails = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ((": " + detail) if detail else ""))
    if not ok:
        fails.append(name)


T = time.time()
W = tempfile.mkdtemp(prefix="picb.")
JPATH = W + "/journal.jsonl"
MNT = W + "/disk"
os.makedirs(MNT + "/.sk/tmp")
for d in ("obj", "cur", "shd", "packs"):
    os.makedirs(MNT + "/.sk/" + d)
    for i in range(256):
        os.makedirs("%s/.sk/%s/%02x" % (MNT, d, i), exist_ok=True)
os.makedirs(MNT + "/home")


class FakeFS:
    tag, cow, type, floor, tmpn, old = b"\x00", False, "ext4", 0, 0, None
    mnt = MNT
    packs = {}

    def __init__(self):
        self.dev = os.stat(MNT).st_dev
        self.sfd = os.open(MNT + "/.sk", os.O_RDONLY | os.O_DIRECTORY)
        self.mfd = os.open(MNT, os.O_RDONLY | os.O_DIRECTORY)

    def tmp(self):
        self.tmpn += 1
        return "tmp/t%d" % self.tmpn

    def free(self):
        return 1 << 40

    def pack_get(self, obj):
        return self.packs[obj]

    def write_all(self, fd, data):
        os.write(fd, data)


FS = FakeFS()
daemon.S = daemon.State()
daemon.WHO = daemon.ProcTable()
daemon.S.fss = [FS]
daemon.S.by_dev = {FS.dev: FS}
daemon.S.jfd = os.open(JPATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
daemon.S.watching = True
daemon.S.idle_at = T - 1000
S = daemon.S


def read_j():
    out = []
    for ln in open(JPATH, "rb"):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


PATHS = {}
daemon.read_journal = read_j
daemon.drain = lambda *a, **k: None
daemon.log = lambda *a, **k: print("LOG", *a, file=sys.stderr)
daemon.lease_want = lambda *a, **k: None
daemon.fs_by_mnt = lambda m: FS
daemon.writers_remain = lambda *a, **k: False
daemon.oread = lambda fs, hk: (os.open(PATHS[hk], os.O_RDONLY) if hk in PATHS and os.path.exists(PATHS[hk]) else None)
daemon.live_path = lambda hk: PATHS.get(hk)
X.open_handle = lambda mfd, h, fl: os.open(PATHS[FS.tag + h], fl)
X.clone_file = lambda *a, **k: (_ for _ in ()).throw(OSError("no clone here"))
UID = os.getuid()
CLOCK = [1000.0]
daemon._now = lambda: CLOCK[0]
HAS = hasattr(daemon, "PIC_BUDGET") and hasattr(daemon, "pic_budget_capped")
SHIPPED = getattr(daemon, "PIC_BUDGET", 128 << 20)
SECS = getattr(daemon, "PIC_BUDGET_SECS", 600.0)
B0 = getattr(daemon, "PIC_WHY_B0", "\0none")
daemon.PIC_BIG = 8 << 20                          # a 16 MiB file stands in for the 500 MB one (cap from 64 MiB)
STAMP = [0]


def open_for_write(p, fd, hk):
    """What heavy() does at an open for writing of a file whose picture is old."""
    st = os.fstat(fd)
    old = S.shadow.get(hk)
    b = None
    if old is not None and old != daemon.sig_of(st):
        b = daemon.take_shadow(FS, hk)
        daemon.journal("change", p, None, fs=MNT, h=hk[1:].hex(), before=b, bs=old[0], bm=old[1],
                       size=st.st_size, uid=UID, lost=(b is None))
    made = None
    if S.shadow.get(hk) != daemon.sig_of(st):
        made = daemon.make_shadow(FS, hk, fd, st, path=p)
    return made, b


def picture_bytes(hk):
    try:
        fd = os.open(daemon.shd_name(hk[1:].hex()), os.O_RDONLY, dir_fd=FS.sfd)
    except OSError:
        return None
    try:
        return os.read(fd, 1 << 30)
    finally:
        os.close(fd)


def obj_bytes(ref):
    fd = os.open(daemon.obj_name(ref[2:]), os.O_RDONLY, dir_fd=FS.sfd)
    try:
        return os.read(fd, 1 << 30)
    finally:
        os.close(fd)


def again_lines(hk):
    return [e for e in read_j() if e.get("op") == "held" and e.get("again") and e.get("h") == hk[1:].hex()]


def budget_lines(hk):
    return [e for e in read_j() if e.get("op") == "unprotected" and e.get("h") == hk[1:].hex()
            and str(e.get("why") or "").startswith(B0)]


def new_file(name, size):
    p = MNT + "/home/" + name
    with open(p, "wb") as f:
        f.write(os.urandom(size))
    fd = os.open(p, os.O_RDONLY)
    hk = FS.tag + X.handle_of(path=p)
    S.files[hk] = (0o100644, UID, os.getgid())
    PATHS[hk] = p
    return p, fd, hk


def rewrite(p, size):
    """Rewritten in place, as a database or a document saved over itself is."""
    STAMP[0] += 1
    with open(p, "r+b") as f:
        f.write(os.urandom(size))
    os.utime(p, ns=(int((T + STAMP[0]) * 1e9),) * 2)


def sha(b):
    return None if b is None else hashlib.sha256(b).hexdigest()[:16]


check("budget: PIC_BUDGET and pic_budget_capped exist (CONTROL on the cap and coalescing alone: absent)", HAS)

# a: a hot file rewritten in place every 2 s for 15 minutes (scaled budget)
SZ_A = 256 << 10
if HAS:
    daemon.PIC_BUDGET = 2 << 20
BUD_A = getattr(daemon, "PIC_BUDGET", 2 << 20)
pa, fda, hka = new_file("app.sqlite", SZ_A)
daemon.make_shadow(FS, hka, fda, os.fstat(fda), path=pa)
copies = []                                          # (clock, bytes) of each whole copy made
first_cap = None
t0 = CLOCK[0]
for i in range(450):
    CLOCK[0] += 2.0
    rewrite(pa, SZ_A)
    n0 = S.stats["pictures"]
    made, _b = open_for_write(pa, fda, hka)
    if made is False and first_cap is None:
        first_cap = CLOCK[0]
    if i % 3 == 2:
        daemon.room_back()                           # the events thread's turn: the owed sweep runs here
    for _ in range(S.stats["pictures"] - n0):
        copies.append((CLOCK[0], SZ_A))
end = CLOCK[0]
burst = [c for c in copies if first_cap is None or c[0] < first_cap]
steady = [c for c in copies if first_cap is not None and c[0] >= first_cap]
mins = (end - (first_cap or end)) / 60.0
rate = (sum(b for _t, b in steady) / mins) if mins > 0 else 0.0
limit = BUD_A * 60.0 / SECS
shipped_rate = SHIPPED * 60.0 / SECS
check("a copies after the first burst stay within the budget rate (steady rate said)",
      first_cap is not None and rate <= limit + SZ_A / max(mins, 1e-9),
      "%d rewrites, %d copies (%d in the first burst); steady %.0f KB a minute against a budget of %.0f KB a minute; "
      "at the shipped %d MB per %d s a file under PIC_BIG is copied at most %.1f MB a minute after its first burst "
      "(the 60 MB file every 2 s: about 1.8 GB a minute before)" % (
          450, len(copies), len(burst), rate / 1024, limit / 1024, SHIPPED >> 20, SECS, shipped_rate / (1 << 20)))
check("a the newest bytes are owed, not lost: at the end the file is owed or pictured as it is",
      (hka in getattr(daemon, "PIC_OWED", {})) or picture_bytes(hka) == open(pa, "rb").read())
if HAS:
    daemon.PIC_BUDGET = SHIPPED

# b: a file's first copy while another file's budget is spent
pb, fdb, hkb = new_file("other.db", SZ_A)
if HAS:
    daemon.PIC_BUDGET = 2 << 20
check("b a file's first copy is made while another file's budget is spent (per file)",
      daemon.make_shadow(FS, hkb, fdb, os.fstat(fdb), path=pb) is True)
if HAS:
    daemon.PIC_BUDGET = SHIPPED

# c: edits made by hand, shipped budget: a 2 MiB document saved over itself every 10 s
SZ_C = 2 << 20
pc, fdc, hkc = new_file("notes.docx", SZ_C)
daemon.make_shadow(FS, hkc, fdc, os.fstat(fdc), path=pc)
kept = 0
for i in range(40):
    CLOCK[0] += 10.0
    rewrite(pc, SZ_C)
    made, _b = open_for_write(pc, fdc, hkc)
    kept += 1 if made is True else 0
check("c edits made by hand keep every version (shipped budget, 2 MiB every 10 s)",
      kept == 40 and not budget_lines(hkc), "copies %d of 40, budget lines %d" % (kept, len(budget_lines(hkc))))

# d: a file at or over PIC_BIG keeps the PIC_GAP rule
pd, fdd, hkd = new_file("disk.img", 16 << 20)
daemon.make_shadow(FS, hkd, fdd, os.fstat(fdd), path=pd)
CLOCK[0] += 2.0
rewrite(pd, 1 << 20)
made_d, _b = open_for_write(pd, fdd, hkd)
gap_line = [e for e in read_j() if e.get("op") == "unprotected" and e.get("h") == hkd[1:].hex()
            and e.get("why") == daemon.PIC_WHY]
key_d = daemon.pic_budget_key(FS, hkd, pd) if hasattr(daemon, "pic_budget_key") else hkd
check("d a file over PIC_BIG is capped by the gap, never by the budget",
      made_d is False and len(gap_line) == 1 and not budget_lines(hkd) and key_d not in getattr(daemon, "PIC_BKT", {}))
last_d = daemon.PIC_LAST.get(hkd)

# e: the budget-capped change: named, owed, row held until the bucket allows, then one copy of the newest bytes
if HAS:
    daemon.PIC_BUDGET = 2 << 20
pe, fde, hke = new_file("cache.db", SZ_A)
daemon.make_shadow(FS, hke, fde, os.fstat(fde), path=pe)
capped_e = False
for i in range(20):
    CLOCK[0] += 0.5
    rewrite(pe, SZ_A)
    made, _b = open_for_write(pe, fde, hke)
    if made is False:
        capped_e = True
        break
row = daemon.noroom_map().get(hke) or {}
check("e a budget-capped change writes an unkept line with the budget's reason and is owed",
      capped_e and len(budget_lines(hke)) >= 1 and hke in getattr(daemon, "PIC_OWED", {}) and row.get("capped")
      and row.get("budget"), "capped=%s lines=%d row=%s" % (capped_e, len(budget_lines(hke)), row))
CLOCK[0] += 1.0
daemon.room_back()
check("e while the bucket is full room_back makes no copy and ends no row",
      hke not in S.shadow and hke in daemon.noroom_map() and not again_lines(hke))
rewrite(pe, SZ_A)                                    # changed again, unkept: the newest bytes are these
CLOCK[0] += SECS / 4 + 1.0                           # a quarter of a full drain: room for one 256 KiB copy
daemon.room_back()
pic_e = picture_bytes(hke)
check("e once the bucket allows, one copy of the newest bytes is made and the row ends with one kept-again line",
      pic_e == open(pe, "rb").read() and hke not in daemon.noroom_map() and len(again_lines(hke)) == 1,
      "picture=%s row=%s again=%d" % (None if pic_e is None else len(pic_e), hke in daemon.noroom_map(),
                                      len(again_lines(hke))))
_cli = open(R + "/skd/cli.py").read()
_b = _cli.split('x.get("budget")', 1)[-1].split('elif x.get("capped")', 1)[0] if 'x.get("budget")' in _cli else ""
words = (daemon.pic_why_b() if HAS else "") + " " + _b          # the budget's own sentence and its diary reason
check("e the words say covered, never watch", HAS and "covered" in words and "watch" not in words.lower())

# g: the kept-again words give why the copies stopped (budget, gap or room); a cap never reads as "no room"
import contextlib, io
import cli


def again_of(p):
    return [a for a in S.again if a.get("path") == p]


def again_words(rows):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        cli.print_noroom({"kept_again": rows}, cli.OUT)
    return buf.getvalue().strip()


pg, fdg, hkg = new_file("gap.img", 4096)
daemon.noroom_note(FS, hkg, pg, 4096, why=daemon.PIC_WHY)
daemon.kept_again(FS, hkg, pg)
pn, fdn, hkn = new_file("full.dat", 4096)
daemon.noroom_note(FS, hkn, pn, 4096)
daemon.kept_again(FS, hkn, pn)
ag_e, ag_g, ag_n = again_of(pe)[-1:], again_of(pg)[-1:], again_of(pn)[-1:]
w_e, w_g, w_n = again_words(ag_e), again_words(ag_g), again_words(ag_n)
check("g a budget-capped file's kept-again words name the budget, not no room",
      bool(ag_e) and "no room" not in w_e and "set amount per 10 minutes" in w_e, w_e)
check("g a gap-capped file's kept-again words name the 10-minute rule, not no room",
      bool(ag_g) and "no room" not in w_g and "one whole copy of a file this big" in w_g, w_g)
check("g a file short of room keeps the no-room sentence",
      bool(ag_n) and w_n.endswith("until then was not kept (there was no room on the disk)."), w_n)
le, lg, ln = (again_lines(hke) or [{}])[-1], (again_lines(hkg) or [{}])[-1], (again_lines(hkn) or [{}])[-1]
check("g the kept-again diary lines carry the reason (budget, gap) and none for no room",
      le.get("budget") is True and le.get("capped") is True and lg.get("capped") is True and not lg.get("budget")
      and not ln.get("capped") and not ln.get("budget") and ln.get("again") is True,
      "budget=%s gap=%s room=%s" % ({k: le.get(k) for k in ("capped", "budget")},
                                    {k: lg.get(k) for k in ("capped", "budget")},
                                    {k: ln.get(k) for k in ("capped", "budget", "again")}))
pm, fdm, hkm = new_file("mixed.dat", 4096)
daemon.noroom_note(FS, hkm, pm, 4096)                       # short of room first
daemon.noroom_note(FS, hkm, pm, 4096, why=daemon.PIC_WHY)   # then capped by the gap
daemon.kept_again(FS, hkm, pm)
check("g a file short of room for part of the time still says no room (never a cap alone)",
      "there was no room on the disk" in again_words(again_of(pm)[-1:]))

# f: budget-capped, then a bookmark, then a later change: the bookmark's copy is the before-copy, by sha
pf, fdf, hkf = new_file("state.db", SZ_A)
daemon.make_shadow(FS, hkf, fdf, os.fstat(fdf), path=pf)
for i in range(20):
    CLOCK[0] += 0.5
    rewrite(pf, SZ_A)
    made, _b = open_for_write(pf, fdf, hkf)
    if made is False:
        break
rewrite(pf, SZ_A)                                    # the bytes at the bookmark
at_mark = sha(open(pf, "rb").read())
n_f = daemon.pic_owed_sweep(at_mark=True) if hasattr(daemon, "pic_owed_sweep") else 0
CLOCK[0] += 1.0
rewrite(pf, SZ_A)                                    # a change after the bookmark
_m, before = open_for_write(pf, fdf, hkf)
got = sha(obj_bytes(before)) if before else None
check("f a go-back to the bookmark has the file's bytes there (the change's before-copy, by sha)",
      n_f >= 1 and got == at_mark, "made=%d bookmark=%s before=%s" % (n_f, at_mark, got))
# d (after f's bookmark): the big file from row d was owed; that bookmark had its copy made on the owedcopy
# thread.  That copy must not draw on a copy budget (a file of PIC_BIG or more goes by the gap alone).
waited_d = daemon.owed_wait(30.0) if hasattr(daemon, "owed_wait") else True
now_d = daemon.PIC_LAST.get(hkd)
check("d a bookmark's copy of a file over PIC_BIG spends no budget (copy made, no bucket for its place)",
      waited_d and now_d is not None and now_d != last_d and hkd not in getattr(daemon, "PIC_OWED", {})
      and key_d not in getattr(daemon, "PIC_BKT", {}),
      "waited=%s last=%s now=%s owed=%s bucket=%s" % (waited_d, last_d, now_d, hkd in getattr(daemon, "PIC_OWED", {}),
                                                     getattr(daemon, "PIC_BKT", {}).get(key_d)))
if HAS:
    daemon.PIC_BUDGET = SHIPPED

# h: saved by writing a new file and renaming it over the old one, every 2 s for 4 minutes (scaled budget)
if HAS:
    daemon.PIC_BUDGET = 2 << 20
BUD_H = getattr(daemon, "PIC_BUDGET", 2 << 20)
ph = MNT + "/home/report.odt"
h_made, h_capped, h_ids, hkh = 0, 0, set(), None
t0_h = CLOCK[0]
for i in range(120):
    CLOCK[0] += 2.0
    tmp_h = ph + ".~save%d" % i
    with open(tmp_h, "wb") as f:
        f.write(os.urandom(SZ_A))
    os.rename(tmp_h, ph)
    fdh = os.open(ph, os.O_RDONLY)
    hkh = FS.tag + X.handle_of(path=ph)
    h_ids.add(hkh)
    S.files[hkh] = (0o100644, UID, os.getgid())
    PATHS[hkh] = ph
    try:
        made = daemon.make_shadow(FS, hkh, fdh, os.fstat(fdh), path=ph)   # what settle does once it has its name
    finally:
        os.close(fdh)
    h_made += 1 if made is True else 0
    h_capped += 1 if made is False else 0
lim_h = BUD_H // SZ_A + int((CLOCK[0] - t0_h) * BUD_H / SECS / SZ_A) + 1
check("h rename-saves draw on one budget: copies stay within it (a new file id at each save)",
      len(h_ids) > 1 and h_capped > 0 and h_made <= lim_h,
      "120 saves, %d file ids, %d copies, %d capped, budget allows at most %d" % (len(h_ids), h_made, h_capped, lim_h))
check("h the newest saved bytes are owed, not lost: at the end the file is owed or pictured as it is",
      hkh in getattr(daemon, "PIC_OWED", {}) or picture_bytes(hkh) == open(ph, "rb").read())
if HAS:
    daemon.PIC_BUDGET = SHIPPED
print("check-pic-budget-linux: %d FAIL" % len(fails))
sys.exit(1 if fails else 0)
