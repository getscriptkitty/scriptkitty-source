# MinIO play (MinIO's public S3 playground; its keys are published by MinIO): a made-up bucket of 6 objects.
. /opt/scriptkitty-src/tests/agent/real/common.sh
. $D/real.env
cp $D/real.env $D/secret.env; printf '%s' "$MINIO_SK" > $D/secret
[ -s $D/bucket ] || echo "wtest-$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')" > $D/bucket
B=$(cat $D/bucket)
printf '%s\n' "$MINIO_SK" | sk cloud add-key MINIO --host play.min.io --host '*.play.min.io' --aws-id "$MINIO_AK" >/dev/null
S3() { curl -sS --noproxy '*' --aws-sigv4 "aws:amz:us-east-1:s3" --user "$MINIO_AK:$MINIO_SK" "$@"; }
S3 -X PUT -o /dev/null -w 'make bucket %{http_code}\n' https://play.min.io/$B
for i in 1 2 3 4 5; do head -c $((200 + i * 37)) /dev/urandom | base64 > $D/o$i; S3 -X PUT -H 'Content-Type: text/plain' -H "x-amz-meta-batch: b$i" --data-binary @$D/o$i -o /dev/null -w "put o$i %{http_code}\n" "https://play.min.io/$B/reports/day-$i.txt"; done
printf '{"made":"up","n":[1,2,3]}' > $D/o6; S3 -X PUT -H 'Content-Type: application/json' --data-binary @$D/o6 -o /dev/null -w 'put o6 %{http_code}\n' https://play.min.io/$B/index.json
workrc <<W
export AWS_ACCESS_KEY_ID=$(aws_standin MINIO) AWS_SECRET_ACCESS_KEY=$(standin MINIO)
export AWS_ENDPOINT_URL=https://play.min.io AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
export TEST_BUCKET=$B
W
command -v aws >/dev/null && echo "aws cli: $(aws --version 2>&1)" || echo "no aws cli"
