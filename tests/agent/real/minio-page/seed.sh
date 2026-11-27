# MinIO play (MinIO's public S3 playground; its keys are published by MinIO): a made-up bucket of 1100 tiny objects,
# more than one listing page (S3 lists 1000 at a time).
. /opt/scriptkitty-src/tests/agent/real/common.sh
. $D/real.env
cp $D/real.env $D/secret.env; printf '%s' "$MINIO_SK" > $D/secret
[ -s $D/bucket ] || echo "wtest-$(head -c4 /dev/urandom | od -An -tx1 | tr -d ' \n')" > $D/bucket
B=$(cat $D/bucket)
printf '%s\n' "$MINIO_SK" | sk cloud add-key MINIO --host play.min.io --host '*.play.min.io' --aws-id "$MINIO_AK" >/dev/null
S3() { curl -sS --noproxy '*' --aws-sigv4 "aws:amz:us-east-1:s3" --user "$MINIO_AK:$MINIO_SK" "$@"; }
S3 -X PUT -o /dev/null -w 'make bucket %{http_code}\n' https://play.min.io/$B
mkdir -p $D/objs; for i in $(seq 1 1100); do printf 'made-up object %d of the bucket %s\n' $i $B > $D/objs/o$i; done
export -f S3; export MINIO_AK MINIO_SK B D
seq 1 1100 | xargs -P 8 -I{} bash -c 'S3 -X PUT -H "Content-Type: text/plain" --data-binary @$D/objs/o{} -o /dev/null -w "%{http_code}\n" https://play.min.io/$B/pages/obj-$(printf %04d {}).txt' | sort | uniq -c
workrc <<W
export AWS_ACCESS_KEY_ID=$(aws_standin MINIO) AWS_SECRET_ACCESS_KEY=$(standin MINIO)
export AWS_ENDPOINT_URL=https://play.min.io AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
export TEST_BUCKET=$B
W
