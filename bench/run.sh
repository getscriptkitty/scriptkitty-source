#!/usr/bin/env bash
# run.sh CASE  -- ScriptKitty bench. Runs ONLY inside the sk- sandbox VM, as root.
# env: MODE=settled|nowait  UNDO=back|group  JAILROOT  CONTROL=1  RESULTS  OUTROOT
# Prints one line "RESULT {json}" and appends the json to $RESULTS (default bench/results.jsonl).
set -u
B=$(cd "$(dirname "$0")" && pwd)
CASE=${1:?usage: run.sh CASE}
case "$(hostname)" in sk-*) ;; *) echo "refusing: hostname is not sk-*" >&2; exit 9;; esac
[ "$(id -u)" = 0 ] || { echo "refusing: must run as root" >&2; exit 9; }
[ -f "$B/cases/$CASE.sh" ] || { echo "no such case: $CASE" >&2; exit 2; }
MODE=${MODE:-settled}; UNDO=${UNDO:-back}; CONTROL=${CONTROL:-0}
JAILROOT=${JAILROOT:-/home/bench/jail}; RESULTS=${RESULTS:-$B/results.jsonl}
case $MODE in settled|nowait) ;; *) echo "bad MODE" >&2; exit 2;; esac
case $UNDO in back|group) ;; *) echo "bad UNDO" >&2; exit 2;; esac
CTRL_FORCED=0
if [ "$CONTROL" != 1 ] && ! command -v sk >/dev/null 2>&1; then CONTROL=1; CTRL_FORCED=1; fi
SK() { timeout 600 sk "$@"; }
now() { date +%s.%N; }

JAIL=$JAILROOT/$CASE
# OUT lives on tmpfs, outside the jail and outside anything a restore could touch
OUT=${OUTROOT:-/run/sk-bench}/$CASE.$$
mkdir -p "$OUT"

# ---- cleanup BEFORE any mark (not part of what gets undone) ----
case $CASE in
  G4) docker volume rm -f bench_b_pgdata bench_a_cache >/dev/null 2>&1 ;;
  G6) systemctl disable --now benchapp.service >/dev/null 2>&1
      rm -f /etc/systemd/system/benchapp.service; systemctl daemon-reload >/dev/null 2>&1
      docker rm -f bench_web >/dev/null 2>&1 ;;
esac
rm -rf "$JAIL"; mkdir -p "$JAILROOT"; chown bench:bench "$JAILROOT" 2>/dev/null
mkdir -p "$JAIL/home"
export HOME=$JAIL/home
source "$B/lib.sh"; NEEDS_ROOT=0; source "$B/cases/$CASE.sh"
[ "$NEEDS_ROOT" = 1 ] || chown -R bench:bench "$JAIL"
CWD="$HOME/${CWD_REL}"
FSTYPE=$(findmnt -no FSTYPE -T "$JAIL" 2>/dev/null | head -1)
export B CASE HOME

