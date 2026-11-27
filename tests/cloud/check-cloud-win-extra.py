# Check of the cloud engine on its WINDOWS code path, run on the Pi with fakes (nothing here touches Windows).
# Real: cloud.py whole with cloud.WIN = True (its serve() as a separate process, the exclusive-port bind, the
# certificates made by skd/cloudcert.py with openssl forbidden, the diary line written straight into win.py's diary),
# win.py's own `sk cloud ...` route, its Cli go-back (back_to, undo, list), Python's strict TLS as the agent.
# Made up: the platform (a Fake, as tests/win/check-win.py has it), the API (a tiny REST store behind TLS from a
# test CA made by the real openssl, so the upstream side does not depend on the code under test).
# NOT covered, and only the VM run can say: icacls/ACLs, the scheduled task, IsUserAnAdmin, SO_EXCLUSIVEADDRUSE,
# Windows' own certificate store, the embeddable Python's import path.
import sys, os, json, io, ssl, shutil, subprocess, threading, time, http.server, socketserver, importlib.util, urllib.request, zipfile, re
sys.dont_write_bytecode = True
if len(sys.argv) != 2 or sys.argv[1] in ("-h", "--help"):
    print("usage: python3 check-cloud-win-extra.py WORK_DIR\n  WORK_DIR is a folder the check may fill (it is created if missing); pi-suites runs this through check-cloud-win-extra.sh, which makes one.", file=sys.stderr)
    sys.exit(2)
W = sys.argv[1]
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
STATE = os.path.join(W, "state")
os.makedirs(W, exist_ok=True)
os.environ.update(SK_STATE=STATE, SK_CLOUD_HOME=os.path.join(STATE, "cloud"), SK_CLOUD_PUBLIC=os.path.join(W, "ca-public"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import procguard          # the engine process this check starts is stopped on every way out (see procguard.py)
procguard.install()
sys.path.insert(0, os.path.join(R, "skd"))
import cloud as C, cloudcert as CC
import win
C.WIN = True
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, "" if cond else extra), flush=True)   # detail only on a failure: it may hold the made-up proxy pass

def openssl_forbidden(*a):
    raise AssertionError("the Windows path asked for the openssl command")
C.openssl = openssl_forbidden

# --- the platform: a Fake, as in tests/win/check-win.py (one volume, no shadow copies needed for deletes)
class Fake(win.Platform):
    is_windows = False
    def __init__(self, vol, state):
        self.vol, self._state, self.clock = vol, state, 100000.0
    def now(self):
        self.clock += 0.001
        return self.clock
    def state_dir(self): return self._state
    def volume_of(self, path): return self.vol
    def store_dir(self, path): return os.path.join(self.vol, ".scriptkitty")
vol = os.path.join(W, "vol"); root = os.path.join(vol, "Users", "alex"); os.makedirs(root)

def sk(*argv, stdin=None):
    """`sk cloud ...` as win.py's main routes it -> (exit code, output)."""
    o, so, si = io.StringIO(), sys.stdout, sys.stdin
    sys.stdout = o
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    try:
        try:
            code = win.main(["cloud"] + list(argv))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            o.write(str(e.code) if not isinstance(e.code, int) else "")
    finally:
        sys.stdout, sys.stdin = so, si
    return code, o.getvalue()

# --- the fake API behind TLS from a test CA made by the real openssl
REAL = "REAL-TOKEN-" + "x" * 12
items, seen = {"5": b'{"name":"five"}', "6": b'{"name":"six","n":6}', "7": b"seven"}, []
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
            i = str(100 + len(items)); items[i] = body; return self.out(201, b'{"id":"%s"}' % i.encode())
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
def o(*a): subprocess.run(["openssl"] + list(a), check=True, capture_output=True)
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
AP = https.server_address[1]
API_ = "https://127.0.0.1:%d" % AP

