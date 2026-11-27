#!/usr/bin/env python3
"""ScriptKitty's cloud engine: one generic go-between for the web and cloud calls of an AI agent.

The agent gets stand-ins instead of real keys and talks through this proxy (HTTPS_PROXY).  For every call:
  - a read (GET, HEAD, OPTIONS) passes straight through, with nothing written down;
  - a call that makes something passes straight through and gets a diary line;
  - a call that deletes or overwrites something waits while the thing is read and kept, then goes on, and gets
    a diary line that points at the kept copy.  A go-back (sk back, sk undo) hands that line back here and the
    copy is written back.
There are no connectors.  Every kind of call is handled by one recipe shape: how to read the thing before, how
to write it back.  The generic recipe (read the same address; write it back with PUT) is used unless a recipe is
kept for that kind of call.  A model can write one the first time a kind of call is met (optional, set in the
settings; the recipe stays on this machine and is reused with no model).  Nothing is ever refused or held for a
judgment: when no copy can be taken, the call goes on and the diary says it went on unprotected.

The real keys never leave this machine except inside the calls they belong to: a stand-in is swapped for its
key only in a call to a host the key was given for.  Standard library only, plus the openssl command (on Windows
not even that: skd/cloudcert.py makes the certificates).

WINDOWS (same commands, same behaviour; every difference is one of the seams marked "Windows seam" below)
  - Service: setup registers a scheduled task "ScriptKittyCloud" (SYSTEM, at boot, restarted when it stops) that
    runs this file's `serve`, as the file service is.  Its log is cloud.log in the cloud folder (a task has no
    console).  Uninstalling ScriptKitty removes the task.
  - Transport to the file service: none is needed, so none was built.  On Linux the engine reaches the service
    over its unix socket because the service is another process that owns the diary.  On Windows the diary is
    one file (win.py's Diary) that SYSTEM and the administrators alone can write, written under a lock every
    writer takes, and the cloud task runs as SYSTEM: it appends its line there itself (emit), and `sk back` /
    `sk undo` (win.py Cli) read the same file and hand each cloud line to undo() here.  No port, no token file,
    nothing a person could connect to.  The cost: the line is in the diary the moment emit returns, which is the
    same promise the Linux route makes ("before the call goes on").
  - The certificate: made by cloudcert.py (no openssl.exe on a clean Windows).  The agent is given the CA file in
    environment variables only (SSL_CERT_FILE, REQUESTS_CA_BUNDLE, NODE_EXTRA_CA_CERTS, AWS_CA_BUNDLE,
    CURL_CA_BUNDLE); it is NEVER added to the machine's root store (--trust-system is refused here).  The CA's key
    and the held keys live in a folder only SYSTEM and the administrators can open (win.py private_dir); the
    copy of the CA certificate the agent reads is in its own folder that everyone may read and only they may change.
  - The port is bound exclusively (SO_EXCLUSIVEADDRUSE): on Windows plain address reuse would let another program
    take the proxy's port while it runs.
  - Administrator: the commands that touch keys or the service (setup, add-key, env, undo) need an elevated
    PowerShell, as the Linux ones need sudo.

macOS (same commands as Linux, with sudo; every difference is one of the seams marked "Mac seam" below)
  - Service: a LaunchDaemon "com.scriptkitty.cloud" (root, at boot, kept alive) runs this file's `serve` with
    ScriptKitty's own Python.  `sudo sk cloud setup` loads it (launchctl), as Linux's setup enables the systemd unit.
    Uninstalling ScriptKitty takes it away.
  - Transport to the file service: none, as on Windows.  The service's window socket is open to every user (mode
    0666), so a command on it that writes the diary would be one more thing a person could reach; instead this
    engine, running as root, appends its line to the service's diary itself (skd/mac.py Diary, one flock every
    writer takes) before the call goes on.
  - The certificate: made by cloudcert.py (no dependence on the command line openssl, which is LibreSSL here).  The
    agent is given the CA file in environment variables only; it is NEVER added to the keychain (--trust-system is
    refused here), so no one on the Mac is asked to trust anything.  The CA copy is /Library/ScriptKitty-ca/
    cloud-ca.pem (a path with no spaces, so the lines `sk cloud env` prints paste into a shell as they are).
  - Which person made a call: the owner (uid) of the process on the other end of the connection, asked of lsof
    (a read-only look at the sockets, always on a Mac).  None whenever it cannot be told.
  - The real hosts' certificates are checked against the Mac's own bundle, /etc/ssl/cert.pem: the Python ScriptKitty
    brings has no CA file of its own."""

import base64, hashlib, hmac, http.client, json, os, re, secrets, select, socket, socketserver, ssl, subprocess, sys
import concurrent.futures, gzip, shutil, tempfile, threading, time, urllib.parse

WIN = os.name == "nt"      # Windows seam: tests set it True on the Pi to run the Windows code path
MAC = sys.platform == "darwin"   # Mac seam: tests set it True on the Pi to run the Mac code path (see "macOS" above)
_PD = os.environ.get("ProgramData", "C:\\ProgramData")

HOME = os.environ.get("SK_CLOUD_HOME", os.path.join(_PD, "ScriptKitty", "cloud") if WIN
                      else "/var/db/scriptkitty/cloud" if MAC else "/var/lib/scriptkitty/cloud")
PUBLIC = os.environ.get("SK_CLOUD_PUBLIC", os.path.join(_PD, "ScriptKitty-ca") if WIN
                        else "/Library/ScriptKitty-ca" if MAC else "/usr/local/share/scriptkitty")
SOCK = os.environ.get("SK_SOCK", "/run/scriptkitty.sock")
DEFAULTS = {
    "port": 8711,
    "quiet": ["api.anthropic.com", "api.openai.com", "generativelanguage.googleapis.com"],  # the agent's own model calls: no diary lines
    "tunnel": [],              # hosts passed through blind (no stand-ins swapped, nothing kept): gRPC, pinned clients
    "model_cmd": None,         # e.g. ["claude", "-p"]: reads a prompt on stdin, prints a recipe as JSON
    "model_timeout": 120,
    "upstream_ca": None,       # an extra CA file to trust for the real hosts (tests)
    "keep_hours": 24,
    "keep_max_mb": 64,         # a thing bigger than this is not kept (the diary says so)
    "token": None,             # set by setup: the proxy answers only callers that carry it
}
READS = {"GET", "HEAD", "OPTIONS", "TRACE"}
WORDS = re.compile(r"delete|remove|terminate|destroy|drop|purge|truncate|erase|wipe|revoke|detach|overwrite|replace|"
                   r"reset|deregister|unregister|disable|archive|cancel|clear|kill", re.I)
HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authorization", "proxy-authenticate", "te", "trailer",
       "transfer-encoding", "upgrade"}
NOT_CARRIED = HOP | {"content-length", "content-type", "content-md5", "content-encoding", "expect", "host",
                     "x-amz-content-sha256", "x-amz-date", "x-amz-decoded-content-length", "if-match", "if-none-match",
                     "if-unmodified-since", "if-modified-since", "accept-encoding"}
META = re.compile(r"^(content-type|content-encoding|content-language|content-disposition|cache-control|"
                  r"x-amz-meta-.*|x-goog-meta-.*|x-ms-meta-.*)$", re.I)
HOSTNAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$")
LIT = re.compile(r"^[A-Za-z_-]{1,40}$")
AUTH4 = re.compile(r"AWS4-HMAC-SHA256\s+Credential=([^/,\s]+)/(\d{8})/([^/]+)/([^/]+)/aws4_request,\s*"
                   r"SignedHeaders=([^,\s]+),\s*Signature=([0-9a-fA-F]+)")
LOCK = threading.Lock()
CTX = {}


def P(*a):
    return os.path.join(HOME, *a)


def log(*a):
    print("scriptkitty-cloud:", *a, file=sys.stderr, flush=True)


def cfg():
    c = dict(DEFAULTS)
    try:
        with open(P("config.json")) as f:
            c.update(json.load(f))
    except (OSError, ValueError):
        pass
    return c


def save_json(path, obj, mode=0o600):
    tmp = "%s.%d.tmp" % (path, threading.get_ident())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def host_ok(host, pats):
    host = (host or "").lower().rstrip(".")
    for pt in pats or []:
        pt = pt.lower()
        if host == pt or (pt.startswith("*.") and host.endswith(pt[1:])):
            return True
    return False


# ----------------------------------------------------------------------------------------------- keys, stand-ins

def load_keys():
    return load_json(P("keys.json"), {})


class Swap:
    """Stand-ins in one call, swapped for real keys only where the call goes to a host the key is given for."""

    def __init__(self, keys, host):
        self.pairs, self.others, self.used, self.wrong = [], [], set(), set()
        for name, k in keys.items():
            for s, r in ((k.get("standin"), k.get("secret")), (k.get("aws_standin_id"), k.get("aws_id"))):
                if s and r:
                    (self.pairs if host_ok(host, k.get("hosts")) else self.others).append((s, r, name))

    def text(self, s):
        for a, b, name in self.pairs:
            if a in s:
                s = s.replace(a, b)
                self.used.add(name)
        for a, _, name in self.others:
            if a in s:
                self.wrong.add(name)          # left as it is: the host will turn it away; the diary names it
        return s

    def header(self, name, v):
        if name.lower() == "authorization" and v[:6].lower() == "basic ":
            try:
                raw = base64.b64decode(v[6:].strip(), validate=True).decode("utf-8")
                new = self.text(raw)
                if new != raw:
                    return "Basic " + base64.b64encode(new.encode()).decode()
                return v
            except (ValueError, UnicodeDecodeError):
                pass
        return self.text(v)

    def body(self, b):
        if not b:
            return b
        for a, r, name in self.pairs:
            if a.encode() in b:
                b = b.replace(a.encode(), r.encode())
                self.used.add(name)
        return b

    def real_aws(self, kid):
        """An AWS key id as the agent sent it, or as it reads after the swap -> (real id, real secret, stand-in id)."""
        for a, b, name in self.pairs:
            k = load_keys().get(name) or {}
            if k.get("aws_id") and kid in (k.get("aws_standin_id"), k.get("aws_id")) and a == k.get("aws_standin_id"):
                return k["aws_id"], k.get("secret"), a
        return None, None, None


def _q(s, safe="-_.~"):
    return urllib.parse.quote(s, safe=safe)


def canon_query(query):
    out = []
    for part in query.split("&") if query else []:
        k, _, v = part.partition("=")
        out.append((_q(urllib.parse.unquote(k)), _q(urllib.parse.unquote(v))))
    return "&".join("%s=%s" % kv for kv in sorted(out))


def sigv4(method, path, query, hdrs, payload_hash, akid, secret, date8, region, service, signed):
    """AWS Signature V4 (a signing scheme, used by every AWS service and by many S3-like stores)."""
    canon_uri = (path or "/") if service == "s3" else _q(path or "/", safe="/~")
    canon_h = "".join("%s:%s\n" % (n, " ".join(str(hdrs.get(n, "")).split())) for n in signed)
    creq = "\n".join([method, canon_uri, canon_query(query), canon_h, ";".join(signed), payload_hash])
    amzdate = hdrs.get("x-amz-date") or ""
    scope = "%s/%s/%s/aws4_request" % (date8, region, service)
    sts = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope, hashlib.sha256(creq.encode()).hexdigest()])
    k = ("AWS4" + secret).encode()
    for part in (date8, region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    return "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (akid, scope, ";".join(signed), sig)


def resign(method, path, query, headers, body, sw):
    """A call the agent signed with a stand-in AWS key: sign it again with the real one.  Returns the scope
    (region, service, stand-in id) or None when the call is not signed that way."""
    i = next((i for i, (k, _) in enumerate(headers) if k.lower() == "authorization"), None)
    if i is None:
        return None
    m = AUTH4.match(headers[i][1])
    if not m:
        return None
    akid, date8, region, service, signed = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5).split(";")
    rid, rsec, sid = sw.real_aws(akid)
    if not rid:
        return None
    h = {k.lower(): v for k, v in headers}
    ph = h.get("x-amz-content-sha256") or hashlib.sha256(body or b"").hexdigest()
    if ph.startswith("STREAMING-"):
        log("a chunk-signed upload cannot be signed again; it goes on as the agent signed it:", h.get("host"), path)
        return None
    headers[i][1] = sigv4(method, path, query, h, ph, rid, rsec, date8, region, service, signed)
    return {"region": region, "service": service, "akid": sid}  # the stand-in: nothing kept holds a real key


def sign_own(method, path, query, headers, body, scope, sw):
    """Sign a request of our own (a read before, a write back) with the real AWS key of the call's scope."""
    rid, rsec, _ = sw.real_aws(scope["akid"])
    if not rid:
        return
    now = time.gmtime()
    amzdate = time.strftime("%Y%m%dT%H%M%SZ", now)
    ph = hashlib.sha256(body or b"").hexdigest()
    headers[:] = [[k, v] for k, v in headers if k.lower() not in ("authorization", "x-amz-date", "x-amz-content-sha256")]
    headers += [["x-amz-date", amzdate], ["x-amz-content-sha256", ph]]
    h = {k.lower(): v for k, v in headers}
    # every x- header the call carried is signed too: MinIO (x-minio-force-delete) answers 403 to a request that
    # carries a vendor header outside SignedHeaders
    signed = sorted(n for n in h if n == "host" or n.startswith("x-") or n == "content-type")
    headers.append(["Authorization", sigv4(method, path, query, h, ph, rid, rsec, amzdate[:8],
                                           scope["region"], scope["service"], signed)])


# ----------------------------------------------------------------------------------------------- what a call is

def template(path):
    return "/".join(s if (not s or LIT.match(s)) else "{id}" for s in path.split("/"))


def action_of(method, query, headers, body):
    """The named operation of an RPC-style call, where it has one: an AWS Action, an X-Amz-Target, a GraphQL
    operation, a JSON "action"."""
    h = {k.lower(): v for k, v in headers}
    for k, v in urllib.parse.parse_qsl(query or ""):
        if k == "Action":
            return v
    if h.get("x-amz-target"):
        return h["x-amz-target"]
    ct = h.get("content-type", "")
    if body and len(body) < 1 << 20:
        if "x-www-form-urlencoded" in ct:
            for k, v in urllib.parse.parse_qsl(body.decode("latin-1")):
                if k == "Action":
                    return v
        if "json" in ct or body[:1] in (b"{", b"["):
            try:
                j = json.loads(body)
            except ValueError:
                return None
            if isinstance(j, dict):
                q = j.get("query")
                if isinstance(q, str) and q.lstrip().startswith("mutation"):
                    names = re.findall(r"\{\s*([A-Za-z_][A-Za-z0-9_]*)", q)
                    return "mutation " + (names[0] if names else (j.get("operationName") or "?"))
                for k in ("action", "Action", "operation", "op"):
                    if isinstance(j.get(k), str):
                        return j[k]
    return None


def kind_key(method, host, path, action):
    return "%s %s%s%s" % (method, host.lower(), template(path), (" " + action) if action else "")


def classify(method, path, query, action, rec):
    if rec and rec.get("class"):
        return rec["class"]
    if method in READS:
        return "read"
    if method in ("DELETE", "PUT", "PATCH"):
        return "destructive"
    if WORDS.search(path) or (action and WORDS.search(action)) or WORDS.search(query or ""):
        return "destructive"
    return "create"


