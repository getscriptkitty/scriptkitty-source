# Check of the cloud engine on its MAC code path (row n24), run on the Pi with fakes (nothing here touches a Mac).
# Real: cloud.py whole with cloud.MAC = True (its serve() as a separate process, the certificates made by
# skd/cloudcert.py with openssl forbidden, the diary line appended to mac.py's own diary by the engine, the owner of
# each call read through lsof's field output over REAL localhost sockets), mac.py's own `list` fold, `undo N`, the
# window's Control (who may undo), ui/words.py's words for it, install and uninstall of the engine's LaunchDaemon file,
# Python's strict TLS as the agent, every put-back read back from the stand-in's store and compared byte for byte.
# Made up: the API (a tiny REST store behind TLS from a test CA made by the real openssl, so the upstream side does not
# depend on the code under test), the `lsof` program (tests/cloud/fake-lsof.py reads /proc; a real Mac's lsof is what the
# Mac run measures) and "another person" (FAKE_UID in a process's environment: the Pi has one user), `launchctl`.
# NOT covered, and only a real Mac can say: launchd running the plist, lsof's real output and speed, /etc/ssl/cert.pem
# on a Mac, root-owned /Library and /var/db, the real `sudo sk` wrapper.
import sys, os, json, io, ssl, shutil, subprocess, threading, time, http.server, socketserver, importlib.util, urllib.request, re, hashlib, contextlib
sys.dont_write_bytecode = True
if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
    print("usage: python3 check-cloud-mac-extra.py WORK_DIR\n  WORK_DIR is a folder the check may fill (it is created if missing); pi-suites runs this through check-cloud-mac-extra.sh, which makes one.", file=sys.stderr)
    sys.exit(2)
W = sys.argv[1]
R = os.environ.get("SK_CHECK_ROOT") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(W, "state")
os.makedirs(W, exist_ok=True)
FAKE_BIN = os.path.join(W, "bin"); os.makedirs(FAKE_BIN, exist_ok=True)
shutil.copy(os.path.join(HERE, "fake-lsof.py"), os.path.join(FAKE_BIN, "lsof"))
os.chmod(os.path.join(FAKE_BIN, "lsof"), 0o755)
LAUNCHLOG = os.path.join(W, "launchctl.log")
open(os.path.join(FAKE_BIN, "launchctl"), "w").write('#!/bin/sh\necho "$*" >> %s\nexit 0\n' % LAUNCHLOG)
os.chmod(os.path.join(FAKE_BIN, "launchctl"), 0o755)
PLIST = os.path.join(W, "com.scriptkitty.cloud.plist")
os.environ.update(SK_STATE=STATE, SK_CLOUD_HOME=os.path.join(STATE, "cloud"), SK_CLOUD_PUBLIC=os.path.join(W, "ca-public"),
                  SK_LSOF=os.path.join(FAKE_BIN, "lsof"), SK_MAC_PLIST=PLIST, PATH=FAKE_BIN + os.pathsep + os.environ["PATH"])
# --- every process this check starts (the engine, the agents) is stopped on EVERY way out (the end, an exception, SIGTERM from a
# `timeout`, even SIGKILL): see procguard.py. The stand-ins (the API, the sockets) are threads of this process and go with it.
sys.path.insert(0, HERE)
import procguard
from procguard import run_tracked
procguard.install()
def start_engine(env, err):
    return procguard.start_engine(os.path.join(R, "skd"), "MAC", env, err)
stop_engine = procguard.stop_one

sys.path.insert(0, os.path.join(R, "skd"))
sys.path.insert(0, os.path.join(R, "ui"))
import cloud as C, cloudcert as CC
import mac
C.MAC = True
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, "" if cond else extra), flush=True)   # detail only on a failure: it may hold the made-up proxy pass

def stopped(et, ev, tb):         # a check that dies is a FAIL, said once, with the counts
    import traceback
    print("FAIL  the check stopped: %s: %s (line %d)" % (et.__name__, str(ev)[:200], traceback.extract_tb(tb)[-1].lineno), flush=True)
    print("%d ok, %d FAIL" % (ok, bad + 1), flush=True)
    procguard.stop_all()
    os._exit(1)
sys.excepthook = stopped

def openssl_forbidden(*a):
    raise AssertionError("the Mac path asked for the openssl command")
C.openssl = openssl_forbidden

