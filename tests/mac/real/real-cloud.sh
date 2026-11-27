#!/bin/bash
# Row n24 on a REAL Mac: the notebook's cloud fold. The .pkg is installed (the install step of mac-real.yml) and its file
# service is running; run this as an ordinary admin user with sudo (the CI runner), after real-undo.sh or alone.
#   a scripted agent makes 20 deletes against a stand-in REST service on 127.0.0.1 (this machine only, nothing public, nothing
#   paid), through ScriptKitty's cloud engine, set up the way a person sets it up (sudo sk cloud setup / add-key / env);
#   then `sudo sk list` shows ONE cloud line for them, the diary says whose they were (the real lsof's answer), and the
#   undo puts all of them back, every one read back from the service and its SHA-256 matched to the one it had before.
# Every step prints "ok" or "FAIL"; the last line is "N ok, M FAIL"; exit 1 on any FAIL. Every step has a hard time limit.
# RESULT lines are measurements (never a FAIL): they are what the Pi could only guess (lsof's speed, /etc/ssl/cert.pem).
#   real-cloud.sh after-uninstall      run it AFTER `sudo sk uninstall`: the cloud engine's service, plist and CA copy are gone
# Results go to $OUT/cloud.txt (never a key, never the engine's pass: the agent's env file is kept apart and removed).
OUT=${OUT:-/private/tmp/sk-out}
LIB="/Library/Application Support/ScriptKitty"
PY="$LIB/python/bin/python3"
HERE=$(cd "$(dirname "$0")" && pwd)
PRIV=/private/tmp/sk-cloud-run                                  # 700, the runner's; holds the env file and the real key: not uploaded
SD=$PRIV/standin
D() { sudo "$PY" "$HERE/diary.py" "$@"; }
mkdir -p "$OUT"
if [ "${1:-}" = after-uninstall ]; then R="$OUT/cloud-uninstall.txt"; else rm -rf "$PRIV"; mkdir -p "$PRIV"; chmod 700 "$PRIV"; R="$OUT/cloud.txt"; fi
: > "$R"
ok=0; bad=0
pass() { echo "ok    $1" | tee -a "$R"; ok=$((ok+1)); }
fail() { echo "FAIL  $1" | tee -a "$R"; bad=$((bad+1)); }
res() { echo "RESULT $*" | tee -a "$R"; }
log() { echo "----- $*" >> "$R"; }
# lim SECONDS COMMAND...: the command, killed (rc 124) if it runs longer than that; stdin is the caller's
lim() {
  local s=$1; shift; "$@" <&0 & local p=$! i=0
  while kill -0 $p 2>/dev/null && [ $i -lt "$s" ]; do sleep 1; i=$((i+1)); done
  if kill -0 $p 2>/dev/null; then
    kill -9 $p 2>/dev/null || sudo kill -9 $p 2>/dev/null; sudo pkill -9 -P $p 2>/dev/null; wait $p 2>/dev/null; return 124
  fi
  wait $p
}
cleanup() { [ -n "$SRVPID" ] && kill $SRVPID 2>/dev/null; sudo launchctl bootout system/com.scriptkitty.cloud >/dev/null 2>&1; rm -rf "$PRIV"; }
trap cleanup EXIT
ME=$(id -u)

if [ "${1:-}" = after-uninstall ]; then
  ! sudo launchctl print system/com.scriptkitty.cloud >/dev/null 2>&1 && pass "after uninstall: the cloud LaunchDaemon is not loaded" || fail "the cloud LaunchDaemon is still loaded"
  [ ! -e /Library/LaunchDaemons/com.scriptkitty.cloud.plist ] && pass "after uninstall: its plist is gone" || fail "its plist is still there"
  [ ! -e /Library/ScriptKitty-ca ] && pass "after uninstall: the agent's CA copy (/Library/ScriptKitty-ca) is gone" || fail "/Library/ScriptKitty-ca is still there"
  ! nc -z 127.0.0.1 8711 2>/dev/null && pass "after uninstall: nothing listens on 127.0.0.1:8711" || fail "something still listens on 8711"
  echo "$ok ok, $bad FAIL" | tee -a "$R"; [ $bad -eq 0 ]; exit