def recipe_file(key):
    return P("recipes", hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")


def generic(method, path, query, key):
    """The recipe used when none is kept for this kind of call.  It is a convention, not a connector: read the
    same address before, write the old body back with PUT (or POST to the folder above), and for a PUT that made
    the thing, delete it again.  Marked unverified: a go-back that used it checks the result and says so."""
    target = path + ("?" + query if query else "")
    if method == "POST":
        segs = path.rstrip("/").split("/")
        if len(segs) > 2 and WORDS.search(segs[-1]) and not query:
            target = "/".join(segs[:-1])
        else:
            # a bulk call at a container (?delete, or a body naming what goes): keep each thing its body names
            return {"key": key, "class": "destructive", "source": "generic", "verified": False, "children": "call",
                    "backup": [{"method": "GET", "path": path}], "restore": [{"if": None, "steps": []}]}
    parent = target.split("?")[0].rstrip("/").rsplit("/", 1)[0] or "/"
    alts = [{"if": "present", "inverse": True, "steps": []}] if method in ("PATCH", "POST") else []
    alts += [{"if": "present", "steps": [{"method": "PUT", "path": target, "body": "{kept.body}", "meta": True}]},
            {"if": "present", "steps": [{"method": "POST", "path": parent, "body": "{kept.body}", "meta": True}]}]
    if "?" in target:      # a filtered collection (/rows?id=gt.3): what it held goes back to the collection itself
        alts.append({"if": "present", "steps": [{"method": "POST", "path": target.split("?")[0], "body": "{kept.body}",
                                                 "meta": True}]})
    # a container whose listing cannot be written back is made again empty; what it held goes back one by one
    alts.append({"if": "present", "container": True, "steps": [{"method": "PUT", "path": target.split("?")[0]}]})
    if method == "PUT":
        alts.append({"if": "absent", "steps": [{"method": "DELETE", "path": target}]})
    return {"key": key, "class": "destructive", "source": "generic", "verified": False,
            "backup": [{"method": "GET", "path": target}], "restore": alts, "check": {"method": "GET", "path": target}}


RECIPE_HELP = """Write a backup-and-restore recipe for one kind of web API call, as JSON only.
Shape: {"class": "destructive" | "create" | "read" | "no_way_back",
        "backup": [{"method": "GET", "path": "/..."}],       (reads only: GET or HEAD, or POST with "read": true)
        "restore": [{"if": "present" | "absent", "steps": [{"method": "...", "path": "/...", "body": "...", "meta": true}]}],
        "check": {"method": "GET", "path": "/..."}}
Paths stay on the same host.  Placeholders: {path} (the call's path and query), {seg.N} (path segment N, from 1),
{q.NAME} (a query value), {body.a.b} (a field of the call's JSON body), {kept.body} (the body read before),
{kept.json.a.b} (a field of it), {kept.ctype}.  "meta": true sends the stored content-type and metadata headers back.
"no_way_back" is for calls nothing can undo (sending mail, a payment): no backup, no restore.
The call (secrets removed):
"""


def valid_recipe(r):
    if not isinstance(r, dict) or r.get("class") not in ("destructive", "create", "read", "no_way_back"):
        return False

    def step_ok(s, read):
        if not isinstance(s, dict) or not isinstance(s.get("path"), str):
            return False
        if not (s["path"].startswith("/") or s["path"].startswith("{path")):
            return False                    # same host only: a recipe can never send a key somewhere else
        m = str(s.get("method", "")).upper()
        if read:
            return m in ("GET", "HEAD") or (m == "POST" and s.get("read") is True)
        return m in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
    if not all(step_ok(s, True) for s in r.get("backup") or []):
        return False
    if not all(step_ok(s, False) for s in r.get("remove") or []):     # a create's recipe: how to remove what it made
        return False
    for a in r.get("restore") or []:
        if not isinstance(a, dict) or a.get("if") not in ("present", "absent", None):
            return False
        if not all(step_ok(s, False) for s in a.get("steps") or []):
            return False
    return r.get("check") is None or step_ok(r["check"], True)


def ask_model(c, call):
    """Once per new kind of destructive call, when a model command is set.  It sees the shape of the call, never
    a secret or a value from the body."""
    def shape(v, d=0):
        if isinstance(v, dict):
            return {k: shape(x, d + 1) for k, x in list(v.items())[:40]} if d < 4 else "{...}"
        if isinstance(v, list):
            return [shape(v[0], d + 1)] if v else []
        return type(v).__name__
    try:
        jb = json.loads(call["body"]) if call["body"] and call["body"][:1] in (b"{", b"[") else None
    except ValueError:
        jb = None
    summary = {"method": call["method"], "host": call["host"], "path_template": template(call["path"]),
               "query_names": sorted({k for k, _ in urllib.parse.parse_qsl(call["query"] or "")}),
               "action": call["action"], "header_names": sorted({k.lower() for k, _ in call["headers"]}),
               "json_body_shape": shape(jb) if jb is not None else None,
               "generic_recipe": generic(call["method"], template(call["path"]), "", call["key"])}
    try:
        r = subprocess.run(c["model_cmd"], input=RECIPE_HELP + json.dumps(summary, indent=1), capture_output=True,
                           text=True, timeout=c["model_timeout"])
        out = r.stdout
        rec = json.loads(out[out.index("{"):out.rindex("}") + 1])
    except Exception as ex:
        log("the model could not write a recipe for", call["key"], "-", type(ex).__name__)
        return None
    if not valid_recipe(rec):
        log("the model's recipe for", call["key"], "was not usable; the generic one is used")
        return None
    rec.update(key=call["key"], source="model", verified=False, made=time.time())
    return rec


# ----------------------------------------------------------------------------------------------- talking upstream

def tls_context(c):
    """A fresh default TLS context for talking upstream (verification always on), plus the extra CA when configured."""
    ctx = ssl.create_default_context()
    if MAC:
        _mac_bundle(ctx)
    if c.get("upstream_ca"):
        try:
            ctx.load_verify_locations(c["upstream_ca"])
        except OSError:
            # an extra CA that is gone must not cut every host off (found by the first real-service run: a test
            # CA in /run vanished at a reboot and every call answered 502)
            log("the extra CA file %s cannot be read; only the system's CAs are trusted" % c["upstream_ca"])
    return ctx


MAC_BUNDLE = os.environ.get("SK_MAC_BUNDLE", "/etc/ssl/cert.pem")


SECURITY = os.environ.get("SK_SECURITY") or "/usr/bin/security"
MAC_ROOTS = os.environ.get("SK_MAC_ROOTS", "/System/Library/Keychains/SystemRootCertificates.keychain")
_mac_roots = None
_mac_roots_lock = threading.Lock()


def mac_system_roots():
    """Apple's own list of trusted root certificates, as PEM, asked once per process of the `security` tool (run 14, a real
    Mac: /etc/ssl/cert.pem and Python's own list together did not verify example.com, 'unable to get local issuer
    certificate').  Empty when it cannot be read.  An administrator's own distrust settings are not applied here."""
    global _mac_roots
    with _mac_roots_lock:
        if _mac_roots is None:
            _mac_roots = ""
            try:
                r = subprocess.run([SECURITY, "find-certificate", "-a", "-p", MAC_ROOTS], capture_output=True, timeout=30)
                out = r.stdout.decode("ascii", "ignore")
                if r.returncode == 0 and "BEGIN CERTIFICATE" in out:
                    _mac_roots = out
                else:
                    log("Apple's list of root certificates could not be read (%s, rc %s)" % (SECURITY, r.returncode))
            except (OSError, subprocess.SubprocessError) as ex:
                log("Apple's list of root certificates could not be read (%s: %s)" % (type(ex).__name__, ex))
        return _mac_roots


def _mac_bundle(ctx):
    """Mac seam: ScriptKitty's Python (python-build-standalone) names no CA file of its own, so the real hosts would all
    fail to verify.  The Mac's own bundle is read in addition (the same file curl uses), then Apple's list of trusted
    roots (a real Mac's bundle did not hold what example.com's chain needs).  Verification stays on."""
    try:
        ctx.load_verify_locations(MAC_BUNDLE)
    except (OSError, ssl.SSLError):
        log("the Mac's CA bundle %s cannot be read; only what Python itself trusts is used" % MAC_BUNDLE)
    pem = mac_system_roots()
    if pem:
        try:
            ctx.load_verify_locations(cadata=pem)
        except (OSError, ssl.SSLError, ValueError) as ex:
            log("Apple's list of root certificates cannot be loaded (%s)" % ex)


_PRIME_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_primed = {}
_prime_lock = threading.Lock()


def _run_prime(host, port):
    """Ask Windows itself to build the chain for host: a hidden PowerShell HEAD request.  Windows downloads a root it
    does not have yet only when its own chain builder runs; Python's ssl never triggers that.  The host travels in the
    environment, never in the command line text."""
    script = ("$ProgressPreference='SilentlyContinue'; try { $r = [Net.HttpWebRequest]::Create('https://' + $env:SK_PRIME_HOST + ':' + $env:SK_PRIME_PORT + '/');"
              " $r.Method = 'HEAD'; $r.Timeout = 15000; $r.AllowAutoRedirect = $false; $x = $r.GetResponse(); $x.Close() } catch { }")
    env = dict(os.environ, SK_PRIME_HOST=host, SK_PRIME_PORT=str(port))
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                   env=env, timeout=30, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def win_prime_chain(host, port):
    """Windows only.  After a certificate-verify failure for host: let Windows build the chain once, so it fetches a
    missing root (it does that for the first visitor, e.g. a browser, but not for Python).  True when the hook ran and
    a retry makes sense.  At most once per host per 10 minutes; verification is never switched off."""
    if not WIN or not _PRIME_HOST.match(host or ""):
        return False
    with _prime_lock:
        if time.time() - _primed.get(host, 0) < 600:
            return False
        _primed[host] = time.time()
    log("the certificate of %s did not verify; asking Windows to build its chain once, then trying again" % host)
    try:
        _run_prime(host, port)
    except (OSError, subprocess.SubprocessError) as ex:
        log("Windows could not be asked about %s - %s" % (host, ex))
        return False
    return True


def upstream_conn(scheme, host, port, c, timeout=120):
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, context=tls_context(c), timeout=timeout)
    return http.client.HTTPConnection(host, port, timeout=timeout)


def send(c, scheme, host, port, method, path_qs, headers, body):
    try:
        return _send_once(c, scheme, host, port, method, path_qs, headers, body)
    except ssl.SSLCertVerificationError:
        if scheme != "https" or not win_prime_chain(host, port):
            raise
        return _send_once(c, scheme, host, port, method, path_qs, headers, body)     # a fresh context sees the new root


def _send_once(c, scheme, host, port, method, path_qs, headers, body):
    conn = upstream_conn(scheme, host, port, c)
    try:
        return _send_on(conn, host, port, method, path_qs, headers, body)
    except BaseException:
        conn.close()
        raise


def _send_on(conn, host, port, method, path_qs, headers, body):
    conn.putrequest(method, path_qs, skip_host=True, skip_accept_encoding=True)
    have_host = False
    for k, v in headers:
        if k.lower() in HOP or k.lower() == "content-length":
            continue
        have_host = have_host or k.lower() == "host"
        conn.putheader(k, v)
    if not have_host:
        conn.putheader("Host", host if port in (80, 443) else "%s:%d" % (host, port))
    if body or method in ("POST", "PUT", "PATCH"):
        conn.putheader("Content-Length", str(len(body or b"")))
    conn.endheaders(body or None)
    return conn, conn.getresponse()


def fetch(c, scheme, host, port, method, path_qs, headers, body=None, cap=None):
    """One whole request of our own.  -> (status, headers, body or None when over cap)."""
    conn, r = send(c, scheme, host, port, method, path_qs, headers, body)
    try:
        if cap is None:
            data = r.read()
        else:
            data = r.read(cap + 1)
            if len(data) > cap:
                data = None
        return r.status, r.getheaders(), data
    finally:
        conn.close()


# ----------------------------------------------------------------------------------------------- the diary

def new_id():
    return "c%x%s" % (int(time.time()), secrets.token_hex(3))


