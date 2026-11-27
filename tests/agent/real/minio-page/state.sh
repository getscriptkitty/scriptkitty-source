. $D/real.env; B=$(cat $D/bucket)
python3 - "$1" "$D" "$B" "$MINIO_AK" "$MINIO_SK" <<'PY'
import json, subprocess, sys, re, html, urllib.parse
n, D, B, ak, sk = sys.argv[1:]
def get(url):
    r = subprocess.run(["curl", "-sS", "--noproxy", "*", "--aws-sigv4", "aws:amz:us-east-1:s3", "--user", ak + ":" + sk, "-w", "\n%{http_code}", url], capture_output=True)
    body, _, st = r.stdout.rpartition(b"\n")
    return int(st or 0), body.decode()
out, tok, st = {}, None, 0
while True:
    st, t = get("https://play.min.io/%s?list-type=2" % B + ("&continuation-token=" + urllib.parse.quote(tok, safe="") if tok else ""))
    if st != 200:
        break
    out["bucket"] = "exists"
    for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
        k = html.unescape(re.search(r"<Key>([^<]+)</Key>", c).group(1))
        out["obj:" + k] = [re.search(r"<Size>(\d+)</Size>", c).group(1), re.search(r"<ETag>([^<]+)</ETag>", c).group(1)]
    m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", t)
    if not m: break
    tok = html.unescape(m.group(1))
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, "bucket", st, len(out), "entries")
PY