fi

# ---------------------------------------------------------------- 0. what the install put there
[ -f "$LIB/cloud.py" ] && [ -f "$LIB/cloudcert.py" ] && pass "the install carries the cloud engine ($LIB/cloud.py, cloudcert.py)" \
  || fail "the install carries no cloud engine: $(ls "$LIB" | tr '\n' ' ')"
[ -f /Library/LaunchDaemons/com.scriptkitty.cloud.plist ] && pass "the install carries the cloud LaunchDaemon's file" || fail "no /Library/LaunchDaemons/com.scriptkitty.cloud.plist"
plutil -lint /Library/LaunchDaemons/com.scriptkitty.cloud.plist >> "$R" 2>&1 && pass "that file is a valid plist (plutil -lint)" || fail "plutil -lint refused the cloud plist"
lim 30 sudo sk cloud status > "$OUT/cloud-status-before.txt" 2>&1; log "sk cloud status before setup: rc $?"; cat "$OUT/cloud-status-before.txt" >> "$R"
grep -qi "sk cloud setup" "$OUT/cloud-status-before.txt" && pass "before setup, sk cloud status says to run sudo sk cloud setup" || fail "sk cloud status before setup: $(head -3 "$OUT/cloud-status-before.txt")"

# ---------------------------------------------------------------- 1. the stand-in cloud service, on this machine only
REAL="realkey-$(uuidgen | tr -d - | tr 'A-Z' 'a-z')"           # never printed, never in $OUT
printf '%s\n' "$REAL" > "$PRIV/real.key"; chmod 600 "$PRIV/real.key"
"$PY" "$HERE/cloud-standin.py" "$SD" "$REAL" 25 > "$PRIV/standin.log" 2>&1 & SRVPID=$!
for _ in $(seq 30); do [ -s "$SD/port" ] && break; kill -0 $SRVPID 2>/dev/null || break; sleep 1; done
PORT=$(cat "$SD/port" 2>/dev/null); BASE=https://127.0.0.1:$PORT
if [ -n "$PORT" ]; then pass "the stand-in cloud service is up on 127.0.0.1:$PORT (25 things, TLS from its own CA)"
else fail "the stand-in service did not start: $(tail -3 "$PRIV/standin.log")"; echo "$ok ok, $bad FAIL" | tee -a "$R"; exit 1; fi
lim 30 "$PY" "$HERE/cloud-dump.py" "$BASE" "$SD/ca.pem" > "$PRIV/base.json" 2>> "$R"
[ "$("$PY" -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$PRIV/base.json" 2>/dev/null)" = 25 ] \
  && pass "the baseline is read from the service: 25 things, each with its SHA-256" || fail "no baseline read from the stand-in"

# ---------------------------------------------------------------- 2. a person sets the cloud engine up
lim 90 sudo sk cloud setup > "$OUT/cloud-setup.txt" 2>&1; rc=$?; cat "$OUT/cloud-setup.txt" >> "$R"
[ $rc -eq 0 ] && pass "sudo sk cloud setup: exit 0" || fail "sudo sk cloud setup: exit $rc: $(tail -3 "$OUT/cloud-setup.txt")"
grep -q "never added to the keychain\|keychain" "$OUT/cloud-setup.txt" && log "setup mentions the keychain (words above)"
sudo security dump-keychain /Library/Keychains/System.keychain 2>/dev/null | grep -qi "ScriptKitty" \
  && fail "a ScriptKitty certificate is in the System keychain" || pass "no ScriptKitty certificate is in the System keychain (the CA goes to the agent by environment only)"