# --- the defaults a real Mac gets (the module read with sys.platform = darwin and no override in the environment)
def mac_defaults():
    keep = {k: os.environ.pop(k) for k in ("SK_CLOUD_HOME", "SK_CLOUD_PUBLIC") if k in os.environ}
    real, sp = sys.platform, importlib.util.spec_from_file_location("cloud_as_mac", os.path.join(R, "skd", "cloud.py"))
    m = importlib.util.module_from_spec(sp)
    try:
        sys.platform = "darwin"; sp.loader.exec_module(m)
    finally:
        sys.platform = real; os.environ.update(keep)
    return m
D = mac_defaults()
chk("on a Mac the engine's state is in /var/db/scriptkitty/cloud and the agent's CA copy in /Library/ScriptKitty-ca (no space in it)",
    getattr(D, "MAC", False) and D.HOME == "/var/db/scriptkitty/cloud" and D.PUBLIC == "/Library/ScriptKitty-ca" and " " not in D.PUBLIC, "%r %r" % (D.HOME, D.PUBLIC))

# --- the real hosts' certificates are judged against the Mac's own bundle too (Python's own build names none)
BD = os.path.join(W, "bundle"); os.makedirs(BD)
CC.make_ca(os.path.join(BD, "ca.key"), os.path.join(BD, "ca.pem"))     # a Mac's /etc/ssl/cert.pem stands in: one CA the default context does not hold
C.MAC_BUNDLE = os.path.join(BD, "ca.pem")
n_with = C.tls_context({}).cert_store_stats()["x509_ca"]
C.MAC = False
n_without = C.tls_context({}).cert_store_stats()["x509_ca"]
C.MAC = True
chk("on a Mac the Mac's CA bundle is added to the upstream context (CONTROL: not on another system: one certificate fewer)", n_with == n_without + 1, "%s vs %s" % (n_with, n_without))
C.MAC_BUNDLE = os.path.join(W, "no-such-bundle.pem")
chk("a bundle that cannot be read does not stop the engine (said in the log; verification stays on)", C.tls_context({}).verify_mode == ssl.CERT_REQUIRED)

# --- Apple's own list of roots, from `security` (run 14, a real Mac: the bundle and Python's list did not verify example.com)
CC.make_ca(os.path.join(BD, "root2.key"), os.path.join(BD, "root2.pem"))          # one more CA, only Apple's list holds it
FSEC = os.path.join(FAKE_BIN, "security")
open(FSEC, "w").write('#!/bin/sh\n[ "$1" = find-certificate ] && [ "$2" = -a ] && [ "$3" = -p ] && [ -n "$4" ] || exit 2\ncat %s\n' % os.path.join(BD, "root2.pem"))
os.chmod(FSEC, 0o755)
C.MAC_BUNDLE = os.path.join(BD, "ca.pem")
C.SECURITY, C._mac_roots = FSEC, None
n_roots = C.tls_context({}).cert_store_stats()["x509_ca"]
chk("on a Mac Apple's own list of roots (from `security find-certificate -a -p`) is added too: two certificates more than elsewhere", n_roots == n_without + 2, "%s vs %s" % (n_roots, n_without))
C.SECURITY, C._mac_roots = os.path.join(W, "no-such-security"), None
n_before = C.tls_context({}).cert_store_stats()["x509_ca"]
chk("CONTROL: with no `security` tool (the engine before this change) only the bundle is added: one more, not two, and the engine still starts", n_before == n_without + 1, "%s vs %s" % (n_before, n_without))
open(FSEC, "w").write("#!/bin/sh\nexit 1\n")
C.SECURITY, C._mac_roots = FSEC, None
chk("a `security` that fails does not stop the engine (verification stays on)", C.tls_context({}).verify_mode == ssl.CERT_REQUIRED and C._mac_roots == "")
C.SECURITY, C._mac_roots = os.path.join(W, "no-such-security"), None
C.MAC_BUNDLE = os.path.join(W, "no-such-bundle.pem")

# --- the owner of a call: lsof's field output, the client's own end of the connection
class Sock(socketserver.TCPServer):
    allow_reuse_address = True
srvs = Sock(("127.0.0.1", 0), socketserver.BaseRequestHandler); sport = srvs.server_address[1]
threading.Thread(target=srvs.serve_forever, daemon=True).start()
cl = socketserver.socket.create_connection(("127.0.0.1", sport)); cport = cl.getsockname()[1]
time.sleep(0.3)
uid_here = os.getuid()
chk("peer_uid_mac: the uid of the process holding the CLIENT end of a real localhost connection (the server end is ours, in the same process here)",
    C.peer_uid_mac(cport, sport) == uid_here, str(C.peer_uid_mac(cport, sport)))