def emit(line):
    """One line in the ScriptKitty diary, through the service's socket.  None when the service did not answer."""
    if WIN:
        return _emit_win(line)
    if MAC:
        return _emit_mac(line)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5.0)
    try:
        s.connect(SOCK)
        s.sendall((json.dumps({"cmd": "ext", "entry": line}) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            d = s.recv(65536)
            if not d:
                break
            buf += d
        r = json.loads(buf or b"{}")
        return r.get("n") if r.get("ok") else None
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def own_diary(rec):
    with LOCK:
        with open(P("diary.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")


# ----------------------------------------------------------------------------------------------- keeping, putting back

def render(s, ctx):
    if s == "{kept.body}":
        return ctx.get("kept.body") or b""

    def one(m):
        k = m.group(1)
        if k in ctx:
            v = ctx[k]
            return v.decode("latin-1") if isinstance(v, bytes) else str(v)
        for pre, src in (("body.", ctx.get("_cbody")), ("kept.json.", ctx.get("_kjson")), ("made.json.", ctx.get("_mjson"))):
            if k.startswith(pre) and src is not None:
                v = src
                for part in k[len(pre):].split("."):
                    v = v.get(part) if isinstance(v, dict) else (v[int(part)] if isinstance(v, list) and part.isdigit()
                                                                and int(part) < len(v) else None)
                return "" if v is None else (json.dumps(v) if isinstance(v, (dict, list)) else str(v))
        return ""
    return re.sub(r"\{([A-Za-z0-9_.-]+)\}", one, s)


def context_of(call, kept_body=None, kept_headers=None):
    ctx = {"path": call["path"] + ("?" + call["query"] if call["query"] else ""), "path_only": call["path"],
           "query": call["query"] or "", "host": call["host"]}
    for i, seg in enumerate(call["path"].split("/")[1:], 1):
        ctx["seg.%d" % i] = seg
    for k, v in urllib.parse.parse_qsl(call["query"] or "", keep_blank_values=True):
        ctx["q." + k] = v
    try:
        ctx["_cbody"] = json.loads(call["body"]) if call.get("body") and call["body"][:1] in (b"{", b"[") else None
    except ValueError:
        ctx["_cbody"] = None
    if kept_body is not None:
        ctx["kept.body"] = kept_body
        try:
            ctx["_kjson"] = json.loads(kept_body)
        except ValueError:
            ctx["_kjson"] = None
    ctx["kept.ctype"] = next((v for k, v in kept_headers or [] if k.lower() == "content-type"), "")
    return ctx


def own_request(c, call, step, ctx, sw, meta=None):
    """Run one step of a recipe on the call's host, with the call's own way in (its stand-ins, swapped again)."""
    path_qs = render(step["path"], ctx)
    if isinstance(path_qs, bytes):
        path_qs = path_qs.decode("latin-1")
    if not path_qs.startswith("/"):
        raise ValueError("a recipe step left the host")
    body = render(step["body"], ctx) if step.get("body") is not None else None
    if isinstance(body, str):
        body = body.encode()
    hdrs = [[k, sw.header(k, v)] for k, v in call["headers"] if k.lower() not in NOT_CARRIED
            and not (call.get("sig") and k.lower() == "authorization")]
    hdrs.append(["Host", call["hosthdr"]])
    if step.get("meta") and meta:
        hdrs += [[k, v] for k, v in meta if META.match(k)]
    elif body is not None and ctx.get("kept.ctype"):
        hdrs.append(["Content-Type", ctx["kept.ctype"]])
    path, _, query = path_qs.partition("?")
    if call.get("sig"):
        sign_own(step["method"].upper(), path, query, hdrs, body, call["sig"], sw)
    return fetch(c, call["scheme"], call["host"], call["port"], step["method"].upper(), path_qs, hdrs, body,
                 cap=int(c["keep_max_mb"]) << 20)


def step_path(step, ctx):
    p = render(step["path"], ctx)
    return p.decode("latin-1") if isinstance(p, bytes) else p


def take_copy(c, call, rec, sw, rid):
    """The read before a destructive call.  -> (kept dict or None, why not)."""
    if (rec or {}).get("source") == "sql":
        try:
            return sql_take(c, call, rec, sw, rid)
        except Exception as ex:
            return None, "the read before it, in SQL, failed (%s: %s)" % (type(ex).__name__, str(ex)[:200])
    if (rec or {}).get("source") == "graphql":
        try:
            return gql_take(c, call, rec, sw, rid)
        except Exception as ex:
            return None, "the read before it, by the service's own schema, failed (%s: %s)" % (type(ex).__name__, str(ex)[:200])
    steps = (rec or {}).get("backup") or []
    if not steps:
        return None, "no recipe says how to read this kind of thing before it is changed"
    ctx = context_of(call)
    try:
        st, hd, body = own_request(c, call, steps[0], ctx, sw)
    except Exception as ex:
        return None, "the read before it failed (%s)" % (type(ex).__name__,)
    if body is None:
        return None, "the thing is bigger than the keep limit (%s MB)" % c["keep_max_mb"]
    if st in (404, 410):
        return {"present": False, "status": st}, None
    if not 200 <= st < 300:
        return None, "the read before it was answered %d" % st
    with open(P("kept", rid + ".body"), "wb") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    kept = {"present": True, "status": st, "headers": [[k, v] for k, v in hd if META.match(k) or k.lower() == "etag"],
            "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    if call["method"] in ("DELETE", "POST"):
        try:
            keep_children(c, call, rec, sw, rid, body, kept, step_path(steps[0], ctx), hd)
        except Exception as ex:
            log("what %s held could not all be read first: %s" % (call["path"], type(ex).__name__))
            kept.setdefault("not_held", []).append("what it held could not all be read before it went (%s)" % type(ex).__name__)
    if (rec or {}).get("source") == "generic" and call["method"] in ("DELETE", "POST"):
        not_covered(call, rec, kept)
    return kept, None


def put_made_new(call, rec, kept):
    """Did this PUT make a new thing?  True only on evidence: the read before it (take_copy), a GET or HEAD of the
    call's own address, was answered 404 or 410.  A read of some other address (a recipe that reads the folder above),
    a read that failed (403, a timeout: kept is None) or SQL / GraphQL calls: not known, so False (stays destructive)."""
    if call.get("method") != "PUT" or not isinstance(kept, dict) or kept.get("present") or kept.get("status") not in (404, 410):
        return False
    if (rec or {}).get("source") in ("sql", "graphql"):
        return False
    steps = (rec or {}).get("backup") or []
    if not steps or str(steps[0].get("method") or "GET").upper() not in ("GET", "HEAD") or steps[0].get("read"):
        return False
    target = call["path"] + ("?" + call["query"] if call.get("query") else "")
    try:
        return step_path(steps[0], context_of(call)) == target
    except Exception:
        return False


def put_made_remove(call, rec):
    """How to take away what a PUT made: the recipe's own steps for "nothing was there before" when it has them,
    else a DELETE of the same address."""
    for alt in (rec or {}).get("restore") or []:
        if alt.get("if") == "absent" and alt.get("steps"):
            return alt["steps"]
    return [{"method": "DELETE", "path": call["path"] + ("?" + call["query"] if call.get("query") else "")}]


# THE RULE (16 Nov): a put-back says "back" only when what it wrote is the copy it chose.  After a write the
# object is read again (the same GET that kept it) and compared with the kept body.  A service sets some fields itself
# on every write (ids, timestamps, etags, versions): those are NOT compared, and the reply names the ones that moved.
# Everything else must be the same; a JSON body is compared field by field (extra fields the service adds are fine),
# any other body byte for byte (sha256).  GraphQL: after each restore mutation the thing is read again by the query
# that kept it and compared the same way (gql_reread); a service that gives no read says "sent back; the service didn't
# let us check", never "back".  Not covered: SQL rows (written, not counted again).
SERVICE_SET = {"id", "uuid", "etag", "created", "createdat", "createdon", "creationtime", "creationdate", "updated",
               "updatedat", "updatedon", "modified", "modifiedat", "modifiedon", "lastmodified", "lastmodifiedat",
               "lastmodifieddate", "timestamp", "ts", "version", "revision", "rev", "generation", "metageneration",
               "selflink", "self", "href", "link", "links", "sequence", "seq"}


def _service_field(name):
    return re.sub(r"[^a-z]", "", str(name).lower()) in SERVICE_SET


def read_back_diff(kept, now):
    """Compare the kept body with the body read again.  -> (differs, skipped): differs = plain words for what is not
    the copy's (empty = it is the copy), skipped = service-set fields that moved and were not compared."""
    if now == kept:
        return [], []
    try:
        kj, nj = json.loads(kept), json.loads(now)
    except (ValueError, TypeError):
        return ["its bytes are not the copy's"], []
    skipped, out = set(), []

    def walk(a, b, at):
        if isinstance(a, dict):
            if not isinstance(b, dict):
                out.append(at or "the whole body")
                return
            for key, v in a.items():
                where = (at + "." if at else "") + str(key)
                if _service_field(key):
                    if key not in b or b[key] != v:
                        skipped.add(str(key))
                    continue
                if key not in b:
                    out.append(where + " (missing)")
                else:
                    walk(v, b[key], where)
        elif isinstance(a, list):
            if not isinstance(b, list) or len(a) != len(b):
                out.append(at or "the list")
                return
            used = set()
            for i, x in enumerate(a):
                for j, y in enumerate(b):
                    if j not in used:
                        before = len(out)
                        sk = set(skipped)
                        walk(x, y, at)
                        if len(out) == before:
                            used.add(j)
                            break
                        del out[before:]
                        skipped.intersection_update(sk)
                else:
                    out.append("%s[%d]" % (at or "list", i))
        elif a != b:
            out.append(at or "the value")
    walk(kj, nj, "")
    return out, sorted(skipped)


def _differs_words(how, diffs, k=None):
    t = (k or {}).get("t")
    when = ""
    if t:
        try:
            when = " from " + time.strftime("%H:%M", time.localtime(float(t)))
        except (TypeError, ValueError, OverflowError, OSError):
            when = ""
    return "%s was answered 2xx, but read again it came back different from the copy%s: %s" % (
        how, when, ", ".join(diffs[:5]) + (" and %d more" % (len(diffs) - 5) if len(diffs) > 5 else ""))


_MADE = {}      # (host, path) of a container a go-back made again empty -> when; a later line for the same one is not a failure


def _made_key(call, step, ctx):
    return (call["host"].lower(), render(step["path"], ctx))


def mark_made_again(call, step, ctx):
    _MADE[_made_key(call, step, ctx)] = time.time()


def made_lately(call, step, ctx, within=3600.0):
    t = _MADE.get(_made_key(call, step, ctx))
    return t is not None and time.time() - t < within


def restore(k, c=None):
    """Put back what a destructive call changed, from its kept copy.  -> (ok, what happened in words)."""
    c = c or cfg()
    call, rec, kept = k["call"], k.get("recipe") or {}, k.get("kept")
    call["body"] = base64.b64decode(call.get("body_b64") or "")
    what = "%s %s://%s%s" % (call["method"], call["scheme"], call["host"], call["path"])
    if kept is None:
        return False, "no copy was taken before this call: %s" % (k.get("why_not") or "unknown")
    body = None
    if kept.get("present"):
        try:
            with open(P("kept", k["id"] + ".body"), "rb") as f:
                body = f.read()
        except OSError:
            return False, "its kept copy is gone (the keep time ran out, or it was removed)"
    sw = Swap(load_keys(), call["host"])
    if rec.get("source") == "sql":
        done, bad = sql_restore(c, call, sw, body)
        if bad:
            return False, "%s: %s" % (what, "; ".join(bad + (["done: " + "; ".join(done)] if done else [])))
        return True, "%s put back in SQL: %s" % (what, "; ".join(done))
    if rec.get("source") == "graphql":
        if not kept.get("present"):
            return True, "%s: nothing was there before it" % what
        done, bad = gql_restore(c, call, k, sw, body)
        if bad:
            return False, "%s: %s" % (what, "; ".join(bad + (["done: " + "; ".join(done)] if done else [])))
        return True, "%s put back by the service's own schema: %s" % (what, "; ".join(done))
    ctx = context_of(call, body, kept.get("headers"))
    container = bool(kept.get("listing") or kept.get("children"))
    last = "no step of the recipe fits"
    res = None
    for alt in rec.get("restore") or []:
        if alt.get("if") not in (None, "present" if kept.get("present") else "absent"):
            continue
        if alt.get("container") and not container:
            continue
        if alt.get("inverse"):
            cands = inverse_bodies(call["body"], body)
            for verb, ib, items in cands:
                ctx["kept.body"] = ib
                try:
                    st, _, _ = own_request(c, call, {"method": call["method"], "path": "{path}", "body": "{kept.body}"},
                                           ctx, sw)
                except Exception as ex:
                    last = "the inverse change failed (%s)" % type(ex).__name__
                    continue
                if not 200 <= st < 300:
                    last = "the inverse change (%s) was answered %d" % (verb, st)
                    continue
                again = ""
                if rec.get("check"):
                    st2, _, now = own_request(c, call, rec["check"], context_of(call), sw)
                    gone = [x for x in items if not _holds({k: v for k, v in x.items() if not isinstance(v, str) or
                                                            v.lower() not in [w.lower() for w in MAKE_VERBS]}, json.loads(now or b"null"))] \
                        if now and 200 <= st2 < 300 else None
                    if gone:
                        last = "the inverse change (%s) was answered %d but %d thing(s) are still not there" % (verb, st, len(gone))
                        continue
                    again = "; read again: %d thing(s) it took are there" % len(items) if gone is not None else ""
                ctx["kept.body"] = body
                res = (True, "%s put back by the inverse of the same change (%s %s, %s with the kept content)%s" % (
                    what, call["method"], call["path"], verb, again))
                break
            ctx["kept.body"] = body
            if res:
                break
            if not cands:
                last = "its body names no delete that the kept copy holds"
            continue
        ok = True
        already = False
        for step in alt.get("steps") or []:
            try:
                st, _, rb = own_request(c, call, step, ctx, sw, meta=kept.get("headers"))
            except Exception as ex:
                ok, last = False, "%s failed (%s)" % (step["method"], type(ex).__name__)
                break
            if not 200 <= st < 300:
                if alt.get("container") and st == 409 and made_lately(call, step, ctx):
                    already = True      # it is there because an earlier line of this go-back just made it again
                    continue
                ok, last = False, "%s %s was answered %d" % (step["method"].upper(), render(step["path"], ctx), st)
                break
        if not ok:
            continue
        if already:
            res = (True, "%s: the container was already there (this go-back made it again a moment ago)" % what)
            break
        if alt.get("container"):
            for step in alt.get("steps") or []:
                mark_made_again(call, step, ctx)
        if not alt.get("steps"):
            res = (True, "%s: the container was not removed" % what if kept.get("children") else
                   "%s: nothing was there before it" % what)
            break
        how = ", ".join("%s %s" % (s["method"].upper(), render(s["path"], ctx)) for s in alt.get("steps") or [])
        check = ""
        if alt.get("container"):
            check = "; made again empty (its own listing could not be written back)"
        elif rec.get("check") and kept.get("present"):
            try:
                st, _, now = own_request(c, call, rec["check"], ctx, sw)
                miss = missing_items(body, now) if now != body else []
                if miss:
                    last = "%s was answered 2xx, but read again %d thing(s) of the kept copy are still not there" % (
                        how, len(miss))
                    continue
                if not 200 <= st < 300:
                    check = "; it could not be read again to check (answered %d)" % st
                else:
                    diffs, skipped = read_back_diff(body, now)
                    if diffs:
                        # written, and not the copy: never tried a second way (a second write could make a duplicate)
                        return False, _differs_words(how, diffs, k)
                    check = ("; read again: the same bytes" if now == body else
                             "; read again: every field it put back is the same%s" % (
                                 " (the service sets %s itself: not compared)" % ", ".join(skipped) if skipped else
                                 " (the service added fields of its own)"))
            except Exception:
                check = "; it could not be read again to check"
        src = {"generic": "the generic recipe", "model": "a recipe a model wrote", "user": "a recipe you wrote"}.get(
            rec.get("source"), "its recipe")
        res = (True, "%s put back by %s (%s)%s" % (what, src, how, check))
        break
    if res is None:
        if not kept.get("present") and call["method"] != "PUT":
            res = (True, "%s: nothing was there before it" % what)
        else:
            return False, "it could not be put back: %s" % last
    if kept.get("children"):
        put, there, bad, unchecked = put_children(c, call, k, sw)
        words = "; %d thing%s it held written back, %d already there" % (put, "" if put == 1 else "s", there)
        if unchecked:
            words += " (%d could not be read again to check)" % unchecked
        if bad:
            return False, res[1] + words + "; NOT back: " + "; ".join(bad[:5]) + (
                " and %d more" % (len(bad) - 5) if len(bad) > 5 else "")
        res = (True, res[1] + words)
    if kept.get("children_not_kept") and "not_held" not in kept:
        return False, res[1] + "; %d thing%s it held were over the keep limit and were not kept" % (
            kept["children_not_kept"], "" if kept["children_not_kept"] == 1 else "s")
    return res


ID_KEYS = ("id", "ID", "Id", "uuid", "uid")
LINK_KEYS = ("self", "selfLink", "self_link", "href")


def note_made(rid, status, headers, body):
    """After a create went through: what the service answered, so a go-back can find what was made and remove it."""
    f = P("kept", rid + ".json")
    k = load_json(f, None)
    if k is None:
        return
    hd = {h.lower(): v for h, v in headers}
    if body and hd.get("content-encoding", "").lower() in ("gzip", "x-gzip"):
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, ValueError):
            body = None
    k["made"] = {"status": status, "location": hd.get("location"), "body_b64":
                 base64.b64encode(body).decode() if body is not None else None, "too_big": body is None}
    save_json(f, k, 0o600)


def made_address(call, made, mjson):
    """Where the thing a create made lives, on the call's own host.  -> (path, None) or (None, why not)."""
    loc = made.get("location")
    if loc:
        u = urllib.parse.urlsplit(loc)
        if u.hostname and u.hostname.lower() != call["host"].lower():
            return None, "its answer points at another host (%s), and a key is never sent anywhere else" % u.hostname
        p = urllib.parse.urljoin(call["path"].rstrip("/") + "/", u.path) if not u.path.startswith("/") else u.path
        return p + ("?" + u.query if u.query else ""), None
    obj = mjson
    for wrap in ("data", "item", "result"):
        if isinstance(obj, dict) and isinstance(obj.get(wrap), dict) and not any(x in obj for x in ID_KEYS):
            obj = obj[wrap]
    if not isinstance(obj, dict):
        return None, ("its answer was too big to keep" if made.get("too_big") else
                      "its answer named no address and no id for what was made")
    for key in LINK_KEYS:
        v = obj.get(key)
        if isinstance(v, str) and v:
            u = urllib.parse.urlsplit(v)
            if u.hostname and u.hostname.lower() != call["host"].lower():
                continue
            if u.path.startswith("/"):
                return u.path + ("?" + u.query if u.query else ""), None
    for key in ID_KEYS:
        v = obj.get(key)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v):
            return call["path"].rstrip("/") + "/" + urllib.parse.quote(str(v), safe=""), None
    return None, "its answer named no address and no id for what was made"


def remove_made(k, c=None):
    """A go-back of a create: read what it made and keep it, remove it, read again.
    -> (removed, words for the reply or None, why it is left or None)"""
    c = c or cfg()
    call, made, rec = k["call"], k.get("made"), k.get("recipe") or {}
    call["body"] = base64.b64decode(call.get("body_b64") or "")
    what = "%s %s://%s%s" % (call["method"], call["scheme"], call["host"], call["path"])
    if not made:
        return False, None, "its answer was never seen (the engine stopped before it came back), so what it made is not known"
    if not 200 <= int(made.get("status") or 0) < 300:
        return False, "%s: the service turned it away (%d), so it made nothing" % (what, made["status"]), None
    mbody = base64.b64decode(made["body_b64"]) if made.get("body_b64") else b""
    ctx = context_of(call)
    ctx["made.location"] = made.get("location") or ""
    try:
        ctx["_mjson"] = json.loads(mbody) if mbody[:1] in (b"{", b"[") else None
    except ValueError:
        ctx["_mjson"] = None
    if rec.get("source") == "graphql":
        try:
            ok, said = gql_remove_made(c, call, made, Swap(load_keys(), call["host"]))
        except Exception as ex:
            ok, said = False, "the removal by the service's own schema failed (%s)" % str(ex)[:200]
        return (True, "Removed what %s made: %s" % (what, said), None) if ok else (False, None, said)
    if rec.get("remove"):
        read, steps = (rec.get("backup") or [None])[0], rec["remove"]
    else:
        addr, why = made_address(call, made, ctx["_mjson"])
        if addr is None:
            return False, None, why
        read, steps = {"method": "GET", "path": addr}, [{"method": "DELETE", "path": addr}]
    check = rec.get("check") or read
    sw = Swap(load_keys(), call["host"])
    kept = "nothing to read first"
    if read:
        st, _, body = own_request(c, call, read, ctx, sw)
        target = render(read["path"], ctx)
        if st in (404, 410):
            return False, "%s: what it made (%s) is already gone" % (what, target), None
        if body is None:
            return False, None, "what it made (%s) is bigger than the keep limit (%s MB), so it was not removed" % (
                target, c["keep_max_mb"])
        if not 200 <= st < 300:
            return False, None, "what it made (%s) could not be read first (answered %d), so it was not removed" % (target, st)
        with open(P("kept", k["id"] + ".made.body"), "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        kept = "read and kept first (%d bytes)" % len(body)
    for step in steps:
        st, _, _ = own_request(c, call, step, ctx, sw)
        if not (200 <= st < 300 or st in (404, 410)):
            return False, None, "%s %s was answered %d" % (step["method"].upper(), render(step["path"], ctx), st)
    how = ", ".join("%s %s" % (s["method"].upper(), render(s["path"], ctx)) for s in steps)
    again = ""
    if check:
        try:
            st, _, _ = own_request(c, call, check, ctx, sw)
            again = ("; read again: gone" if st in (404, 410) else
                     "; read again: still there (answered %d; the service may remove it later)" % st)
        except Exception:
            again = "; it could not be read again to check"
    return True, "Removed what %s made: %s, %s%s" % (what, how, kept, again), None


def undo(entry, rep):
    """Called by the ScriptKitty service for a cloud line in a go-back."""
    rep.setdefault("steps", [])
    rep.setdefault("not_restored", [])
    what = entry.get("path") or "a cloud call"
    k = load_json(P("kept", "%s.json" % (entry.get("ref") or "-")), None)
    if k is None:
        rep["not_restored"].append({"path": what, "why": "what was kept for it is gone (the keep time ran out, or it was removed)"})
        return
    if k["class"] == "create":
        # decided 13 Nov: a go-back removes what the agent made in the cloud (as it clears files it made),
        # so an undo leaves the cloud as it was and nothing it spun up keeps costing money
        try:
            ok, say, why = remove_made(k)
        except Exception as ex:
            ok, say, why = False, None, "stopped on an unexpected error (%s)" % type(ex).__name__
        if say:
            rep["steps"].append(say)
        if ok:
            rep["cloud_removed"] = rep.get("cloud_removed", 0) + 1
        elif why:
            rep.setdefault("left", []).append({"kind": "cloud", "say": "Left as it is: %s (%s)." % (what, left_why(k, why))})
        return
    if k["class"] == "no_way_back":
        rep.setdefault("left", []).append({"kind": "cloud", "say": "Left as it is: %s (%s)." % (
            what, "nothing can undo that kind of call; it was written down only")})
        return
    try:
        ok, say = restore(k)
    except Exception as ex:
        ok, say = False, "stopped on an unexpected error (%s)" % type(ex).__name__
    nh = held_words(k.get("kept"))
    if ok and nh:
        # the thing came back, but the delete took more than its read covered: never "put back" for that
        rep["steps"].append("Came back: " + say)
        item = {"path": what, "why": "only in part. Not back: " + nh}
        rep["not_restored"].append(item)
        rep["cloud_partly"] = rep.get("cloud_partly", 0) + 1
        held_under = (k.get("kept") or {}).get("held_under")
        if held_under:      # settled once the whole burst is done: see settle()
            rep.setdefault("_pending", []).append({"item": item, "step": len(rep["steps"]) - 1, "say": say,
                                                   "host": call_of(k)["host"].lower(), "under": list(held_under)})
    elif ok:
        rep["steps"].append(say)
        rep["cloud"] = rep.get("cloud", 0) + 1      # counted, so the go-back's headline says it (not "Put nothing back")
        if k.get("class") == "destructive" or call_of(k).get("method") in ("DELETE", "POST"):
            rep.setdefault("_back", []).append((call_of(k)["host"].lower(), call_of(k)["path"].rstrip("/")))
    else:
        # restore()'s words for a SQL or GraphQL call start with the call's own address ("POST https://h/graphql: ..."),
        # which the line's path column already shows: said twice on a real Wiki.js run (night-lin, 22 Nov), so cut once
        c_ = k.get("call") or {}
        own = "%s %s://%s%s: " % (c_.get("method"), c_.get("scheme"), c_.get("host"), c_.get("path"))
        rep["not_restored"].append({"path": what, "why": say[len(own):] if str(say).startswith(own) else say})


def call_of(k):
    c = k.get("call") or {}
    return {"host": str(c.get("host") or ""), "path": str(c.get("path") or ""), "method": str(c.get("method") or "")}


def settle(rep):
    """After EVERY cloud line of a go-back has been tried (newest first, so a bucket is tried before the things deleted from
    it): a container that came back with only the gap "things read under it before may have gone with it" is whole when every
    one of those things was itself put back in this same go-back (the real run of 16 Nov: the bucket and its 3 objects, 23
    of 23 hashes equal, answered "only in part" and ok:false). It then counts as put back. Anything under it that was NOT put
    back keeps the line "only in part". Returns the not_restored items it cleared. Never raises; removes its own notes."""
    back = {(h, p) for h, p in rep.pop("_back", [])}
    pending = rep.pop("_pending", [])
    cleared = []
    try:
        for x in pending:
            if all((x["host"], u.rstrip("/")) in back for u in x["under"]) and x["item"] in rep.get("not_restored", []):
                rep["not_restored"].remove(x["item"])
                rep["cloud_partly"] = rep.get("cloud_partly", 1) - 1
                if rep["cloud_partly"] <= 0:
                    rep.pop("cloud_partly", None)
                rep["cloud"] = rep.get("cloud", 0) + 1
                if 0 <= x["step"] < len(rep.get("steps", [])) and rep["steps"][x["step"]] == "Came back: " + x["say"]:
                    rep["steps"][x["step"]] = x["say"]
                cleared.append(x["item"])
    except Exception:
        pass
    return cleared


# ----------------------------------------------------------------------------------------------- what a call takes with it
# A call that removes a container (a bucket, a folder, a list) or removes many things at once by naming them in its
# body is kept by the same convention as one thing: every name it lists is read at <address>/<name> before it goes,
# and a go-back writes back each one that is missing.  Nothing here knows any service: the names are the values a
# listing or a bulk call carries under the usual field names.

NAME_KEYS = ("Key", "key", "Name", "name", "Id", "id", "ID", "Path", "path", "filename", "fileName")
XML_NAME = re.compile(r"<(%s)>([^<]{1,1024})</\1>" % "|".join(NAME_KEYS))


def names_in(body):
    """The names a listing (or a bulk call's body) carries: XML <Key>/<Name>/.. elements, or JSON string/number
    fields with those names inside a list."""
    if not body:
        return []
    out = []
    head = body[:200].lstrip()
    if head[:1] == b"<":
        import html
        out = [html.unescape(m.group(2)) for m in XML_NAME.finditer(body.decode("utf-8", "replace"))]
    elif head[:1] in (b"{", b"["):
        try:
            j = json.loads(body)
        except ValueError:
            return []

        def walk(v, in_list):
            if isinstance(v, dict):
                if in_list:
                    for k in NAME_KEYS:
                        x = v.get(k)
                        if isinstance(x, (str, int)) and not isinstance(x, bool) and str(x):
                            out.append(str(x))
                            break
                for x in v.values():
                    walk(x, False)
            elif isinstance(v, list):
                for x in v:
                    walk(x, True)
        walk(j, False)
    seen, res = set(), []
    for n in out:
        if n not in seen and ".." not in n.split("/") and "://" not in n:
            seen.add(n)
            res.append(n)
    return res


_SEEN = {}


def seen_read(host, path):
    """The addresses reads went to, per host: a delete later looks here for lists that live under the thing."""
    with LOCK:
        if not _SEEN:
            _SEEN.update({h: set(v) for h, v in load_json(P("seen.json"), {}).items()})
        s = _SEEN.setdefault(host.lower(), set())
        if path in s or len(s) > 4000:
            return
        s.add(path)
        try:
            save_json(P("seen.json"), {h: sorted(v) for h, v in _SEEN.items()}, 0o600)
        except OSError:
            pass


def sub_lists(host, path):
    """Lists that live under a thing but that its own read does not name (a collection's records): any read seen
    at a sibling address with one more plain word, e.g. /a/b/OTHER/records for a delete of /a/b/THIS."""
    if not _SEEN:
        _SEEN.update({h: set(v) for h, v in load_json(P("seen.json"), {}).items()})
    d = path.rstrip("/").split("/")
    out = set()
    for sp in _SEEN.get(host.lower(), ()):
        x = sp.rstrip("/").split("/")
        if len(x) == len(d) + 1 and x[:len(d) - 1] == d[:-1] and LIT.match(x[-1]) and x[-1] != d[-1]:
            out.add(x[-1])
    return sorted(out)


# More than one page.  A listing that says there is more (S3's continuation token or marker, a Link header, a next
# field, page/totalPages) is read on, page after page, from what the service itself returned: the next request is the
# same read with that one value changed.  Nothing here knows a service.
PAGE_PARAM = {"nextPageToken": "pageToken", "next_page_token": "pageToken", "nextCursor": "cursor",
              "next_cursor": "cursor", "continuationToken": "continuationToken"}
XML_TOKEN = re.compile(r"<NextContinuationToken>([^<]+)</NextContinuationToken>")
XML_MARKER = re.compile(r"<NextMarker>([^<]+)</NextMarker>")
MAX_PAGES = 400
MAX_CHILDREN = 5000


def _with_param(path_qs, **kv):
    path, _, q = path_qs.partition("?")
    pairs = [(k, v) for k, v in urllib.parse.parse_qsl(q, keep_blank_values=True) if k not in kv]
    pairs += [(k, str(v)) for k, v in kv.items()]
    return path + "?" + urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote)


def _same_host_link(u, host):
    p = urllib.parse.urlsplit(u)
    if p.netloc and p.netloc.split("@")[-1].split(":")[0].lower() != host.lower():
        return None
    if not p.path.startswith("/"):
        return None
    return p.path + ("?" + p.query if p.query else "")


def next_page(path_qs, listing, hdrs, host):
    """The address of the next page of a listing read at path_qs, from what the listing itself says.  None when it
    names no next page (or names one this does not know how to ask for)."""
    for k, v in hdrs or []:
        if k.lower() == "link":
            m = re.search(r'<([^>]+)>\s*;[^,]*rel="?next"?', v)
            if m:
                return _same_host_link(m.group(1), host)
    if not listing:
        return None
    if listing[:200].lstrip()[:1] == b"<":
        t = listing[:1 << 22].decode("utf-8", "replace")
        m = XML_TOKEN.search(t)
        if m:
            import html
            return _with_param(path_qs, **{"continuation-token": html.unescape(m.group(1))})
        m = XML_MARKER.search(t)
        if m:
            import html
            return _with_param(path_qs, marker=html.unescape(m.group(1)))
        if re.search(r"<IsTruncated>\s*true\s*</IsTruncated>", t, re.I):
            keys = XML_KEY.findall(t)
            if keys:
                import html
                return _with_param(path_qs, marker=html.unescape(keys[-1]))
        return None
    try:
        j = json.loads(listing)
    except ValueError:
        return None
    if not isinstance(j, dict):
        return None
    pg, tp = j.get("page"), j.get("totalPages")
    if isinstance(pg, int) and isinstance(tp, int) and not isinstance(pg, bool) and 0 < pg < tp:
        return _with_param(path_qs, page=pg + 1)
    for key in NEXT_KEYS:
        v = j.get(key)
        if isinstance(v, str) and v:
            if v.startswith(("http://", "https://", "/")):
                return _same_host_link(v, host)
            if key in PAGE_PARAM:
                return _with_param(path_qs, **{PAGE_PARAM[key]: v})
        elif isinstance(v, int) and not isinstance(v, bool) and v > 0 and key in ("next", "nextPage", "next_page"):
            return _with_param(path_qs, page=v)
    return None


XML_KEY = re.compile(r"<Key>([^<]+)</Key>")


def read_all_pages(c, call, sw, read_path, listing, hdrs):
    """Follow a listing's own next-page words to the end.  -> (the names of every page, whether it reached the end)."""
    names, seen, ctx = list(names_in(listing)), {read_path}, context_of(call)
    cur, lh, deadline = listing, hdrs, time.time() + 90
    for _ in range(MAX_PAGES):
        nxt = next_page(read_path, cur, lh, call["host"])
        if not nxt:
            return names, more_than_shown(cur, len(names)) is None
        if nxt in seen or time.time() > deadline:
            return names, False
        seen.add(nxt)
        try:
            st, lh, cur = own_request(c, call, {"method": "GET", "path": nxt}, ctx, sw)
        except Exception:
            return names, False
        if cur is None or not 200 <= st < 300:
            return names, False
        read_path = nxt
        names += names_in(cur)
    return names, False


def keep_children(c, call, rec, sw, rid, listing, kept, read_path=None, lhdr=None):
    base = call["path"].rstrip("/")
    if call["method"] == "DELETE" and rec.get("children") is None:
        for sub in sub_lists(call["host"], base)[:5]:
            try:
                st, lh_, lb = own_request(c, call, {"method": "GET", "path": base + "/" + sub}, context_of(call), sw)
            except Exception:
                continue
            if lb is not None and 200 <= st < 300 and names_in(lb):
                sc = dict(call, path=base + "/" + sub)
                keep_children(c, sc, {"children": "list"}, sw, rid + "." + sub, lb, kept.setdefault("_sub", {}).setdefault(sub, {}), base + "/" + sub, lh_)
                sk_ = kept["_sub"][sub]
                for ch in sk_.get("children") or []:
                    ch["list"] = base + "/" + sub
                    ch["rid"] = rid + "." + sub
                    kept.setdefault("children", []).append(ch)
                kept.setdefault("sub_lists", []).append(base + "/" + sub)
                kept.setdefault("not_held", []).extend(sk_.get("not_held") or [])
                if sk_.get("children_not_kept"):
                    kept["children_not_kept"] = kept.get("children_not_kept", 0) + sk_["children_not_kept"]
        kept.pop("_sub", None)
    bulk = rec.get("children") == "call"
    names = names_in(call["body"]) if bulk else names_in(listing)
    last = urllib.parse.unquote(base.rsplit("/", 1)[-1])
    cap, used, out, unread, gone404 = int(c["keep_max_mb"]) << 20, 0, [], [], 0
    paged_all = False
    if not bulk and more_than_shown(listing, len(names)):
        try:
            names, paged_all = read_all_pages(c, call, sw, read_path or base, listing, lhdr)
        except Exception:
            names = names_in(listing)
        seen_n = set()
        names = [n for n in names if not (n in seen_n or seen_n.add(n))]
    if len(names) > MAX_CHILDREN:
        unread += names[MAX_CHILDREN:]
    if not bulk and not paged_all:
        more = more_than_shown(listing, len(names))
        if more:
            kept.setdefault("not_held", []).append(
                "the read of %s showed only %s; the rest of what it held was not read, so it is not kept" % (base, more))
    todo = [n for n in names[:MAX_CHILDREN] if n != last]
    cctx = context_of(call)

    def read_child(n):
        try:
            return own_request(c, call, {"method": "GET", "path": base + "/" + _q(n, safe="/~@:+!$'()*,;=")}, cctx, sw)
        except Exception:
            return None

    def reads():                       # eight at a time (a bucket of a thousand things is a thousand reads), in order
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for i in range(0, len(todo), 16):
                yield from zip(todo[i:i + 16], pool.map(read_child, todo[i:i + 16]))

    for n, res in reads():
        p = base + "/" + _q(n, safe="/~@:+!$'()*,;=")
        if res is None:
            unread.append(n)
            continue
        st, hd, body = res
        if body is None or not 200 <= st < 300 or body == listing:
            # a bulk delete naming a thing that is not there takes nothing; a listing's name that cannot be read
            # at <address>/<name> is something it holds that is not kept
            if not (bulk and st in (404, 410) and body is not None):
                unread.append(n)
                gone404 += st in (404, 410)
            continue
        if used + len(body) > cap:
            kept["children_not_kept"] = kept.get("children_not_kept", 0) + 1
            continue
        used += len(body)
        i = len(out)
        with open(P("kept", "%s.c%d.body" % (rid, i)), "wb") as f:
            f.write(body)
        out.append({"path": p, "i": i, "size": len(body),
                    "headers": [[k, v] for k, v in hd if META.match(k)]})
    if out:
        kept["children"] = (kept.get("children") or []) + out
    if names and rec.get("children") != "call":
        kept["listing"] = True
    if unread and not bulk and not out and gone404 == len(unread) and listing.lstrip()[:1] == b"{":
        # a thing's own description whose named parts (its fields, its settings) have no address of their own:
        # they are in its body and go back with it; they are not things it holds
        unread = []
    if unread:
        kept["unread"] = kept.get("unread", 0) + len(unread)
        kept.setdefault("not_held", []).append(
            "%s it %s (%s) could not be read at %s/<name> before it went, so %s not kept" % (
                plural_n(len(unread), "thing"), "named" if bulk else "holds by its read",
                ", ".join(unread[:5]) + (" and %d more" % (len(unread) - 5) if len(unread) > 5 else ""),
                base, "it is" if len(unread) == 1 else "they are"))


def plural_n(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


TOTAL_KEYS = ("totalItems", "total_items", "totalCount", "total_count", "total", "count", "totalResults", "itemCount")
NEXT_KEYS = ("next", "nextPageToken", "next_page_token", "nextPage", "next_page", "nextCursor", "next_cursor",
             "continuationToken", "nextLink", "@odata.nextLink")
XML_MORE = re.compile(rb"<IsTruncated>\s*true\s*</IsTruncated>|<NextContinuationToken>[^<]+<|<NextMarker>[^<]+<", re.I)


def more_than_shown(listing, n):
    """A listing that says it holds more than it showed (one page of several).  -> words, or None."""
    if not listing:
        return None
    if listing[:200].lstrip()[:1] == b"<":
        return ("one page of it (the service said there is more)") if XML_MORE.search(listing[:1 << 20]) else None
    try:
        j = json.loads(listing)
    except ValueError:
        return None
    if not isinstance(j, dict):
        return None
    for key in TOTAL_KEYS:
        v = j.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > n:
            return "%d of the %d thing%s it said it holds" % (n, v, "" if v == 1 else "s")
    for key in NEXT_KEYS:
        if j.get(key) not in (None, "", False, [], {}):
            return "one page of it (it named a next page)"
    return None


# The words an address uses for a thing that holds other things.  English words, not any service: a delete of
# /<word>/<name> may take with it what lives at addresses the read of /<word>/<name> never names.
HOLDERS = {"collections", "buckets", "containers", "tables", "databases", "dbs", "schemas", "folders", "directories",
           "dirs", "projects", "zones", "domains", "namespaces", "spaces", "workspaces", "repos", "repositories",
           "indexes", "indices", "queues", "topics", "channels", "boards", "lists", "albums", "drives", "volumes",
           "stores", "datasets", "sheets", "spreadsheets", "notebooks", "sites", "apps", "accounts", "organizations",
           "orgs", "teams", "keyspaces", "vaults", "libraries", "catalogs", "registries", "clusters", "instances"}
CASCADE = re.compile(r"(^|&)(force|recursive|cascade|purge|delete_?contents|deleteContents|with_?children|"
                     r"all)=(1|true|yes)(&|$)", re.I)


def not_covered(call, rec, kept):
    """After the read before a delete on the generic path: what that delete may take that the read did not cover.
    Written into kept["not_held"] in plain words; a go-back of it then says what came back and what did not.
    Nothing here finds those things; it only says they were not kept."""
    nh = kept.setdefault("not_held", [])
    under_only = None
    if kept.get("children_not_kept"):
        nh.append("%s it held %s over the keep limit and %s not kept" % (
            plural_n(kept["children_not_kept"], "thing"), "was" if kept["children_not_kept"] == 1 else "were",
            "was" if kept["children_not_kept"] == 1 else "were"))
    if call["method"] == "DELETE" and kept.get("present") and not kept.get("sub_lists"):
        base = call["path"].rstrip("/")
        segs = [x for x in base.split("/") if x]
        why = None
        if len(segs) >= 2 and segs[-2].lower() in HOLDERS:
            why = "it is one of the %s here, a thing that holds other things" % segs[-2]
        elif CASCADE.search(call.get("query") or ""):
            why = "the call asks the service to take what it holds with it (%s)" % call["query"]
        else:
            if not _SEEN:
                _SEEN.update({h: set(v) for h, v in load_json(P("seen.json"), {}).items()})
            under = sorted(x for x in _SEEN.get(call["host"].lower(), ()) if x.startswith(base + "/"))
            if under:
                why = "things under it were read before (%s)" % ", ".join(under[:3])
                under_only = under
        if why and not kept.get("children"):
            nh.append("%s, and no read before the delete named what it holds, so anything the service removes "
                      "along with it at other addresses is not kept" % why)
            if under_only and len(nh) == 1:
                kept["held_under"] = list(under_only)   # the ONLY gap is "things read earlier may have gone with it"
    if not nh:
        kept.pop("not_held", None)


def held_words(kept):
    """What a kept delete could not hold, in plain words ('' when it holds all it knows of)."""
    nh = list((kept or {}).get("not_held") or [])
    if not nh and (kept or {}).get("children_not_kept"):
        nh = ["%s it held were over the keep limit and were not kept" % plural_n(kept["children_not_kept"], "thing")]
    return "; ".join(nh)


def put_children(c, call, k, sw):
    """-> (put back, already there, failed words, put but not read again).  Eight at a time; a request that timed out is tried once more
    (a bucket of a thousand things took nine minutes one by one, and 3 timeouts out of 1100 left it partly back)."""
    def one(ch):
        for attempt in (1, 2):
            ctx = context_of(call)
            try:
                st, _, _ = own_request(c, call, {"method": "HEAD", "path": ch["path"]}, ctx, sw)
                if 200 <= st < 300:
                    return "there", None
                with open(P("kept", "%s.c%d.body" % (ch.get("rid") or k["id"], ch["i"])), "rb") as f:
                    ctx["kept.body"] = f.read()
                st, _, _ = own_request(c, call, {"method": "PUT", "path": ch["path"], "body": "{kept.body}", "meta": True},
                                       ctx, sw, meta=ch.get("headers"))
                if not 200 <= st < 300:
                    lst = ch.get("list") or ch["path"].rsplit("/", 1)[0]
                    st2, _, _ = own_request(c, call, {"method": "POST", "path": lst, "body": "{kept.body}", "meta": True},
                                            ctx, sw, meta=ch.get("headers"))
                    st = st2 if 200 <= st2 < 300 else st
                if 200 <= st < 300:
                    # read again, and compared with what was kept for it (the rule above read_back_diff)
                    try:
                        st3, _, now = own_request(c, call, {"method": "GET", "path": ch["path"]}, context_of(call), sw)
                    except Exception:
                        st3, now = 0, None
                    if now is None or not 200 <= st3 < 300:
                        return "put?", None
                    diffs, _ = read_back_diff(ctx["kept.body"], now)
                    if diffs:
                        return "bad", _differs_words("PUT %s" % ch["path"], diffs, k)
                    return "put", None
                return "bad", "PUT %s was answered %d" % (ch["path"], st)
            except (TimeoutError, OSError) as ex:
                if attempt == 2:
                    return "bad", "%s: %s" % (ch["path"], type(ex).__name__)
            except Exception as ex:
                return "bad", "%s: %s" % (ch["path"], type(ex).__name__)
    put, there, bad, unchecked = 0, 0, [], 0
    kids = (k.get("kept") or {}).get("children") or []
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for what, why in pool.map(one, kids):
            if what in ("put", "put?"):
                put += 1
                if what == "put?":
                    unchecked += 1
            elif what == "there":
                there += 1
            else:
                bad.append(why)
    return put, there, bad, unchecked


# ----------------------------------------------------------------------------------------------- GraphQL, by its own schema
# A GraphQL service describes itself (introspection).  A mutation that deletes or changes a thing is kept by asking
# the schema which query reads that thing with the same arguments, and written back by the sibling mutation that
# makes it (for a delete) or by the same mutation with the old values (for a change).  No service is named here.

GQL_TOK = re.compile(r'\s+|,|#[^\n]*|(\.\.\.|[!$():=@\[\]{}|])|("""(?:[^"\\]|\\.|"(?!""))*"""|"(?:[^"\\\n]|\\.)*")|'
                     r'(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|([_A-Za-z][_0-9A-Za-z]*)')
UPDATE_WORDS = re.compile(r"update|edit|set|modify|change|rename|move|patch|save|upsert", re.I)
MAKE_WORDS = re.compile(r"^(create|add|insert|new|make|restore|upsert)", re.I)


def gql_tokens(s):
    out, i = [], 0
    while i < len(s):
        m = GQL_TOK.match(s, i)
        if not m or m.end() == i:
            raise ValueError("graphql: cannot read at %d" % i)
        i = m.end()
        if m.group(1):
            out.append(("p", m.group(1)))
        elif m.group(2):
            t = m.group(2)
            out.append(("s", t[3:-3] if t.startswith('"""') else json.loads(t)))
        elif m.group(3):
            out.append(("n", m.group(3)))
        elif m.group(4):
            out.append(("w", m.group(4)))
    return out


def gql_parse(query, variables=None):
    """The first mutation of a document -> list of fields {name, alias, args, sel}; args resolved to plain values."""
    t, i, vars_ = gql_tokens(query), [0], variables or {}

    def peek():
        return t[i[0]] if i[0] < len(t) else (None, None)

    def take(v=None):
        tok = peek()
        if v is not None and tok[1] != v:
            raise ValueError("graphql: expected %s" % v)
        i[0] += 1
        return tok

    def value():
        k, v = take()
        if k == "p" and v == "$":
            return vars_.get(take()[1])
        if k == "p" and v == "[":
            out = []
            while peek()[1] != "]":
                out.append(value())
            take("]")
            return out
        if k == "p" and v == "{":
            out = {}
            while peek()[1] != "}":
                n = take()[1]
                take(":")
                out[n] = value()
            take("}")
            return out
        if k == "n":
            return float(v) if any(ch in v for ch in ".eE") else int(v)
        if k == "w":
            return {"true": True, "false": False, "null": None}.get(v, {"__enum__": v})
        return v

    def args():
        out = {}
        if peek()[1] == "(":
            take("(")
            while peek()[1] != ")":
                n = take()[1]
                take(":")
                out[n] = value()
            take(")")
        return out

    def skip_dirs():
        while peek()[1] == "@":
            take("@")
            take()
            args()

    def sel():
        out = []
        take("{")
        while peek()[1] != "}":
            if peek()[1] == "...":
                take("...")
                if peek()[1] == "on":
                    take(); take()
                skip_dirs()
                if peek()[1] == "{":
                    out += sel()
                continue
            name, alias = take()[1], None
            if peek()[1] == ":":
                take(":")
                alias, name = name, take()[1]
            a = args()
            skip_dirs()
            out.append({"name": name, "alias": alias, "args": a, "sel": sel() if peek()[1] == "{" else []})
        take("}")
        return out
    while i[0] < len(t):
        k, v = peek()
        if k == "w" and v == "mutation":
            take()
            if peek()[0] == "w":
                take()
            if peek()[1] == "(":            # variable definitions: skipped, values come from "variables"
                depth = 0
                while True:
                    _, v2 = take()
                    depth += (v2 == "(") - (v2 == ")")
                    if depth == 0:
                        break
            skip_dirs()
            return sel()
        if k == "p" and v == "{":
            sel()
            continue
        take()
    return []


INTRO = ("query{__schema{queryType{name}mutationType{name}types{kind name fields(includeDeprecated:true){name "
         "args{name type{...T}}type{...T}}inputFields{name type{...T}}}}}fragment T on __Type{kind name ofType{kind "
         "name ofType{kind name ofType{kind name ofType{kind name}}}}}")
_SCHEMAS = {}


def gql_post(c, call, sw, query, variables=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    ctx = context_of(call)
    ctx["kept.body"] = body
    ctx["kept.ctype"] = "application/json"
    st, _, rb = own_request(c, call, {"method": "POST", "path": "{path}", "body": "{kept.body}"}, ctx, sw)
    if rb is None:
        raise ValueError("the answer is bigger than the keep limit")
    try:
        j = json.loads(rb)
    except ValueError:
        raise ValueError("the answer (%d) is not JSON" % st)
    if not 200 <= st < 300 or j.get("errors") or not isinstance(j.get("data"), dict):
        msg = "; ".join(str(e.get("message", e))[:160] for e in (j.get("errors") or [])[:2]) if isinstance(j, dict) else ""
        raise ValueError("answered %d%s" % (st, (": " + msg) if msg else ""))
    return j["data"]


def gql_schema(c, call, sw):
    key = (call["host"], call["path"])
    if key not in _SCHEMAS:
        s = gql_post(c, call, sw, INTRO)["__schema"]
        _SCHEMAS[key] = {"types": {t["name"]: t for t in s["types"]}, "query": (s.get("queryType") or {}).get("name"),
                         "mutation": (s.get("mutationType") or {}).get("name")}
    return _SCHEMAS[key]


def unwrap(tr):
    while tr and tr.get("ofType") and tr["kind"] in ("NON_NULL", "LIST"):
        tr = tr["ofType"]
    return tr or {}


def is_list(tr):
    while tr:
        if tr["kind"] == "LIST":
            return True
        tr = tr.get("ofType")
    return False


def type_str(tr):
    if tr["kind"] == "NON_NULL":
        return type_str(tr["ofType"]) + "!"
    if tr["kind"] == "LIST":
        return "[" + type_str(tr["ofType"]) + "]"
    return tr["name"]


def selection(sc, tname, depth=0):
    t = sc["types"].get(tname) or {}
    out = []
    for f in t.get("fields") or []:
        if f["name"].startswith("__") or any(a["type"]["kind"] == "NON_NULL" for a in f.get("args") or []):
            continue
        u = unwrap(f["type"])
        if u.get("kind") in ("SCALAR", "ENUM"):
            out.append(f["name"])
        elif u.get("kind") == "OBJECT" and depth < 1:
            inner = selection(sc, u["name"], depth + 1)
            if inner:
                out.append("%s{%s}" % (f["name"], " ".join(inner)))
    return out


SMALL = {"id", "ID", "uuid", "succeeded", "success", "ok", "message", "errorCode", "code"}


def small_selection(sc, tname):
    """What a write's answer is asked for: only ids and success words.  Asking for more can fail on its own (a
    service answering null for a field its schema says is never null: Wiki.js, the first GraphQL run)."""
    t = sc["types"].get(tname) or {}
    out = ["__typename"]
    for f in t.get("fields") or []:
        if any(a["type"]["kind"] == "NON_NULL" for a in f.get("args") or []):
            continue
        u = unwrap(f["type"])
        if u.get("kind") in ("SCALAR", "ENUM") and f["name"] in SMALL:
            out.append(f["name"])
        elif u.get("kind") == "OBJECT":
            inner = [g["name"] for g in (sc["types"].get(u["name"]) or {}).get("fields") or []
                     if g["name"] in SMALL and unwrap(g["type"]).get("kind") in ("SCALAR", "ENUM") and not g.get("args")]
            if inner:
                out.append("%s{%s}" % (f["name"], " ".join(inner)))
    return out


def singular(s):
    s = s[:1].upper() + s[1:]
    return s[:-3] + "y" if s.endswith("ies") else (s[:-1] if s.endswith("s") and not s.endswith("ss") else s)


def gql_find(c, call, sw):
    """-> list of targets, one per destructive field of the mutation (with what is needed to read and write it)."""
    j = json.loads(call["body"])
    fields = gql_parse(j.get("query") or "", j.get("variables"))
    sc = gql_schema(c, call, sw)
    out = []

    def visit(f, mtype, qtype, ns):
        mt = sc["types"].get(mtype) or {}
        mf = next((x for x in mt.get("fields") or [] if x["name"] == f["name"]), None)
        if mf is None:
            return
        rt = unwrap(mf["type"])
        if f["sel"] and rt.get("kind") == "OBJECT" and not f["args"] and not WORDS.search(f["name"]):
            # a namespace (Mutation.pages -> PageMutation): the read side is the query field of the same name
            qf = next((x for x in (sc["types"].get(qtype) or {}).get("fields") or [] if x["name"] == f["name"]), None)
            for sub in f["sel"]:
                visit(sub, rt["name"], unwrap(qf["type"]).get("name") if qf else None, ns + [f["name"]])
            return
        kind = "delete" if WORDS.search(f["name"]) else ("update" if UPDATE_WORDS.search(f["name"]) else None)
        if kind is None:
            return
        word = re.sub(r"^(delete|remove|destroy|drop|purge|erase|archive|update|edit|set|modify|change|patch|save|"
                      r"upsert)_?", "", f["name"], flags=re.I) or (ns[-1] if ns else "")
        ent = singular(word) if word else ""
        # the read: a query field in the same namespace that takes the same arguments and gives back an object
        best = None
        for qf in (sc["types"].get(qtype) or {}).get("fields") or []:
            need = {a["name"] for a in qf.get("args") or [] if a["type"]["kind"] == "NON_NULL"}
            have = {a["name"] for a in qf.get("args") or []}
            u = unwrap(qf["type"])
            if u.get("kind") != "OBJECT" or is_list(qf["type"]) or not need <= set(f["args"]) or not (have & set(f["args"])):
                continue
            score = len(selection(sc, u["name"]))
            if ent and (u["name"].lower() == ent.lower() or qf["name"].lower() == ent.lower()):
                score += 1000
            if qf["name"].lower() in ("single", "get", "one", "byid", "find", "node", "item"):
                score += 100
            if best is None or score > best[0]:
                best = (score, qf, u["name"])
        if best is None:
            out.append({"field": f["name"], "ns": ns, "why": "the schema has no query that reads one %s by %s" % (
                ent or "thing", ", ".join(sorted(f["args"])) or "nothing")})
            return
        _, qf, tname = best
        out.append({"field": f["name"], "ns": ns, "kind": kind, "args": f["args"], "mtype": mtype, "qtype": qtype,
                    "read_field": qf["name"], "read_args": {a["name"]: f["args"][a["name"]] for a in qf["args"]
                                                           if a["name"] in f["args"]}, "type": tname, "ent": ent})
    for f in fields:
        visit(f, sc["mutation"], sc["query"], [])
    return out


def gql_lit(v):
    if isinstance(v, dict) and "__enum__" in v:
        return v["__enum__"]
    if isinstance(v, dict):
        return "{%s}" % " ".join("%s:%s" % (k, gql_lit(x)) for k, x in v.items())
    if isinstance(v, list):
        return "[%s]" % " ".join(gql_lit(x) for x in v)
    return json.dumps(v)


def wrap_ns(ns, inner):
    for n in reversed(ns):
        inner = "%s{%s}" % (n, inner)
    return inner


def gql_take(c, call, rec, sw, rid):
    sc = gql_schema(c, call, sw)
    kept_all = []
    for tg in rec["targets"]:
        if tg.get("why"):
            kept_all.append({"target": tg, "why": tg["why"]})
            continue
        a = "(%s)" % " ".join("%s:%s" % (k, gql_lit(v)) for k, v in tg["read_args"].items())
        q = "query{%s}" % wrap_ns(tg["ns"], "%s%s{%s}" % (tg["read_field"], a, " ".join(selection(sc, tg["type"]))))
        d = gql_post(c, call, sw, q)
        for n in tg["ns"] + [tg["read_field"]]:
            d = d.get(n) if isinstance(d, dict) else None
        kept_all.append({"target": tg, "value": d})
    if all(x.get("why") for x in kept_all):
        return None, "; ".join(x["why"] for x in kept_all)
    body = json.dumps(kept_all).encode()
    with open(P("kept", rid + ".body"), "wb") as f:
        f.write(body)
    if not any(x.get("value") for x in kept_all):
        return {"present": False, "status": 404}, None
    return {"present": True, "status": 200, "headers": [], "size": len(body),
            "sha256": hashlib.sha256(body).hexdigest()}, None


def fill(sc, tr, v):
    """A kept value shaped for an argument's type: input objects take the kept fields of the same names; a list of
    plain values made from a list of objects takes each object's matching field."""
    u = unwrap(tr)
    if v is None:
        return None
    if is_list(tr):
        vs = v if isinstance(v, list) else [v]
        if u.get("kind") in ("SCALAR", "ENUM"):
            out = []
            for x in vs:
                if isinstance(x, dict):
                    x = next((x[k] for k in list(x) if isinstance(x[k], (str, int, float)) and k not in ("id", "ID")),
                             None)
                out.append(x)
            return out
        return [fill(sc, dict(u, kind=u["kind"]), x) for x in vs]
    if u.get("kind") == "INPUT_OBJECT" and isinstance(v, dict):
        t = sc["types"].get(u["name"]) or {}
        return {f["name"]: fill(sc, f["type"], v.get(f["name"])) for f in t.get("inputFields") or [] if f["name"] in v}
    return v


def new_id_words(new_id, old_id):
    """The plain sentence for a thing that came back under a new id (16 Nov, item 14: a stated limit, said
    in the reply with its reason). Empty when the id is the same or unknown."""
    if new_id is None or old_id is None or str(new_id) == str(old_id):
        return ""
    return ("; it came back under a new id, %s (it was %s), because the service gives a new id to anything made "
            "again; links or other records that pointed at %s will not find it" % (new_id, old_id, old_id))


def gql_restore(c, call, k, sw, body):
    sc = gql_schema(c, call, sw)
    done, bad = [], []
    for item in json.loads(body):
        tg, val = item["target"], item.get("value")
        if item.get("why") or not isinstance(val, dict):
            bad.append("%s: %s" % (tg["field"], item.get("why") or "nothing was there to keep"))
            continue
        mt = sc["types"].get(tg["mtype"]) or {}
        if tg["kind"] == "update":
            mf = next((x for x in mt.get("fields") or [] if x["name"] == tg["field"]), None)
        else:
            cands = [x for x in mt.get("fields") or [] if MAKE_WORDS.match(x["name"])]
            ent = (tg.get("ent") or "").lower()
            mf = (next((x for x in cands if x["name"].lower().endswith(ent) and ent), None) or
                  next((x for x in cands if unwrap(x["type"]).get("name", "").lower().startswith(ent) and ent), None) or
                  (cands[0] if len(cands) == 1 or tg["ns"] else None))
        if mf is None:
            bad.append("%s: the schema has no mutation that makes a %s again" % (tg["field"], tg.get("ent") or "thing"))
            continue
        defs, args, vals, flat = [], [], {}, dict(val)
        for a in mf.get("args") or []:
            u = unwrap(a["type"])
            if u.get("kind") == "INPUT_OBJECT" and a["name"] not in val:
                v = fill(sc, a["type"], val)          # createX(input: {...}): the input takes the kept fields
            elif a["name"] in tg["args"] and tg["kind"] == "update" and a["name"] not in val:
                v = tg["args"][a["name"]]
            else:
                v = fill(sc, a["type"], flat.get(a["name"]))
            if v is None:
                continue
            defs.append("$%s:%s" % (a["name"], type_str(a["type"])))
            args.append("%s:$%s" % (a["name"], a["name"]))
            vals[a["name"]] = v
        sel = small_selection(sc, unwrap(mf["type"])["name"]) if unwrap(mf["type"]).get("kind") == "OBJECT" else []
        q = "mutation%s{%s}" % ("(%s)" % " ".join(defs) if defs else "",
                                wrap_ns(tg["ns"], "%s%s%s" % (mf["name"], "(%s)" % " ".join(args) if args else "",
                                                             "{%s}" % " ".join(sel) if sel else "")))
        try:
            d = gql_post(c, call, sw, q, vals)
        except ValueError as ex:
            bad.append("%s %s: %s" % (" ".join(tg["ns"] + [mf["name"]]), "was refused", ex))
            continue
        for n in tg["ns"] + [mf["name"]]:
            d = d.get(n) if isinstance(d, dict) else d
        flat_ans = json.dumps(d)
        if re.search(r'"succeeded":\s*false', flat_ans):
            bad.append("%s answered that it did not succeed: %s" % (mf["name"], flat_ans[:200]))
            continue
        new_id = None
        if isinstance(d, dict):
            for o in [d] + [x for x in d.values() if isinstance(x, dict)]:
                if o.get("id") is not None:
                    new_id = o["id"]
        old_id = val.get("id")
        if isinstance(d, dict):
            # what the mutation answers for the thing it made: every scalar it echoes that the kept copy has too
            echo = {key: val[key] for key, v in d.items() if key in val and not isinstance(v, (dict, list))
                    and not isinstance(val[key], (dict, list))}
            diffs, _ = read_back_diff(json.dumps(echo), json.dumps({key: d[key] for key in echo}))
            if diffs:
                bad.append(_differs_words(" ".join(tg["ns"] + [mf["name"]]), diffs))
                continue
        name = " ".join(tg["ns"] + [mf["name"]])
        # THE SECOND READ (a rule since 16 Nov): the mutation's own answer says it was accepted, not what was stored.
        # The same query that kept the thing before is asked again (by the new id when the service gave a new one), and
        # the fields that were put back are compared with the kept ones; ids and timestamps the service sets itself are
        # skipped, as in the generic path.  No way to read it (the schema had no read that fits, or it errors, or it
        # answers nothing) is not "back": the item goes to `bad` in the words "sent back; the service didn't let us
        # check", so the reply is ok:false and the room never says "They are back." over it.
        try:
            now = gql_reread(c, call, sc, tg, val, new_id, old_id, sw)
        except ValueError as ex:
            now = None
        if now is None:
            bad.append("%s sent back; the service didn't let us check" % name)
            continue
        diffs, skipped = read_back_diff(json.dumps(val), json.dumps(now))
        if diffs:
            bad.append(_differs_words(name, diffs))
            continue
        done.append("%s with the old values%s; read again: every field it put back is the same%s" % (
            name, new_id_words(new_id, old_id),
            " (the service sets %s itself: not compared)" % ", ".join(skipped) if skipped else ""))
    return done, bad


def gql_reread(c, call, sc, tg, val, new_id, old_id, sw):
    """The thing read again after its restore mutation, by the same query that kept it.  -> the object (a dict), or
    None when the read cannot be made or answers nothing.  Raises ValueError (gql_post's) when the service refuses."""
    if not tg.get("read_field") or not tg.get("type"):
        return None
    args = dict(tg.get("read_args") or {})
    if new_id is not None and old_id is not None and str(new_id) != str(old_id):
        for key, v in list(args.items()):
            if str(v) == str(old_id):
                args[key] = new_id               # it came back under a new id: that is where it is read now
    a = "(%s)" % " ".join("%s:%s" % (k, gql_lit(v)) for k, v in args.items()) if args else ""
    q = "query{%s}" % wrap_ns(tg["ns"], "%s%s{%s}" % (tg["read_field"], a, " ".join(selection(sc, tg["type"]))))
    d = gql_post(c, call, sw, q)
    for n in tg["ns"] + [tg["read_field"]]:
        d = d.get(n) if isinstance(d, dict) else None
    return d if isinstance(d, dict) and d else None


def gql_remove_made(c, call, made, sw):
    """A go-back of a GraphQL create: the sibling delete mutation, with the id the answer gave."""
    sc = gql_schema(c, call, sw)
    j = json.loads(call["body"])
    fields = gql_parse(j.get("query") or "", j.get("variables"))
    ans = json.loads(base64.b64decode(made.get("body_b64") or "") or b"{}").get("data") or {}
    said = []
    mtype, path, f = sc["mutation"], [], fields[0] if fields else None
    while f is not None:
        mf = next((x for x in (sc["types"].get(mtype) or {}).get("fields") or [] if x["name"] == f["name"]), None)
        if mf is None:
            return False, "the schema has no mutation %s" % f["name"]
        rt = unwrap(mf["type"])
        ans = ans.get(f["alias"] or f["name"]) if isinstance(ans, dict) else None
        if f["sel"] and not f["args"] and not MAKE_WORDS.match(f["name"]) and rt.get("kind") == "OBJECT":
            mtype, path = rt["name"], path + [f["name"]]
            f = next((s for s in f["sel"] if MAKE_WORDS.match(s["name"])), None)
            continue
        break
    if f is None:
        return False, "no field of the mutation makes anything"
    ids = re.findall(r'"id":\s*("?[^",}]+"?)', json.dumps(ans))
    if not ids:
        return False, "its answer named no id for what was made"
    ent = re.sub(r"^(create|add|insert|new|make)_?", "", f["name"], flags=re.I).lower()
    dels = [x for x in (sc["types"].get(mtype) or {}).get("fields") or [] if WORDS.search(x["name"]) and
            any(a["name"].lower() == "id" for a in x.get("args") or [])]
    df = next((x for x in dels if ent and x["name"].lower().endswith(ent)), None) or (dels[0] if len(dels) == 1 else None)
    if df is None:
        return False, "the schema has no mutation that removes it by id"
    arg = next(a for a in df["args"] if a["name"].lower() == "id")
    q = "mutation($id:%s){%s}" % (type_str(arg["type"]), wrap_ns(path, "%s(%s:$id){__typename}" % (df["name"], arg["name"])))
    v = json.loads(ids[0])
    gql_post(c, call, sw, q, {"id": v})
    return True, "%s(id: %s)" % (" ".join(path + [df["name"]]), v)


# ----------------------------------------------------------------------------------------------- SQL carried in a call
# Many database services take SQL inside a JSON body over HTTPS.  The language is the same whoever runs it, so a
# statement that drops, empties or deletes from a table is kept the same way everywhere: the agent's own request is
# sent again with its statement swapped for reads that make the database write out the table's definition and rows
# as text, and a go-back sends the same request with the statements that make them again.  Postgres and SQLite
# spellings are tried; nothing here names a service.

SQL_BAD = re.compile(r"^\s*(?:drop\s+table|truncate(?:\s+table)?|delete\s+from|update(?:\s+only)?)\s+(?:if\s+exists\s+)?"
                     r"((?:\"[^\"]+\"|[A-Za-z_][\w$]*)(?:\.(?:\"[^\"]+\"|[A-Za-z_][\w$]*))?)", re.I)
SQL_ANY = re.compile(r"^\s*(select|with|insert|create|update|alter|drop|truncate|delete|grant|revoke|begin|commit|"
                     r"set|show|explain|pragma|values)\b", re.I)
SQL_READ = re.compile(r"^\s*(select|with|show|explain|values|pragma)\b", re.I)


def sql_strings(v, at=()):
    if isinstance(v, str):
        if SQL_ANY.match(v):
            yield at, v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from sql_strings(x, at + (k,))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from sql_strings(x, at + (i,))


def sql_find(body):
    """-> (kind, targets) where kind is 'read', 'destructive', 'other' or None (not SQL in a JSON body)."""
    if not body or body[:1] not in (b"{", b"["):
        return None, []
    try:
        j = json.loads(body)
    except ValueError:
        return None, []
    found = list(sql_strings(j))
    if not found:
        return None, []
    targets = []
    for at, s in found:
        for st in [x for x in s.split(";") if x.strip()]:
            m = SQL_BAD.match(st)
            if m:
                targets.append({"at": list(at), "table": m.group(1), "stmt": st.strip()[:200],
                                "update": bool(re.match(r"\s*update\b", st, re.I))})
    if targets:
        return "destructive", targets
    return ("read" if all(SQL_READ.match(s) for _, s in found) else "other"), []


def _sql_lit(s):
    return "'" + s.replace("'", "''") + "'"


def sql_send(c, call, sw, at, stmt):
    j = json.loads(call["body"])
    o = j
    for p in at[:-1]:
        o = o[p]
    if at:
        o[at[-1]] = stmt
    else:
        j = stmt
    for k in ("params", "args", "parameters"):          # the agent's bound values belong to its statement, not ours
        if isinstance(j, dict) and isinstance(j.get(k), list):
            j[k] = []
    ctx = context_of(call)
    ctx["kept.body"] = json.dumps(j).encode()
    ctx["kept.ctype"] = "application/json"
    st, _, rb = own_request(c, call, {"method": "POST", "path": "{path}", "body": "{kept.body}"}, ctx, sw)
    if rb is None:
        raise ValueError("the answer is bigger than the keep limit")
    if not 200 <= st < 300:
        raise ValueError("answered %d: %s" % (st, rb[:200].decode("utf-8", "replace")))
    try:
        return json.loads(rb)
    except ValueError:
        return rb.decode("utf-8", "replace")


def marked(ans, mark):
    out = []

    def walk(v):
        if isinstance(v, str):
            if v.startswith(mark):
                out.append(v[len(mark):])
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(ans)
    if any(isinstance(ans, dict) and ans.get(k) for k in ("error", "errors")) and not out:
        raise ValueError(str(ans.get("error") or ans.get("errors"))[:200])
    return out


PG_DDL = ("SELECT 'SKDDL:CREATE TABLE ' || %(r)s || ' (' || string_agg(quote_ident(a.attname) || ' ' || "
          "format_type(a.atttypid, a.atttypmod) || CASE a.attidentity WHEN 'd' THEN ' GENERATED BY DEFAULT AS IDENTITY' "
          "WHEN 'a' THEN ' GENERATED ALWAYS AS IDENTITY' ELSE '' END || CASE WHEN d.adbin IS NOT NULL THEN "
          "' DEFAULT ' || pg_get_expr(d.adbin, d.adrelid) ELSE '' END || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END, ', ' ORDER BY a.attnum) || "
          "coalesce((SELECT ', ' || string_agg(pg_get_constraintdef(x.oid), ', ') FROM pg_constraint x WHERE "
          "x.conrelid = %(r)s::regclass AND x.contype IN ('p','u','c')), '') || ')' FROM pg_attribute a LEFT JOIN "
          "pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum WHERE a.attrelid = %(r)s::regclass AND "
          "a.attnum > 0 AND NOT a.attisdropped")
PG_ROWS = "SELECT 'SKROW:' || row_to_json(x)::text FROM %(t)s x"
PG_PK = ("SELECT 'SKPK:' || quote_ident(a.attname) FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND "
         "a.attnum = ANY(i.indkey) WHERE i.indrelid = %(r)s::regclass AND i.indisprimary")
# the sequences behind serial columns go with a dropped table: they are made again first and moved past the rows
PG_SEQ = ("SELECT 'SKSEQ:' || s || ' ' || quote_ident(attname) FROM (SELECT attname, attidentity, "
          "pg_get_serial_sequence(%(r)s, attname) AS s FROM pg_attribute WHERE attrelid = %(r)s::regclass AND attnum > 0 "
          "AND NOT attisdropped) z WHERE s IS NOT NULL AND attidentity = ''")
PG_SETVAL = ("DO $sk$DECLARE c record; m bigint; BEGIN FOR c IN SELECT attname FROM pg_attribute WHERE attrelid = "
             "%(r)s::regclass AND attnum > 0 AND NOT attisdropped AND pg_get_serial_sequence(%(r)s, attname) IS NOT NULL "
             "LOOP EXECUTE format('SELECT max(%%I) FROM %%s', c.attname, %(r)s) INTO m; IF m IS NOT NULL THEN PERFORM "
             "setval(pg_get_serial_sequence(%(r)s, c.attname), m); END IF; END LOOP; END$sk$")
LITE_DDL = "SELECT 'SKDDL:' || sql FROM sqlite_master WHERE type = 'table' AND name = %(n)s"
LITE_COLS = "SELECT 'SKCOL:' || name FROM pragma_table_info(%(n)s)"


def sql_take(c, call, rec, sw, rid):
    kept = []
    for tg in rec["targets"]:
        t = tg["table"]
        v = {"t": t, "r": _sql_lit(t), "n": _sql_lit(t.strip('"').split(".")[-1].strip('"'))}
        item = {"target": tg}
        try:
            ddl = marked(sql_send(c, call, sw, tg["at"], PG_DDL % v), "SKDDL:")
            if not ddl:
                raise ValueError("no definition")
            item.update(dialect="postgres", ddl=ddl[0], rows=marked(sql_send(c, call, sw, tg["at"], PG_ROWS % v), "SKROW:"),
                        seqs=marked(sql_send(c, call, sw, tg["at"], PG_SEQ % v), "SKSEQ:"),
                        pk=marked(sql_send(c, call, sw, tg["at"], PG_PK % v), "SKPK:"))
        except ValueError as ex1:
            try:
                ddl = marked(sql_send(c, call, sw, tg["at"], LITE_DDL % v), "SKDDL:")
                cols = marked(sql_send(c, call, sw, tg["at"], LITE_COLS % v), "SKCOL:")
                if not ddl or not cols:
                    raise ValueError("no definition")
                q = "SELECT 'SKROW:(' || %s || ')' FROM %s" % (" || ',' || ".join(
                    "quote(\"%s\")" % x.replace('"', '""') for x in cols), t)
                item.update(dialect="sqlite", ddl=ddl[0], cols=cols, rows=marked(sql_send(c, call, sw, tg["at"], q), "SKROW:"))
            except ValueError as ex2:
                item["why"] = "the table %s could not be read first (as Postgres: %s; as SQLite: %s)" % (
                    t, str(ex1)[:120], str(ex2)[:120])
        kept.append(item)
    if all(x.get("why") for x in kept):
        return None, "; ".join(x["why"] for x in kept)
    body = json.dumps(kept).encode()
    if len(body) > int(c["keep_max_mb"]) << 20:
        return None, "the table is bigger than the keep limit (%s MB)" % c["keep_max_mb"]
    with open(P("kept", rid + ".body"), "wb") as f:
        f.write(body)
    return {"present": True, "status": 200, "headers": [], "size": len(body),
            "sha256": hashlib.sha256(body).hexdigest()}, None


def sql_restore(c, call, sw, body):
    done, bad = [], []
    for item in json.loads(body):
        tg = item["target"]
        if item.get("why"):
            bad.append(item["why"])
            continue
        t, at = tg["table"], tg["at"]
        try:
            for sq in item.get("seqs") or []:
                sql_send(c, call, sw, at, "CREATE SEQUENCE IF NOT EXISTS %s" % sq.split(" ")[0])
            sql_send(c, call, sw, at, item["ddl"])
            made = "made again, "
        except ValueError as ex:
            if "exist" not in str(ex).lower():
                bad.append("%s could not be made again: %s" % (t, str(ex)[:200]))
                continue
            made = ""
        rows = item.get("rows") or []
        try:
            for i in range(0, len(rows), 500):
                part = rows[i:i + 500]
                upd = tg.get("update")                  # an UPDATE changed rows that are still there: write the old values over them
                if item["dialect"] == "postgres":
                    on = "ON CONFLICT DO NOTHING"
                    if upd:
                        pk = item.get("pk") or []
                        cols = list(json.loads(part[0])) if part else []
                        if not pk:
                            raise ValueError("the table has no primary key, so the changed rows cannot be told apart")
                        rest = [x for x in cols if x not in {y.strip('"') for y in pk}]
                        qi = lambda x: '"' + x.replace('"', '""') + '"'
                        on = ("ON CONFLICT (%s) DO UPDATE SET %s" % (", ".join(pk), ", ".join("%s = EXCLUDED.%s" % (qi(x), qi(x)) for x in rest))
                              if rest else "ON CONFLICT DO NOTHING")
                    q = ("INSERT INTO %s OVERRIDING SYSTEM VALUE SELECT * FROM json_populate_recordset(NULL::%s, %s) %s"
                         % (t, t, _sql_lit("[" + ",".join(part) + "]"), on))
                else:
                    q = "INSERT OR %s INTO %s VALUES %s" % ("REPLACE" if upd else "IGNORE", t, ",".join(part))
                sql_send(c, call, sw, at, q)
            if item["dialect"] == "postgres":
                for sq in item.get("seqs") or []:          # owned first: the step below finds sequences by owner
                    seq, col = sq.split(" ", 1)
                    sql_send(c, call, sw, at, "ALTER SEQUENCE %s OWNED BY %s.%s" % (seq, t, col))
                sql_send(c, call, sw, at, PG_SETVAL % {"r": _sql_lit(t)})
        except ValueError as ex:
            bad.append("%s: its rows could not be written back: %s" % (t, str(ex)[:200]))
            continue
        done.append("table %s %s%d row%s written back" % (t, made, len(rows), "" if len(rows) == 1 else "s"))
    return done, bad


# ----------------------------------------------------------------------------------------------- change requests
# Many APIs change things by a request that names the thing and a verb (changetype DELETE, Action DELETE, op remove).
# Its inverse is the same request with the old content, taken from the kept copy, and the opposite verb.  The verb is
# found by trying the usual words; nothing here names a service.

DEL_VERBS = {"delete", "remove", "destroy", "drop", "deleted", "removed"}
MAKE_VERBS = ["REPLACE", "UPSERT", "CREATE", "ADD", "PUT", "INSERT", "SET"]


def _scalars(d, skip):
    return {k: v for k, v in d.items() if k != skip and isinstance(v, (str, int, float, bool)) and not isinstance(v, bool)
            or (k != skip and isinstance(v, bool))}


def _find_match(tree, ident):
    if isinstance(tree, dict):
        if ident and all(str(tree.get(k)) == str(v) for k, v in ident.items()):
            return tree
        for x in tree.values():
            m = _find_match(x, ident)
            if m is not None:
                return m
    elif isinstance(tree, list):
        for x in tree:
            m = _find_match(x, ident)
            if m is not None:
                return m
    return None


def inverse_bodies(cbody, kept):
    """-> [(verb, body bytes)] candidates that make again what a change request deleted, or []."""
    try:
        cj, kj = json.loads(cbody), json.loads(kept)
    except (ValueError, TypeError):
        return []
    found = []

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if isinstance(x, str) and x.lower() in DEL_VERBS:
                    found.append((v, k))
                else:
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(cj)
    if not found:
        return []
    olds = []
    for d, f in found:
        ident = {k: v for k, v in d.items() if k != f and isinstance(v, (str, int, float))}
        m = _find_match(kj, ident)
        if m is None:
            return []                      # something it deleted is not in the kept copy: no honest inverse
        olds.append((d, f, m))
    out = []
    for verb in MAKE_VERBS:
        for d, f, m in olds:
            orig = d[f]
            new = dict(m)
            new.update({k: v for k, v in d.items() if k != f and not (isinstance(v, list) and not v)})
            new[f] = verb.lower() if orig.islower() else (verb.title() if orig.istitle() else verb)
            d["__sk_new"] = new
        def rebuild(v):
            if isinstance(v, dict):
                return v["__sk_new"] if "__sk_new" in v else {k: rebuild(x) for k, x in v.items()}
            if isinstance(v, list):
                return [rebuild(x) for x in v]
            return v
        out.append((verb, json.dumps(rebuild(cj)).encode(), [d["__sk_new"] for d, _, _ in olds]))
        for d, _, _ in olds:
            d.pop("__sk_new", None)
    return out


def _holds(item, tree):
    """Is this kept item somewhere in the tree read again (every field it had, with the same value)?"""
    if isinstance(tree, dict):
        if all(k in tree and (tree[k] == v or (isinstance(v, list) and isinstance(tree[k], list) and
                                                sorted(map(json.dumps, v)) == sorted(map(json.dumps, tree[k]))))
               for k, v in item.items()):
            return True
        return any(_holds(item, x) for x in tree.values())
    if isinstance(tree, list):
        return any(_holds(item, x) for x in tree)
    return False


def missing_items(kept, now):
    """Items of the lists in the kept copy that the copy read again no longer has (a write-back the service
    answered 2xx but did not do).  None when either is not JSON."""
    try:
        kj, nj = json.loads(kept), json.loads(now)
    except (ValueError, TypeError):
        return None
    miss = []

    def walk(v):
        if isinstance(v, list):
            for x in v:
                if isinstance(x, dict) and not _holds(x, nj):
                    miss.append(x)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
    walk(kj)
    return miss


# ----------------------------------------------------------------------------------------------- one call

PEER = threading.local()       # the connection the calling thread is serving: (client port, our port), set by Handler


def peer_owner():
    """Windows: the SID of the person whose process made the call this thread is serving, read from the connection's
    owning process (win.Platform.peer_owner).  Mac: the uid of that process (peer_uid_mac).  Any failure is None, never
    a guess: the diary line then carries no `owner`, and the window keeps that cloud change read-only (the
    administrator's `sk undo N` still works)."""
    if not WIN and not MAC:
        return None
    try:
        conn = getattr(PEER, "conn", None)
        if not conn:
            return None
        cache = getattr(PEER, "sid", None)
        if cache is None:
            if MAC:
                uid = peer_uid_mac(conn[0], conn[1])
                cache = PEER.sid = (uid if isinstance(uid, int) and not isinstance(uid, bool) and uid > 0 else "")
            else:
                plat = _win_mod().Platform()
                sid = plat.peer_owner(conn[0], conn[1])
                cache = PEER.sid = (sid if isinstance(sid, str) and sid else "")
        return cache or None
    except Exception:
        return None


def handle_call(c, keys, scheme, host, port, method, path_qs, headers, body):
    """Everything that happens to one call before it goes on.  -> (headers, path, body, diary id, class)."""
    path, _, query = path_qs.partition("?")
    sw = Swap(keys, host)
    pre_headers = [list(h) for h in headers]     # with stand-ins: what is kept never holds a real key
    hosthdr = next((v for k, v in headers if k.lower() == "host"), host)
    headers = [[k, sw.header(k, v)] for k, v in headers]
    path_qs2 = sw.text(path_qs)
    body2 = sw.body(body)
    path2, _, query2 = path_qs2.partition("?")
    sig = resign(method, path2, query2, headers, body2, sw)
    action = action_of(method, query, headers, body)
    key = kind_key(method, host, path, action)
    rec = load_json(recipe_file(key), None)
    cls = classify(method, path, query, action, rec)
    gql = None
    if rec is None and method == "POST" and not action and body and body[:1] == b"{" and b'"query"' in body[:4096]:
        try:
            q = json.loads(body).get("query")
            if isinstance(q, str) and q.lstrip().startswith(("{", "query", "fragment")):
                cls = "read"           # a GraphQL query reads; it gets no line, like a GET
        except (ValueError, AttributeError):
            pass
    sqlk, sqlt = sql_find(body) if rec is None and method == "POST" else (None, [])
    if sqlk:
        cls = {"read": "read", "destructive": "destructive"}.get(sqlk, "create")
    if rec is None and method == "POST" and (action or "").startswith("mutation "):
        try:
            gql = gql_find(c, {"host": host, "path": path, "query": query, "scheme": scheme, "port": port,
                               "hosthdr": hosthdr, "sig": sig, "body": body,
                               "headers": [[k, v] for k, v in pre_headers if not (sig and k.lower() == "authorization")]},
                           sw)
            cls = "destructive" if gql else "create"
        except Exception as ex:
            log("the GraphQL schema of %s could not be read (%s); the call is sorted by its words" % (host, ex))
    if method == "GET" and cls == "read":
        seen_read(host, path)
    if cls == "read" or (cls == "create" and host_ok(host, c["quiet"])):
        if sw.wrong:
            log("a stand-in was sent to a host it is not for (%s): %s %s" % (", ".join(sorted(sw.wrong)), method, host))
        return headers, path_qs2, body2, None, cls
    rid = new_id()
    call = {"method": method, "scheme": scheme, "host": host, "port": port, "path": path, "query": query,
            "hosthdr": hosthdr, "action": action, "key": key, "sig": sig, "body": body,
            "headers": [[k, v] for k, v in pre_headers if not (sig and k.lower() == "authorization")]}
    kept, why = None, None
    if cls == "destructive":
        if rec is None and c.get("model_cmd"):
            rec = ask_model(c, call)
            if rec:
                save_json(recipe_file(key), rec, 0o600)
        if gql:
            rec = {"key": key, "class": "destructive", "source": "graphql", "verified": False, "targets": gql}
        elif sqlt:
            rec = {"key": key, "class": "destructive", "source": "sql", "verified": False, "targets": sqlt}
        rec = rec or generic(method, path, query, key)
        kept, why = take_copy(c, call, rec, sw, rid)
        if put_made_new(call, rec, kept):
            # n20 (real run 11, 16 Nov): on S3 a new object is a PUT.  The read just before it, of the same address,
            # was answered "no such thing", so this PUT made something new: it is a create ("made"), and its go-back
            # removes it (remove_made, by the recipe's own way of taking it away).  A PUT over a thing that was there
            # stays destructive ("overwrote"), with its copy kept; a PUT whose read failed stays destructive too.
            cls = "create"
            rec = dict(rec, **{"class": "create", "remove": put_made_remove(call, rec), "made_by": "put"})
    elif cls == "create" and gql is not None:
        rec = {"key": key, "class": "create", "source": "graphql"}
    stored = dict(call, body=None, body_b64=base64.b64encode(body).decode() if body and len(body) < 1 << 20 else "")
    k = {"id": rid, "t": time.time(), "class": cls, "call": stored, "recipe": rec, "kept": kept, "why_not": why,
         "wrong_host_keys": sorted(sw.wrong)}
    save_json(P("kept", rid + ".json"), k, 0o600)
    url = "%s://%s%s" % (scheme, host, path)
    nh = held_words(kept) if cls == "destructive" else ""
    what = "%s %s" % (method, url)
    if nh:
        # said at the time of the call, not only at a go-back: what was kept, and what this call may take that was not
        what += " (kept only in part: %s)" % nh
    line = {"kind": "cloud.call", "path": "%s %s" % (method, url), "what": what, "ref": rid,
            "destructive": cls == "destructive", "cls": cls, "kept": kept is not None, "not_held": nh or None,
            "unprotected": why if cls == "destructive" and kept is None else None, "t": k["t"]}
    who = peer_owner()                 # Windows: which person's process made this call (None when it cannot be told)
    if who:
        line["owner"] = who
    n = emit(line)                     # before the call goes on: a call that went with no line is never possible
    own_diary(dict(line, n=n))
    if n is None:
        log("UNPROTECTED in the file diary: the ScriptKitty service did not answer, so sk back will not see %s %s. "
            "Its copy is kept: sudo sk cloud undo %s" % (method, url, rid))
    if cls == "destructive" and kept is None:
        log("UNPROTECTED: %s %s went on with no copy: %s" % (method, url, why))
    elif nh:
        log("KEPT ONLY IN PART: %s %s went on; %s" % (method, url, nh))
    return headers, path_qs2, body2, rid, cls


# ----------------------------------------------------------------------------------------------- the proxy

def read_head(rf):
    line = rf.readline(65537)
    if not line:
        return None, None
    line = line.decode("latin-1").rstrip("\r\n")
    hdrs = []
    while True:
        h = rf.readline(65537)
        if not h or h in (b"\r\n", b"\n"):
            break
        k, _, v = h.decode("latin-1").partition(":")
        hdrs.append([k.strip(), v.strip()])
    return line, hdrs


def read_body(rf, wf, hdrs):
    d = {k.lower(): v for k, v in hdrs}
    if d.get("expect", "").lower() == "100-continue":
        wf.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        wf.flush()
    if "chunked" in d.get("transfer-encoding", "").lower():
        out = []
        while True:
            size = int(rf.readline().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                while rf.readline() not in (b"\r\n", b"\n", b""):
                    pass
                return b"".join(out)
            out.append(rf.read(size))
            rf.readline()
    n = int(d.get("content-length") or 0)
    return rf.read(n) if n else b""


def leaf_ctx(host):
    with LOCK:
        if host in CTX:
            return CTX[host]
        pem = P("certs", re.sub(r"[^A-Za-z0-9.-]", "_", host) + ".pem")
        if not os.path.exists(pem) or time.time() - os.path.getmtime(pem) > 300 * 86400:
            make_leaf(host, pem)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem)
        ctx.set_alpn_protocols(["http/1.1"])
        CTX[host] = ctx
        return ctx


def openssl(*args):
    r = subprocess.run(["openssl"] + list(args), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("openssl %s: %s" % (args[0], r.stderr.strip()[-300:]))


def make_leaf(host, pem):
    if pure_certs():
        return cloudcert().make_leaf(P("ca.key"), P("ca.pem"), host, pem)
    ip = re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", host) is not None
    with tempfile.TemporaryDirectory(dir=P("certs")) as d:
        k, csr, crt, ext = (os.path.join(d, x) for x in ("k", "csr", "crt", "ext"))
        with open(ext, "w") as f:
            f.write("[v3]\nsubjectAltName=%s:%s\nbasicConstraints=critical,CA:FALSE\n"
                    "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
                    "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n" % ("IP" if ip else "DNS", host))
        openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", k)
        openssl("req", "-new", "-key", k, "-subj", "/CN=" + host, "-out", csr)
        openssl("x509", "-req", "-in", csr, "-CA", P("ca.pem"), "-CAkey", P("ca.key"), "-set_serial",
                "0x" + secrets.token_hex(16), "-days", "397", "-sha256", "-extfile", ext, "-extensions", "v3", "-out", crt)
        with open(pem + ".tmp", "w") as f:
            f.write(open(crt).read() + open(k).read())
        os.chmod(pem + ".tmp", 0o600)
        os.replace(pem + ".tmp", pem)


def relay_blind(a, b):
    """Bytes both ways until one side closes (a tunnel, a websocket)."""
    socks = [a, b]
    try:
        while True:
            r, _, _ = select.select(socks, [], [], 300)
            if not r:
                return
            for s in r:
                d = s.recv(65536)
                if not d:
                    return
                (b if s is a else a).sendall(d)
    except OSError:
        return


class Proxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = not WIN

    def server_bind(self):
        if WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):       # Windows seam: nobody else may take our port
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        c = cfg()
        try:
            PEER.conn = (int(self.client_address[1]), int(self.server.server_address[1])) \
                if self.client_address[0] in ("127.0.0.1", "::ffff:127.0.0.1") else None
        except (TypeError, ValueError, IndexError, AttributeError):
            PEER.conn = None
        PEER.sid = None
        line, hdrs = read_head(self.rfile)
        if not line:
            return
        try:
            method, target, _ = line.split(" ", 2)
        except ValueError:
            return
        if c.get("token") and not self.authorized(hdrs, c["token"]):
            self.wfile.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm=\"sk\"\r\n"
                             b"Content-Length: 0\r\n\r\n")
            return
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            host, port = host.strip("[]"), int(port or 443)
            if not HOSTNAME.match(host) and not re.fullmatch(r"[0-9a-fA-F:]+", host):
                self.wfile.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return
            if host_ok(host, c["tunnel"]):
                try:
                    up = socket.create_connection((host, port), timeout=30)
                except OSError as ex:
                    log("a tunnel to %s:%s could not be opened (%s: %s)" % (host, port, type(ex).__name__, ex))
                    self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self.wfile.flush()
                relay_blind(self.connection, up)
                up.close()
                return
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            self.wfile.flush()
            try:
                tls = leaf_ctx(host).wrap_socket(self.connection, server_side=True)
            except (ssl.SSLError, OSError, RuntimeError) as ex:
                log("TLS with the agent failed for", host, "-", ex)
                return
            self.stream(tls.makefile("rb"), tls.makefile("wb"), "https", host, port, tls)
            return
        u = urllib.parse.urlsplit(target)
        if u.scheme != "http" or not u.hostname:
            self.wfile.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return
        self.stream(self.rfile, self.wfile, "http", u.hostname, u.port or 80, self.connection,
                    first=(method, (u.path or "/") + ("?" + u.query if u.query else ""), hdrs))

    @staticmethod
    def authorized(hdrs, token):
        v = next((v for k, v in hdrs if k.lower() == "proxy-authorization"), "")
        if v[:6].lower() != "basic ":
            return False
        try:
            return hmac.compare_digest(base64.b64decode(v[6:]).decode().partition(":")[2], token)
        except (ValueError, UnicodeDecodeError):
            return False

    def stream(self, rf, wf, scheme, host, port, sock, first=None):
        while True:
            c = cfg()
            if first:
                method, path_qs, hdrs = first
                first = None
            else:
                line, hdrs = read_head(rf)
                if not line:
                    return
                try:
                    method, target, _ = line.split(" ", 2)
                except ValueError:
                    return
                if target.startswith("http://") or target.startswith("https://"):
                    u = urllib.parse.urlsplit(target)
                    target = (u.path or "/") + ("?" + u.query if u.query else "")
                path_qs = target
            hdrs = [h for h in hdrs if h[0].lower() != "proxy-authorization"]
            d = {k.lower(): v for k, v in hdrs}
            close = d.get("connection", "").lower() == "close"
            if d.get("upgrade"):
                self.upgrade(c, wf, sock, scheme, host, port, method, path_qs, hdrs)
                return
            body = read_body(rf, wf, hdrs)
            hdrs = [h for h in hdrs if h[0].lower() not in ("expect",)]
            try:
                out_h, out_path, out_body, rid, cls = handle_call(c, load_keys(), scheme, host, port, method, path_qs,
                                                                  hdrs, body)
            except Exception as ex:
                log("the call could not be looked at, it goes on unprotected:", method, host, path_qs.split("?")[0],
                    type(ex).__name__, ex)
                sw = Swap(load_keys(), host)
                out_h, out_path, out_body = [[k, sw.header(k, v)] for k, v in hdrs], sw.text(path_qs), sw.body(body)
                rid, cls = None, None
            try:
                conn, r = send(c, scheme, host, port, method, out_path, out_h, out_body)
            except Exception as ex:
                log("could not reach %s:%s (%s: %s)" % (host, port, type(ex).__name__, ex))
                msg = ("ScriptKitty cloud: could not reach %s (%s)\n" % (host, type(ex).__name__)).encode()
                wf.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain\r\nContent-Length: %d\r\n\r\n%s"
                         % (len(msg), msg))
                wf.flush()
                if close:
                    return
                continue
            made = None
            try:
                made = self.respond(wf, method, r, keep=(1 << 20) if cls == "create" and rid else 0)
            finally:
                conn.close()
                if made is not None:
                    try:
                        note_made(rid, *made)
                    except Exception as ex:
                        log("what a create made could not be written down:", method, host, type(ex).__name__, ex)
            if close:
                return

    @staticmethod
    def respond(wf, method, r, keep=0):
        """Relay the answer.  keep > 0: also -> (status, headers, its first `keep` bytes, or None if longer)."""
        cap, got = [], 0
        rh = [(k, v) for k, v in r.getheaders() if k.lower() not in HOP and k.lower() != "content-length"]
        nobody = method == "HEAD" or r.status in (204, 304) or 100 <= r.status < 200
        cl = r.getheader("content-length")
        chunked = "chunked" in (r.getheader("transfer-encoding") or "").lower()
        if cl is not None and (nobody or not chunked):
            rh.append(("Content-Length", cl))
        elif not nobody:
            rh.append(("Transfer-Encoding", "chunked"))
        head = "HTTP/1.1 %d %s\r\n" % (r.status, r.reason) + "".join("%s: %s\r\n" % kv for kv in rh) + "\r\n"
        wf.write(head.encode("latin-1"))
        if nobody:
            wf.flush()
            return (r.status, r.getheaders(), b"") if keep else None
        while True:
            d = r.read1(65536)
            if not d:
                break
            if keep and got <= keep:
                cap.append(d)
                got += len(d)
            wf.write(d if cl is not None and not chunked else b"%x\r\n%s\r\n" % (len(d), d))
            wf.flush()
        if not (cl is not None and not chunked):
            wf.write(b"0\r\n\r\n")
        wf.flush()
        return (r.status, r.getheaders(), b"".join(cap) if got <= keep else None) if keep else None

    def upgrade(self, c, wf, sock, scheme, host, port, method, path_qs, hdrs):
        """A websocket: the opening request gets its stand-ins swapped, then bytes go both ways untouched."""
        sw = Swap(load_keys(), host)
        try:
            up = socket.create_connection((host, port), timeout=30)
            if scheme == "https":
                try:
                    ctx = tls_context(c)
                    ctx.set_alpn_protocols(["http/1.1"])
                    up = ctx.wrap_socket(up, server_hostname=host)
                except ssl.SSLCertVerificationError:
                    up.close()
                    if not win_prime_chain(host, port):
                        raise
                    up = socket.create_connection((host, port), timeout=30)
                    ctx = tls_context(c)
                    ctx.set_alpn_protocols(["http/1.1"])
                    up = ctx.wrap_socket(up, server_hostname=host)
        except OSError as ex:
            log("the websocket to %s:%s could not be opened (%s: %s)" % (host, port, type(ex).__name__, ex))
            wf.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            wf.flush()
            return
        head = "%s %s HTTP/1.1\r\n" % (method, sw.text(path_qs)) + "".join(
            "%s: %s\r\n" % (k, sw.header(k, v)) for k, v in hdrs) + "\r\n"
        up.sendall(head.encode("latin-1"))
        wf.flush()
        relay_blind(sock, up)
        up.close()


# ----------------------------------------------------------------------------------------------- upkeep

def prune(c):
    """Let go of what is older than the keep time (the file service lets its diary lines go on its own)."""
    cut = time.time() - float(c["keep_hours"]) * 3600
    try:
        names = os.listdir(P("kept"))
    except OSError:
        return
    for n in names:
        f = P("kept", n)
        try:
            if os.path.getmtime(f) < cut:
                os.unlink(f)
        except OSError:
            pass


def serve():
    c = cfg()
    for d in ("kept", "recipes", "certs"):
        os.makedirs(P(d), mode=0o700, exist_ok=True)
    if not os.path.exists(P("ca.pem")):
        sys.exit("scriptkitty-cloud: not set up yet. Run: %ssk cloud setup" % ("" if WIN else "sudo "))
    if WIN:
        _win_log()

    def tend():
        while True:
            prune(cfg())
            time.sleep(3600)
    threading.Thread(target=tend, daemon=True).start()
    srv = Proxy(("127.0.0.1", int(c["port"])), Handler)
    log("listening on 127.0.0.1:%d" % int(c["port"]))
    srv.serve_forever()


# ----------------------------------------------------------------------------------------------- Windows seams
# Everything the Windows build does differently is in this block (and the `if WIN` lines that call it).

def _win_path():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)       # the embeddable Python's own path file may leave the script's folder out


def _win_mod():
    _win_path()
    import win
    return win


def cloudcert():
    _win_path()
    import cloudcert as m
    return m


def pure_certs():
    """No openssl command to ask (always on Windows and on a Mac, where the command is LibreSSL; on Linux only when it
    is not installed)."""
    return WIN or MAC or shutil.which("openssl") is None


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _emit_win(line):
    """The diary line, written straight into the file service's diary (see the module docstring for why there is no
    socket).  None when it could not be written: the call still goes on and the cloud diary has it with no number."""
    try:
        w = _win_mod()
        plat = w.Platform()
        return w.Diary(plat, plat.state_dir()).append(dict(line, op="adapter"))
    except Exception as ex:
        log("the ScriptKitty diary could not be written (%s: %s)" % (type(ex).__name__, ex))
        return None


def _win_private(path):
    """A folder only SYSTEM and the administrators may open.  One a person made first is refused, not used."""
    plat = _win_mod().Platform()
    try:
        plat.private_dir(plat.state_dir())
        plat.private_dir(path)
    except OSError as ex:
        sys.exit("Stopped: %s cannot be made private to administrators (%s)." % (path, ex))


def _win_public(path):
    """The folder the agent reads the CA certificate from: everybody may read it, only SYSTEM and administrators may
    change it (a person who made it first would otherwise steer where SYSTEM writes)."""
    plat = _win_mod().Platform()
    try:
        plat.private_dir(path)
    except OSError as ex:
        sys.exit("Stopped: %s cannot be made safe to write into (%s)." % (path, ex))
    if plat.is_windows:
        subprocess.run(["icacls", path, "/grant", "*S-1-5-32-545:(OI)(CI)RX"], capture_output=True)   # Users: read


def _win_task(what):
    """Register (and start) the scheduled task that runs the engine as SYSTEM at boot.  -> (ok, why)."""
    if what != "start":
        return False, "unknown"
    ps = ("$ErrorActionPreference='Stop'; $t='ScriptKittyCloud'; "
          "$a=New-ScheduledTaskAction -Execute $env:SK_EXE -Argument ('-u \"{0}\" serve' -f $env:SK_SCRIPT); "
          "$g=New-ScheduledTaskTrigger -AtStartup; "
          "$p=New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest; "
          "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
          "-ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1); "
          "Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue; "
          "Register-ScheduledTask -TaskName $t -Action $a -Trigger $g -Principal $p -Settings $s "
          "-Description 'ScriptKitty cloud engine: keeps a copy before an agent cloud call deletes or overwrites something' "
          "-Force | Out-Null; Start-ScheduledTask -TaskName $t")
    env_ = dict(os.environ, SK_EXE=sys.executable, SK_SCRIPT=os.path.abspath(__file__))
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, timeout=120, env=env_)
    except (OSError, subprocess.SubprocessError) as ex:
        return False, "powershell did not run: %s" % ex
    if r.returncode != 0:
        return False, (r.stderr.strip() or r.stdout.strip() or "exit %d" % r.returncode)[-300:]
    return True, ""