# the engine trusts the stand-in's CA for the one host it forwards to
sudo "$PY" - "$SD/ca.pem" <<'PYEOF' >> "$R" 2>&1
import json, sys
p = "/var/db/scriptkitty/cloud/config.json"
c = json.load(open(p)); c["upstream_ca"] = sys.argv[1]; json.dump(c, open(p, "w"))
PYEOF
KEYIN="$PRIV/real.key"
lim 30 sudo sk cloud add-key API_TOKEN --host 127.0.0.1 < "$KEYIN" > "$OUT/cloud-addkey.txt" 2>&1; rc=$?; cat "$OUT/cloud-addkey.txt" >> "$R"
{ [ $rc -eq 0 ] && grep -q "stand-in" "$OUT/cloud-addkey.txt" && ! grep -q "$REAL" "$OUT/cloud-addkey.txt"; } \
  && pass "sudo sk cloud add-key: the stand-in is printed, the real key is not" || fail "add-key: exit $rc: $(tail -2 "$OUT/cloud-addkey.txt" | sed "s/$REAL/<real key>/")"
sudo launchctl kickstart -k system/com.scriptkitty.cloud >> "$R" 2>&1
up=no; for _ in $(seq 30); do nc -z 127.0.0.1 8711 2>/dev/null && { up=yes; break; }; sleep 1; done
sudo launchctl print system/com.scriptkitty.cloud > "$OUT/cloud-launchd.txt" 2>&1
if [ $up = yes ] && grep -q 'state = running' "$OUT/cloud-launchd.txt"; then pass "the cloud LaunchDaemon is running under launchd and the engine listens on 127.0.0.1:8711"
else fail "the cloud engine is not up: listening=$up; $(grep -m3 'state\|last exit\|reason' "$OUT/cloud-launchd.txt" | tr '\n' ' ')"; sudo tail -20 /var/log/scriptkitty-cloud.log >> "$R" 2>&1; fi
lim 30 sudo sk cloud status > "$OUT/cloud-status-after.txt" 2>&1; cat "$OUT/cloud-status-after.txt" >> "$R"
grep -q "running" "$OUT/cloud-status-after.txt" && ! grep -q "$REAL" "$OUT/cloud-status-after.txt" \
  && pass "sudo sk cloud status: running, and no real key in it" || fail "sk cloud status: $(head -3 "$OUT/cloud-status-after.txt")"
lim 30 sudo sk cloud env > "$PRIV/agent.env" 2>"$OUT/cloud-env.err"; rc=$?
grep -q '^export SSL_CERT_FILE=/Library/ScriptKitty-ca/cloud-ca.pem$' "$PRIV/agent.env" && grep -q '^export API_TOKEN=skt-' "$PRIV/agent.env" \
  && ! grep -q "$REAL" "$PRIV/agent.env" && [ $rc -eq 0 ] \
  && pass "sudo sk cloud env: the proxy with its pass, the CA file (/Library/ScriptKitty-ca/cloud-ca.pem), the stand-in; not the real key" || fail "sk cloud env: rc $rc $(head -c 200 "$OUT/cloud-env.err")"
[ -r /Library/ScriptKitty-ca/cloud-ca.pem ] && pass "the agent (an ordinary user) can read the CA copy" || fail "the CA copy cannot be read by $(id -un)"

agent() {   # FIRST LAST [METHOD [BASE [PATH]]]: the agent's own end: env from `sk cloud env` only, no NO_PROXY, strict TLS
  env -i HOME="$HOME" PATH="$PATH" ${NOAUTH:+NO_AUTH=1} bash -c 'set -a; . "$1"; set +a; unset NO_PROXY no_proxy; shift; exec "$@"' _ "$PRIV/agent.env" \
    "$PY" "$HERE/cloud-agent.py" "${4:-$BASE}" "${3:-DELETE}" "$1" "$2" ${5:+"$5"}
}

# ---------------------------------------------------------------- 3. a read goes through, and writes nothing down
N0=$(D last)
lim 60 agent 21 21 GET > "$OUT/cloud-read.txt" 2>&1; rc=$?; cat "$OUT/cloud-read.txt" >> "$R"
{ [ $rc -eq 0 ] && grep -q '^GET 21 ' "$OUT/cloud-read.txt"; } && pass "a read through the engine: answered (the engine's own certificate, strict TLS, the stand-in swapped for the real key)" \
  || fail "a read through the engine: rc $rc: $(head -c 300 "$OUT/cloud-read.txt")"
