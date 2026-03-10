"""
Weather Fetcher
- Geocodes CDFW water body names to lat/lon via Open-Meteo geocoding API, county centroid fallback
- Fetches historical (past 60 days) + forecast (next 7 days) daily weather from Open-Meteo
- Variables: air temp min/max, precipitation, wind speed, cloud cover, surface pressure
- Barometric pressure included as a stronger trout predictor than lunar phase
"""

import time
import logging
import requests
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent.parent / "data"
GEOCODE_CACHE_PATH = DATA_DIR / "raw" / "geocode_cache.csv"

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"

# California county centroids as fallback when geocoding fails
COUNTY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Alameda": (37.6485, -121.9131), "Alpine": (38.5963, -119.8204),
    "Amador": (38.4463, -120.6513), "Butte": (39.6677, -121.6005),
    "Calaveras": (38.1960, -120.5610), "Colusa": (39.1774, -122.2358),
    "Contra Costa": (37.9244, -121.9713), "Del Norte": (41.7432, -123.8716),
    "El Dorado": (38.7785, -120.5249), "Fresno": (36.9859, -119.2321),
    "Glenn": (39.5977, -122.3928), "Humboldt": (40.7450, -123.8695),
    "Imperial": (33.0392, -115.3596), "Inyo": (36.5140, -117.4109),
    "Kern": (35.3428, -118.7289), "Kings": (36.0757, -119.8152),
    "Lake": (39.0977, -122.7534), "Lassen": (40.6757, -120.5954),
    "Los Angeles": (34.3083, -118.2274), "Madera": (37.2168, -119.7558),
    "Marin": (38.0834, -122.7633), "Mariposa": (37.5785, -119.9096),
    "Mendocino": (39.4346, -123.3925), "Merced": (37.1910, -120.7165),
    "Modoc": (41.5882, -120.7238), "Mono": (37.9387, -118.8824),
    "Monterey": (36.2389, -121.3107), "Napa": (38.5025, -122.2654),
    "Nevada": (39.3011, -120.7690), "Orange": (33.7175, -117.8311),
    "Placer": (39.0916, -120.8039), "Plumas": (40.0054, -120.8389),
    "Riverside": (33.7436, -115.9940), "Sacramento": (38.4747, -121.3542),
    "San Benito": (36.6058, -121.0748), "San Bernardino": (34.8413, -116.1762),
    "San Diego": (33.0281, -116.8961), "San Francisco": (37.7595, -122.4367),
    "San Joaquin": (37.9313, -121.2744), "San Luis Obispo": (35.3868, -120.4522),
    "San Mateo": (37.4337, -122.3015), "Santa Barbara": (34.5343, -119.7855),
    "Santa Clara": (37.2333, -121.6925), "Santa Cruz": (37.0454, -122.0187),
    "Shasta": (40.7909, -121.9947), "Sierra": (39.5774, -120.5215),
    "Siskiyou": (41.5921, -122.5404), "Solano": (38.2686, -121.9399),
    "Sonoma": (38.5274, -122.9300), "Stanislaus": (37.5502, -120.9875),
    "Sutter": (39.0344, -121.6944), "Tehama": (40.1256, -122.2340),
    "Trinity": (40.6458, -123.1131), "Tulare": (36.2077, -118.7948),
    "Tuolumne": (38.0258, -119.9566), "Ventura": (34.3705, -119.1391),
    "Yolo": (38.6839, -121.9002), "Yuba": (39.2685, -121.3549),
}

WEATHER_VARS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "wind_speed_10m_max",
    "cloud_cover_mean",
    "surface_pressure_mean",   # barometric pressure — key trout feeding trigger
]


# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------

def _load_geocode_cache() -> dict[str, tuple[float, float] | None]:
    """Load previously resolved lat/lon from disk to avoid redundant API calls."""
    if GEOCODE_CACHE_PATH.exists():
        df = pd.read_csv(GEOCODE_CACHE_PATH)
        cache = {}
        for _, row in df.iterrows():
            if pd.notna(row["lat"]) and pd.notna(row["lon"]):
                cache[row["location_key"]] = (float(row["lat"]), float(row["lon"]))
            else:
                cache[row["location_key"]] = None
        log.info(f"Loaded {len(cache)} geocode cache entries.")
        return cache
    return {}


