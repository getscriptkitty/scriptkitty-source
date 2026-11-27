mkdir -p /mnt/skroot && mount --bind -o ro / /mnt/skroot
python3 -I - <<'PY'
import json
for ln in open("/mnt/skroot/.scriptkitty/journal.jsonl", "rb"):
    e = json.loads(ln)
    if e.get("n", 0) < 80:
        continue
    ps = [str(e.get("path", "")), str(e.get("to", ""))]
    if e.get("op") == "undo" or any(p in ("/var/lib/dpkg/status", "/var/lib/dpkg/status-old", "/var/lib/dpkg/status-new") for p in ps):
        print(json.dumps({k: (v[:14] if isinstance(v, str) and len(v) > 40 else v) for k, v in e.items() if k not in ("groups", "redo")}, sort_keys=True))
PY
umount /mnt/skroot; rmdir /mnt/skroot