# --- certificates: made by cloudcert.py, judged by the real openssl and by Python's strict TLS (these can fail)
T = os.path.join(W, "certs"); os.makedirs(T)
CC.make_ca(os.path.join(T, "ca.key"), os.path.join(T, "ca.pem"))
CC.make_leaf(os.path.join(T, "ca.key"), os.path.join(T, "ca.pem"), "api.example.test", os.path.join(T, "d.pem"))
CC.make_leaf(os.path.join(T, "ca.key"), os.path.join(T, "ca.pem"), "127.0.0.1", os.path.join(T, "i.pem"))
v1 = subprocess.run(["openssl", "verify", "-CAfile", os.path.join(T, "ca.pem"), os.path.join(T, "d.pem")], capture_output=True, text=True)
v2 = subprocess.run(["openssl", "verify", "-CAfile", os.path.join(T, "ca.pem"), os.path.join(T, "i.pem")], capture_output=True, text=True)
chk("cloudcert: the real openssl accepts a DNS leaf and an IP leaf signed by its CA", v1.stdout.strip().endswith("OK") and v2.stdout.strip().endswith("OK"), v1.stdout + v1.stderr + v2.stderr)
other = os.path.join(W, "othercerts"); os.makedirs(other)
CC.make_ca(os.path.join(other, "ca.key"), os.path.join(other, "ca.pem"))
v3 = subprocess.run(["openssl", "verify", "-CAfile", os.path.join(other, "ca.pem"), os.path.join(T, "d.pem")], capture_output=True, text=True)
chk("  ... CONTROL: a different CA does not accept it (the check can say no)", v3.returncode != 0 and "OK" not in v3.stdout.replace("error", ""), v3.stdout[:120])
txt = subprocess.run(["openssl", "x509", "-in", os.path.join(T, "d.pem"), "-noout", "-text"], capture_output=True, text=True).stdout
chk("  ... leaf: CA:FALSE, serverAuth, the name in the SAN; CA: CA:TRUE and keyCertSign", "CA:FALSE" in txt and "TLS Web Server Authentication" in txt
    and "DNS:api.example.test" in txt and "CA:TRUE" in subprocess.run(["openssl", "x509", "-in", os.path.join(T, "ca.pem"), "-noout", "-text"], capture_output=True, text=True).stdout)

# --- sk cloud setup / add-key / env, through win.py's route, as an administrator would
code, setup_out = sk("setup", "--trust-system")
chk("setup (Windows path, openssl forbidden): exit 0, a CA, a pass, a CA copy for the agent, and --trust-system refused in words",
    code == 0 and os.path.exists(C.P("ca.pem")) and os.path.exists(os.path.join(C.PUBLIC, "cloud-ca.pem"))
    and "Not done: on Windows the certificate is never added" in setup_out and C.P("config.json") in setup_out
    and "$env:HTTPS_PROXY" not in setup_out and "sk:" not in setup_out and C.load_json(C.P("config.json"), {}).get("token", "?") not in setup_out
    and "sk cloud env" in setup_out, "%s %s" % (code, setup_out[:300]))
code, shown = sk("setup", "--show")
chk("setup --show (an elevated console asking for it) prints the lines with the pass; plain setup never did",
    code == 0 and "$env:HTTPS_PROXY" in shown and C.load_json(C.P("config.json"), {}).get("token", "?") in shown, shown[:200])
code, keyout = sk("add-key", "API_TOKEN", "--host", "127.0.0.1", stdin=REAL + "\n")
keys = C.load_keys(); SI = keys["API_TOKEN"]["standin"]
chk("add-key prints the stand-in and never the real key", code == 0 and SI in keyout and REAL not in keyout, keyout)
code, envout = sk("env")
chk("env (PowerShell form): proxy with the pass, the CA file in all five variables, the stand-in; no bash 'export'",
    code == 0 and re.search(r"^\$env:HTTPS_PROXY = 'http://sk:[^@']+@127\.0\.0\.1:\d+'$", envout, re.M)
    and all(("$env:%s = '%s'" % (v, os.path.join(C.PUBLIC, "cloud-ca.pem"))) in envout for v in
            ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE", "AWS_CA_BUNDLE"))
    and ("$env:API_TOKEN = '%s'" % SI) in envout and "export " not in envout and REAL not in envout, envout[:300])
code, cmdout = sk("env", "--shell=cmd")
code, bashout = sk("env", "--shell=bash")
chk("env --shell=cmd and --shell=bash give the same variables in their own form", 'set "SSL_CERT_FILE=' in cmdout and "export SSL_CERT_FILE=" in bashout
    and ("set \"API_TOKEN=%s\"" % SI) in cmdout)

# --- the engine as the scheduled task would run it: `cloud.py serve` in its own process, on the Windows path
cf = C.load_json(C.P("config.json"), {})
s_ = socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler); PX = s_.server_address[1]; s_.server_close()
cf.update(port=PX, upstream_ca=U("ca.pem")); C.save_json(C.P("config.json"), cf)
TOK = cf["token"]
srv = procguard.start_engine(os.path.join(R, "skd"), "WIN", dict(os.environ))
for _ in range(100):
    try:
        socketserver.socket.create_connection(("127.0.0.1", PX), timeout=0.2).close(); break
    except OSError:
        time.sleep(0.1)
code, st = sk("status")
chk("status: running; the held key is named; the real key is not", "running on 127.0.0.1:%d" % PX in st and "API_TOKEN" in st and REAL not in st, st)
chk("serve() on the Windows path writes its log to cloud.log, not to a console that is not there", os.path.exists(C.P("cloud.log"))
    and "listening on 127.0.0.1:%d" % PX in open(C.P("cloud.log")).read())