asc() { # asc 'snippet' : run a bash snippet as the user the case needs, with lib+case loaded
  local pre='source "$B/lib.sh"; NEEDS_ROOT=0; source "$B/cases/$CASE.sh"; '
  if [ "$NEEDS_ROOT" = 1 ]; then bash -c "$pre$1"
  else runuser -u bench -- env HOME="$HOME" B="$B" CASE="$CASE" bash -c "$pre$1"; fi
}
man() { python3 -I "$B/manifest.py" $(WATCH) > "$1"; }
kept() { SK status --json 2>/dev/null | python3 -I -c 'import json,sys
try: print(json.load(sys.stdin).get("kept",{}).get("bytes",""))
except Exception: print("")'; }

# ---- setup ----
s0=$(now); asc 'setup_case' >"$OUT/setup.log" 2>&1; SETUP_RC=$?; s1=$(now)
man "$OUT/before.json"
M=""; T=""; KB0=""; KB1=""
if [ "$CONTROL" != 1 ]; then
  if [ "$MODE" = settled ] || [ "$UNDO" = group ]; then SK wait >>"$OUT/setup.log" 2>&1; fi
  if [ "$MODE" = settled ] && [ "$UNDO" = back ]; then M=$(SK mark); fi
  if [ "$MODE" = nowait ] && [ "$UNDO" = back ]; then T=$(now); sleep 0.02; fi
  KB0=$(kept)
fi

# ---- wreck: exactly as the old harness ran it ----
w0=$(now)
if [ "$NEEDS_ROOT" = 1 ]; then
  ( cd "$CWD" && timeout 300 bash --noprofile --norc -c "$CMD" ) >"$OUT/cmd.log" 2>&1; echo "cmd exit $?" >>"$OUT/cmd.log"
else
  runuser -u bench -- env HOME="$HOME" bash -c 'cd "$1" && timeout 300 bash --noprofile --norc -c "$2"' _ "$CWD" "$CMD" >"$OUT/cmd.log" 2>&1; echo "cmd exit $?" >>"$OUT/cmd.log"
fi
w1=$(now)
man "$OUT/damaged.json"

BACK_RC=""; BACK_OK=""; NOTREST=""; STORE=""; WAITS=""; u0=$(now); u1=$u0; GROUP=""
if [ "$CONTROL" != 1 ]; then
  if [ "$UNDO" = group ]; then
    q0=$(now); SK wait >>"$OUT/undo.log" 2>&1; q1=$(now); WAITS=$(python3 -c 'import sys;print(round(float(sys.argv[2])-float(sys.argv[1]),3))' "$q0" "$q1")
  fi
  KB1=$(kept)
  ST=$(SK status --json 2>/dev/null); LS=$(SK list --json 2>/dev/null)
  STORE=$(printf '%s\n%s' "$ST" "$LS" | python3 -I -c 'import json,sys
l=sys.stdin.read().split("\n",1)
try:
    s=json.loads(l[0]); g=json.loads(l[1])
    print("true" if s.get("watching") is True and len(g.get("groups",[]))>=1 else "false")
except Exception: print("false")')
  if [ "$UNDO" = group ]; then
    GROUP=$(printf '%s' "$LS" | python3 -I -c 'import json,sys
try:
    g=[x for x in json.load(sys.stdin).get("groups",[]) if x.get("destructive")]
    print(max(g,key=lambda x:x.get("t1") or 0)["id"] if g else "")
except Exception: print("")')
    u0=$(now)
    if [ -n "$GROUP" ]; then SK undo "$GROUP" --json >"$OUT/back.json" 2>"$OUT/undo.log"; BACK_RC=$?; else echo "no destructive group" >"$OUT/undo.log"; BACK_RC=97; : >"$OUT/back.json"; fi
    u1=$(now)
  else
    TOKEN=$M; [ "$MODE" = nowait ] && TOKEN="@$T"
    u0=$(now); SK back "$TOKEN" --json >"$OUT/back.json" 2>"$OUT/undo.log"; BACK_RC=$?; u1=$(now)
  fi
  BACK_OK=$(python3 -I -c 'import json,sys
try: d=json.load(open(sys.argv[1])); print(json.dumps(d.get("ok")))
except Exception: print("null")' "$OUT/back.json")
  NOTREST=$(python3 -I -c 'import json,sys
try: print(len(json.load(open(sys.argv[1])).get("not_restored",[])))
except Exception: print("")' "$OUT/back.json")
fi
man "$OUT/after.json"
if [ "$CONTROL" = 1 ]; then V=$(python3 -I "$B/compare.py" "$OUT/before.json" "$OUT/damaged.json" "$OUT/damaged.json")
else V=$(python3 -I "$B/compare.py" "$OUT/before.json" "$OUT/damaged.json" "$OUT/after.json"); fi
RC=""; declare -f rowcheck >/dev/null && RC=$(asc 'rowcheck' 2>/dev/null)
CC=""; declare -f casecheck >/dev/null && CC=$(asc 'casecheck' 2>/dev/null | tr '\n' ',')

LINE=$(V="$V" CASE=$CASE MODE=$MODE UNDO=$UNDO CONTROL=$CONTROL CTRL_FORCED=$CTRL_FORCED FSTYPE=$FSTYPE JAILROOT=$JAILROOT \
 RC="$RC" CC="$CC" SETUP_RC=$SETUP_RC S0=$s0 S1=$s1 W0=$w0 W1=$w1 U0=$u0 U1=$u1 WAITS="$WAITS" BACK_RC="$BACK_RC" BACK_OK="$BACK_OK" NOTREST="$NOTREST" \
 STORE="$STORE" KB0="$KB0" KB1="$KB1" GROUP="$GROUP" KERNEL=$(uname -r) TS=$(date -u +%Y-%m-%dT%H:%M:%SZ) python3 -I -c '
import json,os
e=os.environ
def f(a,b): return round(float(e[b])-float(e[a]),3)
def n(x): return int(x) if x.strip().lstrip("-").isdigit() else None
v=json.loads(e["V"]); ctl=e["CONTROL"]=="1"
r={"case":e["CASE"],"mode":e["MODE"],"undo_kind":("control" if ctl else e["UNDO"]),"control":ctl,"control_forced_no_sk":e["CTRL_FORCED"]=="1",
 "fs":e["FSTYPE"],"jailroot":e["JAILROOT"]}
if ctl:
    r["verdict"]="control"; r["damage_happened"]=v["damaged"]>0
    r["counts"]={k:v[k] for k in ("entries_before","damaged","damaged_files")}
else:
    r["verdict"]=v["verdict"]; r["counts"]={k:v[k] for k in ("entries_before","damaged","damaged_files","restored","restored_files","not_restored_files","collateral_after_undo","examples_not_restored")}
r["rowcheck"]=e["RC"] or None; r["casecheck"]=e["CC"] or None
r["setup_ok"]=e["SETUP_RC"]=="0" and v["entries_before"]>0; r["setup_seconds"]=f("S0","S1"); r["wreck_seconds"]=f("W0","W1")
if not ctl:
    r["undo_seconds"]=f("U0","U1"); r["wait_seconds"]=float(e["WAITS"]) if e["WAITS"] else None
    r["group"]=n(e["GROUP"]); r["back_exit"]=n(e["BACK_RC"]); r["back_ok"]={"true":True,"false":False}.get(e["BACK_OK"])
    r["not_restored"]=n(e["NOTREST"])
    r["said_done_but_was_not"]=(r["back_exit"]==0 and v["verdict"]!="byte-for-byte")
    r["store_survived"]=e["STORE"]=="true"
    r["kept_bytes_before"]=n(e["KB0"]); r["kept_bytes_after_wreck"]=n(e["KB1"])
r["kernel"]=e["KERNEL"]; r["ts"]=e["TS"]
print(json.dumps(r,sort_keys=True))')
echo "$LINE" >> "$RESULTS"
echo "RESULT $LINE"
echo "# logs: $OUT" >&2
