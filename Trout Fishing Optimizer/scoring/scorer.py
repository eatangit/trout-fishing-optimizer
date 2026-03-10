"""
Fishing Score Model
Applies a weighted formula to the processed ETL table, producing a 0-100
score per (water_name, county, date) row.

Weights (from requirements.md):
  Stocking recency  35%  — exponential decay from last stocking date
  Temperature       30%  — gaussian peak at 14°C (57°F), trout comfort 10-18°C
  Pressure trend    20%  — rising > stable > falling
  Cloud cover       15%  — overcast (50-80%) is best for trout

Scores are computed for ALL rows (past + forecast) so:
  - Past rows can be used to backtest/validate against catch reports later
  - Forecast rows are the primary recommendation output
"""

import logging
import numpy as np
import pandas as pd
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

PROCESSED_DIR = Path(__file__).parent.parent / "data" / "processed"
SCORED_DIR = Path(__file__).parent.parent / "data" / "scored"

# ---------------------------------------------------------------------------
# Individual factor scorers — each returns a float in [0.0, 1.0]
# ---------------------------------------------------------------------------

def score_stocking_recency(days_since: float | None) -> float:
    """
    Exponential decay from last stocking date.
    Day 0 (just stocked) = 1.0
    Day 7  = ~0.60
    Day 14 = ~0.36
    Day 30 = ~0.12
    No stocking data = 0.0
    """
    if days_since is None or np.isnan(days_since):
        return 0.0
    return float(np.exp(-days_since / 14.0))


def score_temperature(temp_max_c: float | None, temp_min_c: float | None) -> float:
    """
    Gaussian peak centered at 14°C (57°F) — optimal trout feeding temp.
    Comfort zone: 10-18°C (50-65°F). Score drops sharply outside this range.
    Uses average of max/min for a daily representative temp.
    """
    if temp_max_c is None or temp_min_c is None:
        return 0.0
    if np.isnan(temp_max_c) or np.isnan(temp_min_c):
        return 0.0
    avg_temp = (temp_max_c + temp_min_c) / 2.0
    optimal = 14.0
    sigma = 5.0  # std dev — score ~0.6 at edges of comfort zone (10°C and 18°C)
    return float(np.exp(-((avg_temp - optimal) ** 2) / (2 * sigma ** 2)))


def score_pressure_trend(trend: str | None) -> float:
    """
    Rising pressure = active feeding (best).
    Stable = neutral.
    Falling = fish tend to go deep / stop feeding (worst).
    """
    mapping = {
        "rising": 1.0,
        "stable": 0.5,
        "falling": 0.15,
        "unknown": 0.35,
    }
    return mapping.get(str(trend).lower().strip(), 0.35)


def score_cloud_cover(cloud_pct: float | None) -> float:
    """
    Overcast (50-80%) is best for trout — reduces glare, fish venture shallower.
    Full sun (0%) = moderate score (still fishable, just harder).
    Complete overcast (100%) = decent but heavy cloud can mean rain.
    Peak score at ~65% cloud cover.
    """
    if cloud_pct is None or np.isnan(cloud_pct):
        return 0.35
    # Gaussian peak at 65% cloud cover
    optimal = 65.0
    sigma = 30.0
    raw = np.exp(-((cloud_pct - optimal) ** 2) / (2 * sigma ** 2))
    # Floor at 0.2 — even bright sun still allows some fishing
    return float(max(raw, 0.20))


# ---------------------------------------------------------------------------
# Composite scorer
# ---------------------------------------------------------------------------

WEIGHTS = {
    "stocking_recency": 0.35,
    "temperature":      0.30,
    "pressure_trend":   0.20,
    "cloud_cover":      0.15,
}

assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "Weights must sum to 1.0"


def compute_scores(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add individual factor scores and a final weighted composite score (0-100)
    to the processed DataFrame.
    """
    df = df.copy()

    log.info("Computing factor scores...")

    df["score_stocking"] = df["days_since_stocked"].apply(score_stocking_recency)

    df["score_temperature"] = df.apply(
        lambda r: score_temperature(r["temperature_2m_max"], r["temperature_2m_min"]),
        axis=1,
    )

    df["score_pressure"] = df["pressure_trend"].apply(score_pressure_trend)

    df["score_cloud"] = df["cloud_cover_mean"].apply(score_cloud_cover)

    df["score_total"] = (
        df["score_stocking"]  * WEIGHTS["stocking_recency"] +
        df["score_temperature"] * WEIGHTS["temperature"] +
        df["score_pressure"]  * WEIGHTS["pressure_trend"] +
        df["score_cloud"]     * WEIGHTS["cloud_cover"]
    ).mul(100).round(1)

    log.info(
        f"Scores computed | "
        f"mean={df['score_total'].mean():.1f} "
        f"min={df['score_total'].min():.1f} "
        f"max={df['score_total'].max():.1f}"
    )
    return df


def top_recommendations(df: pd.DataFrame, n: int = 20, period: str = "forecast") -> pd.DataFrame:
    """
    Return the top-n scoring rows for the given period, sorted by score.
    Deduplicates to one row per (water_name, date) — highest score wins.
    """
    subset = df[df["period"] == period].copy()
    subset = (
        subset
        .sort_values("score_total", ascending=False)
        .drop_duplicates(subset=["water_name", "county", "date"])
        .head(n)
    )
    cols = [
        "water_name", "county", "date", "score_total",
        "score_stocking", "score_temperature", "score_pressure", "score_cloud",
        "days_since_stocked", "days_until_stocked",
        "temperature_2m_max", "temperature_2m_min",
        "pressure_trend", "cloud_cover_mean", "precipitation_sum",
    ]
    return subset[[c for c in cols if c in subset.columns]].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Save
# ---------------------------------------------------------------------------

def save(df: pd.DataFrame) -> Path:
    SCORED_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = SCORED_DIR / f"scored_{ts}.csv"
    df.to_csv(out, index=False)
    log.info(f"Saved scored data to {out} ({len(df)} rows)")
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(processed_path: Path = None) -> pd.DataFrame:
    if processed_path is None:
        files = sorted(PROCESSED_DIR.glob("fishing_data_*.csv"), key=lambda p: p.stat().st_mtime)
        if not files:
            raise FileNotFoundError("No processed data found. Run etl/transform.py first.")
        processed_path = files[-1]

    log.info(f"Loading processed data: {processed_path.name}")
    df = pd.read_csv(processed_path)
    log.info(f"  {len(df)} rows, {df['water_name'].nunique()} locations")

    df = compute_scores(df)
    save(df)
    return df


if __name__ == "__main__":
    df = run()

    print("\n=== TOP 15 FORECAST RECOMMENDATIONS ===")
    recs = top_recommendations(df, n=15, period="forecast")
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 140)
    print(recs.to_string(index=False))

    print("\n=== SCORE DISTRIBUTION (forecast) ===")
    forecast = df[df["period"] == "forecast"]["score_total"]
    print(forecast.describe().round(1))

    print("\n=== FACTOR SCORE AVERAGES (forecast) ===")
    fcols = ["score_stocking", "score_temperature", "score_pressure", "score_cloud"]
    print(df[df["period"] == "forecast"][fcols].mean().round(3))