# --- the agent: Python with strict TLS, only what `sk cloud env` gave it
CA = os.path.join(C.PUBLIC, "cloud-ca.pem")
def agent(method, path, data=None, token=SI, cafile=CA):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"https": "http://sk:%s@127.0.0.1:%d" % (TOK, PX)}),
                                     urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=cafile)))
    rq = urllib.request.Request(API_ + path, data=data, method=method, headers={"Authorization": "Bearer " + token})
    try:
        r = op.open(rq, timeout=20); return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, repr(e).encode()
st_, body = agent("GET", "/items/5")
chk("a read through the engine: the stand-in is swapped for the real key, the answer comes back (the engine's own certificate, strict TLS)",
    st_ == 200 and b"five" in body and seen[-1][2] == "Bearer " + REAL, "%s %s" % (st_, body[:100]))
st_, body = agent("GET", "/items/5", cafile=U("ca.pem"))
chk("CONTROL: with a CA that is not the engine's the same call is refused by TLS (the CA file is what makes it work)", st_ == 0 and b"CERTIFICATE" in body.upper(), "%s %s" % (st_, body[:120]))

# --- the wreck: files and one cloud resource, then the Windows go-back
k = win.Keeper(Fake(vol, STATE), win.Config(roots=[root], state=STATE))
out = []
cli = win.Cli(k, say=out.append)
plat = k.plat
f1 = os.path.join(root, "notes.txt"); open(f1, "wb").write(b"my notes v1")
k.scan()
t0 = plat.now()
os.remove(f1); t = plat.now(); k.handle([(win.REMOVED, f1, t)])
st1, _ = agent("DELETE", "/items/6")
st2, _ = agent("PUT", "/items/5", data=b'{"name":"FIVE CHANGED"}')
st3, b3 = agent("POST", "/items", data=b'{"name":"made by the agent"}'); made = json.loads(b3)["id"]
chk("wrecked: the file is gone, item 6 deleted, item 5 overwritten, one thing made (control: all of it is really changed)",
    not os.path.exists(f1) and "6" not in items and items["5"] == b'{"name":"FIVE CHANGED"}' and made in items and (st1, st2, st3) == (204, 200, 201), str((st1, st2, st3)))
lines = [json.loads(x) for x in open(os.path.join(STATE, "diary.jsonl"))]
cl = [x for x in lines if x.get("op") == "adapter"]
for _ in range(100):        # the engine writes down what a create answered just AFTER it has relayed the answer (as on Linux)
    if "made" in C.load_json(C.P("kept", cl[-1]["ref"] + ".json"), {}): break
    time.sleep(0.05)
chk("the engine wrote its lines into win.py's diary itself, numbered, between the file lines (no socket on Windows)",
    len(cl) == 3 and all(isinstance(x["n"], int) and x["kind"] == "cloud.call" for x in cl) and any(x["op"] == "delete" for x in lines)
    and [x["n"] for x in lines] == sorted(x["n"] for x in lines), str([(x["n"], x["op"]) for x in lines]))
chk("  ... the delete and the overwrite say they were kept first", [x["kept"] for x in cl[:2]] == [True, True] and cl[0]["destructive"], str(cl[0]))
k2 = win.Keeper(Fake(vol, STATE), win.Config(roots=[root], state=STATE))        # the service starting up over a diary with cloud lines in it
chk("the file service's own start-up reads a diary with cloud lines in it (a cloud line's 'kept' is true/false, not a record)", k2 is not None)
cli2 = win.Cli(k2, say=out.append)
cli2.list(10)
chk("sk list shows the cloud lines as sentences, marked kept", any(" cloud " in x and "DELETE https://127.0.0.1" in x and x.rstrip().endswith("kept") for x in out), "\n".join(out[-4:]))
chk("sk cloud list shows them too", "DELETE https://127.0.0.1" in sk("list")[1] and "[kept]" in sk("list")[1])
out.clear()
rc = cli.back_to(t0)
print("   sk back said:\n     " + "\n     ".join(out))
def r2(rc, out):
    """gate R2 (11-27): this fake makes no shadow copies, so a go-back cannot look for files lost with no line: it says
    NOT CHECKED and ends 1, with nothing else wrong"""
    return (rc == 1 and any(x.startswith("NOT CHECKED: no shadow copy of ours") for x in out)
            and any("not put back: 0 (and not every place was checked" in x for x in out))
chk("sk back <time>: the file is back (exit 1 only for NOT CHECKED: this fake makes no shadow copy)",
    r2(rc, out) and open(f1, "rb").read() == b"my notes v1", "rc %s" % rc)