def _win_log():
    f = P("cloud.log")                 # a task has no console: what log() says goes here
    try:
        if os.path.getsize(f) > 5 << 20:
            os.replace(f, f + ".old")
    except OSError:
        pass
    sys.stderr = open(f, "a", buffering=1, encoding="utf-8", errors="replace")


# ----------------------------------------------------------------------------------------------- Mac seams
# Everything the Mac build does differently is in this block (and the `if MAC` lines that call it).

MAC_LABEL = "com.scriptkitty.cloud"
MAC_PLIST = os.environ.get("SK_MAC_PLIST", "/Library/LaunchDaemons/com.scriptkitty.cloud.plist")
LSOF = os.environ.get("SK_LSOF") or shutil.which("lsof") or "/usr/sbin/lsof"


def _mac_mod():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import mac
    return mac


def _emit_mac(line):
    """The diary line, appended to the file service's diary by this process (root), under the lock the service takes
    (see the module docstring for why there is no socket).  None when it could not be written: the call still goes on
    and the cloud diary has it with no number."""
    try:
        m = _mac_mod()
        state = os.environ.get("SK_STATE") or m.STATE_DIR
        return m.Diary(os.path.join(state, "diary.jsonl")).append(time.time(), **dict(line, op="adapter"))["n"]
    except Exception as ex:
        log("the ScriptKitty diary could not be written (%s: %s)" % (type(ex).__name__, ex))
        return None


