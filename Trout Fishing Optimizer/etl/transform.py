"""
ETL Transform
Reads the latest raw stocking + weather CSVs, joins them, and produces a
clean scored-ready table: one row per (water_name, county, date).

Steps:
  1. Load stocking — expand week ranges into daily rows
  2. Load weather — derive pressure_trend (rising/falling/stable)
  3. Join on (water_name, county, date)
  4. Compute days_since_stocked and days_until_stocked per location+date
  5. Save to data/processed/fishing_data_<timestamp>.csv
"""

import logging
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

RAW_DIR = Path(__file__).parent.parent / "data" / "raw"
PROCESSED_DIR = Path(__file__).parent.parent / "data" / "processed"


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

def _latest(pattern: str) -> Path:
    files = sorted(RAW_DIR.glob(pattern), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"No files matching '{pattern}' in {RAW_DIR}")
    return files[-1]


def load_stocking(path: Path = None) -> pd.DataFrame:
    path = path or _latest("cdfw_stocking_*.csv")
    log.info(f"Loading stocking: {path.name}")
    df = pd.read_csv(path)
    log.info(f"  {len(df)} raw stocking rows")
    return df


def load_weather(path: Path = None) -> pd.DataFrame:
    path = path or _latest("weather_*.csv")
    log.info(f"Loading weather: {path.name}")
    df = pd.read_csv(path)
    log.info(f"  {len(df)} weather rows, columns: {list(df.columns)}")
    return df


# ---------------------------------------------------------------------------
# Stocking transforms
# ---------------------------------------------------------------------------

def _parse_week_range(week_str: str) -> list[datetime.date]:
    """
    Convert '3/22/2026-3/28/2026' into a list of 7 individual dates.
    Falls back to a 7-day range from the start date if end is unparseable.
    """
    try:
        parts = str(week_str).strip().split("-")
        # Format can be M/D/YYYY-M/D/YYYY — the dash is also in dates so split carefully
        # Rejoin and re-split on the middle dash between two date strings
        raw = str(week_str).strip()
        # Find the dash that separates two dates: after a 4-digit year
        import re
        dates = re.findall(r"\d{1,2}/\d{1,2}/\d{4}", raw)
        if len(dates) >= 2:
            start = datetime.strptime(dates[0], "%m/%d/%Y").date()
            end = datetime.strptime(dates[1], "%m/%d/%Y").date()
        elif len(dates) == 1:
            start = datetime.strptime(dates[0], "%m/%d/%Y").date()
            end = start + timedelta(days=6)
        else:
            return []
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    except Exception:
        return []


def expand_stocking(df: pd.DataFrame) -> pd.DataFrame:
    """
    Explode week ranges into one row per day.
    Also normalises water_name/county strings.
    """
    df = df.copy()
    df["water_name"] = df["water_name"].str.strip()
    df["county"] = df["county"].str.strip()

    rows = []
    for _, row in df.iterrows():
        dates = _parse_week_range(row["week_of_plant"])
        for d in dates:
            rows.append({
                "water_name": row["water_name"],
                "county": row["county"],
                "species": row.get("species", "Trout"),
                "stocking_date": d,
                "week_of_plant": row["week_of_plant"],
            })

    expanded = pd.DataFrame(rows)
    expanded["stocking_date"] = pd.to_datetime(expanded["stocking_date"])
    log.info(f"  Expanded stocking: {len(df)} rows -> {len(expanded)} daily rows")
    return expanded


# ---------------------------------------------------------------------------
# Weather transforms
# ---------------------------------------------------------------------------