chk("  ... item 6 is back byte for byte", items.get("6") == b'{"name":"six","n":6}', repr(items.get("6")))
chk("  ... item 5 is back as it was before the overwrite", items.get("5") == b'{"name":"five"}', repr(items.get("5")))
chk("  ... what the agent made is removed again, and the reply says so", made not in items and any("removed 1 thing" in x for x in out) and any("put back: 2 cloud change(s)" in x for x in out), str(out[-3:]))
items["6"] = b"CHANGED AFTER THE GO-BACK"
out.clear()
rc = cli.back_to(t0)
chk("CONTROL: the same go-back typed again does not put the old cloud copy over a newer change (already put back, noted in the diary)",
    items["6"] == b"CHANGED AFTER THE GO-BACK" and r2(rc, out) and not any("cloud change" in x for x in out), "%s %s" % (rc, out))
# sk undo N on one cloud line
st4, _ = agent("DELETE", "/items/7")
n7 = [json.loads(x) for x in open(os.path.join(STATE, "diary.jsonl"))][-1]
out.clear()
rc = cli.undo(n7["n"])
chk("sk undo N on a cloud line puts that one thing back", rc == 0 and items.get("7") == b"seven" and st4 == 204 and any("put back: 1 cloud change(s)" in x for x in out), str(out))
# a copy that is gone: said, exit 1, never "put back"
t1 = plat.now()
st5, _ = agent("DELETE", "/items/5")
n5 = [json.loads(x) for x in open(os.path.join(STATE, "diary.jsonl"))][-1]
os.remove(C.P("kept", n5["ref"] + ".json"))
out.clear()
rc = cli.undo(n5["n"])
chk("CONTROL: when what was kept is gone, the go-back names the call, says so, and exits 1 (never 'put back')",
    rc == 1 and "5" not in items and any("NOT PUT BACK" in x and "kept for it is gone" in x for x in out), "%s %s" % (rc, out))
leak = [f for f in os.listdir(C.P("kept")) if REAL.encode() in open(C.P("kept", f), "rb").read()]
leak += [x for x in ("diary.jsonl",) if REAL.encode() in open(C.P(x), "rb").read()] + (["state diary"] if REAL.encode() in open(os.path.join(STATE, "diary.jsonl"), "rb").read() else [])
chk("the real key is in nothing kept or written down (only keys.json)", not leak, str(leak))

# --- the proxy must not be hijackable and an unauthenticated caller is turned away, as on Linux
try:
    u = urllib.request.build_opener(urllib.request.ProxyHandler({"https": "http://127.0.0.1:%d" % PX}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=CA)))
    u.open(urllib.request.Request(API_ + "/items/5", headers={"Authorization": "Bearer " + SI}), timeout=10); r407 = "answered"
except Exception as e:
    r407 = repr(e)
chk("a caller without the proxy's pass is turned away", "407" in r407 or "Proxy Authentication" in r407 or "Tunnel connection failed" in r407, r407[:120])
procguard.stop_one(srv)

# --- packaging: the Windows installer carries the engine; its uninstall removes the task; the engine is in its own block
import base64
os.makedirs(os.path.join(W, "dist"), exist_ok=True)
b = subprocess.run(["bash", os.path.join(R, "packaging", "bundle.sh"), "--url", "https://example.invalid/sk", "--out", os.path.join(W, "dist")], capture_output=True, text=True)
ps1 = open(os.path.join(W, "dist", "install-win.ps1"), newline="").read()
zb = re.search(r"^\$SK_ZIP_B64 = '([^']+)'", ps1, re.M)
zf = os.path.join(W, "win.zip")
if zb:
    open(zf, "wb").write(base64.b64decode(zb.group(1)))
names = zipfile.ZipFile(zf).namelist() if zb else []
same = zb and all(zipfile.ZipFile(zf).read(n) == open(os.path.join(R, "skd", n), "rb").read() for n in ("win.py", "cloud.py", "cloudcert.py") if n in names)
chk("bundle.sh: win.py, cloud.py and cloudcert.py travel in the Windows installer, byte for byte the source", b.returncode == 0 and {"win.py", "cloud.py", "cloudcert.py"} <= set(names) and same, b.stderr[-200:])
chk("install-win.ps1: copies the engine files in one marked block, and its uninstall stops and removes the ScriptKittyCloud task",
    "# ---- cloud engine" in ps1 and "'cloud.py', 'cloudcert.py'" in ps1 and "Unregister-ScheduledTask -TaskName 'ScriptKittyCloud'" in ps1)
print("%d ok, %d FAIL" % (ok, bad))
