"""
AWS Lambda Handler — CA Trout Fishing Optimizer
Daily pipeline (triggered by EventBridge schedule):
  1. Download latest stocking CSV + geocode cache from S3
  2. Fetch weather from Open-Meteo API
  3. ETL transform
  4. Score
  5. Load to Supabase DB
  6. Upload outputs to S3

Selenium scraper is excluded — run cdfw_scraper.py locally, then re-run
the pipeline by triggering this Lambda (or wait for the daily schedule).
"""

import logging
import os
import sys
from pathlib import Path

import boto3
from dotenv import load_dotenv

# In Lambda, env vars come from the function config — .env is for local testing only
_env_path = Path(__file__).parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# /tmp directory layout (only writable path in Lambda)
# ---------------------------------------------------------------------------

TMP_ROOT      = Path("/tmp/trout")
TMP_RAW       = TMP_ROOT / "data" / "raw"
TMP_PROCESSED = TMP_ROOT / "data" / "processed"
TMP_SCORED    = TMP_ROOT / "data" / "scored"

for d in (TMP_RAW, TMP_PROCESSED, TMP_SCORED):
    d.mkdir(parents=True, exist_ok=True)

# Add project root to path so modules can be imported
sys.path.insert(0, str(Path(__file__).parent))

# ---------------------------------------------------------------------------
# S3 helpers
# ---------------------------------------------------------------------------

def _s3():
    return boto3.client("s3")


def _latest_s3_key(s3, bucket: str, prefix: str) -> str | None:
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
    objects = resp.get("Contents", [])
    if not objects:
        return None
    return max(objects, key=lambda o: o["LastModified"])["Key"]


def _download(s3, bucket: str, key: str, dest: Path) -> None:
    log.info(f"Downloading s3://{bucket}/{key} -> {dest}")
    s3.download_file(bucket, key, str(dest))


def _upload(s3, bucket: str, local_path: Path, key: str) -> None:
    log.info(f"Uploading {local_path.name} -> s3://{bucket}/{key}")
    s3.upload_file(str(local_path), bucket, key)


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------

def _step_download_inputs(s3, bucket: str) -> Path:
    """Download latest stocking CSV and geocode cache from S3 to /tmp."""
    from datetime import date
    today = date.today().isoformat()

    stocking_key = _latest_s3_key(s3, bucket, "raw/stocking/")
    if not stocking_key:
        raise FileNotFoundError("No stocking CSV found in S3. Run cdfw_scraper.py locally first.")
    stocking_dest = TMP_RAW / Path(stocking_key).name
    _download(s3, bucket, stocking_key, stocking_dest)

    geocache_key = "raw/geocode_cache.csv"
    geocache_dest = TMP_RAW / "geocode_cache.csv"
    try:
        _download(s3, bucket, geocache_key, geocache_dest)
    except s3.exceptions.ClientError:
        log.info("No geocode cache in S3 yet — will be created fresh.")

    return stocking_dest


def _step_fetch_weather(stocking_csv: Path) -> Path:
    """Fetch weather from Open-Meteo, patching module paths to /tmp."""
    import scraper.weather_fetcher as wf
    wf.DATA_DIR = TMP_ROOT / "data"
    wf.GEOCODE_CACHE_PATH = TMP_RAW / "geocode_cache.csv"

    df = wf.run(stocking_csv=str(stocking_csv))
    files = sorted(TMP_RAW.glob("weather_*.csv"), key=lambda p: p.stat().st_mtime)
    return files[-1]


def _step_etl(stocking_csv: Path, weather_csv: Path) -> Path:
    """Run ETL transform, patching module paths to /tmp."""
    import etl.transform as transform
    transform.RAW_DIR = TMP_RAW
    transform.PROCESSED_DIR = TMP_PROCESSED

    transform.run(stocking_path=stocking_csv, weather_path=weather_csv)
    files = sorted(TMP_PROCESSED.glob("fishing_data_*.csv"), key=lambda p: p.stat().st_mtime)
    return files[-1]


def _step_score(processed_csv: Path) -> Path:
    """Run scorer, patching module paths to /tmp."""
    import scoring.scorer as scorer
    scorer.PROCESSED_DIR = TMP_PROCESSED
    scorer.SCORED_DIR = TMP_SCORED

    scorer.run(processed_path=processed_csv)
    files = sorted(TMP_SCORED.glob("scored_*.csv"), key=lambda p: p.stat().st_mtime)
    return files[-1]


def _step_load_db() -> None:
    """Load all tables into Supabase, patching module paths to /tmp."""
    import db.loader as loader
    loader.RAW_DIR = TMP_RAW
    loader.SCORED_DIR = TMP_SCORED

    engine = loader.get_engine()
    loader.create_tables(engine)
    loader.load_stocking(engine)
    loader.load_weather(engine)
    loader.load_scores(engine)


def _step_upload_outputs(s3, bucket: str, stocking_csv: Path, weather_csv: Path, scored_csv: Path) -> None:
    """Upload all outputs back to S3."""
    from datetime import date
    today = date.today().isoformat()

    _upload(s3, bucket, stocking_csv,  f"raw/stocking/{today}/{stocking_csv.name}")
    _upload(s3, bucket, weather_csv,   f"raw/weather/{today}/{weather_csv.name}")
    _upload(s3, bucket, scored_csv,    f"scored/{today}/{scored_csv.name}")

    geocache = TMP_RAW / "geocode_cache.csv"
    if geocache.exists():
        _upload(s3, bucket, geocache, "raw/geocode_cache.csv")


# ---------------------------------------------------------------------------
# Lambda entry point
# ---------------------------------------------------------------------------

def handler(event, context):
    bucket = os.getenv("AWS_S3_BUCKET")
    if not bucket:
        raise EnvironmentError("AWS_S3_BUCKET not set in Lambda environment variables.")

    s3 = _s3()

    log.info("=== Step 1: Download inputs from S3 ===")
    stocking_csv = _step_download_inputs(s3, bucket)

    log.info("=== Step 2: Fetch weather ===")
    weather_csv = _step_fetch_weather(stocking_csv)

    log.info("=== Step 3: ETL transform ===")
    processed_csv = _step_etl(stocking_csv, weather_csv)

    log.info("=== Step 4: Score ===")
    scored_csv = _step_score(processed_csv)

    log.info("=== Step 5: Load to Supabase DB ===")
    _step_load_db()

    log.info("=== Step 6: Upload outputs to S3 ===")
    _step_upload_outputs(s3, bucket, stocking_csv, weather_csv, scored_csv)

    log.info("=== Pipeline complete ===")
    return {"status": "success"}


# For local testing
if __name__ == "__main__":
    handler({}, None)
