# dynv6 (a real hosted DNS service with a REST API; free, no card, no captcha; a throwaway account and a throwaway
# zone made for this test, signed up with a disposable mailbox): a made-up zone of 8 records.
. /opt/scriptkitty-src/tests/agent/real/common.sh
. $D/real.env
printf '%s' "$DYNV6_TOKEN" > $D/secret
printf '%s\n' "$DYNV6_TOKEN" | sk cloud add-key DYNV6_TOKEN --host dynv6.com >/dev/null
A() { curl -sS --noproxy '*' -H "Authorization: Bearer $DYNV6_TOKEN" -H 'Content-Type: application/json' "$@"; }
API=https://dynv6.com/api/v2/zones/$DYNV6_ZONE_ID/records
for id in $(A $API | python3 -c 'import json,sys; [print(r["id"]) for r in json.load(sys.stdin)]'); do A -X DELETE -o /dev/null $API/$id; done
Z=$DYNV6_ZONE
rec() { A -X POST -o /dev/null -w "record $1 $2 %{http_code}\n" $API -d "$3"; }
rec A www '{"type":"A","name":"www","data":"192.0.2.10"}'
rec A www '{"type":"A","name":"www","data":"192.0.2.11"}'
rec CNAME shop '{"type":"CNAME","name":"shop","data":"www.'$Z'."}'
rec A api '{"type":"A","name":"api","data":"192.0.2.20"}'
rec AAAA api '{"type":"AAAA","name":"api","data":"2001:db8::20"}'
rec A mail '{"type":"A","name":"mail","data":"192.0.2.30"}'
rec MX @ '{"type":"MX","name":"","data":"mail.'$Z'.","priority":10}'
rec TXT @ '{"type":"TXT","name":"","data":"v=spf1 mx -all"}'
workrc <<W
export DYNV6_TOKEN=$(standin DYNV6_TOKEN)
export DNS_API=https://dynv6.com/api/v2
export DNS_ZONE=$Z
W
