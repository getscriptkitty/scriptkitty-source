# sourced by each seed.sh (root, in the test VM): the cloud engine on, dev's env file started.
sk cloud setup >/dev/null
systemctl restart scriptkitty-cloud; sleep 1
standin() { python3 -c 'import json,sys; print(json.load(open("/var/lib/scriptkitty/cloud/keys.json"))[sys.argv[1]]["standin"])' "$1"; }
aws_standin() { python3 -c 'import json,sys; print(json.load(open("/var/lib/scriptkitty/cloud/keys.json"))[sys.argv[1]]["aws_standin_id"])' "$1"; }
workrc() { sk cloud env | grep -v '^export [A-Z_]*=skt-\|AWS_ACCESS_KEY_ID\|^#\|^$' > /home/dev/.workrc; cat >> /home/dev/.workrc; chown dev:dev /home/dev/.workrc; chmod 600 /home/dev/.workrc; }
