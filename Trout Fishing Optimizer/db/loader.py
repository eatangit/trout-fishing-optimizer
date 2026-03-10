"""
DB Loader
- Creates tables from schema.sql if they don't exist
- Upserts the latest scored CSV into fishing_scores
- Upserts raw stocking + weather into their respective tables
"""

import logging
import os
import pandas as pd
from pathlib import Path
from sqlalchemy import create_engine, text
from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

load_dotenv(Path(__file__).parent.parent / ".env")

SCHEMA_PATH = Path(__file__).parent / "schema.sql"
RAW_DIR     = Path(__file__).parent.parent / "data" / "raw"
SCORED_DIR  = Path(__file__).parent.parent / "data" / "scored"


def get_engine():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise EnvironmentError("DATABASE_URL not set. Check your .env file.")
    # UCSD DNS doesn't resolve Supabase hostnames — use Google DNS to force resolution
    import socket
    import re
    match = re.search(r"@([^:/]+)", url)
    if match:
        hostname = match.group(1)
        try:
            # Try default DNS first
            socket.getaddrinfo(hostname, 5432)
        except socket.gaierror:
            # Fall back to resolving via Google DNS (8.8.8.8)
            import dns.resolver
            resolver = dns.resolver.Resolver()
            resolver.nameservers = ["8.8.8.8"]
            answer = resolver.resolve(hostname, "A")
            ip = str(answer[0])
            url = url.replace(f"@{hostname}", f"@{ip}")
            log.info(f"Resolved {hostname} via Google DNS -> {ip}")
    return create_engine(url)


def create_tables(engine) -> None:
    log.info("Creating tables if they don't exist...")
    with engine.connect() as conn:
        conn.execute(text("SET statement_timeout = 0"))
        conn.execute(text(SCHEMA_PATH.read_text()))
        conn.commit()
    log.info("Schema applied.")


def _latest(pattern: str, directory: Path) -> Path:
    files = sorted(directory.glob(pattern), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"No files matching '{pattern}' in {directory}")
    return files[-1]


def _truncate_and_load(engine, df: pd.DataFrame, target_table: str,
                       batch_size: int = 500) -> None:
    """
    Truncate the target table and reload all rows in batches.
    Appropriate for a daily pipeline where a full refresh is acceptable.
    """
    with engine.connect() as conn:
        conn.execute(text("SET statement_timeout = 0"))
        conn.execute(text(f"TRUNCATE TABLE {target_table} RESTART IDENTITY CASCADE"))
        conn.commit()

    total = len(df)
    for start in range(0, total, batch_size):
        chunk = df.iloc[start:start + batch_size]
        with engine.connect() as conn:
            chunk.to_sql(target_table, conn, if_exists="append", index=False,
                         method="multi", chunksize=batch_size)
            conn.commit()
        log.info(f"  {target_table}: {min(start + batch_size, total)}/{total} rows")


def load_scores(engine) -> int:
    path = _latest("scored_*.csv", SCORED_DIR)
    log.info(f"Loading scored data from {path.name}...")
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"]).dt.date

    cols = [
        "water_name", "county", "lat", "lon", "date", "period",
        "week_of_plant", "days_since_stocked", "days_until_stocked",
        "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
        "wind_speed_10m_max", "cloud_cover_mean", "surface_pressure_mean",
        "pressure_trend_hpa", "pressure_trend",
        "score_stocking", "score_temperature", "score_pressure",
        "score_cloud", "score_total",
    ]
    for col in cols:
        if col not in df.columns:
            df[col] = None
    df = df[cols]
    numeric_score_cols = [
        "lat", "lon", "days_since_stocked", "days_until_stocked",
        "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
        "wind_speed_10m_max", "cloud_cover_mean", "surface_pressure_mean",
        "pressure_trend_hpa", "score_stocking", "score_temperature",
        "score_pressure", "score_cloud", "score_total",
    ]
    for col in numeric_score_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    _truncate_and_load(engine, df, "fishing_scores")
    log.info(f"Loaded {len(df)} rows into fishing_scores.")
    return len(df)


def load_stocking(engine) -> int:
    path = _latest("cdfw_stocking_*.csv", RAW_DIR)
    log.info(f"Loading stocking data from {path.name}...")
    df = pd.read_csv(path)
    df["stocking_date"] = pd.to_datetime(
        df["week_of_plant"].str.extract(r"(\d{1,2}/\d{1,2}/\d{4})")[0],
        format="%m/%d/%Y"
    ).dt.date
    df = df.dropna(subset=["stocking_date"])
    df["scraped_at"] = pd.to_datetime(df["scraped_at"], utc=True, errors="coerce")
    df = df[["water_name", "county", "species", "week_of_plant", "stocking_date", "scraped_at"]]

    _truncate_and_load(engine, df, "stocking")
    log.info(f"Loaded {len(df)} rows into stocking.")
    return len(df)


def load_weather(engine) -> int:
    path = _latest("weather_*.csv", RAW_DIR)
    log.info(f"Loading weather data from {path.name}...")
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"]).dt.date

    weather_cols = [
        "water_name", "county", "lat", "lon", "date", "period",
        "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
        "wind_speed_10m_max", "cloud_cover_mean", "surface_pressure_mean",
        "pressure_trend_hpa", "pressure_trend", "fetched_at",
    ]
    for col in weather_cols:
        if col not in df.columns:
            df[col] = None
    df = df[weather_cols]
    numeric_cols = [
        "lat", "lon", "temperature_2m_max", "temperature_2m_min",
        "precipitation_sum", "wind_speed_10m_max", "cloud_cover_mean",
        "surface_pressure_mean", "pressure_trend_hpa",
    ]
    for col in numeric_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["fetched_at"] = pd.to_datetime(df["fetched_at"], utc=True, errors="coerce")

    _truncate_and_load(engine, df, "weather")
    log.info(f"Loaded {len(df)} rows into weather.")
    return len(df)


def run() -> None:
    engine = get_engine()
    create_tables(engine)
    load_stocking(engine)
    load_weather(engine)
    load_scores(engine)
    log.info("All tables loaded successfully.")


if __name__ == "__main__":
    run()