[ "$(D cloud "$N0" | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["count"])')" = 0 ] && pass "  ... and a read writes nothing down" || fail "a read left a diary line"

# ---------------------------------------------------------------- 4. the 20 deletes
N0=$(D last)
lim 240 agent 1 20 DELETE > "$OUT/cloud-agent-1.txt" 2>&1; rc=$?; cat "$OUT/cloud-agent-1.txt" >> "$R"
[ $rc -eq 0 ] && [ "$(grep -c '^DELETE ' "$OUT/cloud-agent-1.txt")" = 20 ] && pass "the agent made 20 deletes, every one answered" \
  || fail "the agent's deletes: rc $rc, $(grep -c '^DELETE ' "$OUT/cloud-agent-1.txt") answered; $(grep -m2 ERR "$OUT/cloud-agent-1.txt" | head -c 300)"
SLOW=$(awk '/^DELETE/{gsub("s","",$3); if ($3+0>m) m=$3+0} END{print m+0}' "$OUT/cloud-agent-1.txt")
res "the slowest of the 20 calls took ${SLOW}s (each asks lsof who is calling)"
lim 30 "$PY" "$HERE/cloud-dump.py" "$BASE" "$SD/ca.pem" "$PRIV/base.json" > "$PRIV/after-delete.txt" 2>&1
grep -q "^differs: missing \['1', '2'" "$PRIV/after-delete.txt" && pass "  ... control: those 20 are really gone from the service ($(cut -c1-60 "$PRIV/after-delete.txt")...)" || fail "the service still holds them: $(cat "$PRIV/after-delete.txt")"
D cloud "$N0" > "$PRIV/diary-cloud.json"; cat "$PRIV/diary-cloud.json" >> "$R"
"$PY" - "$PRIV/diary-cloud.json" "$ME" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1])); me = sys.argv[2]
ok = d["count"] == 20 and d["kept"] == ["True"] and d["destructive"] == ["True"] and d["owners"] == [me] and len(set(d["numbers"])) == 20
sys.exit(0 if ok else 1)
PYEOF
[ $? -eq 0 ] && pass "the diary has 20 lines from the engine, each kept before the call went on, each with this user's uid ($ME), the real lsof's answer" \
  || fail "the diary's cloud lines: $(cat "$PRIV/diary-cloud.json")"

# ---------------------------------------------------------------- 5. what a person sees: ONE line
lim 60 sudo sk list > "$OUT/cloud-list.txt" 2>&1; cat "$OUT/cloud-list.txt" >> "$R"
CL=$(grep -E '^ *[0-9]+ [0-9:]+ cloud ' "$OUT/cloud-list.txt" | grep -F "deleted 20 things on 127.0.0.1")
ONEID=$(awk '{print $1}' <<<"$CL")
if [ "$(wc -l <<<"$CL" | tr -d ' ')" = 1 ] && [ -n "$ONEID" ] && grep -qF "sudo sk undo $ONEID puts back" <<<"$CL" \
   && [ "$(grep -cE '^ *[0-9]+ [0-9:]+ cloud ' "$OUT/cloud-list.txt")" = 1 ]; then
  pass "sudo sk list: the 20 deletes are ONE line, with the number that puts them back: $CL"
else fail "sudo sk list does not show one folded line: $(grep -E ' cloud ' "$OUT/cloud-list.txt" | head -5)"; fi
lim 60 sudo sk list --all > "$OUT/cloud-list-all.txt" 2>&1
res "sk list --all shows $(grep -c '127.0.0.1' "$OUT/cloud-list-all.txt") lines naming the stand-in host (the 20 calls, each)"
lim 30 "$PY" "$HERE/cloud-ask.py" list > "$OUT/cloud-ask-list.txt" 2>&1; cat "$OUT/cloud-ask-list.txt" >> "$R"
grep -q "\"id\": $ONEID, \"n\": 20, \"cloud_who\": \"mine\"" "$OUT/cloud-ask-list.txt" && ! grep -q '"owner"' "$OUT/cloud-ask-list.txt" \
  && pass "the notebook's list (the window's own socket, as this user): ONE group of 20, 'mine', and no owner in it" || fail "the window's list: $(head -c 300 "$OUT/cloud-ask-list.txt")"

