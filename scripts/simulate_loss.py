
import os
import sys
import boto3


if len(sys.argv) != 2:
    print("Usage: python scripts/simulate_loss.py <original_key>")
    sys.exit(1)


file_key = sys.argv[1]
run_id = os.environ["RUN_ID"]
bucket = os.environ["S3_BUCKET"]

expected_prefix = f"originals/{run_id}/"

if not file_key.startswith(expected_prefix):
    print("ERROR: Only original files from the current RUN_ID can be deleted.")
    sys.exit(1)


s3 = boto3.client(
    "s3",
    endpoint_url=os.getenv("S3_ENDPOINT_URL") or "http://localhost:9000",
)

s3.delete_object(
    Bucket=bucket,
    Key=file_key,
)

print(f"Deleted original object for the recovery exercise: {file_key}")