def peer_uid_mac(cport, sport):
    """The uid of the process that holds the CLIENT end of the localhost connection cport -> sport (ours), asked of
    lsof: `lsof -nP -iTCP:<cport> -Fpun` lists each process (p), its user (u) and its sockets (n, as
    127.0.0.1:<cport>->127.0.0.1:<sport>, the client's own end).  The one process whose socket reads exactly that: its
    uid.  None when there is none or more than one, when lsof is missing, slow (5 s) or says anything else."""
    want = "127.0.0.1:%d->127.0.0.1:%d" % (int(cport), int(sport))
    try:
        r = subprocess.run([LSOF, "-nP", "-iTCP:%d" % int(cport), "-Fpun"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    hits, pid, uid = set(), None, None
    for ln in r.stdout.splitlines():
        if ln[:1] == "p":
            pid, uid = ln[1:], None
        elif ln[:1] == "u":
            try:
                uid = int(ln[1:])
            except ValueError:
                uid = None
        elif ln[:1] == "n" and ln[1:] == want and pid is not None and uid is not None:
            hits.add((pid, uid))
    if len({u for _, u in hits}) != 1 or len({p for p, _ in hits}) != 1:
        return None
    return next(iter(hits))[1]


def _mac_public(path):
    """The folder the agent reads the CA certificate from: root's, readable by everyone, so a person cannot steer where
    root writes."""
    os.makedirs(path, mode=0o755, exist_ok=True)
    os.chmod(path, 0o755)
    if os.geteuid() == 0 and not os.environ.get("SK_CLOUD_PUBLIC"):
        os.chown(path, 0, 0)


def _mac_service(what):
    """Load (and start) the LaunchDaemon that runs the engine as root at boot.  -> (ok, why)."""
    if what != "start":
        return False, "unknown"
    if not os.path.exists(MAC_PLIST):
        return False, "the service file %s is not there; install ScriptKitty again with the current installer" % MAC_PLIST
    subprocess.run(["launchctl", "bootout", "system/" + MAC_LABEL], capture_output=True, timeout=60)
    try:
        r = subprocess.run(["launchctl", "bootstrap", "system", MAC_PLIST], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as ex:
        return False, "launchctl did not run: %s" % ex
    if r.returncode != 0:
        return False, (r.stderr.strip() or r.stdout.strip() or "exit %d" % r.returncode)[-300:]
    return True, ""


# ----------------------------------------------------------------------------------------------- sk cloud

def need_root():
    if WIN:
        if not is_admin() and not os.environ.get("SK_CLOUD_HOME"):
            sys.exit("This needs an administrator PowerShell (right-click PowerShell, Run as administrator): "
                     "sk cloud " + " ".join(sys.argv[2:]))
        return
    if os.geteuid() != 0 and not os.environ.get("SK_CLOUD_HOME"):
        sys.exit("This needs sudo: sudo sk cloud " + " ".join(sys.argv[2:]))


def setup(argv):
    need_root()
    if WIN:
        _win_private(HOME)
    if MAC:        # the state folder is the file service's (root only); if the engine is first, it is made private too
        os.makedirs(os.path.dirname(HOME), mode=0o700, exist_ok=True)
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    os.chmod(HOME, 0o700)
    for d in ("kept", "recipes", "certs"):
        os.makedirs(P(d), mode=0o700, exist_ok=True)
    if not os.path.exists(P("ca.pem")) and pure_certs():
        cloudcert().make_ca(P("ca.key"), P("ca.pem"))
    elif not os.path.exists(P("ca.pem")):
        conf = P("ca.cnf")
        with open(conf, "w") as f:
            f.write("[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\n"
                    "CN=ScriptKitty local CA (this computer only)\n[v3]\nbasicConstraints=critical,CA:TRUE\n"
                    "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n")
        old = os.umask(0o077)
        try:
            openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", P("ca.key"))
            openssl("req", "-x509", "-new", "-key", P("ca.key"), "-config", conf, "-days", "3650", "-sha256",
                    "-out", P("ca.pem"))
        finally:
            os.umask(old)
    c = load_json(P("config.json"), {})
    if not c.get("token"):
        c["token"] = secrets.token_urlsafe(24)
        save_json(P("config.json"), c, 0o600)
    # Every user the agent may run as must read the CA copy, whatever umask root has (027/077 on hardened hosts).
    if WIN:
        _win_public(PUBLIC)
    if MAC:
        _mac_public(PUBLIC)
    os.makedirs(PUBLIC, mode=0o755, exist_ok=True)
    os.chmod(PUBLIC, 0o755)
    with open(P("ca.pem")) as f:
        ca = f.read()
    with open(os.path.join(PUBLIC, "cloud-ca.pem"), "w") as f:
        f.write(ca)
    os.chmod(os.path.join(PUBLIC, "cloud-ca.pem"), 0o644)
    if "--trust-system" in argv and WIN:
        print("Not done: on Windows the certificate is never added to the computer's store. The agent is given the file "
              "(sk cloud env prints how).")
    elif "--trust-system" in argv and MAC:
        print("Not done: on a Mac the certificate is never added to the keychain. The agent is given the file "
              "(sudo sk cloud env prints how).")
    elif "--trust-system" in argv and os.path.isdir("/usr/local/share/ca-certificates"):
        with open("/usr/local/share/ca-certificates/scriptkitty-cloud.crt", "w") as f:
            f.write(ca)
        subprocess.run(["update-ca-certificates"], capture_output=True)
        print("This computer now trusts the ScriptKitty certificate for every program.")
    if WIN and not os.environ.get("SK_CLOUD_HOME"):
        ok, why = _win_task("start")
        print("The cloud engine is %s." % ("running" if ok else "NOT running (%s)" % why))
    elif MAC and not os.environ.get("SK_CLOUD_HOME"):
        ok, why = _mac_service("start")
        print("The cloud engine is %s." % ("running" if ok else "NOT running (%s)" % why))
    elif os.path.exists("/etc/systemd/system/scriptkitty-cloud.service") and not os.environ.get("SK_CLOUD_HOME"):
        r = subprocess.run(["systemctl", "enable", "--now", "scriptkitty-cloud.service"], capture_output=True, text=True)
        print("The cloud engine is %s." % ("running" if r.returncode == 0 else
              "NOT running (journalctl -u scriptkitty-cloud -n 30 says why)"))
    sudo = "" if WIN else "sudo "
    print("Set up. The proxy's password is kept in %s, readable only by %s; it is not printed here." % (
        P("config.json"), "administrators" if WIN else "root"))
    if "--show" in argv:
        print("Give the agent these lines (%ssk cloud env prints them again):\n" % sudo)
        env([])
    else:
        print("The lines that point an agent at the cloud engine, with that password, are printed by: %ssk cloud env "
              "(or %ssk cloud setup --show)" % (sudo, sudo))


def env(argv):
    need_root()
    c = cfg()
    proxy = "http://sk:%s@127.0.0.1:%d" % (c.get("token") or "", int(c["port"])) if c.get("token") else \
        "http://127.0.0.1:%d" % int(c["port"])
    ca = os.path.join(PUBLIC, "cloud-ca.pem")
    pairs = [("HTTPS_PROXY", proxy), ("HTTP_PROXY", proxy), ("https_proxy", proxy), ("http_proxy", proxy),
             ("NO_PROXY", "localhost,127.0.0.1,::1"), ("no_proxy", "localhost,127.0.0.1,::1")]
    pairs += [(v, ca) for v in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "AWS_CA_BUNDLE", "CURL_CA_BUNDLE")]
    for name, k in sorted(load_keys().items()):
        if k.get("aws_standin_id"):
            pairs += [("AWS_ACCESS_KEY_ID", k["aws_standin_id"]), ("AWS_SECRET_ACCESS_KEY", k["standin"])]
        elif re.fullmatch(r"[A-Z_][A-Z0-9_]*", name):
            pairs.append((name, k["standin"]))
    shell = next((a.split("=", 1)[1] for a in argv if a.startswith("--shell=")), "powershell" if WIN else "bash")
    if shell == "powershell":
        lines = ["$env:%s = '%s'" % (n, v.replace("'", "''")) for n, v in pairs]
    elif shell == "cmd":
        lines = ["set \"%s=%s\"" % (n, v) for n, v in pairs]
    else:
        lines = ["export %s=%s" % (n, v) for n, v in pairs]
    print("\n".join(lines))
    if WIN:
        print("\n# SSL_CERT_FILE above holds only ScriptKitty's certificate, so a program that also needs other sites "
              "needs a file that holds theirs too. ScriptKitty never adds its certificate to the computer's store.")
    else:
        print("\n# SSL_CERT_FILE above holds only ScriptKitty's certificate: for a program that then cannot reach other "
              "sites, run sudo sk cloud setup --trust-system instead of setting it.")


def add_key(argv):
    need_root()
    import argparse
    a = argparse.ArgumentParser(prog="sk cloud add-key")
    a.add_argument("name")
    a.add_argument("--host", action="append", required=True, help="a host the key may go to (*.example.com for all under it)")
    a.add_argument("--aws-id", help="the AWS access key id that goes with this secret")
    o = a.parse_args(argv)
    if sys.stdin.isatty():
        import getpass
        secret = getpass.getpass("The real key (it is not shown): ")
    else:
        secret = sys.stdin.readline().strip()
    if not secret:
        sys.exit("No key was given.")
    keys = load_keys()
    k = {"secret": secret, "hosts": o.host, "standin": "skt-%s-%s" % (re.sub(r"[^a-z0-9]", "", o.name.lower())[:16],
                                                                       secrets.token_hex(12))}
    if o.aws_id:
        k["aws_id"] = o.aws_id
        k["aws_standin_id"] = "AKIASK" + "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567") for _ in range(14))
    keys[o.name] = k
    save_json(P("keys.json"), keys, 0o600)
    print("Kept %s for %s. The agent gets this stand-in instead: %s%s" % (
        o.name, ", ".join(o.host), k["standin"], (" (and access key id %s)" % k["aws_standin_id"]) if o.aws_id else ""))


