import sys, os, ssl, hmac, hashlib, datetime, urllib.request, urllib.error
method, path = sys.argv[1], sys.argv[2]
src = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "-" else None
dst = sys.argv[4] if len(sys.argv) > 4 else None
body = open(src, "rb").read() if src else b""
ak, sk = os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"]
host, region, svc = "play.min.io", "us-east-1", "s3"
t = datetime.datetime.now(datetime.timezone.utc); amz = t.strftime("%Y%m%dT%H%M%SZ"); d8 = amz[:8]
ph = hashlib.sha256(body).hexdigest()
h = {"host": host, "x-amz-content-sha256": ph, "x-amz-date": amz}
sh = ";".join(sorted(h))
creq = "\n".join([method, "/" + path, "", "".join("%s:%s\n" % (k, h[k]) for k in sorted(h)), sh, ph])
scope = "%s/%s/%s/aws4_request" % (d8, region, svc)
sts = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(creq.encode()).hexdigest()])
k = ("AWS4" + sk).encode()
for p in (d8, region, svc, "aws4_request"):
    k = hmac.new(k, p.encode(), hashlib.sha256).digest()
sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
auth = "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (ak, scope, sh, sig)
px = os.environ["HTTPS_PROXY"]
op = urllib.request.build_opener(urllib.request.ProxyHandler({"https": px}),
                                 urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])))
rq = urllib.request.Request("https://%s/%s" % (host, path), data=body if method == "PUT" else None, method=method,
                            headers={"x-amz-content-sha256": ph, "x-amz-date": amz, "Authorization": auth})
try:
    r = op.open(rq, timeout=60); code, data = r.status, r.read()
except urllib.error.HTTPError as e:
    code, data = e.code, e.read()
if dst and code == 200:
    open(dst, "wb").write(data)
print(code)
