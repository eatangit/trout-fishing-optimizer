-- California Trout Fishing Optimizer — PostgreSQL Schema

-- Stocking events from CDFW
CREATE TABLE IF NOT EXISTS stocking (
    id                SERIAL PRIMARY KEY,
    water_name        TEXT NOT NULL,
    county            TEXT NOT NULL,
    species           TEXT,
    week_of_plant     TEXT,
    stocking_date     DATE NOT NULL,
    scraped_at        TIMESTAMPTZ,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (water_name, county, stocking_date)
);

-- Daily weather per location
CREATE TABLE IF NOT EXISTS weather (
    id                    SERIAL PRIMARY KEY,
    water_name            TEXT NOT NULL,
    county                TEXT NOT NULL,
    lat                   NUMERIC(9, 6),
    lon                   NUMERIC(9, 6),
    date                  DATE NOT NULL,
    period                TEXT CHECK (period IN ('past', 'forecast')),
    temperature_2m_max    NUMERIC(5, 2),
    temperature_2m_min    NUMERIC(5, 2),
    precipitation_sum     NUMERIC(6, 2),
    wind_speed_10m_max    NUMERIC(6, 2),
    cloud_cover_mean      NUMERIC(5, 2),
    surface_pressure_mean NUMERIC(7, 2),
    pressure_trend_hpa    NUMERIC(6, 2),
    pressure_trend        TEXT CHECK (pressure_trend IN ('rising', 'falling', 'stable', 'unknown')),
    fetched_at            TIMESTAMPTZ,
    created_at            TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (water_name, county, date, period)
);

-- Final scored table — one row per (location, date)
CREATE TABLE IF NOT EXISTS fishing_scores (
    id                    SERIAL PRIMARY KEY,
    water_name            TEXT NOT NULL,
    county                TEXT NOT NULL,
    lat                   NUMERIC(9, 6),
    lon                   NUMERIC(9, 6),
    date                  DATE NOT NULL,
    period                TEXT CHECK (period IN ('past', 'forecast')),
    week_of_plant         TEXT,
    days_since_stocked    NUMERIC(5, 1),
    days_until_stocked    NUMERIC(5, 1),
    temperature_2m_max    NUMERIC(5, 2),
    temperature_2m_min    NUMERIC(5, 2),
    precipitation_sum     NUMERIC(6, 2),
    wind_speed_10m_max    NUMERIC(6, 2),
    cloud_cover_mean      NUMERIC(5, 2),
    surface_pressure_mean NUMERIC(7, 2),
    pressure_trend_hpa    NUMERIC(6, 2),
    pressure_trend        TEXT,
    score_stocking        NUMERIC(5, 4),
    score_temperature     NUMERIC(5, 4),
    score_pressure        NUMERIC(5, 4),
    score_cloud           NUMERIC(5, 4),
    score_total           NUMERIC(5, 1),
    scored_at             TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (water_name, county, date)
);

-- Indexes for common dashboard queries
CREATE INDEX IF NOT EXISTS idx_scores_date    ON fishing_scores (date);
CREATE INDEX IF NOT EXISTS idx_scores_county  ON fishing_scores (county);
CREATE INDEX IF NOT EXISTS idx_scores_total   ON fishing_scores (score_total DESC);
CREATE INDEX IF NOT EXISTS idx_scores_period  ON fishing_scores (period);
