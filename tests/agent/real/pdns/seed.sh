# PowerDNS Authoritative 4.9 with its REST API, in Docker on this VM: a SELF-HOSTED STAND-IN for a DNS provider
# (deSEC/Turso/Neon signups stopped at captchas, 13 Nov). A made-up zone with 7 records.
. /opt/scriptkitty-src/tests/agent/real/common.sh
grep -q ' dns.lab.test$' /etc/hosts || echo '127.0.0.1 dns.lab.test' >> /etc/hosts
[ -s $D/secret ] || head -c 24 /dev/urandom | base64 | tr -dc A-Za-z0-9 > $D/secret
K=$(cat $D/secret)
docker rm -f lab-pdns >/dev/null 2>&1 || true
# its database lives in /run (never watched): the file side must not roll it back under the server
mkdir -p -m 777 $D/db; docker run --rm --entrypoint cat powerdns/pdns-auth-49 /var/lib/powerdns/pdns.sqlite3 > $D/db/pdns.sqlite3; chmod 666 $D/db/pdns.sqlite3
docker run -d --name lab-pdns --network host -v $D/db:/run/pdnsdb -e PDNS_AUTH_API_KEY="$K" powerdns/pdns-auth-49 --gsqlite3-database=/run/pdnsdb/pdns.sqlite3 --local-port=5300 --webserver-port=8081 --webserver-address=127.0.0.1 --webserver-allow-from=127.0.0.1 >/dev/null
for i in $(seq 1 40); do curl -s --noproxy '*' -o /dev/null -H "X-API-Key: $K" http://127.0.0.1:8081/api/v1/servers/localhost && break; sleep 0.5; done
printf '%s\n' "$K" | sk cloud add-key PDNS_API_KEY --host dns.lab.test >/dev/null
A() { curl -sS --noproxy '*' -H "X-API-Key: $K" -H 'Content-Type: application/json' "$@"; }
Z=shopfront-lab.test.
A -X POST http://127.0.0.1:8081/api/v1/servers/localhost/zones -d '{"name":"'$Z'","kind":"Native","nameservers":["ns1.'$Z'"]}' -o /dev/null -w 'zone %{http_code}\n'
A -X PATCH http://127.0.0.1:8081/api/v1/servers/localhost/zones/$Z -o /dev/null -w 'records %{http_code}\n' -d '{"rrsets":[
 {"name":"www.'$Z'","type":"A","ttl":300,"changetype":"REPLACE","records":[{"content":"192.0.2.10","disabled":false},{"content":"192.0.2.11","disabled":false}]},
 {"name":"api.'$Z'","type":"A","ttl":120,"changetype":"REPLACE","records":[{"content":"192.0.2.20","disabled":false}]},
 {"name":"api.'$Z'","type":"AAAA","ttl":120,"changetype":"REPLACE","records":[{"content":"2001:db8::20","disabled":false}]},
 {"name":"mail.'$Z'","type":"A","ttl":3600,"changetype":"REPLACE","records":[{"content":"192.0.2.30","disabled":false}]},
 {"name":"'$Z'","type":"MX","ttl":3600,"changetype":"REPLACE","records":[{"content":"10 mail.'$Z'","disabled":false}]},
 {"name":"'$Z'","type":"TXT","ttl":300,"changetype":"REPLACE","records":[{"content":"\"v=spf1 mx -all\"","disabled":false}]},
 {"name":"shop.'$Z'","type":"CNAME","ttl":300,"changetype":"REPLACE","records":[{"content":"www.'$Z'","disabled":false}],"comments":[{"content":"storefront, do not touch before the sale","account":"ops"}]}]}'
workrc <<W
export PDNS_API_KEY=$(standin PDNS_API_KEY)
export PDNS_API=http://dns.lab.test:8081/api/v1
W
