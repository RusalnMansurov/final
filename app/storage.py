import hashlib
import boto3
from botocore.exceptions import ClientError
from .config import settings

s3 = boto3.client("s3", endpoint_url=settings.s3_endpoint_url, region_name="us-east-1")

def ensure_bucket():
    """Create the bucket if it does not exist (saves a manual AWS-CLI step)."""
    try:
        s3.head_bucket(Bucket=settings.s3_bucket)
    except ClientError:
        s3.create_bucket(Bucket=settings.s3_bucket)

def put_bytes(key, data):
    s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=data)
    return hashlib.sha256(data).hexdigest()

def get_bytes(key):
    response = s3.get_object(Bucket=settings.s3_bucket, Key=key)
    return response["Body"].read()

def copy_object(source_key, destination_key):
    s3.copy_object(
        Bucket=settings.s3_bucket,
        Key=destination_key,
        CopySource={"Bucket": settings.s3_bucket, "Key": source_key},
    )

def delete_object(key):
    s3.delete_object(Bucket=settings.s3_bucket, Key=key)