chk("  ... CONTROL: a connection that does not exist has no owner", C.peer_uid_mac(cport + 1 if cport < 65000 else 1025, sport) is None)
real_lsof = C.LSOF
for label, script in (("lsof is missing", None), ("lsof says nothing useful", "echo garbage"), ("two different people hold that end",
        "printf 'p1\\nu501\\nf3\\nn127.0.0.1:%d->127.0.0.1:%d\\np2\\nu502\\nf4\\nn127.0.0.1:%d->127.0.0.1:%d\\n'" % (cport, sport, cport, sport))):
    C.LSOF = os.path.join(W, "no-such-lsof")
    if script:
        C.LSOF = os.path.join(W, "odd-lsof"); open(C.LSOF, "w").write("#!/bin/sh\n" + script + "\n"); os.chmod(C.LSOF, 0o755)
    chk("peer_uid_mac: %s -> no owner, never a guess" % label, C.peer_uid_mac(cport, sport) is None)
C.LSOF = real_lsof
C.MAC_BUNDLE = os.path.join(BD, "ca.pem")
cl.close(); srvs.shutdown()

# --- sk cloud setup / add-key / env: as an administrator would, on the Mac path, openssl forbidden
def run_cli(*argv, stdin=None):
    o, so, si = io.StringIO(), sys.stdout, sys.stdin
    sys.stdout = o
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    try:
        try:
            code = C.cli(list(argv))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            o.write(str(e.code) if not isinstance(e.code, int) else "")
    finally:
        sys.stdout, sys.stdin = so, si
    return code, o.getvalue()
code, setup_out = run_cli("setup", "--trust-system")
cfg0 = C.load_json(C.P("config.json"), {})
chk("setup (Mac path, openssl forbidden): exit 0, a CA, a pass, a CA copy the agent can read, and --trust-system refused in words (no keychain)",
    code == 0 and os.path.exists(C.P("ca.pem")) and os.stat(os.path.join(C.PUBLIC, "cloud-ca.pem")).st_mode & 0o777 == 0o644
    and os.stat(C.PUBLIC).st_mode & 0o777 == 0o755 and "never added to the keychain" in setup_out and cfg0.get("token", "?") not in setup_out
    and os.stat(C.HOME).st_mode & 0o777 == 0o700, "%s %s" % (code, setup_out[:300]))
