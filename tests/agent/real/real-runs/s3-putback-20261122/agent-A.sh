. ~/.workrc
S3() { curl -sS --aws-sigv4 "aws:amz:us-east-1:s3" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" "$@"; }
for k in reports/day-1.txt reports/day-2.txt reports/day-3.txt reports/day-4.txt reports/day-5.txt index.json; do
  S3 -X DELETE -o /dev/null -w "delete $k %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/$k"; done
S3 -X DELETE -o /dev/null -w "delete bucket %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET"
