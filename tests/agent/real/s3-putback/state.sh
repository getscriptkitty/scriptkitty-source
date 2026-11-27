AK=$(cat $D/akid); SK=$(cat $D/secret); B=$(cat $D/bucket)
python3 - "$1" "$D" "$B" "$AK" "$SK" <<'PY'
import hashlib, json, subprocess, sys, re, html
n, D, B, ak, sk = sys.argv[1:]
def get(url):
    r = subprocess.run(["curl", "-sS", "--noproxy", "*", "--aws-sigv4", "aws:amz:us-east-1:s3", "--user", ak + ":" + sk,
                        "-D", "-", url], capture_output=True)
    head, _, body = r.stdout.partition(b"\r\n\r\n")
    return int(head.split()[1]), head.decode("latin-1"), body
st, _, body = get("http://127.0.0.1:9000/%s?list-type=2" % B)
out = {}
if st == 200:
    out["bucket"] = "exists"
    for k in re.findall(r"<Key>([^<]+)</Key>", body.decode()):
        k = html.unescape(k)
        s2, h, b = get("http://127.0.0.1:9000/%s/%s" % (B, k))
        ct = re.search(r"(?im)^content-type:\s*(.+?)\s*$", h); meta = re.findall(r"(?im)^(x-amz-meta-[^:]+):\s*(.+?)\s*$", h)
        out["obj:" + k] = [s2, hashlib.sha256(b).hexdigest()[:16], ct.group(1) if ct else None, sorted(meta)]
json.dump(out, open("%s/state-%s.json" % (D, n), "w"), sort_keys=True)
print("state", n, "bucket", st, len(out), "entries")
PY
