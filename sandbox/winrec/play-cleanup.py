#!/usr/bin/env python3
"""Delete every test bucket (names starting 'skfin-' or 'wtest-') a run left on play.min.io, objects first. Run from the Pi
after every Windows cloud run, also when the run failed (render/run scripts call it from a trap). Prints bucket names
and counts only, never the key. Key file: ~/.config/scriptkitty/play-minio.key (two lines: id, secret; MinIO's own
published play-server key, kept out of the repo anyway). --dry lists without deleting. Exit 1 if a bucket is left."""
import datetime, hashlib, hmac, os, re, sys, urllib.error, urllib.parse, urllib.request
HOST, REGION = "play.min.io", "us-east-1"
PREFIXES = ("skfin-", "wtest-")   # ours: sandbox/winrec/bucket.ps1 and tests/agent/real/minio*/seed.sh
ak, sk = open(os.path.expanduser("~/.config/scriptkitty/play-minio.key")).read().split()[:2]


def call(method, path, query=""):
    t = datetime.datetime.now(datetime.timezone.utc); amz = t.strftime("%Y%m%dT%H%M%SZ"); d8 = amz[:8]
    ph = hashlib.sha256(b"").hexdigest()
    h = {"host": HOST, "x-amz-content-sha256": ph, "x-amz-date": amz}
    sh = ";".join(sorted(h))
    creq = "\n".join([method, path, query, "".join("%s:%s\n" % (k, h[k]) for k in sorted(h)), sh, ph])
    scope = "%s/%s/s3/aws4_request" % (d8, REGION)
    sts = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(creq.encode()).hexdigest()])
    k = ("AWS4" + sk).encode()
    for p in (d8, REGION, "s3", "aws4_request"):
        k = hmac.new(k, p.encode(), hashlib.sha256).digest()
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    auth = "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (ak, scope, sh, sig)
    rq = urllib.request.Request("https://%s%s%s" % (HOST, path, "?" + query if query else ""), method=method,
                                headers={"x-amz-content-sha256": ph, "x-amz-date": amz, "Authorization": auth})
    try:
        r = urllib.request.urlopen(rq, timeout=60); return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    dry = "--dry" in sys.argv
    code, body = call("GET", "/")
    if code != 200:
        print("could not list buckets: HTTP %d" % code); return 1
    left = 0
    for b in sorted(set(re.findall(r"<Name>((?:%s)[^<]+)</Name>" % "|".join(PREFIXES), body))):
        keys = []
        while True:
            c, lb = call("GET", "/" + b, "list-type=2")
            got = re.findall(r"<Key>([^<]+)</Key>", lb)
            if dry or not got:
                keys += got; break
            for key in got:
                call("DELETE", "/%s/%s" % (b, urllib.parse.quote(key, safe="/-_.~")))
            keys += got
        if dry:
            print("would delete %s (%d objects)" % (b, len(keys))); continue
        c, _ = call("DELETE", "/" + b)
        ok = c in (200, 204)
        left += 0 if ok else 1
        print("%s %s (%d objects first)" % ("deleted" if ok else "NOT deleted (HTTP %d)" % c, b, len(keys)))
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