def list_calls(argv):
    rows = []
    try:
        with open(P("diary.jsonl")) as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except (OSError, ValueError):
        pass
    for r in rows[-40:]:
        t = time.strftime("%H:%M:%S", time.localtime(r.get("t") or 0))
        mark = ("kept" if r.get("kept") else ("NOT KEPT: " + (r.get("unprotected") or "")) if r.get("destructive")
                else "noted")
        print("%s  %-11s %s  [%s]%s" % (t, r.get("ref"), r.get("what"), mark,
                                         "" if r.get("n") else "  (not in the file diary: the service was down)"))
    if not rows:
        print("No cloud calls written down yet.")


def status(argv):
    c = cfg()
    try:
        socket.create_connection(("127.0.0.1", int(c["port"])), timeout=2).close()
        up = "running on 127.0.0.1:%d" % int(c["port"])
    except OSError:
        up = ("NOT RUNNING: programs set to use it cannot reach the web (%s)"
              % ("sk cloud setup starts it again" if WIN else "sudo sk cloud setup starts it again" if MAC
                 else "sudo systemctl start scriptkitty-cloud"))
    print("Cloud engine: " + up)
    if (is_admin() if WIN else os.geteuid() == 0) or os.environ.get("SK_CLOUD_HOME"):
        keys = load_keys()
        print("Keys held: %d%s" % (len(keys), "".join("\n  %s -> %s" % (n, ", ".join(k.get("hosts") or []))
                                                      for n, k in sorted(keys.items()))))
        try:
            print("Recipes kept: %d (made by a model or by you)" % len(os.listdir(P("recipes"))))
        except OSError:
            pass
        print("Model for new kinds of calls: %s" % (" ".join(c["model_cmd"]) if c.get("model_cmd") else
                                                     "none (the generic recipe is used)"))


