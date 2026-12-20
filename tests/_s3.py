from typing import Any, cast

import boto3
from botocore.config import Config
from mypy_boto3_s3 import S3Client

TEST_BUCKET = "test-bucket"
TEST_REGION = "us-east-1"

# Environment for code that creates its own clients, such as the app: fake
# credentials, so nothing can reach a real AWS account, and the mocked bucket.
TEST_ENV = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_SESSION_TOKEN": "testing",
    "AWS_DEFAULT_REGION": TEST_REGION,
    "S3_BUCKET": TEST_BUCKET,
    # moto only intercepts AWS addresses, not a local one such as RustFS's.
    "S3_ENDPOINT_URL": f"https://s3.{TEST_REGION}.amazonaws.com",
}


def make_s3_client() -> S3Client:
    """Creates an S3 client like the app's, signing with signature version 4.

    Inside ``moto.mock_aws`` every request goes to the in-memory mock.
    """
    args: dict[str, Any] = {
        "service_name": "s3",
        "region_name": TEST_REGION,
        "config": Config(signature_version="s3v4"),
    }
    return cast(
        S3Client,
        boto3.client(**args),  # pyright: ignore[reportUnknownMemberType, reportCallIssue]
    )
