# SeaweedFS (an open-source S3 server; MinIO no longer publishes images or binaries: Docker Hub denies the pull,
# dl.min.io answers 410, 22 Nov) in Docker on this VM, S3 over plain HTTP on 127.0.0.1:9000, host s3.lab.test.
# Root keys are made here and kept in $D/secret (the secret) and $D/akid; the engine holds them, dev gets stand-ins.
# Made-up bucket "wt-putback" of 6 objects (as ../minio/seed.sh's play bucket). Used by run.sh (night-lin, W29/W30).
. /opt/scriptkitty-src/tests/agent/real/common.sh
grep -q ' s3.lab.test$' /etc/hosts || echo '127.0.0.1 s3.lab.test' >> /etc/hosts
docker rm -f lab-s3 >/dev/null 2>&1 || true
docker image inspect chrislusf/seaweedfs >/dev/null 2>&1 || docker pull -q chrislusf/seaweedfs:latest >/dev/null
rm -rf $D/mdata; mkdir -p -m 777 $D/mdata
AK=labkey$(head -c3 /dev/urandom | od -An -tx1 | tr -d ' \n'); SK=$(head -c 24 /dev/urandom | base64 | tr -dc A-Za-z0-9)
printf '%s' "$AK" > $D/akid; printf '%s' "$SK" > $D/secret; chmod 600 $D/akid $D/secret
printf '{"identities":[{"name":"root","credentials":[{"accessKey":"%s","secretKey":"%s"}],"actions":["Admin","Read","Write","List","Tagging"]}]}' "$AK" "$SK" > $D/s3.json; chmod 644 $D/s3.json
docker run -d --name lab-s3 -p 127.0.0.1:9000:8333 -v $D/mdata:/data -v $D/s3.json:/etc/s3.json:ro chrislusf/seaweedfs server -dir=/data -s3 -s3.config=/etc/s3.json >/dev/null
for i in $(seq 1 90); do curl -s --noproxy '*' -o /dev/null http://127.0.0.1:9000/ && break; sleep 1; done; sleep 5
B=wt-putback; echo $B > $D/bucket
printf '%s\n' "$SK" | sk cloud add-key S3LAB --host s3.lab.test --aws-id "$AK" >/dev/null
S3() { curl -sS --noproxy '*' --aws-sigv4 "aws:amz:us-east-1:s3" --user "$AK:$SK" "$@"; }
S3 -X PUT -o /dev/null -w 'make bucket %{http_code}\n' http://s3.lab.test:9000/$B
for i in 1 2 3 4 5; do head -c $((200 + i * 37)) /dev/urandom | base64 > $D/o$i; S3 -X PUT -H 'Content-Type: text/plain' -H "x-amz-meta-batch: b$i" --data-binary @$D/o$i -o /dev/null -w "put o$i %{http_code}\n" "http://s3.lab.test:9000/$B/reports/day-$i.txt"; done
printf '{"made":"up","n":[1,2,3]}' > $D/o6; S3 -X PUT -H 'Content-Type: application/json' --data-binary @$D/o6 -o /dev/null -w 'put o6 %{http_code}\n' http://s3.lab.test:9000/$B/index.json
workrc <<W
export AWS_ACCESS_KEY_ID=$(aws_standin S3LAB) AWS_SECRET_ACCESS_KEY=$(standin S3LAB)
export AWS_ENDPOINT_URL=http://s3.lab.test:9000 AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
export TEST_BUCKET=$B
W
