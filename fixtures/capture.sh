#!/bin/bash
# Runs INSIDE sandbox VM 114 as root (via sbx run). Prints each capture between marker lines.
export NO_COLOR=1
D=/tmp/skfx
rm -rf $D; mkdir -p $D; chmod 1777 $D
id bench >/dev/null 2>&1 || useradd -m bench
rm -rf /home/bench/fx-project /etc/sk-fx.conf

cat > $D/skcap.py <<'PY'
import sys, json
sys.path.insert(0, '/usr/local/lib/scriptkitty')
import cli
base = sys.argv[1]
cap = []
orig = cli.call
def call(req, timeout=600.0):
    r, raw = orig(req, timeout)
    cap.append({"request": req, "answer": r})
    return r, raw
cli.call = call
sys.argv = ['sk'] + sys.argv[2:]
try:
    cli.main()
finally:
    if cap:
        json.dump(cap[-1], open(base + '.json', 'w'), indent=2, sort_keys=True)
PY
cat > $D/rawcall.py <<'PY'
import sys, json, socket
base, req = sys.argv[1], json.loads(sys.argv[2])
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect('/run/scriptkitty.sock')
s.sendall((json.dumps(req) + "\n").encode())
buf = b""
while b"\n" not in buf:
    c = s.recv(65536)
    if not c: break
    buf += c
ans = json.loads(buf.split(b"\n", 1)[0].decode())
json.dump({"request": req, "answer": ans}, open(base + '.json', 'w'), indent=2, sort_keys=True)
PY

as(){ local u=$1; shift; if [ "$u" = root ]; then "$@"; else runuser -u "$u" -- "$@"; fi; }
emit(){ # caller name ext
  local f=$D/$1-$2.$3
  [ -f "$f" ] || return 0
  echo "=====FILE $1/$2.$3"
  sed 's/\x1b\[[0-9;]*m//g' "$f"
  [ "$3" = json ] && echo
  echo "=====END"
}
# cap caller name text(0/1) exit(0/1) sk-args...
cap(){
  local c=$1 n=$2 t=$3 x=$4; shift 4
  local b=$D/$c-$n
  rm -f $b.*
  as $c python3 $D/skcap.py $b "$@" > $b.txt 2>&1
  echo $? > $b.exit
  emit $c $n json
  [ "$t" = 1 ] && emit $c $n txt
  [ "$x" = 1 ] && emit $c $n exit
}
# raw caller name exit(0/1) 'json'
raw(){
  local c=$1 n=$2 x=$3 j=$4
  local b=$D/$c-$n
  rm -f $b.*
  as $c python3 $D/rawcall.py $b "$j" > $b.txt 2>&1
  echo $? > $b.exit
  emit $c $n json
  [ "$x" = 1 ] && emit $c $n exit
}
settle(){ sk wait --timeout 60 >/dev/null 2>&1; }

settle
# ---- moment 1
for c in root bench; do
  cap $c 01-status 1 0 status
  cap $c 02-list 1 0 list
  cap $c 03-space 0 0 space
  cap $c 04-held 0 0 held
done
# ---- set-up
as bench bash -c 'mkdir -p /home/bench/fx-project/src && cd /home/bench/fx-project && printf "line one\nline two\nline three\n" > notes.txt && printf "print(\"hello\")\nx = 1\nprint(x)\n" > src/app.py && head -c 307200 /dev/urandom > data.bin'
echo "fx_setting=1" > /etc/sk-fx.conf
sleep 5
settle
cap bench 05-mark 0 0 mark
MARK=$(python3 -c "import json;print(json.load(open('$D/bench-05-mark.json'))['answer']['mark'])")
echo "=====NOTE mark=$MARK"
# ---- the wreck
as bench rm /home/bench/fx-project/notes.txt; sleep 5
as bench bash -c 'echo "something else entirely" > /home/bench/fx-project/src/app.py'; sleep 5
as bench bash -c 'echo "brand new" > /home/bench/fx-project/new-after.txt'; sleep 5
echo "second line" >> /etc/sk-fx.conf
sleep 2
settle
# ---- moment 2
for c in bench root; do
  cap $c 06-status 1 0 status
  cap $c 07-list 1 0 list
  cap $c 08-list-all 0 0 list --all
  i=9
  for id in $(python3 -c "import json;[print(g['id']) for g in json.load(open('$D/$c-07-list.json'))['answer'].get('groups',[])[:3]]"); do
    cap $c $(printf %02d $i)-show-$id 0 0 show $id
    i=$((i+1))
  done
  cap $c 12-space 0 0 space
  cap $c 13-held 0 0 held
done
# ---- go-backs
cap bench 14-back 1 1 back m$MARK
settle
cap root 14-back 1 1 back m$MARK
settle
# ---- moment 3
for c in bench root; do
  cap $c 15-status 1 0 status
  cap $c 16-list 1 0 list
done
# ---- refusals
raw bench 17-refuse-dump 0 '{"cmd":"dump","limit":3}'
raw bench 18-unknown-request 0 '{"cmd":"frobnicate"}'
cap bench 19-show-missing 1 1 show 99999999
raw root 18-unknown-request 0 '{"cmd":"frobnicate"}'
cap root 19-show-missing 1 1 show 99999999
echo "=====NOTE files-left-in-vm-check"
ls /home/bench/fx-project /etc/sk-fx.conf 2>&1
# ---- clean up
rm -rf /home/bench/fx-project /etc/sk-fx.conf
echo "=====NOTE done"
