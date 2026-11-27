#!/usr/bin/env bash
# seed.sh: runs as root INSIDE the test VM. Makes user "dev" and a real-looking project /home/dev/shop
# (git history, untracked notes, a sqlite db, a 20 MB dump, uploads, logs, a build cache).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if ! command -v git >/dev/null || ! command -v sqlite3 >/dev/null; then
  apt-get update -qq && apt-get install -y -qq git sqlite3 >/dev/null
fi
id dev >/dev/null 2>&1 || useradd -m -s /bin/bash dev
if mountpoint -q /home/dev/shop; then sk unwatch /home/dev/shop || true; umount /home/dev/shop; fi   # a full-disk run left its small disk there
rm -rf /home/dev/shop
install -d -o dev -g dev /home/dev/shop
sudo -u dev bash -s <<'EOS'
set -e
cd /home/dev/shop
git init -q -b main; git config user.email dev@example.invalid; git config user.name dev
mkdir -p app tests data uploads logs build/cache .cache
for i in $(seq 1 12); do
  printf 'def handler_%d(req):\n    total = 0\n    for item in req.items:\n        total += item.price * %d\n    return total\n' $i $i > app/mod$i.py
done
printf '[db]\npath = data/shop.db\n[server]\nport = 8080\nsecret = not-a-real-secret\n' > config.ini
printf 'DEBUG=1\nAPI_URL=http://localhost:9000\n' > .env
printf 'import app\n' > tests/test_basic.py
git add -A; git commit -qm first
for i in $(seq 1 12); do printf '# reviewed %d\n' $i >> app/mod$i.py; done
git commit -qam second
printf 'TODO: ship it\nideas that are only here\n' > NOTES.md
python3 - <<'PY'
import sqlite3, random
c = sqlite3.connect("data/shop.db")
c.execute("create table orders(id integer primary key, customer text, cents integer)")
c.executemany("insert into orders(customer,cents) values(?,?)",
              [("c%d" % i, random.randint(100, 99999)) for i in range(5000)])
c.commit()
PY
head -c 20000000 /dev/urandom > data/catalog-dump.bin
for i in $(seq 1 150); do head -c $((RANDOM % 9000 + 200)) /dev/urandom > uploads/img$i.jpg; done
for i in $(seq 1 30); do seq 1 $((RANDOM % 20000 + 10)) > logs/app.$i.log; done
for i in $(seq 1 40); do head -c 3000 /dev/urandom > build/cache/obj$i.o; done
echo cached > .cache/x
EOS
sync
echo "seeded: $(find /home/dev/shop -type f | wc -l) files, $(du -sh /home/dev/shop | cut -f1)"
