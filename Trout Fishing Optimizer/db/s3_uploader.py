"""
S3 Uploader
- Uploads the latest raw and scored CSVs to S3 after each pipeline run
- S3 key structure:
    raw/stocking/YYYY-MM-DD/<filename>
    raw/weather/YYYY-MM-DD/<filename>
    scored/YYYY-MM-DD/<filename>
"""

import logging
import os
from datetime import date
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

RAW_DIR   = Path(__file__).parent.parent / "data" / "raw"
SCORED_DIR = Path(__file__).parent.parent / "data" / "scored"


def get_s3_client():
    return boto3.client(
        "s3",
        region_name=os.getenv("AWS_REGION", "us-west-2"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    )


def _latest(pattern: str, directory: Path) -> Path:
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"No files matching '{pattern}' in {directory}")
    return files[-1]


def _upload(s3, bucket: str, local_path: Path, s3_key: str) -> None:
    log.info(f"Uploading {local_path.name} -> s3://{bucket}/{s3_key}")
    s3.upload_file(str(local_path), bucket, s3_key)
    log.info(f"  Upload complete.")


def upload_all() -> None:
    bucket = os.getenv("AWS_S3_BUCKET")
    if not bucket:
        raise EnvironmentError("AWS_S3_BUCKET not set. Check your .env file.")

    s3 = get_s3_client()
    today = date.today().isoformat()

    try:
        stocking_path = _latest("cdfw_stocking_*.csv", RAW_DIR)
        _upload(s3, bucket, stocking_path, f"raw/stocking/{today}/{stocking_path.name}")

        weather_path = _latest("weather_*.csv", RAW_DIR)
        _upload(s3, bucket, weather_path, f"raw/weather/{today}/{weather_path.name}")

        scored_path = _latest("scored_*.csv", SCORED_DIR)
        _upload(s3, bucket, scored_path, f"scored/{today}/{scored_path.name}")

    except (BotoCoreError, ClientError) as e:
        log.error(f"S3 upload failed: {e}")
        raise

    log.info("All files uploaded to S3 successfully.")


if __name__ == "__main__":
    upload_all()