def enrich_weather(df: pd.DataFrame) -> pd.DataFrame:
    """
    - Parse date column
    - Derive pressure_trend: difference from previous day per location
    - Classify trend as 'rising', 'falling', or 'stable'
    """
    df = df.copy()
    df["water_name"] = df["water_name"].str.strip()
    df["county"] = df["county"].str.strip()
    df["date"] = pd.to_datetime(df["date"])

    if "surface_pressure_mean" in df.columns:
        df = df.sort_values(["water_name", "county", "date"])
        df["pressure_trend_hpa"] = (
            df.groupby(["water_name", "county"])["surface_pressure_mean"]
            .diff()
            .round(1)
        )
        df["pressure_trend"] = df["pressure_trend_hpa"].apply(
            lambda x: "rising" if x > 1.0 else ("falling" if x < -1.0 else "stable")
            if pd.notna(x) else "unknown"
        )
        log.info("  Pressure trend column derived.")
    else:
        log.warning("  surface_pressure_mean not in weather data — pressure trend skipped.")
        df["pressure_trend_hpa"] = None
        df["pressure_trend"] = "unknown"

    return df


# ---------------------------------------------------------------------------
# Join
# ---------------------------------------------------------------------------

def join(stocking: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """
    Left-join weather onto stocking daily rows on (water_name, county, date).
    Stocking rows without weather data are kept (weather cols will be NaN).
    """
    merged = pd.merge(
        weather,
        stocking[["water_name", "county", "stocking_date", "week_of_plant"]].rename(
            columns={"stocking_date": "date"}
        ),
        on=["water_name", "county", "date"],
        how="left",
    )

    # Build a lookup of stocking dates per location
    stocking_dates_by_loc = (
        merged[merged["week_of_plant"].notna()]
        .groupby(["water_name", "county"])["date"]
        .apply(list)
        .to_dict()
    )

    def _days_since_stocked(row):
        key = (row["water_name"], row["county"])
        dates = stocking_dates_by_loc.get(key, [])
        past = [d for d in dates if d <= row["date"]]
        return (row["date"] - max(past)).days if past else None

    def _days_until_stocked(row):
        key = (row["water_name"], row["county"])
        dates = stocking_dates_by_loc.get(key, [])
        future = [d for d in dates if d >= row["date"]]
        return (min(future) - row["date"]).days if future else None

    merged["days_since_stocked"] = merged.apply(_days_since_stocked, axis=1)
    merged["days_until_stocked"] = merged.apply(_days_until_stocked, axis=1)

    log.info(f"  Joined table: {len(merged)} rows, {merged['water_name'].nunique()} locations")
    log.info(f"  Rows with stocking match: {merged['week_of_plant'].notna().sum()}")
    return merged


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _column_order(df: pd.DataFrame) -> pd.DataFrame:
    preferred = [
        "water_name", "county", "lat", "lon", "date", "period",
        "week_of_plant", "days_since_stocked", "days_until_stocked",
        "temperature_2m_max", "temperature_2m_min",
        "precipitation_sum", "wind_speed_10m_max", "cloud_cover_mean",
        "surface_pressure_mean", "pressure_trend_hpa", "pressure_trend",
    ]
    cols = [c for c in preferred if c in df.columns]
    extras = [c for c in df.columns if c not in cols]
    return df[cols + extras]


def save(df: pd.DataFrame) -> Path:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = PROCESSED_DIR / f"fishing_data_{ts}.csv"
    df.to_csv(out, index=False)
    log.info(f"Saved processed data to {out} ({len(df)} rows)")
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(stocking_path: Path = None, weather_path: Path = None) -> pd.DataFrame:
    stocking_raw = load_stocking(stocking_path)
    weather_raw = load_weather(weather_path)

    stocking = expand_stocking(stocking_raw)
    weather = enrich_weather(weather_raw)
    merged = join(stocking, weather)
    merged = _column_order(merged)

    save(merged)
    return merged


if __name__ == "__main__":
    df = run()
    print(df.head(10).to_string())
    print(f"\nRows          : {len(df)}")
    print(f"Locations     : {df['water_name'].nunique()}")
    print(f"Date range    : {df['date'].min().date()} to {df['date'].max().date()}")
    print(f"With stocking : {df['week_of_plant'].notna().sum()} rows")
    print(f"Pressure trend: {df['pressure_trend'].value_counts().to_dict()}")