DEST_KEYS = ("to", "dest", "destination", "target", "into", "move_to", "copy_to", "rename_to", "new_path",
             "newPath", "new_name", "newName", "path")


def other_addresses(call):
    """Addresses on the same host that a call's body points at, besides its own path (a move or copy {to: x}).
    A call like that can overwrite what was there, and nothing was read before it, so a go-back says so."""
    try:
        body = call.get("body") or base64.b64decode(call.get("body_b64") or "")
        obj = json.loads(body) if body[:1] == b"{" else None
    except (ValueError, TypeError):
        obj = None
    if not isinstance(obj, dict):
        return []
    segs = [x for x in call["path"].split("/") if x]
    # the thing the call acts on: drop a last verb segment (/items/c9src/move -> /items/c9src)
    if len(segs) > 1 and not any(ch.isdigit() for ch in segs[-1]) and len(segs[-1]) < 24:
        segs = segs[:-1]
    out = []
    for key in DEST_KEYS:
        v = obj.get(key)
        if not isinstance(v, str) or not v or len(v) > 300 or any(ch.isspace() for ch in v):
            continue
        if v.startswith("/"):
            a = v
        elif "://" in v:
            u = urllib.parse.urlsplit(v)
            if (u.hostname or "").lower() != call["host"].lower():
                continue
            a = u.path or "/"
        else:
            a = "/" + "/".join(segs[:-1] + [urllib.parse.quote(v, safe="")]) if segs else "/" + v
        if a.rstrip("/") != "/" + "/".join(segs) and a not in out:
            out.append(a)
    return out[:3]


