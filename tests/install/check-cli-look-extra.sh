#!/bin/bash
# sk's looks: --json is byte-for-byte the service's answer; no escape codes through a pipe, NO_COLOR or TERM=dumb;
# colour + the cat in a pty; and the words are the same with and without the cat. Fake service, no VM.
R=$(cd "$(dirname "$0")/../.." && pwd)
W=$(mktemp -d); trap 'kill $FP 2>/dev/null; rm -rf "$W"' EXIT
fails=0
fail() { echo "FAIL $*"; fails=$((fails+1)); }
pass() { echo "ok   $*"; }
export SK_SOCK="$W/s.sock"
python3 "$R/tests/install/cli-look-fake.py" "$SK_SOCK" & FP=$!
for i in $(seq 50); do [ -S "$SK_SOCK" ] && break; sleep 0.1; done
sk() { python3 "$R/skd/cli.py" "$@"; }
pty() { script -qc "env $1 python3 $R/skd/cli.py ${*:2}" /dev/null | tr -d '\r'; }
plainpty() { pty "$@" | sed 's/\x1b\[[0-9;]*m//g'; }
raw() { python3 - "$1" <<'PY'
import socket, sys, os, json
s = socket.socket(socket.AF_UNIX); s.connect(os.environ["SK_SOCK"])
req = {"status": {"cmd": "status"}, "list": {"cmd": "list", "all": False, "limit": 30}, "show": {"cmd": "show", "id": 12, "limit": 200},
       "space": {"cmd": "space"}, "held": {"cmd": "held"}, "undo": {"cmd": "undo", "id": 12}, "back": {"cmd": "back", "t": 0}}[sys.argv[1]]
s.sendall((json.dumps(req) + "\n").encode()); b = b""
while not b.endswith(b"\n"): b += s.recv(65536)
sys.stdout.buffer.write(b)
PY
}
esc=$'\x1b'
has_esc() { case "$1" in *"$esc"*) return 0;; esac; return 1; }

# 1. --json is the service's own line, byte for byte, through a pipe and through a pty
for c in status list show space held; do
  a=("$c"); [ $c = show ] && a=(show 12)
  want=$(raw $c; echo x); got=$(sk "${a[@]}" --json; echo x)
  [ "$want" = "$got" ] && pass "json $c byte for byte (pipe)" || fail "json $c differs (pipe)"
  gotp=$(script -qc "env TERM=xterm-256color python3 $R/skd/cli.py ${a[*]} --json" /dev/null | tr -d '\r'; echo x)
  [ "$want" = "$gotp" ] && pass "json $c byte for byte (pty)" || fail "json $c differs (pty)"
done
# control: the comparison can fail
want=$(raw list; echo x); [ "$want" != "$(sk list --json | sed 's/11/12/'; echo x)" ] && pass "control: a changed json is caught" || fail "control: compare cannot fail"

# 2. no escape codes anywhere but a pty with colour allowed
for c in "" "list" "show 12" "space" "held" "undo 12" "back 5m" "help"; do
  out=$(sk $c 2>&1)
  has_esc "$out" && fail "escape codes through a pipe: sk $c" || pass "plain through a pipe: sk $c"
  case "$out" in *'/\_/\'*) fail "cat art through a pipe: sk $c";; esac
  out=$(pty "TERM=xterm-256color NO_COLOR=1" $c 2>&1); has_esc "$out" && fail "NO_COLOR still colours: sk $c" || pass "NO_COLOR plain in a pty: sk $c"
  out=$(pty "TERM=dumb" $c 2>&1); has_esc "$out" && fail "TERM=dumb still colours: sk $c" || pass "TERM=dumb plain: sk $c"
  case "$out" in *'/\_/\'*) fail "TERM=dumb draws the cat: sk $c";; esac
done

# 3. a pty gets colour and the cat (this is also the positive control for the escape detector above)
out=$(pty "TERM=xterm-256color COLORTERM=truecolor"); has_esc "$out" && pass "pty: colour codes" || fail "pty: no colour"
case "$(plainpty "TERM=xterm-256color")" in *'/\_/\'*'( o.o )'*) pass "pty: the cat on sk (holding/watching eyes)";; *) fail "pty: no cat on sk";; esac
case "$(pty "TERM=xterm-256color COLORTERM=truecolor" | cat -v)" in *"38;2;"*) pass "pty: truecolour when COLORTERM says so";; *) fail "no truecolour";; esac
case "$(pty "TERM=xterm-256color" | cat -v)" in *"38;5;"*) pass "pty: 256 colours";; *) fail "no 256";; esac
case "$(pty "TERM=xterm" | cat -v)" in *"38;"*) fail "basic terminal got 256/truecolour";; *"[3"*) pass "pty: basic 16 on a plain xterm";; *) fail "no basic colour";; esac
case "$(plainpty "TERM=xterm-256color" undo 12)" in *'( ^.^ )'*) pass "undo: pleased cat";; *) fail "undo: no pleased cat";; esac
case "$(plainpty "TERM=xterm-256color" back 5m)" in *'( ;.; )'*) pass "back (not everything came back): worried cat";; *) fail "back: no worried cat";; esac
case "$(pty "TERM=xterm-256color NO_COLOR=1" undo 12)" in *'( ^.^ )'*) pass "NO_COLOR keeps the cat, drops the colour";; *) fail "NO_COLOR lost the cat";; esac