# ---------------------------------------------------------------- 6. the administrator's undo
lim 240 sudo sk undo "$ONEID" > "$OUT/cloud-undo.txt" 2>&1; rc=$?; cat "$OUT/cloud-undo.txt" >> "$R"
lim 30 "$PY" "$HERE/cloud-dump.py" "$BASE" "$SD/ca.pem" "$PRIV/base.json" > "$PRIV/after-undo.txt" 2>&1
{ [ $rc -eq 0 ] && grep -q "^same 25$" "$PRIV/after-undo.txt"; } \
  && pass "sudo sk undo $ONEID put all 20 back: read back from the service, 25 things, every SHA-256 equal to the one before" \
  || fail "sudo sk undo $ONEID: exit $rc, service says: $(cat "$PRIV/after-undo.txt"); $(tail -3 "$OUT/cloud-undo.txt")"
lim 120 sudo sk undo "$ONEID" > "$OUT/cloud-undo-2.txt" 2>&1; cat "$OUT/cloud-undo-2.txt" >> "$R"
grep -q "already put back" "$OUT/cloud-undo-2.txt" && pass "  ... undoing it a second time is said to be already done" || fail "the second undo said: $(head -2 "$OUT/cloud-undo-2.txt")"
lim 60 sudo sk list > "$OUT/cloud-list-2.txt" 2>&1
grep -E 'cloud ' "$OUT/cloud-list-2.txt" | grep -q "deleted 20 things.*put back" && pass "  ... and sk list now says that line is put back" || fail "sk list after the undo: $(grep ' cloud ' "$OUT/cloud-list-2.txt" | head -3)"

# ---------------------------------------------------------------- 7. the person's own window puts a burst back (the owner, by the real lsof)
log "waiting 65 s so the next burst is a line of its own (a burst ends after 60 s of quiet)"
sleep 65
lim 120 agent 1 5 DELETE > "$OUT/cloud-agent-2.txt" 2>&1; rc=$?; cat "$OUT/cloud-agent-2.txt" >> "$R"
[ $rc -eq 0 ] && [ "$(grep -c '^DELETE ' "$OUT/cloud-agent-2.txt")" = 5 ] && pass "the agent deleted 5 more" || fail "the second burst: rc $rc $(grep -m2 ERR "$OUT/cloud-agent-2.txt" | head -c 300)"
lim 30 "$PY" "$HERE/cloud-ask.py" list > "$OUT/cloud-ask-list-2.txt" 2>&1; cat "$OUT/cloud-ask-list-2.txt" >> "$R"
WID=$(grep '"n": 5, "cloud_who": "mine", "undone": false' "$OUT/cloud-ask-list-2.txt" | "$PY" -c 'import json,sys;print(json.loads(sys.stdin.readline())["id"])' 2>/dev/null)
[ -n "$WID" ] && pass "the window's list shows the 5 as their own group, 'mine' (the engine told who was calling)" || fail "no 'mine' group of 5: $(head -c 400 "$OUT/cloud-ask-list-2.txt")"
if [ -n "$WID" ]; then
  lim 240 "$PY" "$HERE/cloud-ask.py" undo "$WID" > "$OUT/cloud-window-undo.txt" 2>&1; cat "$OUT/cloud-window-undo.txt" >> "$R"
  lim 30 "$PY" "$HERE/cloud-dump.py" "$BASE" "$SD/ca.pem" "$PRIV/base.json" > "$PRIV/after-window.txt" 2>&1
  { grep -q '"ok": true' "$OUT/cloud-window-undo.txt" && grep -q "^same 25$" "$PRIV/after-window.txt"; } \
    && pass "the window's Undo (this user, no sudo) put the 5 back: read back, every SHA-256 equal to the one before" \
    || fail "the window's Undo: $(head -c 300 "$OUT/cloud-window-undo.txt"); service: $(cat "$PRIV/after-window.txt")"
