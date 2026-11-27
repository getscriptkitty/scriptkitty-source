# Windows only: the engine's upstream TLS when Windows has not fetched the site's root yet (found on the fresh VM: 502, call unprotected).
# Real: cloud.py's send() and win_prime_chain(), Python's strict TLS against a server whose CA is not in the system store.
# Made up: the hook (_run_prime) - here it "teaches the store" the fake CA the way Windows' own chain builder does.
# NOT covered: the websocket (upgrade) path has the same retry but no check here. Only the VM run says: that the hidden PowerShell HEAD really makes Windows fetch Let's Encrypt's root.
import sys, os, ssl, subprocess, threading, http.server, socketserver
sys.dont_write_bytecode = True
W = sys.argv[1]
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
os.environ.update(SK_STATE=os.path.join(W, "state"), SK_CLOUD_HOME=os.path.join(W, "cloud"))
sys.path.insert(0, os.path.join(R, "skd"))
import cloud as C
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, "" if cond else extra), flush=True)
def o(*a): subprocess.run(["openssl"] + list(a), check=True, capture_output=True)
U = lambda x: os.path.join(W, x)
o("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", U("ca.key"))
open(U("ca.cnf"), "w").write("[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=fake root\n[v3]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign\nsubjectKeyIdentifier=hash\n")
o("req", "-x509", "-new", "-key", U("ca.key"), "-config", U("ca.cnf"), "-days", "2", "-out", U("ca.pem"))
o("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", U("s.key"))
o("req", "-new", "-key", U("s.key"), "-subj", "/CN=127.0.0.1", "-out", U("s.csr"))
open(U("ext"), "w").write("subjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
o("x509", "-req", "-in", U("s.csr"), "-CA", U("ca.pem"), "-CAkey", U("ca.key"), "-set_serial", "7", "-days", "2", "-extfile", U("ext"), "-out", U("s.crt"))
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
class TS(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True
srv = TS(("127.0.0.1", 0), H)
sx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); sx.load_cert_chain(U("s.crt"), U("s.key"))
srv.socket = sx.wrap_socket(srv.socket, server_side=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]
ran = []
def reset(): C._primed.clear(); ran.clear()

def hook_teaches(c):
    def f(host, port):
        ran.append((host, port)); c["upstream_ca"] = U("ca.pem")       # Windows' chain builder fetched the root: the store has it now
    return f
def hook_noop(host, port): ran.append((host, port))

# 1. Windows, first verify fails, hook runs, retry passes
C.WIN = True; reset(); c = {}
C._run_prime = hook_teaches(c)
try:
    st, _, body = C.fetch(c, "https", "127.0.0.1", PORT, "GET", "/", [], None); res = (st, body)
except Exception as e:
    res = repr(e)
chk("Windows: the first verify fails, Windows is asked once, the retry with a fresh context answers 200", res == (200, b"ok") and ran == [("127.0.0.1", PORT)], "%s %s" % (res, ran))
# 2. CONTROL: the hook does nothing -> still fails closed (never an unverified answer)
reset(); c2 = {}; C._run_prime = hook_noop
try:
    C.fetch(c2, "https", "127.0.0.1", PORT, "GET", "/", [], None); res2 = "answered"
except ssl.SSLCertVerificationError:
    res2 = "refused"
chk("CONTROL: when the hook does not make the root known, the call is still refused (verification stays on)", res2 == "refused" and len(ran) == 1, "%s %s" % (res2, ran))
# 3. a second failure inside the window does not run the hook again
try: C.fetch(c2, "https", "127.0.0.1", PORT, "GET", "/", [], None)
except ssl.SSLCertVerificationError: pass
chk("the hook runs at most once per host per 10 minutes", len(ran) == 1, str(ran))
# 4. not Windows: the hook is never asked
C.WIN = False; reset(); c3 = {}; C._run_prime = hook_teaches(c3)
try: C.fetch(c3, "https", "127.0.0.1", PORT, "GET", "/", [], None); res4 = "answered"
except ssl.SSLCertVerificationError: res4 = "refused"
chk("CONTROL: off Windows the hook is never run and the failure stands", res4 == "refused" and ran == [], "%s %s" % (res4, ran))
# 5. a host with shell characters is never handed to PowerShell
C.WIN = True; reset()
chk("a host name with odd characters is refused by the hook", not C.win_prime_chain("x;calc", 443) and not C.win_prime_chain("a b", 443) and ran == [])
print("%d ok, %d FAIL" % (ok, bad))