def _save_geocode_cache(cache: dict[str, tuple[float, float] | None]) -> None:
    GEOCODE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for key, coords in cache.items():
        rows.append({
            "location_key": key,
            "lat": coords[0] if coords else None,
            "lon": coords[1] if coords else None,
        })
    pd.DataFrame(rows).to_csv(GEOCODE_CACHE_PATH, index=False)


def _geocode_open_meteo(water_name: str, county: str) -> tuple[float, float] | None:
    """Try Open-Meteo's geocoding API. Fast, free, no key required."""
    # Try with county context, then just the name
    for name in [f"{water_name} {county} California", water_name]:
        try:
            resp = requests.get(
                OPEN_METEO_GEO_URL,
                params={"name": name, "count": 5, "language": "en", "format": "json"},
                timeout=10,
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            # Only accept results in California
            ca_results = [r for r in results if r.get("country_code") == "US"
                          and "california" in (r.get("admin1") or "").lower()]
            if ca_results:
                hit = ca_results[0]
                return float(hit["latitude"]), float(hit["longitude"])
            time.sleep(0.1)
        except Exception as e:
            log.warning(f"Open-Meteo geocode error for '{name}': {e}")
    return None


def geocode(water_name: str, county: str, cache: dict, use_centroids_only: bool = False) -> tuple[float, float] | None:
    """
    Return (lat, lon) for a water body.
    Strategy: county centroid (fast, reliable) with optional Open-Meteo refinement.
    use_centroids_only=True skips API calls entirely — good for bulk runs.
    """
    key = f"{water_name}|{county}"
    if key in cache:
        return cache[key]

    if not use_centroids_only:
        coords = _geocode_open_meteo(water_name, county)
        if coords:
            cache[key] = coords
            log.info(f"Geocoded '{water_name}, {county}' -> ({coords[0]:.4f}, {coords[1]:.4f})")
            return coords

    centroid = COUNTY_CENTROIDS.get(county)
    if centroid:
        if use_centroids_only:
            log.info(f"County centroid: '{water_name}, {county}' -> {centroid}")
        else:
            log.info(f"Centroid fallback: '{water_name}, {county}' -> {centroid}")
        cache[key] = centroid
        return centroid

    log.warning(f"Could not resolve '{water_name}, {county}' — skipping.")
    cache[key] = None
    return None


def geocode_locations(stocking_df: pd.DataFrame) -> pd.DataFrame:
    """
    Given the stocking DataFrame, return a deduplicated DataFrame of
    unique (water_name, county) pairs with lat/lon columns.
    """
    cache = _load_geocode_cache()
    locations = (
        stocking_df[["water_name", "county"]]
        .drop_duplicates()
        .reset_index(drop=True)
    )

    lats, lons = [], []
    for _, row in locations.iterrows():
        coords = geocode(row["water_name"], row["county"], cache, use_centroids_only=True)
        if coords:
            lats.append(coords[0])
            lons.append(coords[1])
        else:
            lats.append(None)
            lons.append(None)
        _save_geocode_cache(cache)  # save after every lookup so restarts resume progress

    locations["lat"] = lats
    locations["lon"] = lons
    return locations.dropna(subset=["lat", "lon"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Open-Meteo
# ---------------------------------------------------------------------------

def _fetch_open_meteo(lat: float, lon: float, start: str, end: str) -> list[dict]:
    """
    Fetch daily weather from Open-Meteo for a given lat/lon and date range.
    Returns a list of daily records.
    """
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": ",".join(WEATHER_VARS),
        "start_date": start,
        "end_date": end,
        "timezone": "America/Los_Angeles",
    }
    try:
        resp = requests.get(OPEN_METEO_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        daily = data.get("daily", {})
        dates = daily.get("time", [])
        records = []
        for i, date in enumerate(dates):
            record = {"date": date}
            for var in WEATHER_VARS:
                record[var] = daily.get(var, [None] * len(dates))[i]
            records.append(record)
        return records
    except Exception as e:
        log.warning(f"Open-Meteo error at ({lat}, {lon}) [{start} to {end}]: {e}")
        return []


def fetch_weather(locations_df: pd.DataFrame, lookback_days: int = 30, forecast_days: int = 7) -> pd.DataFrame:
    """
    For each location, fetch:
      - Historical weather: today - lookback_days to yesterday
      - Forecast weather:   today to today + forecast_days

    Returns a DataFrame with one row per (location, date).
    """
    today = datetime.now().date()
    hist_start = (today - timedelta(days=lookback_days)).isoformat()
    hist_end = (today - timedelta(days=1)).isoformat()
    fore_start = today.isoformat()
    fore_end = (today + timedelta(days=forecast_days)).isoformat()

    log.info(f"Historical window: {hist_start} to {hist_end}")
    log.info(f"Forecast window:   {fore_start} to {fore_end}")

    all_records = []
    total = len(locations_df)

    for i, row in locations_df.iterrows():
        lat, lon = row["lat"], row["lon"]
        name, county = row["water_name"], row["county"]
        log.info(f"[{i+1}/{total}] Fetching weather for {name}, {county}")

        for period, start, end in [("past", hist_start, hist_end), ("forecast", fore_start, fore_end)]:
            records = _fetch_open_meteo(lat, lon, start, end)
            for r in records:
                r.update({
                    "water_name": name,
                    "county": county,
                    "lat": lat,
                    "lon": lon,
                    "period": period,
                })
            all_records.extend(records)
            time.sleep(0.05)  # be polite to the free API

    df = pd.DataFrame(all_records)
    if not df.empty:
        df["fetched_at"] = datetime.now().isoformat()
        df = df[[  # consistent column order
            "water_name", "county", "lat", "lon", "date", "period",
            "temperature_2m_max", "temperature_2m_min",
            "precipitation_sum", "wind_speed_10m_max", "cloud_cover_mean",
            "surface_pressure_mean",
            "fetched_at",
        ]]
    return df


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(stocking_csv: str = None, lookback_days: int = 30, forecast_days: int = 7) -> pd.DataFrame:
    """
    Load the latest stocking CSV, geocode locations, fetch weather, save output.
    """
    if stocking_csv is None:
        raw_dir = DATA_DIR / "raw"
        csvs = sorted(raw_dir.glob("cdfw_stocking_*.csv"), key=lambda p: p.stat().st_mtime)
        if not csvs:
            raise FileNotFoundError("No stocking CSV found in data/raw/. Run cdfw_scraper.py first.")
        stocking_csv = str(csvs[-1])

    log.info(f"Loading stocking data from {stocking_csv}")
    stocking_df = pd.read_csv(stocking_csv)
    log.info(f"  {len(stocking_df)} stocking rows, {stocking_df[['water_name','county']].drop_duplicates().shape[0]} unique locations")

    log.info("Geocoding locations...")
    locations_df = geocode_locations(stocking_df)
    log.info(f"  {len(locations_df)} locations geocoded successfully")

    log.info("Fetching weather...")
    weather_df = fetch_weather(locations_df, lookback_days=lookback_days, forecast_days=forecast_days)
    log.info(f"  {len(weather_df)} weather records fetched")

    out_path = DATA_DIR / "raw" / f"weather_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    weather_df.to_csv(out_path, index=False)
    log.info(f"Saved weather data to {out_path}")

    return weather_df


if __name__ == "__main__":
    df = run()
    print(df.head(10))
    print(f"\nTotal records : {len(df)}")
    print(f"Unique locations: {df['water_name'].nunique()}")
    print(f"Date range    : {df['date'].min()} to {df['date'].max()}")
    print(f"Periods       : {df['period'].value_counts().to_dict()}")