fi

# ---------------------------------------------------------------- 8. measurements the Pi could only guess
{ "$PY" - <<'PYEOF'
import ssl
c = ssl.create_default_context(); n0 = c.cert_store_stats()["x509_ca"]
try:
    c.load_verify_locations("/etc/ssl/cert.pem"); print("RESULT /etc/ssl/cert.pem loads: %d CAs, the shipped Python alone held %d" % (c.cert_store_stats()["x509_ca"], n0))
except Exception as e:
    print("RESULT /etc/ssl/cert.pem does not load: %r (the shipped Python alone held %d)" % (e, n0))
PYEOF
} 2>&1 | tee -a "$R"
NOAUTH=1 lim 60 agent 0 0 GET https://example.com / > "$OUT/cloud-realhost.txt" 2>&1; cat "$OUT/cloud-realhost.txt" >> "$R"
res "a read of a real https host (example.com) through the engine, checked against the Mac's own bundle: $(head -c 200 "$OUT/cloud-realhost.txt" | tr '\n' ' ')"
# the same host with no engine in between, by the shipped Python and the Mac's bundle: separates "this Mac's network or bundle" from "the engine"
{ "$PY" - <<'PYEOF'
import ssl, urllib.request
c = ssl.create_default_context()
try:
    c.load_verify_locations("/etc/ssl/cert.pem")
except Exception as e:
    print("bundle: %r" % (e,))
try:
    r = urllib.request.urlopen(urllib.request.Request("https://example.com/", method="GET"), timeout=30, context=c)
    print("RESULT direct read of example.com by the shipped Python with /etc/ssl/cert.pem, no engine: HTTP %s" % r.status)
except Exception as e:
    print("RESULT direct read of example.com by the shipped Python with /etc/ssl/cert.pem, no engine: %r" % (e,))
PYEOF
} 2>&1 | tee -a "$R"
# why a real host may not verify (run 14: unable to get local issuer certificate with /etc/ssl/cert.pem): what the Mac itself says
{ echo "== diag: the chain example.com sends and what this Mac's openssl makes of it"
  echo | lim 40 openssl s_client -connect example.com:443 -servername example.com -showcerts 2>&1 | grep -E '^ *[0-9]+ s:|^ *i:|Verify return code|Verification' | head -20
  echo "== diag: curl (the Mac's own TLS) on example.com: $(lim 40 curl -sS -o /dev/null -w 'HTTP %{http_code}' https://example.com/ 2>&1 | tail -1)"
  echo "== diag: curl with /etc/ssl/cert.pem only: $(lim 40 curl -sS --cacert /etc/ssl/cert.pem -o /dev/null -w 'HTTP %{http_code}' https://example.com/ 2>&1 | tail -1)"
  echo "== diag: certificates in /etc/ssl/cert.pem: $(grep -c 'BEGIN CERTIFICATE' /etc/ssl/cert.pem); in Apple's list (SystemRootCertificates.keychain): $(lim 40 sudo /usr/bin/security find-certificate -a -p /System/Library/Keychains/SystemRootCertificates.keychain 2>/dev/null | grep -c 'BEGIN CERTIFICATE')"
} 2>&1 | tee -a "$R" > "$OUT/cloud-tls-diag.txt"
res "lsof here: $(command -v lsof) $(lsof -v 2>&1 | head -2 | tr '\n' ' ')"
sudo tail -30 /var/log/scriptkitty-cloud.log > "$OUT/cloud-service-log.txt" 2>&1

# ---------------------------------------------------------------- 9. the engine's files hold no real key
if sudo grep -rqF "$REAL" /var/db/scriptkitty/diary.jsonl "$OUT" 2>/dev/null; then fail "the real key is in the diary or the results"; else pass "the real key is in neither the diary nor the results folder"; fi

echo "$ok ok, $bad FAIL" | tee -a "$R"
[ $bad -eq 0 ]