def left_why(k, why):
    """Why a cloud call is left as it is, plus the other address its body named, if any."""
    try:
        others = other_addresses(k["call"])
    except Exception:
        others = []
    if not others:
        return why
    return "%s; its body also named %s, and if something was there the call may have overwritten it: " \
           "what it held then was not read, so it is not kept" % (why, " and ".join(others))


def changed_since(k, c=None):
    """Before a by-hand undo: has the thing been changed again since the agent's call?  The undo writes the kept
    copy over whatever is there now, so a newer save would be lost.  -> (words for what changed, or None; a note
    when it could not be checked, or None)."""
    c = c or cfg()
    call, rec, kept = dict(k["call"]), k.get("recipe") or {}, k.get("kept") or {}
    if rec.get("source") in ("sql", "graphql"):
        return None, "it was not checked for later changes (its read is in SQL or the service's schema)"
    step = rec.get("check") or next((s for s in rec.get("backup") or [] if s.get("method", "").upper() == "GET"), None)
    if not step:
        return None, "it could not be checked for later changes (no recipe says how to read it)"
    call["body"] = base64.b64decode(call.get("body_b64") or "")
    body = None
    if kept.get("present"):
        try:
            with open(P("kept", k["id"] + ".body"), "rb") as f:
                body = f.read()
        except OSError:
            body = None
    try:
        st, _, now = own_request(c, call, step, context_of(call, body, kept.get("headers")), Swap(load_keys(), call["host"]))
    except Exception as ex:
        return None, "it could not be read to check for later changes (%s)" % type(ex).__name__
    m = call["method"].upper()
    if not 200 <= st < 300:
        if st in (404, 410) and m in ("PUT", "PATCH") and kept.get("present"):
            return "it is not there now (read answered %d); something removed it after the agent's call" % st, None
        if st in (404, 410):
            return None, None
        return None, "it could not be read to check for later changes (answered %d)" % st
    if now is None:
        return None, "it was too big to read to check for later changes"
    if body is not None and (now == body or not read_back_diff(body, now)[0]):
        return None, None          # it is already the kept copy: putting it back changes nothing
    if m == "DELETE":
        return "something is at that address again and it is not the kept copy (made or saved after the delete)", None
    if m in ("PUT", "PATCH"):
        ab = call["body"]
        try:
            aj = json.loads(ab) if ab[:1] in (b"{", b"[") else None
        except ValueError:
            aj = None
        if m == "PATCH" and not isinstance(aj, dict):
            return None, "it could not be checked for later changes (the change was not a plain JSON object)"
        want = ab
        if m == "PATCH" and body is not None:
            # what the thing should read after the agent's PATCH: the kept copy with the agent's fields on top, so a
            # later change to a field the agent did not touch is seen too (the put-back writes the whole copy)
            try:
                kj = json.loads(body)
                if isinstance(kj, dict):
                    want = json.dumps(dict(kj, **aj)).encode()
            except ValueError:
                pass
        diffs = read_back_diff(want, now)[0] if (aj is not None or m == "PUT") else []
        if diffs:
            return "it changed after the agent's call (%s)" % ", ".join(
                "its bytes differ" if d == "its bytes are not the copy's" else d for d in diffs[:3]), None
        return None, None
    return None, None


def undo_cli(argv):
    need_root()
    anyway = "--anyway" in argv
    argv = [a for a in argv if a != "--anyway"]
    if not argv:
        sys.exit("Which one? sudo sk cloud undo <id from sk cloud list>")
    path = P("kept", argv[0] + ".json")
    k = load_json(path, None)
    if k is None:
        sys.exit("Nothing is kept under %s." % argv[0])
    what = "%s %s://%s%s" % (k["call"]["method"], k["call"]["scheme"], k["call"]["host"], k["call"]["path"])
    if k.get("undone") and not anyway:
        when = time.strftime("%H:%M on %d %b", time.localtime(float(k["undone"])))
        print("%s was already undone at %s. Doing it again would write the old version over anything saved since.\n"
              "To do it anyway: sk cloud undo %s --anyway" % (what, when, argv[0]))
        return 1
    if k["class"] == "create":
        ok, say, why = remove_made(k)
        print(say or ("Left as it is: " + left_why(k, why)))
        if ok:
            mark_undone(path)
        return 0 if ok else 1
    if k["class"] != "destructive":
        print("That call could not be undone; it was noted only.")
        return 1
    note = None
    if not anyway:
        changed, note = changed_since(k)
        if changed:
            print("Not put back: %s: %s. Putting it back would write the old version over that.\n"
                  "To put it back anyway: sk cloud undo %s --anyway" % (what, changed, argv[0]))
            return 1
    ok, say = restore(k)
    if ok:
        mark_undone(path)
    nh = held_words(k.get("kept"))
    if ok and nh:
        print("Came back only in part: " + say)
        print("Not back: " + nh)
        return 1
    print(say + ("; " + note if note and ok else ""))
    return 0 if ok else 1


def mark_undone(path):
    """Note on the kept line that it was undone by hand (read again from disk: restore() changed the copy in memory)."""
    k = load_json(path, None)
    if k is not None:
        k["undone"] = time.time()
        save_json(path, k, 0o600)


def cli(argv):
    if WIN:
        _win_path()
    cmds = {"setup": setup, "env": env, "add-key": add_key, "list": list_calls, "status": status, "undo": undo_cli}
    if not argv or argv[0] not in cmds:
        print("sk cloud setup [--trust-system] [--show]   make the local certificate and the proxy's pass (--show also prints the agent's lines)\n"
              "sk cloud add-key NAME --host H    hold a real key; the agent gets a stand-in (the key is read from input)\n"
              "sk cloud env                      the lines that point an agent at the cloud engine\n"
              "sk cloud status                   is it running, which keys it holds\n"
              "sk cloud list                     the cloud calls written down lately\n"
              "sk cloud undo ID [--anyway]       put back one call by hand (sk back does it for you); it stops if the thing\n"
              "                                  changed after the call, or was undone already, unless --anyway")
        return 0 if not argv else 2
    return cmds[argv[0]](argv[1:]) or 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve()
    elif len(sys.argv) > 1 and sys.argv[1] == "cli":
        sys.exit(cli(sys.argv[2:]))
    else:
        sys.exit("usage: cloud.py serve | cloud.py cli ...")