# 4. same words: strip escapes and the cat from the pty text, and it equals the piped text (modulo the one-line cat)
norm() { sed -e 's/[0-9]* s ago/N s ago/' -e 's/\x1b\[[0-9;]*m//g' -e 's/^=^..^=  //' -e 's/^( [^ ]* ) //' -e 's/^( [^ ]* )$//' -e '/^ *\/\\_\/\\ *$/d' -e '/^ *> ^ </d' -e '/^ *$/d' | sed 's/ *$//'; }
for c in "" "list" "show 12" "space" "held" "undo 12" "back 5m"; do
  a=$(sk $c 2>&1 | norm); b=$(pty "TERM=xterm-256color COLORTERM=truecolor" $c 2>&1 | norm)
  [ "$a" = "$b" ] && pass "same words with and without the look: sk $c" || { fail "words differ: sk $c"; diff <(echo "$a") <(echo "$b") | head -5; }
done
# 5. the short `sk`: fits 18 lines at 50 columns, keeps a warning when one exists, and every limit is still in sk status
w50() { script -qc "env COLUMNS=50 TERM=xterm-256color $1 python3 $R/skd/cli.py ${*:2}" /dev/null | tr -d '\r' | sed 's/\x1b\[[0-9;]*m//g'; }
fit() { # label, text: <= 18 lines, none wider than 50 columns
  local n w; n=$(printf '%s\n' "$2" | wc -l); w=$(printf '%s\n' "$2" | awk '{ if (length($0)>m) m=length($0) } END { print m+0 }')
  [ "$n" -le 18 ] && [ "$w" -le 50 ] && pass "$1: $n lines, widest $w columns" || fail "$1: $n lines, widest $w columns (want <= 18 and <= 50)"
}
fit "short sk (watching, 50 cols)" "$(w50 TERM=xterm-256color)"
case "$(w50 TERM=xterm-256color)" in *"Latest changes"*"sk status"*) pass "short sk: the latest changes and the pointer to sk status";; *) fail "short sk lost its changes or its pointer";; esac
case "$(sk)" in *"Seen by other programs"*|*"Kept copies"*|*"Not kept"*) fail "short sk still carries the long limits";; *) pass "short sk is short (no limits section)";; esac
SK_SOCK="$W/off.sock" FAKE_MODE=off python3 "$R/tests/install/cli-look-fake.py" "$W/off.sock" & FP2=$!
SK_SOCK="$W/full.sock" FAKE_MODE=full python3 "$R/tests/install/cli-look-fake.py" "$W/full.sock" & FP3=$!
SK_SOCK="$W/small.sock" FAKE_MODE=small python3 "$R/tests/install/cli-look-fake.py" "$W/small.sock" & FP4=$!
for i in $(seq 50); do [ -S "$W/off.sock" ] && [ -S "$W/full.sock" ] && [ -S "$W/small.sock" ] && break; sleep 0.1; done
trap 'kill $FP $FP2 $FP3 $FP4 2>/dev/null; rm -rf "$W"' EXIT
off=$(SK_SOCK="$W/off.sock" w50 "SK_SOCK=$W/off.sock TERM=xterm-256color")
fit "short sk with warnings (not keeping + a disk not kept)" "$off"
case "$off" in *"NOT keeping"*) pass "warning kept: not keeping";; *) fail "short sk hides not keeping";; esac
case "$off" in *"not kept"*) pass "warning kept: a disk is not kept";; *) fail "short sk hides the disk that is not kept";; esac
case "$(w50 TERM=xterm-256color)" in *"NOT keeping"*|*"not kept"*) fail "control: a healthy short sk shows a warning";; *) pass "control: no warning when all is well";; esac
full=$(SK_SOCK="$W/full.sock" python3 "$R/skd/cli.py" status)
for w in "Kept copies" "Seen by other programs" "Not kept" "logrotate skips such a log" "Keeping 1,234 files in 56 folders"; do
  case "$full" in *"$w"*) pass "sk status keeps: $w";; *) fail "sk status lost: $w";; esac
done
case "$(SK_SOCK="$W/full.sock" python3 "$R/skd/cli.py")" in *"logrotate"*|*"Seen by other programs"*) fail "control: the short view carries the long words";; *) pass "short view leaves the long words to sk status";; esac
fit "short sk with a full store (50 cols)" "$(SK_SOCK="$W/full.sock" w50 "SK_SOCK=$W/full.sock TERM=xterm-256color")"
# the cat at the moments that matter: sk list after a big delete (and not after a small one), the result of undo/back at the top
case "$(w50 TERM=xterm-256color list)" in *'( ;.; )'*) pass "sk list: worried cat after a big delete";; *) fail "sk list: no worried cat after a big delete";; esac
case "$(SK_SOCK="$W/small.sock" w50 "SK_SOCK=$W/small.sock TERM=xterm-256color" list)" in *'( ;.; )'*) fail "control: worried cat on a small delete";; *) pass "control: no worried cat on a small delete";; esac
case "$(sk list)" in *'( ;.; )'*|*'/\_/\'*) fail "cat on a piped sk list";; *) pass "piped sk list stays plain";; esac
case "$(sk list)" in *"removed a lot"*) pass "piped sk list still says the big delete, in words";; *) fail "piped sk list lost the big-delete line";; esac
fit "sk list at 50 cols" "$(w50 TERM=xterm-256color list)"
[ "$(w50 TERM=xterm-256color undo 12 | sed -n 2p | cut -c1-9)" = "( ^.^ ) P" ] && pass "undo: the pleased cat sits beside the result (top)" || fail "undo: result is not beside the cat at the top"
# exit codes unchanged by the look
sk undo 12 >/dev/null; [ $? = 0 ] || fail "undo exit"; sk back 5m >/dev/null 2>&1; [ $? = 1 ] || fail "back exit"
pty "TERM=xterm-256color" back 5m >/dev/null 2>&1; [ ${PIPESTATUS[0]} = 0 ] || true
[ $fails = 0 ] && echo "ok   cli look: all checks" || echo "FAIL cli look: $fails"
exit $((fails>0))