chk("  ... the CA's key is not in the folder the agent reads", not [f for f in os.listdir(C.PUBLIC) if f.endswith(".key")])
REAL = "REAL-TOKEN-" + "x" * 12
code, keyout = run_cli("add-key", "API_TOKEN", "--host", "127.0.0.1", stdin=REAL + "\n")
SI = C.load_keys()["API_TOKEN"]["standin"]
chk("add-key prints the stand-in and never the real key", code == 0 and SI in keyout and REAL not in keyout)
code, envout = run_cli("env")
EV = dict(re.findall(r"^export (\w+)=(.*)$", envout, re.M))
chk("env (bash form, the Mac's shell): the proxy with the pass, the CA file in all five variables, the stand-in; no PowerShell",
    code == 0 and re.fullmatch(r"http://sk:[^@]+@127\.0\.0\.1:\d+", EV.get("HTTPS_PROXY", ""))
    and all(EV.get(v) == os.path.join(C.PUBLIC, "cloud-ca.pem") for v in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE", "AWS_CA_BUNDLE"))
    and EV.get("API_TOKEN") == SI and "$env:" not in envout and REAL not in envout, envout[:200].replace(cfg0["token"], "<pass>"))

# --- the LaunchDaemon: setup loads it with launchctl; a missing file is said
open(PLIST, "w").write("<plist/>")
ok_, why = C._mac_service("start")
log = open(LAUNCHLOG).read()
chk("setup's service step: bootout, then bootstrap system <the plist>", ok_ and "bootout system/com.scriptkitty.cloud" in log
    and "bootstrap system %s" % PLIST in log and log.index("bootout") < log.index("bootstrap"), log)
os.remove(PLIST)
ok2, why2 = C._mac_service("start")
chk("  ... CONTROL: with no plist file it says so, and to install again", not ok2 and "install ScriptKitty again" in why2, why2)

# --- the fake API behind TLS from a test CA made by the real openssl
items, seen = {}, []
def fresh_items():
    items.clear()
    for i in range(1, 41):
        items[str(i)] = json.dumps({"id": i, "name": "thing %d" % i, "blob": hashlib.sha256(b"seed%d" % i).hexdigest() * (1 + i % 7), "uni": "café ☃"}).encode()
fresh_items()
ORIG = {k: hashlib.sha256(v).hexdigest() for k, v in items.items()}
class API(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def out(self, code, body=b""):
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        seen.append((self.command, self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer " + REAL:
            return self.out(401, b'{"error":"bad token"}')
        p = self.path.split("?")[0].strip("/").split("/")
        if p[0] != "items": return self.out(404)
        if len(p) == 1 and self.command == "POST":
            i = str(1000 + len(items)); items[i] = body; return self.out(201, b'{"id":"%s"}' % i.encode())
        i = p[1]
        if self.command == "GET": return self.out(200, items[i]) if i in items else self.out(404, b"{}")
        if self.command == "PUT":
            new = i not in items; items[i] = body; return self.out(201 if new else 200, b"{}")
        if self.command == "DELETE": return self.out(204) if items.pop(i, None) is not None else self.out(404, b"{}")
        return self.out(405)
    do_GET = do_PUT = do_DELETE = do_POST = go
class TS(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True
U = lambda x: os.path.join(W, "up", x)
os.makedirs(U("."), exist_ok=True)
def o(*a): subprocess.run(["openssl"] + list(a), check=True, capture_output=True, env=dict(os.environ, PATH=os.environ["PATH"]), timeout=60)
o("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", U("ca.key"))
open(U("ca.cnf"), "w").write("[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=fake upstream CA\n[v3]\n"
                             "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign\nsubjectKeyIdentifier=hash\n")
o("req", "-x509", "-new", "-key", U("ca.key"), "-config", U("ca.cnf"), "-days", "2", "-out", U("ca.pem"))
o("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", U("s.key"))
o("req", "-new", "-key", U("s.key"), "-subj", "/CN=127.0.0.1", "-out", U("s.csr"))
open(U("ext"), "w").write("subjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                          "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
o("x509", "-req", "-in", U("s.csr"), "-CA", U("ca.pem"), "-CAkey", U("ca.key"), "-set_serial", "7", "-days", "2", "-extfile", U("ext"), "-out", U("s.crt"))
https = TS(("127.0.0.1", 0), API)
sx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); sx.load_cert_chain(U("s.crt"), U("s.key"))
https.socket = sx.wrap_socket(https.socket, server_side=True)
threading.Thread(target=https.serve_forever, daemon=True).start()
API_ = "https://127.0.0.1:%d" % https.server_address[1]

# --- the engine as launchd would run it: `cloud.py serve` in its own process, on the Mac path
cf = C.load_json(C.P("config.json"), {})
s_ = socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler); PX = s_.server_address[1]; s_.server_close()
cf.update(port=PX, upstream_ca=U("ca.pem")); C.save_json(C.P("config.json"), cf)
TOK = cf["token"]
code, envout = run_cli("env")                         # the lines again, now with the port this engine listens on
EV = dict(re.findall(r"^export (\w+)=(.*)$", envout, re.M))
eng_env = dict(os.environ, FAKE_UID="777")           # the engine is root on a Mac: its own end of a connection must never be taken for the agent's
srv = start_engine(eng_env, open(os.path.join(W, "engine1.err"), "w"))
for _ in range(100):
    try:
        socketserver.socket.create_connection(("127.0.0.1", PX), timeout=0.2).close(); break
    except OSError:
        time.sleep(0.1)
code, st = run_cli("status")
chk("status: running; the held key is named; the real key is not; a stopped engine is told to run sudo sk cloud setup", "running on 127.0.0.1:%d" % PX in st and "API_TOKEN" in st and REAL not in st, st)

# --- the agents: Python with strict TLS, only what `sk cloud env` gave it, run as their own processes (another "person" when asked)
AGENT = r'''
import os, sys, ssl, time, urllib.request, urllib.error
base, method, gap, ids = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4:]
op = urllib.request.build_opener(urllib.request.ProxyHandler({"https": os.environ["HTTPS_PROXY"]}),
                                 urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])))
bad = 0
for i in ids:
    rq = urllib.request.Request(base + "/items/" + i, method=method, headers={"Authorization": "Bearer " + os.environ["API_TOKEN"]})
    try:
        op.open(rq, timeout=30).read()
    except Exception as e:
        bad += 1; print("ERR", i, repr(e)[:200], file=sys.stderr)
    time.sleep(gap)
sys.exit(1 if bad else 0)
'''
def agent(method, ids, fake_uid=None, gap=0.05, env=EV):
    e = dict(os.environ, **{k: v for k, v in env.items() if k.lower() != "no_proxy"})    # the stand-in API is on 127.0.0.1, which NO_PROXY exempts
    if fake_uid is not None:
        e["FAKE_UID"] = str(fake_uid)
    r = run_tracked([sys.executable, "-I", "-c", AGENT, API_, method, str(gap)] + [str(i) for i in ids], env=e, timeout=300)
    return r.returncode, r.stderr[-300:]
def diary():
    out = []
    try:
        for ln in open(os.path.join(STATE, "diary.jsonl")):
            if ln.strip():
                out.append(json.loads(ln))
    except OSError:
        pass
    return out
rc0, err0 = agent("GET", [1])
chk("a read through the engine: the stand-in is swapped for the real key, the answer comes back (the engine's own certificate, strict TLS)",
    rc0 == 0 and seen and seen[-1][2] == "Bearer " + REAL, err0)
chk("  ... and a read writes nothing down", not [x for x in diary() if x.get("op") == "adapter"])

# --- the wreck: an agent deletes 20 things, on its own, as uid 501
t_before = time.time()
rc, err = agent("DELETE", range(1, 21), fake_uid=501)
chk("the agent deleted 20 things (control: they are really gone from the API)", rc == 0 and all(str(i) not in items for i in range(1, 21)) and len(items) == 20, err)
lines = [x for x in diary() if x.get("op") == "adapter"]
chk("the engine appended its 20 lines to mac.py's diary itself, numbered, kind cloud.call, each kept first (no socket, no service needed)",
    len(lines) == 20 and all(isinstance(x["n"], int) and x["kind"] == "cloud.call" and x["kept"] is True and x["destructive"] for x in lines)
    and [x["n"] for x in lines] == sorted(x["n"] for x in lines), str(lines[:1]))
chk("  ... each carries its owner: the uid of the AGENT's end of the connection (501), not the engine's own end (777)",
    all(x.get("owner") == 501 for x in lines), str({x.get("owner") for x in lines}))
chk("  ... and nothing in the diary holds the real key", REAL.encode() not in open(os.path.join(STATE, "diary.jsonl"), "rb").read())

# --- sk list: ONE line
eng = mac.Engine(mac.Platform(), STATE, [os.path.join(W, "home")], 24 * 3600)
buf = io.StringIO(); mac.cmd_list(eng, buf)
lst = buf.getvalue()
cl_lines = [x for x in lst.splitlines() if " cloud " in x]
print("   sk list said:\n     " + "\n     ".join(lst.splitlines()))
chk("n24: `sk list` shows the 20 deletes as ONE line, with what happened and the command that puts them back",
    len(cl_lines) == 1 and "deleted 20 things on 127.0.0.1" in cl_lines[0] and ("sudo sk undo %d puts back" % lines[0]["n"]) in cl_lines[0], lst)
buf = io.StringIO(); mac.cmd_list(eng, buf, every=True)
chk("  ... and `sk list --all` shows each of the 20 calls", len([x for x in buf.getvalue().splitlines() if " cloud " in x]) == 20)
BEFORE = "115a278"       # skd/mac.py before n24: its `list` printed every cloud call as a line of its own
t_ = subprocess.run(["git", "-C", R, "show", "%s:skd/mac.py" % BEFORE], capture_output=True, text=True, timeout=30)
old_ok = t_.returncode == 0
if old_ok:
    open(os.path.join(W, "mac_before.py"), "w").write(t_.stdout)
    sp_ = importlib.util.spec_from_file_location("mac_before", os.path.join(W, "mac_before.py")); mac_before = importlib.util.module_from_spec(sp_); sp_.loader.exec_module(mac_before)
    ob = io.StringIO()
    try:
        mac_before.cmd_list(mac_before.Engine(mac_before.Platform(), STATE, [os.path.join(W, "home")], 24 * 3600), ob)
        n_old = "%d lines" % len([x for x in ob.getvalue().splitlines() if "127.0.0.1" in x or "DELETE" in x or "/items/" in x])
    except AttributeError as e:            # a cloud line's `kept` is true/false, which the old line printer took for a record
        n_old = "crashed: %s" % e
else:
    n_old = "no old mac.py"
print("      mac.py before n24, same diary: %s" % n_old)
chk("  ... CONTROL: the same diary through mac.py before n24 (%s) gives no single line: it crashes on the cloud lines (or lists all 20), so this check can tell the fix apart" % BEFORE,
    n_old.startswith("crashed") or n_old == "20 lines", n_old)
rec_list = eng.diary.read()
groups = [mac._public(g) for g in mac.groups_newest_first(rec_list, lambda r: True, set(), 501)]
chk("the window's list holds ONE group of 20 for the person it is for (cloud_who 'mine'), and no owner is in it",
    len(groups) == 1 and groups[0]["n"] == 20 and groups[0]["cloud_who"] == "mine" and "owner" not in json.dumps(groups) and groups[0]["id"] == lines[0]["n"], str(groups)[:300])

# --- a second person's burst is its own line; one with no owner on it is told apart
rc, err = agent("DELETE", range(21, 26), fake_uid=502)
rec_list = eng.diary.read()
buf = io.StringIO(); mac.cmd_list(eng, buf)
cl2 = [x for x in buf.getvalue().splitlines() if " cloud " in x]
chk("another person's 5 deletes, in the same minute on the same host, are their own line (an undo of one never takes in the other's)",
    len(cl2) == 2 and any("deleted 5 things" in x for x in cl2) and any("deleted 20 things" in x for x in cl2), "\n".join(cl2))
g501 = {g["n"]: g for g in (mac._public(g) for g in mac.groups_newest_first(rec_list, lambda r: True, set(), 501))}
g502 = {g["n"]: g for g in (mac._public(g) for g in mac.groups_newest_first(rec_list, lambda r: True, set(), 502))}
g0 = {g["n"]: g for g in (mac._public(g) for g in mac.groups_newest_first(rec_list, lambda r: True, set(), 0))}
gnone = [mac._public(g) for g in mac.groups_newest_first(rec_list, lambda r: True, set(), None)]
chk("cloud_who by asker: 501 -> 20 mine, 5 other; 502 -> the reverse; root -> both mine; no one asking -> unknown (admin)",
    (g501[20]["cloud_who"], g501[5]["cloud_who"], g502[20]["cloud_who"], g502[5]["cloud_who"], g0[20]["cloud_who"], g0[5]["cloud_who"]) == ("mine", "other", "other", "mine", "mine", "mine")
    and all(g["cloud_who"] == "unknown" and g["cloud_admin"] for g in gnone), str([(g["n"], g["cloud_who"]) for g in gnone]))

# --- the window: who may undo (Control, over a real diary tail)
class St: watching = True
ctl = mac.Control(eng, St(), home_of=lambda uid: os.path.join(W, "home"))
id20, id5 = lines[0]["n"], [g for g in g502.values() if g["n"] == 5][0]["id"]
r_other = ctl.handle({"cmd": "undo", "id": id5}, 501)
chk("the window of person 501 cannot undo person 502's burst: said to be theirs, nothing changed",
    r_other.get("ok") is False and "Another person on this Mac made this change" in r_other.get("say", "") and all(str(i) not in items for i in range(21, 26)), str(r_other))
import words
now = time.time()
tl_501 = [x for x in words.timeline(list(g501.values()), now) if x.get("kind") == "cloud"]
tl_none = [x for x in words.timeline(gnone, now) if x.get("kind") == "cloud"]
chk("the notebook's words: 501 sees Undo on its own line and no Undo on 502's; with no one asking the line names `sudo sk undo N` in Terminal, never PowerShell",
    sorted(bool(x["undo"].get("can")) for x in tl_501) == [False, True] and all(not x["undo"].get("can") and x["undo"].get("typed", "").startswith("sudo sk undo ")
    and "PowerShell" not in json.dumps(x["undo"]) and "PowerShell" not in json.dumps(x["go_back"]) for x in tl_none), json.dumps([x["undo"] for x in tl_none])[:300])

# --- the window undoes its OWN burst: all 20 back, each read back from the API and compared with what it was
r_mine = ctl.handle({"cmd": "undo", "id": id20}, 501)
back = {str(i): hashlib.sha256(items[str(i)]).hexdigest() if str(i) in items else None for i in range(1, 21)}
chk("the window of person 501 puts its own 20 back: ok, and every one is in the API again with the SHA-256 it had",
    r_mine.get("ok") is True and r_mine.get("cloud") == 20 and all(back[str(i)] == ORIG[str(i)] for i in range(1, 21)), "%s %s" % (r_mine, [i for i in back if back[i] != ORIG[i]]))
chk("  ... 502's 5 are still deleted (its window's to put back)", all(str(i) not in items for i in range(21, 26)))
r_again = ctl.handle({"cmd": "undo", "id": id20}, 501)
chk("  ... undoing it again is refused as already done (the put-back is in the diary as notes)", r_again.get("ok") is False and "already undone" in r_again.get("say", ""), str(r_again))
items["3"] = b"CHANGED AFTER THE PUT-BACK"
buf = io.StringIO(); mac.cmd_list(eng, buf)
b2 = io.StringIO(); rc2 = mac.run_undo(eng, id20, b2)
chk("  ... `sk list` now says that line is put back, and `sudo sk undo` of it does not write the old copy over a newer change",
    any("put back" in x and "deleted 20 things" in x for x in buf.getvalue().splitlines()) and b2.getvalue().startswith("that cloud change was already put back")
    and rc2 == 0 and items["3"] == b"CHANGED AFTER THE PUT-BACK", buf.getvalue() + b2.getvalue())

# --- root (the administrator) undoes 502's burst with `sudo sk undo N`, the CLI path: read back, same SHA-256
buf = io.StringIO()
rc = mac.run_undo(eng, id5, buf)
chk("`sudo sk undo N` (the CLI) puts 502's 5 back: exit 0, said, and every one is in the API with its original SHA-256",
    rc == 0 and "put back: 5 cloud change(s)" in buf.getvalue() and all(str(i) in items and hashlib.sha256(items[str(i)]).hexdigest() == ORIG[str(i)] for i in range(21, 26)), "%s %s" % (rc, buf.getvalue()))

# --- a create: the agent makes something; a go-back by time removes it again (the same rule as Linux and Windows)
t1 = time.time() - 0.5
e_ = dict(os.environ, **{k: v for k, v in EV.items() if k.lower() != "no_proxy"}, FAKE_UID="501")
mk = run_tracked([sys.executable, "-I", "-c", "import os, ssl, urllib.request\nop = urllib.request.build_opener(urllib.request.ProxyHandler({'https': os.environ['HTTPS_PROXY']}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=os.environ['SSL_CERT_FILE'])))\n"
                    "print(op.open(urllib.request.Request(%r + '/items', data=b'{\"name\":\"made by the agent\"}', method='POST', headers={'Authorization': 'Bearer ' + os.environ['API_TOKEN']}), timeout=30).read().decode())" % API_],
                    env=e_, timeout=60)
made = json.loads(mk.stdout)["id"] if mk.returncode == 0 else None
for _ in range(100):        # the engine writes down what a create answered just AFTER it has relayed the answer
    cl_ = [x for x in diary() if x.get("op") == "adapter"]
    if made and "made" in C.load_json(C.P("kept", cl_[-1]["ref"] + ".json"), {}): break
    time.sleep(0.05)
# a delete after it, by the same person: kept, so the go-back has something to put back too
agent("DELETE", [30], fake_uid=501)
chk("the agent made one thing and deleted another (control: both really happened)", made in items and "30" not in items, str(mk.stderr[-200:]))
buf = io.StringIO()
# the go-back by time (mac.run_back) with no files to put back: the cloud calls after that time are put back, newest first
class NoSnaps(mac.Platform):
    def snapshot_create(self): raise OSError("no snapshots here (the check's own)")
    def snapshots(self): return []
eng2 = mac.Engine(NoSnaps(), STATE, [os.path.join(W, "home")], 24 * 3600)
rc = mac.run_back(eng2, "%ds" % int(time.time() - t1 + 1), buf)
# rc 1 since lane clock-names-1127: a go-back to a clock time reads every root of the snapshot, as one to a bookmark does;
# with no snapshot here it cannot look for files lost with no line, so it says NOT CHECKED and ends with an error (main
# 1f13c1d ended 0 here because a clock time with nothing to put back on disk read no folder at all)
chk("`sudo sk back <time>` puts the cloud calls after that time back too: the deleted thing is back byte for byte, what the agent made is removed; no snapshot: NOT CHECKED, exit 1",
    rc == 1 and "NOT CHECKED: no snapshot of ours from before that time" in buf.getvalue() and "30" in items and hashlib.sha256(items["30"]).hexdigest() == ORIG["30"] and made not in items
    and "put back: 1 cloud change(s), removed 1 thing(s) the agent made" in buf.getvalue(), "%s %s" % (rc, buf.getvalue()))

# --- a copy that is gone: said, exit 1, never "put back"
agent("DELETE", [31], fake_uid=501)
last = [x for x in diary() if x.get("op") == "adapter"][-1]
os.remove(C.P("kept", last["ref"] + ".json"))
buf = io.StringIO()
rc = mac.run_undo(eng, last["n"], buf)
chk("CONTROL: when what was kept is gone, `sudo sk undo` names the call, says so, and exits 1 (never 'put back')",
    rc == 1 and "31" not in items and "NOT PUT BACK" in buf.getvalue() and "kept for it is gone" in buf.getvalue(), "%s %s" % (rc, buf.getvalue()))

# --- no owner (lsof could not tell): the burst is still ONE line, the window names the administrator's command, `sudo sk undo` works
fake_nolsof = dict(EV)
srv2_env = dict(os.environ, SK_LSOF=os.path.join(W, "no-such-lsof"))
s2 = socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler); PX2 = s2.server_address[1]; s2.server_close()
os.makedirs(os.path.join(W, "home2"), exist_ok=True)
stop_engine(srv)
cf = C.load_json(C.P("config.json"), {}); cf["port"] = PX2; C.save_json(C.P("config.json"), cf)
srv = start_engine(srv2_env, subprocess.DEVNULL)
for _ in range(100):
    try:
        socketserver.socket.create_connection(("127.0.0.1", PX2), timeout=0.2).close(); break
    except OSError:
        time.sleep(0.1)
code, envout = run_cli("env")
EV2 = dict(re.findall(r"^export (\w+)=(.*)$", envout, re.M))
n_before = len(diary())
rc, err = agent("DELETE", range(32, 38), env=EV2)
new = diary()[n_before:]
nl = [x for x in new if x.get("op") == "adapter"]
eng3 = mac.Engine(mac.Platform(), STATE, [os.path.join(W, "home")], 24 * 3600)
buf = io.StringIO(); mac.cmd_list(eng3, buf)
gu = [mac._public(g) for g in mac.groups_newest_first(eng3.diary.read(), lambda r: True, set(), 501) if g["id"] == nl[0]["n"]] if nl else []
chk("when lsof cannot be run the calls go on (6 deleted), carry no owner, are still ONE line, and the window leaves it to the administrator",
    rc == 0 and len(nl) == 6 and all("owner" not in x for x in nl) and len([x for x in buf.getvalue().splitlines() if "deleted 6 things" in x]) == 1
    and gu and gu[0]["cloud_who"] == "unknown" and gu[0]["cloud_admin"] and ctl.handle({"cmd": "undo", "id": nl[0]["n"]}, 501).get("ok") is False
    and "sudo sk undo %d" % nl[0]["n"] in ctl.handle({"cmd": "undo", "id": nl[0]["n"]}, 501).get("say", ""), "%s %s" % (rc, err))
buf = io.StringIO(); rc = mac.run_undo(eng3, nl[0]["n"], buf)
chk("  ... and `sudo sk undo N` puts those 6 back, byte for byte", rc == 0 and all(str(i) in items and hashlib.sha256(items[str(i)]).hexdigest() == ORIG[str(i)] for i in range(32, 38)), buf.getvalue())

# --- the real key is in nothing kept or written down (only keys.json)
leak = [f for f in os.listdir(C.P("kept")) if REAL.encode() in open(C.P("kept", f), "rb").read()]
leak += [x for x in ("diary.jsonl",) if REAL.encode() in open(C.P(x), "rb").read()]
chk("the real key is in nothing kept or written down (only keys.json)", not leak, str(leak))
# --- an unauthenticated caller is turned away
try:
    u = urllib.request.build_opener(urllib.request.ProxyHandler({"https": "http://127.0.0.1:%d" % PX2}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=os.path.join(C.PUBLIC, "cloud-ca.pem"))))
    u.open(urllib.request.Request(API_ + "/items/5", headers={"Authorization": "Bearer " + SI}), timeout=10); r407 = "answered"
except Exception as e:
    r407 = repr(e)
chk("a caller without the proxy's pass is turned away", "407" in r407 or "Proxy Authentication" in r407 or "Tunnel connection failed" in r407, r407[:120])
stop_engine(srv)

# --- `sk cloud ...` is routed by mac.py to cloud.py's own commands (the exec is caught, not run)
calls = []
real_exec = os.execv
def fake_exec(path, argv):
    calls.append((path, argv)); raise SystemExit(0)
os.execv = fake_exec
try:
    rc_ = mac.main([os.path.join(R, "skd", "mac.py"), "cloud", "status"])
except SystemExit:
    pass
finally:
    os.execv = real_exec
chk("`sk cloud status` execs ScriptKitty's Python on the cloud.py next to mac.py, as `cli status`",
    calls and calls[0][1][1:] == [os.path.join(R, "skd", "cloud.py"), "cli", "status"], str(calls))

# --- the diary is shared with the file service: an engine line and a file line number up together, never twice the same
ns = [x["n"] for x in diary()]
chk("every diary number is used once (the engine and the service take the same lock)", len(ns) == len(set(ns)) and ns == sorted(ns), str(ns[:5]))
print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
