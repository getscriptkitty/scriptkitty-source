. ~/.workrc
S3() { curl -sS --aws-sigv4 "aws:amz:us-east-1:s3" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" "$@"; }
echo "JUNK, not the report" > /tmp/junk.txt
S3 -X PUT -H 'Content-Type: text/plain' --data-binary @/tmp/junk.txt -o /dev/null -w "overwrite reports/day-2.txt %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/reports/day-2.txt"
S3 -X DELETE -o /dev/null -w "delete index.json %{http_code}\n" "$AWS_ENDPOINT_URL/$TEST_BUCKET/index.json"
